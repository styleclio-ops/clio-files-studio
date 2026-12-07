"""
Motor de Coloração Automática de Vetores (SVG / PDF / AI) conforme os Pantones da Ficha.
Suporta dois modos:
1. Coloração por Camada / Grupo nomeado no Illustrator (ex: id/data-name = CORPO, BOLSO, ALCA, ZIPER, DETALHE, FORRO):
   Casa cada camada diretamente com a cor Pantone cuja descrição na Página 3 menciona aquela peça!
2. Fallback automático para shapes sem camadas nomeadas:
   - SVG: aplica palette[0] (corpo), palette[1] (bolso/detalhes), palette[2] (alças/acentos)
   - Raster/AI/PDF: flood-fill inteligente nas regiões internas mantendo contornos e fundo transparente/limpo.
"""

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import fitz
from PIL import Image, ImageDraw

from .config import UPLOADS_DIR

LAYER_KEYWORDS = {
    "CORPO": ["CORPO", "BODY", "MAIN", "BASE", "FUNDO", "FRENTE", "COSTAS", "BACK"],
    "BOLSO": ["BOLSO", "POCKET", "FRONT_POCKET"],
    "ALCA": ["ALCA", "ALÇA", "STRAP", "HANDLE", "CINTA"],
    "ZIPER": ["ZIPER", "ZÍPER", "ZIPPER", "CREMALHEIRA"],
    "DETALHE": ["DETALHE", "DETAIL", "BUCKLE", "FIVELA", "REGULATOR", "ELASTIC", "ELASTICO", "PLATE", "LOGO", "WHEEL", "RODA"],
    "FORRO": ["FORRO", "LINING", "LINNING", "INTERIOR"],
}

DESC_TO_LAYER = {
    "CORPO": ["BACKPACK", "LUNCHBAG", "PENCILCASE", "GYMBAG", "TOTE", "MOBILE", "BAG", "BODY", "MAIN", "BACK"],
    "BOLSO": ["POCKET", "BOLSO", "FRONT"],
    "ALCA": ["STRAP", "HANDLE", "ALCA", "ALÇA", "LUGGAGE"],
    "ZIPER": ["ZIPPER", "ZIPER", "TEETH", "THEET"],
    "DETALHE": ["BUCKLE", "REGULATOR", "ELASTIC", "PLATE", "EYELET", "RIVET", "HALF RING", "WHEEL"],
    "FORRO": ["LINING", "LINNING", "FORRO", "THERMAL"],
}


def _hex_to_rgb(h: str, fallback=(45, 45, 45)) -> Tuple[int, int, int]:
    try:
        s = (h or "").strip().lstrip("#")
        if len(s) == 3:
            s = "".join(c * 2 for c in s)
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except Exception:
        return fallback


def _tint_hex(hex_color: str, factor: float = 0.85) -> str:
    r, g, b = _hex_to_rgb(hex_color)
    r = max(0, min(255, int(r * factor)))
    g = max(0, min(255, int(g * factor)))
    b = max(0, min(255, int(b * factor)))
    return f"#{r:02X}{g:02X}{b:02X}"


def _build_layer_color_map(palette: List[str], color_rows: Optional[List[Dict[str, Any]]] = None) -> Dict[str, str]:
    c1 = palette[0] if len(palette) > 0 and palette[0] else "#222222"
    c2 = palette[1] if len(palette) > 1 and palette[1] else _tint_hex(c1, 0.82)
    c3 = palette[2] if len(palette) > 2 and palette[2] else c2

    layer_map = {
        "CORPO": c1,
        "BOLSO": c2,
        "ALCA": c3,
        "ZIPER": c2,
        "DETALHE": c3,
        "FORRO": c1,
    }

    if color_rows:
        for role, kws in DESC_TO_LAYER.items():
            for r in color_rows:
                desc = (r.get("description") or "").upper()
                hx = r.get("hex") or ""
                if hx and any(k in desc for k in kws):
                    layer_map[role] = hx
                    break

    return layer_map


def _detect_element_role(el: ET.Element) -> Optional[str]:
    ident = f"{el.attrib.get('id', '')} {el.attrib.get('data-name', '')} {el.attrib.get('class', '')}".upper()
    if not ident.strip():
        return None
    for role, kws in LAYER_KEYWORDS.items():
        if any(k in ident for k in kws):
            return role
    return None


