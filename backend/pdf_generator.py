"""
Gerador de Ficha Técnica Oficial Clio Style 100% Vetorial e Editável no Adobe Illustrator.

Produz simultaneamente (com layout idêntico):
1. PDF Multi-página 100% vetorial plano (.pdf) — ZERO Form XObjects, ZERO Clipping Masks,
   todos os caminhos vetoriais (shape, colorways, aviamentos 01..07, aplicações 08..16,
   logo Clio, setas, moldura) e textos vivos desenhados diretamente na página!
2. Arquivo .AI compatível com Adobe Illustrator (.ai) — mesmo motor vetorial plano com
   caixas de prancheta A4 (MediaBox/CropBox/TrimBox/ArtBox) configuradas.
3. Arquivo .SVG em Camadas Nomeadas (.svg) — todas as páginas lado a lado com camadas
   nomeadas (<g id="Pagina_01_...">, <g id="P1_Cabecalho">, <g id="P1_Desenho_Tecnico">,
   <g id="P1_Aviamentos">, etc.), abrindo instantaneamente no Illustrator sem caixa de
   diálogo de PDF, 100% editável!
"""

from __future__ import annotations

import base64
import io
import math
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape as xml_escape

import fitz
from PIL import Image
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from .config import ASSETS_DIR, BUNDLED_ASSETS_DIR
from .templates_catalog import PRODUCT_TYPES, resolve_pantone_hex
from .vector_colorizer import generate_colored_shape
from .vector_renderer import (
    VectorContent,
    VectorDocumentCache,
    draw_vector_content_to_reportlab,
    extract_vector_content,
    vector_content_to_svg_elements,
)

PAGE_W, PAGE_H = A4  # 595.28 x 841.89 pt
MARGIN_X = 12.0
RIGHT_X = PAGE_W - 12.0  # ~583.28
TOP_Y = PAGE_H - 12.0
FOOTER_H = 22.0
BOT_Y = 12.0 + FOOTER_H  # 34.0
SVG_PAGE_GAP = 36.0


def _norm_hex(hex_str: str, fallback: str = "#222222") -> str:
    try:
        h = (hex_str or fallback).strip()
        if not h.startswith("#"):
            h = "#" + h
        if len(h) == 4:
            h = "#" + "".join(ch * 2 for ch in h[1:])
        if len(h) != 7:
            return fallback
        int(h[1:], 16)
        return h.upper()
    except Exception:
        return fallback


def _hex_to_rl(hex_str: str, fallback: str = "#222222"):
    return colors.HexColor(_norm_hex(hex_str, fallback))


def _y_top(top_pt: float) -> float:
    """Converte coordenada medida a partir do topo (PyMuPDF) para ReportLab (origem inferior)."""
    return PAGE_H - top_pt


def _safe_id(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_\-]", "_", (name or "Group").strip()) or "Group"


def _is_vector_file(path_str: Optional[str]) -> bool:
    if not path_str:
        return False
    p = Path(path_str)
    return p.exists() and p.is_file() and p.suffix.lower() in (".pdf", ".ai", ".svg")


def _encode_image_for_svg(img_path: Path) -> Optional[Tuple[str, str, int, int]]:
    """Retorna (mime, base64_data, iw, ih) otimizado para embutir em SVG editável."""
    try:
        with Image.open(img_path) as im:
            iw, ih = im.size
            if iw <= 0 or ih <= 0:
                return None
            ext = img_path.suffix.lower()
            if ext in (".jpg", ".jpeg") and im.mode == "RGB":
                return "image/jpeg", base64.b64encode(img_path.read_bytes()).decode("ascii"), iw, ih
            if ext == ".png" and im.mode in ("RGB", "RGBA"):
                return "image/png", base64.b64encode(img_path.read_bytes()).decode("ascii"), iw, ih
            buf = io.BytesIO()
            if im.mode in ("RGBA", "LA", "P"):
                im.convert("RGBA").save(buf, format="PNG")
                return "image/png", base64.b64encode(buf.getvalue()).decode("ascii"), iw, ih
            im.convert("RGB").save(buf, format="JPEG", quality=90)
            return "image/jpeg", base64.b64encode(buf.getvalue()).decode("ascii"), iw, ih
    except Exception:
        return None


