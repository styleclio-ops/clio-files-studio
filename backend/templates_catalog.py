"""
Catálogo de templates de produtos Clio Style.
Cada produto define:
- nome oficial (en/pt)
- tamanho padrão
- vistas do desenho técnico (2 ou 3)
- quadros da Página 1 (slots 01..07 ou 01..06 com slot largo no Estojo)
- número inicial dos quadros de Aplicações na Página 2
- regras/dicas para o motor de validação (o que costuma gerar dúvida ao herdar da ficha mãe)
"""

PRODUCT_TYPES = {
    "backpack": {
        "id": "backpack",
        "name": "Backpack",
        "label_pt": "Mochila",
        "default_size": '16"',
        "views": ["FRONT", "SIDE", "BACK"],
        "page1_slots": [
            {"code": "01", "default_title": "ZIPPER PULLER", "inherit": True, "colspan": 1},
            {"code": "02", "default_title": "FABRIC TAG", "inherit": True, "colspan": 1},
            {"code": "03", "default_title": "INNER_FABRIC TAG", "inherit": True, "colspan": 1},
            {"code": "04", "default_title": "INVERTED ZIPPER", "inherit": True, "colspan": 1},
            {"code": "05", "default_title": "BACK PADDED", "inherit": True, "colspan": 1},
            {"code": "06", "default_title": "HALF RING'", "inherit": True, "colspan": 1},
            {"code": "07", "default_title": "PLASTIC BUCKLE", "inherit": True, "colspan": 1},
        ],
        "app_start_number": 8,
        "unlikely_materials": [],
        "unlikely_slots": [],
        "required_product_slots": [],
        "default_color_hint": "BACKPACK, BACK, PLASTIC REGULATORS, MESH, FOAM, ZIPPER FABRIC, STRAPS",
    },
    "lunchbag": {
        "id": "lunchbag",
        "name": "Lunchbag",
        "label_pt": "Lancheira",
        "default_size": '9"',
        "views": ["FRONT", "SIDE", "BACK"],
        "page1_slots": [
            {"code": "01", "default_title": "ZIPPER PULLER", "inherit": True, "colspan": 1},
            {"code": "02", "default_title": "FABRIC TAG", "inherit": True, "colspan": 1},
            {"code": "03", "default_title": "INNER_FABRIC TAG", "inherit": True, "colspan": 1},
            {"code": "04", "default_title": "INVERTED ZIPPER", "inherit": True, "colspan": 1},
            {"code": "05", "default_title": "THERMAL LINNING", "inherit": False, "colspan": 1},
            {"code": "06", "default_title": "FOLE (POLYESTER)", "inherit": False, "optional": True, "colspan": 1},
            {"code": "07", "default_title": "", "inherit": False, "colspan": 1},
        ],
        "app_start_number": 8,
        "unlikely_materials": ["DOUBLE MESH", "SPECIAL MESH", "BACK PADDED"],
        "unlikely_slots": ["BACK PADDED", "HALF RING", "PLASTIC BUCKLE"],
        "required_product_slots": ["05"],
        "default_color_hint": "LUNCHBAG, BACK, ZIPPER, ZIPPER FABRIC, STRAPS",
    },
    "pencilcase": {
        "id": "pencilcase",
        "name": "Pencilcase",
        "label_pt": "Estojo",
        "default_size": "22 x 16 x 6 cm",
        "views": ["FRONT", "BACK"],
        "page1_slots": [
            {"code": "01", "default_title": "ZIPPER PULLER", "inherit": True, "colspan": 1},
            {"code": "02", "default_title": "FABRIC TAG", "inherit": True, "colspan": 1},
            {"code": "03", "default_title": "INNER_FABRIC TAG", "inherit": True, "colspan": 1},
            {"code": "04", "default_title": "INVERTED ZIPPER", "inherit": True, "colspan": 1},
            {"code": "05", "default_title": "INTERIOR AND COMPARTMENTS OF THE PENCIL CASE", "inherit": False, "colspan": 2},
            {"code": "06", "default_title": "LINNING", "inherit": False, "colspan": 1},
        ],
        "app_start_number": 7,
        "unlikely_materials": ["DOUBLE MESH", "SPECIAL MESH", "MESH"],
        "unlikely_slots": ["BACK PADDED", "HALF RING", "PLASTIC BUCKLE", "SIDE PLASTISOL", "MESH_SILK"],
        "required_product_slots": ["05"],
        "default_color_hint": "PENCILCASE, BACK, ZIPPER FABRIC, STRAPS",
    },
    "double_pencilcase": {
        "id": "double_pencilcase",
        "name": "Double Pencilcase",
        "label_pt": "Estojo Duplo",
        "default_size": "22 x 10 x 8 cm",
        "views": ["FRONT", "BACK"],
        "page1_slots": [
            {"code": "01", "default_title": "ZIPPER PULLER", "inherit": True, "colspan": 1},
            {"code": "02", "default_title": "FABRIC TAG", "inherit": True, "colspan": 1},
            {"code": "03", "default_title": "INNER_FABRIC TAG", "inherit": True, "colspan": 1},
            {"code": "04", "default_title": "INVERTED ZIPPER", "inherit": True, "colspan": 1},
            {"code": "05", "default_title": "INTERIOR AND COMPARTMENTS OF THE PENCIL CASE", "inherit": False, "colspan": 2},
            {"code": "06", "default_title": "LINNING", "inherit": False, "colspan": 1},
        ],
        "app_start_number": 7,
        "unlikely_materials": ["DOUBLE MESH", "SPECIAL MESH", "MESH"],
        "unlikely_slots": ["BACK PADDED", "HALF RING", "PLASTIC BUCKLE", "SIDE PLASTISOL", "MESH_SILK"],
        "required_product_slots": ["05"],
        "default_color_hint": "DOUBLE PENCILCASE, BACK, ZIPPER FABRIC",
    },
    "trolley": {
        "id": "trolley",
        "name": "Trolley Backpack",
        "label_pt": "Mochila de Rodinha",
        "default_size": '16"',
        "views": ["FRONT", "SIDE", "BACK"],
        "page1_slots": [
            {"code": "01", "default_title": "ZIPPER PULLER", "inherit": True, "colspan": 1},
            {"code": "02", "default_title": "FABRIC TAG", "inherit": True, "colspan": 1},
            {"code": "03", "default_title": "INNER_FABRIC TAG", "inherit": True, "colspan": 1},
            {"code": "04", "default_title": "INVERTED ZIPPER", "inherit": True, "colspan": 1},
            {"code": "05", "default_title": "TROLLEY / WHEELS", "inherit": False, "colspan": 1},
            {"code": "06", "default_title": "HANDLE / PULLER", "inherit": False, "colspan": 1},
            {"code": "07", "default_title": "PLASTIC BUCKLE", "inherit": True, "colspan": 1},
        ],
        "app_start_number": 8,
        "unlikely_materials": [],
        "unlikely_slots": [],
        "required_product_slots": ["05"],
        "default_color_hint": "TROLLEY BACKPACK, BACK, WHEELS, HANDLE, MESH, ZIPPER FABRIC",
    },
    "mini_backpack": {
        "id": "mini_backpack",
        "name": "Mini Backpack",
        "label_pt": "Mini Mochila",
        "default_size": "35 x 26 x 12 cm",
        "views": ["FRONT", "SIDE", "BACK"],
        "page1_slots": [
            {"code": "01", "default_title": "ZIPPER PULLER", "inherit": True, "colspan": 1},
            {"code": "02", "default_title": "FABRIC TAG", "inherit": True, "colspan": 1},
            {"code": "03", "default_title": "KEYCHAIN", "inherit": True, "colspan": 1},
            {"code": "04", "default_title": "INVERTED ZIPPER", "inherit": True, "colspan": 1},
            {"code": "05", "default_title": "BACK PADDED", "inherit": True, "colspan": 1},
            {"code": "06", "default_title": "HALF RING'", "inherit": True, "colspan": 1},
            {"code": "07", "default_title": "PLASTIC BUCKLE", "inherit": True, "colspan": 1},
        ],
        "app_start_number": 8,
        "unlikely_materials": [],
        "unlikely_slots": [],
        "required_product_slots": [],
        "default_color_hint": "MINI BACKPACK, BACK, PLASTIC REGULATORS, MESH, ZIPPER FABRIC, STRAPS",
    },
    "gymbag": {
        "id": "gymbag",
        "name": "Gymbag",
        "label_pt": "Mala / Gymbag",
        "default_size": "44 x 24 x 21 cm",
        "views": ["FRONT", "SIDE", "BACK"],
        "page1_slots": [
            {"code": "01", "default_title": "METAL PLATE", "inherit": True, "colspan": 1},
            {"code": "02", "default_title": "TRACTOR ZIPPER", "inherit": True, "colspan": 1},
            {"code": "03", "default_title": "FABRIC TAG", "inherit": True, "colspan": 1},
            {"code": "04", "default_title": "ZIPPER PULLER", "inherit": True, "colspan": 1},
            {"code": "05", "default_title": "", "inherit": False, "colspan": 1},
            {"code": "06", "default_title": "", "inherit": False, "colspan": 1},
        ],
        "app_start_number": 7,
        "unlikely_materials": [],
        "unlikely_slots": ["BACK PADDED"],
        "required_product_slots": [],
        "default_color_hint": "GYMBAG, STRAPS, ZIPPER FABRIC, HANDLES",
    },
    "tote_bag": {
        "id": "tote_bag",
        "name": "Tote Bag",
        "label_pt": "Bolsa Tote",
        "default_size": "31,5 x 33,5 x 13 cm",
        "views": ["FRONT", "SIDE", "BACK"],
        "page1_slots": [
            {"code": "01", "default_title": "METAL PLATE", "inherit": True, "colspan": 1},
            {"code": "02", "default_title": "ZIPPER PULLER", "inherit": True, "colspan": 1},
            {"code": "03", "default_title": "FABRIC TAG", "inherit": True, "colspan": 1},
            {"code": "04", "default_title": "", "inherit": True, "colspan": 1},
            {"code": "05", "default_title": "", "inherit": False, "colspan": 1},
            {"code": "06", "default_title": "", "inherit": False, "colspan": 1},
        ],
        "app_start_number": 7,
        "unlikely_materials": [],
        "unlikely_slots": ["BACK PADDED"],
        "required_product_slots": [],
        "default_color_hint": "TOTE BAG, HANDLES, ZIPPER FABRIC, LINNING",
    },
    "mobile_phone_bag": {
        "id": "mobile_phone_bag",
        "name": "Mobile Phone Bag",
        "label_pt": "Bolsa Porta-Celular",
        "default_size": "18 x 10 x 4,5 cm",
        "views": ["FRONT", "BACK"],
        "page1_slots": [
            {"code": "01", "default_title": "METAL PLATE", "inherit": True, "colspan": 1},
            {"code": "02", "default_title": "TRACTOR ZIPPER", "inherit": True, "colspan": 1},
            {"code": "03", "default_title": "FABRIC TAG", "inherit": True, "colspan": 1},
            {"code": "04", "default_title": "ZIPPER PULLER", "inherit": True, "colspan": 1},
            {"code": "05", "default_title": "", "inherit": False, "colspan": 1},
            {"code": "06", "default_title": "", "inherit": False, "colspan": 1},
        ],
        "app_start_number": 7,
        "unlikely_materials": ["DOUBLE MESH", "SPECIAL MESH"],
        "unlikely_slots": ["BACK PADDED", "LAPTOP COMPARTMENT"],
        "required_product_slots": [],
        "default_color_hint": "MOBILE PHONE BAG, ROPE, ZIPPER FABRIC",
    },
}