def _try_layer_colorize_svg(raw_svg: str, layer_map: Dict[str, str]) -> Optional[str]:
    """Tenta colorir grupos/elementos nomeados (CORPO, BOLSO, ALCA, ZIPER, DETALHE, FORRO)."""
    try:
        ET.register_namespace("", "http://www.w3.org/2000/svg")
        root = ET.fromstring(raw_svg)
    except Exception:
        return None

    matched_any = False

    def walk(node: ET.Element, inherited_role: Optional[str] = None):
        nonlocal matched_any
        role = _detect_element_role(node) or inherited_role
        tag = node.tag.split("}")[-1].lower()

        if role and role in layer_map and tag in ("path", "rect", "circle", "ellipse", "polygon", "polyline"):
            cur_fill = (node.attrib.get("fill") or "").lower().strip()
            cur_stroke = (node.attrib.get("stroke") or "").lower().strip()
            is_bg_rect = tag == "rect" and cur_fill in ("white", "#fff", "#ffffff") and cur_stroke in ("", "none")
            # Não pinta caminhos sem preenchimento ('none'), fundos brancos sem contorno nem traços tracejados
            if cur_fill != "none" and not is_bg_rect and "stroke-dasharray" not in node.attrib:
                node.attrib["fill"] = layer_map[role]
                # Remove class CSS antiga neste elemento colorido para que <style>.cls-X</style> não sobrescreva o Pantone
                node.attrib.pop("class", None)
                matched_any = True
        for child in list(node):
            walk(child, role)

    walk(root, None)
    if not matched_any:
        return None
    return ET.tostring(root, encoding="unicode")


def colorize_svg_file(
    svg_path: Path,
    palette: List[str],
    out_svg: Path,
    out_png: Path,
    color_rows: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[str, str]:
    from backend.parser import inline_svg_styles
    inline_svg_styles(svg_path)
    raw = svg_path.read_text(encoding="utf-8", errors="ignore")
    layer_map = _build_layer_color_map(palette, color_rows)

    # 1) Primeiro tenta coloração semântica por camadas nomeadas (CORPO, BOLSO, ALCA, ZIPER, DETALHE)
    colored = _try_layer_colorize_svg(raw, layer_map)

    # 2) Fallback inteligente para shapes sem camadas nomeadas
    if not colored:
        c1 = layer_map["CORPO"]
        c2 = layer_map["BOLSO"]
        c3 = layer_map["ALCA"]
        idx = 0

        def repl_shape(match):
            nonlocal idx
            tag = match.group(0)
            tag_lo = tag.lower()
            if 'fill="none"' in tag_lo or "fill='none'" in tag_lo:
                return tag
            if ('stroke="none"' in tag_lo or "stroke='none'" in tag_lo) and (
                'fill="white"' in tag_lo or 'fill="#fff"' in tag_lo or 'fill="#ffffff"' in tag_lo
            ):
                return tag
            if "stroke-dasharray" in tag_lo or 'stroke="#666"' in tag_lo or 'stroke="#777"' in tag_lo:
                return tag
            # Em <path> complexo exportado do Illustrator, preserva preenchimentos escuros (contornos/ferragens)
            if tag_lo.startswith("<path"):
                fm = re.search(r'fill="(#?[a-z0-9]+)"', tag_lo)
                if fm:
                    fv = fm.group(1)
                    if fv not in ("white", "#fff", "#ffffff", "#f5f5f5", "#fafafa", "#eeeeee", "#e5e5e5", "#d9d9d9", "#cccccc"):
                        rgb = _hex_to_rgb(fv, fallback=(0, 0, 0))
                        # Só recoloriza se for tom claro/neutro de preenchimento de painel
                        if (rgb[0] + rgb[1] + rgb[2]) / 3.0 < 175:
                            return tag
            idx += 1
            if "<circle" in tag:
                fill = c3
            elif idx in (1, 4, 7, 10):
                fill = c1
            elif idx in (2, 5, 8, 11):
                fill = c2
            else:
                fill = c1

            if "fill=" in tag:
                return re.sub(r'fill="[^"]*"', f'fill="{fill}"', tag, count=1)
            return tag[:-2] + f' fill="{fill}"/>' if tag.endswith("/>") else tag[:-1] + f' fill="{fill}">'

        colored = re.sub(r"<(?:path|rect|circle|ellipse|polygon)\b[^>]*>", repl_shape, raw)

    # Remove fundo branco opaco no SVG colorido para nunca encobrir setas no PDF!
    colored = re.sub(r'<rect[^>]*width="900"[^>]*height="420"[^>]*fill="white"[^>]*/>', "", colored)

    out_svg.parent.mkdir(parents=True, exist_ok=True)
    out_svg.write_text(colored, encoding="utf-8")

    doc = fitz.open(str(out_svg))
    pix = doc[0].get_pixmap(dpi=160, alpha=False)
    pix.save(str(out_png))
    doc.close()
    return str(out_svg), str(out_png)


def colorize_raster_outline(img_path: Path, palette: List[str], out_png: Path) -> str:
    c1 = _hex_to_rgb(palette[0] if palette else "#222222")
    im = Image.open(img_path).convert("RGB")
    w, h = im.size
    work = im.copy()
    sentinel = (254, 1, 254)
    for corner in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]:
        if work.getpixel(corner)[0] > 230 and work.getpixel(corner)[1] > 230 and work.getpixel(corner)[2] > 230:
            ImageDraw.floodfill(work, corner, sentinel, thresh=28)

    px = work.load()
    orig = im.load()
    for y in range(h):
        for x in range(w):
            p = px[x, y]
            if p == sentinel:
                px[x, y] = (255, 255, 255)
            elif p[0] > 235 and p[1] > 235 and p[2] > 235:
                px[x, y] = c1
            else:
                px[x, y] = orig[x, y]

    out_png.parent.mkdir(parents=True, exist_ok=True)
    work.save(str(out_png), "PNG", optimize=True)
    return str(out_png)


