"""
Glossário Técnico Clio Style (PT -> EN) para padronização de fichas enviadas à China.
Detecta termos em português nos títulos de quadros, observações, materiais e descrições
de cores da Página 3, sugerindo e aplicando traduções técnicas oficiais de fábrica.
"""

import copy
import re
from typing import Any, Dict, List, Tuple

# Ordenado de frases mais longas para termos mais curtos (evita substituições parciais erradas)
GLOSSARY_PT_EN: List[Tuple[str, str]] = [
    # Alças e puxadores
    ("ALÇA DE COSTAS ACOLCHOADA", "PADDED SHOULDER STRAP"),
    ("ALCA DE COSTAS ACOLCHOADA", "PADDED SHOULDER STRAP"),
    ("ALÇA DE COSTAS", "SHOULDER STRAP"),
    ("ALCA DE COSTAS", "SHOULDER STRAP"),
    ("ALÇA DE MÃO", "TOP HANDLE"),
    ("ALCA DE MAO", "TOP HANDLE"),
    ("ALÇA TRANSVERSAL", "CROSSBODY STRAP"),
    ("ALCA TRANSVERSAL", "CROSSBODY STRAP"),
    ("ALÇA CARONA", "LUGGAGE STRAP"),
    ("ALCA CARONA", "LUGGAGE STRAP"),
    ("ALÇA REGULÁVEL", "ADJUSTABLE STRAP"),
    ("ALCA REGULAVEL", "ADJUSTABLE STRAP"),
    ("ALÇA REMOVÍVEL", "REMOVABLE STRAP"),
    ("ALCA REMOVIVEL", "REMOVABLE STRAP"),
    ("ALÇAS", "STRAPS"),
    ("ALCAS", "STRAPS"),
    ("ALÇA", "STRAP"),
    ("ALCA", "STRAP"),
    ("PUXADOR DE METAL", "METAL ZIPPER PULLER"),
    ("PUXADOR EMBORRACHADO", "RUBBER ZIPPER PULLER"),
    ("PUXADOR DE CORDÃO", "CORD ZIPPER PULLER"),
    ("PUXADOR DE CORDAO", "CORD ZIPPER PULLER"),
    ("PUXADOR DE ZÍPER", "ZIPPER PULLER"),
    ("PUXADOR DE ZIPER", "ZIPPER PULLER"),
    ("PUXADORES", "ZIPPER PULLERS"),
    ("PUXADOR", "ZIPPER PULLER"),
    # Forros e bolsos
    ("FORRO TÉRMICO", "THERMAL LINNING"),
    ("FORRO TERMICO", "THERMAL LINNING"),
    ("FORRO PERSONALIZADO", "CUSTOM LINNING"),
    ("FORRO ESTAMPADO", "PRINTED LINNING"),
    ("FORRO INTERNO", "INNER LINNING"),
    ("FORRO", "LINNING"),
    ("BOLSO ANTI-FURTO", "ANTI-THEFT POCKET"),
    ("BOLSO ANTIFURTO", "ANTI-THEFT POCKET"),
    ("BOLSO FRONTAL", "FRONT POCKET"),
    ("BOLSO LATERAL TELADO", "SIDE MESH POCKET"),
    ("BOLSO LATERAL", "SIDE POCKET"),
    ("BOLSO TRASEIRO", "BACK POCKET"),
    ("BOLSO INTERNO", "INNER POCKET"),
    ("BOLSO TELADO", "MESH POCKET"),
    ("BOLSOS LATERAIS", "SIDE POCKETS"),
    ("BOLSOS", "POCKETS"),
    ("BOLSO", "POCKET"),
    # Zíperes e aviamentos
    ("ZÍPER INVERTIDO", "INVERTED ZIPPER"),
    ("ZIPER INVERTIDO", "INVERTED ZIPPER"),
    ("ZÍPER TRATORADO", "CHUNKY ZIPPER"),
    ("ZIPER TRATORADO", "CHUNKY ZIPPER"),
    ("ZÍPER PRINCIPAL", "MAIN ZIPPER"),
    ("ZIPER PRINCIPAL", "MAIN ZIPPER"),
    ("DENTE DO ZÍPER", "ZIPPER TEETH"),
    ("DENTE DO ZIPER", "ZIPPER TEETH"),
    ("ZÍPER", "ZIPPER"),
    ("ZIPER", "ZIPPER"),
    ("FIVELA PLÁSTICA", "PLASTIC BUCKLE"),
    ("FIVELA PLASTICA", "PLASTIC BUCKLE"),
    ("FIVELA DE METAL", "METAL BUCKLE"),
    ("FIVELA", "BUCKLE"),
    ("REGULADOR PLÁSTICO", "PLASTIC SLIDER"),
    ("REGULADOR PLASTICO", "PLASTIC SLIDER"),
    ("REGULADOR", "ADJUSTER"),
    ("MEIA ARGOLA", "D-RING"),
    ("MOSQUETÃO", "SNAP HOOK"),
    ("MOSQUETAO", "SNAP HOOK"),
    ("REBITE", "RIVET"),
    ("ILHÓS", "EYELET"),
    ("ILHOS", "EYELET"),
    ("BOTÃO MAGNÉTICO", "MAGNETIC BUTTON"),
    ("BOTAO MAGNETICO", "MAGNETIC BUTTON"),
    ("BOTÃO DE PRESSÃO", "SNAP BUTTON"),
    ("BOTAO DE PRESSAO", "SNAP BUTTON"),
    ("ELÁSTICO INTERNO", "INNER ELASTIC"),
    ("ELASTICO INTERNO", "INNER ELASTIC"),
    ("ELÁSTICO", "ELASTIC"),
    ("ELASTICO", "ELASTIC"),
    ("CADARÇO", "WEBBING"),
    ("CADARCO", "WEBBING"),
    ("CORDÃO", "DRAWSTRING"),
    ("CORDAO", "DRAWSTRING"),
    ("CHAVEIRO", "KEYCHAIN"),
    # Etiquetas e aplicações
    ("ETIQUETA EMBORRACHADA", "RUBBER PATCH"),
    ("ETIQUETA DE BORRACHA", "RUBBER PATCH"),
    ("ETIQUETA DE TECIDO", "FABRIC TAG"),
    ("ETIQUETA INTERNA", "INNER FABRIC TAG"),
    ("ETIQUETA DE IDENTIFICAÇÃO", "ID TAG"),
    ("ETIQUETA DE IDENTIFICACAO", "ID TAG"),
    ("PLACA DE METAL", "METAL PLATE"),
    ("PLACA METÁLICA", "METAL PLATE"),
    ("PLACA METALICA", "METAL PLATE"),
    ("BORDADO", "EMBROIDERY"),
    ("ESTAMPA LOCALIZADA", "LOCALIZED PRINT"),
    ("ESTAMPA CORRIDA", "ALL-OVER PRINT"),
    ("ESTAMPA", "PRINT"),
    ("MATELASSÊ", "MATELASSE"),
    ("COSTURA APARENTE", "TOP STITCHING"),
    ("COSTURA", "STITCHING"),
    ("VIVO", "PIPING"),
    # Partes estruturais e carrinho
    ("PAINEL FRONTAL", "FRONT PANEL"),
    ("PAINEL TRASEIRO", "BACK PANEL"),
    ("COSTAS ACOLCHOADAS", "PADDED BACK"),
    ("CORPO PRINCIPAL", "MAIN BODY"),
    ("CORPO", "BODY"),
    # Nota: "FOLE" NÃO deve ser traduzido — já é o termo técnico padrão entendido pelas fábricas na China.
    ("BASE REFORÇADA", "REINFORCED BOTTOM"),
    ("BASE REFORCADA", "REINFORCED BOTTOM"),
    ("FUNDO", "BOTTOM"),
    ("COMPARTIMENTO PARA NOTEBOOK", "LAPTOP COMPARTMENT"),
    ("COMPARTIMENTO PRINCIPAL", "MAIN COMPARTMENT"),
    ("COMPARTIMENTO", "COMPARTMENT"),
    ("DIVISÓRIA INTERNA", "INNER DIVIDER"),
    ("DIVISORIA INTERNA", "INNER DIVIDER"),
    ("CARRINHO", "TROLLEY"),
    ("RODINHA", "WHEEL"),
    ("RODINHAS", "WHEELS"),
    ("HASTE", "TROLLEY HANDLE"),
    # Materiais e produtos
    ("POLIÉSTER", "POLYESTER"),
    ("POLIESTER", "POLYESTER"),
    ("ALGODÃO", "COTTON"),
    ("ALGODAO", "COTTON"),
    ("TELA DUPLA", "DOUBLE MESH"),
    ("TELA", "MESH"),
    ("COURO SINTÉTICO", "PU LEATHER"),
    ("COURO SINTETICO", "PU LEATHER"),
    ("MOCHILA DE CARRINHO", "TROLLEY BACKPACK"),
    ("MOCHILA", "BACKPACK"),
    ("LANCHEIRA TÉRMICA", "THERMAL LUNCHBAG"),
    ("LANCHEIRA", "LUNCHBAG"),
    ("ESTOJO DUPLO", "DOUBLE PENCILCASE"),
    ("ESTOJO", "PENCILCASE"),
    # Cores comuns em português
    ("PRETO", "BLACK"),
    ("BRANCO", "WHITE"),
    ("CINZA", "GRAY"),
    ("VERMELHO", "RED"),
    ("AZUL MARINHO", "NAVY BLUE"),
    ("AZUL", "BLUE"),
    ("VERDE", "GREEN"),
    ("AMARELO", "YELLOW"),
    ("LARANJA", "ORANGE"),
    ("ROSA", "PINK"),
    ("ROXO", "PURPLE"),
    ("BEGE", "BEIGE"),
    ("MARROM", "BROWN"),
    ("DOURADO", "GOLD"),
    ("PRATA", "SILVER"),
    ("DETALHES", "DETAILS"),
    ("DETALHE", "DETAIL"),
    ("PRINCIPAL", "MAIN"),
    ("INTERNO", "INNER"),
    ("EXTERNO", "OUTER"),
    ("LATERAL", "SIDE"),
    ("FRONTAL", "FRONT"),
    ("TRASEIRO", "BACK"),
]

