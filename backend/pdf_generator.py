"""
Gerador de Ficha Técnica Oficial Clio Style em PDF 100% vetorial (editável no Adobe Illustrator).
Reproduz fielmente o layout A4 (595.28 x 841.89 pt):
- Página 1: Technical Drawing + Aviamentos (01..07 ou 01..06 com quadro largo no Estojo) + Similar Sample + Materials + Observation
- Página 2: Color Distribution + Applications + Observation
- Página 3: Colors (COLOR 1..4 com ícone vetorial 'Y' do zíper colorido dinamicamente pelos Pantones)
- Páginas 4+: Materials (paginação automática: até 3 materiais por página)
"""

import math
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import fitz
from PIL import Image
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from .config import ASSETS_DIR
from .templates_catalog import PRODUCT_TYPES, resolve_pantone_hex
from .vector_colorizer import generate_colored_shape

PAGE_W, PAGE_H = A4  # 595.28 x 841.89 pt
MARGIN_X = 12
RIGHT_X = PAGE_W - 12  # ~583.28
TOP_Y = PAGE_H - 12
FOOTER_H = 22
BOT_Y = 12 + FOOTER_H  # 34


def _hex_to_rl(hex_str: str, fallback: str = "#222222"):
    try:
        h = (hex_str or fallback).strip()
        if not h.startswith("#"):
            h = "#" + h
        if len(h) == 4:
            h = "#" + "".join(c * 2 for c in h[1:])
        return colors.HexColor(h)
    except Exception:
        return colors.HexColor(fallback)


def _y_top(top_pt: float) -> float:
    """Converte coordenada medida a partir do topo (como no PyMuPDF) para ReportLab (origem inferior)."""
    return PAGE_H - top_pt


def _draw_image_fit(
    c: canvas.Canvas,
    img_path: Optional[str],
    x: float,
    y_bottom: float,
    box_w: float,
    box_h: float,
    pad: float = 4.0,
) -> None:
    if not img_path:
        return
    p = Path(img_path)
    if not p.exists() or not p.is_file():
        return
    try:
        with Image.open(p) as im:
            iw, ih = im.size
        if iw <= 0 or ih <= 0:
            return
        avail_w = max(4.0, box_w - pad * 2)
        avail_h = max(4.0, box_h - pad * 2)
        scale = min(avail_w / iw, avail_h / ih)
        dw = iw * scale
        dh = ih * scale
        dx = x + (box_w - dw) / 2.0
        dy = y_bottom + (box_h - dh) / 2.0
        c.drawImage(ImageReader(str(p)), dx, dy, width=dw, height=dh, preserveAspectRatio=True, mask="auto")
    except Exception:
        pass


def _draw_cross_x(c: canvas.Canvas, x: float, y_bottom: float, w: float, h: float, pad_x: float = 28, pad_y: float = 18) -> None:
    c.saveState()
    c.setStrokeColor(colors.HexColor("#444444"))
    c.setLineWidth(1.1)
    x0 = x + min(pad_x, w * 0.22)
    x1 = x + w - min(pad_x, w * 0.22)
    y0 = y_bottom + min(pad_y, h * 0.16)
    y1 = y_bottom + h - min(pad_y + 10, h * 0.24)
    c.line(x0, y0, x1, y1)
    c.line(x0, y1, x1, y0)
    c.restoreState()


def _draw_clio_logo(c: canvas.Canvas, x: float, y_bottom: float, w: float, h: float) -> None:
    logo_file = ASSETS_DIR / "clio_logo.png"
    if logo_file.exists():
        _draw_image_fit(c, str(logo_file), x, y_bottom, w, h, pad=4)
        return
    # Fallback vetorial elegante caso ainda não haja PNG extraído
    c.saveState()
    cx = x + w / 2.0
    cy = y_bottom + h / 2.0
    c.setFont("Helvetica-Bold", 24)
    c.setFillColor(colors.HexColor("#222222"))
    c.drawCentredString(cx - 6, cy - 4, "CLiO")
    c.setFillColor(colors.HexColor("#F08226"))
    c.circle(cx + 26, cy + 5, 5, stroke=0, fill=1)
    c.setFont("Helvetica", 8)
    c.setFillColor(colors.HexColor("#555555"))
    c.drawCentredString(cx + 16, cy - 14, "style")
    c.restoreState()


def _draw_outer_frame_and_footer(c: canvas.Canvas, page_num: int, total_pages: int) -> None:
    c.saveState()
    # Outer border
    c.setStrokeColor(colors.HexColor("#1A1A1A"))
    c.setLineWidth(1.2)
    c.rect(MARGIN_X, 12, RIGHT_X - MARGIN_X, PAGE_H - 24, stroke=1, fill=0)

    # Black footer bar
    c.setFillColor(colors.HexColor("#1A1A1A"))
    c.rect(MARGIN_X, 12, RIGHT_X - MARGIN_X, FOOTER_H, stroke=0, fill=1)

    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 9)
    c.drawRightString(RIGHT_X - 10, 19.5, f"page: {page_num:02d}/{total_pages:02d}")
    c.restoreState()


