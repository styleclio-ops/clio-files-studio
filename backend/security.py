"""
Camada central de segurança e validação defensiva do Clio Files Studio:
- Validação estrita de caminhos (bloqueia path traversal e acesso a `_private/` ou host)
- Validação de assinatura binária real (magic bytes) para uploads (.pdf, .ai, .png, .jpg, .webp, .svg, .zip)
- Sanitização de arquivos .SVG contra XSS armazenado (<script>, handlers on*, javascript:)
- Rate limiter de login contra força bruta (por IP e usuário)
"""

from __future__ import annotations

import re
import threading
import time
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .config import (
    ASSETS_DIR,
    BUNDLED_ASSETS_DIR,
    FAMILIES_DIR,
    PRIVATE_DIR,
    SAMPLE_PDF_PATH,
    SHAPES_DIR,
    STORAGE_DIR,
    UPLOADS_DIR,
)

# Diretórios permitidos para resolução de caminhos vindos do cliente
ALLOWED_PUBLIC_ROOTS: Tuple[Path, ...] = (
    UPLOADS_DIR.resolve(),
    SHAPES_DIR.resolve(),
    ASSETS_DIR.resolve(),
    FAMILIES_DIR.resolve(),
    BUNDLED_ASSETS_DIR.resolve(),
)


def is_safe_public_path(path: Path) -> bool:
    """Retorna True somente se o caminho resolvido estiver dentro das pastas públicas permitidas (e nunca em _private)."""
    try:
        rp = path.resolve()
    except Exception:
        return False
    priv = PRIVATE_DIR.resolve()
    if rp == priv or priv in rp.parents:
        return False
    if SAMPLE_PDF_PATH.exists() and rp == SAMPLE_PDF_PATH.resolve():
        return True
    for root in ALLOWED_PUBLIC_ROOTS:
        if rp == root or root in rp.parents:
            return True
    return False


def safe_resolve_storage_path(url_or_path: Optional[str]) -> str:
    """
    Converte URL `/storage/...` (ou caminho local previamente serializado) em caminho absoluto seguro.
    Bloqueia `../`, caminhos em `_private/` e qualquer caminho arbitrário do sistema operacional!
    """
    raw = (url_or_path or "").strip()
    if not raw:
        return ""
    if raw.startswith("/storage/"):
        rel = raw[len("/storage/") :]
        # Rejeita explicitamente tentativa de escape ou acesso a _private
        parts = Path(rel).parts
        if ".." in parts or (parts and parts[0] == "_private"):
            return ""
        cand = (STORAGE_DIR / rel).resolve()
        return str(cand) if is_safe_public_path(cand) else ""

    # Se vier um caminho já absoluto (ex: de chamadas internas), só aceita se estiver dentro dos roots seguros
    cand = Path(raw)
    if cand.is_absolute():
        return str(cand.resolve()) if is_safe_public_path(cand) else ""
    return ""


# Padrões perigosos em SVG (XSS armazenado)
_SVG_DANGEROUS_TAGS_RE = re.compile(
    r"<\s*(script|iframe|object|embed|foreignObject)\b[^>]*>.*?<\s*/\s*\1\s*>|<\s*(script|iframe|object|embed|foreignObject)\b[^>]*/\s*>",
    re.IGNORECASE | re.DOTALL,
)
_SVG_EVENT_ATTR_RE = re.compile(
    r"""\s+on[a-zA-Z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""",
    re.IGNORECASE,
)
_SVG_JS_HREF_RE = re.compile(
    r"""(\b(?:xlink:)?href\s*=\s*["'])\s*javascript:[^"']*(["'])""",
    re.IGNORECASE,
)


def sanitize_svg_text(raw_svg: str) -> str:
    """Remove scripts, tags perigosas, handlers on* e URLs javascript: de um conteúdo SVG."""
    cleaned = _SVG_DANGEROUS_TAGS_RE.sub("", raw_svg or "")
    cleaned = _SVG_EVENT_ATTR_RE.sub("", cleaned)
    cleaned = _SVG_JS_HREF_RE.sub(r"\1#\2", cleaned)
    return cleaned


