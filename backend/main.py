"""
Clio Files Studio — API FastAPI principal.
Gerencia:
- Autenticação e cadastro de usuários pelo admin
- Upload e parsing rápido de ficha mãe (.pdf e .ai PDF-compatible até 200 MB) + upload opcional dos files originais
- Criação automática da pasta `files/` com todos os assets extraídos/originais e medidas para confecção
- Biblioteca de shapes (.ai, .pdf, .svg, .png) persistida em banco de dados
- Desmembramento automático de família (AV02 -> AV02.1, AV02.2, AV02.3...)
- Validação inteligente com popup de dúvidas antes de gerar o arquivo
- Geração de PDF oficial Clio Style editável no Illustrator + cópia .ai
- Organização automática em pastas locais + sincronização opcional com Google Drive
"""

import copy
import gc
import json
import logging
import re
import shutil
import sqlite3
import time
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import BackgroundTasks, Cookie, Depends, FastAPI, File, Form, Header, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .builtin_shapes import ensure_builtin_shapes
from .config import (
    ASSETS_DIR,
    BASE_DIR,
    CORS_ALLOWED_ORIGINS,
    DB_PATH,
    DRIVE_CREDS_PATH,
    FAMILIES_DIR,
    MAX_UPLOAD_BYTES,
    PRIVATE_DIR,
    REQUIRE_AUTH,
    SAMPLE_PDF_PATH,
    SHAPES_DIR,
    SESSION_TTL_DAYS,
    STORAGE_DIR,
    UPLOADS_DIR,
)
from .database import (
    begin_request_db_tracking,
    cleanup_request_db_tracking,
    create_session,
    db_session,
    delete_session,
    get_conn,
    get_user_by_token,
    hash_password,
    init_db,
    set_setting,
    verify_password,
)
from .drive_sync import get_drive_status, sync_file_to_drive
from .glossary import translate_sheet_pt_to_en
from .parser import extract_shape_from_sheet, inspect_file_asset, parse_mother_file, render_shape_preview
from .pdf_generator import generate_clio_pdf
from .security import (
    LoginRateLimiter,
    safe_resolve_storage_path,
    sanitize_svg_file,
    validate_uploaded_file_signature,
)
from .templates_catalog import PRODUCT_TYPES, resolve_pantone_hex
from .validator import validate_sheet
from .vector_colorizer import generate_colored_shape

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("clio_files_studio")

login_rate_limiter = LoginRateLimiter(max_attempts=5, window_seconds=300)

app = FastAPI(title="Clio Files Studio", version="1.3.0")

if CORS_ALLOWED_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=CORS_ALLOWED_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
else:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )


PUBLIC_API_PATHS = {
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/me",
    "/api/product-types",
}


def _client_ip(request: Request) -> str:
    xff = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if xff:
        return xff
    return (request.client.host if request.client else "unknown") or "unknown"


@app.middleware("http")
async def security_and_db_lifecycle_middleware(request: Request, call_next):
    db_tok = begin_request_db_tracking()
    try:
        path = request.url.path
        # Modo de produção fechado (CLIO_REQUIRE_AUTH=1): exige login em todas as rotas /api/* protegidas
        if REQUIRE_AUTH and path.startswith("/api/") and path not in PUBLIC_API_PATHS:
            auth_h = request.headers.get("authorization") or ""
            cookie_tok = request.cookies.get("clio_session") or ""
            tok = auth_h.replace("Bearer ", "").strip() if auth_h else cookie_tok.strip()
            if not tok or not get_user_by_token(tok):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Faça login para acessar a plataforma Clio Files Studio."},
                )

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        return response
    finally:
        cleanup_request_db_tracking(db_tok)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    err_id = f"ERR-{uuid.uuid4().hex[:8].upper()}"
    logger.exception("[%s] Erro inesperado em %s %s", err_id, request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={
            "detail": f"Erro interno inesperado (código {err_id}). Tente novamente ou informe este código ao administrador.",
            "error_id": err_id,
        },
    )


def _safe_unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except Exception:
        pass


def _cleanup_stale_uploads() -> None:
    """Remove ZIPs temporários antigos e previews expirados para não encher o disco."""
    now_ts = time.time()
    tmp_zips = UPLOADS_DIR / "tmp_zips"
    if tmp_zips.exists():
        for p in tmp_zips.glob("*.zip"):
            try:
                if now_ts - p.stat().st_mtime > 1800:
                    p.unlink(missing_ok=True)
            except Exception:
                pass
    # Limpa ZIPs legados na raiz de uploads/
    for p in UPLOADS_DIR.glob("*.zip"):
        try:
            if now_ts - p.stat().st_mtime > 3600:
                p.unlink(missing_ok=True)
        except Exception:
            pass
    prev_dir = UPLOADS_DIR / "previews"
    if prev_dir.exists():
        for p in prev_dir.glob("preview_*.pdf"):
            try:
                if now_ts - p.stat().st_mtime > 7200:
                    p.unlink(missing_ok=True)
            except Exception:
                pass


@app.on_event("startup")
def on_startup():
    init_db()
    ensure_builtin_shapes()
    _cleanup_stale_uploads()


# Monta APENAS subpastas de mídia seguras — NUNCA expõe `_private/` (clio_files.db nem credenciais do Drive!)
app.mount("/storage/uploads", StaticFiles(directory=str(UPLOADS_DIR)), name="storage_uploads")
app.mount("/storage/shapes", StaticFiles(directory=str(SHAPES_DIR)), name="storage_shapes")
app.mount("/storage/assets", StaticFiles(directory=str(ASSETS_DIR)), name="storage_assets")
app.mount("/storage/familias", StaticFiles(directory=str(FAMILIES_DIR)), name="storage_familias")

FRONTEND_DIR = BASE_DIR / "frontend"
if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


def _to_storage_url(path_str: Optional[str]) -> str:
    if not path_str:
        return ""
    try:
        p = Path(path_str).resolve()
        rel = p.relative_to(STORAGE_DIR.resolve())
        return "/storage/" + rel.as_posix()
    except Exception:
        return path_str


def _from_storage_url(url_or_path: Optional[str]) -> str:
    return safe_resolve_storage_path(url_or_path)


def _serialize_sheet_for_client(data: Dict[str, Any]) -> Dict[str, Any]:
    d = copy.deepcopy(data)
    for k in (
        "clio_logo",
        "technical_drawing_image",
        "shape_vector_path",
        "color_distribution_image",
        "color_distribution_vector",
        "similar_sample_image",
        "page2_observation_image",
    ):
        if d.get(k):
            d[k] = _to_storage_url(d[k])
    for s in d.get("page1_slots", []):
        if s.get("image"):
            s["image"] = _to_storage_url(s["image"])
        if s.get("source_file"):
            s["source_file"] = _to_storage_url(s["source_file"])
    for a in d.get("applications", []):
        if a.get("image"):
            a["image"] = _to_storage_url(a["image"])
        if a.get("source_file"):
            a["source_file"] = _to_storage_url(a["source_file"])
    for m in d.get("materials", []):
        m["images"] = [_to_storage_url(im) for im in m.get("images", []) if im]
    for cw in d.get("colors", {}).get("colorways", []):
        if cw.get("preview_image"):
            cw["preview_image"] = _to_storage_url(cw["preview_image"])
        if cw.get("custom_vector"):
            cw["custom_vector"] = _to_storage_url(cw["custom_vector"])
    for fa in d.get("files_assets", []):
        if fa.get("preview"):
            fa["preview"] = _to_storage_url(fa["preview"])
        if fa.get("file_path"):
            fa["file_url"] = _to_storage_url(fa["file_path"])
    return d


def _deserialize_sheet_from_client(data: Dict[str, Any]) -> Dict[str, Any]:
    d = copy.deepcopy(data)
    for k in (
        "clio_logo",
        "technical_drawing_image",
        "shape_vector_path",
        "color_distribution_image",
        "color_distribution_vector",
        "similar_sample_image",
        "page2_observation_image",
    ):
        if d.get(k):
            d[k] = _from_storage_url(d[k])
    for s in d.get("page1_slots", []):
        if s.get("image"):
            s["image"] = _from_storage_url(s["image"])
        if s.get("source_file"):
            s["source_file"] = _from_storage_url(s["source_file"])
    for a in d.get("applications", []):
        if a.get("image"):
            a["image"] = _from_storage_url(a["image"])
        if a.get("source_file"):
            a["source_file"] = _from_storage_url(a["source_file"])
    for m in d.get("materials", []):
        m["images"] = [_from_storage_url(im) for im in m.get("images", []) if im]
    for cw in d.get("colors", {}).get("colorways", []):
        if cw.get("preview_image"):
            cw["preview_image"] = _from_storage_url(cw["preview_image"])
        if cw.get("custom_vector"):
            cw["custom_vector"] = _from_storage_url(cw["custom_vector"])
    return d


def _repair_missing_source_files(sheet_data: Dict[str, Any], mother_file_path: Optional[str]) -> None:
    """
    Corrige caminhos de `source_file` quebrados (ex: arquivo temporário `uploads/mother_*.ai`
    que foi movido para a pasta definitiva da família), garantindo que todos os aviamentos e
    aplicações continuem 100% vetoriais e editáveis no Illustrator.
    """
    if not mother_file_path:
        return
    mp = Path(mother_file_path)
    if not mp.exists() or not mp.is_file():
        return
    mp_str = str(mp)
    for key in ("page1_slots", "applications"):
        for item in sheet_data.get(key, []) or []:
            sf = item.get("source_file") or ""
            if sf and not Path(sf).exists():
                # Se apontava para upload temporário da ficha mãe ou tem source_clip da ficha mãe
                if "mother_" in Path(sf).name or item.get("source_clip"):
                    item["source_file"] = mp_str
            elif not sf and item.get("source_clip"):
                item["source_file"] = mp_str


def get_current_user(
    authorization: Optional[str] = Header(None),
    clio_session: Optional[str] = Cookie(default=None),
) -> Optional[Dict[str, Any]]:
    token = ""
    if authorization:
        token = authorization.replace("Bearer ", "").strip()
    elif clio_session:
        token = clio_session.strip()
    if not token:
        return None
    return get_user_by_token(token)


def require_user(user: Optional[Dict[str, Any]] = Depends(get_current_user)) -> Dict[str, Any]:
    if not user:
        raise HTTPException(status_code=401, detail="Faça login para realizar esta ação.")
    return user


def require_admin(user: Optional[Dict[str, Any]] = Depends(get_current_user)) -> Dict[str, Any]:
    if not user:
        raise HTTPException(status_code=401, detail="Faça login como administrador para realizar esta ação.")
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Acesso restrito ao administrador.")
    return user


async def _save_upload_file(upload: UploadFile, dest: Path, validate_signature: bool = True) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    try:
        with dest.open("wb") as f:
            while True:
                chunk = await upload.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    dest.unlink(missing_ok=True)
                    raise HTTPException(status_code=413, detail="Arquivo excede o limite máximo de 200 MB.")
                f.write(chunk)
        if validate_signature:
            try:
                validate_uploaded_file_signature(dest, dest.suffix.lower())
            except ValueError as exc:
                dest.unlink(missing_ok=True)
                raise HTTPException(status_code=400, detail=str(exc))
            if dest.suffix.lower() == ".svg":
                sanitize_svg_file(dest)
    except HTTPException:
        raise
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    return total


def _safe_filename_part(s: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9,._-]+", "_", (s or "").strip())
    return clean.strip("_")[:48]


