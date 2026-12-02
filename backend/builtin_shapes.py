"""
Gera shapes técnicos vetoriais base (SVG + PNG preview) para os 6 tipos de produto Clio Style,
para que a biblioteca já venha populada no primeiro acesso. Novos shapes (.ai, .pdf, .svg, .png)
subidos pelo usuário são salvos no banco de dados junto a estes.
"""

from datetime import datetime
from pathlib import Path

from .config import SHAPES_DIR
from .database import get_conn
from .parser import render_shape_preview

BUILTIN_SVGS = {
    "backpack": (
        "Mochila Escolar 16\" (Base)",
        """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 420" width="900" height="420">
  <rect width="900" height="420" fill="white"/>
  <g stroke="#222" stroke-width="2.4" fill="none" stroke-linecap="round" stroke-linejoin="round">
    <!-- FRONT -->
    <text x="150" y="34" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">FRONT</text>
    <path d="M115 72 C115 48 185 48 185 72" />
    <rect x="65" y="72" width="170" height="290" rx="52"/>
    <rect x="78" y="88" width="144" height="260" rx="40" stroke-dasharray="4 3" stroke="#666"/>
    <rect x="92" y="190" width="116" height="142" rx="16"/>
    <line x1="92" y1="212" x2="208" y2="212" stroke-width="1.6"/>
    <path d="M65 250 C48 258 48 332 65 340"/>
    <path d="M235 250 C252 258 252 332 235 340"/>
    <!-- SIDE -->
    <text x="450" y="34" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">SIDE</text>
    <rect x="395" y="72" width="110" height="290" rx="28"/>
    <rect x="372" y="192" width="23" height="140" rx="8"/>
    <path d="M505 110 C540 160 540 270 505 330"/>
    <path d="M395 255 L505 255 L505 340 Q450 355 395 340 Z" stroke="#666"/>
    <!-- BACK -->
    <text x="750" y="34" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">BACK</text>
    <rect x="665" y="72" width="170" height="290" rx="52"/>
    <path d="M715 95 C695 160 692 260 688 335 L716 335 C722 260 726 165 738 100 Z"/>
    <path d="M785 95 C805 160 808 260 812 335 L784 335 C778 260 774 165 762 100 Z"/>
  </g>
</svg>""",
    ),
    "lunchbag": (
        "Lancheira Térmica 9\" (Base)",
        """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 420" width="900" height="420">
  <rect width="900" height="420" fill="white"/>
  <g stroke="#222" stroke-width="2.4" fill="none" stroke-linecap="round" stroke-linejoin="round">
    <!-- FRONT -->
    <text x="150" y="34" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">FRONT</text>
    <path d="M75 130 C75 45 225 45 225 130" stroke-width="2"/>
    <path d="M122 130 C122 106 178 106 178 130"/>
    <rect x="62" y="130" width="176" height="218" rx="34"/>
    <rect x="76" y="146" width="148" height="186" rx="24"/>
    <line x1="76" y1="210" x2="224" y2="210" stroke-width="1.8"/>
    <!-- SIDE -->
    <text x="450" y="34" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">SIDE</text>
    <rect x="398" y="130" width="104" height="218" rx="22"/>
    <line x1="432" y1="130" x2="432" y2="348" stroke-dasharray="5 3"/>
    <rect x="378" y="212" width="20" height="122" rx="6"/>
    <path d="M502 165 C532 200 532 290 502 328"/>
    <!-- BACK -->
    <text x="750" y="34" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">BACK</text>
    <path d="M675 130 C675 45 825 45 825 130" stroke-width="2"/>
    <rect x="662" y="130" width="176" height="218" rx="34"/>
    <line x1="668" y1="226" x2="832" y2="226"/>
    <line x1="668" y1="252" x2="832" y2="252"/>
  </g>
</svg>""",
    ),
    "pencilcase": (
        "Estojo Box 22x16x6cm (Base)",
        """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 420" width="900" height="420">
  <rect width="900" height="420" fill="white"/>
  <g stroke="#222" stroke-width="2.4" fill="none" stroke-linecap="round" stroke-linejoin="round">
    <!-- FRONT -->
    <text x="235" y="42" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">FRONT</text>
    <rect x="75" y="95" width="320" height="240" rx="34"/>
    <rect x="92" y="112" width="286" height="206" rx="24"/>
    <line x1="175" y1="112" x2="175" y2="318" stroke-width="1.8"/>
    <path d="M75 128 L55 112 L75 102"/>
    <path d="M395 128 L415 112 L395 102"/>
    <!-- BACK -->
    <text x="665" y="42" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">BACK</text>
    <rect x="505" y="95" width="320" height="240" rx="34"/>
    <rect x="522" y="112" width="286" height="206" rx="24" stroke="#777" stroke-dasharray="4 3"/>
  </g>
</svg>""",
    ),
    "double_pencilcase": (
        "Estojo Duplo 22x10x8cm (Base)",
        """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 420" width="900" height="420">
  <rect width="900" height="420" fill="white"/>
  <g stroke="#222" stroke-width="2.4" fill="none" stroke-linecap="round" stroke-linejoin="round">
    <!-- FRONT -->
    <text x="235" y="48" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">FRONT</text>
    <rect x="75" y="125" width="320" height="175" rx="28"/>
    <line x1="92" y1="145" x2="378" y2="145" stroke-dasharray="5 3"/>
    <line x1="92" y1="162" x2="378" y2="162" stroke-dasharray="5 3"/>
    <rect x="95" y="182" width="280" height="98" rx="14"/>
    <!-- BACK -->
    <text x="665" y="48" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">BACK</text>
    <rect x="505" y="125" width="320" height="175" rx="28"/>
    <line x1="522" y1="145" x2="808" y2="145" stroke-dasharray="5 3"/>
    <line x1="522" y1="162" x2="808" y2="162" stroke-dasharray="5 3"/>
  </g>
</svg>""",
    ),
    "trolley": (
        "Mochila de Rodinha 16\" (Base)",
        """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 420" width="900" height="420">
  <rect width="900" height="420" fill="white"/>
  <g stroke="#222" stroke-width="2.4" fill="none" stroke-linecap="round" stroke-linejoin="round">
    <!-- FRONT -->
    <text x="150" y="30" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">FRONT</text>
    <rect x="122" y="42" width="56" height="14" rx="5"/>
    <line x1="134" y1="56" x2="134" y2="95"/>
    <line x1="166" y1="56" x2="166" y2="95"/>
    <rect x="68" y="95" width="164" height="255" rx="44"/>
    <rect x="92" y="198" width="116" height="132" rx="16"/>
    <circle cx="96" cy="368" r="18"/>
    <circle cx="204" cy="368" r="18"/>
    <!-- SIDE -->
    <text x="450" y="30" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">SIDE</text>
    <line x1="485" y1="45" x2="485" y2="355" stroke-width="3"/>
    <rect x="392" y="95" width="96" height="255" rx="22"/>
    <circle cx="485" cy="368" r="18"/>
    <rect x="404" y="350" width="22" height="18" rx="4"/>
    <!-- BACK -->
    <text x="750" y="30" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">BACK</text>
    <rect x="722" y="42" width="56" height="14" rx="5"/>
    <line x1="734" y1="56" x2="734" y2="350"/>
    <line x1="766" y1="56" x2="766" y2="350"/>
    <rect x="668" y="95" width="164" height="255" rx="44"/>
    <circle cx="696" cy="368" r="18"/>
    <circle cx="804" cy="368" r="18"/>
  </g>
</svg>""",
    ),
    "mini_backpack": (
        "Mini Mochila (Base)",
        """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 420" width="900" height="420">
  <rect width="900" height="420" fill="white"/>
  <g stroke="#222" stroke-width="2.4" fill="none" stroke-linecap="round" stroke-linejoin="round">
    <text x="150" y="42" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">FRONT</text>
    <path d="M122 108 C122 84 178 84 178 108"/>
    <rect x="82" y="108" width="136" height="224" rx="42"/>
    <rect x="102" y="205" width="96" height="106" rx="14"/>
    <text x="450" y="42" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">SIDE</text>
    <rect x="408" y="108" width="84" height="224" rx="22"/>
    <rect x="388" y="206" width="20" height="105" rx="6"/>
    <path d="M492 145 C518 185 518 270 492 310"/>
    <text x="750" y="42" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">BACK</text>
    <rect x="682" y="108" width="136" height="224" rx="42"/>
    <path d="M722 132 L704 312 L724 312 L738 135 Z"/>
    <path d="M778 132 L796 312 L776 312 L762 135 Z"/>
  </g>
</svg>""",
    ),
    "gymbag": (
        "Mala / Gymbag 44x24x21cm (Base)",
        """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 420" width="900" height="420">
  <rect width="900" height="420" fill="white"/>
  <g stroke="#222" stroke-width="2.4" fill="none" stroke-linecap="round" stroke-linejoin="round">
    <text x="240" y="42" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">FRONT</text>
    <path d="M165 135 C165 72 315 72 315 135"/>
    <rect x="60" y="135" width="360" height="200" rx="38"/>
    <rect x="135" y="175" width="210" height="130" rx="16"/>
    <text x="670" y="42" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">BACK</text>
    <path d="M595 135 C595 72 745 72 745 135"/>
    <rect x="490" y="135" width="360" height="200" rx="38"/>
    <rect x="595" y="210" width="150" height="32" rx="4"/>
  </g>
</svg>""",
    ),
    "tote_bag": (
        "Bolsa Tote 31,5x33,5x13cm (Base)",
        """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 420" width="900" height="420">
  <rect width="900" height="420" fill="white"/>
  <g stroke="#222" stroke-width="2.4" fill="none" stroke-linecap="round" stroke-linejoin="round">
    <text x="235" y="38" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">FRONT</text>
    <path d="M165 130 C165 52 305 52 305 130"/>
    <rect x="105" y="130" width="260" height="230" rx="18"/>
    <rect x="150" y="190" width="170" height="120" rx="12"/>
    <text x="665" y="38" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">BACK</text>
    <path d="M595 130 C595 52 735 52 735 130"/>
    <rect x="535" y="130" width="260" height="230" rx="18"/>
    <rect x="590" y="220" width="150" height="28" rx="4"/>
  </g>
</svg>""",
    ),
    "mobile_phone_bag": (
        "Bolsa Porta-Celular 18x10x4,5cm (Base)",
        """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 420" width="900" height="420">
  <rect width="900" height="420" fill="white"/>
  <g stroke="#222" stroke-width="2.4" fill="none" stroke-linecap="round" stroke-linejoin="round">
    <text x="235" y="42" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">FRONT</text>
    <path d="M175 110 C175 45 295 45 295 110"/>
    <rect x="165" y="110" width="140" height="245" rx="22"/>
    <rect x="182" y="175" width="106" height="150" rx="12"/>
    <text x="665" y="42" font-family="Helvetica,Arial" font-size="16" font-weight="bold" fill="#555" stroke="none" text-anchor="middle">BACK</text>
    <path d="M605 110 C605 45 725 45 725 110"/>
    <rect x="595" y="110" width="140" height="245" rx="22"/>
    <rect x="612" y="140" width="106" height="185" rx="10" stroke-dasharray="4 3"/>
  </g>
</svg>""",
    ),
}


def ensure_builtin_shapes() -> None:
    conn = get_conn()
    existing_types = {r["product_type"] for r in conn.execute("SELECT DISTINCT product_type FROM shapes WHERE is_builtin = 1").fetchall()}

    now = datetime.now().isoformat()
    for ptype, (name, svg_content) in BUILTIN_SVGS.items():
        if ptype in existing_types:
            continue
        svg_path = SHAPES_DIR / f"builtin_{ptype}.svg"
        png_path = SHAPES_DIR / f"builtin_{ptype}_preview.png"
        svg_path.write_text(svg_content, encoding="utf-8")
        try:
            render_shape_preview(svg_path, png_path)
        except Exception:
            png_path = svg_path

        conn.execute(
            """
            INSERT INTO shapes (name, product_type, file_path, preview_path, original_filename, file_ext, is_builtin, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, '.svg', 1, 'sistema', ?)
            """,
            (name, ptype, str(svg_path), str(png_path), svg_path.name, now),
        )

    conn.commit()
    conn.close()
