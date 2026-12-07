"""
Motor de Extração e Renderização Vetorial Direta (PDF + SVG Editável para Adobe Illustrator).

Elimina completamente Form XObjects aninhados (/fzFrm0 -> /fullpage), Clipping Masks
de página inteira e fallbacks rasterizados:
- Extrai caminhos vetoriais reais (curvas Bézier, linhas, retângulos, preenchimentos,
  contornos, tracejados, opacidades e regra even-odd) diretamente de .SVG, .AI e .PDF.
- Filtra geometricamente por caixa de recorte (source_clip) para que cada aviamento
  (01..07) ou aplicação (08..16) traga SOMENTE seus próprios vetores, textos vivos e
  eventuais fotos internas originais em alta resolução — sem embutir a ficha mãe inteira!
- Desenha diretamente na página PDF (ReportLab) e no arquivo .SVG em camadas nomeadas,
  garantindo edição 100% nativa no Adobe Illustrator.
"""

from __future__ import annotations

import base64
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape as xml_escape

import fitz
from PIL import Image
from reportlab.lib import colors
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas as rl_canvas


@dataclass
class ExtractedImage:
    bbox: Tuple[float, float, float, float]  # (x0, y0, x1, y1) em coords PyMuPDF (top-left)
    img_bytes: bytes
    ext: str  # "png" ou "jpeg"
    seqno: int = 0


@dataclass
class ExtractedText:
    text: str
    origin: Tuple[float, float]  # (x, y) baseline em coords PyMuPDF (top-left)
    bbox: Tuple[float, float, float, float]
    size: float
    color: Tuple[float, float, float]
    bold: bool = False
    italic: bool = False
    seqno: int = 999999


@dataclass
class VectorContent:
    """Conteúdo vetorial plano pronto para renderizar em PDF direto ou SVG em camadas."""
    bounds: Tuple[float, float, float, float]  # (x0, y0, x1, y1) top-left
    drawings: List[Dict[str, Any]] = field(default_factory=list)
    images: List[ExtractedImage] = field(default_factory=list)
    texts: List[ExtractedText] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not self.drawings and not self.images and not self.texts


class VectorDocumentCache:
    """Cache de documentos PyMuPDF abertos durante uma geração de ficha (evita reabrir .ai de 70MB)."""

    def __init__(self) -> None:
        self._docs: Dict[str, fitz.Document] = {}

    def open_as_pdf(self, src_path: Path) -> fitz.Document:
        key = str(src_path.resolve())
        if key not in self._docs:
            ext = src_path.suffix.lower()
            if ext == ".svg":
                svg_doc = fitz.open(str(src_path))
                try:
                    pdf_bytes = svg_doc.convert_to_pdf()
                finally:
                    svg_doc.close()
                self._docs[key] = fitz.open("pdf", pdf_bytes)
            else:
                self._docs[key] = fitz.open(str(src_path))
        return self._docs[key]

    def close_all(self) -> None:
        for d in self._docs.values():
            try:
                if not d.is_closed:
                    d.close()
            except Exception:
                pass
        self._docs.clear()

    def __enter__(self) -> "VectorDocumentCache":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close_all()


def _parse_dashes(dash_str: Any) -> Tuple[List[float], float]:
    """Converte string PyMuPDF de tracejado (ex: '[ 2 2 ] 0') em ([2.0, 2.0], 0.0)."""
    if not dash_str or not isinstance(dash_str, str):
        return [], 0.0
    m = re.match(r"\[\s*([^\]]*)\s*\]\s*([0-9.\-]+)?", dash_str.strip())
    if not m:
        return [], 0.0
    raw_nums = m.group(1).strip()
    if not raw_nums:
        return [], 0.0
    try:
        arr = [float(x) for x in raw_nums.split() if float(x) > 0]
        phase = float(m.group(2)) if m.group(2) else 0.0
        return arr, max(0.0, phase)
    except Exception:
        return [], 0.0