def _export_family_files_folder(family_dir: Path, parsed: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Cria a pasta `files/` dentro da pasta da família (ex: AV02/files/) com todos os assets
    extraídos da ficha mãe (ou originais enviados), nomeados com código, nome e medidas,
    além do manifesto `MEDIDAS_FILES.txt` para confecção.
    """
    files_dir = family_dir / "files"
    files_dir.mkdir(parents=True, exist_ok=True)

    assets: List[Dict[str, Any]] = []
    manifest_lines = [
        f"PASTA DE FILES & MEDIDAS — FAMÍLIA {parsed.get('base_ref', '')}",
        f"Série: {parsed.get('header', {}).get('series', '')} | Coleção: {parsed.get('header', {}).get('collection', '')}",
        "=" * 64,
        "",
    ]

    # 1. Aviamentos (Página 1: 01..07)
    for slot in parsed.get("page1_slots", []):
        if not slot.get("active") or not slot.get("image"):
            continue
        src = Path(slot["image"])
        if not src.exists():
            continue
        title = slot.get("title") or f"item_{slot['code']}"
        dim = slot.get("dimensions") or ""
        dim_suffix = f"_{_safe_filename_part(dim)}" if dim else ""
        fname = f"{slot['code']}_{_safe_filename_part(title)}{dim_suffix}{src.suffix}"
        dest = files_dir / fname
        if src.resolve() != dest.resolve():
            shutil.copy2(src, dest)
        assets.append(
            {
                "code": slot["code"],
                "section": "Aviamento (Pág. 1)",
                "title": title,
                "dimensions": dim or "Medida não informada",
                "filename": fname,
                "file_path": str(slot.get("source_file") or dest),
                "preview": str(dest),
                "is_original": bool(slot.get("source_file")),
            }
        )
        manifest_lines.append(f"[{slot['code']}] {title} — Medida: {dim or 'Não informada'} | Arquivo: {fname}")

    # 2. Aplicações (Página 2: 08..17)
    for app_item in parsed.get("applications", []):
        if not app_item.get("active") or not app_item.get("image"):
            continue
        src = Path(app_item["image"])
        if not src.exists():
            continue
        title = app_item.get("title") or f"app_{app_item['code']}"
        dim = app_item.get("dimensions") or ""
        dim_suffix = f"_{_safe_filename_part(dim)}" if dim else ""
        fname = f"{app_item['code']}_{_safe_filename_part(title)}{dim_suffix}{src.suffix}"
        dest = files_dir / fname
        if src.resolve() != dest.resolve():
            shutil.copy2(src, dest)
        assets.append(
            {
                "code": app_item["code"],
                "section": "Aplicação (Pág. 2)",
                "title": title,
                "dimensions": dim or "Medida não informada",
                "filename": fname,
                "file_path": str(app_item.get("source_file") or dest),
                "preview": str(dest),
                "is_original": bool(app_item.get("source_file")),
            }
        )
        manifest_lines.append(f"[{app_item['code']}] {title} — Medida: {dim or 'Não informada'} | Arquivo: {fname}")

    # 3. Materiais (Páginas 4+)
    for mat in parsed.get("materials", []):
        for idx, im_str in enumerate(mat.get("images", [])):
            src = Path(im_str)
            if not src.exists():
                continue
            fname = f"MATERIAL_{mat['code']}_{_safe_filename_part(mat['name'])}_{idx+1}{src.suffix}"
            dest = files_dir / fname
            if src.resolve() != dest.resolve():
                shutil.copy2(src, dest)
            assets.append(
                {
                    "code": mat["code"],
                    "section": "Material",
                    "title": mat["name"],
                    "dimensions": "Referência visual",
                    "filename": fname,
                    "file_path": str(dest),
                    "preview": str(dest),
                    "is_original": False,
                }
            )
            manifest_lines.append(f"[Material {mat['code']}] {mat['name']} | Arquivo: {fname}")

    (files_dir / "MEDIDAS_FILES.txt").write_text("\n".join(manifest_lines), encoding="utf-8")
    parsed["files_assets"] = assets
    parsed["files_audit"] = _build_files_audit(parsed)
    return assets


def _norm_dim_for_compare(d: str) -> str:
    """Normaliza string de medida para comparar '2,3 cm x 1,9 cm' vs '2.3cm | 1.9cm' sem falsos positivos."""
    if not d:
        return ""
    nums = re.findall(r"\d+(?:[.,]\d+)?", d)
    if not nums:
        return re.sub(r"\s+", "", d.lower())
    vals = sorted(round(float(n.replace(",", ".")), 2) for n in nums)
    return "|".join(f"{v:.2f}" for v in vals)


def _build_files_audit(parsed: Dict[str, Any]) -> Dict[str, Any]:
    """
    Checklist de Conferência Ficha Mãe x Pasta Files/:
    Compara medidas lidas na Ficha Mãe vs medidas lidas no File Original (PDF/AI/OCR)
    e identifica quadros ativos que ainda estão sem o file original correspondente.
    """
    items: List[Dict[str, Any]] = []
    ok_cnt = 0
    mismatch_cnt = 0
    missing_cnt = 0

    all_slots = [
        ("Pág. 1", s) for s in parsed.get("page1_slots", [])
    ] + [
        ("Pág. 2", a) for a in parsed.get("applications", [])
    ]

    for sec, s in all_slots:
        if not s.get("active"):
            continue
        code = s.get("code", "")
        title = s.get("title") or f"Quadro {code}"
        cur_dim = (s.get("dimensions") or "").strip()
        mother_dim = (s.get("mother_dimensions") if "mother_dimensions" in s else cur_dim) or ""
        file_dim = (s.get("file_dimensions") or "").strip()
        orig_name = (s.get("original_filename") or "").strip()
        has_orig = bool(orig_name)

        if has_orig and mother_dim and file_dim and _norm_dim_for_compare(mother_dim) != _norm_dim_for_compare(file_dim) and not s.get("dim_resolved"):
            status = "mismatch"
            mismatch_cnt += 1
        elif not has_orig:
            status = "missing_file"
            missing_cnt += 1
        else:
            status = "ok"
            ok_cnt += 1

        items.append(
            {
                "code": code,
                "section": sec,
                "title": title,
                "mother_dimensions": mother_dim,
                "file_dimensions": file_dim,
                "current_dimensions": cur_dim,
                "has_original_file": has_orig,
                "original_filename": orig_name,
                "status": status,
            }
        )

    return {
        "summary": {
            "total": len(items),
            "ok": ok_cnt,
            "mismatch": mismatch_cnt,
            "missing_file": missing_cnt,
        },
        "items": items,
    }


def _attach_uploaded_original_file(family_dir: Path, parsed: Dict[str, Any], saved_path: Path, original_name: str) -> Dict[str, Any]:
    """
    Salva um file original na pasta `files/originais/`, calcula a dimensão física real em cm
    e tenta vincular automaticamente ao quadro correspondente (01..17) pelo número ou nome!
    """
    orig_dir = family_dir / "files" / "originais"
    orig_dir.mkdir(parents=True, exist_ok=True)
    final_orig = orig_dir / original_name
    if saved_path.resolve() != final_orig.resolve():
        shutil.copy2(saved_path, final_orig)

    preview_path = orig_dir / f"{final_orig.stem}_preview.png"
    info = inspect_file_asset(final_orig, preview_path)

    # Auto-match com slot 01..07 ou aplicação 08..17
    stem_up = final_orig.stem.upper()
    code_match = re.match(r"^(\d{1,2})\b", stem_up)
    matched_code = f"{int(code_match.group(1)):02d}" if code_match else None

    linked_to = None
    all_slots = parsed.get("page1_slots", []) + parsed.get("applications", [])

    # Detecta se o arquivo subido é uma ficha de especificação multi-cor (ex: RB01_Zipper_Puller.ai)
    # Se for ficha completa E o quadro da Ficha Mãe já tiver o desenho vetorial limpo, NÃO sobrescreve o desenho
    # (mantém o vetor limpo da Ficha Mãe e apenas confere/atualiza as medidas + guarda o original em files/originais!)
    is_spec_sheet = False
    if final_orig.suffix.lower() in (".ai", ".pdf"):
        try:
            import fitz as _fitz
            _d = _fitz.open(str(final_orig))
            _t = (_d[0].get_text("text") or "").upper() if len(_d) > 0 else ""
            _d.close()
            if ("TECHNICAL DRAWING" in _t) or ("RB - A" in _t) or ("RB-A" in _t) or ("REFERENCE:" in _t and "ITEM:" in _t):
                is_spec_sheet = True
        except Exception:
            pass

    def _apply_to_slot(slot_obj: Dict[str, Any]) -> None:
        has_clean_mother_img = bool(slot_obj.get("image") and Path(slot_obj["image"]).exists())
        # Preserva medida original da Ficha Mãe para o Checklist de Conferência!
        if "mother_dimensions" not in slot_obj:
            slot_obj["mother_dimensions"] = (slot_obj.get("dimensions") or "").strip()
        slot_obj["original_filename"] = original_name
        if info.get("dimensions"):
            slot_obj["file_dimensions"] = info["dimensions"]
            slot_obj["dimensions"] = info["dimensions"]
            slot_obj["dim_resolved"] = False
        slot_obj["active"] = True
        # Só substitui o visual do quadro se NÃO for ficha completa multi-cor ou se o quadro da mãe estiver vazio
        if (not is_spec_sheet) or (not has_clean_mother_img):
            slot_obj["image"] = info["preview_path"]
            slot_obj["source_file"] = str(final_orig)
            slot_obj["source_page"] = 0
            slot_obj["source_clip"] = info.get("source_clip")

    # 1) Match by numeric code prefix (e.g., "01_puxador.ai" -> slot "01")
    if matched_code:
        for s in all_slots:
            if s.get("code") == matched_code:
                _apply_to_slot(s)
                linked_to = f"{s['code']}: {s.get('title') or final_orig.stem}"
                break

    # 2) Match inteligente por pontuação de tokens (padrão real Clio: "RB01_Zipper_Puller.ai", "RB_Fabric_Tag.ai", "RB01_Linning_Rapport.ai")
    if not linked_to:
        # Remove prefixo de família (ex: RB01_, RB_, AV02_, CP025_, RB_1.6_)
        clean_stem = re.sub(r"^[A-Z]{1,4}\d*(?:\.\d+)?[\s_-]+", "", stem_up)
        stop_words = {"WITH", "FOR", "THE", "AND", "BACKPACK", "LUNCHBAG", "PENCILCASE", "RB01", "RB"}
        ftokens = set(re.findall(r"[A-Z0-9]{2,}", clean_stem)) - stop_words
        best_slot = None
        best_score = 0
        for s in all_slots:
            stitle = (s.get("title") or "").upper()
            stokens = set(re.findall(r"[A-Z0-9]{2,}", stitle)) - stop_words
            if not ftokens or not stokens:
                continue
            overlap = len(ftokens & stokens)
            # Dá bônus para prefixo parcial (ex: EYELET vs EYELETS, MAGNECTIC vs MAGNETIC)
            partial = sum(1 for ft in ftokens for st in stokens if len(ft) >= 4 and len(st) >= 4 and (ft.startswith(st[:4]) or st.startswith(ft[:4])))
            score = overlap * 3 + partial
            if score > best_score and (overlap >= 1 or partial >= 2):
                best_score = score
                best_slot = s
        if best_slot is not None:
            _apply_to_slot(best_slot)
            linked_to = f"{best_slot['code']}: {best_slot.get('title')}"

    # Registra na lista de originais da família para permitir vínculo manual na interface
    parsed.setdefault("uploaded_originals", [])
    orig_rec = {
        "id": uuid.uuid4().hex[:8],
        "filename": original_name,
        "file_path": str(final_orig),
        "preview": info["preview_path"],
        "dimensions": info["dimensions"],
        "source_clip": info.get("source_clip"),
        "linked_to": linked_to or "",
    }
    parsed["uploaded_originals"].append(orig_rec)
    return orig_rec


# =============================================================================
# AUTH & USERS
# =============================================================================
class LoginPayload(BaseModel):
    username: str
    password: str


class CreateUserPayload(BaseModel):
    username: str
    full_name: str
    email: Optional[str] = ""
    password: str
    role: str = "designer"


class UpdateUserPayload(BaseModel):
    full_name: Optional[str] = None
    email: Optional[str] = None
    password: Optional[str] = None
    role: Optional[str] = None
    active: Optional[bool] = None


@app.post("/api/auth/login")
def login(payload: LoginPayload, request: Request, response: Response):
    username_clean = payload.username.strip()
    ip = _client_ip(request)
    user_key = f"{ip}:{username_clean.lower()}"
    ip_key = f"ip:{ip}"

    for key in (user_key, ip_key):
        blocked, retry_after = login_rate_limiter.check_blocked(key)
        if blocked:
            raise HTTPException(
                status_code=429,
                detail=f"Muitas tentativas inválidas de login. Aguarde {retry_after}s e tente novamente.",
            )

    with db_session() as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username_clean,)).fetchone()
    if not row or not row["active"] or not verify_password(payload.password, row["password_hash"]):
        login_rate_limiter.record_failure(user_key)
        login_rate_limiter.record_failure(ip_key)
        logger.warning("Login falhou para usuario='%s' ip='%s'", username_clean, ip)
        raise HTTPException(status_code=401, detail="Usuário ou senha inválidos.")

    login_rate_limiter.reset(user_key)
    login_rate_limiter.reset(ip_key)
    token = create_session(row["id"])
    response.set_cookie(
        key="clio_session",
        value=token,
        httponly=True,
        samesite="lax",
        max_age=SESSION_TTL_DAYS * 86400,
    )
    return {
        "token": token,
        "user": {
            "id": row["id"],
            "username": row["username"],
            "full_name": row["full_name"],
            "email": row["email"],
            "role": row["role"],
        },
    }


@app.post("/api/auth/logout")
def logout(
    response: Response,
    authorization: Optional[str] = Header(None),
    clio_session: Optional[str] = Cookie(default=None),
):
    tok = authorization.replace("Bearer ", "").strip() if authorization else (clio_session or "").strip()
    if tok:
        delete_session(tok)
    response.delete_cookie("clio_session")
    return {"ok": True}


@app.get("/api/auth/me")
def me(user: Optional[Dict[str, Any]] = Depends(get_current_user)):
    return {"user": user, "require_auth": REQUIRE_AUTH}


@app.get("/api/users")
def list_users(admin: Dict[str, Any] = Depends(require_admin)):
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, username, full_name, email, role, active, created_at FROM users ORDER BY id ASC"
    ).fetchall()
    conn.close()
    return {"users": [dict(r) for r in rows]}


@app.post("/api/users")
def create_user(payload: CreateUserPayload, admin: Dict[str, Any] = Depends(require_admin)):
    uname = payload.username.strip().lower()
    if not uname or len(payload.password) < 4:
        raise HTTPException(status_code=400, detail="Informe usuário e senha (mínimo 4 caracteres).")
    conn = get_conn()
    try:
        cur = conn.execute(
            """
            INSERT INTO users (username, full_name, email, password_hash, role, active, created_at)
            VALUES (?, ?, ?, ?, ?, 1, ?)
            """,
            (
                uname,
                payload.full_name.strip() or uname,
                (payload.email or "").strip(),
                hash_password(payload.password),
                payload.role if payload.role in ("admin", "designer") else "designer",
                datetime.now().isoformat(),
            ),
        )
        conn.commit()
        uid = cur.lastrowid
    except Exception:
        conn.close()
        raise HTTPException(status_code=409, detail="Nome de usuário já existe.")
    conn.close()
    return {"id": uid, "username": uname}


@app.patch("/api/users/{user_id}")
def update_user(user_id: int, payload: UpdateUserPayload, admin: Dict[str, Any] = Depends(require_admin)):
    conn = get_conn()
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Usuário não encontrado.")
    full_name = payload.full_name if payload.full_name is not None else row["full_name"]
    email = payload.email if payload.email is not None else row["email"]
    role = payload.role if payload.role in ("admin", "designer") else row["role"]
    active = int(payload.active) if payload.active is not None else row["active"]
    pw_hash = hash_password(payload.password) if payload.password else row["password_hash"]
    conn.execute(
        "UPDATE users SET full_name=?, email=?, role=?, active=?, password_hash=? WHERE id=?",
        (full_name, email, role, active, pw_hash, user_id),
    )
    conn.commit()
    conn.close()
    return {"ok": True}



# =============================================================================
# PRODUCT TYPES & SHAPES LIBRARY
# =============================================================================
@app.get("/api/product-types")
def get_product_types():
    return {"product_types": list(PRODUCT_TYPES.values())}


@app.get("/api/pantone/lookup")
def lookup_pantone(name: str):
    hex_val = resolve_pantone_hex(name, fallback="")
    return {"name": name, "hex": hex_val, "found": bool(hex_val)}


@app.get("/api/shapes")
def list_shapes(product_type: Optional[str] = None):
    conn = get_conn()
    if product_type:
        rows = conn.execute(
            "SELECT * FROM shapes WHERE product_type = ? ORDER BY is_builtin ASC, id DESC", (product_type,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM shapes ORDER BY is_builtin ASC, id DESC").fetchall()
    conn.close()
    result = []
    for r in rows:
        d = dict(r)
        d["file_url"] = _to_storage_url(d["file_path"])
        d["preview_url"] = _to_storage_url(d["preview_path"])
        result.append(d)
    return {"shapes": result}


@app.post("/api/shapes")
async def upload_shape(
    name: str = Form(...),
    product_type: str = Form(...),
    file: UploadFile = File(...),
    user: Optional[Dict[str, Any]] = Depends(get_current_user),
):
    if product_type not in PRODUCT_TYPES:
        raise HTTPException(status_code=400, detail="Tipo de produto inválido.")
    ext = Path(file.filename or "shape.ai").suffix.lower()
    if ext not in (".ai", ".pdf", ".svg", ".png", ".jpg", ".jpeg", ".webp"):
        raise HTTPException(status_code=400, detail="Formato não suportado. Use .ai, .pdf, .svg ou .png/.jpg.")

    uid = uuid.uuid4().hex[:10]
    safe_base = re.sub(r"[^a-zA-Z0-9_-]+", "_", name.strip())[:40] or "shape"
    dest_path = SHAPES_DIR / f"{product_type}_{safe_base}_{uid}{ext}"
    await _save_upload_file(file, dest_path)

    preview_path = SHAPES_DIR / f"{product_type}_{safe_base}_{uid}_preview.png"
    try:
        render_shape_preview(dest_path, preview_path)
    except Exception as exc:
        dest_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"Erro ao processar shape: {exc}")

    conn = get_conn()
    cur = conn.execute(
        """
        INSERT INTO shapes (name, product_type, file_path, preview_path, original_filename, file_ext, is_builtin, created_by, created_at)
        VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
        """,
        (
            name.strip(),
            product_type,
            str(dest_path),
            str(preview_path),
            file.filename or dest_path.name,
            ext,
            user["username"] if user else "guest",
            datetime.now().isoformat(),
        ),
    )
    conn.commit()
    shape_id = cur.lastrowid
    row = dict(conn.execute("SELECT * FROM shapes WHERE id = ?", (shape_id,)).fetchone())
    conn.close()
    row["file_url"] = _to_storage_url(row["file_path"])
    row["preview_url"] = _to_storage_url(row["preview_path"])
    return {"shape": row}


@app.put("/api/shapes/{shape_id}")
async def update_shape(
    shape_id: int,
    name: str = Form(...),
    product_type: str = Form(...),
    file: Optional[UploadFile] = File(None),
):
    if product_type not in PRODUCT_TYPES:
        raise HTTPException(status_code=400, detail="Tipo de produto inválido.")
    conn = get_conn()
    row = conn.execute("SELECT * FROM shapes WHERE id = ?", (shape_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Shape não encontrado.")

    file_path = row["file_path"]
    preview_path = row["preview_path"]
    orig_name = row["original_filename"]
    file_ext = row["file_ext"]

    if file and file.filename:
        ext = Path(file.filename).suffix.lower()
        if ext not in (".ai", ".pdf", ".svg", ".png", ".jpg", ".jpeg", ".webp"):
            conn.close()
            raise HTTPException(status_code=400, detail="Formato não suportado. Use .ai, .pdf, .svg ou .png/.jpg.")
        uid = uuid.uuid4().hex[:10]
        safe_base = re.sub(r"[^a-zA-Z0-9_-]+", "_", name.strip())[:40] or "shape"
        dest_path = SHAPES_DIR / f"{product_type}_{safe_base}_{uid}{ext}"
        await _save_upload_file(file, dest_path)
        new_preview = SHAPES_DIR / f"{product_type}_{safe_base}_{uid}_preview.png"
        try:
            render_shape_preview(dest_path, new_preview)
        except Exception as exc:
            dest_path.unlink(missing_ok=True)
            conn.close()
            raise HTTPException(status_code=400, detail=f"Erro ao processar novo arquivo do shape: {exc}")
        file_path = str(dest_path)
        preview_path = str(new_preview)
        orig_name = file.filename
        file_ext = ext

    conn.execute(
        """
        UPDATE shapes
        SET name=?, product_type=?, file_path=?, preview_path=?, original_filename=?, file_ext=?
        WHERE id=?
        """,
        (name.strip(), product_type, file_path, preview_path, orig_name, file_ext, shape_id),
    )
    conn.commit()
    updated = dict(conn.execute("SELECT * FROM shapes WHERE id = ?", (shape_id,)).fetchone())
    conn.close()
    updated["file_url"] = _to_storage_url(updated["file_path"])
    updated["preview_url"] = _to_storage_url(updated["preview_path"])
    return {"shape": updated}


@app.delete("/api/shapes/{shape_id}")
def delete_shape(shape_id: int, user: Dict[str, Any] = Depends(require_user)):
    conn = get_conn()
    row = conn.execute("SELECT * FROM shapes WHERE id = ?", (shape_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Shape não encontrado.")
    conn.execute("DELETE FROM shapes WHERE id = ?", (shape_id,))
    conn.commit()
    conn.close()
    # Remove arquivos do disco com segurança se estiverem dentro de SHAPES_DIR
    for p_str in (row["file_path"], row["preview_path"]):
        if p_str:
            p = Path(p_str)
            if p.exists() and SHAPES_DIR.resolve() in p.resolve().parents:
                p.unlink(missing_ok=True)
    return {"ok": True}

@app.post("/api/shapes/extract-from-sheets")
async def extract_shapes_from_sheets(
    files: List[UploadFile] = File(...),
    user: Optional[Dict[str, Any]] = Depends(get_current_user),
):
    """
    Recebe uma ou várias fichas Clio antigas (.ai ou .pdf, ex: RB01.1.ai .. RB01.14.ai),
    extrai automaticamente o Desenho Técnico vetorial de cada uma, detecta o tipo de produto
    pelo cabeçalho e salva direto na biblioteca de Shapes!
    """
    if not files:
        raise HTTPException(status_code=400, detail="Envie pelo menos uma ficha (.ai ou .pdf).")

    created = []
    errors = []
    conn = get_conn()
    now = datetime.now().isoformat()
    created_by = user["username"] if user else "guest"

    for f in files:
        fname = f.filename or "ficha.ai"
        ext = Path(fname).suffix.lower()
        if ext not in (".ai", ".pdf"):
            errors.append({"filename": fname, "error": "Formato não suportado (use .ai ou .pdf)."})
            continue

        uid = uuid.uuid4().hex[:10]
        tmp_path = UPLOADS_DIR / f"extract_src_{uid}{ext}"
        await _save_upload_file(f, tmp_path)
        try:
            safe_stem = _safe_filename_part(Path(fname).stem)[:36] or "shape"
            out_pdf = SHAPES_DIR / f"extracted_{safe_stem}_{uid}.pdf"
            out_png = SHAPES_DIR / f"extracted_{safe_stem}_{uid}_preview.png"
            info = extract_shape_from_sheet(tmp_path, out_pdf, out_png)

            cur = conn.execute(
                """
                INSERT INTO shapes (name, product_type, file_path, preview_path, original_filename, file_ext, is_builtin, created_by, created_at)
                VALUES (?, ?, ?, ?, ?, '.pdf', 0, ?, ?)
                """,
                (
                    info["suggested_name"],
                    info["product_type"],
                    info["file_path"],
                    info["preview_path"],
                    fname,
                    created_by,
                    now,
                ),
            )
            shape_id = cur.lastrowid
            row = dict(conn.execute("SELECT * FROM shapes WHERE id = ?", (shape_id,)).fetchone())
            row["file_url"] = _to_storage_url(row["file_path"])
            row["preview_url"] = _to_storage_url(row["preview_path"])
            created.append(row)
        except Exception as exc:
            errors.append({"filename": fname, "error": str(exc)})
        finally:
            tmp_path.unlink(missing_ok=True)

    conn.commit()
    conn.close()
    return {"created": created, "errors": errors, "count": len(created)}



# =============================================================================
# FAMILIES, MOTHER SHEET & EXTRA ORIGINAL FILES UPLOAD
# =============================================================================
def _schedule_drive_sync(
    background_tasks: Optional[BackgroundTasks],
    paths: List[Path],
    safe_base: str,
    safe_sub: Optional[str] = None,
) -> Dict[str, Any]:
    """Envia arquivos para o Google Drive em background para nunca travar a resposta HTTP."""
    status = get_drive_status()
    if not status["configured"]:
        return {
            "synced": False,
            "reason": "Credenciais do Google Drive não configuradas (salvo localmente na pasta da família).",
            "folder_url": status["folder_url"],
        }
    valid_paths = [p for p in paths if p and p.exists()]
    if background_tasks is not None and valid_paths:
        for p in valid_paths:
            background_tasks.add_task(sync_file_to_drive, p, safe_base, safe_sub)
        return {
            "synced": True,
            "queued": True,
            "reason": "Enviando arquivos para o Google Drive em segundo plano.",
            "folder_url": status["folder_url"],
            "file_url": status["folder_url"],
        }
    last_res = {"synced": False, "folder_url": status["folder_url"]}
    for p in valid_paths:
        last_res = sync_file_to_drive(p, safe_base, safe_sub)
    return last_res


def _register_mother_family(
    file_path: Path,
    original_filename: str,
    created_by: str,
    extra_saved_files: Optional[List[tuple]] = None,
    background_tasks: Optional[BackgroundTasks] = None,
) -> Dict[str, Any]:
    parsed = parse_mother_file(file_path)
    header = parsed["header"]
    mother_ref = header.get("reference") or Path(original_filename).stem
    base_ref = parsed["base_ref"] or mother_ref.split(".")[0]
    safe_base = re.sub(r"[^a-zA-Z0-9_-]+", "_", base_ref)
    safe_mother = re.sub(r"[^a-zA-Z0-9._-]+", "_", mother_ref)

    family_dir = FAMILIES_DIR / safe_base
    mother_dir = family_dir / safe_mother
    mother_dir.mkdir(parents=True, exist_ok=True)
    stored_mother_path = mother_dir / original_filename
    if file_path.resolve() != stored_mother_path.resolve():
        # Move em vez de duplicar quando o arquivo temporário veio de UPLOADS_DIR (economiza 135+ MB em disco!)
        if UPLOADS_DIR.resolve() in file_path.resolve().parents:
            shutil.move(str(file_path), str(stored_mother_path))
        else:
            shutil.copy2(file_path, stored_mother_path)
    # Atualiza todos os source_file que apontavam para o arquivo temporário movido!
    _repair_missing_source_files(parsed, str(stored_mother_path))
    gc.collect()

    # Attach any original files uploaded alongside the mother sheet
    uploaded_originals_report = []
    for tmp_p, orig_name in (extra_saved_files or []):
        try:
            rep = _attach_uploaded_original_file(family_dir, parsed, tmp_p, orig_name)
            uploaded_originals_report.append(rep)
        except Exception:
            pass

    # Export `files/` folder with all assets + dimensions manifest
    _export_family_files_folder(family_dir, parsed)

    drive_res = _schedule_drive_sync(background_tasks, [stored_mother_path], safe_base, safe_mother)

    now = datetime.now().isoformat()
    conn = get_conn()
    existing = conn.execute("SELECT id FROM families WHERE base_ref = ?", (base_ref,)).fetchone()

    if existing:
        family_id = existing["id"]
        conn.execute(
            """
            UPDATE families
            SET mother_ref=?, collection=?, series=?, designer=?, designer_file=?, responsible=?,
                mother_file_path=?, mother_data_json=?, folder_path=?, updated_at=?
            WHERE id=?
            """,
            (
                mother_ref,
                header.get("collection", ""),
                header.get("series", ""),
                header.get("designer", ""),
                header.get("designer_file", ""),
                header.get("responsible", ""),
                str(stored_mother_path),
                json.dumps(parsed, ensure_ascii=False),
                str(family_dir),
                now,
                family_id,
            ),
        )
    else:
        cur = conn.execute(
            """
            INSERT INTO families (
                base_ref, mother_ref, collection, series, designer, designer_file, responsible,
                mother_file_path, mother_data_json, folder_path, drive_folder_id, created_by, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                base_ref,
                mother_ref,
                header.get("collection", ""),
                header.get("series", ""),
                header.get("designer", ""),
                header.get("designer_file", ""),
                header.get("responsible", ""),
                str(stored_mother_path),
                json.dumps(parsed, ensure_ascii=False),
                str(family_dir),
                drive_res.get("file_id", ""),
                created_by,
                now,
                now,
            ),
        )
        family_id = cur.lastrowid

    seq_num = 1
    m_seq = re.search(r"\.(\d+)$", mother_ref)
    if m_seq:
        seq_num = int(m_seq.group(1))

    existing_sheet = conn.execute("SELECT id FROM sheets WHERE reference = ?", (mother_ref,)).fetchone()
    if not existing_sheet:
        conn.execute(
            """
            INSERT INTO sheets (
                family_id, reference, sequence_num, product_type, item_name, size,
                data_json, pdf_path, status, created_by, created_at, updated_at
            ) VALUES (?, ?, ?, 'backpack', ?, ?, ?, ?, 'mother', ?, ?, ?)
            """,
            (
                family_id,
                mother_ref,
                seq_num,
                header.get("item", "Backpack"),
                header.get("size", '16"'),
                json.dumps(parsed, ensure_ascii=False),
                str(stored_mother_path),
                created_by,
                now,
                now,
            ),
        )
    else:
        conn.execute(
            "UPDATE sheets SET data_json=?, updated_at=? WHERE id=?",
            (json.dumps(parsed, ensure_ascii=False), now, existing_sheet["id"]),
        )

    conn.commit()
    conn.close()

    return {
        "family_id": family_id,
        "base_ref": base_ref,
        "mother_ref": mother_ref,
        "mother_data": _serialize_sheet_for_client(parsed),
        "uploaded_originals": uploaded_originals_report,
        "files_zip_url": f"/api/download/family/{family_id}/files-zip",
        "drive_sync": drive_res,
    }