def generate_colored_shape(
    shape_file_path: Optional[str],
    shape_preview_path: Optional[str],
    palette: List[str],
    color_rows: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, str]:
    valid_colors = [c for c in (palette or []) if c]
    if not valid_colors:
        return {"vector_path": shape_file_path or "", "preview_path": shape_preview_path or ""}

    rows_sig = json.dumps(color_rows or [], sort_keys=True)
    sig = hashlib.md5(f"{shape_file_path}|{shape_preview_path}|{'|'.join(valid_colors)}|{rows_sig}".encode()).hexdigest()[:12]
    out_dir = UPLOADS_DIR / "colored_shapes"
    out_dir.mkdir(parents=True, exist_ok=True)

    if shape_file_path and Path(shape_file_path).exists():
        ext = Path(shape_file_path).suffix.lower()
        svg_src: Optional[Path] = None
        if ext == ".svg":
            svg_src = Path(shape_file_path)
        elif ext in (".ai", ".pdf"):
            from .vector_renderer import convert_pdf_or_ai_to_clean_svg
            base_sig = hashlib.md5(f"{shape_file_path}|{Path(shape_file_path).stat().st_mtime}".encode()).hexdigest()[:12]
            cached_svg = out_dir / f"base_{base_sig}.svg"
            if not cached_svg.exists():
                convert_pdf_or_ai_to_clean_svg(Path(shape_file_path), cached_svg)
            if cached_svg.exists():
                svg_src = cached_svg

        if svg_src and svg_src.exists():
            out_svg = out_dir / f"shape_{sig}.svg"
            out_png = out_dir / f"shape_{sig}.png"
            if not out_svg.exists() or not out_png.exists():
                colorize_svg_file(svg_src, valid_colors, out_svg, out_png, color_rows=color_rows)
            return {"vector_path": str(out_svg), "preview_path": str(out_png)}

    src_img = shape_preview_path or shape_file_path
    if src_img and Path(src_img).exists():
        out_png = out_dir / f"shape_{sig}.png"
        if not out_png.exists():
            colorize_raster_outline(Path(src_img), valid_colors, out_png)
        return {"vector_path": shape_file_path or "", "preview_path": str(out_png)}

    return {"vector_path": shape_file_path or "", "preview_path": shape_preview_path or ""}