def _rgb_to_hex(rgb: Optional[Tuple[float, ...]], fallback: str = "#111111") -> str:
    if not rgb:
        return fallback
    try:
        if len(rgb) >= 3:
            r, g, b = rgb[0], rgb[1], rgb[2]
        elif len(rgb) == 1:
            r = g = b = rgb[0]
        else:
            return fallback
        ri = max(0, min(255, int(round(r * 255))))
        gi = max(0, min(255, int(round(g * 255))))
        bi = max(0, min(255, int(round(b * 255))))
        return f"#{ri:02X}{gi:02X}{bi:02X}"
    except Exception:
        return fallback


def _int_color_to_rgb(c_int: int) -> Tuple[float, float, float]:
    r = ((c_int >> 16) & 255) / 255.0
    g = ((c_int >> 8) & 255) / 255.0
    b = (c_int & 255) / 255.0
    return (r, g, b)


def _is_pure_white(rgb: Optional[Tuple[float, ...]]) -> bool:
    if not rgb:
        return False
    if len(rgb) >= 3:
        return rgb[0] >= 0.985 and rgb[1] >= 0.985 and rgb[2] >= 0.985
    if len(rgb) == 1:
        return rgb[0] >= 0.985
    return False


def _downscale_if_huge(img_bytes: bytes, ext: str, max_dim: int = 1200) -> Tuple[bytes, str]:
    """Redimensiona fotos gigantes (>1200px) embutidas em slots pequenos para manter .AI/.SVG leve e rápido."""
    try:
        with Image.open(io.BytesIO(img_bytes)) as im:
            iw, ih = im.size
            if max(iw, ih) <= max_dim:
                return img_bytes, ext
            scale = max_dim / float(max(iw, ih))
            nw = max(1, int(round(iw * scale)))
            nh = max(1, int(round(ih * scale)))
            resized = im.resize((nw, nh), Image.LANCZOS)
            buf = io.BytesIO()
            if resized.mode in ("RGBA", "LA") or ext == "png":
                if resized.mode not in ("RGB", "RGBA"):
                    resized = resized.convert("RGBA")
                resized.save(buf, format="PNG", optimize=True)
                return buf.getvalue(), "png"
            if resized.mode != "RGB":
                resized = resized.convert("RGB")
            resized.save(buf, format="JPEG", quality=90, optimize=True)
            return buf.getvalue(), "jpeg"
    except Exception:
        return img_bytes, ext


def _extract_image_bytes(doc: fitz.Document, xref: int, max_dim: int = 1200) -> Optional[Tuple[bytes, str]]:
    """Extrai imagem original do PDF/AI preservando transparência (SMask) quando existir."""
    try:
        info = doc.extract_image(xref)
        if not info or not info.get("image"):
            return None
        smask = int(info.get("smask") or 0)
        ext = (info.get("ext") or "png").lower()
        if smask > 0:
            pix_base = fitz.Pixmap(doc, xref)
            if pix_base.n - pix_base.alpha > 3:
                pix_base = fitz.Pixmap(fitz.csRGB, pix_base)
            pix_mask = fitz.Pixmap(doc, smask)
            pix = fitz.Pixmap(pix_base, pix_mask)
            return _downscale_if_huge(pix.tobytes("png"), "png", max_dim=max_dim)
        if ext in ("jpg", "jpeg"):
            if info.get("cs-name", "").upper() == "DEVICECMYK" or info.get("colorspace", 3) == 4:
                with Image.open(io.BytesIO(info["image"])) as im:
                    rgb = im.convert("RGB")
                    buf = io.BytesIO()
                    rgb.save(buf, format="JPEG", quality=92)
                    return _downscale_if_huge(buf.getvalue(), "jpeg", max_dim=max_dim)
            return _downscale_if_huge(info["image"], "jpeg", max_dim=max_dim)
        if ext == "png":
            return _downscale_if_huge(info["image"], "png", max_dim=max_dim)
        pix = fitz.Pixmap(doc, xref)
        if pix.n - pix.alpha > 3:
            pix = fitz.Pixmap(fitz.csRGB, pix)
        return _downscale_if_huge(pix.tobytes("png"), "png", max_dim=max_dim)
    except Exception:
        try:
            pix = fitz.Pixmap(doc, xref)
            if pix.n - pix.alpha > 3:
                pix = fitz.Pixmap(fitz.csRGB, pix)
            return _downscale_if_huge(pix.tobytes("png"), "png", max_dim=max_dim)
        except Exception:
            return None