@app.post("/api/families/upload-mother")
async def upload_mother_sheet(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    extra_files: List[UploadFile] = File(default=[]),
    user: Optional[Dict[str, Any]] = Depends(get_current_user),
):
    ext = Path(file.filename or "ficha.pdf").suffix.lower()
    if ext not in (".pdf", ".ai"):
        raise HTTPException(status_code=400, detail="Envie a ficha mãe em formato .pdf ou .ai (PDF-compatible).")

    tmp_path = UPLOADS_DIR / f"mother_{uuid.uuid4().hex[:8]}{ext}"
    await _save_upload_file(file, tmp_path)

    saved_extras = []
    for ef in extra_files or []:
        if not ef.filename:
            continue
        ef_ext = Path(ef.filename).suffix.lower()
        if ef_ext in (".ai", ".pdf", ".svg", ".png", ".jpg", ".jpeg", ".webp"):
            t_ef = UPLOADS_DIR / f"extra_{uuid.uuid4().hex[:8]}{ef_ext}"
            await _save_upload_file(ef, t_ef)
            saved_extras.append((t_ef, ef.filename))

    try:
        res = _register_mother_family(
            tmp_path,
            file.filename or tmp_path.name,
            user["username"] if user else "guest",
            saved_extras,
            background_tasks=background_tasks,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        tmp_path.unlink(missing_ok=True)
        for t_ef, _ in saved_extras:
            t_ef.unlink(missing_ok=True)
    return res


@app.post("/api/families/{family_id}/upload-files")
async def upload_additional_family_files(
    family_id: int,
    extra_files: List[UploadFile] = File(...),
    skip_export: bool = False,
):
    conn = get_conn()
    fam = conn.execute("SELECT * FROM families WHERE id = ?", (family_id,)).fetchone()
    if not fam:
        conn.close()
        raise HTTPException(status_code=404, detail="Família não encontrada.")

    parsed = json.loads(fam["mother_data_json"])
    family_dir = Path(fam["folder_path"])
    reports = []

    for ef in extra_files:
        if not ef.filename:
            continue
        ef_ext = Path(ef.filename).suffix.lower()
        if ef_ext not in (".ai", ".pdf", ".svg", ".png", ".jpg", ".jpeg", ".webp"):
            continue
        tmp = UPLOADS_DIR / f"extra_{uuid.uuid4().hex[:8]}{ef_ext}"
        await _save_upload_file(ef, tmp)
        try:
            rep = _attach_uploaded_original_file(family_dir, parsed, tmp, ef.filename)
            reports.append(rep)
        finally:
            tmp.unlink(missing_ok=True)
            gc.collect()

    if not skip_export:
        _export_family_files_folder(family_dir, parsed)
    now = datetime.now().isoformat()
    conn.execute(
        "UPDATE families SET mother_data_json=?, updated_at=? WHERE id=?",
        (json.dumps(parsed, ensure_ascii=False), now, family_id),
    )
    conn.commit()
    conn.close()

    return {
        "uploaded": reports,
        "mother_data": _serialize_sheet_for_client(parsed),
        "files_zip_url": f"/api/download/family/{family_id}/files-zip",
    }


@app.post("/api/families/load-sample")
def load_sample_mother(user: Optional[Dict[str, Any]] = Depends(get_current_user)):
    if not SAMPLE_PDF_PATH.exists():
        raise HTTPException(status_code=404, detail="Arquivo de exemplo AV02.1.pdf não encontrado em PDF Teste/.")
    return _register_mother_family(SAMPLE_PDF_PATH, SAMPLE_PDF_PATH.name, user["username"] if user else "guest")


@app.get("/api/families")
def list_families():
    conn = get_conn()
    fams = conn.execute("SELECT * FROM families ORDER BY updated_at DESC").fetchall()
    out = []
    for f in fams:
        fd = dict(f)
        sheets = conn.execute(
            "SELECT id, reference, sequence_num, product_type, item_name, size, status, version_num, pdf_path, ai_path, created_at, updated_at FROM sheets WHERE family_id = ? ORDER BY sequence_num ASC",
            (fd["id"],),
        ).fetchall()
        fd["sheets"] = [dict(s) for s in sheets]
        fd.pop("mother_data_json", None)
        out.append(fd)
    conn.close()
    return {"families": out}


@app.get("/api/families/{family_id}")
def get_family(family_id: int):
    conn = get_conn()
    f = conn.execute("SELECT * FROM families WHERE id = ?", (family_id,)).fetchone()
    if not f:
        conn.close()
        raise HTTPException(status_code=404, detail="Família não encontrada.")
    fd = dict(f)
    mother_data = json.loads(fd.pop("mother_data_json"))
    sheets = conn.execute(
        "SELECT id, reference, sequence_num, product_type, item_name, size, status, version_num, pdf_path, ai_path, created_at, updated_at FROM sheets WHERE family_id = ? ORDER BY sequence_num ASC",
        (family_id,),
    ).fetchall()
    conn.close()
    fd["mother_data"] = _serialize_sheet_for_client(mother_data)
    fd["sheets"] = [dict(s) for s in sheets]
    return {"family": fd}


# =============================================================================
# PREPARE DERIVED SHEET
# =============================================================================
class PrepareDerivedPayload(BaseModel):
    product_type: str
    shape_id: Optional[int] = None


def _scale_dimension_str(dim_str: str, factor: float) -> str:
    """Sugere redução proporcional de medidas em cm (ex: '6 cm' * 0.80 -> '4,8 cm') quando factor < 1."""
    if not dim_str or factor >= 0.99 or factor <= 0.2:
        return dim_str

    def repl(m):
        raw_num = m.group(1).replace(",", ".")
        unit = m.group(2)
        try:
            val = float(raw_num) * factor
            s = f"{val:.1f}".replace(".", ",")
            if s.endswith(",0"):
                s = s[:-2]
            return f"{s} {unit}"
        except Exception:
            return m.group(0)

    return re.sub(r"(\d+(?:[.,]\d+)?)\s*(cm|mm)\b", repl, dim_str, flags=re.IGNORECASE)


def _build_derived_sheet(
    fam: Dict[str, Any],
    product_type: str,
    shape_id: Optional[int],
    next_seq: int,
    conn,
) -> Dict[str, Any]:
    next_ref = f"{fam['base_ref']}.{next_seq}"

    shape_preview = ""
    shape_vector = ""
    saved_anchors: Dict[str, Any] = {}
    if shape_id:
        srow = conn.execute("SELECT * FROM shapes WHERE id = ?", (shape_id,)).fetchone()
        if srow:
            shape_preview = srow["preview_path"]
            shape_vector = srow["file_path"]
            if srow["anchors_json"]:
                try:
                    saved_anchors = json.loads(srow["anchors_json"])
                except Exception:
                    saved_anchors = {}

    # Assets padrão por produto (ex: Thermal Linning, Fole, Interior Estojo)
    def_rows = conn.execute("SELECT * FROM default_assets WHERE product_type = ?", (product_type,)).fetchall()
    defaults_by_code = {r["slot_code"]: dict(r) for r in def_rows}

    # Regras inteligentes configuráveis por produto
    rule_row = conn.execute("SELECT * FROM product_rules WHERE product_type = ?", (product_type,)).fetchone()
    auto_cross_slots = [x.upper() for x in json.loads(rule_row["auto_cross_slots_json"])] if rule_row else []
    auto_disable_mats = [x.upper() for x in json.loads(rule_row["auto_disable_materials_json"])] if rule_row else []
    color_item_rep = (rule_row["color_item_replacement"] if rule_row else "") or PRODUCT_TYPES[product_type]["name"].upper()
    scale_factor = float(rule_row["scale_factor"]) if rule_row else 1.0

    # Biblioteca de fotos padrão de materiais
    mat_lib_rows = conn.execute("SELECT * FROM material_library").fetchall()
    mat_lib = [dict(r) for r in mat_lib_rows]

    mother = json.loads(fam["mother_data_json"])
    _repair_missing_source_files(mother, fam.get("mother_file_path") if isinstance(fam, dict) else fam["mother_file_path"])
    tpl = PRODUCT_TYPES[product_type]

    header = copy.deepcopy(mother.get("header", {}))
    header["reference"] = next_ref
    header["item"] = tpl["name"]
    header["size"] = tpl["default_size"]
    header["date"] = datetime.now().strftime("%d/%m/%Y")

    mother_p1 = {s["code"]: s for s in mother.get("page1_slots", [])}
    derived_p1 = []
    for tpl_slot in tpl["page1_slots"]:
        code = tpl_slot["code"]
        if code in defaults_by_code:
            da = defaults_by_code[code]
            derived_p1.append(
                {
                    "code": code,
                    "title": da.get("title") or tpl_slot.get("default_title", ""),
                    "active": True,
                    "dimensions": da.get("dimensions") or "",
                    "image": da.get("image_path") or "",
                    "source_file": da.get("source_file_path") or "",
                    "source_page": 0,
                    "source_clip": None,
                    "colspan": tpl_slot.get("colspan", 1),
                }
            )
        elif tpl_slot.get("inherit") and code in mother_p1:
            m_slot = copy.deepcopy(mother_p1[code])
            m_slot["colspan"] = tpl_slot.get("colspan", 1)
            # Regra inteligente: marca com X automaticamente se estiver na lista de incompatíveis do produto
            t_up = (m_slot.get("title") or "").upper()
            if any(bad in t_up for bad in auto_cross_slots):
                m_slot["active"] = False
            derived_p1.append(m_slot)
        else:
            default_img = ""
            if product_type == "lunchbag" and code == "05":
                tw = ASSETS_DIR / "thermal_linning" / "thermal_white.jpg"
                if tw.exists():
                    default_img = str(tw)
            elif product_type == "lunchbag" and code == "06":
                fole_p = ASSETS_DIR / "fole" / "fole_default.png"
                if fole_p.exists():
                    default_img = str(fole_p)
            is_active_default = bool(tpl_slot.get("default_title")) and not bool(tpl_slot.get("optional"))
            derived_p1.append(
                {
                    "code": code,
                    "title": tpl_slot.get("default_title", ""),
                    "active": is_active_default,
                    "dimensions": "",
                    "image": default_img,
                    "source_file": "",
                    "colspan": tpl_slot.get("colspan", 1),
                }
            )

    start_num = int(tpl.get("app_start_number", 8))
    mother_apps = copy.deepcopy(mother.get("applications", []))
    derived_apps = []
    for idx in range(10):
        code = f"{start_num + idx:02d}"
        if idx < len(mother_apps):
            a = mother_apps[idx]
            a["code"] = code
            t_up = (a.get("title") or "").upper()
            if any(bad in t_up for bad in auto_cross_slots):
                a["active"] = False
            elif a.get("active") and a.get("dimensions") and scale_factor < 0.99:
                a["dimensions"] = _scale_dimension_str(a["dimensions"], scale_factor)
            derived_apps.append(a)
        else:
            derived_apps.append({"code": code, "title": "", "active": False, "dimensions": "", "image": "", "source_file": ""})

    # Materiais: aplica auto-desativação por regra + preenche fotos faltantes via Biblioteca de Materiais!
    derived_materials = copy.deepcopy(mother.get("materials", []))
    for m in derived_materials:
        m_up = (m.get("name") or "").upper()
        if any(bad in m_up for bad in auto_disable_mats):
            m["active"] = False
        if not m.get("images"):
            for lib_item in mat_lib:
                l_name = lib_item["material_name"].upper()
                l_kws = [k.strip().upper() for k in (lib_item.get("keywords") or "").split(",") if k.strip()]
                if l_name in m_up or m_up in l_name or any(k in m_up for k in l_kws):
                    if Path(lib_item["image_path"]).exists():
                        m["images"] = [lib_item["image_path"]]
                        break

    # Cores: troca automaticamente "BACKPACK" pelo nome do produto + colore o vetor por camada!
    derived_colors = copy.deepcopy(mother.get("colors", {"colorways": []}))
    first_colored_preview = shape_preview
    first_colored_vector = shape_vector
    for c_idx, cw in enumerate(derived_colors.get("colorways", [])):
        if cw.get("active") and cw.get("rows"):
            for row in cw["rows"]:
                if row.get("description") and color_item_rep and product_type != "backpack":
                    row["description"] = re.sub(r"\bBACKPACK\b", color_item_rep, row["description"], flags=re.IGNORECASE)
            palette = [r.get("hex") for r in cw["rows"] if r.get("hex")]
            colored = generate_colored_shape(shape_vector, shape_preview, palette, color_rows=cw["rows"])
            cw["preview_image"] = colored.get("preview_path") or shape_preview
            cw["custom_image"] = False
            if c_idx == 0:
                first_colored_preview = colored.get("preview_path") or shape_preview
                first_colored_vector = colored.get("vector_path") or shape_vector
        else:
            cw["preview_image"] = shape_preview or ""
            cw["custom_image"] = False

    # Setas: usa primeiro âncoras salvas no Shape (se existirem!); senão usa heurística semântica por produto
    if saved_anchors.get("page1_callouts") or saved_anchors.get("page2_callouts"):
        p1_callouts = copy.deepcopy(saved_anchors.get("page1_callouts", []))
        p2_callouts = copy.deepcopy(saved_anchors.get("page2_callouts", []))
    else:
        is_2view = len(tpl.get("views", [])) == 2
        if is_2view:
            anchor_rules = [
                (["METAL PLATE", "LOGO", "RUBBER_PLATE", "PLATE"], (0.10, 0.22, 0.26, 0.44)),
                (["PULLER"],                                       (0.06, 0.34, 0.16, 0.42)),
                (["ZIPPER"],                                       (0.46, 0.56, 0.34, 0.48)),
                (["FABRIC TAG", "INNER"],                          (0.47, 0.72, 0.41, 0.62)),
                (["RUBBER TAG", "PLASTISOL", "PATCH", "SILK"],     (0.46, 0.76, 0.27, 0.60)),
                (["MATELASSE 01"],                                 (0.08, 0.84, 0.19, 0.68)),
                (["MATELASSE"],                                    (0.42, 0.86, 0.32, 0.72)),
                (["LUGGAGE STRAP", "BACK PADDED", "ANTI THEF"],    (0.92, 0.24, 0.76, 0.54)),
                (["RIVET", "EYELET", "HALF RING", "BUCKLE"],       (0.46, 0.26, 0.36, 0.44)),
                (["STRAP", "HANDLE", "ROPE"],                      (0.90, 0.76, 0.82, 0.44)),
                (["MESH", "POCKET"],                               (0.06, 0.64, 0.14, 0.58)),
            ]
            mat_positions = [(0.05, 0.86, 0.14, 0.68), (0.54, 0.18, 0.64, 0.46), (0.54, 0.84, 0.64, 0.68)]
            fallback_p1 = [(0.08, 0.20, 0.20, 0.40), (0.45, 0.22, 0.34, 0.44), (0.46, 0.78, 0.36, 0.64), (0.08, 0.76, 0.18, 0.60)]
            fallback_p2 = [(0.10, 0.20, 0.24, 0.44), (0.46, 0.26, 0.35, 0.46), (0.46, 0.78, 0.30, 0.62), (0.09, 0.84, 0.19, 0.68), (0.91, 0.24, 0.76, 0.54)]
        else:
            anchor_rules = [
                (["METAL PLATE", "LOGO", "RUBBER_PLATE", "PLATE"], (0.06, 0.22, 0.17, 0.42)),
                (["PULLER"],                                       (0.04, 0.44, 0.11, 0.46)),
                (["ZIPPER"],                                       (0.32, 0.24, 0.21, 0.40)),
                (["FABRIC TAG", "INNER"],                          (0.34, 0.74, 0.25, 0.64)),
                (["RUBBER TAG", "PLASTISOL", "PATCH", "SILK"],     (0.34, 0.56, 0.19, 0.58)),
                (["MATELASSE 01"],                                 (0.05, 0.84, 0.13, 0.68)),
                (["MATELASSE"],                                    (0.32, 0.86, 0.21, 0.72)),
                (["LUGGAGE STRAP", "BACK PADDED", "ANTI THEF"],    (0.94, 0.34, 0.84, 0.52)),
                (["RIVET", "EYELET", "HALF RING", "BUCKLE"],       (0.32, 0.34, 0.24, 0.44)),
                (["MESH", "POCKET"],                               (0.58, 0.78, 0.50, 0.68)),
                (["STRAP", "HANDLE"],                              (0.58, 0.22, 0.52, 0.40)),
            ]
            mat_positions = [(0.45, 0.14, 0.48, 0.34), (0.58, 0.84, 0.50, 0.70), (0.68, 0.14, 0.76, 0.32)]
            fallback_p1 = [(0.05, 0.24, 0.15, 0.42), (0.33, 0.24, 0.22, 0.44), (0.33, 0.74, 0.24, 0.64), (0.05, 0.64, 0.12, 0.58)]
            fallback_p2 = [(0.06, 0.22, 0.17, 0.44), (0.33, 0.24, 0.22, 0.46), (0.34, 0.76, 0.20, 0.64), (0.58, 0.78, 0.50, 0.68), (0.93, 0.32, 0.84, 0.52)]

        def _pick_anchor(title: str, fb_list: List[tuple], fb_idx: int) -> tuple:
            t_up = (title or "").upper()
            for keywords, coords in anchor_rules:
                if any(k in t_up for k in keywords):
                    return coords
            return fb_list[fb_idx % len(fb_list)]

        p1_callouts = []
        active_mats = [m for m in derived_materials if m.get("active", True)]
        for m_i, _ in enumerate(active_mats[:3]):
            letter = chr(ord("A") + m_i)
            x, y, tx, ty = mat_positions[m_i % len(mat_positions)]
            p1_callouts.append({"label": letter, "kind": "material", "ref_code": letter, "x": x, "y": y, "tx": tx, "ty": ty})

        fb_i = 0
        for s in derived_p1:
            if not s.get("active"):
                continue
            x, y, tx, ty = _pick_anchor(s.get("title", ""), fallback_p1, fb_i)
            p1_callouts.append({"label": s["code"], "kind": "detail", "ref_code": s["code"], "x": x, "y": y, "tx": tx, "ty": ty})
            fb_i += 1

        p2_callouts = []
        fb_j = 0
        for a in derived_apps:
            if not a.get("active") or fb_j >= 6:
                continue
            x, y, tx, ty = _pick_anchor(a.get("title", ""), fallback_p2, fb_j)
            p2_callouts.append({"label": a["code"], "kind": "app", "ref_code": a["code"], "x": x, "y": y, "tx": tx, "ty": ty})
            fb_j += 1

    return {
        "family_id": fam["id"],
        "base_ref": fam["base_ref"],
        "sequence_num": next_seq,
        "product_type": product_type,
        "shape_id": shape_id,
        "header_layout": mother.get("header_layout", "4col"),
        "header": header,
        "clio_logo": mother.get("clio_logo", ""),
        "technical_drawing_image": shape_preview,
        "shape_vector_path": shape_vector,
        "color_distribution_image": first_colored_preview,
        "color_distribution_vector": first_colored_vector,
        "color_distribution_custom": False,
        "page1_callouts": p1_callouts,
        "page2_callouts": p2_callouts,
        "page1_slots": derived_p1,
        "similar_sample_image": "",
        "page1_observation": "",
        "materials": derived_materials,
        "applications": derived_apps,
        "page2_observation_text": mother.get("page2_observation_text", ""),
        "page2_observation_image": mother.get("page2_observation_image", ""),
        "colors": derived_colors,
    }


@app.post("/api/families/{family_id}/prepare-derived")
def prepare_derived_sheet(family_id: int, payload: PrepareDerivedPayload):
    if payload.product_type not in PRODUCT_TYPES:
        raise HTTPException(status_code=400, detail="Tipo de produto inválido.")

    conn = get_conn()
    fam = conn.execute("SELECT * FROM families WHERE id = ?", (family_id,)).fetchone()
    if not fam:
        conn.close()
        raise HTTPException(status_code=404, detail="Família não encontrada.")

    max_seq_row = conn.execute(
        "SELECT COALESCE(MAX(sequence_num), 1) AS m FROM sheets WHERE family_id = ?", (family_id,)
    ).fetchone()
    next_seq = int(max_seq_row["m"]) + 1
    derived_sheet = _build_derived_sheet(dict(fam), payload.product_type, payload.shape_id, next_seq, conn)
    conn.close()
    return {"sheet": _serialize_sheet_for_client(derived_sheet)}


class BatchItemPayload(BaseModel):
    product_type: str
    shape_id: Optional[int] = None


class PrepareBatchPayload(BaseModel):
    items: List[BatchItemPayload]


@app.post("/api/families/{family_id}/prepare-batch")
def prepare_batch_sheets(
    family_id: int,
    payload: PrepareBatchPayload,
    user: Optional[Dict[str, Any]] = Depends(get_current_user),
):
    """Cria uma fila de múltiplos desmembramentos (rascunhos) para a família de uma só vez!"""
    if not payload.items:
        raise HTTPException(status_code=400, detail="Selecione ao menos um produto para o lote.")

    conn = get_conn()
    fam = conn.execute("SELECT * FROM families WHERE id = ?", (family_id,)).fetchone()
    if not fam:
        conn.close()
        raise HTTPException(status_code=404, detail="Família não encontrada.")
    fam_dict = dict(fam)

    max_seq_row = conn.execute(
        "SELECT COALESCE(MAX(sequence_num), 1) AS m FROM sheets WHERE family_id = ?", (family_id,)
    ).fetchone()
    next_seq = int(max_seq_row["m"]) + 1
    now = datetime.now().isoformat()

    created_queue = []
    first_sheet_serialized = None

    for item in payload.items:
        if item.product_type not in PRODUCT_TYPES:
            continue
        sid = item.shape_id
        if not sid:
            srow = conn.execute(
                "SELECT id FROM shapes WHERE product_type = ? ORDER BY is_builtin ASC, id DESC LIMIT 1",
                (item.product_type,),
            ).fetchone()
            sid = srow["id"] if srow else None

        derived = _build_derived_sheet(fam_dict, item.product_type, sid, next_seq, conn)
        ref = derived["header"]["reference"]
        cur = conn.execute(
            """
            INSERT INTO sheets (
                family_id, reference, sequence_num, product_type, item_name, size, shape_id,
                data_json, status, created_by, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?)
            """,
            (
                family_id,
                ref,
                next_seq,
                item.product_type,
                derived["header"]["item"],
                derived["header"]["size"],
                sid,
                json.dumps(derived, ensure_ascii=False),
                user["username"] if user else "guest",
                now,
                now,
            ),
        )
        sheet_id = cur.lastrowid
        created_queue.append(
            {
                "id": sheet_id,
                "reference": ref,
                "product_type": item.product_type,
                "item_name": derived["header"]["item"],
                "status": "draft",
            }
        )
        if first_sheet_serialized is None:
            first_sheet_serialized = _serialize_sheet_for_client(derived)
        next_seq += 1

    conn.execute("UPDATE families SET updated_at=? WHERE id=?", (now, family_id))
    conn.commit()
    conn.close()

    return {"queue": created_queue, "first_sheet": first_sheet_serialized}


# =============================================================================
# UPLOAD AUXILIARY IMAGE
# =============================================================================
@app.post("/api/upload-image")
async def upload_aux_image(file: UploadFile = File(...)):
    ext = Path(file.filename or "img.png").suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".pdf", ".ai", ".svg"):
        raise HTTPException(status_code=400, detail="Formato de imagem não suportado.")
    uid = uuid.uuid4().hex[:10]
    raw_path = UPLOADS_DIR / f"asset_{uid}{ext}"
    await _save_upload_file(file, raw_path)

    info = inspect_file_asset(raw_path, UPLOADS_DIR / f"asset_{uid}.png")
    is_vector = ext in (".pdf", ".ai", ".svg")
    return {
        "url": _to_storage_url(info["preview_path"]),
        "vector_url": _to_storage_url(str(raw_path)) if is_vector else "",
        "source_clip": info.get("source_clip") if is_vector else None,
        "dimensions": info["dimensions"],
    }


