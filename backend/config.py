import os
import shutil
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STORAGE_DIR = Path(os.environ.get("CLIO_STORAGE_DIR", str(BASE_DIR / "storage"))).resolve()
FAMILIES_DIR = STORAGE_DIR / "familias"
SHAPES_DIR = STORAGE_DIR / "shapes"
ASSETS_DIR = STORAGE_DIR / "assets"
UPLOADS_DIR = STORAGE_DIR / "uploads"
DB_PATH = STORAGE_DIR / "clio_files.db"
DRIVE_CREDS_PATH = STORAGE_DIR / "google_drive_credentials.json"
SAMPLE_PDF_PATH = BASE_DIR / "PDF Teste" / "AV02.1.pdf"
BUNDLED_ASSETS_DIR = BASE_DIR / "backend" / "bundled_assets"

# Default Google Drive folder provided by the user
DEFAULT_DRIVE_FOLDER_ID = os.environ.get("CLIO_DRIVE_FOLDER_ID", "1d1l0fa3CNyeXDVIcNvvne5F2nRQqYU5Q")
DEFAULT_DRIVE_FOLDER_URL = f"https://drive.google.com/drive/folders/{DEFAULT_DRIVE_FOLDER_ID}?usp=sharing"

# Max upload size: 200 MB
MAX_UPLOAD_BYTES = 200 * 1024 * 1024

# Auth secret (can be overridden via env var in production)
AUTH_SECRET = os.environ.get("CLIO_AUTH_SECRET", "clio-style-files-studio-secret-2026")

for d in (STORAGE_DIR, FAMILIES_DIR, SHAPES_DIR, ASSETS_DIR, UPLOADS_DIR):
    d.mkdir(parents=True, exist_ok=True)

# Garante que logo Clio e presets de Thermal Linning existam mesmo em disco novo/vazio (Render/Docker)
if BUNDLED_ASSETS_DIR.exists():
    for src_file in BUNDLED_ASSETS_DIR.rglob("*"):
        if src_file.is_file():
            rel = src_file.relative_to(BUNDLED_ASSETS_DIR)
            dst_file = ASSETS_DIR / rel
            if not dst_file.exists():
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, dst_file)