# Base completa de cores Pantone Solid Coated (1.341 cores) + TCX (2.310 cores)
import json as _json
import re as _re
from pathlib import Path as _Path

PANTONE_HEX_MAP = {
    "BLACK C": "#1D1D1B",
    "BLACK": "#1D1D1B",
    "BLACK 6 C": "#101820",
    "BLACK 7 C": "#3D3935",
    "WHITE": "#FFFFFF",
    "WHITE C": "#FFFFFF",
    "PROCESS BLACK C": "#222222",
    "PROCESS CYAN C": "#009FDF",
    "PROCESS MAGENTA C": "#D6006E",
    "PROCESS YELLOW C": "#FFDF00",
    "COOL GRAY 1 C": "#D9D9D6",
    "COOL GRAY 2 C": "#D0D0CE",
    "COOL GRAY 3 C": "#C8C9C7",
    "COOL GRAY 4 C": "#BBBCBC",
    "COOL GRAY 5 C": "#B1B3B3",
    "COOL GRAY 6 C": "#A7A8AA",
    "COOL GRAY 7 C": "#97999B",
    "COOL GRAY 8 C": "#888B8D",
    "COOL GRAY 9 C": "#75787B",
    "COOL GRAY 10 C": "#63666A",
    "COOL GRAY 11 C": "#53565A",
    "WARM GRAY 1 C": "#D7D2CB",
    "WARM GRAY 5 C": "#ACA39A",
    "WARM GRAY 7 C": "#968C83",
    "WARM GRAY 9 C": "#83786F",
    "WARM GRAY 11 C": "#6E6259",
}