def _draw_full_header(c: canvas.Canvas, header: Dict[str, str], header_layout: str = "4col") -> None:
    """
    Desenha o cabeçalho seguindo exatamente o layout da Ficha Mãe ('4col' ou '3col').
    """
    c.saveState()
    top_y = _y_top(12)
    bot_y = _y_top(102)
    h = top_y - bot_y  # 90 pt

    logo_x1 = 114
    c.setStrokeColor(colors.HexColor("#1A1A1A"))
    c.setLineWidth(1.2)
    c.line(logo_x1, bot_y, logo_x1, top_y)
    c.line(MARGIN_X, bot_y, RIGHT_X, bot_y)
    _draw_clio_logo(c, MARGIN_X, bot_y, logo_x1 - MARGIN_X, h)

    row_h = h / 3.0  # 30 pt each
    c.setLineWidth(0.7)

    if header_layout in ("3col", "3col_mod"):
        col_w = (RIGHT_X - logo_x1) / 3.0
        cols = [logo_x1 + i * col_w for i in range(4)]
        for cx in cols[1:-1]:
            c.line(cx, bot_y, cx, top_y)
        for r in (1, 2):
            ry = bot_y + r * row_h
            c.line(logo_x1, ry, RIGHT_X, ry)

        if header_layout == "3col_mod":
            row3 = [
                (0, 0, "DESIGNER:", header.get("designer", "")),
                (1, 0, "RESPONSIBLE:", header.get("responsible", "")),
                (2, 0, "MODIFICATION DATE:", header.get("modification_date", "") or "d/m/y"),
            ]
        else:
            row3 = [
                (0, 0, "DESIGNER:", header.get("designer", "")),
                (1, 0, "DESIGNER FILE:", header.get("designer_file", "") or header.get("modification_date", "")),
                (2, 0, "RESPONSIBLE:", header.get("responsible", "")),
            ]

        fields = [
            (0, 2, "REFERENCE:", header.get("reference", "")),
            (1, 2, "COLLECTION:", header.get("collection", "")),
            (2, 2, "SERIES:", header.get("series", "")),
            (0, 1, "ITEM:", header.get("item", "")),
            (1, 1, "SIZE:", header.get("size", "")),
            (2, 1, "DATE:", header.get("date", "")),
            *row3,
        ]
        for col_i, row_i, label, val in fields:
            fx = cols[col_i] + 6
            fy = bot_y + row_i * row_h
            c.setFillColor(colors.HexColor("#111111"))
            c.setFont("Helvetica-Bold", 7.4)
            c.drawString(fx, fy + row_h - 10.5, label)
            c.setFont("Helvetica", 8.4)
            c.drawString(fx, fy + 6, str(val or "")[:34])
        c.restoreState()
        return

    # 4 columns layout (ex: CP025.1)
    col_w = (RIGHT_X - logo_x1) / 4.0
    cols = [logo_x1 + i * col_w for i in range(5)]
    for cx in cols[1:-1]:
        c.line(cx, bot_y, cx, top_y)
    for r in (1, 2):
        ry = bot_y + r * row_h
        c.line(logo_x1, ry, cols[3], ry)

    mid_col4 = bot_y + h / 2.0
    c.line(cols[3], mid_col4, RIGHT_X, mid_col4)

    fields_3x3 = [
        (0, 2, "REFERENCE:", header.get("reference", "")),
        (1, 2, "COLLECTION:", header.get("collection", "")),
        (2, 2, "SERIES:", header.get("series", "")),
        (0, 1, "ITEM:", header.get("item", "")),
        (1, 1, "SIZE:", header.get("size", "")),
        (2, 1, "DATE:", header.get("date", "")),
        (0, 0, "DESIGNER:", header.get("designer", "")),
        (1, 0, "RESPONSIBLE:", header.get("responsible", "")),
        (2, 0, "MODIFICATION DATE:", header.get("modification_date", "") or header.get("designer_file", "")),
    ]
    for col_i, row_i, label, val in fields_3x3:
        fx = cols[col_i] + 5
        fy = bot_y + row_i * row_h
        c.setFillColor(colors.HexColor("#111111"))
        c.setFont("Helvetica-Bold", 7.2)
        c.drawString(fx, fy + row_h - 10.5, label)
        c.setFont("Helvetica", 8.2)
        c.drawString(fx, fy + 6, str(val or "")[:28])

    fx4 = cols[3] + 5
    c.setFont("Helvetica-Bold", 7.4)
    c.drawString(fx4, top_y - 11, "Approved by:")
    c.setFont("Helvetica", 7.8)
    app_lines = (header.get("approved_by", "") or "Nome\nData").replace(" | ", "\n").splitlines()
    ay = top_y - 22
    for ln in app_lines[:2]:
        c.drawString(fx4, ay, ln[:24])
        ay -= 10

    c.setFont("Helvetica-Bold", 7.4)
    c.drawString(fx4, mid_col4 - 11, "Sent to china:")
    c.setFont("Helvetica", 7.8)
    sent_lines = (header.get("sent_to_china", "") or "Nome\nData").replace(" | ", "\n").splitlines()
    sy = mid_col4 - 22
    for ln in sent_lines[:2]:
        c.drawString(fx4, sy, ln[:24])
        sy -= 10

    c.restoreState()