def extract_vector_content(
    src_path: str | Path,
    src_page: int = 0,
    src_clip: Optional[List[float]] = None,
    cache: Optional[VectorDocumentCache] = None,
    max_drawings: int = 25000,
) -> Optional[VectorContent]:
    """
    Extrai vetores, textos vivos e imagens embutidas de um .svg, .ai ou .pdf.
    Se `src_clip` for informado, filtra estritamente os objetos que pertencem àquela região,
    descartando bordas de grade e fundos brancos da página inteira.
    """
    p = Path(src_path)
    if not p.exists() or not p.is_file():
        return None
    if p.suffix.lower() not in (".svg", ".pdf", ".ai"):
        return None

    own_cache = cache is None
    doc_cache = cache or VectorDocumentCache()
    try:
        doc = doc_cache.open_as_pdf(p)
        if len(doc) == 0:
            return None
        p_idx = src_page if 0 <= src_page < len(doc) else 0
        page = doc[p_idx]
        page_rect = page.rect

        has_clip = bool(src_clip and len(src_clip) == 4)
        clip_rect = fitz.Rect(src_clip) if has_clip else page_rect
        if clip_rect.is_empty or clip_rect.width < 2 or clip_rect.height < 2:
            clip_rect = page_rect
            has_clip = False

        # Margem leve para aceitar traços exatamente na borda do clip
        clip_inflated = fitz.Rect(
            clip_rect.x0 - 4.0,
            clip_rect.y0 - 4.0,
            clip_rect.x1 + 4.0,
            clip_rect.y1 + 4.0,
        )

        # 1) Vetores (drawings) respeitando o scissor de recortes locais (evita padrões vazados de outros slots)
        raw_ext = page.get_drawings(extended=True)
        filtered_drawings: List[Dict[str, Any]] = []
        clip_stack: List[Dict[str, Any]] = []
        for d in raw_ext:
            lvl = int(d.get("level") or 0)
            while clip_stack and int(clip_stack[-1].get("level") or 0) >= lvl:
                clip_stack.pop()

            d_type = d.get("type", "")
            if d_type == "clip":
                clip_stack.append(d)
                continue
            if d_type not in ("f", "s", "fs"):
                continue
            if len(filtered_drawings) >= max_drawings:
                break

            dr = d.get("rect")
            if not dr or dr.is_empty:
                continue

            # Determina a área realmente visível considerando clipes locais (scissor)
            vis_rect = fitz.Rect(dr)
            for cl in clip_stack:
                sc = cl.get("scissor")
                if sc and not sc.is_empty:
                    vis_rect = vis_rect & sc
            if vis_rect.is_empty:
                continue

            # Se o desenho é um padrão/hachura muito maior que o clipe local onde está confinado
            # (ex: listras de fundo de uma tag redonda vazando para fora da tag), ignora os traços fora do scissor!
            if clip_stack:
                local_sc = clip_stack[-1].get("scissor")
                if local_sc and not local_sc.is_empty:
                    if local_sc.width < page_rect.width * 0.6 and local_sc.height < page_rect.height * 0.6:
                        if dr.width > local_sc.width * 1.45 or dr.height > local_sc.height * 1.45:
                            # Desenho altamente excedente ao clipe local -> só aceita se estiver quase todo dentro
                            continue

            inter = vis_rect & clip_rect
            if inter.is_empty:
                continue

            # Descarta molduras / linhas de grade externas maiores que o recorte do slot
            if has_clip:
                if dr.width > clip_rect.width * 1.28 or dr.height > clip_rect.height * 1.28:
                    continue
                cx = (vis_rect.x0 + vis_rect.x1) * 0.5
                cy = (vis_rect.y0 + vis_rect.y1) * 0.5
                if not clip_inflated.contains(fitz.Point(cx, cy)):
                    continue

            # Descarta retângulos brancos puros de fundo de página/canvas
            fill = d.get("fill")
            stroke = d.get("color")
            if d_type == "f" and _is_pure_white(fill) and stroke is None:
                ref_w = clip_rect.width if has_clip else page_rect.width
                ref_h = clip_rect.height if has_clip else page_rect.height
                if dr.width >= ref_w * 0.85 and dr.height >= ref_h * 0.85:
                    continue

            if fill is None and stroke is None:
                continue

            filtered_drawings.append(d)

        # 2) Imagens raster internas (ex: fotos de tecido/zíper dentro de um quadro do .ai)
        extracted_images: List[ExtractedImage] = []
        seen_img_boxes = set()
        for im in page.get_image_info(xrefs=True):
            xref = int(im.get("xref") or 0)
            if xref <= 0:
                continue
            ir = fitz.Rect(im["bbox"])
            if ir.is_empty:
                continue
            inter = ir & clip_rect
            if inter.is_empty:
                continue
            if has_clip:
                if ir.width > clip_rect.width * 1.35 or ir.height > clip_rect.height * 1.35:
                    continue
                cx = (ir.x0 + ir.x1) * 0.5
                cy = (ir.y0 + ir.y1) * 0.5
                if not clip_inflated.contains(fitz.Point(cx, cy)):
                    continue
            box_key = (xref, round(ir.x0, 1), round(ir.y0, 1), round(ir.x1, 1), round(ir.y1, 1))
            if box_key in seen_img_boxes:
                continue
            seen_img_boxes.add(box_key)
            raw_img = _extract_image_bytes(doc, xref)
            if raw_img:
                img_bytes, img_ext = raw_img
                extracted_images.append(
                    ExtractedImage(
                        bbox=(ir.x0, ir.y0, ir.x1, ir.y1),
                        img_bytes=img_bytes,
                        ext=img_ext,
                        seqno=int(im.get("number") or 0),
                    )
                )

        # 3) Textos vivos dentro do recorte (ex: medidas '4cm', 'Front', 'Back')
        extracted_texts: List[ExtractedText] = []
        if p.suffix.lower() in (".pdf", ".ai"):
            txt_dict = page.get_text("dict", clip=clip_rect)
            for blk in txt_dict.get("blocks", []):
                if blk.get("type") != 0:
                    continue
                for ln in blk.get("lines", []):
                    for sp in ln.get("spans", []):
                        txt = (sp.get("text") or "").strip()
                        if not txt:
                            continue
                        sb = fitz.Rect(sp["bbox"])
                        if has_clip:
                            cx = (sb.x0 + sb.x1) * 0.5
                            cy = (sb.y0 + sb.y1) * 0.5
                            if not clip_inflated.contains(fitz.Point(cx, cy)):
                                continue
                        flags = int(sp.get("flags") or 0)
                        font_name = (sp.get("font") or "").lower()
                        is_bold = bool(flags & 16) or ("bold" in font_name) or ("black" in font_name)
                        is_italic = bool(flags & 2) or ("italic" in font_name) or ("oblique" in font_name)
                        org = sp.get("origin") or (sb.x0, sb.y1)
                        extracted_texts.append(
                            ExtractedText(
                                text=txt,
                                origin=(float(org[0]), float(org[1])),
                                bbox=(float(sb.x0), float(sb.y0), float(sb.x1), float(sb.y1)),
                                size=float(sp.get("size") or 8.0),
                                color=_int_color_to_rgb(int(sp.get("color") or 0)),
                                bold=is_bold,
                                italic=is_italic,
                            )
                        )

        if not filtered_drawings and not extracted_images and not extracted_texts:
            return None

        # Calcula bounding box real dos elementos extraídos para centralização precisa
        xs0, ys0, xs1, ys1 = [], [], [], []
        for d in filtered_drawings:
            r = d["rect"]
            xs0.append(r.x0)
            ys0.append(r.y0)
            xs1.append(r.x1)
            ys1.append(r.y1)
        for im in extracted_images:
            xs0.append(im.bbox[0])
            ys0.append(im.bbox[1])
            xs1.append(im.bbox[2])
            ys1.append(im.bbox[3])
        for tx in extracted_texts:
            xs0.append(tx.bbox[0])
            ys0.append(tx.bbox[1])
            xs1.append(tx.bbox[2])
            ys1.append(tx.bbox[3])

        bx0, by0, bx1, by1 = min(xs0), min(ys0), max(xs1), max(ys1)
        if bx1 - bx0 < 1.0 or by1 - by0 < 1.0:
            bx0, by0, bx1, by1 = clip_rect.x0, clip_rect.y0, clip_rect.x1, clip_rect.y1

        return VectorContent(
            bounds=(bx0, by0, bx1, by1),
            drawings=filtered_drawings,
            images=extracted_images,
            texts=extracted_texts,
        )
    except Exception:
        return None
    finally:
        if own_cache:
            doc_cache.close_all()


