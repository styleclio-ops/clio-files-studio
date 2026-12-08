import os
import shutil
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STORAGE_DIR = Path(os.environ.get("CLIO_STORAGE_DIR", str(BASE_DIR / "storage"))).resolve()
PRIVATE_DIR = (STORAGE_DIR / "_private").resolve()
FAMILIES_DIR = STORAGE_DIR / "familias"
SHAPES_DIR = STORAGE_DIR / "shapes"
ASSETS_DIR = STORAGE_DIR / "assets"
UPLOADS_DIR = STORAGE_DIR / "uploads"
DB_PATH = PRIVATE_DIR / "clio_files.db"
DRIVE_CREDS_PATH = PRIVATE_DIR / "google_drive_credentials.json"
SAMPLE_PDF_PATH = BASE_DIR / "PDF Teste" / "AV02.1.pdf"
BUNDLED_ASSETS_DIR = BASE_DIR / "backend" / "bundled_assets"

# Default Google Drive folder provided by the user
DEFAULT_DRIVE_FOLDER_ID = os.environ.get("CLIO_DRIVE_FOLDER_ID", "1d1l0fa3CNyeXDVIcNvvne5F2nRQqYU5Q")
DEFAULT_DRIVE_FOLDER_URL = f"https://drive.google.com/drive/folders/{DEFAULT_DRIVE_FOLDER_ID}?usp=sharing"

# Max upload size: 200 MB
MAX_UPLOAD_BYTES = 200 * 1024 * 1024

# Auth secret & initial admin password (override via env vars in production)
AUTH_SECRET = os.environ.get("CLIO_AUTH_SECRET", "clio-style-files-studio-secret-2026")
INITIAL_ADMIN_PASSWORD = os.environ.get("CLIO_ADMIN_PASSWORD", "clio2026")
SESSION_TTL_DAYS = int(os.environ.get("CLIO_SESSION_TTL_DAYS", "30"))
REQUIRE_AUTH = os.environ.get("CLIO_REQUIRE_AUTH", "0").strip().lower() in ("1", "true", "yes")

# CORS origins (comma-separated, e.g. "https://clio.onrender.com,http://localhost:8088")
CORS_ALLOWED_ORIGINS = [
    o.strip() for o in os.environ.get("CLIO_CORS_ORIGINS", "").split(",") if o.strip()
]

for d in (STORAGE_DIR, PRIVATE_DIR, FAMILIES_DIR, SHAPES_DIR, ASSETS_DIR, UPLOADS_DIR):
    d.mkdir(parents=True, exist_ok=True)

# Migração segura: move DB e credenciais do Drive da raiz de storage/ para _private/
# para que NUNCA fiquem acessíveis via arquivos estáticos!
for legacy_name, target_path in (
    ("clio_files.db", DB_PATH),
    ("google_drive_credentials.json", DRIVE_CREDS_PATH),
):
    legacy_path = STORAGE_DIR / legacy_name
    if legacy_path.exists() and not target_path.exists():
        try:
            shutil.move(str(legacy_path), str(target_path))
            # Também move eventuais arquivos WAL/SHM do SQLite se existirem
            for suffix in ("-wal", "-shm"):
                aux_legacy = STORAGE_DIR / f"{legacy_name}{suffix}"
                if aux_legacy.exists():
                    shutil.move(str(aux_legacy), str(target_path.parent / f"{legacy_name}{suffix}"))
        except Exception:
            pass

# Garante que logo Clio e presets de Thermal Linning existam mesmo em disco novo/vazio (Render/Docker)
if BUNDLED_ASSETS_DIR.exists():
    for src_file in BUNDLED_ASSETS_DIR.rglob("*"):
        if src_file.is_file():
            rel = src_file.relative_to(BUNDLED_ASSETS_DIR)
            dst_file = ASSETS_DIR / rel
            if not dst_file.exists():
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, dst_file)