def _draw_materials_header(c: canvas.Canvas) -> None:
    """Cabeçalho simplificado das páginas de MATERIAL(S) (Páginas 4+)."""
    c.saveState()
    top_y = _y_top(12)
    bot_y = _y_top(102)
    logo_x1 = 118
    c.setStrokeColor(colors.HexColor("#1A1A1A"))
    c.setLineWidth(1.2)
    c.rect(MARGIN_X, bot_y, logo_x1 - MARGIN_X, top_y - bot_y, stroke=1, fill=0)
    _draw_clio_logo(c, MARGIN_X, bot_y, logo_x1 - MARGIN_X, top_y - bot_y)

    c.setFillColor(colors.HexColor("#111111"))
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(logo_x1 + 10, top_y - 16, "MATERIAL(S):")
    c.restoreState()


def _draw_callouts(
    c: canvas.Canvas,
    callouts: List[Dict[str, Any]],
    area_x: float,
    area_y_bottom: float,
    area_w: float,
    area_h: float,
) -> None:
    """
    Desenha setas de chamada vetoriais sobre a área do desenho técnico / colorido.
    Cada callout tem:
      label: 'A', 'B', '01', '08', etc.
      kind: 'material' (vermelho #D92323) ou 'detail' (azul #008FD5)
      x, y: posição do rótulo normalizada (0..1, origem top-left da área)
      tx, ty: ponto alvo da linha no desenho (0..1, origem top-left da área)
    """
    c.saveState()
    for co in callouts or []:
        label = str(co.get("label", "")).strip()
        if not label:
            continue
        kind = co.get("kind", "detail")
        color = colors.HexColor("#D92323") if kind == "material" else colors.HexColor("#0095D9")

        lx = area_x + float(co.get("x", 0.1)) * area_w
        ly = area_y_bottom + (1.0 - float(co.get("y", 0.1))) * area_h
        tx = area_x + float(co.get("tx", 0.5)) * area_w
        ty = area_y_bottom + (1.0 - float(co.get("ty", 0.5))) * area_h

        c.setStrokeColor(color)
        c.setLineWidth(1.1)
        c.line(lx, ly, tx, ty)

        # Small target dot
        c.setFillColor(color)
        c.circle(tx, ty, 2.0, stroke=0, fill=1)

        # Label background halo + text
        c.setFont("Helvetica-Bold", 9)
        tw = c.stringWidth(label, "Helvetica-Bold", 9)
        c.setFillColor(colors.white)
        c.rect(lx - tw / 2 - 2.5, ly - 4.5, tw + 5, 11, stroke=0, fill=1)
        c.setFillColor(colors.HexColor("#111111"))
        c.drawCentredString(lx, ly - 2.5, label)
    c.restoreState()


def _draw_zipper_y(
    c: canvas.Canvas,
    x: float,
    y_bottom: float,
    fabric_hex: str,
    teeth_hex: str,
    fabric_pantone: str,
    teeth_pantone: str,
) -> None:
    """
    Desenha o símbolo vetorial 'Y' do zíper na Página 3 (COLORS) colorido automaticamente
    conforme os Pantones escolhidos para o tecido e os dentes do zíper.
    """
    c.saveState()
    fab_c = _hex_to_rl(fabric_hex, "#1D1D1B")
    teeth_c = _hex_to_rl(teeth_hex, "#97999B")

    # Outer Y shape (fabric)
    p = c.beginPath()
    # Left arm top-left -> center -> stem bottom -> right arm
    cx = x + 28
    top = y_bottom + 98
    mid = y_bottom + 54
    bot = y_bottom + 24

    c.setStrokeColor(fab_c)
    c.setLineWidth(10)
    c.setLineCap(0)
    c.line(cx - 22, top, cx, mid)
    c.line(cx + 22, top, cx, mid)
    c.line(cx, mid, cx, bot)

    # Inner teeth line (dashed subtle center)
    c.setStrokeColor(teeth_c)
    c.setLineWidth(2.6)
    c.setDash(2, 2)
    c.line(cx - 20, top - 1, cx, mid)
    c.line(cx + 20, top - 1, cx, mid)
    c.line(cx, mid, cx, bot + 1)
    c.setDash()

    # Legend swatches below Y
    sw_x = x + 2
    # Swatch 1: Fabric
    c.setFillColor(fab_c)
    c.setStrokeColor(colors.HexColor("#888888"))
    c.setLineWidth(0.4)
    c.rect(sw_x, y_bottom + 9, 9, 9, stroke=1, fill=1)
    c.setFillColor(colors.HexColor("#222222"))
    c.setFont("Helvetica", 5.5)
    c.drawString(sw_x + 12, y_bottom + 11.5, (fabric_pantone or "PANTONE BLACK C")[:26])

    # Swatch 2: Teeth
    c.setFillColor(teeth_c)
    c.rect(sw_x, y_bottom - 3, 9, 9, stroke=1, fill=1)
    c.setFillColor(colors.HexColor("#222222"))
    c.drawString(sw_x + 12, y_bottom - 0.5, (teeth_pantone or "PANTONE COOL GRAY 7 C")[:26])
    c.restoreState()