def _compute_fit_transform(
    bounds: Tuple[float, float, float, float],
    target_x: float,
    target_y: float,
    target_w: float,
    target_h: float,
    pad: float = 4.0,
) -> Tuple[float, float, float, float, float]:
    """Calcula (scale, dx, dy, dw, dh) para encaixar `bounds` preservando proporção."""
    bx0, by0, bx1, by1 = bounds
    bw = max(1.0, bx1 - bx0)
    bh = max(1.0, by1 - by0)
    avail_w = max(4.0, target_w - pad * 2)
    avail_h = max(4.0, target_h - pad * 2)
    scale = min(avail_w / bw, avail_h / bh)
    dw = bw * scale
    dh = bh * scale
    dx = target_x + (target_w - dw) / 2.0
    dy = target_y + (target_h - dh) / 2.0
    return scale, dx, dy, dw, dh


def draw_vector_content_to_reportlab(
    c: rl_canvas.Canvas,
    vc: VectorContent,
    x: float,
    y_bottom: float,
    box_w: float,
    box_h: float,
    pad: float = 4.0,
) -> bool:
    """
    Renderiza `VectorContent` DIRETAMENTE como caminhos vetoriais nativos e texto vivo
    no canvas ReportLab — ZERO Form XObjects, ZERO Clipping Masks!
    """
    if vc is None or vc.is_empty:
        return False

    bx0, by0, bx1, by1 = vc.bounds
    scale, dx, dy, dw, dh = _compute_fit_transform(vc.bounds, x, y_bottom, box_w, box_h, pad=pad)

    def map_pt(px: float, py: float) -> Tuple[float, float]:
        return (
            dx + (px - bx0) * scale,
            dy + dh - (py - by0) * scale,
        )

    c.saveState()

    # Primeiro desenha imagens de fundo se houver (para que vetores/linhas fiquem nítidos por cima)
    for im in vc.images:
        ix0, iy0, ix1, iy1 = im.bbox
        tx0, ty_top = map_pt(ix0, iy0)
        tx1, ty_bot = map_pt(ix1, iy1)
        iw = max(1.0, tx1 - tx0)
        ih = max(1.0, ty_top - ty_bot)
        try:
            c.drawImage(
                ImageReader(io.BytesIO(im.img_bytes)),
                tx0,
                ty_bot,
                width=iw,
                height=ih,
                preserveAspectRatio=False,
                mask="auto",
            )
        except Exception:
            pass

    # Caminhos vetoriais nativos diretos
    for d in vc.drawings:
        items = d.get("items") or []
        if not items:
            continue

        fill = d.get("fill")
        stroke = d.get("color")
        do_fill = 1 if fill is not None else 0
        do_stroke = 1 if stroke is not None else 0
        if not do_fill and not do_stroke:
            continue

        path = c.beginPath()
        cur: Optional[Tuple[float, float]] = None
        subpath_open = False

        for it in items:
            op = it[0]
            if op == "l":
                p1, p2 = it[1], it[2]
                x1, y1 = map_pt(p1.x, p1.y)
                x2, y2 = map_pt(p2.x, p2.y)
                if cur is None or abs(x1 - cur[0]) > 0.02 or abs(y1 - cur[1]) > 0.02:
                    path.moveTo(x1, y1)
                    subpath_open = True
                path.lineTo(x2, y2)
                cur = (x2, y2)
            elif op == "c":
                p1, p2, p3, p4 = it[1], it[2], it[3], it[4]
                x1, y1 = map_pt(p1.x, p1.y)
                x2, y2 = map_pt(p2.x, p2.y)
                x3, y3 = map_pt(p3.x, p3.y)
                x4, y4 = map_pt(p4.x, p4.y)
                if cur is None or abs(x1 - cur[0]) > 0.02 or abs(y1 - cur[1]) > 0.02:
                    path.moveTo(x1, y1)
                    subpath_open = True
                path.curveTo(x2, y2, x3, y3, x4, y4)
                cur = (x4, y4)
            elif op == "re":
                r = it[1]
                rx0, ry_top = map_pt(r.x0, r.y0)
                rx1, ry_bot = map_pt(r.x1, r.y1)
                path.moveTo(rx0, ry_bot)
                path.lineTo(rx1, ry_bot)
                path.lineTo(rx1, ry_top)
                path.lineTo(rx0, ry_top)
                path.close()
                cur = None
                subpath_open = False
            elif op == "qu":
                q = it[1]
                q1 = map_pt(q.ul.x, q.ul.y)
                q2 = map_pt(q.ur.x, q.ur.y)
                q3 = map_pt(q.lr.x, q.lr.y)
                q4 = map_pt(q.ll.x, q.ll.y)
                path.moveTo(*q1)
                path.lineTo(*q2)
                path.lineTo(*q3)
                path.lineTo(*q4)
                path.close()
                cur = None
                subpath_open = False

        if d.get("closePath") and subpath_open:
            path.close()

        c.saveState()
        if do_fill:
            if len(fill) >= 3:
                c.setFillColorRGB(fill[0], fill[1], fill[2])
            elif len(fill) == 1:
                c.setFillColorRGB(fill[0], fill[0], fill[0])
            f_op = d.get("fill_opacity")
            if f_op is not None and f_op < 0.999:
                try:
                    c.setFillAlpha(max(0.0, min(1.0, float(f_op))))
                except Exception:
                    pass

        if do_stroke:
            if len(stroke) >= 3:
                c.setStrokeColorRGB(stroke[0], stroke[1], stroke[2])
            elif len(stroke) == 1:
                c.setStrokeColorRGB(stroke[0], stroke[0], stroke[0])
            s_op = d.get("stroke_opacity")
            if s_op is not None and s_op < 0.999:
                try:
                    c.setStrokeAlpha(max(0.0, min(1.0, float(s_op))))
                except Exception:
                    pass
            lw = float(d.get("width") or 0.5) * scale
            c.setLineWidth(max(0.18, lw))

            cap = d.get("lineCap")
            if isinstance(cap, (tuple, list)) and cap:
                c.setLineCap(int(cap[0]) if int(cap[0]) in (0, 1, 2) else 0)
            join = d.get("lineJoin")
            if join is not None:
                c.setLineJoin(int(join) if int(join) in (0, 1, 2) else 0)

            dashes, phase = _parse_dashes(d.get("dashes"))
            if dashes:
                scaled_dashes = [max(0.4, v * scale) for v in dashes]
                c.setDash(scaled_dashes, phase * scale)

        fill_mode = 0 if d.get("even_odd") else 1  # 0 = even-odd, 1 = non-zero winding
        c.drawPath(path, stroke=do_stroke, fill=do_fill, fillMode=fill_mode)
        c.restoreState()

    # Textos vivos editáveis (medidas, notas internas dos aviamentos)
    for tx in vc.texts:
        ox, oy = map_pt(tx.origin[0], tx.origin[1])
        font = "Helvetica"
        if tx.bold and tx.italic:
            font = "Helvetica-BoldOblique"
        elif tx.bold:
            font = "Helvetica-Bold"
        elif tx.italic:
            font = "Helvetica-Oblique"
        fsize = max(3.5, min(28.0, tx.size * scale))
        c.saveState()
        c.setFont(font, fsize)
        c.setFillColorRGB(tx.color[0], tx.color[1], tx.color[2])
        c.drawString(ox, oy, tx.text)
        c.restoreState()

    c.restoreState()
    return True