class DualSheetCanvas:
    """
    Desenha simultaneamente em:
    1) ReportLab Canvas (PDF vetorial plano direto — ZERO Form XObjects, ZERO Clipping Masks)
    2) SVG em Camadas Nomeadas (todas as páginas lado a lado, 100% editável no Illustrator)
    """

    def __init__(self, pdf_path: Path, total_pages: int, title: str, author: str, emit_svg: bool = True) -> None:
        self.c = canvas.Canvas(str(pdf_path), pagesize=A4)
        self.c.setTitle(title)
        self.c.setAuthor(author or "Clio Style")
        self.c.setCreator("Clio Files Studio (100% Vector Editable)")
        self.total_pages = max(1, total_pages)
        self.emit_svg = emit_svg
        self.page_index = 0
        self._ox = 0.0  # Offset horizontal da página atual no SVG
        self._svg_pages: List[str] = []
        self._cur_page_lines: List[str] = []
        self._open_layer: Optional[str] = None
        self._cur_page_id = "Pagina_01"

    def begin_page(self, page_index: int, page_layer_name: str) -> None:
        self.page_index = page_index
        self._ox = page_index * (PAGE_W + SVG_PAGE_GAP)
        self._cur_page_id = _safe_id(page_layer_name)
        self._cur_page_lines = []
        self._open_layer = None
        if self.emit_svg:
            # Fundo branco da prancheta A4 no SVG (camada separada fácil de ocultar)
            self._cur_page_lines.append(
                f'  <g id="{self._cur_page_id}_Fundo_Prancheta">'
                f'<rect x="{self._ox:.2f}" y="0" width="{PAGE_W:.2f}" height="{PAGE_H:.2f}" fill="#FFFFFF" stroke="#CCCCCC" stroke-width="0.5"/>'
                f"</g>"
            )

    def set_layer(self, layer_name: str) -> None:
        if not self.emit_svg:
            return
        if self._open_layer is not None:
            self._cur_page_lines.append("  </g>")
        lid = _safe_id(layer_name)
        self._cur_page_lines.append(f'  <g id="{lid}">')
        self._open_layer = lid

    def end_page(self) -> None:
        self.c.showPage()
        if self.emit_svg:
            if self._open_layer is not None:
                self._cur_page_lines.append("  </g>")
                self._open_layer = None
            page_svg = f'<g id="{self._cur_page_id}">\n' + "\n".join(self._cur_page_lines) + "\n</g>"
            self._svg_pages.append(page_svg)
            self._cur_page_lines = []

    def _sx(self, x: float) -> float:
        return self._ox + x

    def _sy(self, y_rl: float) -> float:
        return PAGE_H - y_rl

    def rect(
        self,
        x: float,
        y_bottom: float,
        w: float,
        h: float,
        stroke_hex: Optional[str] = None,
        fill_hex: Optional[str] = None,
        line_width: float = 0.8,
    ) -> None:
        self.c.saveState()
        if stroke_hex:
            self.c.setStrokeColor(_hex_to_rl(stroke_hex))
            self.c.setLineWidth(line_width)
        if fill_hex:
            self.c.setFillColor(_hex_to_rl(fill_hex))
        self.c.rect(x, y_bottom, w, h, stroke=1 if stroke_hex else 0, fill=1 if fill_hex else 0)
        self.c.restoreState()

        if self.emit_svg:
            sx = self._sx(x)
            sy = self._sy(y_bottom + h)
            f_attr = _norm_hex(fill_hex) if fill_hex else "none"
            s_attr = _norm_hex(stroke_hex) if stroke_hex else "none"
            sw = f' stroke-width="{line_width:.2f}"' if stroke_hex else ""
            self._cur_page_lines.append(
                f'    <rect x="{sx:.2f}" y="{sy:.2f}" width="{w:.2f}" height="{h:.2f}" fill="{f_attr}" stroke="{s_attr}"{sw}/>'
            )

    def line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        stroke_hex: str = "#1A1A1A",
        line_width: float = 0.8,
        dash: Optional[Tuple[float, float]] = None,
        line_cap: int = 0,
    ) -> None:
        self.c.saveState()
        self.c.setStrokeColor(_hex_to_rl(stroke_hex))
        self.c.setLineWidth(line_width)
        self.c.setLineCap(line_cap)
        if dash:
            self.c.setDash(dash[0], dash[1])
        self.c.line(x1, y1, x2, y2)
        self.c.restoreState()

        if self.emit_svg:
            cap_map = {0: "butt", 1: "round", 2: "square"}
            dash_attr = f' stroke-dasharray="{dash[0]:.2f},{dash[1]:.2f}"' if dash else ""
            cap_attr = f' stroke-linecap="{cap_map.get(line_cap, "butt")}"' if line_cap else ""
            self._cur_page_lines.append(
                f'    <line x1="{self._sx(x1):.2f}" y1="{self._sy(y1):.2f}" '
                f'x2="{self._sx(x2):.2f}" y2="{self._sy(y2):.2f}" '
                f'stroke="{_norm_hex(stroke_hex)}" stroke-width="{line_width:.2f}"{dash_attr}{cap_attr}/>'
            )

    def circle(
        self,
        cx: float,
        cy: float,
        r: float,
        stroke_hex: Optional[str] = None,
        fill_hex: Optional[str] = None,
        line_width: float = 0.8,
    ) -> None:
        self.c.saveState()
        if stroke_hex:
            self.c.setStrokeColor(_hex_to_rl(stroke_hex))
            self.c.setLineWidth(line_width)
        if fill_hex:
            self.c.setFillColor(_hex_to_rl(fill_hex))
        self.c.circle(cx, cy, r, stroke=1 if stroke_hex else 0, fill=1 if fill_hex else 0)
        self.c.restoreState()

        if self.emit_svg:
            f_attr = _norm_hex(fill_hex) if fill_hex else "none"
            s_attr = _norm_hex(stroke_hex) if stroke_hex else "none"
            sw = f' stroke-width="{line_width:.2f}"' if stroke_hex else ""
            self._cur_page_lines.append(
                f'    <circle cx="{self._sx(cx):.2f}" cy="{self._sy(cy):.2f}" r="{r:.2f}" fill="{f_attr}" stroke="{s_attr}"{sw}/>'
            )

    def text(
        self,
        x: float,
        y: float,
        txt: str,
        font: str = "Helvetica",
        size: float = 8.0,
        fill_hex: str = "#111111",
        align: str = "left",
    ) -> None:
        s = str(txt or "")
        if not s:
            return
        self.c.saveState()
        self.c.setFont(font, size)
        self.c.setFillColor(_hex_to_rl(fill_hex))
        if align == "center":
            self.c.drawCentredString(x, y, s)
        elif align == "right":
            self.c.drawRightString(x, y, s)
        else:
            self.c.drawString(x, y, s)
        self.c.restoreState()

        if self.emit_svg:
            anchor = {"left": "start", "center": "middle", "right": "end"}.get(align, "start")
            weight = ' font-weight="bold"' if "Bold" in font else ""
            style = ' font-style="italic"' if ("Oblique" in font or "Italic" in font) else ""
            anchor_attr = f' text-anchor="{anchor}"' if anchor != "start" else ""
            self._cur_page_lines.append(
                f'    <text x="{self._sx(x):.2f}" y="{self._sy(y):.2f}" '
                f'font-family="Helvetica, Arial, sans-serif" font-size="{size:.2f}" '
                f'fill="{_norm_hex(fill_hex)}"{weight}{style}{anchor_attr}>{xml_escape(s)}</text>'
            )

    def string_width(self, txt: str, font: str, size: float) -> float:
        return float(self.c.stringWidth(txt or "", font, size))

    def wrap_text(self, txt: str, font: str, size: float, max_w: float) -> List[str]:
        words = (txt or "").split()
        lines: List[str] = []
        cur = ""
        for w in words:
            test = (cur + " " + w).strip()
            if self.string_width(test, font, size) <= max_w:
                cur = test
            else:
                if cur:
                    lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        return lines

    def draw_image_fit(
        self,
        img_path: Optional[str],
        x: float,
        y_bottom: float,
        box_w: float,
        box_h: float,
        pad: float = 4.0,
        group_id: Optional[str] = None,
    ) -> bool:
        if not img_path:
            return False
        p = Path(img_path)
        if not p.exists() or not p.is_file():
            return False
        try:
            with Image.open(p) as im:
                iw, ih = im.size
            if iw <= 0 or ih <= 0:
                return False
            avail_w = max(4.0, box_w - pad * 2)
            avail_h = max(4.0, box_h - pad * 2)
            scale = min(avail_w / iw, avail_h / ih)
            dw = iw * scale
            dh = ih * scale
            dx = x + (box_w - dw) / 2.0
            dy = y_bottom + (box_h - dh) / 2.0
            self.c.drawImage(ImageReader(str(p)), dx, dy, width=dw, height=dh, preserveAspectRatio=True, mask="auto")

            if self.emit_svg:
                enc = _encode_image_for_svg(p)
                if enc:
                    mime, b64, _, _ = enc
                    sx = self._sx(dx)
                    sy = self._sy(dy + dh)
                    img_el = (
                        f'<image x="{sx:.2f}" y="{sy:.2f}" width="{dw:.2f}" height="{dh:.2f}" '
                        f'preserveAspectRatio="xMidYMid meet" xlink:href="data:{mime};base64,{b64}"/>'
                    )
                    if group_id:
                        self._cur_page_lines.append(f'    <g id="{_safe_id(group_id)}">{img_el}</g>')
                    else:
                        self._cur_page_lines.append(f"    {img_el}")
            return True
        except Exception:
            return False

    def draw_vector_fit(
        self,
        vc: Optional[VectorContent],
        x: float,
        y_bottom: float,
        box_w: float,
        box_h: float,
        pad: float = 4.0,
        group_id: Optional[str] = None,
    ) -> bool:
        if vc is None or vc.is_empty:
            return False
        ok = draw_vector_content_to_reportlab(self.c, vc, x, y_bottom, box_w, box_h, pad=pad)
        if ok and self.emit_svg:
            svg_chunk = vector_content_to_svg_elements(
                vc,
                self._sx(x),
                self._sy(y_bottom + box_h),
                box_w,
                box_h,
                pad=pad,
                group_id=group_id,
            )
            if svg_chunk:
                self._cur_page_lines.append(svg_chunk)
        return ok

    def save_pdf(self) -> None:
        self.c.save()

    def write_svg(self, out_svg_path: Path) -> None:
        if not self.emit_svg:
            return
        total_w = self.total_pages * PAGE_W + max(0, self.total_pages - 1) * SVG_PAGE_GAP
        svg_doc = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'viewBox="0 0 {total_w:.2f} {PAGE_H:.2f}" width="{total_w:.2f}pt" height="{PAGE_H:.2f}pt">\n'
            + "\n".join(self._svg_pages)
            + "\n</svg>\n"
        )
        out_svg_path.parent.mkdir(parents=True, exist_ok=True)
        out_svg_path.write_text(svg_doc, encoding="utf-8")