def sanitize_svg_file(svg_path: Path) -> None:
    """Sanitiza um arquivo .SVG em disco de forma segura."""
    if not svg_path.exists() or svg_path.suffix.lower() != ".svg":
        return
    try:
        raw = svg_path.read_text(encoding="utf-8", errors="ignore")
        cleaned = sanitize_svg_text(raw)
        if cleaned != raw:
            svg_path.write_text(cleaned, encoding="utf-8")
    except Exception:
        pass


def validate_uploaded_file_signature(file_path: Path, expected_ext: str) -> None:
    """
    Valida a assinatura binária real (magic bytes) do arquivo enviado.
    Lança ValueError com mensagem clara em português se o arquivo estiver corrompido,
    incompatível ou mascarado com extensão errada.
    """
    ext = (expected_ext or file_path.suffix or "").lower()
    if not file_path.exists():
        raise ValueError("Arquivo não encontrado após o upload.")
    size = file_path.stat().st_size
    if size < 8:
        raise ValueError("O arquivo enviado está vazio ou corrompido.")

    with file_path.open("rb") as f:
        head = f.read(2048)

    if ext == ".pdf":
        if b"%PDF-" not in head[:1024]:
            raise ValueError("O arquivo enviado não é um PDF válido (assinatura %PDF ausente ou arquivo corrompido).")
        return

    if ext == ".ai":
        if b"%PDF-" in head[:1024]:
            return
        if head.startswith(b"%!PS-Adobe"):
            raise ValueError(
                "Este arquivo .AI foi salvo no Illustrator SEM a opção 'Criar arquivo compatível com PDF'. "
                "Regrave o arquivo no Illustrator marcando 'Criar arquivo compatível com PDF' (Create PDF Compatible File) e envie novamente."
            )
        raise ValueError("O arquivo .AI enviado está corrompido ou não é um arquivo Adobe Illustrator válido.")

    if ext == ".png":
        if not head.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("O arquivo enviado não é uma imagem PNG válida.")
        return

    if ext in (".jpg", ".jpeg"):
        if not head.startswith(b"\xff\xd8\xff"):
            raise ValueError("O arquivo enviado não é uma imagem JPG/JPEG válida.")
        return

    if ext == ".webp":
        if not (head.startswith(b"RIFF") and b"WEBP" in head[:16]):
            raise ValueError("O arquivo enviado não é uma imagem WEBP válida.")
        return

    if ext == ".svg":
        text_head = head.decode("utf-8", errors="ignore").lstrip("\ufeff \t\r\n").lower()
        if "<svg" not in text_head and not text_head.startswith("<?xml"):
            raise ValueError("O arquivo enviado não é um SVG válido.")
        return

    if ext == ".zip":
        if not head.startswith((b"PK\x03\x04", b"PK\x05\x06")):
            raise ValueError("O arquivo enviado não é um .ZIP válido.")
        return


class LoginRateLimiter:
    """Limitador de tentativas de login em memória (thread-safe) para barrar força bruta."""

    def __init__(self, max_attempts: int = 5, window_seconds: int = 300) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._failures: Dict[str, List[float]] = defaultdict(list)

    def _prune(self, key: str, now: float) -> List[float]:
        cutoff = now - self.window_seconds
        recent = [t for t in self._failures.get(key, []) if t > cutoff]
        if recent:
            self._failures[key] = recent
        else:
            self._failures.pop(key, None)
        return recent

    def check_blocked(self, key: str) -> Tuple[bool, int]:
        """Retorna (bloqueado, segundos_restantes)."""
        now = time.time()
        with self._lock:
            recent = self._prune(key, now)
            if len(recent) >= self.max_attempts:
                retry_after = max(1, int(self.window_seconds - (now - recent[0])))
                return True, retry_after
            return False, 0

    def record_failure(self, key: str) -> None:
        now = time.time()
        with self._lock:
            recent = self._prune(key, now)
            recent.append(now)
            self._failures[key] = recent

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