def vector_content_to_svg_elements(
    vc: VectorContent,
    x: float,
    y_top: float,
    box_w: float,
    box_h: float,
    pad: float = 4.0,
    group_id: Optional[str] = None,
) -> str:
    """
    Serializa `VectorContent` em elementos SVG planos (<path>, <image>, <text>)
    dentro de um grupo nomeado <g id="..."> — 100% editável em camadas no Adobe Illustrator.
    """
    if vc is None or vc.is_empty:
        return ""

    bx0, by0, bx1, by1 = vc.bounds
    scale, dx, dy, dw, dh = _compute_fit_transform(vc.bounds, x, y_top, box_w, box_h, pad=pad)

    def map_pt(px: float, py: float) -> Tuple[float, float]:
        return (
            dx + (px - bx0) * scale,
            dy + (py - by0) * scale,
        )

    out: List[str] = []
    if group_id:
        safe_id = re.sub(r"[^a-zA-Z0-9_\-]", "_", group_id)
        out.append(f'<g id="{safe_id}">')

    # Imagens originais embutidas
    for im in vc.images:
        ix0, iy0, ix1, iy1 = im.bbox
        tx0, ty0 = map_pt(ix0, iy0)
        tx1, ty1 = map_pt(ix1, iy1)
        iw = max(1.0, tx1 - tx0)
        ih = max(1.0, ty1 - ty0)
        mime = "image/jpeg" if im.ext == "jpeg" else "image/png"
        b64 = base64.b64encode(im.img_bytes).decode("ascii")
        out.append(
            f'<image x="{tx0:.2f}" y="{ty0:.2f}" width="{iw:.2f}" height="{ih:.2f}" '
            f'preserveAspectRatio="none" xlink:href="data:{mime};base64,{b64}"/>'
        )

    # Caminhos vetoriais diretos
    cap_names = {0: "butt", 1: "round", 2: "square"}
    join_names = {0: "miter", 1: "round", 2: "bevel"}

    for d in vc.drawings:
        items = d.get("items") or []
        if not items:
            continue
        fill = d.get("fill")
        stroke = d.get("color")
        if fill is None and stroke is None:
            continue

        d_parts: List[str] = []
        cur: Optional[Tuple[float, float]] = None
        subpath_open = False
        for it in items:
            op = it[0]
            if op == "l":
                p1, p2 = it[1], it[2]
                x1, y1 = map_pt(p1.x, p1.y)
                x2, y2 = map_pt(p2.x, p2.y)
                if cur is None or abs(x1 - cur[0]) > 0.02 or abs(y1 - cur[1]) > 0.02:
                    d_parts.append(f"M{x1:.2f} {y1:.2f}")
                    subpath_open = True
                d_parts.append(f"L{x2:.2f} {y2:.2f}")
                cur = (x2, y2)
            elif op == "c":
                p1, p2, p3, p4 = it[1], it[2], it[3], it[4]
                x1, y1 = map_pt(p1.x, p1.y)
                x2, y2 = map_pt(p2.x, p2.y)
                x3, y3 = map_pt(p3.x, p3.y)
                x4, y4 = map_pt(p4.x, p4.y)
                if cur is None or abs(x1 - cur[0]) > 0.02 or abs(y1 - cur[1]) > 0.02:
                    d_parts.append(f"M{x1:.2f} {y1:.2f}")
                    subpath_open = True
                d_parts.append(f"C{x2:.2f} {y2:.2f} {x3:.2f} {y3:.2f} {x4:.2f} {y4:.2f}")
                cur = (x4, y4)
            elif op == "re":
                r = it[1]
                rx0, ry0 = map_pt(r.x0, r.y0)
                rx1, ry1 = map_pt(r.x1, r.y1)
                d_parts.append(f"M{rx0:.2f} {ry0:.2f}H{rx1:.2f}V{ry1:.2f}H{rx0:.2f}Z")
                cur = None
                subpath_open = False
            elif op == "qu":
                q = it[1]
                q1 = map_pt(q.ul.x, q.ul.y)
                q2 = map_pt(q.ur.x, q.ur.y)
                q3 = map_pt(q.lr.x, q.lr.y)
                q4 = map_pt(q.ll.x, q.ll.y)
                d_parts.append(f"M{q1[0]:.2f} {q1[1]:.2f}L{q2[0]:.2f} {q2[1]:.2f}L{q3[0]:.2f} {q3[1]:.2f}L{q4[0]:.2f} {q4[1]:.2f}Z")
                cur = None
                subpath_open = False

        if d.get("closePath") and subpath_open:
            d_parts.append("Z")
        if not d_parts:
            continue

        attrs = [f'd="{" ".join(d_parts)}"']
        if fill is not None:
            attrs.append(f'fill="{_rgb_to_hex(fill)}"')
            if d.get("even_odd"):
                attrs.append('fill-rule="evenodd"')
            f_op = d.get("fill_opacity")
            if f_op is not None and f_op < 0.999:
                attrs.append(f'fill-opacity="{max(0.0, min(1.0, float(f_op))):.3f}"')
        else:
            attrs.append('fill="none"')

        if stroke is not None:
            attrs.append(f'stroke="{_rgb_to_hex(stroke)}"')
            lw = max(0.18, float(d.get("width") or 0.5) * scale)
            attrs.append(f'stroke-width="{lw:.2f}"')
            s_op = d.get("stroke_opacity")
            if s_op is not None and s_op < 0.999:
                attrs.append(f'stroke-opacity="{max(0.0, min(1.0, float(s_op))):.3f}"')
            cap = d.get("lineCap")
            if isinstance(cap, (tuple, list)) and cap and int(cap[0]) in cap_names and int(cap[0]) != 0:
                attrs.append(f'stroke-linecap="{cap_names[int(cap[0])]}"')
            join = d.get("lineJoin")
            if join is not None and int(join) in join_names and int(join) != 0:
                attrs.append(f'stroke-linejoin="{join_names[int(join)]}"')
            dashes, phase = _parse_dashes(d.get("dashes"))
            if dashes:
                d_str = ",".join(f"{max(0.4, v * scale):.2f}" for v in dashes)
                attrs.append(f'stroke-dasharray="{d_str}"')
                if phase > 0:
                    attrs.append(f'stroke-dashoffset="{phase * scale:.2f}"')
        else:
            attrs.append('stroke="none"')

        out.append(f"<path {' '.join(attrs)}/>")

    # Textos vivos
    for tx in vc.texts:
        ox, oy = map_pt(tx.origin[0], tx.origin[1])
        fsize = max(3.5, min(28.0, tx.size * scale))
        weight = ' font-weight="bold"' if tx.bold else ""
        style = ' font-style="italic"' if tx.italic else ""
        fill_hex = _rgb_to_hex(tx.color)
        out.append(
            f'<text x="{ox:.2f}" y="{oy:.2f}" font-family="Helvetica, Arial, sans-serif" '
            f'font-size="{fsize:.2f}" fill="{fill_hex}"{weight}{style}>{xml_escape(tx.text)}</text>'
        )

    if group_id:
        out.append("</g>")
    return "\n".join(out)