# =============================================================================
# ELEMENTOS DE LAYOUT DA FICHA CLIO STYLE (100% VETORIAIS E EDITÁVEIS)
# =============================================================================
def _draw_cross_x(dc: DualSheetCanvas, x: float, y_bottom: float, w: float, h: float, pad_x: float = 28, pad_y: float = 18) -> None:
    x0 = x + min(pad_x, w * 0.22)
    x1 = x + w - min(pad_x, w * 0.22)
    y0 = y_bottom + min(pad_y, h * 0.16)
    y1 = y_bottom + h - min(pad_y + 10, h * 0.24)
    dc.line(x0, y0, x1, y1, "#444444", 1.1)
    dc.line(x0, y1, x1, y0, "#444444", 1.1)


def _load_clio_logo_vector(cache: VectorDocumentCache) -> Optional[VectorContent]:
    for candidate in (ASSETS_DIR / "clio_logo.svg", BUNDLED_ASSETS_DIR / "clio_logo.svg"):
        if candidate.exists():
            vc = extract_vector_content(candidate, cache=cache)
            if vc and not vc.is_empty:
                return vc
    return None


def _draw_clio_logo(
    dc: DualSheetCanvas,
    x: float,
    y_bottom: float,
    w: float,
    h: float,
    logo_vc: Optional[VectorContent] = None,
) -> None:
    if logo_vc and not logo_vc.is_empty:
        if dc.draw_vector_fit(logo_vc, x, y_bottom, w, h, pad=8.0, group_id="Logo_Clio_Vetorial"):
            return
    # Fallback vetorial puro (nunca usa PNG rasterizado de baixa resolução!)
    cx = x + w / 2.0
    cy = y_bottom + h / 2.0
    dc.text(cx - 6, cy - 4, "CLiO", "Helvetica-Bold", 24, "#222222", align="center")
    dc.circle(cx + 26, cy + 5, 5, fill_hex="#F08226")
    dc.text(cx + 16, cy - 14, "style", "Helvetica", 8, "#555555", align="center")


def _draw_outer_frame_and_footer(dc: DualSheetCanvas, page_num: int, total_pages: int) -> None:
    dc.set_layer(f"P{page_num}_Moldura_e_Rodape")
    dc.rect(MARGIN_X, 12.0, RIGHT_X - MARGIN_X, PAGE_H - 24.0, stroke_hex="#1A1A1A", line_width=1.2)
    dc.rect(MARGIN_X, 12.0, RIGHT_X - MARGIN_X, FOOTER_H, fill_hex="#1A1A1A")
    dc.text(RIGHT_X - 10.0, 19.5, f"page: {page_num:02d}/{total_pages:02d}", "Helvetica-Bold", 9.0, "#FFFFFF", align="right")