# =============================================================================
# VALIDATION, PREVIEW, GLOSSARY, VERSIONING & GENERATION (SINGLE + BATCH)
# =============================================================================
class SheetPayload(BaseModel):
    sheet: Dict[str, Any]
    ignore_warnings: bool = False


@app.post("/api/sheets/validate")
def api_validate_sheet(payload: SheetPayload):
    internal = _deserialize_sheet_from_client(payload.sheet)
    warnings = validate_sheet(internal)
    return {"warnings": warnings, "has_warnings": len(warnings) > 0}


@app.post("/api/glossary/translate-sheet")
def api_translate_sheet_glossary(payload: SheetPayload):
    """Detecta termos em português e padroniza para inglês técnico Clio (envio China)."""
    res = translate_sheet_pt_to_en(payload.sheet)
    return res


@app.post("/api/sheets/preview")
def api_preview_sheet(payload: SheetPayload):
    """Gera um PDF temporário de pré-visualização ao vivo (sem salvar no banco nem enviar ao Drive)."""
    internal = _deserialize_sheet_from_client(payload.sheet)
    prev_dir = UPLOADS_DIR / "previews"
    prev_dir.mkdir(parents=True, exist_ok=True)
    # Limpa previews antigos mantendo apenas os 20 mais recentes
    existing_prevs = sorted(prev_dir.glob("preview_*.pdf"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old_p in existing_prevs[20:]:
        old_p.unlink(missing_ok=True)

    tmp_pdf = prev_dir / f"preview_{uuid.uuid4().hex[:10]}.pdf"
    fam_id = internal.get("family_id")
    if fam_id:
        conn = get_conn()
        fam_row = conn.execute("SELECT mother_file_path FROM families WHERE id = ?", (fam_id,)).fetchone()
        conn.close()
        if fam_row:
            _repair_missing_source_files(internal, fam_row["mother_file_path"])
    generate_clio_pdf(internal, tmp_pdf, out_ai_path=None, out_svg_path=None)
    return {"pdf_url": _to_storage_url(str(tmp_pdf))}


def _compute_sheet_diff(old_data: Dict[str, Any], new_data: Dict[str, Any]) -> str:
    """Resume automaticamente o que mudou entre a revisão anterior e a nova (para histórico ENVIO 01/02)."""
    notes: List[str] = []
    oh = old_data.get("header") or {}
    nh = new_data.get("header") or {}
    h_changed = [k for k in ("item", "size", "series", "collection", "designer", "responsible") if (oh.get(k) or "") != (nh.get(k) or "")]
    if h_changed:
        notes.append(f"Cabeçalho ({', '.join(h_changed)})")

    if (old_data.get("shape_id") != new_data.get("shape_id")) or (old_data.get("technical_drawing_image") != new_data.get("technical_drawing_image")):
        notes.append("Desenho técnico / Shape")

    if old_data.get("page1_callouts") != new_data.get("page1_callouts") or old_data.get("page2_callouts") != new_data.get("page2_callouts"):
        notes.append("Posição de setas")

    old_slots = {s.get("code"): s for s in (old_data.get("page1_slots") or []) + (old_data.get("applications") or [])}
    new_slots = {s.get("code"): s for s in (new_data.get("page1_slots") or []) + (new_data.get("applications") or [])}
    slot_changed = []
    for code, ns in new_slots.items():
        os_ = old_slots.get(code) or {}
        if (os_.get("active") != ns.get("active")) or (os_.get("title") != ns.get("title")) or (os_.get("dimensions") != ns.get("dimensions")) or (os_.get("image") != ns.get("image")):
            slot_changed.append(code)
    if slot_changed:
        notes.append(f"Quadros ({', '.join(slot_changed[:5])}{'…' if len(slot_changed) > 5 else ''})")

    if (old_data.get("colors") or {}) != (new_data.get("colors") or {}):
        notes.append("Cores / Pantones")

    old_mats = [(m.get("name"), m.get("active", True), len(m.get("images") or [])) for m in (old_data.get("materials") or [])]
    new_mats = [(m.get("name"), m.get("active", True), len(m.get("images") or [])) for m in (new_data.get("materials") or [])]
    if old_mats != new_mats:
        notes.append("Materiais")

    return "; ".join(notes) if notes else "Regeração sem alterações estruturais"


def _finalize_and_save_sheet(
    conn,
    fam: Dict[str, Any],
    internal: Dict[str, Any],
    username: str,
    background_tasks: Optional[BackgroundTasks] = None,
    forced_change_summary: Optional[str] = None,
) -> Dict[str, Any]:
    """Gera PDF + .AI, versiona automaticamente (ENVIO 01, ENVIO 02...), atualiza Modification Date e sincroniza Drive."""
    family_id = fam["id"]
    header = internal.setdefault("header", {})
    ref = (header.get("reference") or f"{fam['base_ref']}.2").strip()
    safe_base = re.sub(r"[^a-zA-Z0-9_-]+", "_", fam["base_ref"])
    safe_ref = re.sub(r"[^a-zA-Z0-9._-]+", "_", ref)

    family_dir = Path(fam["folder_path"])
    sheet_dir = family_dir / safe_ref
    sheet_dir.mkdir(parents=True, exist_ok=True)

    now = datetime.now().isoformat()
    today_br = datetime.now().strftime("%d/%m/%Y")
    seq_num = int(internal.get("sequence_num") or 2)
    m_seq = re.search(r"\.(\d+)$", ref)
    if m_seq:
        seq_num = int(m_seq.group(1))

    existing = conn.execute("SELECT * FROM sheets WHERE reference = ?", (ref,)).fetchone()
    if existing and existing["status"] == "generated":
        old_data = json.loads(existing["data_json"])
        version_num = int(existing["version_num"] or 1) + 1
        change_summary = forced_change_summary or _compute_sheet_diff(old_data, internal)
        # Atualiza Modification Date automaticamente em revisões (v2+) se o usuário não preencheu manualmente outra data
        old_mod = (old_data.get("header") or {}).get("modification_date") or ""
        if not header.get("modification_date") or header.get("modification_date") == old_mod:
            header["modification_date"] = today_br
    else:
        version_num = 1
        change_summary = forced_change_summary or "Versão inicial gerada"

    envio_label = f"ENVIO {version_num:02d}"

    # Garante que todos os source_file vetoriais da ficha mãe estejam resolvidos antes de gerar
    _repair_missing_source_files(internal, fam.get("mother_file_path"))

    pdf_path = sheet_dir / f"{safe_ref}.pdf"
    ai_path = sheet_dir / f"{safe_ref}.ai"
    svg_path = sheet_dir / f"{safe_ref}.svg"
    generate_clio_pdf(internal, pdf_path, ai_path, svg_path)

    # Arquiva cópia imutável desta versão (ENVIO 01, ENVIO 02...)
    ver_dir = sheet_dir / "versions" / f"v{version_num}"
    ver_dir.mkdir(parents=True, exist_ok=True)
    ver_pdf = ver_dir / f"{safe_ref}_v{version_num}.pdf"
    ver_ai = ver_dir / f"{safe_ref}_v{version_num}.ai"
    ver_svg = ver_dir / f"{safe_ref}_v{version_num}.svg"
    shutil.copy2(pdf_path, ver_pdf)
    shutil.copy2(ai_path, ver_ai)
    if svg_path.exists():
        shutil.copy2(svg_path, ver_svg)

    if existing:
        sheet_id = existing["id"]
        conn.execute(
            """
            UPDATE sheets
            SET product_type=?, item_name=?, size=?, shape_id=?, data_json=?,
                pdf_path=?, ai_path=?, status='generated', version_num=?, updated_at=?
            WHERE id=?
            """,
            (
                internal.get("product_type", "lunchbag"),
                header.get("item", ""),
                header.get("size", ""),
                internal.get("shape_id"),
                json.dumps(internal, ensure_ascii=False),
                str(pdf_path),
                str(ai_path),
                version_num,
                now,
                sheet_id,
            ),
        )
    else:
        cur = conn.execute(
            """
            INSERT INTO sheets (
                family_id, reference, sequence_num, product_type, item_name, size, shape_id,
                data_json, pdf_path, ai_path, status, version_num, created_by, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'generated', ?, ?, ?, ?)
            """,
            (
                family_id,
                ref,
                seq_num,
                internal.get("product_type", "lunchbag"),
                header.get("item", ""),
                header.get("size", ""),
                internal.get("shape_id"),
                json.dumps(internal, ensure_ascii=False),
                str(pdf_path),
                str(ai_path),
                version_num,
                username,
                now,
                now,
            ),
        )
        sheet_id = cur.lastrowid

    conn.execute(
        """
        INSERT INTO sheet_versions (
            sheet_id, version_num, envio_label, data_json, pdf_path, ai_path, change_summary, created_by, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            sheet_id,
            version_num,
            envio_label,
            json.dumps(internal, ensure_ascii=False),
            str(ver_pdf),
            str(ver_ai),
            change_summary,
            username,
            now,
        ),
    )

    conn.execute("UPDATE families SET updated_at=? WHERE id=?", (now, family_id))
    drive_pdf = _schedule_drive_sync(background_tasks, [pdf_path, ai_path, svg_path], safe_base, safe_ref)
    gc.collect()

    return {
        "blocked_by_warnings": False,
        "sheet_id": sheet_id,
        "reference": ref,
        "item_name": header.get("item", ""),
        "version_num": version_num,
        "envio_label": envio_label,
        "change_summary": change_summary,
        "modification_date": header.get("modification_date", ""),
        "pdf_url": _to_storage_url(str(pdf_path)),
        "download_pdf": f"/api/download/sheet/{sheet_id}/pdf",
        "download_ai": f"/api/download/sheet/{sheet_id}/ai",
        "download_svg": f"/api/download/sheet/{sheet_id}/svg",
        "download_files_zip": f"/api/download/family/{family_id}/files-zip",
        "download_zip": f"/api/download/family/{family_id}/zip",
        "drive_sync": drive_pdf,
    }


@app.post("/api/families/{family_id}/generate-sheet")
def generate_sheet_endpoint(
    family_id: int,
    payload: SheetPayload,
    background_tasks: BackgroundTasks,
    user: Optional[Dict[str, Any]] = Depends(get_current_user),
):
    internal = _deserialize_sheet_from_client(payload.sheet)

    if not payload.ignore_warnings:
        warnings = validate_sheet(internal)
        if warnings:
            return JSONResponse(
                status_code=200,
                content={"blocked_by_warnings": True, "warnings": warnings},
            )

    conn = get_conn()
    fam = conn.execute("SELECT * FROM families WHERE id = ?", (family_id,)).fetchone()
    if not fam:
        conn.close()
        raise HTTPException(status_code=404, detail="Família não encontrada.")

    res = _finalize_and_save_sheet(
        conn, dict(fam), internal, user["username"] if user else "guest", background_tasks=background_tasks
    )
    conn.commit()
    conn.close()
    return res


class GenerateBatchPayload(BaseModel):
    sheet_ids: List[int]
    ignore_warnings: bool = False


@app.post("/api/families/{family_id}/generate-batch")
def generate_batch_endpoint(
    family_id: int,
    payload: GenerateBatchPayload,
    background_tasks: BackgroundTasks,
    user: Optional[Dict[str, Any]] = Depends(get_current_user),
):
    """Gera todas as fichas da fila do lote de uma única vez (.AI + .PDF + versionamento + ZIP)."""
    if not payload.sheet_ids:
        raise HTTPException(status_code=400, detail="Nenhuma ficha na fila para gerar.")

    conn = get_conn()
    fam = conn.execute("SELECT * FROM families WHERE id = ?", (family_id,)).fetchone()
    if not fam:
        conn.close()
        raise HTTPException(status_code=404, detail="Família não encontrada.")
    fam_dict = dict(fam)

    rows = []
    for sid in payload.sheet_ids:
        r = conn.execute("SELECT * FROM sheets WHERE id = ? AND family_id = ?", (sid, family_id)).fetchone()
        if r:
            rows.append(dict(r))

    if not rows:
        conn.close()
        raise HTTPException(status_code=404, detail="Nenhuma ficha válida encontrada para o lote.")

    # Primeiro valida todas se ignore_warnings=False
    if not payload.ignore_warnings:
        batch_warnings = []
        for r in rows:
            s_data = json.loads(r["data_json"])
            ws = validate_sheet(s_data)
            if ws:
                batch_warnings.append(
                    {
                        "sheet_id": r["id"],
                        "reference": r["reference"],
                        "item_name": r["item_name"],
                        "warnings": ws,
                    }
                )
        if batch_warnings:
            conn.close()
            return JSONResponse(
                status_code=200,
                content={"blocked_by_warnings": True, "batch_warnings": batch_warnings},
            )

    username = user["username"] if user else "guest"
    results = []
    for r in rows:
        s_data = json.loads(r["data_json"])
        res = _finalize_and_save_sheet(conn, fam_dict, s_data, username, background_tasks=background_tasks)
        results.append(res)
        gc.collect()

    conn.commit()
    conn.close()
    return {
        "blocked_by_warnings": False,
        "generated_count": len(results),
        "results": results,
        "download_zip": f"/api/download/family/{family_id}/zip",
        "download_files_zip": f"/api/download/family/{family_id}/files-zip",
    }


@app.get("/api/sheets/{sheet_id}")
def get_sheet(sheet_id: int):
    conn = get_conn()
    row = conn.execute("SELECT * FROM sheets WHERE id = ?", (sheet_id,)).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Ficha não encontrada.")
    data = json.loads(row["data_json"])
    return {
        "id": row["id"],
        "family_id": row["family_id"],
        "reference": row["reference"],
        "status": row["status"],
        "version_num": row["version_num"] or 1,
        "sheet": _serialize_sheet_for_client(data),
    }


@app.put("/api/sheets/{sheet_id}/draft")
def save_sheet_draft(sheet_id: int, payload: SheetPayload):
    """Salva rascunho atual da ficha no banco (ao alternar itens na fila de lote ou antes de gerar o lote)."""
    internal = _deserialize_sheet_from_client(payload.sheet)
    header = internal.get("header") or {}
    now = datetime.now().isoformat()
    conn = get_conn()
    row = conn.execute("SELECT id FROM sheets WHERE id = ?", (sheet_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Ficha não encontrada.")
    conn.execute(
        "UPDATE sheets SET item_name=?, size=?, shape_id=?, data_json=?, updated_at=? WHERE id=?",
        (
            header.get("item", ""),
            header.get("size", ""),
            internal.get("shape_id"),
            json.dumps(internal, ensure_ascii=False),
            now,
            sheet_id,
        ),
    )
    conn.commit()
    conn.close()
    return {"ok": True}


@app.get("/api/sheets/{sheet_id}/versions")
def list_sheet_versions(sheet_id: int):
    conn = get_conn()
    sheet = conn.execute("SELECT id, reference, item_name, version_num FROM sheets WHERE id = ?", (sheet_id,)).fetchone()
    if not sheet:
        conn.close()
        raise HTTPException(status_code=404, detail="Ficha não encontrada.")
    rows = conn.execute(
        """
        SELECT id, sheet_id, version_num, envio_label, pdf_path, ai_path, change_summary, created_by, created_at
        FROM sheet_versions
        WHERE sheet_id = ?
        ORDER BY version_num DESC
        """,
        (sheet_id,),
    ).fetchall()
    conn.close()
    versions = []
    for r in rows:
        d = dict(r)
        d["download_pdf"] = f"/api/download/version/{r['id']}/pdf"
        d["download_ai"] = f"/api/download/version/{r['id']}/ai"
        d["download_svg"] = f"/api/download/version/{r['id']}/svg"
        versions.append(d)
    return {
        "sheet": dict(sheet),
        "versions": versions,
    }


@app.post("/api/sheets/{sheet_id}/versions/{version_id}/restore")
def restore_sheet_version(sheet_id: int, version_id: int):
    conn = get_conn()
    ver = conn.execute(
        "SELECT * FROM sheet_versions WHERE id = ? AND sheet_id = ?", (version_id, sheet_id)
    ).fetchone()
    if not ver:
        conn.close()
        raise HTTPException(status_code=404, detail="Versão não encontrada.")
    data = json.loads(ver["data_json"])
    conn.close()
    return {
        "ok": True,
        "envio_label": ver["envio_label"],
        "version_num": ver["version_num"],
        "sheet": _serialize_sheet_for_client(data),
    }


@app.get("/api/download/version/{version_id}/{fmt}")
def download_version_file(version_id: int, fmt: str):
    conn = get_conn()
    ver = conn.execute("SELECT * FROM sheet_versions WHERE id = ?", (version_id,)).fetchone()
    if not ver:
        conn.close()
        raise HTTPException(status_code=404, detail="Versão não encontrada.")
    sheet_row = conn.execute("SELECT family_id FROM sheets WHERE id = ?", (ver["sheet_id"],)).fetchone()
    fam_row = (
        conn.execute("SELECT mother_file_path FROM families WHERE id = ?", (sheet_row["family_id"],)).fetchone()
        if sheet_row
        else None
    )
    conn.close()
    if fmt == "pdf":
        p = Path(ver["pdf_path"] or "")
        media = "application/pdf"
    elif fmt == "ai":
        p = Path(ver["ai_path"] or ver["pdf_path"] or "")
        media = "application/illustrator"
    elif fmt == "svg":
        base_p = Path(ver["ai_path"] or ver["pdf_path"] or "")
        p = base_p.with_suffix(".svg") if base_p.name else Path("")
        if base_p.name and not p.exists() and ver["data_json"]:
            data = json.loads(ver["data_json"])
            _repair_missing_source_files(data, fam_row["mother_file_path"] if fam_row else None)
            generate_clio_pdf(data, base_p.with_suffix(".pdf"), base_p.with_suffix(".ai"), p)
        media = "image/svg+xml"
    else:
        raise HTTPException(status_code=400, detail="Formato inválido.")
    if not p.exists():
        raise HTTPException(status_code=404, detail="Arquivo desta versão não encontrado.")
    return FileResponse(path=str(p), filename=p.name, media_type=media)


# =============================================================================
# DOWNLOADS (PDF, .AI, .SVG EDITÁVEL, PASTA FILES .ZIP, PASTA FAMÍLIA .ZIP)
# =============================================================================
@app.get("/api/download/sheet/{sheet_id}/{fmt}")
def download_sheet_file(sheet_id: int, fmt: str):
    conn = get_conn()
    row = conn.execute("SELECT * FROM sheets WHERE id = ?", (sheet_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Ficha não encontrada.")
    fam_row = conn.execute("SELECT mother_file_path FROM families WHERE id = ?", (row["family_id"],)).fetchone()
    conn.close()

    base_p = Path(row["ai_path"] or row["pdf_path"] or "")
    # Auto-upgrade transparente: fichas geradas antes do motor vetorial plano (.svg ainda ausente)
    # são regeneradas 1 única vez com 100% vetores diretos, sem Form XObjects nem Clipping Masks!
    if (
        fmt in ("pdf", "ai", "svg")
        and row["status"] != "mother"
        and base_p.name
        and row["data_json"]
        and not base_p.with_suffix(".svg").exists()
    ):
        try:
            data = json.loads(row["data_json"])
            _repair_missing_source_files(data, fam_row["mother_file_path"] if fam_row else None)
            generate_clio_pdf(data, base_p.with_suffix(".pdf"), base_p.with_suffix(".ai"), base_p.with_suffix(".svg"))
        except Exception:
            pass

    if fmt == "pdf":
        p = Path(row["pdf_path"] or "")
        media = "application/pdf"
    elif fmt == "ai":
        p = Path(row["ai_path"] or row["pdf_path"] or "")
        media = "application/illustrator"
    elif fmt == "svg":
        p = base_p.with_suffix(".svg") if base_p.name else Path("")
        media = "image/svg+xml"
    else:
        raise HTTPException(status_code=400, detail="Formato inválido.")

    if not p.exists():
        raise HTTPException(status_code=404, detail="Arquivo ainda não gerado.")
    return FileResponse(path=str(p), filename=p.name, media_type=media)


@app.get("/api/download/family/{family_id}/files-zip")
def download_family_files_zip(family_id: int, background_tasks: BackgroundTasks):
    conn = get_conn()
    fam = conn.execute("SELECT * FROM families WHERE id = ?", (family_id,)).fetchone()
    conn.close()
    if not fam:
        raise HTTPException(status_code=404, detail="Família não encontrada.")

    files_dir = Path(fam["folder_path"]) / "files"
    if not files_dir.exists():
        raise HTTPException(status_code=404, detail="Pasta files ainda não criada.")

    tmp_zips = UPLOADS_DIR / "tmp_zips"
    tmp_zips.mkdir(parents=True, exist_ok=True)
    safe_base = _safe_filename_part(fam["base_ref"]) or f"fam_{family_id}"
    zip_path = tmp_zips / f"{safe_base}_files_{uuid.uuid4().hex[:8]}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for file_p in files_dir.rglob("*"):
            if file_p.is_file():
                arcname = Path(f"{fam['base_ref']}_files") / file_p.relative_to(files_dir)
                zf.write(file_p, arcname=str(arcname))

    background_tasks.add_task(_safe_unlink, zip_path)
    return FileResponse(path=str(zip_path), filename=f"{fam['base_ref']}_files.zip", media_type="application/zip")


@app.get("/api/download/family/{family_id}/zip")
def download_family_zip(family_id: int, background_tasks: BackgroundTasks):
    conn = get_conn()
    fam = conn.execute("SELECT * FROM families WHERE id = ?", (family_id,)).fetchone()
    conn.close()
    if not fam:
        raise HTTPException(status_code=404, detail="Família não encontrada.")

    family_dir = Path(fam["folder_path"])
    if not family_dir.exists():
        raise HTTPException(status_code=404, detail="Pasta da família não encontrada.")

    tmp_zips = UPLOADS_DIR / "tmp_zips"
    tmp_zips.mkdir(parents=True, exist_ok=True)
    safe_base = _safe_filename_part(fam["base_ref"]) or f"fam_{family_id}"
    zip_path = tmp_zips / f"{safe_base}_familia_{uuid.uuid4().hex[:8]}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for file_p in family_dir.rglob("*"):
            if file_p.is_file():
                arcname = Path(fam["base_ref"]) / file_p.relative_to(family_dir)
                zf.write(file_p, arcname=str(arcname))

    background_tasks.add_task(_safe_unlink, zip_path)
    return FileResponse(path=str(zip_path), filename=f"{fam['base_ref']}.zip", media_type="application/zip")


# =============================================================================
# DEFAULT ASSETS POR PRODUTO, VÍNCULO MANUAL DE FILES, COLORIZE & EXCLUSÃO
# =============================================================================
@app.get("/api/default-assets")
def list_default_assets(product_type: Optional[str] = None):
    conn = get_conn()
    if product_type:
        rows = conn.execute(
            "SELECT * FROM default_assets WHERE product_type = ? ORDER BY slot_code ASC", (product_type,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM default_assets ORDER BY product_type ASC, slot_code ASC").fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["image_url"] = _to_storage_url(d["image_path"])
        out.append(d)
    return {"assets": out}


@app.post("/api/default-assets")
async def save_default_asset(
    product_type: str = Form(...),
    slot_code: str = Form(...),
    title: str = Form(...),
    dimensions: str = Form(""),
    file: UploadFile = File(...),
):
    if product_type not in PRODUCT_TYPES:
        raise HTTPException(status_code=400, detail="Tipo de produto inválido.")
    ext = Path(file.filename or "asset.png").suffix.lower()
    if ext not in (".ai", ".pdf", ".svg", ".png", ".jpg", ".jpeg", ".webp"):
        raise HTTPException(status_code=400, detail="Formato não suportado.")

    dest_dir = ASSETS_DIR / "defaults" / product_type
    dest_dir.mkdir(parents=True, exist_ok=True)
    raw_path = dest_dir / f"slot_{slot_code}_{uuid.uuid4().hex[:6]}{ext}"
    await _save_upload_file(file, raw_path)

    preview_path = dest_dir / f"slot_{slot_code}_preview.png"
    info = inspect_file_asset(raw_path, preview_path)
    final_dim = dimensions.strip() or info.get("dimensions", "")

    conn = get_conn()
    conn.execute(
        """
        INSERT INTO default_assets (product_type, slot_code, title, image_path, source_file_path, dimensions, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(product_type, slot_code) DO UPDATE SET
            title=excluded.title,
            image_path=excluded.image_path,
            source_file_path=excluded.source_file_path,
            dimensions=excluded.dimensions,
            updated_at=excluded.updated_at
        """,
        (product_type, slot_code.strip(), title.strip(), info["preview_path"], str(raw_path), final_dim, datetime.now().isoformat()),
    )
    conn.commit()
    conn.close()
    return {"ok": True, "image_url": _to_storage_url(info["preview_path"]), "dimensions": final_dim}


@app.delete("/api/default-assets/{asset_id}")
def delete_default_asset(asset_id: int, user: Dict[str, Any] = Depends(require_user)):
    conn = get_conn()
    conn.execute("DELETE FROM default_assets WHERE id = ?", (asset_id,))
    conn.commit()
    conn.close()
    return {"ok": True}



class LinkFilePayload(BaseModel):
    original_id: str
    target_code: str


@app.post("/api/families/{family_id}/link-file")
def link_original_file_to_slot(family_id: int, payload: LinkFilePayload):
    conn = get_conn()
    fam = conn.execute("SELECT * FROM families WHERE id = ?", (family_id,)).fetchone()
    if not fam:
        conn.close()
        raise HTTPException(status_code=404, detail="Família não encontrada.")
    parsed = json.loads(fam["mother_data_json"])
    orig = next((o for o in parsed.get("uploaded_originals", []) if o.get("id") == payload.original_id), None)
    if not orig:
        conn.close()
        raise HTTPException(status_code=404, detail="Arquivo original não encontrado.")

    target = None
    for s in parsed.get("page1_slots", []) + parsed.get("applications", []):
        if s.get("code") == payload.target_code:
            target = s
            break
    if not target:
        conn.close()
        raise HTTPException(status_code=404, detail="Quadro destino não encontrado.")

    if "mother_dimensions" not in target:
        target["mother_dimensions"] = (target.get("dimensions") or "").strip()
    target["original_filename"] = orig["filename"]
    target["image"] = orig["preview"]
    target["source_file"] = orig["file_path"]
    target["source_page"] = 0
    target["source_clip"] = orig.get("source_clip")
    target["active"] = True
    if orig.get("dimensions"):
        target["file_dimensions"] = orig["dimensions"]
        target["dimensions"] = orig["dimensions"]
        target["dim_resolved"] = False
    orig["linked_to"] = f"{target['code']}: {target.get('title') or orig['filename']}"

    _export_family_files_folder(Path(fam["folder_path"]), parsed)
    conn.execute(
        "UPDATE families SET mother_data_json=?, updated_at=? WHERE id=?",
        (json.dumps(parsed, ensure_ascii=False), datetime.now().isoformat(), family_id),
    )
    conn.commit()
    conn.close()
    return {"ok": True, "mother_data": _serialize_sheet_for_client(parsed)}


class ResolveDimensionPayload(BaseModel):
    code: str
    dimensions: str


@app.post("/api/families/{family_id}/resolve-dimension")
def resolve_family_dimension(family_id: int, payload: ResolveDimensionPayload):
    """Resolve uma divergência de medida entre Ficha Mãe e File Original em 1 clique."""
    conn = get_conn()
    fam = conn.execute("SELECT * FROM families WHERE id = ?", (family_id,)).fetchone()
    if not fam:
        conn.close()
        raise HTTPException(status_code=404, detail="Família não encontrada.")
    parsed = json.loads(fam["mother_data_json"])
    found = None
    for s in parsed.get("page1_slots", []) + parsed.get("applications", []):
        if s.get("code") == payload.code:
            found = s
            break
    if not found:
        conn.close()
        raise HTTPException(status_code=404, detail="Quadro não encontrado.")

    found["dimensions"] = payload.dimensions.strip()
    found["dim_resolved"] = True
    _export_family_files_folder(Path(fam["folder_path"]), parsed)
    conn.execute(
        "UPDATE families SET mother_data_json=?, updated_at=? WHERE id=?",
        (json.dumps(parsed, ensure_ascii=False), datetime.now().isoformat(), family_id),
    )
    conn.commit()
    conn.close()
    return {"ok": True, "mother_data": _serialize_sheet_for_client(parsed)}


class ColorizePayload(BaseModel):
    shape_vector_path: Optional[str] = ""
    shape_preview_path: Optional[str] = ""
    palette: List[str] = []
    color_rows: List[Dict[str, Any]] = []


@app.post("/api/colorize-preview")
def api_colorize_preview(payload: ColorizePayload):
    vec_p = _from_storage_url(payload.shape_vector_path)
    prv_p = _from_storage_url(payload.shape_preview_path)
    res = generate_colored_shape(vec_p, prv_p, payload.palette, color_rows=payload.color_rows)
    return {
        "preview_url": _to_storage_url(res.get("preview_path")),
        "vector_url": _to_storage_url(res.get("vector_path")),
    }


# =============================================================================
# ÂNCORAS DE SETAS POR SHAPE, REGRAS POR PRODUTO & BIBLIOTECA DE MATERIAIS
# =============================================================================
class ShapeAnchorsPayload(BaseModel):
    page1_callouts: List[Dict[str, Any]] = []
    page2_callouts: List[Dict[str, Any]] = []


@app.put("/api/shapes/{shape_id}/anchors")
def save_shape_anchors(shape_id: int, payload: ShapeAnchorsPayload):
    conn = get_conn()
    row = conn.execute("SELECT id FROM shapes WHERE id = ?", (shape_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Shape não encontrado.")
    conn.execute(
        "UPDATE shapes SET anchors_json = ? WHERE id = ?",
        (json.dumps({"page1_callouts": payload.page1_callouts, "page2_callouts": payload.page2_callouts}, ensure_ascii=False), shape_id),
    )
    conn.commit()
    conn.close()
    return {"ok": True}



@app.get("/api/product-rules")
def list_product_rules():
    conn = get_conn()
    rows = conn.execute("SELECT * FROM product_rules").fetchall()
    conn.close()
    out = []
    for r in rows:
        pt = PRODUCT_TYPES.get(r["product_type"], {})
        out.append(
            {
                "product_type": r["product_type"],
                "label_pt": pt.get("label_pt", r["product_type"]),
                "name": pt.get("name", r["product_type"]),
                "auto_cross_slots": json.loads(r["auto_cross_slots_json"]),
                "auto_disable_materials": json.loads(r["auto_disable_materials_json"]),
                "color_item_replacement": r["color_item_replacement"],
                "scale_factor": r["scale_factor"],
            }
        )
    return {"rules": out}


class UpdateRulePayload(BaseModel):
    auto_cross_slots: List[str] = []
    auto_disable_materials: List[str] = []
    color_item_replacement: str = ""
    scale_factor: float = 1.0


@app.put("/api/product-rules/{product_type}")
def update_product_rule(
    product_type: str,
    payload: UpdateRulePayload,
    admin: Dict[str, Any] = Depends(require_admin),
):
    if product_type not in PRODUCT_TYPES:
        raise HTTPException(status_code=400, detail="Tipo de produto inválido.")
    conn = get_conn()
    conn.execute(
        """
        INSERT INTO product_rules (product_type, auto_cross_slots_json, auto_disable_materials_json, color_item_replacement, scale_factor, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(product_type) DO UPDATE SET
            auto_cross_slots_json=excluded.auto_cross_slots_json,
            auto_disable_materials_json=excluded.auto_disable_materials_json,
            color_item_replacement=excluded.color_item_replacement,
            scale_factor=excluded.scale_factor,
            updated_at=excluded.updated_at
        """,
        (
            product_type,
            json.dumps([s.strip().upper() for s in payload.auto_cross_slots if s.strip()], ensure_ascii=False),
            json.dumps([m.strip().upper() for m in payload.auto_disable_materials if m.strip()], ensure_ascii=False),
            payload.color_item_replacement.strip().upper(),
            max(0.4, min(1.5, float(payload.scale_factor))),
            datetime.now().isoformat(),
        ),
    )
    conn.commit()
    conn.close()
    return {"ok": True}



@app.get("/api/material-library")
def list_material_library():
    conn = get_conn()
    rows = conn.execute("SELECT * FROM material_library ORDER BY material_name ASC").fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["image_url"] = _to_storage_url(d["image_path"])
        out.append(d)
    return {"materials": out}


@app.post("/api/material-library")
async def add_material_library_item(
    material_name: str = Form(...),
    keywords: str = Form(""),
    file: UploadFile = File(...),
):
    ext = Path(file.filename or "mat.png").suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".pdf", ".ai"):
        raise HTTPException(status_code=400, detail="Formato de foto não suportado.")
    mat_dir = ASSETS_DIR / "materials_lib"
    mat_dir.mkdir(parents=True, exist_ok=True)
    safe = _safe_filename_part(material_name) or "material"
    raw_p = mat_dir / f"{safe}_{uuid.uuid4().hex[:6]}{ext}"
    await _save_upload_file(file, raw_p)
    if ext in (".pdf", ".ai"):
        prev_p = mat_dir / f"{safe}_{uuid.uuid4().hex[:6]}.png"
        render_shape_preview(raw_p, prev_p)
        img_path = str(prev_p)
    else:
        img_path = str(raw_p)

    conn = get_conn()
    conn.execute(
        """
        INSERT INTO material_library (material_name, keywords, image_path, created_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(material_name) DO UPDATE SET keywords=excluded.keywords, image_path=excluded.image_path
        """,
        (material_name.strip().upper(), keywords.strip().upper(), img_path, datetime.now().isoformat()),
    )
    conn.commit()
    conn.close()
    return {"ok": True, "image_url": _to_storage_url(img_path)}


@app.delete("/api/material-library/{mat_id}")
def delete_material_library_item(mat_id: int, user: Dict[str, Any] = Depends(require_user)):
    conn = get_conn()
    conn.execute("DELETE FROM material_library WHERE id = ?", (mat_id,))
    conn.commit()
    conn.close()
    return {"ok": True}



@app.delete("/api/families/{family_id}")
def delete_family(family_id: int, admin: Dict[str, Any] = Depends(require_admin)):
    conn = get_conn()
    fam = conn.execute("SELECT folder_path FROM families WHERE id = ?", (family_id,)).fetchone()
    if not fam:
        conn.close()
        raise HTTPException(status_code=404, detail="Família não encontrada.")
    folder = Path(fam["folder_path"])
    conn.execute("DELETE FROM families WHERE id = ?", (family_id,))
    conn.commit()
    conn.close()
    if folder.exists() and FAMILIES_DIR.resolve() in folder.resolve().parents:
        shutil.rmtree(folder, ignore_errors=True)
    return {"ok": True}



@app.delete("/api/sheets/{sheet_id}")
def delete_sheet(sheet_id: int, user: Dict[str, Any] = Depends(require_user)):
    conn = get_conn()
    row = conn.execute("SELECT pdf_path, status FROM sheets WHERE id = ?", (sheet_id,)).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Ficha não encontrada.")
    if row["status"] == "mother":
        conn.close()
        raise HTTPException(status_code=400, detail="Para excluir a ficha mãe, exclua a família inteira.")
    conn.execute("DELETE FROM sheets WHERE id = ?", (sheet_id,))
    conn.commit()
    conn.close()
    if row["pdf_path"]:
        pdir = Path(row["pdf_path"]).parent
        if pdir.exists() and FAMILIES_DIR.resolve() in pdir.resolve().parents:
            shutil.rmtree(pdir, ignore_errors=True)
    return {"ok": True}



# =============================================================================
# GOOGLE DRIVE SETTINGS
# =============================================================================
@app.get("/api/settings/drive")
def api_get_drive_settings():
    return get_drive_status()


@app.post("/api/settings/drive")
async def api_update_drive_settings(
    folder_id: Optional[str] = Form(None),
    credentials_file: Optional[UploadFile] = File(None),
    admin: Dict[str, Any] = Depends(require_admin),
):
    if folder_id:
        m = re.search(r"/folders/([a-zA-Z0-9_-]+)", folder_id)
        clean_id = m.group(1) if m else folder_id.strip()
        set_setting("drive_folder_id", clean_id)

    if credentials_file:
        raw = await credentials_file.read()
        try:
            parsed = json.loads(raw.decode("utf-8"))
            if "client_email" not in parsed:
                raise ValueError("JSON não parece ser uma Service Account do Google Cloud.")
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Credenciais inválidas: {exc}")
        DRIVE_CREDS_PATH.write_bytes(raw)
        set_setting("drive_enabled", "1")

    return get_drive_status()


# =============================================================================
# BACKUP & RESTORE DO CATÁLOGO (ADMIN — PROTEÇÃO CONTRA DISCO EFÊMERO)
# =============================================================================
@app.get("/api/backup/export")
def export_catalog_backup(
    background_tasks: BackgroundTasks,
    admin: Dict[str, Any] = Depends(require_admin),
):
    """Exporta um backup .ZIP consistente (SQLite online backup + shapes + biblioteca de materiais)."""
    tmp_dir = UPLOADS_DIR / "tmp_zips"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    uid = uuid.uuid4().hex[:8]
    snap_db = tmp_dir / f"db_snap_{uid}.db"
    zip_path = tmp_dir / f"clio_backup_{datetime.now().strftime('%Y%m%d_%H%M')}_{uid}.zip"

    src_conn = get_conn()
    dst_conn = sqlite3.connect(str(snap_db))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(snap_db, arcname="private/clio_files.db")
        if DRIVE_CREDS_PATH.exists():
            zf.write(DRIVE_CREDS_PATH, arcname="private/google_drive_credentials.json")
        for folder, prefix in ((SHAPES_DIR, "shapes"), (ASSETS_DIR, "assets")):
            if folder.exists():
                for fp in folder.rglob("*"):
                    if fp.is_file():
                        zf.write(fp, arcname=f"{prefix}/{fp.relative_to(folder).as_posix()}")

    _safe_unlink(snap_db)
    background_tasks.add_task(_safe_unlink, zip_path)
    return FileResponse(path=str(zip_path), filename=zip_path.name, media_type="application/zip")


@app.post("/api/backup/restore")
async def restore_catalog_backup(
    file: UploadFile = File(...),
    admin: Dict[str, Any] = Depends(require_admin),
):
    """Restaura banco SQLite, shapes e biblioteca de materiais a partir de um backup .ZIP."""
    if not (file.filename or "").lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="Envie um arquivo de backup em formato .ZIP.")
    tmp_dir = UPLOADS_DIR / "tmp_zips"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_zip = tmp_dir / f"restore_{uuid.uuid4().hex[:8]}.zip"
    await _save_upload_file(file, tmp_zip)
    restored_files = 0
    restored_db = False
    try:
        with zipfile.ZipFile(tmp_zip, "r") as zf:
            names = zf.namelist()
            for name in names:
                if ".." in Path(name).parts or name.startswith("/"):
                    continue
                if name == "private/clio_files.db":
                    tmp_db = PRIVATE_DIR / f"restore_{uuid.uuid4().hex[:6]}.db"
                    tmp_db.write_bytes(zf.read(name))
                    # Valida que é um SQLite válido antes de substituir
                    test_c = sqlite3.connect(str(tmp_db))
                    test_c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                    test_c.close()
                    shutil.move(str(tmp_db), str(DB_PATH))
                    for suf in ("-wal", "-shm"):
                        (PRIVATE_DIR / f"clio_files.db{suf}").unlink(missing_ok=True)
                    restored_db = True
                elif name == "private/google_drive_credentials.json":
                    DRIVE_CREDS_PATH.write_bytes(zf.read(name))
                    restored_files += 1
                elif name.startswith("shapes/") and not name.endswith("/"):
                    rel = Path(name).relative_to("shapes")
                    dest = (SHAPES_DIR / rel).resolve()
                    if SHAPES_DIR.resolve() in dest.parents:
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_bytes(zf.read(name))
                        restored_files += 1
                elif name.startswith("assets/") and not name.endswith("/"):
                    rel = Path(name).relative_to("assets")
                    dest = (ASSETS_DIR / rel).resolve()
                    if ASSETS_DIR.resolve() in dest.parents:
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_bytes(zf.read(name))
                        restored_files += 1
        if restored_db:
            init_db()
            ensure_builtin_shapes()
    except zipfile.BadZipFile:
        raise HTTPException(status_code=400, detail="Arquivo .ZIP corrompido ou inválido.")
    finally:
        _safe_unlink(tmp_zip)

    return {"ok": True, "restored_db": restored_db, "restored_files": restored_files}


# =============================================================================
# PROPAGAR ALTERAÇÕES EM LOTE PARA TODA A FAMÍLIA (BLOCO 3 — IDEIA 2)
# =============================================================================
SAFE_PROPAGATE_HEADER_FIELDS = {
    "collection",
    "series",
    "designer",
    "designer_file",
    "responsible",
    "date",
    "modification_date",
    "approved_by",
    "sent_to_china",
}


class PropagateFamilyPayload(BaseModel):
    source_sheet: Dict[str, Any]
    target_sheet_ids: List[int]
    header_fields: List[str] = []
    p1_slot_codes: List[str] = []
    app_codes: List[str] = []
    propagate_colors: bool = False
    propagate_materials: bool = False
    regenerate_files: bool = True


@app.post("/api/families/{family_id}/propagate")
def propagate_changes_to_family(
    family_id: int,
    payload: PropagateFamilyPayload,
    background_tasks: BackgroundTasks,
    user: Optional[Dict[str, Any]] = Depends(get_current_user),
):
    """
    Propaga alterações selecionadas da ficha atual (Cabeçalho, Aviamentos específicos,
    Aplicações específicas, Cores/Pantones ou Materiais) para todas as fichas-irmãs
    selecionadas na mesma família — preservando Referência, Item, Tamanho e Shape de cada ficha!
    """
    if not payload.target_sheet_ids:
        raise HTTPException(status_code=400, detail="Selecione ao menos uma ficha de destino na família.")

    valid_header_fields = [f for f in payload.header_fields if f in SAFE_PROPAGATE_HEADER_FIELDS]
    p1_codes = [str(c).strip() for c in payload.p1_slot_codes if str(c).strip()]
    app_codes = [str(c).strip() for c in payload.app_codes if str(c).strip()]

    if not (valid_header_fields or p1_codes or app_codes or payload.propagate_colors or payload.propagate_materials):
        raise HTTPException(status_code=400, detail="Escolha ao menos um item para propagar (cabeçalho, quadro, cores ou materiais).")

    src = _deserialize_sheet_from_client(payload.source_sheet)
    src_ref = (src.get("header") or {}).get("reference") or "Ficha atual"
    src_ptype = src.get("product_type", "lunchbag")
    src_item_word = PRODUCT_TYPES.get(src_ptype, {}).get("name", "LUNCHBAG").upper()

    conn = get_conn()
    fam = conn.execute("SELECT * FROM families WHERE id = ?", (family_id,)).fetchone()
    if not fam:
        conn.close()
        raise HTTPException(status_code=404, detail="Família não encontrada.")
    fam_dict = dict(fam)
    _repair_missing_source_files(src, fam_dict.get("mother_file_path"))

    # Regras de substituição de nome de item nas descrições de cor
    rules_rows = conn.execute("SELECT product_type, color_item_replacement FROM product_rules").fetchall()
    color_rep_map = {r["product_type"]: (r["color_item_replacement"] or "").upper() for r in rules_rows}

    src_p1_by_code = {str(s.get("code", "")): s for s in (src.get("page1_slots") or [])}
    src_apps_by_code = {str(a.get("code", "")): a for a in (src.get("applications") or [])}
    src_header = src.get("header") or {}
    src_colors = copy.deepcopy(src.get("colors") or {"colorways": []})
    src_materials = copy.deepcopy(src.get("materials") or [])

    summary_parts = []
    if valid_header_fields:
        summary_parts.append(f"Cabeçalho ({', '.join(valid_header_fields[:4])}{'…' if len(valid_header_fields) > 4 else ''})")
    if p1_codes:
        summary_parts.append(f"Aviamentos ({', '.join(p1_codes)})")
    if app_codes:
        summary_parts.append(f"Aplicações ({', '.join(app_codes)})")
    if payload.propagate_colors:
        summary_parts.append("Cores / Pantones")
    if payload.propagate_materials:
        summary_parts.append("Materiais")
    prop_summary = f"Propagado de {src_ref}: " + "; ".join(summary_parts)

    username = user["username"] if user else "guest"
    now = datetime.now().isoformat()
    updated_refs: List[Dict[str, Any]] = []

    for sid in payload.target_sheet_ids:
        row = conn.execute(
            "SELECT * FROM sheets WHERE id = ? AND family_id = ? AND status != 'mother'",
            (sid, family_id),
        ).fetchone()
        if not row:
            continue
        tgt = json.loads(row["data_json"])
        _repair_missing_source_files(tgt, fam_dict.get("mother_file_path"))
        tgt_ptype = tgt.get("product_type", row["product_type"] or "lunchbag")

        # 1) Cabeçalho (NUNCA sobrescreve reference, item ou size!)
        if valid_header_fields:
            tgt_h = tgt.setdefault("header", {})
            for hf in valid_header_fields:
                tgt_h[hf] = src_header.get(hf, "")

        # 2) Aviamentos Página 1 por código
        if p1_codes:
            for idx_s, ts in enumerate(tgt.get("page1_slots") or []):
                code = str(ts.get("code", ""))
                if code in p1_codes and code in src_p1_by_code:
                    ss = src_p1_by_code[code]
                    for fkey in ("title", "active", "dimensions", "image", "source_file", "source_page", "source_clip"):
                        ts[fkey] = copy.deepcopy(ss.get(fkey))

        # 3) Aplicações Página 2 por código
        if app_codes:
            for idx_a, ta in enumerate(tgt.get("applications") or []):
                code = str(ta.get("code", ""))
                if code in app_codes and code in src_apps_by_code:
                    sa = src_apps_by_code[code]
                    for fkey in ("title", "active", "dimensions", "image", "source_file", "source_page", "source_clip"):
                        ta[fkey] = copy.deepcopy(sa.get(fkey))

        # 4) Cores / Pantones (recolore automaticamente o shape próprio de cada ficha alvo!)
        if payload.propagate_colors:
            tgt_item_rep = color_rep_map.get(tgt_ptype) or PRODUCT_TYPES.get(tgt_ptype, {}).get("name", "ITEM").upper()
            new_colors = copy.deepcopy(src_colors)
            tgt_shape_vec = tgt.get("shape_vector_path") or ""
            tgt_shape_prev = tgt.get("technical_drawing_image") or ""
            for ci, cw in enumerate(new_colors.get("colorways", [])):
                cw["custom_image"] = False
                cw["custom_vector"] = ""
                for crow in cw.get("rows", []):
                    desc = crow.get("description") or ""
                    if desc and tgt_item_rep:
                        for old_word in (src_item_word, "BACKPACK"):
                            if old_word and old_word != tgt_item_rep:
                                desc = re.sub(rf"\b{re.escape(old_word)}\b", tgt_item_rep, desc, flags=re.IGNORECASE)
                        crow["description"] = desc
                palette = [r.get("hex") for r in cw.get("rows", []) if r.get("hex")]
                if cw.get("active") and palette and (tgt_shape_vec or tgt_shape_prev):
                    colored = generate_colored_shape(tgt_shape_vec, tgt_shape_prev, palette, color_rows=cw.get("rows"))
                    cw["preview_image"] = colored.get("preview_path") or tgt_shape_prev
                    if ci == 0 and not tgt.get("color_distribution_custom"):
                        tgt["color_distribution_image"] = colored.get("preview_path") or tgt.get("color_distribution_image")
                        tgt["color_distribution_vector"] = colored.get("vector_path") or tgt_shape_vec
                else:
                    cw["preview_image"] = tgt_shape_prev
            tgt["colors"] = new_colors

        # 5) Materiais (sincroniza nomes e fotos preservando quais estavam desativados no produto alvo)
        if payload.propagate_materials:
            prev_active_by_name = {
                (m.get("name") or "").strip().upper(): bool(m.get("active", True))
                for m in (tgt.get("materials") or [])
            }
            merged_mats = []
            for sm in src_materials:
                nm_key = (sm.get("name") or "").strip().upper()
                item_copy = copy.deepcopy(sm)
                if nm_key in prev_active_by_name:
                    item_copy["active"] = prev_active_by_name[nm_key]
                merged_mats.append(item_copy)
            tgt["materials"] = merged_mats

        if payload.regenerate_files:
            res = _finalize_and_save_sheet(
                conn,
                fam_dict,
                tgt,
                username,
                background_tasks=background_tasks,
                forced_change_summary=prop_summary,
            )
            updated_refs.append(
                {
                    "sheet_id": sid,
                    "reference": res["reference"],
                    "item_name": res["item_name"],
                    "regenerated": True,
                    "envio_label": res["envio_label"],
                }
            )
        else:
            conn.execute(
                "UPDATE sheets SET data_json=?, updated_at=? WHERE id=?",
                (json.dumps(tgt, ensure_ascii=False), now, sid),
            )
            updated_refs.append(
                {
                    "sheet_id": sid,
                    "reference": row["reference"],
                    "item_name": row["item_name"],
                    "regenerated": False,
                }
            )
        gc.collect()

    # Atualiza metadados compartilhados da família se cabeçalho foi propagado
    if valid_header_fields:
        conn.execute(
            """
            UPDATE families
            SET collection=COALESCE(NULLIF(?, ''), collection),
                series=COALESCE(NULLIF(?, ''), series),
                designer=COALESCE(NULLIF(?, ''), designer),
                designer_file=COALESCE(NULLIF(?, ''), designer_file),
                responsible=COALESCE(NULLIF(?, ''), responsible),
                updated_at=?
            WHERE id=?
            """,
            (
                src_header.get("collection", "") if "collection" in valid_header_fields else "",
                src_header.get("series", "") if "series" in valid_header_fields else "",
                src_header.get("designer", "") if "designer" in valid_header_fields else "",
                src_header.get("designer_file", "") if "designer_file" in valid_header_fields else "",
                src_header.get("responsible", "") if "responsible" in valid_header_fields else "",
                now,
                family_id,
            ),
        )

    conn.commit()
    conn.close()
    return {
        "ok": True,
        "updated_count": len(updated_refs),
        "summary": prop_summary,
        "updated": updated_refs,
    }


# =============================================================================
# FRONTEND ENTRYPOINT & HEALTH CHECK
# =============================================================================
@app.get("/health")
def health_check():
    return {"status": "ok", "service": "clio-files-studio"}


@app.get("/")
def serve_index():
    idx = FRONTEND_DIR / "index.html"
    if idx.exists():
        return FileResponse(str(idx))
    return {"status": "Clio Files Studio API rodando."}