def convert_pdf_or_ai_to_clean_svg(
    src_path: str | Path,
    out_svg_path: Path,
    src_page: int = 0,
    src_clip: Optional[List[float]] = None,
) -> Optional[Path]:
    """
    Converte um shape ou asset vetorial (.ai / .pdf) em um .SVG limpo de caminhos puros
    para permitir colorização vetorial automática (sem nunca cair para PNG rasterizado!).
    """
    vc = extract_vector_content(src_path, src_page=src_page, src_clip=src_clip)
    if vc is None or not vc.drawings:
        return None
    bx0, by0, bx1, by1 = vc.bounds
    bw = max(10.0, bx1 - bx0)
    bh = max(10.0, by1 - by0)
    pad = max(4.0, min(bw, bh) * 0.03)
    vw = bw + pad * 2
    vh = bh + pad * 2
    inner = vector_content_to_svg_elements(vc, 0.0, 0.0, vw, vh, pad=pad, group_id="Shape_Vector")
    svg_text = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'viewBox="0 0 {vw:.2f} {vh:.2f}" width="{vw:.2f}" height="{vh:.2f}">\n'
        f"{inner}\n"
        "</svg>\n"
    )
    out_svg_path.parent.mkdir(parents=True, exist_ok=True)
    out_svg_path.write_text(svg_text, encoding="utf-8")
    return out_svg_path
