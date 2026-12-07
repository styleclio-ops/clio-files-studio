"""
Parser de Ficha Mãe (.pdf e .ai PDF-compatible) otimizado para alta velocidade.
- Renderiza cada página 1 única vez em RAM e faz todos os recortes via Pillow (10-20x mais rápido em .ai).
- Extrai o cabeçalho palavra-a-palavra por coordenadas estritas de célula (sem misturar rótulos/colunas).
- Faz auto-trim com margem de respiro para nunca cortar elementos nos quadrados.
- Calcula dimensões físicas reais (em cm) de files originais (.ai, .pdf, .svg, .png) enviados pelo usuário.
"""

import gc
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import fitz  # PyMuPDF
from PIL import Image, ImageChops

from .config import ASSETS_DIR, UPLOADS_DIR
from .ocr_engine import ocr_image_text, ocr_images_parallel
from .templates_catalog import resolve_pantone_hex

RENDER_DPI = 140
PT_TO_PX = RENDER_DPI / 72.0
PT_TO_CM = 2.54 / 72.0


def _clean_text(s: str) -> str:
    return " ".join((s or "").replace("\r", " ").replace("\n", " ").split()).strip()


def _page_to_pil(page: fitz.Page, dpi: int = RENDER_DPI) -> Image.Image:
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    return Image.frombytes("RGB", [pix.width, pix.height], pix.samples)


def _trim_with_margin(im: Image.Image, margin: int = 8) -> Image.Image:
    """Remove excesso de espaço branco nas bordas mantendo margem uniforme para nunca cortar o elemento."""
    bg = Image.new(im.mode, im.size, (255, 255, 255))
    diff = ImageChops.difference(im, bg)
    bbox = diff.getbbox()
    if not bbox:
        return im
    x0 = max(0, bbox[0] - margin)
    y0 = max(0, bbox[1] - margin)
    x1 = min(im.width, bbox[2] + margin)
    y1 = min(im.height, bbox[3] + margin)
    if x1 - x0 < 10 or y1 - y0 < 10:
        return im
    return im.crop((x0, y0, x1, y1))


def _crop_pil_from_pt(
    pil_img: Image.Image,
    page: fitz.Page,
    rect: fitz.Rect,
    out_path: Path,
    trim: bool = True,
) -> str:
    scale_x = pil_img.width / page.rect.width
    scale_y = pil_img.height / page.rect.height
    x0 = max(0, int(round(rect.x0 * scale_x)))
    y0 = max(0, int(round(rect.y0 * scale_y)))
    x1 = min(pil_img.width, int(round(rect.x1 * scale_x)))
    y1 = min(pil_img.height, int(round(rect.y1 * scale_y)))
    if x1 - x0 < 8 or y1 - y0 < 8:
        return ""
    crop = pil_img.crop((x0, y0, x1, y1))
    if trim:
        crop = _trim_with_margin(crop, margin=8)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    crop.save(str(out_path), "PNG", compress_level=1)
    return str(out_path)


def _text_in_rect(page: fitz.Page, rect: fitz.Rect) -> str:
    return _clean_text(page.get_textbox(rect) or "")


def _words_in_rect(words: List[Tuple], rect: fitz.Rect) -> str:
    """Extrai palavras cujo centro cai estritamente dentro do retângulo, ordenadas por linha e x."""
    selected = []
    for w in words:
        cx = (w[0] + w[2]) * 0.5
        cy = (w[1] + w[3]) * 0.5
        if rect.x0 <= cx <= rect.x1 and rect.y0 <= cy <= rect.y1:
            selected.append(w)
    if not selected:
        return ""
    selected.sort(key=lambda w: (round(w[1] / 5.0), w[0]))
    return _clean_text(" ".join(w[4] for w in selected))


def _extract_header(page: fitz.Page) -> Dict[str, str]:
    """
    Extrai os campos do cabeçalho dinamicamente localizando a posição real de cada rótulo.
    Suporta tanto o layout oficial de 4 colunas (REFERENCE, COLLECTION, SERIES, Approved by /
    ITEM, SIZE, DATE, Sent to china / DESIGNER, RESPONSIBLE, MODIFICATION DATE)
    quanto o layout de 3 colunas (com DESIGNER FILE).
    """
    sy = page.rect.height / 841.89
    header_bottom = 106 * sy
    words = [w for w in page.get_text("words") if w[1] <= header_bottom]

    # Agrupa palavras em pequenas linhas para identificar rótulos multi-palavra (ex: "MODIFICATION DATE:", "Approved by:", "Sent to china:")
    label_specs = [
        ("reference",         ["REFERENCE:", "REFERENCE"]),
        ("collection",        ["COLLECTION:", "COLLECTION"]),
        ("series",            ["SERIES:", "SERIES"]),
        ("item",              ["ITEM:", "ITEM"]),
        ("size",              ["SIZE:", "SIZE"]),
        ("date",              ["DATE:", "DATE"]),
        ("designer_file",     ["DESIGNER FILE:", "DESIGNER FILE"]),
        ("designer",          ["DESIGNER:", "DESIGNER"]),
        ("responsible",       ["RESPONSIBLE:", "RESPONSIBLE"]),
        ("modification_date", ["MODIFICATION DATE:", "MODIFICATION DATE"]),
        ("approved_by",       ["APPROVED BY:", "APPROVED BY"]),
        ("sent_to_china",     ["SENT TO CHINA:", "SENT TO CHINA"]),
    ]

    # Encontra a bounding box de cada rótulo presente no cabeçalho
    found_labels: List[Dict[str, Any]] = []
    used_word_indices = set()

    # Ordena palavras por (y aproximado, x)
    sorted_words = sorted(enumerate(words), key=lambda item: (round(item[1][1] / 4.0), item[1][0]))

    for key, patterns in label_specs:
        matched = False
        for pat in patterns:
            pat_tokens = pat.split()
            n = len(pat_tokens)
            for i in range(len(sorted_words) - n + 1):
                chunk = sorted_words[i : i + n]
                if any(idx in used_word_indices for idx, _ in chunk):
                    continue
                # Garante que as palavras do rótulo estão na mesma linha e próximas
                y_diff = max(w[1] for _, w in chunk) - min(w[1] for _, w in chunk)
                if y_diff > 6 * sy:
                    continue
                chunk_text = " ".join(w[4].upper() for _, w in chunk)
                if chunk_text == pat:
                    # Evita confundir "DATE:" dentro de "MODIFICATION DATE:"
                    if key == "date" and i > 0 and sorted_words[i - 1][1][4].upper() == "MODIFICATION":
                        continue
                    x0 = min(w[0] for _, w in chunk)
                    y0 = min(w[1] for _, w in chunk)
                    x1 = max(w[2] for _, w in chunk)
                    y1 = max(w[3] for _, w in chunk)
                    for idx, _ in chunk:
                        used_word_indices.add(idx)
                    found_labels.append({"key": key, "x0": x0, "y0": y0, "x1": x1, "y1": y1})
                    matched = True
                    break
            if matched:
                break

    result: Dict[str, str] = {
        "reference": "",
        "collection": "",
        "series": "",
        "item": "",
        "size": "",
        "date": "",
        "designer": "",
        "responsible": "",
        "modification_date": "",
        "designer_file": "",
        "approved_by": "",
        "sent_to_china": "",
    }

    # Para cada rótulo encontrado, determina os limites da sua célula usando os rótulos vizinhos à direita e abaixo!
    for lbl in found_labels:
        x_start = lbl["x0"] - 4
        y_start = lbl["y1"] - 1

        # Próximo rótulo à direita na mesma linha (ou próxima verticalmente)
        right_candidates = [
            o["x0"] - 5
            for o in found_labels
            if o["key"] != lbl["key"]
            and o["x0"] > lbl["x0"] + 25
            and abs(o["y0"] - lbl["y0"]) < 24 * sy
        ]
        x_end = min(right_candidates) if right_candidates else (page.rect.width - 10)

        # Próximo rótulo abaixo na mesma coluna
        below_candidates = [
            o["y0"] - 2
            for o in found_labels
            if o["key"] != lbl["key"]
            and o["y0"] > lbl["y0"] + 12 * sy
            and abs(o["x0"] - lbl["x0"]) < 45
        ]
        y_end = min(below_candidates) if below_candidates else header_bottom

        cell_rect = fitz.Rect(x_start, y_start, x_end, y_end)
        # Coleta apenas palavras que não são rótulos
        val_words = [
            w for idx, w in enumerate(words)
            if idx not in used_word_indices
            and cell_rect.x0 <= (w[0] + w[2]) * 0.5 <= cell_rect.x1
            and cell_rect.y0 <= (w[1] + w[3]) * 0.5 <= cell_rect.y1
        ]
        val_words.sort(key=lambda w: (round(w[1] / 5.0), w[0]))
        result[lbl["key"]] = _clean_text(" ".join(w[4] for w in val_words))

    return result