# Pré-compila regexes com fronteira de palavra (case-insensitive)
_COMPILED_RULES: List[Tuple[re.Pattern, str, str]] = [
    (re.compile(rf"(?<!\w){re.escape(pt)}(?!\w)", re.IGNORECASE), pt, en)
    for pt, en in GLOSSARY_PT_EN
]


def translate_text_pt_to_en(text: str) -> Tuple[str, List[Tuple[str, str]]]:
    """Traduz termos técnicos PT -> EN preservando formatação básica. Retorna (novo_texto, [(pt, en), ...])."""
    if not text or not text.strip():
        return text, []

    original = text
    was_upper = original == original.upper()
    matches_found: List[Tuple[str, str]] = []
    cur = original

    for pattern, pt_term, en_term in _COMPILED_RULES:
        if pattern.search(cur):
            rep = en_term if was_upper else en_term.title() if original.istitle() else en_term
            cur = pattern.sub(rep, cur)
            matches_found.append((pt_term, en_term))

    return cur, matches_found


def translate_sheet_pt_to_en(sheet_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Percorre toda a ficha (títulos de quadros, observações, descrições de cores e nomes de materiais)
    e retorna um resumo estruturado das sugestões PT -> EN + a ficha já padronizada.
    """
    translated = copy.deepcopy(sheet_data)
    changes: List[Dict[str, Any]] = []

    def _apply_field(container: Dict[str, Any], key: str, location: str) -> None:
        val = container.get(key) or ""
        if not isinstance(val, str) or not val.strip():
            return
        new_val, found = translate_text_pt_to_en(val)
        if found and new_val != val:
            container[key] = new_val
            changes.append(
                {
                    "location": location,
                    "field": key,
                    "original": val,
                    "translated": new_val,
                    "terms": [f"{a} → {b}" for a, b in found],
                }
            )

    for slot in translated.get("page1_slots", []):
        if slot.get("active"):
            _apply_field(slot, "title", f"Pág. 1 • Quadro {slot.get('code', '')}")

    for app_item in translated.get("applications", []):
        if app_item.get("active"):
            _apply_field(app_item, "title", f"Pág. 2 • Aplicação {app_item.get('code', '')}")

    _apply_field(translated, "page1_observation", "Pág. 1 • Observation")
    _apply_field(translated, "page2_observation_text", "Pág. 2 • Observation")

    for cw in (translated.get("colors") or {}).get("colorways", []):
        if not cw.get("active"):
            continue
        for row in cw.get("rows", []):
            _apply_field(row, "description", f"Pág. 3 • {cw.get('name', 'Color')}")

    for mat in translated.get("materials", []):
        if mat.get("active", True):
            _apply_field(mat, "name", f"Pág. 4 • Material {mat.get('code', '')}")

    return {
        "changes_count": len(changes),
        "changes": changes,
        "sheet": translated,
    }