def _norm_pantone_key(s: str) -> str:
    s = (s or "").upper().strip()
    s = _re.sub(r"^PANTONE\s+", "", s)
    s = s.replace("-", " ").replace("_", " ")
    # Separa letra C/U colada ao número (ex: "185C" -> "185 C")
    s = _re.sub(r"(\d)([CU])\b", r"\1 \2", s)
    s = " ".join(s.split())
    return s


def _load_pantone_databases() -> None:
    here = _Path(__file__).resolve().parent
    coated = here / "pantone_coated.json"
    if coated.exists():
        try:
            for item in _json.loads(coated.read_text(encoding="utf-8")):
                k = _norm_pantone_key(item.get("pantone", ""))
                h = item.get("hex", "")
                if k and h:
                    PANTONE_HEX_MAP[k] = h.upper()
                    if k.endswith(" C"):
                        PANTONE_HEX_MAP.setdefault(k[:-2].strip(), h.upper())
        except Exception:
            pass
    tcx = here / "pantone_colors.json"
    if tcx.exists():
        try:
            data = _json.loads(tcx.read_text(encoding="utf-8"))
            for name, val in zip(data.get("names", []), data.get("values", [])):
                k = _norm_pantone_key(name)
                if k and val:
                    PANTONE_HEX_MAP.setdefault(k, val.upper())
        except Exception:
            pass


_load_pantone_databases()


def resolve_pantone_hex(name: str, fallback: str = "") -> str:
    if not name:
        return fallback or "#333333"
    key = _norm_pantone_key(name)
    if key in PANTONE_HEX_MAP:
        return PANTONE_HEX_MAP[key]
    if f"{key} C" in PANTONE_HEX_MAP:
        return PANTONE_HEX_MAP[f"{key} C"]
    # Tenta remover sufixos extras (ex: "319 C (AZUL)" -> "319 C")
    m = _re.search(r"((?:COOL|WARM)\s+GRAY\s+\d+\s*[CU]?|\d{2,4}\s*[CU]?|BLACK\s*\d*\s*[CU]?|WHITE)", key)
    if m:
        sub = _norm_pantone_key(m.group(1))
        if sub in PANTONE_HEX_MAP:
            return PANTONE_HEX_MAP[sub]
        if f"{sub} C" in PANTONE_HEX_MAP:
            return PANTONE_HEX_MAP[f"{sub} C"]
    return fallback or "#333333"