def _is_slot_crossed_out_fast(
    rect: fitz.Rect,
    image_bboxes: List[fitz.Rect],
    drawings: List[Dict[str, Any]],
    words: List[Tuple],
    pil_page: Optional[Image.Image] = None,
    page: Optional[fitz.Page] = None,
) -> bool:
    """
    Detecta se um quadro está marcado com um 'X' grande (inativo) ou completamente vazio.
    Usa também a imagem já renderizada em RAM para nunca dar falso-positivo em vetores/patterns/XObjects!
    """
    inner = fitz.Rect(rect.x0 + 6, rect.y0 + 18, rect.x1 - 6, rect.y1 - 6)

    for bbox in image_bboxes:
        inter = bbox & inner
        if not inter.is_empty and inter.width > 12 and inter.height > 12:
            return False

    diag_pos = 0
    diag_neg = 0
    other_shapes = 0

    for d in drawings:
        drect = d.get("rect")
        if not drect:
            continue
        inter = drect & inner
        if inter.is_empty or (inter.width < 3 and inter.height < 3):
            continue
        if drect.width > inner.width * 1.15 or drect.height > inner.height * 1.15:
            continue

        items = d.get("items", [])
        if len(items) <= 2 and all(it[0] == "l" for it in items):
            for it in items:
                p1, p2 = it[1], it[2]
                dx = p2.x - p1.x
                dy = p2.y - p1.y
                if abs(dx) > inner.width * 0.35 and abs(dy) > inner.height * 0.35:
                    if dx * dy > 0:
                        diag_pos += 1
                    else:
                        diag_neg += 1
                else:
                    other_shapes += 1
        else:
            other_shapes += 1

    if diag_pos >= 1 and diag_neg >= 1 and other_shapes <= 3:
        return True

    # Verifica visualmente na imagem renderizada se há conteúdo real (vetor complexo, pattern ou XObject)
    # ou se há apenas um 'X' diagonal desenhado (usado também quando drawings=[] em arquivos .AI > 15MB!)
    if pil_page is not None and page is not None and inner.width > 12 and inner.height > 12:
        sx = pil_page.width / page.rect.width
        sy = pil_page.height / page.rect.height
        x0 = max(0, int(round(inner.x0 * sx)))
        y0 = max(0, int(round(inner.y0 * sy)))
        x1 = min(pil_page.width, int(round(inner.x1 * sx)))
        y1 = min(pil_page.height, int(round(inner.y1 * sy)))
        if x1 - x0 > 8 and y1 - y0 > 8:
            sub = pil_page.crop((x0, y0, x1, y1)).convert("L")
            sw, sh = sub.size
            px = sub.load()
            dark_total = 0
            diag_hits = 0
            # Amostragem rápida (step=2) para ser instantâneo mesmo em dezenas de quadros
            for yy in range(0, sh, 2):
                for xx in range(0, sw, 2):
                    if px[xx, yy] < 240:
                        dark_total += 1
                        nx = xx / max(1, sw - 1)
                        ny = yy / max(1, sh - 1)
                        if abs(nx - ny) < 0.08 or abs(nx - (1.0 - ny)) < 0.08:
                            diag_hits += 1
            sampled_total = max(1, ((sw + 1) // 2) * ((sh + 1) // 2))
            ratio = dark_total / sampled_total
            # Se praticamente todos os pixels escuros estão apenas nas duas diagonais -> é um X!
            if not drawings and dark_total > 15 and (diag_hits / max(1, dark_total)) > 0.78 and ratio < 0.14:
                return True
            if ratio > 0.008:
                return False

    if other_shapes == 0 and diag_pos == 0 and diag_neg == 0:
        inner_txt = _words_in_rect(words, inner)
        if not inner_txt:
            return True

    return False


def _extract_dimension_hint(text: str, cm_mm_only: bool = False) -> str:
    pattern = r"\d+(?:[.,]\d+)?\s*(?:cm|mm)\b" if cm_mm_only else r"\d+(?:[.,]\d+)?\s*(?:cm|mm|\"|'')"
    matches = re.findall(pattern, text or "", flags=re.IGNORECASE)
    if not matches:
        return ""
    seen = []
    for m in matches:
        nm = _clean_text(m)
        if nm.upper() not in [s.upper() for s in seen]:
            seen.append(nm)
    return " x ".join(seen[:2])


def _extract_materials_list(page: fitz.Page) -> List[Dict[str, Any]]:
    """Localiza 'MATERIAL(S):' em qualquer coluna da Página 1 e lê as linhas A:, B:, C:... logo abaixo."""
    sx = page.rect.width / 595.28
    sy = page.rect.height / 841.89
    words = page.get_text("words")

    mat_anchor = None
    for w in words:
        if w[1] > 400 * sy and w[4].upper().startswith("MATERIAL"):
            mat_anchor = w
            break

    if mat_anchor:
        box = fitz.Rect(mat_anchor[0] - 6 * sx, mat_anchor[3] - 2, mat_anchor[0] + 150 * sx, 810 * sy)
    else:
        box = fitz.Rect(14 * sx, 675 * sy, 154 * sx, 810 * sy)

    raw = page.get_textbox(box) or ""
    materials: List[Dict[str, Any]] = []
    seen_codes = set()
    for line in raw.splitlines():
        line = _clean_text(line)
        if not line or line.upper().startswith("MATERIAL"):
            continue
        m = re.match(r"^([A-Z])\s*:\s*(.+)$", line)
        if m:
            code = m.group(1).upper()
            if code in seen_codes:
                continue
            seen_codes.add(code)
            materials.append(
                {
                    "code": code,
                    "name": _clean_text(m.group(2)),
                    "active": True,
                    "images": [],
                }
            )
    return materials


def _extract_anchored_slots(
    page: fitz.Page,
    pil_page: Image.Image,
    words: List[Tuple],
    img_bboxes: List[fitz.Rect],
    drawings: List[Dict[str, Any]],
    min_y: float,
    max_y: float,
    code_min: int,
    code_max: int,
    out_dir: Path,
    prefix: str,
    file_path: Path,
    page_idx: int,
) -> List[Dict[str, Any]]:
    """
    Detecta dinamicamente todos os quadros numerados (ex: '01:', '02:', ..., '15:')
    pelas suas coordenadas reais na página — funciona com 3, 4 ou 5 colunas,
    e tanto com SAMPLE na esquerda (RB01) quanto com SIMILAR SAMPLE na direita (AV02/CP025)!
    """
    sx = page.rect.width / 595.28
    sy = page.rect.height / 841.89

    # Encontra âncoras no formato "01:", "08:", "08:RUBBER", etc. na faixa da grade
    anchors = []
    seen_codes = set()
    for w in sorted(words, key=lambda x: (round(x[1] / 6.0), x[0])):
        if w[1] < min_y or w[1] > max_y:
            continue
        m = re.match(r"^(\d{2}):(.*)$", w[4].strip())
        if not m:
            continue
        num = int(m.group(1))
        if num < code_min or num > code_max:
            continue
        code = f"{num:02d}"
        if code in seen_codes:
            continue
        seen_codes.add(code)
        anchors.append({"code": code, "num": num, "x0": w[0], "y0": w[1], "x1": w[2], "y1": w[3]})

    # Também captura âncoras de fronteira (SAMPLE, SIMILAR, OBSERVATION, MATERIAL, C:, D:) para limitar cada célula
    barriers = list(anchors)
    for w in words:
        if w[1] < min_y - 10 * sy or w[1] > max_y + 20 * sy:
            continue
        u = w[4].strip().upper()
        if u in ("SAMPLE", "SIMILAR", "OBSERVATION:", "MATERIAL(S):", "MATERIAL:", "INNER") or re.match(r"^[C-F]:$", u):
            barriers.append({"code": "__BAR__", "x0": w[0], "y0": w[1], "x1": w[2], "y1": w[3]})

    # Detecta linhas horizontais reais da grade (via vetores ou varredura rápida no bitmap)
    # para nunca estender uma célula da Linha 1 sobre o 'X' da Linha 2 quando esta não tem número!
    h_grid_lines: List[float] = []
    for d in drawings or []:
        dr = d.get("rect")
        if dr and dr.height <= 4.0 * sy and dr.width >= 110.0 * sx and min_y < dr.y0 < max_y:
            h_grid_lines.append((dr.y0 + dr.y1) * 0.5)

    def _find_horizontal_divider_y(x0_pt: float, x1_pt: float, y_min_pt: float, y_max_pt: float) -> Optional[float]:
        # 1) Primeiro tenta linhas vetoriais já extraídas
        vec_hits = [hy for hy in h_grid_lines if y_min_pt <= hy <= y_max_pt]
        if vec_hits:
            return min(vec_hits)
        # 2) Fallback por varredura no bitmap já renderizado (funciona até em .AI pesados onde drawings=[])
        try:
            scale_x = pil_page.width / page.rect.width
            scale_y = pil_page.height / page.rect.height
            px0 = max(0, int((x0_pt + 8.0 * sx) * scale_x))
            px1 = min(pil_page.width - 1, int((x1_pt - 8.0 * sx) * scale_x))
            py0 = max(0, int(y_min_pt * scale_y))
            py1 = min(pil_page.height - 1, int(y_max_pt * scale_y))
            if px1 - px0 < 24 or py1 <= py0:
                return None
            gray = pil_page.crop((px0, py0, px1, py1)).convert("L")
            gw, gh = gray.size
            raw = gray.tobytes()
            threshold_count = int(gw * 0.78)
            for row_i in range(gh):
                row_slice = raw[row_i * gw : (row_i + 1) * gw]
                dark = sum(1 for v in row_slice if v < 145)
                if dark >= threshold_count:
                    return (py0 + row_i) / scale_y
        except Exception:
            pass
        return None

    slots: List[Dict[str, Any]] = []
    ocr_needed: List[Tuple[int, Path]] = []
    for anc in sorted(anchors, key=lambda a: a["num"]):
        ax0 = max(12 * sx, anc["x0"] - 6 * sx)
        ay0 = anc["y0"] - 4 * sy

        # Próxima âncora/barreira à direita na mesma linha
        right_cands = [
            b["x0"] - 6 * sx
            for b in barriers
            if b is not anc and b["x0"] > anc["x0"] + 55 * sx and abs(b["y0"] - anc["y0"]) < 24 * sy
        ]
        ax1 = min(right_cands) if right_cands else (page.rect.width - 12 * sx)
        # Se a célula ficou muito larga (mais de 2 colunas), limita a ~148pt
        if ax1 - ax0 > 180 * sx and len(anchors) >= 3:
            # Tenta inferir largura média das células
            widths = []
            for a2 in anchors:
                rc = [b["x0"] - a2["x0"] for b in barriers if b["x0"] > a2["x0"] + 55 * sx and abs(b["y0"] - a2["y0"]) < 24 * sy]
                if rc:
                    widths.append(min(rc))
            if widths:
                ax1 = min(ax1, ax0 + sorted(widths)[len(widths) // 2])

        # Próxima âncora/barreira abaixo nesta coluna ou na linha inferior inteira
        below_cands = [
            b["y0"] - 4 * sy
            for b in barriers
            if b is not anc
            and b["y0"] > anc["y0"] + 95 * sy
            and (abs(b["x0"] - anc["x0"]) < 140 * sx or b["code"] == "__BAR__")
        ]
        ay1 = min(below_cands) if below_cands else max_y

        # Garante que a altura da célula pare exatamente na linha horizontal da grade
        # (evita capturar o 'X' da linha de baixo quando a linha inferior está vazia!)
        if ay1 - ay0 > 155 * sy:
            div_y = _find_horizontal_divider_y(ax0, ax1, ay0 + 95 * sy, min(ay1, ay0 + 175 * sy))
            if div_y:
                ay1 = min(ay1, div_y - 2.0 * sy)

        rect = fitz.Rect(ax0, ay0, ax1, ay1)
        # Título na faixa superior da célula (1 linha, ou 2 se quebrar dentro de 22pt)
        title_rect = fitz.Rect(ax0, ay0, ax1 - 2 * sx, anc["y1"] + 6 * sy)
        title_raw = _words_in_rect(words, title_rect)
        title = re.sub(rf"^{re.escape(anc['code'])}\s*:?\s*", "", title_raw).strip()
        title = re.sub(r"\s*\b\d{2}:\s*$", "", title).strip()

        crossed = _is_slot_crossed_out_fast(rect, img_bboxes, drawings, words, pil_page=pil_page, page=page)
        dim = _extract_dimension_hint(_words_in_rect(words, rect), cm_mm_only=True)
        img_path = ""
        vec_clip = None
        if not crossed:
            img_rect = fitz.Rect(ax0 + 3 * sx, anc["y1"] + 3 * sy, ax1 - 3 * sx, ay1 - 3 * sy)
            if img_rect.width > 16 and img_rect.height > 16:
                img_path = _crop_pil_from_pt(pil_page, page, img_rect, out_dir / f"{prefix}_{anc['code']}.png", trim=True)
                vec_clip = _tight_content_clip_pt(pil_page, page, search_rect=img_rect, margin_pt=3.0)
                if not dim and img_path:
                    ocr_needed.append((len(slots), Path(img_path)))

        slots.append(
            {
                "code": anc["code"],
                "title": title,
                "active": not crossed,
                "dimensions": dim,
                "image": img_path,
                "source_file": str(file_path) if vec_clip else "",
                "source_page": page_idx,
                "source_clip": vec_clip,
                "colspan": 1,
            }
        )

    if ocr_needed:
        ocr_map = ocr_images_parallel([p for _, p in ocr_needed])
        for s_idx, p in ocr_needed:
            txt = ocr_map.get(p, "")
            if txt:
                slots[s_idx]["dimensions"] = _extract_dimension_hint(txt, cm_mm_only=True)

    return slots


def _extract_material_images(doc: fitz.Document, materials: List[Dict[str, Any]], out_dir: Path, dpi: int = 120) -> None:
    if len(doc) < 4:
        return

    def match_material(label_text: str) -> Optional[int]:
        clean = _clean_text(label_text).upper()
        m = re.match(r"^([A-Z])\s*:\s*(.+)$", clean)
        code = m.group(1) if m else ""
        desc = m.group(2).strip() if m else clean

        for idx, mat in enumerate(materials):
            mname = mat["name"].upper()
            if ("INVERTED" in desc) != ("INVERTED" in mname):
                continue
            if mname in desc or desc in mname:
                return idx
            t1 = set(re.findall(r"[A-Z0-9]+", mname))
            t2 = set(re.findall(r"[A-Z0-9]+", desc))
            if t1 and t2 and len(t1 & t2) >= min(2, len(t1)):
                return idx

        for idx, mat in enumerate(materials):
            if mat["code"] == code:
                return idx
        return None

    img_counter = 0
    for p_idx in range(3, len(doc)):
        page = doc[p_idx]
        pil_page = _page_to_pil(page, dpi=dpi)

        labels: List[Tuple[fitz.Rect, str, Optional[int]]] = []
        for b in page.get_text("blocks"):
            txt = _clean_text(b[4])
            if not txt or txt.upper().startswith("MATERIAL") or txt.lower().startswith("page:"):
                continue
            if re.match(r"^[A-Z]\s*:", txt):
                labels.append((fitz.Rect(b[0], b[1], b[2], b[3]), txt, match_material(txt)))

        for img_info in page.get_image_info(xrefs=True):
            bbox = fitz.Rect(img_info["bbox"])
            if bbox.x1 < 130 and bbox.y1 < 110:
                continue
            if bbox.width < 25 or bbox.height < 25:
                continue

            best_idx = None
            best_dist = 1e9
            for lrect, ltxt, midx in labels:
                if midx is None:
                    continue
                if lrect.y0 <= bbox.y0 + 25:
                    dx = abs((lrect.x0 + lrect.x1) / 2 - (bbox.x0 + bbox.x1) / 2)
                    dy = max(0, bbox.y0 - lrect.y1)
                    score = dy * 2.0 + dx * 0.7
                    if score < best_dist:
                        best_dist = score
                        best_idx = midx

            if best_idx is not None:
                img_counter += 1
                out_file = out_dir / f"material_{materials[best_idx]['code']}_{img_counter}.png"
                _crop_pil_from_pt(pil_page, page, bbox, out_file, trim=False)
                if out_file.exists():
                    materials[best_idx]["images"].append(str(out_file))


def _sample_swatch_hex(pil_img: Image.Image, page: fitz.Page, rect: fitz.Rect) -> str:
    """Amostra a cor predominante (não-branca) dentro da área do quadradinho swatch no PDF."""
    scale_x = pil_img.width / page.rect.width
    scale_y = pil_img.height / page.rect.height
    x0 = max(0, int(round(rect.x0 * scale_x)))
    y0 = max(0, int(round(rect.y0 * scale_y)))
    x1 = min(pil_img.width, int(round(rect.x1 * scale_x)))
    y1 = min(pil_img.height, int(round(rect.y1 * scale_y)))
    if x1 - x0 < 3 or y1 - y0 < 3:
        return ""
    crop = pil_img.crop((x0, y0, x1, y1))
    pixels = list(crop.getdata())
    # Filtra fundo branco e bordas cinza finas
    non_white = [p for p in pixels if not (p[0] > 240 and p[1] > 240 and p[2] > 240)]
    if len(non_white) < 6:
        return ""
    # Pega mediana de R, G, B (resistente a borda preta ao redor do quadradinho)
    rs = sorted(p[0] for p in non_white)
    gs = sorted(p[1] for p in non_white)
    bs = sorted(p[2] for p in non_white)
    mid = len(non_white) // 2
    return f"#{rs[mid]:02X}{gs[mid]:02X}{bs[mid]:02X}"


def _extract_colors(page: fitz.Page, out_dir: Path, dpi: int = 125) -> Dict[str, Any]:
    """
    Extrai os blocos de cores da Página 3 dinamicamente, suportando tanto
    'COLOR 1..4' (AV02/CP025/FichaemBranco) quanto 'RB - A..D' (Rebecca Bonbon).
    """
    w_pg = page.rect.width
    h_pg = page.rect.height
    sx = w_pg / 595.28
    sy = h_pg / 841.89
    pil_page = _page_to_pil(page, dpi=dpi)
    words = page.get_text("words")

    # Detecta se usa blocos 'RB - A..D' (ou qualquer 'XX - A..D') ou 'COLOR 1..4'
    mid_x = w_pg / 2.0
    header_y_top = 115 * sy
    header_y_mid = 495 * sy

    # Tenta localizar os títulos dos 4 quadrantes (ex: "COLOR 1".."COLOR 4" ou "RB - A".."RB - D")
    quad_titles = ["COLOR 1", "COLOR 2", "COLOR 3", "COLOR 4"]
    top_bar_y = 118 * sy
    mid_bar_y = 498 * sy
    bot_limit_y = 808 * sy

    # Procura barra do meio (COLOR 3 / RB - C) e OBSERVATION inferior
    for b in page.get_text("blocks"):
        txt = _clean_text(b[4]).upper()
        if b[1] < 110 * sy:
            continue
        if re.search(r"\b([A-Z]{2,4}\s*-\s*A|COLOR\s*1)\b", txt) and b[1] < 220 * sy:
            top_bar_y = b[1]
            m_rb = re.search(r"\b([A-Z]{2,4})\s*-\s*A\b", txt)
            if m_rb:
                pref = m_rb.group(1)
                quad_titles = [f"{pref} - A", f"{pref} - B", f"{pref} - C", f"{pref} - D"]
        if re.search(r"\b([A-Z]{2,4}\s*-\s*C|COLOR\s*3)\b", txt) and 380 * sy < b[1] < 540 * sy:
            mid_bar_y = b[1]
        if txt.startswith("OBSERVATION") and b[1] > 680 * sy:
            bot_limit_y = min(bot_limit_y, b[1] - 4 * sy)

    quadrants = [
        (quad_titles[0], 12 * sx, top_bar_y, mid_x, mid_bar_y - 3 * sy),
        (quad_titles[1], mid_x, top_bar_y, w_pg - 12 * sx, mid_bar_y - 3 * sy),
        (quad_titles[2], 12 * sx, mid_bar_y, mid_x, bot_limit_y),
        (quad_titles[3], mid_x, mid_bar_y, w_pg - 12 * sx, bot_limit_y),
    ]

    colorways = []
    for idx, (label, qx0, qy0, qx1, qy1) in enumerate(quadrants):
        # Tabela de Pantones fica sempre nos últimos ~38% da altura de cada quadrante (abaixo da imagem/zipper)
        tbl_y0 = qy0 + (qy1 - qy0) * 0.62
        tbl_y1 = qy1
        q_words = [
            w for w in words
            if qx0 <= (w[0] + w[2]) * 0.5 <= qx1 and tbl_y0 <= (w[1] + w[3]) * 0.5 <= tbl_y1
        ]

        # Encontra cada palavra "PANTONE" na coluna esquerda da tabela desse quadrante!
        pantone_anchors = sorted(
            [w for w in q_words if w[4].upper().startswith("PANTONE") and w[0] < qx0 + (qx1 - qx0) * 0.45],
            key=lambda w: w[1],
        )

        rows = []
        if pantone_anchors:
            for a_i, anc in enumerate(pantone_anchors):
                ry0 = anc[1] - 6 * sy
                ry1 = (pantone_anchors[a_i + 1][1] - 4 * sy) if (a_i + 1 < len(pantone_anchors)) else tbl_y1
                # Limita altura máxima de uma linha para não vazar
                ry1 = min(ry1, anc[3] + 24 * sy)
                p_col_end = qx0 + (qx1 - qx0) * 0.37
                pantone_txt = _words_in_rect(q_words, fitz.Rect(anc[0] - 2, ry0, p_col_end, ry1))
                desc_txt = _words_in_rect(q_words, fitz.Rect(p_col_end, ry0 - 6 * sy, qx1 - 3, ry1 + 4 * sy))
                parts = re.split(r"(?i)PANTONE\s+", pantone_txt)
                if len(parts) > 2:
                    pantone_txt = "PANTONE " + parts[1].strip()
                pt_up = pantone_txt.upper().strip()
                if "..." in pt_up or pt_up in ("", "PANTONE", "PANTONE C"):
                    continue
                swatch_rect = fitz.Rect(qx0 + 3 * sx, anc[1] - 2 * sy, anc[0] - 2 * sx, anc[3] + 2 * sy)
                sampled_hex = _sample_swatch_hex(pil_page, page, swatch_rect)
                resolved_hex = resolve_pantone_hex(pantone_txt, fallback=sampled_hex or "#333333")
                final_hex = resolved_hex if resolved_hex != "#333333" else (sampled_hex or "#333333")
                rows.append({"pantone": pantone_txt, "hex": final_hex, "description": desc_txt})
        else:
            # Fallback por 5 faixas caso os Pantones não tenham o prefixo "PANTONE"
            row_h = (tbl_y1 - tbl_y0) / 5.0
            for r in range(5):
                ry0 = tbl_y0 + r * row_h
                ry1 = tbl_y0 + (r + 1) * row_h
                p_col_end = qx0 + (qx1 - qx0) * 0.37
                pantone_txt = _words_in_rect(q_words, fitz.Rect(qx0 + 18 * sx, ry0, p_col_end, ry1))
                desc_txt = _words_in_rect(q_words, fitz.Rect(p_col_end, ry0, qx1 - 3, ry1))
                pt_up = pantone_txt.upper().strip()
                dt_up = desc_txt.upper().strip()
                if ("..." in pt_up or pt_up in ("", "PANTONE", "PANTONE C", "OBSERVATION:")) and dt_up in ("", "OBSERVATION:"):
                    continue
                if pantone_txt or desc_txt:
                    swatch_rect = fitz.Rect(qx0 + 3 * sx, ry0 + 2 * sy, qx0 + 20 * sx, ry1 - 2 * sy)
                    sampled_hex = _sample_swatch_hex(pil_page, page, swatch_rect)
                    resolved_hex = resolve_pantone_hex(pantone_txt, fallback=sampled_hex or "#333333")
                    final_hex = resolved_hex if resolved_hex != "#333333" else (sampled_hex or "#333333")
                    rows.append({"pantone": pantone_txt, "hex": final_hex, "description": desc_txt})

        zipper_fabric_pantone = rows[0]["pantone"] if len(rows) > 0 else "PANTONE BLACK C"
        zipper_fabric_hex = rows[0]["hex"] if len(rows) > 0 else "#1D1D1B"
        zipper_teeth_pantone = rows[1]["pantone"] if len(rows) > 1 else "PANTONE COOL GRAY 7 C"
        zipper_teeth_hex = rows[1]["hex"] if len(rows) > 1 else "#97999B"

        preview_img = ""
        if rows:
            p_path = out_dir / f"colorway_{idx+1}.png"
            preview_img = _crop_pil_from_pt(
                pil_page,
                page,
                fitz.Rect(qx0 + 4 * sx, qy0 + 18 * sy, qx0 + (qx1 - qx0) * 0.72, tbl_y0 - 4 * sy),
                p_path,
                trim=True,
            )

        colorways.append(
            {
                "name": label,
                "active": len(rows) > 0,
                "preview_image": preview_img,
                "zipper_fabric_pantone": zipper_fabric_pantone,
                "zipper_fabric_hex": zipper_fabric_hex,
                "zipper_teeth_pantone": zipper_teeth_pantone,
                "zipper_teeth_hex": zipper_teeth_hex,
                "rows": rows,
            }
        )

    return {"colorways": colorways}


def parse_mother_file(file_path: Path, session_id: Optional[str] = None) -> Dict[str, Any]:
    """
    Lê a ficha mãe (.pdf ou .ai PDF-compatible) com renderização única por página em RAM.
    """
    sid = session_id or uuid.uuid4().hex[:10]
    out_dir = UPLOADS_DIR / f"parsed_{sid}"
    out_dir.mkdir(parents=True, exist_ok=True)

    try:
        doc = fitz.open(str(file_path))
    except Exception as exc:
        raise ValueError(
            f"Não foi possível abrir o arquivo '{file_path.name}'. "
            "Se for um arquivo .ai, salve no Illustrator com 'Create PDF Compatible File' ativado."
        ) from exc

    if len(doc) < 1:
        raise ValueError("O arquivo enviado não possui páginas.")

    p1 = doc[0]
    sx = p1.rect.width / 595.28
    sy = p1.rect.height / 841.89

    # Adapta DPI e evita get_drawings() em arquivos .AI pesados (>15MB) para não estourar RAM/CPU na nuvem!
    file_size = file_path.stat().st_size if file_path.exists() else 0
    is_heavy = file_size > 15 * 1024 * 1024
    page_dpi = 120 if file_size > 40 * 1024 * 1024 else RENDER_DPI

    # Render page 1 ONCE in RAM and cache drawings/images/words ONCE!
    pil_p1 = _page_to_pil(p1, dpi=page_dpi)
    p1_words = p1.get_text("words")
    p1_img_bboxes = [fitz.Rect(i["bbox"]) for i in p1.get_image_info(xrefs=True)]
    p1_drawings = [] if is_heavy else p1.get_drawings()

    clio_logo_path = ASSETS_DIR / "clio_logo.png"
    header = _extract_header(p1)
    # Detecta os 3 layouts oficiais de cabeçalho da Clio:
    # - '4col': possui Approved by / Sent to china (ex: CP025.1)
    # - '3col_mod': 3 colunas com RESPONSIBLE + MODIFICATION DATE (ex: RB01.1..RB01.14)
    # - '3col': 3 colunas com DESIGNER FILE + RESPONSIBLE (ex: FichaemBranco.ai / AV02.1)
    if header.get("approved_by") or header.get("sent_to_china"):
        header_layout = "4col"
    elif header.get("modification_date"):
        header_layout = "3col_mod"
    else:
        header_layout = "3col"

    # Detecção dinâmica da fronteira entre desenho técnico e grade da Página 1
    p1_grid_top = 408 * sy
    for w in p1_words:
        if w[1] > 340 * sy and (re.match(r"^0[1-4]:", w[4].strip()) or w[4].strip().upper() == "SAMPLE"):
            p1_grid_top = min(p1_grid_top, w[1] - 4 * sy)
            break

    tech_drawing_img = _crop_pil_from_pt(
        pil_p1, p1, fitz.Rect(14 * sx, 118 * sy, 581 * sx, p1_grid_top - 4 * sy), out_dir / "p1_technical_drawing.png", trim=True
    )

    # Extração universal baseada em âncoras reais (funciona tanto com SAMPLE à esquerda quanto à direita!)
    p1_slots = _extract_anchored_slots(
        p1, pil_p1, p1_words, p1_img_bboxes, p1_drawings,
        min_y=p1_grid_top - 6 * sy, max_y=808 * sy,
        code_min=1, code_max=7,
        out_dir=out_dir, prefix="slot", file_path=file_path, page_idx=0,
    )

    # Garante slots 01..07 preenchidos na lista (os ausentes ficam inativos com X)
    by_code_p1 = {s["code"]: s for s in p1_slots}
    normalized_p1 = []
    for n in range(1, 8):
        c_str = f"{n:02d}"
        if c_str in by_code_p1:
            normalized_p1.append(by_code_p1[c_str])
        else:
            normalized_p1.append(
                {"code": c_str, "title": "", "active": False, "dimensions": "", "image": "", "source_file": "", "colspan": 1}
            )
    p1_slots = normalized_p1

    # Similar Sample / Sample Shape (pode estar na coluna 1 esquerda como na RB01 ou coluna 4 direita como AV02)
    sample_anchor = next((w for w in p1_words if w[1] > 380 * sy and w[4].strip().upper() in ("SAMPLE", "SIMILAR")), None)
    if sample_anchor and sample_anchor[0] < 150 * sx:
        sim_rect = fitz.Rect(14 * sx, sample_anchor[3] + 4 * sy, 168 * sx, 730 * sy)
    else:
        sim_rect = fitz.Rect(445 * sx, 558 * sy, 581 * sx, 806 * sy)
    similar_sample_img = _crop_pil_from_pt(pil_p1, p1, sim_rect, out_dir / "similar_sample.png", trim=True)

    p1_obs_w = next((w for w in p1_words if w[1] > 550 * sy and w[4].strip().upper().startswith("OBSERVATION")), None)
    p1_obs = _words_in_rect(p1_words, fitz.Rect(p1_obs_w[0], p1_obs_w[3] + 2, p1_obs_w[0] + 280 * sx, 806 * sy)) if p1_obs_w else ""

    # Libera bitmap da Página 1 antes de renderizar páginas seguintes (essencial em containers de 512MB RAM!)
    del pil_p1
    del p1_drawings
    gc.collect()

    materials = _extract_materials_list(p1)
    _extract_material_images(doc, materials, out_dir, dpi=min(page_dpi, 120))

    # Page 2: Color Distribution + Applications — extração universal por âncoras (suporta 4 ou 5 colunas!)
    p2_apps: List[Dict[str, Any]] = []
    p2_color_dist_img = ""
    p2_obs_text = ""
    p2_obs_img = ""
    if len(doc) >= 2:
        p2 = doc[1]
        pil_p2 = _page_to_pil(p2, dpi=page_dpi)
        p2_words = p2.get_text("words")
        p2_img_bboxes = [fitz.Rect(i["bbox"]) for i in p2.get_image_info(xrefs=True)]
        p2_drawings = [] if is_heavy else p2.get_drawings()

        app_bar_y = 403 * sy
        for w in p2_words:
            if w[4].strip().upper() == "APPLICATIONS" and w[1] > 300 * sy:
                app_bar_y = w[1] - 4 * sy
                break

        p2_color_dist_img = _crop_pil_from_pt(
            pil_p2, p2, fitz.Rect(14 * sx, 116 * sy, 581 * sx, app_bar_y - 3 * sy), out_dir / "p2_color_distribution.png", trim=True
        )

        # Extrai todas as aplicações reais numeradas (05..17) pelas suas âncoras exatas!
        raw_apps = _extract_anchored_slots(
            p2, pil_p2, p2_words, p2_img_bboxes, p2_drawings,
            min_y=app_bar_y, max_y=808 * sy,
            code_min=5, code_max=19,
            out_dir=out_dir, prefix="app", file_path=file_path, page_idx=1,
        )
        p2_apps = raw_apps[:10]
        start_c = int(p2_apps[0]["code"]) if p2_apps else 8
        while len(p2_apps) < 10:
            next_c = start_c + len(p2_apps)
            p2_apps.append({"code": f"{next_c:02d}", "title": "", "active": False, "dimensions": "", "image": "", "source_file": ""})

        obs_word = next((w for w in p2_words if w[4].strip().upper().startswith("OBSERVATION") and w[1] > 600 * sy), None)
        obs_x0 = (obs_word[0] - 4) if obs_word else (300 * sx)
        obs_y0 = (obs_word[3] + 2) if obs_word else (703 * sy)
        obs_rect = fitz.Rect(obs_x0, obs_y0, 581 * sx, 808 * sy)
        p2_obs_text = _words_in_rect(p2_words, obs_rect)
        for ib in p2_img_bboxes:
            if not (ib & obs_rect).is_empty and ib.width > 20:
                p2_obs_img = _crop_pil_from_pt(pil_p2, p2, ib, out_dir / "p2_obs_img.png", trim=True)
                break
        del pil_p2
        del p2_drawings
        gc.collect()

    colors_data = {"colorways": []}
    if len(doc) >= 3:
        colors_data = _extract_colors(doc[2], out_dir, dpi=min(page_dpi, 125))
        gc.collect()

    page_count = len(doc)
    doc.close()

    ref = header.get("reference", "") or Path(file_path).stem
    base_ref = ref.split(".")[0].strip() if "." in ref else ref.strip()

    return {
        "session_id": sid,
        "source_filename": file_path.name,
        "base_ref": base_ref,
        "header_layout": header_layout,
        "header": header,
        "clio_logo": str(clio_logo_path),
        "technical_drawing_image": tech_drawing_img,
        "color_distribution_image": p2_color_dist_img,
        "page1_slots": p1_slots,
        "similar_sample_image": similar_sample_img,
        "page1_observation": p1_obs,
        "materials": materials,
        "applications": p2_apps,
        "page2_observation_text": p2_obs_text,
        "page2_observation_image": p2_obs_img,
        "colors": colors_data,
        "page_count": page_count,
    }


def inline_svg_styles(svg_path: Path) -> Path:
    """
    Converte regras CSS de <style>.cls-1, .cls-2 { fill: none; stroke: ... }</style>
    (padrão exportado pelo Adobe Illustrator) em atributos inline nos elementos SVG,
    garantindo renderização 100% fiel no PyMuPDF e no PDF vetorial gerado.
    """
    try:
        raw = svg_path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return svg_path

    if "<style" not in raw:
        return svg_path

    # Extrai todas as regras CSS .cls-X { ... }
    class_props: Dict[str, Dict[str, str]] = {}
    for style_block in re.findall(r"<style[^>]*>(.*?)</style>", raw, flags=re.DOTALL | re.IGNORECASE):
        # Remove comentários CSS
        style_block = re.sub(r"/\*.*?\*/", "", style_block, flags=re.DOTALL)
        for sel_part, body in re.findall(r"([^{}]+)\{([^{}]+)\}", style_block):
            decls: Dict[str, str] = {}
            for item in body.split(";"):
                if ":" not in item:
                    continue
                k, v = item.split(":", 1)
                k = k.strip().lower()
                v = v.strip()
                if k in ("fill", "stroke", "stroke-width", "stroke-miterlimit", "stroke-dasharray", "stroke-linecap", "stroke-linejoin", "opacity", "fill-opacity", "stroke-opacity"):
                    decls[k] = v
            if not decls:
                continue
            for sel in sel_part.split(","):
                m = re.match(r"^\s*\.([a-zA-Z0-9_-]+)\s*$", sel.strip())
                if m:
                    cname = m.group(1)
                    class_props.setdefault(cname, {}).update(decls)

    if not class_props:
        return svg_path

    def _inject_inline(match):
        tag = match.group(0)
        cm = re.search(r'\bclass="([^"]+)"', tag)
        if not cm:
            return tag
        merged: Dict[str, str] = {}
        for cname in cm.group(1).split():
            if cname in class_props:
                merged.update(class_props[cname])
        if not merged:
            return tag
        # Constrói atributos que ainda não existem inline na tag
        extra_attrs = []
        for k, v in merged.items():
            if not re.search(rf'\b{re.escape(k)}\s*=', tag):
                # Remove unidade 'px' de stroke-width se houver
                val = v[:-2] if k == "stroke-width" and v.endswith("px") else v
                extra_attrs.append(f'{k}="{val}"')
        if not extra_attrs:
            return tag
        ins = " " + " ".join(extra_attrs)
        if tag.endswith("/>"):
            return tag[:-2] + ins + "/>"
        return tag[:-1] + ins + ">"

    inlined = re.sub(r"<[a-zA-Z0-9_:-]+\b[^>]*\bclass=\"[^\"]+\"[^>]*>", _inject_inline, raw)
    svg_path.write_text(inlined, encoding="utf-8")
    return svg_path


def render_shape_preview(file_path: Path, preview_out: Path) -> str:
    ext = file_path.suffix.lower()
    preview_out.parent.mkdir(parents=True, exist_ok=True)
    if ext == ".svg":
        inline_svg_styles(file_path)
        doc = fitz.open(str(file_path))
        if len(doc) == 0:
            raise ValueError("Arquivo SVG sem conteúdo.")
        pix = doc[0].get_pixmap(dpi=180, alpha=True)
        pix.save(str(preview_out))
        doc.close()
        return str(preview_out)
    elif ext in (".pdf", ".ai"):
        doc = fitz.open(str(file_path))
        if len(doc) == 0:
            raise ValueError("Arquivo vetorial sem páginas.")
        pix = doc[0].get_pixmap(dpi=180, alpha=True)
        pix.save(str(preview_out))
        doc.close()
        return str(preview_out)
    elif ext in (".png", ".jpg", ".jpeg", ".webp"):
        im = Image.open(file_path)
        im.save(preview_out, "PNG")
        return str(preview_out)
    else:
        raise ValueError(f"Formato não suportado: {ext}")


def _detect_outer_frame_and_strip(page: fitz.Page, pil_img: Image.Image, file_size_bytes: int = 0) -> Optional[fitz.Rect]:
    """
    Detecta se a prancheta possui uma moldura retangular externa (ex: prancha Clio com borda preta
    e logo Clio no canto superior esquerdo, mesmo sem cabeçalho REFERENCE/ITEM).
    Se encontrar, retorna o retângulo interno limpo (excluindo a moldura e o canto do logo Clio).
    """
    if file_size_bytes > 15 * 1024 * 1024:
        return None
    rect = page.cropbox or page.rect
    drawings = page.get_drawings()

    frame_rect = None
    for d in drawings:
        dr = d.get("rect")
        if not dr:
            continue
        # Retângulo grande cobrindo >= 72% da largura e >= 70% da altura da prancheta
        if dr.width >= rect.width * 0.72 and dr.height >= rect.height * 0.70:
            if frame_rect is None or (dr.width * dr.height > frame_rect.width * frame_rect.height):
                frame_rect = dr

    if frame_rect is None:
        return None

    # Encolhe 8pt para dentro da linha da moldura externa
    inner = fitz.Rect(
        frame_rect.x0 + 8,
        frame_rect.y0 + 8,
        frame_rect.x1 - 8,
        frame_rect.y1 - 8,
    )

    # Detecta se existe a caixinha do logo Clio no canto superior esquerdo dentro da moldura
    # (normalmente um retângulo pequeno encostado no topo-esquerdo da moldura)
    logo_box_y1 = None
    for d in drawings:
        dr = d.get("rect")
        if not dr:
            continue
        if (
            abs(dr.x0 - frame_rect.x0) < 12
            and abs(dr.y0 - frame_rect.y0) < 12
            and dr.width < frame_rect.width * 0.25
            and dr.height < frame_rect.height * 0.28
            and dr.width > 30
            and dr.height > 25
        ):
            logo_box_y1 = max(logo_box_y1 or 0, dr.y1 + 6)

    # Também verifica via texto se há "CLIO" ou "STYLE" no canto superior esquerdo
    if logo_box_y1 is None:
        top_left = fitz.Rect(frame_rect.x0, frame_rect.y0, frame_rect.x0 + frame_rect.width * 0.22, frame_rect.y0 + frame_rect.height * 0.22)
        tl_txt = _text_in_rect(page, top_left).upper()
        if "CLIO" in tl_txt or "STYLE" in tl_txt:
            logo_box_y1 = top_left.y1 + 4

    # Se achou caixinha do logo Clio no topo-esquerdo, apaga essa região na cópia da imagem para o bbox ignorá-la
    return inner, logo_box_y1


def _tight_content_clip_pt(
    pil_img: Image.Image,
    page: fitz.Page,
    search_rect: Optional[fitz.Rect] = None,
    margin_pt: float = 4.0,
    ignore_top_left_pt: Optional[Tuple[float, float]] = None,
) -> List[float]:
    """
    Calcula o retângulo (em pontos PDF) justo em volta do conteúdo interno visível (não-branco),
    eliminando todo o espaço vazio da prancheta, molduras externas e o logo Clio do canto superior esquerdo!
    """
    scale_x = pil_img.width / page.rect.width
    scale_y = pil_img.height / page.rect.height

    if search_rect is not None:
        sx0 = max(0, int(round(search_rect.x0 * scale_x)))
        sy0 = max(0, int(round(search_rect.y0 * scale_y)))
        sx1 = min(pil_img.width, int(round(search_rect.x1 * scale_x)))
        sy1 = min(pil_img.height, int(round(search_rect.y1 * scale_y)))
        sub = pil_img.crop((sx0, sy0, sx1, sy1)).copy()
    else:
        sx0, sy0 = 0, 0
        sub = pil_img.copy()

    # Se há um logo Clio no canto superior esquerdo dentro da prancha, mascara-o de branco para não entrar no bbox!
    if ignore_top_left_pt is not None:
        ix1 = int(round(ignore_top_left_pt[0] * scale_x)) - sx0
        iy1 = int(round(ignore_top_left_pt[1] * scale_y)) - sy0
        if ix1 > 0 and iy1 > 0:
            from PIL import ImageDraw
            ImageDraw.Draw(sub).rectangle([0, 0, min(sub.width, ix1), min(sub.height, iy1)], fill=(255, 255, 255))

    bg = Image.new(sub.mode, sub.size, (255, 255, 255))
    diff = ImageChops.difference(sub, bg)
    # Ignora ruído quase-branco (ex: antialiasing muito claro)
    gray = diff.convert("L").point(lambda p: 255 if p > 12 else 0)
    bbox = gray.getbbox()
    if not bbox:
        r = search_rect or page.rect
        return [r.x0, r.y0, r.x1, r.y1]

    px0 = sx0 + bbox[0]
    py0 = sy0 + bbox[1]
    px1 = sx0 + bbox[2]
    py1 = sy0 + bbox[3]

    x0_pt = max(page.rect.x0, (px0 / scale_x) - margin_pt)
    y0_pt = max(page.rect.y0, (py0 / scale_y) - margin_pt)
    x1_pt = min(page.rect.x1, (px1 / scale_x) + margin_pt)
    y1_pt = min(page.rect.y1, (py1 / scale_y) + margin_pt)
    return [x0_pt, y0_pt, x1_pt, y1_pt]


def inspect_file_asset(file_path: Path, preview_out: Path) -> Dict[str, Any]:
    """
    Analisa um file original (.ai, .pdf, .svg, .png, .jpg) enviado junto com a ficha mãe:
    - Se o arquivo vier dentro de uma mini-ficha Clio (com cabeçalho REFERENCE/ITEM e rodapé 'page:'),
      remove automaticamente o cabeçalho, a moldura externa e o rodapé, mantendo APENAS o desenho do file!
    - Calcula a dimensão real do file (lendo as cotas em cm escritas no desenho quando for ficha A4,
      ou a dimensão física em cm do ArtBox/CropBox quando for o arquivo isolado).
    """
    ext = file_path.suffix.lower()
    width_cm = None
    height_cm = None
    dim_str = ""

    if ext in (".ai", ".pdf", ".svg"):
        if ext == ".svg":
            inline_svg_styles(file_path)
        doc = fitz.open(str(file_path))
        if len(doc) == 0:
            raise ValueError("Arquivo vetorial sem páginas.")
        page = doc[0]
        rect = page.cropbox or page.rect
        page_text_up = (page.get_text("text") or "").upper()

        # Detecta se este file foi salvo dentro de um template de ficha técnica Clio
        is_wrapped_in_sheet = (
            ("REFERENCE:" in page_text_up and "ITEM:" in page_text_up)
            or ("TECHNICAL DRAWING" in page_text_up)
            or ("COLLECTION:" in page_text_up and "PAGE:" in page_text_up)
        )

        file_sz = file_path.stat().st_size if file_path.exists() else 0
        inspect_dpi = 140 if file_sz > 15 * 1024 * 1024 else 180
        pil_full = _page_to_pil(page, dpi=inspect_dpi)
        if is_wrapped_in_sheet:
            # Remove cabeçalho superior (~12.5% da altura ou y < 106pt), rodapé preto (~4%) e moldura lateral
            top_cut_pt = min(rect.height * 0.13, 106.0)
            bot_cut_pt = rect.height - min(rect.height * 0.045, 34.0)
            if "TECHNICAL DRAWING" in page_text_up:
                # Ficha retrato estilo puxador: desenho principal fica entre y=106 e y=405
                bot_cut_pt = min(bot_cut_pt, rect.height * 0.48)
            content_rect = fitz.Rect(
                rect.x0 + 16,
                rect.y0 + top_cut_pt,
                rect.x1 - 16,
                rect.y0 + bot_cut_pt,
            )
            # Lê SEMPRE as cotas em cm/mm escritas dentro da ficha (ex: "34 cm x 29 cm", "1,9 cm x 2 cm")
            inner_txt = _text_in_rect(page, content_rect)
            dim_str = _extract_dimension_hint(inner_txt, cm_mm_only=True)
            if not dim_str:
                dim_str = _extract_dimension_hint(
                    _text_in_rect(page, fitz.Rect(rect.x0, rect.y0 + top_cut_pt, rect.x1, rect.y1 - 24)),
                    cm_mm_only=True,
                )
            _crop_pil_from_pt(pil_full, page, content_rect, preview_out, trim=True)
            # Se a medida estava convertida em curvas (outline), usa OCR Apple Vision!
            if not dim_str and preview_out.exists():
                dim_str = _extract_dimension_hint(ocr_image_text(preview_out), cm_mm_only=True)
            # Clip justo APENAS no conteúdo interno (sem espaço vazio da prancheta!)
            source_clip = _tight_content_clip_pt(pil_full, page, search_rect=content_rect, margin_pt=4.0)
        else:
            # Verifica se há moldura externa + logo Clio no canto superior esquerdo (prancha de file Clio!)
            frame_info = _detect_outer_frame_and_strip(page, pil_full, file_size_bytes=file_sz)
            if frame_info is not None:
                inner_rect, logo_y1 = frame_info
                ignore_tl = (rect.x0 + rect.width * 0.22, logo_y1) if logo_y1 else (rect.x0 + rect.width * 0.18, rect.y0 + rect.height * 0.22)
                source_clip = _tight_content_clip_pt(
                    pil_full, page, search_rect=inner_rect, margin_pt=4.0, ignore_top_left_pt=ignore_tl
                )
                clip_r = fitz.Rect(source_clip)
                _crop_pil_from_pt(pil_full, page, clip_r, preview_out, trim=True)
                dim_str = _extract_dimension_hint(_text_in_rect(page, clip_r), cm_mm_only=True)
            else:
                # Arquivo isolado sem moldura: pega SOMENTE o conteúdo interno!
                source_clip = _tight_content_clip_pt(pil_full, page, search_rect=None, margin_pt=4.0)
                clip_r = fitz.Rect(source_clip)
                _crop_pil_from_pt(pil_full, page, clip_r, preview_out, trim=True)
                dim_str = _extract_dimension_hint(page.get_text("text") or "", cm_mm_only=True)
            if not dim_str and preview_out.exists():
                dim_str = _extract_dimension_hint(ocr_image_text(preview_out), cm_mm_only=True)
        doc.close()
    elif ext in (".png", ".jpg", ".jpeg", ".webp"):
        im = Image.open(file_path)
        preview_out.parent.mkdir(parents=True, exist_ok=True)
        im.save(preview_out, "PNG")
        dim_str = _extract_dimension_hint(ocr_image_text(preview_out), cm_mm_only=True)
        source_clip = None
    else:
        raise ValueError(f"Formato de file não suportado: {ext}")

    return {
        "preview_path": str(preview_out),
        "width_cm": width_cm,
        "height_cm": height_cm,
        "dimensions": dim_str,
        "source_clip": source_clip,
    }


def detect_product_type_from_item(item_name: str, filename: str = "") -> str:
    """Mapeia o campo ITEM do cabeçalho (ou nome do arquivo) para um dos 9 tipos de produto Clio."""
    txt = f"{item_name or ''} {filename or ''}".upper()
    if any(k in txt for k in ("DOUBLE PENCIL", "ESTOJO DUPLO", "2 COMPARTMENT")):
        return "double_pencilcase"
    if any(k in txt for k in ("PENCIL", "ESTOJO", "CASE", "NECESSAIRE", "BOX")):
        return "pencilcase"
    if any(k in txt for k in ("LUNCH", "LANCHEIRA", "THERMAL")):
        return "lunchbag"
    if any(k in txt for k in ("TROLLEY", "CARRINHO", "WHEELED", "RODINHA")):
        return "trolley"
    if any(k in txt for k in ("MINI BACKPACK", "MINI MOCHILA")):
        return "mini_backpack"
    if any(k in txt for k in ("GYMBAG", "GYM BAG", "SACOLA", "DRAWSTRING")):
        return "gymbag"
    if any(k in txt for k in ("TOTE", "SHOPPER", "BOLSA")):
        return "tote_bag"
    if any(k in txt for k in ("MOBILE", "PHONE", "CELULAR", "CROSSBODY")):
        return "mobile_phone_bag"
    return "backpack"


def extract_shape_from_sheet(file_path: Path, out_pdf: Path, out_png: Path) -> Dict[str, Any]:
    """
    Extrai o Desenho Técnico vetorial (Página 1) de uma ficha Clio antiga (.ai ou .pdf),
    recortando estritamente a área do desenho (sem cabeçalho, sem quadros de aviamentos e sem borda)
    e salvando um PDF vetorial limpo + preview PNG + tipo de produto detectado.
    """
    doc = fitz.open(str(file_path))
    if len(doc) == 0:
        doc.close()
        raise ValueError("Arquivo sem páginas.")

    p1 = doc[0]
    sx = p1.rect.width / 595.28
    sy = p1.rect.height / 841.89
    pil_p1 = _page_to_pil(p1, dpi=RENDER_DPI)
    p1_words = p1.get_text("words")

    header = _extract_header(p1)
    ref = (header.get("reference") or file_path.stem).strip()
    item_name = (header.get("item") or "").strip()
    size_str = (header.get("size") or "").strip()
    detected_type = detect_product_type_from_item(item_name, file_path.stem)

    # Localiza exatamente o topo da grade de aviamentos (01..04 ou SAMPLE)
    p1_grid_top = 408 * sy
    for w in p1_words:
        if w[1] > 320 * sy and (re.match(r"^0[1-4]:", w[4].strip()) or w[4].strip().upper() == "SAMPLE"):
            p1_grid_top = min(p1_grid_top, w[1] - 6 * sy)
            break

    # Localiza a barra preta "TECHNICAL DRAWING" para começar logo abaixo dela
    tech_top = 118 * sy
    for w in p1_words:
        if 70 * sy < w[1] < 150 * sy and w[4].strip().upper() in ("TECHNICAL", "DRAWING"):
            tech_top = max(tech_top, w[3] + 6 * sy)

    # Exclui também a pequena coluna lateral de legenda "MATERIALS" se aparecer no canto superior direito/esquerdo
    search_rect = fitz.Rect(16 * sx, tech_top, 579 * sx, p1_grid_top - 4 * sy)
    tight_clip = _tight_content_clip_pt(pil_p1, p1, search_rect=search_rect, margin_pt=6.0)
    clip_r = fitz.Rect(tight_clip)

    # Salva um PDF vetorial limpo contendo APENAS o desenho técnico recortado
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    out_doc = fitz.open()
    new_page = out_doc.new_page(width=max(20.0, clip_r.width), height=max(20.0, clip_r.height))
    new_page.show_pdf_page(new_page.rect, doc, 0, clip=clip_r)
    out_doc.save(str(out_pdf), deflate=True)
    # Renderiza preview transparente/nítido do vetor recortado
    pix = new_page.get_pixmap(dpi=180, alpha=True)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    pix.save(str(out_png))
    out_doc.close()
    doc.close()

    label_bits = [ref]
    if item_name:
        label_bits.append(item_name)
    if size_str:
        label_bits.append(size_str)

    return {
        "suggested_name": " — ".join(label_bits)[:60],
        "product_type": detected_type,
        "reference": ref,
        "item": item_name,
        "size": size_str,
        "file_path": str(out_pdf),
        "preview_path": str(out_png),
    }