def _draw_full_header(
    dc: DualSheetCanvas,
    page_num: int,
    header: Dict[str, str],
    header_layout: str = "4col",
    logo_vc: Optional[VectorContent] = None,
) -> None:
    dc.set_layer(f"P{page_num}_Cabecalho")
    top_y = _y_top(12.0)
    bot_y = _y_top(102.0)
    h = top_y - bot_y  # 90 pt

    logo_x1 = 114.0
    dc.line(logo_x1, bot_y, logo_x1, top_y, "#1A1A1A", 1.2)
    dc.line(MARGIN_X, bot_y, RIGHT_X, bot_y, "#1A1A1A", 1.2)
    _draw_clio_logo(dc, MARGIN_X, bot_y, logo_x1 - MARGIN_X, h, logo_vc=logo_vc)

    row_h = h / 3.0

    if header_layout in ("3col", "3col_mod"):
        col_w = (RIGHT_X - logo_x1) / 3.0
        cols = [logo_x1 + i * col_w for i in range(4)]
        for cx in cols[1:-1]:
            dc.line(cx, bot_y, cx, top_y, "#1A1A1A", 0.7)
        for r in (1, 2):
            ry = bot_y + r * row_h
            dc.line(logo_x1, ry, RIGHT_X, ry, "#1A1A1A", 0.7)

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
            fx = cols[col_i] + 6.0
            fy = bot_y + row_i * row_h
            dc.text(fx, fy + row_h - 10.5, label, "Helvetica-Bold", 7.4, "#111111")
            dc.text(fx, fy + 6.0, str(val or "")[:34], "Helvetica", 8.4, "#111111")
        return

    # 4 columns layout (ex: CP025.1)
    col_w = (RIGHT_X - logo_x1) / 4.0
    cols = [logo_x1 + i * col_w for i in range(5)]
    for cx in cols[1:-1]:
        dc.line(cx, bot_y, cx, top_y, "#1A1A1A", 0.7)
    for r in (1, 2):
        ry = bot_y + r * row_h
        dc.line(logo_x1, ry, cols[3], ry, "#1A1A1A", 0.7)

    mid_col4 = bot_y + h / 2.0
    dc.line(cols[3], mid_col4, RIGHT_X, mid_col4, "#1A1A1A", 0.7)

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
        fx = cols[col_i] + 5.0
        fy = bot_y + row_i * row_h
        dc.text(fx, fy + row_h - 10.5, label, "Helvetica-Bold", 7.2, "#111111")
        dc.text(fx, fy + 6.0, str(val or "")[:28], "Helvetica", 8.2, "#111111")

    fx4 = cols[3] + 5.0
    dc.text(fx4, top_y - 11.0, "Approved by:", "Helvetica-Bold", 7.4, "#111111")
    app_lines = (header.get("approved_by", "") or "Nome\nData").replace(" | ", "\n").splitlines()
    ay = top_y - 22.0
    for ln in app_lines[:2]:
        dc.text(fx4, ay, ln[:24], "Helvetica", 7.8, "#111111")
        ay -= 10.0

    dc.text(fx4, mid_col4 - 11.0, "Sent to china:", "Helvetica-Bold", 7.4, "#111111")
    sent_lines = (header.get("sent_to_china", "") or "Nome\nData").replace(" | ", "\n").splitlines()
    sy = mid_col4 - 22.0
    for ln in sent_lines[:2]:
        dc.text(fx4, sy, ln[:24], "Helvetica", 7.8, "#111111")
        sy -= 10.0


def _draw_materials_header(dc: DualSheetCanvas, page_num: int, logo_vc: Optional[VectorContent] = None) -> None:
    dc.set_layer(f"P{page_num}_Cabecalho")
    top_y = _y_top(12.0)
    bot_y = _y_top(102.0)
    logo_x1 = 118.0
    dc.rect(MARGIN_X, bot_y, logo_x1 - MARGIN_X, top_y - bot_y, stroke_hex="#1A1A1A", line_width=1.2)
    _draw_clio_logo(dc, MARGIN_X, bot_y, logo_x1 - MARGIN_X, top_y - bot_y, logo_vc=logo_vc)
    dc.text(logo_x1 + 10.0, top_y - 16.0, "MATERIAL(S):", "Helvetica-Bold", 8.5, "#111111")


def _draw_callouts(
    dc: DualSheetCanvas,
    page_num: int,
    callouts: List[Dict[str, Any]],
    area_x: float,
    area_y_bottom: float,
    area_w: float,
    area_h: float,
) -> None:
    dc.set_layer(f"P{page_num}_Setas_e_Chamadas")
    for co in callouts or []:
        label = str(co.get("label", "")).strip()
        if not label:
            continue
        kind = co.get("kind", "detail")
        color_hex = "#D92323" if kind == "material" else "#0095D9"

        lx = area_x + float(co.get("x", 0.1)) * area_w
        ly = area_y_bottom + (1.0 - float(co.get("y", 0.1))) * area_h
        tx = area_x + float(co.get("tx", 0.5)) * area_w
        ty = area_y_bottom + (1.0 - float(co.get("ty", 0.5))) * area_h

        dc.line(lx, ly, tx, ty, color_hex, 1.1)
        dc.circle(tx, ty, 2.0, fill_hex=color_hex)

        tw = dc.string_width(label, "Helvetica-Bold", 9.0)
        dc.rect(lx - tw / 2.0 - 2.5, ly - 4.5, tw + 5.0, 11.0, fill_hex="#FFFFFF")
        dc.text(lx, ly - 2.5, label, "Helvetica-Bold", 9.0, "#111111", align="center")


def _draw_zipper_y(
    dc: DualSheetCanvas,
    x: float,
    y_bottom: float,
    fabric_hex: str,
    teeth_hex: str,
    fabric_pantone: str,
    teeth_pantone: str,
) -> None:
    fab_hex = _norm_hex(fabric_hex, "#1D1D1B")
    teeth_h = _norm_hex(teeth_hex, "#97999B")

    cx = x + 28.0
    top = y_bottom + 98.0
    mid = y_bottom + 54.0
    bot = y_bottom + 24.0

    # Outer Y shape (fabric)
    dc.line(cx - 22.0, top, cx, mid, fab_hex, 10.0)
    dc.line(cx + 22.0, top, cx, mid, fab_hex, 10.0)
    dc.line(cx, mid, cx, bot, fab_hex, 10.0)

    # Inner teeth line (dashed subtle center)
    dc.line(cx - 20.0, top - 1.0, cx, mid, teeth_h, 2.6, dash=(2.0, 2.0))
    dc.line(cx + 20.0, top - 1.0, cx, mid, teeth_h, 2.6, dash=(2.0, 2.0))
    dc.line(cx, mid, cx, bot + 1.0, teeth_h, 2.6, dash=(2.0, 2.0))

    sw_x = x + 2.0
    dc.rect(sw_x, y_bottom + 9.0, 9.0, 9.0, stroke_hex="#888888", fill_hex=fab_hex, line_width=0.4)
    dc.text(sw_x + 12.0, y_bottom + 11.5, (fabric_pantone or "PANTONE BLACK C")[:26], "Helvetica", 5.5, "#222222")

    dc.rect(sw_x, y_bottom - 3.0, 9.0, 9.0, stroke_hex="#888888", fill_hex=teeth_h, line_width=0.4)
    dc.text(sw_x + 12.0, y_bottom - 0.5, (teeth_pantone or "PANTONE COOL GRAY 7 C")[:26], "Helvetica", 5.5, "#222222")


