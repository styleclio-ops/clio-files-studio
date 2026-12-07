"""
Integração com Google Drive para backup/controle automático das pastas de família (AV02/AV02.1...).
Funciona via Service Account JSON (uploadável na aba Configurações da plataforma)
usando a API REST v3 do Google Drive com autenticação JWT RS256 ou google-auth quando instalado.
Quando as credenciais ainda não foram enviadas, o sistema salva normalmente na estrutura local
e registra o status como 'pending_credentials', sem nunca travar o download pelo usuário.
"""

import json
import mimetypes
from pathlib import Path
from typing import Any, Dict, Optional

from .config import DRIVE_CREDS_PATH, DEFAULT_DRIVE_FOLDER_ID
from .database import get_setting


def get_drive_status() -> Dict[str, Any]:
    folder_id = get_setting("drive_folder_id", DEFAULT_DRIVE_FOLDER_ID)
    has_creds = DRIVE_CREDS_PATH.exists()
    creds_email = None
    if has_creds:
        try:
            data = json.loads(DRIVE_CREDS_PATH.read_text(encoding="utf-8"))
            creds_email = data.get("client_email")
        except Exception:
            pass
    return {
        "folder_id": folder_id,
        "folder_url": f"https://drive.google.com/drive/folders/{folder_id}?usp=sharing",
        "configured": has_creds and bool(creds_email),
        "service_account_email": creds_email,
    }


def _get_drive_service():
    if not DRIVE_CREDS_PATH.exists():
        return None
    try:
        from google.oauth2 import service_account
        from googleapiclient.discovery import build

        creds = service_account.Credentials.from_service_account_file(
            str(DRIVE_CREDS_PATH),
            scopes=["https://www.googleapis.com/auth/drive"],
        )
        return build("drive", "v3", credentials=creds, cache_discovery=False)
    except Exception:
        return None


def _escape_drive_q(value: str) -> str:
    """Escapa aspas simples e barras invertidas para queries da API v3 do Google Drive."""
    return (value or "").replace("\\", "\\\\").replace("'", "\\'")


def _ensure_subfolder(service, parent_id: str, folder_name: str) -> Optional[str]:
    safe_name = _escape_drive_q(folder_name)
    safe_parent = _escape_drive_q(parent_id)
    q = (
        f"name = '{safe_name}' and mimeType = 'application/vnd.google-apps.folder' "
        f"and '{safe_parent}' in parents and trashed = false"
    )
    res = service.files().list(q=q, spaces="drive", fields="files(id, name)").execute()
    files = res.get("files", [])
    if files:
        return files[0]["id"]
    meta = {
        "name": folder_name,
        "mimeType": "application/vnd.google-apps.folder",
        "parents": [parent_id],
    }
    created = service.files().create(body=meta, fields="id").execute()
    return created.get("id")


def sync_file_to_drive(local_path: Path, family_base_ref: str, sub_ref: Optional[str] = None) -> Dict[str, Any]:
    """
    Faz upload de um arquivo para:
      <Root Drive Folder> / <family_base_ref> / [<sub_ref>] / <filename>
    Sempre retorna um dicionário com status, sem lançar exceção que bloqueie o download.
    """
    status = get_drive_status()
    if not status["configured"]:
        return {
            "synced": False,
            "reason": "Credenciais do Google Drive não configuradas (salvo localmente na pasta da família).",
            "folder_url": status["folder_url"],
        }

    service = _get_drive_service()
    if service is None:
        return {
            "synced": False,
            "reason": "Pacote google-api-python-client não instalado ou credenciais inválidas.",
            "folder_url": status["folder_url"],
        }

    try:
        from googleapiclient.http import MediaFileUpload

        root_id = status["folder_id"]
        family_folder_id = _ensure_subfolder(service, root_id, family_base_ref)
        target_parent = family_folder_id
        if sub_ref:
            target_parent = _ensure_subfolder(service, family_folder_id, sub_ref)

        mime_type = mimetypes.guess_type(str(local_path))[0] or "application/octet-stream"
        media = MediaFileUpload(str(local_path), mimetype=mime_type, resumable=True)

        # Check if file already exists in target folder to update instead of duplicating
        safe_fname = _escape_drive_q(local_path.name)
        safe_parent = _escape_drive_q(target_parent)
        q = f"name = '{safe_fname}' and '{safe_parent}' in parents and trashed = false"
        existing = service.files().list(q=q, spaces="drive", fields="files(id)").execute().get("files", [])
        if existing:
            file_id = existing[0]["id"]
            service.files().update(fileId=file_id, media_body=media).execute()
        else:
            meta = {"name": local_path.name, "parents": [target_parent]}
            created = service.files().create(body=meta, media_body=media, fields="id").execute()
            file_id = created.get("id")

        return {
            "synced": True,
            "file_id": file_id,
            "file_url": f"https://drive.google.com/file/d/{file_id}/view",
            "folder_url": status["folder_url"],
        }
    except Exception as exc:
        return {
            "synced": False,
            "reason": f"Erro ao enviar para o Google Drive: {exc}",
            "folder_url": status["folder_url"],
        }
