"""
Motor de Validação Inteligente da Ficha Derivada.
Quando há qualquer dúvida entre a Ficha Mãe e o produto desmembrado (ex: material ou aviamento
que normalmente não se aplica ao produto mas está ativo, campo específico do produto vazio,
shape não escolhido, etc.), retorna uma lista estruturada de alertas para que a plataforma
exiba o popup de decisão (Ignorar / Marcar com X / Corrigir) ANTES de gerar o arquivo.
"""

from typing import Any, Dict, List

from .glossary import translate_sheet_pt_to_en
from .templates_catalog import PRODUCT_TYPES


def validate_sheet(sheet_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    warnings: List[Dict[str, Any]] = []
    ptype_id = sheet_data.get("product_type", "lunchbag")
    tpl = PRODUCT_TYPES.get(ptype_id, PRODUCT_TYPES["lunchbag"])
    pname = tpl["label_pt"]

    # 1. Shape / Desenho Técnico selecionado?
    if not sheet_data.get("technical_drawing_image"):
        warnings.append(
            {
                "id": "missing_tech_drawing",
                "severity": "warning",
                "category": "Desenho Técnico",
                "title": f"Vetor / Desenho Técnico da {pname} não selecionado",
                "message": "Nenhum vetor base foi selecionado para a Página 1 (Technical Drawing). Deseja gerar mesmo assim ou selecionar um shape?",
                "suggested_action": "goto_tab_1",
                "action_label": "Selecionar Shape",
            }
        )

    # 2. Materiais improváveis para o produto ainda ativos
    unlikely_mats = [m.upper() for m in tpl.get("unlikely_materials", [])]
    for idx, mat in enumerate(sheet_data.get("materials", [])):
        if not mat.get("active", True):
            continue
        mname = (mat.get("name") or "").upper()
        for bad in unlikely_mats:
            if bad in mname:
                warnings.append(
                    {
                        "id": f"unlikely_mat_{idx}",
                        "severity": "question",
                        "category": "Materiais",
                        "title": f"Material '{mat.get('name')}' em {pname}?",
                        "message": f"O material '{mat.get('name')}' veio da ficha mãe, mas normalmente não é usado em {pname}. Deseja remover este material ou mantê-lo?",
                        "suggested_action": "disable_material",
                        "target_index": idx,
                        "action_label": "Desativar Material",
                    }
                )
                break

    # 3. Quadros da Página 1 (01..07) que não fazem sentido ou estão sem imagem
    unlikely_slots = [s.upper() for s in tpl.get("unlikely_slots", [])]
    required_slots = set(tpl.get("required_product_slots", []))

    for idx, slot in enumerate(sheet_data.get("page1_slots", [])):
        code = slot.get("code", "")
        title = (slot.get("title") or "").strip()
        active = bool(slot.get("active", False))

        if active:
            for bad in unlikely_slots:
                if bad in title.upper():
                    warnings.append(
                        {
                            "id": f"unlikely_p1_slot_{code}",
                            "severity": "question",
                            "category": "Aviamentos (Pág. 1)",
                            "title": f"Quadro {code}: {title} em {pname}?",
                            "message": f"Este aviamento foi herdado da ficha mãe, mas pode não se aplicar a {pname}. Deseja marcar com 'X' ou manter?",
                            "suggested_action": "cross_p1_slot",
                            "target_index": idx,
                            "action_label": "Marcar com X",
                        }
                    )
                    break

            if not slot.get("image"):
                warnings.append(
                    {
                        "id": f"empty_p1_slot_{code}",
                        "severity": "question",
                        "category": "Aviamentos (Pág. 1)",
                        "title": f"Quadro {code} ({title or 'Sem título'}) está ativo mas sem imagem",
                        "message": f"O quadro {code} específico de {pname} está ativo, porém ainda não possui imagem de referência. Deseja marcar com 'X', ignorar ou subir uma imagem?",
                        "suggested_action": "cross_p1_slot",
                        "target_index": idx,
                        "action_label": "Marcar com X",
                    }
                )
        elif code in required_slots:
            warnings.append(
                {
                    "id": f"inactive_required_{code}",
                    "severity": "info",
                    "category": "Aviamentos (Pág. 1)",
                    "title": f"Quadro padrão '{code}: {title}' está marcado com X",
                    "message": f"Em fichas de {pname}, o quadro '{title}' normalmente é preenchido. Confirma deixar marcado com X?",
                    "suggested_action": "goto_tab_2",
                    "action_label": "Revisar Quadro",
                }
            )

    # 4. Aplicações (Página 2) improváveis para o produto ainda ativas
    for idx, app in enumerate(sheet_data.get("applications", [])):
        if not app.get("active", False):
            continue
        title = (app.get("title") or "").upper()
        for bad in unlikely_slots:
            if bad in title:
                warnings.append(
                    {
                        "id": f"unlikely_app_{app.get('code')}",
                        "severity": "question",
                        "category": "Aplicações (Pág. 2)",
                        "title": f"Aplicação {app.get('code')}: {app.get('title')} em {pname}?",
                        "message": f"A aplicação '{app.get('title')}' veio da ficha mãe e normalmente não existe em {pname}. Deseja marcar com 'X' ou manter?",
                        "suggested_action": "cross_app_slot",
                        "target_index": idx,
                        "action_label": "Marcar com X",
                    }
                )
                break

    # 5. Página 3 (Colors) — verifica se a descrição ainda menciona "BACKPACK" em produto que não é mochila
    if ptype_id not in ("backpack", "trolley", "mini_backpack"):
        colorways = sheet_data.get("colors", {}).get("colorways", [])
        for c_idx, cw in enumerate(colorways):
            if not cw.get("active"):
                continue
            for r_idx, row in enumerate(cw.get("rows", [])):
                desc = (row.get("description") or "").upper()
                if "BACKPACK" in desc:
                    warnings.append(
                        {
                            "id": f"color_desc_backpack_{c_idx}_{r_idx}",
                            "severity": "question",
                            "category": "Cores (Pág. 3)",
                            "title": f"{cw.get('name')} ainda cita 'BACKPACK' na descrição",
                            "message": f"Na cor '{row.get('pantone')}', a descrição está '{row.get('description')}'. Deseja ajustar para '{tpl['name'].upper()}' ou ignorar?",
                            "suggested_action": "fix_color_desc",
                            "target_colorway": c_idx,
                            "target_row": r_idx,
                            "replacement_item": tpl["name"].upper(),
                            "action_label": f"Trocar para {tpl['name'].upper()}",
                        }
                    )

    # 6. Glossário PT -> EN — alerta se algum termo em português escapou para a ficha da China
    pt_check = translate_sheet_pt_to_en(sheet_data)
    if pt_check["changes_count"] > 0:
        sample_terms = ", ".join(c["terms"][0] for c in pt_check["changes"][:3] if c.get("terms"))
        warnings.append(
            {
                "id": "pt_terms_detected",
                "severity": "info",
                "category": "Idioma (Envio China)",
                "title": f"{pt_check['changes_count']} termo(s) em português detectado(s) na ficha",
                "message": f"Encontramos termos em português que podem ser padronizados para inglês técnico ({sample_terms}). Deseja traduzir automaticamente antes de gerar?",
                "suggested_action": "translate_pt_en",
                "action_label": "Padronizar PT → EN",
            }
        )

    return warnings
