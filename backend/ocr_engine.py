"""
Motor OCR ultra-rápido (Apple Vision compilado em binário nativo macOS, ~80ms por imagem)
para ler medidas convertidas em curvas (outlines) nos arquivos .AI / .PDF.
"""

import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List

from .config import ASSETS_DIR

VISION_SWIFT_SCRIPT = r"""
import Foundation
import Vision
import AppKit

guard CommandLine.arguments.count > 1 else { exit(0) }
let path = CommandLine.arguments[1]
guard let img = NSImage(contentsOfFile: path),
      let cgImg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
    exit(0)
}

let req = VNRecognizeTextRequest()
req.recognitionLevel = .accurate
req.usesLanguageCorrection = false

let handler = VNImageRequestHandler(cgImage: cgImg, options: [:])
try? handler.perform([req])

if let obs = req.results {
    for o in obs {
        if let best = o.topCandidates(1).first {
            print(best.string)
        }
    }
}
"""

_SWIFT_SRC = ASSETS_DIR / "vision_ocr.swift"
_SWIFT_BIN = ASSETS_DIR / "vision_ocr_bin"


def _ensure_compiled_ocr() -> bool:
    if sys.platform != "darwin":
        return False
    if _SWIFT_BIN.exists():
        return True
    if not shutil.which("swiftc"):
        return False
    try:
        ASSETS_DIR.mkdir(parents=True, exist_ok=True)
        _SWIFT_SRC.write_text(VISION_SWIFT_SCRIPT, encoding="utf-8")
        proc = subprocess.run(
            ["swiftc", "-O", str(_SWIFT_SRC), "-o", str(_SWIFT_BIN)],
            capture_output=True,
            text=True,
            timeout=45,
        )
        return proc.returncode == 0 and _SWIFT_BIN.exists()
    except Exception:
        return False


def ocr_image_text(image_path: Path) -> str:
    """Extrai texto de uma imagem (incluindo textos em curvas/outlines) em ~80ms."""
    if not image_path or not image_path.exists():
        return ""

    if _ensure_compiled_ocr():
        try:
            proc = subprocess.run(
                [str(_SWIFT_BIN), str(image_path)],
                capture_output=True,
                text=True,
                timeout=8,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()
        except Exception:
            pass

    if shutil.which("tesseract"):
        try:
            proc = subprocess.run(
                ["tesseract", str(image_path), "stdout", "--psm", "6", "--oem", "1"],
                capture_output=True,
                text=True,
                timeout=6,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()
        except Exception:
            pass

    return ""


def ocr_images_parallel(image_paths: List[Path], max_workers: int = 4) -> Dict[Path, str]:
    """Executa OCR em múltiplas imagens em paralelo (3-4x mais rápido em folhas com 10+ quadros)."""
    valid = [p for p in image_paths if p and p.exists()]
    if not valid:
        return {}
    if len(valid) == 1:
        return {valid[0]: ocr_image_text(valid[0])}
    out: Dict[Path, str] = {}
    with ThreadPoolExecutor(max_workers=min(max_workers, len(valid))) as ex:
        futs = {ex.submit(ocr_image_text, p): p for p in valid}
        for fut, p in futs.items():
            try:
                out[p] = fut.result()
            except Exception:
                out[p] = ""
    return out