def _wrap_text(c: canvas.Canvas, text: str, font: str, size: float, max_w: float) -> List[str]:
    words = (text or "").split()
    lines: List[str] = []
    cur = ""
    for w in words:
        test = (cur + " " + w).strip()
        if c.stringWidth(test, font, size) <= max_w:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _is_vector_file(path_str: Optional[str]) -> bool:
    if not path_str:
        return False
    p = Path(path_str)
    return p.exists() and p.is_file() and p.suffix.lower() in (".pdf", ".ai", ".svg")


def _rl_box_to_fitz_rect(x: float, y_bottom: float, w: float, h: float, pad: float = 6.0) -> fitz.Rect:
    """Converte retângulo ReportLab (origem inferior) para fitz.Rect (origem superior)."""
    x0 = x + pad
    x1 = x + w - pad
    y0 = PAGE_H - (y_bottom + h) + pad
    y1 = PAGE_H - y_bottom - pad
    return fitz.Rect(x0, y0, max(x0 + 4, x1), max(y0 + 4, y1))


def _apply_native_vector_overlays(pdf_path: Path, overlays: List[Dict[str, Any]]) -> None:
    """
    Embute arquivos vetoriais (.ai, .pdf, .svg) nativamente como Form XObjects vetoriais
    dentro do PDF final usando PyMuPDF — 100% editável no Adobe Illustrator!
    """
    if not overlays:
        return
    base_doc = fitz.open(str(pdf_path))
    cache_docs: Dict[str, fitz.Document] = {}
    try:
        for ov in overlays:
            page_idx = ov["page_idx"]
            src_path = Path(ov["src_path"])
            if not src_path.exists() or page_idx >= len(base_doc):
                continue
            key = str(src_path.resolve())
            if key not in cache_docs:
                ext = src_path.suffix.lower()
                if ext == ".svg":
                    svg_doc = fitz.open(str(src_path))
                    pdf_bytes = svg_doc.convert_to_pdf()
                    svg_doc.close()
                    cache_docs[key] = fitz.open("pdf", pdf_bytes)
                else:
                    cache_docs[key] = fitz.open(str(src_path))
            src_doc = cache_docs[key]
            src_p = int(ov.get("src_page", 0))
            if src_p >= len(src_doc):
                src_p = 0
            clip = fitz.Rect(ov["src_clip"]) if ov.get("src_clip") else None
            # overlay=False coloca o vetor POR BAIXO das setas e molduras desenhadas no ReportLab,
            # garantindo que as setas de chamada NUNCA sejam cobertas pelo fundo do shape!
            base_doc[page_idx].show_pdf_page(
                ov["target_rect"],
                src_doc,
                src_p,
                clip=clip,
                keep_proportion=True,
                overlay=False,
            )
        tmp_out = pdf_path.with_suffix(".vec.pdf")
        base_doc.save(str(tmp_out), deflate=True, garbage=3)
        base_doc.close()
        shutil.move(str(tmp_out), str(pdf_path))
    finally:
        for d in cache_docs.values():
            try:
                d.close()
            except Exception:
                pass
        if not base_doc.is_closed:
            base_doc.close()