def _apply_illustrator_artboard_boxes(pdf_path: Path) -> None:
    """
    Garante que cada página do PDF tenha MediaBox, CropBox, TrimBox e ArtBox A4 consistentes
    (sem adicionar nenhum Form XObject nem Clipping Mask!), facilitando a abertura multi-prancheta
    no Adobe Illustrator.
    """
    try:
        doc = fitz.open(str(pdf_path))
        for page in doc:
            r = page.rect
            page.set_cropbox(r)
            try:
                page.set_trimbox(r)
                page.set_artbox(fitz.Rect(MARGIN_X, 12.0, RIGHT_X, PAGE_H - 12.0))
            except Exception:
                pass
        tmp = pdf_path.with_suffix(".boxes.pdf")
        doc.save(str(tmp), deflate=True, garbage=2)
        doc.close()
        shutil.move(str(tmp), str(pdf_path))
    except Exception:
        pass


def generate_clio_pdf(
    sheet_data: Dict[str, Any],
    out_pdf_path: Path,
    out_ai_path: Optional[Path] = None,
    out_svg_path: Optional[Path] = None,
) -> Tuple[Path, Optional[Path]]:
    """
    Gera a Ficha Técnica Oficial Clio Style 100% vetorial e editável:
    - `out_pdf_path`: PDF multi-página com vetores planos diretos (ZERO Form XObjects / Clipping Masks)
    - `out_ai_path`: cópia `.ai` PDF-compatible 100% vetorial editável
    - `out_svg_path`: (opcional) arquivo `.svg` com todas as páginas lado a lado e camadas nomeadas
      para abertura instantânea 100% editável no Adobe Illustrator!
    """
    out_pdf_path.parent.mkdir(parents=True, exist_ok=True)
    if out_svg_path is None and out_ai_path is not None:
        out_svg_path = out_ai_path.with_suffix(".svg")

    header = sheet_data.get("header", {})
    header_layout = sheet_data.get("header_layout", "4col")
    ptype_id = sheet_data.get("product_type", "lunchbag")
    tpl = PRODUCT_TYPES.get(ptype_id, PRODUCT_TYPES["lunchbag"])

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

    materials_with_photos = [
        m for m in reindexed_materials if any(im and Path(im).exists() for im in m.get("images", []))
    ]
    mat_pages = math.ceil(len(materials_with_photos) / 3) if materials_with_photos else 0
    total_pages = 3 + mat_pages

    title = f"Clio Style - {header.get('reference', '')} - {header.get('item', '')}"
    author = header.get("designer", "Clio Style")

    uid = uuid.uuid4().hex[:8]
    tmp_pdf = out_pdf_path.with_name(f".{out_pdf_path.name}.{uid}.tmp")
    tmp_svg = out_svg_path.with_name(f".{out_svg_path.name}.{uid}.tmp") if out_svg_path else None
    tmp_ai = out_ai_path.with_name(f".{out_ai_path.name}.{uid}.tmp") if out_ai_path else None

    dc = DualSheetCanvas(
        tmp_pdf,
        total_pages=total_pages,
        title=title,
        author=author,
        emit_svg=out_svg_path is not None,
    )

    col_w = (RIGHT_X - MARGIN_X) / 4.0
    col_x = [MARGIN_X + i * col_w for i in range(5)]

    with VectorDocumentCache() as vec_cache:
        logo_vc = _load_clio_logo_vector(vec_cache)

        def place_visual(
            x: float,
            y_bot: float,
            w: float,
            h: float,
            pad: float,
            img_path: Optional[str],
            src_vector: Optional[str] = None,
            src_page: int = 0,
            src_clip: Optional[List[float]] = None,
            group_id: Optional[str] = None,
        ) -> None:
            # 1) Tenta extração e desenho vetorial direto (ZERO Form XObjects / Clipping Masks!)
            if _is_vector_file(src_vector):
                vc = extract_vector_content(
                    src_vector,
                    src_page=src_page,
                    src_clip=src_clip,
                    cache=vec_cache,
                )
                if vc and not vc.is_empty:
                    if dc.draw_vector_fit(vc, x, y_bot, w, h, pad=pad, group_id=group_id):
                        return
            # 2) Fallback: caso img_path seja um arquivo vetorial (.svg/.ai/.pdf)
            if _is_vector_file(img_path):
                vc = extract_vector_content(img_path, cache=vec_cache)
                if vc and not vc.is_empty:
                    if dc.draw_vector_fit(vc, x, y_bot, w, h, pad=pad, group_id=group_id):
                        return
            # 3) Fallback raster (para fotos reais JPG/PNG sem vetor de origem)
            dc.draw_image_fit(img_path, x, y_bot, w, h, pad=pad, group_id=group_id)

        # =========================================================================
        # PAGE 1: TECHNICAL DRAWING
        # =========================================================================
        dc.begin_page(0, "Pagina_01_Technical_Drawing")
        _draw_outer_frame_and_footer(dc, 1, total_pages)
        _draw_full_header(dc, 1, header, header_layout, logo_vc=logo_vc)

        dc.set_layer("P1_Desenho_Tecnico")
        dc.text(MARGIN_X + 6.0, _y_top(116.0), "TECHNICAL DRAWING", "Helvetica-Bold", 8.5, "#111111")

        td_y_bot = _y_top(406.0)
        td_h = _y_top(118.0) - td_y_bot
        place_visual(
            MARGIN_X + 4.0,
            td_y_bot,
            RIGHT_X - MARGIN_X - 8.0,
            td_h,
            6.0,
            sheet_data.get("technical_drawing_image"),
            sheet_data.get("shape_vector_path"),
            group_id="Shape_Desenho_Tecnico",
        )
        _draw_callouts(dc, 1, sheet_data.get("page1_callouts", []), MARGIN_X + 4.0, td_y_bot, RIGHT_X - MARGIN_X - 8.0, td_h)

        dc.set_layer("P1_Grade_Aviamentos")
        row1_top = _y_top(408.0)
        row1_bot = _y_top(540.0)
        row2_bot = _y_top(673.0)
        row3_bot = BOT_Y

        dc.line(MARGIN_X, row1_top, RIGHT_X, row1_top, "#1A1A1A", 0.8)
        dc.line(MARGIN_X, row1_bot, RIGHT_X, row1_bot, "#1A1A1A", 0.8)
        dc.line(MARGIN_X, row2_bot, col_x[3], row2_bot, "#1A1A1A", 0.8)
        for i in (1, 2, 3):
            dc.line(col_x[i], row1_bot, col_x[i], row1_top, "#1A1A1A", 0.8)

        dc.set_layer("P1_Aviamentos")
        p1_slots = sheet_data.get("page1_slots", [])
        for idx in range(min(4, len(p1_slots))):
            slot = p1_slots[idx]
            sx0 = col_x[idx]
            code = slot.get("code", "")
            title_s = slot.get("title", "")
            label = f"{code}: {title_s}".strip()
            dc.text(sx0 + 5.0, row1_top - 12.0, label[:28], "Helvetica", 7.8, "#111111")
            if slot.get("active"):
                place_visual(
                    sx0,
                    row1_bot + 14.0,
                    col_w,
                    (row1_top - row1_bot) - 30.0,
                    8.0,
                    slot.get("image"),
                    slot.get("source_file"),
                    int(slot.get("source_page") or 0),
                    slot.get("source_clip"),
                    group_id=f"Slot_{code}_{title_s}",
                )
                if slot.get("dimensions"):
                    dc.text(sx0 + col_w / 2.0, row1_bot + 4.0, str(slot["dimensions"]), "Helvetica-Bold", 7.0, "#333333", align="center")
            else:
                _draw_cross_x(dc, sx0, row1_bot, col_w, row1_top - row1_bot)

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
            dc.line(sx0 + sw, row2_bot, sx0 + sw, row1_bot, "#1A1A1A", 0.8)

            code = slot.get("code", "")
            title_s = slot.get("title", "")
            label = f"{code}: {title_s}".strip()
            dc.text(sx0 + 5.0, row1_bot - 12.0, label[: 28 * span], "Helvetica", 7.8, "#111111")
            if slot.get("active"):
                place_visual(
                    sx0,
                    row2_bot + 14.0,
                    sw,
                    (row1_bot - row2_bot) - 30.0,
                    8.0,
                    slot.get("image"),
                    slot.get("source_file"),
                    int(slot.get("source_page") or 0),
                    slot.get("source_clip"),
                    group_id=f"Slot_{code}_{title_s}",
                )
                if slot.get("dimensions"):
                    dc.text(sx0 + sw / 2.0, row2_bot + 4.0, str(slot["dimensions"]), "Helvetica-Bold", 7.0, "#333333", align="center")
            else:
                _draw_cross_x(dc, sx0, row2_bot, sw, row1_bot - row2_bot)
            cur_col += span

        dc.line(col_x[3], row3_bot, col_x[3], row1_bot, "#1A1A1A", 0.8)
        dc.line(col_x[1], row3_bot, col_x[1], row2_bot, "#1A1A1A", 0.8)

        dc.set_layer("P1_Similar_Sample")
        dc.text(col_x[3] + 6.0, row1_bot - 13.0, "SIMILAR SAMPLE", "Helvetica-Bold", 8.0, "#111111")
        dc.draw_image_fit(
            sheet_data.get("similar_sample_image"),
            col_x[3],
            row3_bot + 4.0,
            col_w,
            (row1_bot - row3_bot) - 22.0,
            pad=5.0,
            group_id="Similar_Sample_Foto",
        )

        dc.set_layer("P1_Materiais_e_Observacao")
        dc.text(col_x[0] + 6.0, row2_bot - 13.0, "MATERIAL(S):", "Helvetica-Bold", 8.0, "#111111")
        my = row2_bot - 26.0
        for mat in reindexed_materials:
            txt = f"{mat['code']}: {mat['name']}"
            for line in dc.wrap_text(txt, "Helvetica", 7.4, col_w - 12.0):
                if my < row3_bot + 6.0:
                    break
                dc.text(col_x[0] + 6.0, my, line, "Helvetica", 7.4, "#111111")
                my -= 9.5

        dc.text(col_x[1] + 6.0, row2_bot - 13.0, "OBSERVATION:", "Helvetica-Bold", 8.0, "#111111")
        oy = row2_bot - 26.0
        for line in dc.wrap_text(sheet_data.get("page1_observation", ""), "Helvetica", 8.0, col_w * 2.0 - 14.0):
            if oy < row3_bot + 6.0:
                break
            dc.text(col_x[1] + 6.0, oy, line, "Helvetica", 8.0, "#111111")
            oy -= 10.5

        dc.end_page()

        # =========================================================================
        # PAGE 2: COLOR DISTRIBUTION & APPLICATIONS
        # =========================================================================
        dc.begin_page(1, "Pagina_02_Color_Distribution")
        _draw_outer_frame_and_footer(dc, 2, total_pages)
        _draw_full_header(dc, 2, header, header_layout, logo_vc=logo_vc)

        dc.set_layer("P2_Color_Distribution")
        dc.text(MARGIN_X + 6.0, _y_top(115.0), "COLOR DISTRIBUTION", "Helvetica-Bold", 8.5, "#111111")

        cd_y_bot = _y_top(402.0)
        cd_h = _y_top(118.0) - cd_y_bot
        colorways = sheet_data.get("colors", {}).get("colorways", [])
        cw1_rows = colorways[0].get("rows", []) if colorways and colorways[0].get("active") else []
        cw1_palette = [r.get("hex") for r in cw1_rows if r.get("hex")]
        cd_img = sheet_data.get("color_distribution_image") or sheet_data.get("technical_drawing_image")
        cd_vec = sheet_data.get("color_distribution_vector") or (
            sheet_data.get("shape_vector_path") if not sheet_data.get("color_distribution_custom") else None
        )
        if cw1_palette and (not sheet_data.get("color_distribution_custom")) and (sheet_data.get("shape_vector_path") or cd_img):
            colored_cd = generate_colored_shape(
                sheet_data.get("shape_vector_path"),
                sheet_data.get("technical_drawing_image"),
                cw1_palette,
                color_rows=cw1_rows,
            )
            cd_vec = colored_cd.get("vector_path") or cd_vec
            cd_img = colored_cd.get("preview_path") or cd_img

        place_visual(
            MARGIN_X + 4.0,
            cd_y_bot,
            RIGHT_X - MARGIN_X - 8.0,
            cd_h,
            6.0,
            cd_img,
            cd_vec,
            group_id="Shape_Color_Distribution",
        )
        _draw_callouts(dc, 2, sheet_data.get("page2_callouts", []), MARGIN_X + 4.0, cd_y_bot, RIGHT_X - MARGIN_X - 8.0, cd_h)

        dc.set_layer("P2_Grade_Aplicacoes")
        bar_top = _y_top(403.0)
        bar_bot = _y_top(419.0)
        dc.rect(MARGIN_X, bar_bot, RIGHT_X - MARGIN_X, bar_top - bar_bot, fill_hex="#1A1A1A")
        dc.text(MARGIN_X + 8.0, bar_bot + 4.5, "APPLICATIONS", "Helvetica-Bold", 8.5, "#FFFFFF")

        a_r1_bot = _y_top(556.0)
        a_r2_bot = _y_top(683.0)
        a_r3_bot = BOT_Y

        dc.line(MARGIN_X, a_r1_bot, RIGHT_X, a_r1_bot, "#1A1A1A", 0.8)
        dc.line(MARGIN_X, a_r2_bot, RIGHT_X, a_r2_bot, "#1A1A1A", 0.8)
        for i in (1, 2, 3):
            bottom_limit = a_r2_bot if i == 3 else a_r3_bot
            dc.line(col_x[i], bottom_limit, col_x[i], bar_bot, "#1A1A1A", 0.8)

        dc.set_layer("P2_Aplicacoes")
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
            title_a = app.get("title", "")
            dc.text(sx0 + 5.0, top_y - 12.0, f"{code}: {title_a}".strip()[:28], "Helvetica", 7.8, "#111111")

            if app.get("active"):
                place_visual(
                    sx0,
                    bot_y + 15.0,
                    col_w,
                    (top_y - bot_y) - 32.0,
                    8.0,
                    app.get("image"),
                    app.get("source_file"),
                    int(app.get("source_page") or 0),
                    app.get("source_clip"),
                    group_id=f"App_{code}_{title_a}",
                )
                if app.get("dimensions"):
                    dc.text(sx0 + col_w / 2.0, bot_y + 4.0, str(app["dimensions"]), "Helvetica-Bold", 7.0, "#333333", align="center")
            else:
                _draw_cross_x(dc, sx0, bot_y, col_w, top_y - bot_y)

        dc.set_layer("P2_Observacao")
        dc.text(col_x[2] + 6.0, a_r2_bot - 13.0, "OBSERVATION:", "Helvetica-Bold", 8.0, "#111111")
        obs_img = sheet_data.get("page2_observation_image")
        obs_txt = sheet_data.get("page2_observation_text", "")
        text_x = col_x[2] + 6.0
        text_w = col_w * 2.0 - 14.0
        if obs_img and Path(obs_img).exists():
            dc.draw_image_fit(
                obs_img,
                col_x[2] + 4.0,
                a_r3_bot + 4.0,
                col_w * 0.85,
                (a_r2_bot - a_r3_bot) - 22.0,
                pad=3.0,
                group_id="Observacao_Foto",
            )
            text_x = col_x[2] + col_w * 0.90
            text_w = col_w * 1.05
        oy = a_r2_bot - 28.0
        for line in dc.wrap_text(obs_txt, "Helvetica", 8.0, text_w):
            if oy < a_r3_bot + 6.0:
                break
            dc.text(text_x, oy, line, "Helvetica", 8.0, "#111111")
            oy -= 10.5

        dc.end_page()

        # =========================================================================
        # PAGE 3: COLORS (VETOR COLORIDO AUTOMATICAMENTE POR COLORWAY!)
        # =========================================================================
        dc.begin_page(2, "Pagina_03_Colors")
        _draw_outer_frame_and_footer(dc, 3, total_pages)
        _draw_full_header(dc, 3, header, header_layout, logo_vc=logo_vc)

        dc.set_layer("P3_Titulo")
        dc.text(MARGIN_X + 6.0, _y_top(114.0), "COLORS", "Helvetica-Bold", 8.5, "#111111")

        mid_x = (MARGIN_X + RIGHT_X) / 2.0
        half_w = mid_x - MARGIN_X
        top_block_top = _y_top(118.0)
        mid_y = _y_top(464.0)
        bot_block_bot = BOT_Y

        block_coords = [
            (0, MARGIN_X, top_block_top, mid_y),
            (1, mid_x, top_block_top, mid_y),
            (2, MARGIN_X, mid_y, bot_block_bot),
            (3, mid_x, mid_y, bot_block_bot),
        ]

        for idx, bx, b_top, b_bot in block_coords:
            cw = colorways[idx] if idx < len(colorways) else {"name": f"COLOR {idx + 1}", "active": False, "rows": []}
            cw_name = cw.get("name", f"COLOR {idx + 1}")
            dc.set_layer(f"P3_{cw_name}")

            bh = b_top - b_bot
            bar_h = 15.0
            dc.rect(bx, b_top - bar_h, half_w, bar_h, fill_hex="#1A1A1A")
            dc.text(bx + 6.0, b_top - bar_h + 4.5, cw_name, "Helvetica-Bold", 8.0, "#FFFFFF")
            dc.rect(bx, b_bot, half_w, bh, stroke_hex="#1A1A1A", line_width=0.8)

            tbl_h = 110.0
            tbl_top = b_bot + tbl_h
            row_h = tbl_h / 5.0
            pantone_col_w = 104.0

            dc.line(bx, tbl_top, bx + half_w, tbl_top, "#1A1A1A", 0.8)
            dc.line(bx + pantone_col_w, b_bot, bx + pantone_col_w, tbl_top, "#1A1A1A", 0.8)
            for r in range(1, 5):
                ry = b_bot + r * row_h
                dc.line(bx, ry, bx + half_w, ry, "#1A1A1A", 0.8)

            if cw.get("active"):
                img_area_h = (b_top - bar_h) - tbl_top
                rows = cw.get("rows", [])
                palette = [r.get("hex") or resolve_pantone_hex(r.get("pantone", "")) for r in rows]
                cw_vec = cw.get("custom_vector") if cw.get("custom_image") else sheet_data.get("shape_vector_path")
                cw_preview = cw.get("preview_image")
                if palette and not cw.get("custom_image"):
                    colored_cw = generate_colored_shape(
                        sheet_data.get("shape_vector_path"),
                        sheet_data.get("technical_drawing_image"),
                        palette,
                        color_rows=rows,
                    )
                    cw_vec = colored_cw.get("vector_path") or cw_vec
                    cw_preview = colored_cw.get("preview_path") or cw_preview

                place_visual(
                    bx + 4.0,
                    tbl_top + 4.0,
                    half_w * 0.65,
                    img_area_h - 8.0,
                    4.0,
                    cw_preview,
                    cw_vec,
                    group_id=f"Shape_{cw_name}",
                )

                _draw_zipper_y(
                    dc,
                    bx + half_w * 0.67,
                    tbl_top + max(16.0, (img_area_h - 115.0) / 2.0),
                    cw.get("zipper_fabric_hex", "#1D1D1B"),
                    cw.get("zipper_teeth_hex", "#97999B"),
                    cw.get("zipper_fabric_pantone", "PANTONE BLACK C"),
                    cw.get("zipper_teeth_pantone", "PANTONE COOL GRAY 7 C"),
                )

                for r_idx in range(min(5, len(rows))):
                    row = rows[r_idx]
                    ry = tbl_top - (r_idx + 1) * row_h
                    sw_hex = row.get("hex") or resolve_pantone_hex(row.get("pantone", ""))
                    dc.rect(bx + 5.0, ry + 4.0, 14.0, row_h - 8.0, stroke_hex="#777777", fill_hex=sw_hex, line_width=0.4)
                    dc.text(bx + 23.0, ry + row_h / 2.0 - 2.5, str(row.get("pantone", ""))[:20], "Helvetica", 6.5, "#111111")

                    desc_lines = dc.wrap_text(str(row.get("description", "")), "Helvetica", 6.8, half_w - pantone_col_w - 10.0)
                    dy = ry + row_h - 8.5 if len(desc_lines) > 1 else ry + row_h / 2.0 - 2.5
                    for dl in desc_lines[:2]:
                        dc.text(bx + pantone_col_w + 5.0, dy, dl, "Helvetica", 6.8, "#111111")
                        dy -= 8.0

        dc.end_page()

        # =========================================================================
        # PAGES 4+: MATERIAL(S) (somente se houver fotos de referência anexadas)
        # =========================================================================
        for p_idx in range(mat_pages):
            page_num = 4 + p_idx
            dc.begin_page(3 + p_idx, f"Pagina_{page_num:02d}_Materials")
            _draw_outer_frame_and_footer(dc, page_num, total_pages)
            _draw_materials_header(dc, page_num, logo_vc=logo_vc)

            chunk = materials_with_photos[p_idx * 3 : (p_idx + 1) * 3]
            if not chunk:
                dc.set_layer(f"P{page_num}_Materiais")
                dc.text(PAGE_W / 2.0, PAGE_H / 2.0, "Nenhum material ativo selecionado.", "Helvetica", 10.0, "#777777", align="center")
            else:
                avail_top = _y_top(112.0)
                avail_bot = BOT_Y + 8.0
                slot_h = (avail_top - avail_bot) / len(chunk)

                for m_i, mat in enumerate(chunk):
                    dc.set_layer(f"P{page_num}_Material_{mat['code']}")
                    m_top = avail_top - m_i * slot_h
                    m_bot = m_top - slot_h

                    dc.text(MARGIN_X + 14.0, m_top - 14.0, f"{mat['code']}: {mat['name']}", "Helvetica-Bold", 9.5, "#111111")

                    imgs = [im for im in mat.get("images", []) if im and Path(im).exists()]
                    if imgs:
                        img_box_h = slot_h - 26.0
                        if len(imgs) == 1:
                            dc.draw_image_fit(
                                imgs[0],
                                MARGIN_X + 14.0,
                                m_bot + 6.0,
                                RIGHT_X - MARGIN_X - 28.0,
                                img_box_h,
                                pad=4.0,
                                group_id=f"Material_{mat['code']}_Foto_1",
                            )
                        else:
                            each_w = (RIGHT_X - MARGIN_X - 36.0) / min(2, len(imgs))
                            for ii, im_path in enumerate(imgs[:2]):
                                dc.draw_image_fit(
                                    im_path,
                                    MARGIN_X + 14.0 + ii * (each_w + 8.0),
                                    m_bot + 6.0,
                                    each_w,
                                    img_box_h,
                                    pad=4.0,
                                    group_id=f"Material_{mat['code']}_Foto_{ii + 1}",
                                )
                    else:
                        dc.rect(MARGIN_X + 14.0, m_bot + 10.0, RIGHT_X - MARGIN_X - 28.0, slot_h - 32.0, stroke_hex="#DDDDDD", line_width=0.7)
                        dc.text(PAGE_W / 2.0, m_bot + slot_h / 2.0 - 10.0, "Sem foto de referência anexada", "Helvetica-Oblique", 8.5, "#888888", align="center")

            dc.end_page()

    try:
        dc.save_pdf()
        _apply_illustrator_artboard_boxes(tmp_pdf)

        if tmp_svg and out_svg_path:
            out_svg_path.parent.mkdir(parents=True, exist_ok=True)
            dc.write_svg(tmp_svg)

        if tmp_ai and out_ai_path:
            out_ai_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(tmp_pdf, tmp_ai)

        # Troca atômica: só substitui os arquivos finais quando 100% da geração concluiu sem erro!
        os.replace(str(tmp_pdf), str(out_pdf_path))
        if tmp_svg and out_svg_path and tmp_svg.exists():
            os.replace(str(tmp_svg), str(out_svg_path))
        if tmp_ai and out_ai_path and tmp_ai.exists():
            os.replace(str(tmp_ai), str(out_ai_path))
    except Exception:
        for tp in (tmp_pdf, tmp_svg, tmp_ai):
            if tp:
                try:
                    tp.unlink(missing_ok=True)
                except Exception:
                    pass
        raise

    return out_pdf_path, out_ai_path