def generate_clio_pdf(sheet_data: Dict[str, Any], out_pdf_path: Path, out_ai_path: Optional[Path] = None) -> Tuple[Path, Optional[Path]]:
    """
    Gera o PDF oficial da Clio Style 100% vetorial (com vetores nativos embutidos) editável no Illustrator
    e, opcionalmente, uma cópia .ai compatível.
    """
    out_pdf_path.parent.mkdir(parents=True, exist_ok=True)

    header = sheet_data.get("header", {})
    header_layout = sheet_data.get("header_layout", "4col")
    ptype_id = sheet_data.get("product_type", "lunchbag")
    tpl = PRODUCT_TYPES.get(ptype_id, PRODUCT_TYPES["lunchbag"])
    vector_overlays: List[Dict[str, Any]] = []

    def place_visual(
        page_idx: int,
        x: float,
        y_bot: float,
        w: float,
        h: float,
        pad: float,
        img_path: Optional[str],
        src_vector: Optional[str] = None,
        src_page: int = 0,
        src_clip: Optional[List[float]] = None,
    ) -> None:
        if _is_vector_file(src_vector):
            vector_overlays.append(
                {
                    "page_idx": page_idx,
                    "target_rect": _rl_box_to_fitz_rect(x, y_bot, w, h, pad=pad),
                    "src_path": src_vector,
                    "src_page": src_page,
                    "src_clip": src_clip,
                }
            )
        else:
            _draw_image_fit(c, img_path, x, y_bot, w, h, pad=pad)

    # Active materials re-indexed A, B, C...
    active_materials = [m for m in sheet_data.get("materials", []) if m.get("active", True)]
    reindexed_materials = []
    for idx, mat in enumerate(active_materials):
        letter = chr(ord("A") + idx)
        reindexed_materials.append(
            {
                "code": letter,
                "name": mat.get("name", ""),
                "images": mat.get("images", []),
            }
        )

    # Só cria Páginas 4+ de Materiais se pelo menos 1 material ativo tiver foto de referência anexada!
    # Caso contrário, gera 3 páginas limpas (01/03 a 03/03), exatamente como na família Rebecca Bonbon (RB01).
    materials_with_photos = [
        m for m in reindexed_materials if any(im and Path(im).exists() for im in m.get("images", []))
    ]
    mat_pages = math.ceil(len(materials_with_photos) / 3) if materials_with_photos else 0
    total_pages = 3 + mat_pages

    c = canvas.Canvas(str(out_pdf_path), pagesize=A4)
    c.setTitle(f"Clio Style - {header.get('reference', '')} - {header.get('item', '')}")
    c.setAuthor(header.get("designer", "Clio Style"))

    col_w = (RIGHT_X - MARGIN_X) / 4.0
    col_x = [MARGIN_X + i * col_w for i in range(5)]

    # =========================================================================
    # PAGE 1: TECHNICAL DRAWING
    # =========================================================================
    _draw_outer_frame_and_footer(c, 1, total_pages)
    _draw_full_header(c, header, header_layout)

    c.setFont("Helvetica-Bold", 8.5)
    c.setFillColor(colors.HexColor("#111111"))
    c.drawString(MARGIN_X + 6, _y_top(116), "TECHNICAL DRAWING")

    td_y_bot = _y_top(406)
    td_h = _y_top(118) - td_y_bot
    place_visual(
        0,
        MARGIN_X + 4,
        td_y_bot,
        RIGHT_X - MARGIN_X - 8,
        td_h,
        6,
        sheet_data.get("technical_drawing_image"),
        sheet_data.get("shape_vector_path"),
    )
    _draw_callouts(c, sheet_data.get("page1_callouts", []), MARGIN_X + 4, td_y_bot, RIGHT_X - MARGIN_X - 8, td_h)

    row1_top = _y_top(408)
    row1_bot = _y_top(540)
    row2_bot = _y_top(673)
    row3_bot = BOT_Y

    c.setStrokeColor(colors.HexColor("#1A1A1A"))
    c.setLineWidth(0.8)
    c.line(MARGIN_X, row1_top, RIGHT_X, row1_top)
    c.line(MARGIN_X, row1_bot, RIGHT_X, row1_bot)
    c.line(MARGIN_X, row2_bot, col_x[3], row2_bot)

    for i in (1, 2, 3):
        c.line(col_x[i], row1_bot, col_x[i], row1_top)

    p1_slots = sheet_data.get("page1_slots", [])
    for idx in range(min(4, len(p1_slots))):
        slot = p1_slots[idx]
        sx0 = col_x[idx]
        c.setFont("Helvetica", 7.8)
        c.setFillColor(colors.HexColor("#111111"))
        label = f"{slot.get('code', '')}: {slot.get('title', '')}".strip()
        c.drawString(sx0 + 5, row1_top - 12, label[:28])
        if slot.get("active"):
            place_visual(
                0,
                sx0,
                row1_bot + 14,
                col_w,
                (row1_top - row1_bot) - 30,
                8,
                slot.get("image"),
                slot.get("source_file"),
                int(slot.get("source_page") or 0),
                slot.get("source_clip"),
            )
            if slot.get("dimensions"):
                c.setFont("Helvetica-Bold", 7)
                c.setFillColor(colors.HexColor("#333333"))
                c.drawCentredString(sx0 + col_w / 2, row1_bot + 4, str(slot["dimensions"]))
        else:
            _draw_cross_x(c, sx0, row1_bot, col_w, row1_top - row1_bot)

    row2_slots = p1_slots[4:]
    cur_col = 0
    for slot in row2_slots:
        if cur_col >= 3:
            break
        span = int(slot.get("colspan", 1))
        if cur_col + span > 3:
            span = 3 - cur_col
        sx0 = col_x[cur_col]
        sw = col_w * span
        c.setStrokeColor(colors.HexColor("#1A1A1A"))
        c.setLineWidth(0.8)
        c.line(sx0 + sw, row2_bot, sx0 + sw, row1_bot)

        c.setFont("Helvetica", 7.8)
        c.setFillColor(colors.HexColor("#111111"))
        label = f"{slot.get('code', '')}: {slot.get('title', '')}".strip()
        c.drawString(sx0 + 5, row1_bot - 12, label[: 28 * span])
        if slot.get("active"):
            place_visual(
                0,
                sx0,
                row2_bot + 14,
                sw,
                (row1_bot - row2_bot) - 30,
                8,
                slot.get("image"),
                slot.get("source_file"),
                int(slot.get("source_page") or 0),
                slot.get("source_clip"),
            )
            if slot.get("dimensions"):
                c.setFont("Helvetica-Bold", 7)
                c.setFillColor(colors.HexColor("#333333"))
                c.drawCentredString(sx0 + sw / 2, row2_bot + 4, str(slot["dimensions"]))
        else:
            _draw_cross_x(c, sx0, row2_bot, sw, row1_bot - row2_bot)
        cur_col += span

    c.setStrokeColor(colors.HexColor("#1A1A1A"))
    c.setLineWidth(0.8)
    c.line(col_x[3], row3_bot, col_x[3], row1_bot)
    c.line(col_x[1], row3_bot, col_x[1], row2_bot)

    c.setFont("Helvetica-Bold", 8)
    c.setFillColor(colors.HexColor("#111111"))
    c.drawString(col_x[3] + 6, row1_bot - 13, "SIMILAR SAMPLE")
    _draw_image_fit(c, sheet_data.get("similar_sample_image"), col_x[3], row3_bot + 4, col_w, (row1_bot - row3_bot) - 22, pad=5)

    c.setFont("Helvetica-Bold", 8)
    c.setFillColor(colors.HexColor("#111111"))
    c.drawString(col_x[0] + 6, row2_bot - 13, "MATERIAL(S):")
    c.setFont("Helvetica", 7.4)
    my = row2_bot - 26
    for mat in reindexed_materials:
        txt = f"{mat['code']}: {mat['name']}"
        for line in _wrap_text(c, txt, "Helvetica", 7.4, col_w - 12):
            if my < row3_bot + 6:
                break
            c.drawString(col_x[0] + 6, my, line)
            my -= 9.5

    c.setFont("Helvetica-Bold", 8)
    c.drawString(col_x[1] + 6, row2_bot - 13, "OBSERVATION:")
    c.setFont("Helvetica", 8)
    oy = row2_bot - 26
    for line in _wrap_text(c, sheet_data.get("page1_observation", ""), "Helvetica", 8, col_w * 2 - 14):
        if oy < row3_bot + 6:
            break
        c.drawString(col_x[1] + 6, oy, line)
        oy -= 10.5

    c.showPage()

    # =========================================================================
    # PAGE 2: COLOR DISTRIBUTION & APPLICATIONS
    # =========================================================================
    _draw_outer_frame_and_footer(c, 2, total_pages)
    _draw_full_header(c, header, header_layout)

    c.setFont("Helvetica-Bold", 8.5)
    c.setFillColor(colors.HexColor("#111111"))
    c.drawString(MARGIN_X + 6, _y_top(115), "COLOR DISTRIBUTION")

    cd_y_bot = _y_top(402)
    cd_h = _y_top(118) - cd_y_bot
    # Colore automaticamente o vetor da Página 2 usando os Pantones da COLOR 1 (se o usuário não subiu imagem customizada)
    colorways = sheet_data.get("colors", {}).get("colorways", [])
    cw1_rows = colorways[0].get("rows", []) if colorways and colorways[0].get("active") else []
    cw1_palette = [r.get("hex") for r in cw1_rows if r.get("hex")]
    cd_img = sheet_data.get("color_distribution_image") or sheet_data.get("technical_drawing_image")
    cd_vec = sheet_data.get("color_distribution_vector")
    if cw1_palette and (not sheet_data.get("color_distribution_custom")) and (sheet_data.get("shape_vector_path") or cd_img):
        colored_cd = generate_colored_shape(
            sheet_data.get("shape_vector_path"),
            sheet_data.get("technical_drawing_image"),
            cw1_palette,
            color_rows=cw1_rows,
        )
        cd_vec = colored_cd.get("vector_path") or cd_vec
        cd_img = colored_cd.get("preview_path") or cd_img

    place_visual(1, MARGIN_X + 4, cd_y_bot, RIGHT_X - MARGIN_X - 8, cd_h, 6, cd_img, cd_vec)
    _draw_callouts(c, sheet_data.get("page2_callouts", []), MARGIN_X + 4, cd_y_bot, RIGHT_X - MARGIN_X - 8, cd_h)

    bar_top = _y_top(403)
    bar_bot = _y_top(419)
    c.setFillColor(colors.HexColor("#1A1A1A"))
    c.rect(MARGIN_X, bar_bot, RIGHT_X - MARGIN_X, bar_top - bar_bot, stroke=0, fill=1)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(MARGIN_X + 8, bar_bot + 4.5, "APPLICATIONS")

    a_r1_bot = _y_top(556)
    a_r2_bot = _y_top(683)
    a_r3_bot = BOT_Y

    c.setStrokeColor(colors.HexColor("#1A1A1A"))
    c.setLineWidth(0.8)
    c.line(MARGIN_X, a_r1_bot, RIGHT_X, a_r1_bot)
    c.line(MARGIN_X, a_r2_bot, RIGHT_X, a_r2_bot)
    for i in (1, 2, 3):
        bottom_limit = a_r2_bot if i == 3 else a_r3_bot
        c.line(col_x[i], bottom_limit, col_x[i], bar_bot)

    apps = sheet_data.get("applications", [])
    start_num = int(tpl.get("app_start_number", 8))

    cell_positions = [
        (0, bar_bot, a_r1_bot),
        (1, bar_bot, a_r1_bot),
        (2, bar_bot, a_r1_bot),
        (3, bar_bot, a_r1_bot),
        (0, a_r1_bot, a_r2_bot),
        (1, a_r1_bot, a_r2_bot),
        (2, a_r1_bot, a_r2_bot),
        (3, a_r1_bot, a_r2_bot),
        (0, a_r2_bot, a_r3_bot),
        (1, a_r2_bot, a_r3_bot),
    ]

    for idx, (ci, top_y, bot_y) in enumerate(cell_positions):
        sx0 = col_x[ci]
        app = apps[idx] if idx < len(apps) else {"code": f"{start_num + idx:02d}", "title": "", "active": False}
        code = app.get("code") or f"{start_num + idx:02d}"
        title = app.get("title", "")
        c.setFont("Helvetica", 7.8)
        c.setFillColor(colors.HexColor("#111111"))
        c.drawString(sx0 + 5, top_y - 12, f"{code}: {title}".strip()[:28])

        if app.get("active"):
            place_visual(
                1,
                sx0,
                bot_y + 15,
                col_w,
                (top_y - bot_y) - 32,
                8,
                app.get("image"),
                app.get("source_file"),
                int(app.get("source_page") or 0),
                app.get("source_clip"),
            )
            if app.get("dimensions"):
                c.setFont("Helvetica-Bold", 7)
                c.setFillColor(colors.HexColor("#333333"))
                c.drawCentredString(sx0 + col_w / 2, bot_y + 4, str(app["dimensions"]))
        else:
            _draw_cross_x(c, sx0, bot_y, col_w, top_y - bot_y)

    c.setFont("Helvetica-Bold", 8)
    c.setFillColor(colors.HexColor("#111111"))
    c.drawString(col_x[2] + 6, a_r2_bot - 13, "OBSERVATION:")
    obs_img = sheet_data.get("page2_observation_image")
    obs_txt = sheet_data.get("page2_observation_text", "")
    text_x = col_x[2] + 6
    text_w = col_w * 2 - 14
    if obs_img and Path(obs_img).exists():
        _draw_image_fit(c, obs_img, col_x[2] + 4, a_r3_bot + 4, col_w * 0.85, (a_r2_bot - a_r3_bot) - 22, pad=3)
        text_x = col_x[2] + col_w * 0.90
        text_w = col_w * 1.05
    c.setFont("Helvetica", 8)
    oy = a_r2_bot - 28
    for line in _wrap_text(c, obs_txt, "Helvetica", 8, text_w):
        if oy < a_r3_bot + 6:
            break
        c.drawString(text_x, oy, line)
        oy -= 10.5

    c.showPage()

    # =========================================================================
    # PAGE 3: COLORS (VETOR COLORIDO AUTOMATICAMENTE POR COLORWAY!)
    # =========================================================================
    _draw_outer_frame_and_footer(c, 3, total_pages)
    _draw_full_header(c, header, header_layout)

    c.setFont("Helvetica-Bold", 8.5)
    c.setFillColor(colors.HexColor("#111111"))
    c.drawString(MARGIN_X + 6, _y_top(114), "COLORS")

    mid_x = (MARGIN_X + RIGHT_X) / 2.0
    half_w = mid_x - MARGIN_X
    top_block_top = _y_top(118)
    mid_y = _y_top(464)
    bot_block_bot = BOT_Y

    block_coords = [
        (0, MARGIN_X, top_block_top, mid_y),
        (1, mid_x, top_block_top, mid_y),
        (2, MARGIN_X, mid_y, bot_block_bot),
        (3, mid_x, mid_y, bot_block_bot),
    ]

    for idx, bx, b_top, b_bot in block_coords:
        cw = colorways[idx] if idx < len(colorways) else {"name": f"COLOR {idx + 1}", "active": False, "rows": []}
        bh = b_top - b_bot

        bar_h = 15
        c.setFillColor(colors.HexColor("#1A1A1A"))
        c.rect(bx, b_top - bar_h, half_w, bar_h, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 8)
        c.drawString(bx + 6, b_top - bar_h + 4.5, cw.get("name", f"COLOR {idx + 1}"))

        c.setStrokeColor(colors.HexColor("#1A1A1A"))
        c.setLineWidth(0.8)
        c.rect(bx, b_bot, half_w, bh, stroke=1, fill=0)

        tbl_h = 110.0
        tbl_top = b_bot + tbl_h
        row_h = tbl_h / 5.0
        pantone_col_w = 104.0

        c.line(bx, tbl_top, bx + half_w, tbl_top)
        c.line(bx + pantone_col_w, b_bot, bx + pantone_col_w, tbl_top)
        for r in range(1, 5):
            ry = b_bot + r * row_h
            c.line(bx, ry, bx + half_w, ry)

        if cw.get("active"):
            img_area_h = (b_top - bar_h) - tbl_top
            rows = cw.get("rows", [])
            palette = [r.get("hex") or resolve_pantone_hex(r.get("pantone", "")) for r in rows]
            cw_vec = None
            cw_preview = cw.get("preview_image")
            if palette and not cw.get("custom_image"):
                colored_cw = generate_colored_shape(
                    sheet_data.get("shape_vector_path"),
                    sheet_data.get("technical_drawing_image"),
                    palette,
                    color_rows=rows,
                )
                cw_vec = colored_cw.get("vector_path")
                cw_preview = colored_cw.get("preview_path") or cw_preview

            place_visual(2, bx + 4, tbl_top + 4, half_w * 0.65, img_area_h - 8, 4, cw_preview, cw_vec)

            _draw_zipper_y(
                c,
                bx + half_w * 0.67,
                tbl_top + max(16, (img_area_h - 115) / 2.0),
                cw.get("zipper_fabric_hex", "#1D1D1B"),
                cw.get("zipper_teeth_hex", "#97999B"),
                cw.get("zipper_fabric_pantone", "PANTONE BLACK C"),
                cw.get("zipper_teeth_pantone", "PANTONE COOL GRAY 7 C"),
            )

            for r_idx in range(min(5, len(rows))):
                row = rows[r_idx]
                ry = tbl_top - (r_idx + 1) * row_h
                sw_hex = row.get("hex") or resolve_pantone_hex(row.get("pantone", ""))
                c.setFillColor(_hex_to_rl(sw_hex))
                c.setStrokeColor(colors.HexColor("#777777"))
                c.setLineWidth(0.4)
                c.rect(bx + 5, ry + 4, 14, row_h - 8, stroke=1, fill=1)

                c.setFillColor(colors.HexColor("#111111"))
                c.setFont("Helvetica", 6.5)
                c.drawString(bx + 23, ry + row_h / 2 - 2.5, str(row.get("pantone", ""))[:20])

                desc_lines = _wrap_text(c, str(row.get("description", "")), "Helvetica", 6.8, half_w - pantone_col_w - 10)
                dy = ry + row_h - 8.5 if len(desc_lines) > 1 else ry + row_h / 2 - 2.5
                for dl in desc_lines[:2]:
                    c.drawString(bx + pantone_col_w + 5, dy, dl)
                    dy -= 8

    c.showPage()

    # =========================================================================
    # PAGES 4+: MATERIAL(S) (somente se houver fotos de referência anexadas)
    # =========================================================================
    for p_idx in range(mat_pages):
        page_num = 4 + p_idx
        _draw_outer_frame_and_footer(c, page_num, total_pages)
        _draw_materials_header(c)

        chunk = materials_with_photos[p_idx * 3 : (p_idx + 1) * 3]
        if not chunk:
            c.setFont("Helvetica", 10)
            c.setFillColor(colors.HexColor("#777777"))
            c.drawCentredString(PAGE_W / 2, PAGE_H / 2, "Nenhum material ativo selecionado.")
        else:
            avail_top = _y_top(112)
            avail_bot = BOT_Y + 8
            slot_h = (avail_top - avail_bot) / len(chunk)

            for m_i, mat in enumerate(chunk):
                m_top = avail_top - m_i * slot_h
                m_bot = m_top - slot_h

                c.setFillColor(colors.HexColor("#111111"))
                c.setFont("Helvetica-Bold", 9.5)
                c.drawString(MARGIN_X + 14, m_top - 14, f"{mat['code']}: {mat['name']}")

                imgs = [im for im in mat.get("images", []) if im and Path(im).exists()]
                if imgs:
                    img_box_h = slot_h - 26
                    if len(imgs) == 1:
                        _draw_image_fit(c, imgs[0], MARGIN_X + 14, m_bot + 6, RIGHT_X - MARGIN_X - 28, img_box_h, pad=4)
                    else:
                        each_w = (RIGHT_X - MARGIN_X - 36) / min(2, len(imgs))
                        for ii, im_path in enumerate(imgs[:2]):
                            _draw_image_fit(c, im_path, MARGIN_X + 14 + ii * (each_w + 8), m_bot + 6, each_w, img_box_h, pad=4)
                else:
                    c.setStrokeColor(colors.HexColor("#DDDDDD"))
                    c.setLineWidth(0.7)
                    c.rect(MARGIN_X + 14, m_bot + 10, RIGHT_X - MARGIN_X - 28, slot_h - 32, stroke=1, fill=0)
                    c.setFont("Helvetica-Oblique", 8.5)
                    c.setFillColor(colors.HexColor("#888888"))
                    c.drawCentredString(PAGE_W / 2, m_bot + slot_h / 2 - 10, "Sem foto de referência anexada")

        c.showPage()

    c.save()

    # Embute os vetores nativos (.ai/.pdf/.svg) sobre o PDF gerado!
    _apply_native_vector_overlays(out_pdf_path, vector_overlays)

    if out_ai_path:
        out_ai_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(out_pdf_path, out_ai_path)

    return out_pdf_path, out_ai_path
