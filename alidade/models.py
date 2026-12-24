from __future__ import annotations

from pathlib import Path

from .config import APP_DIR

BACKGROUND = APP_DIR / "engines" / "background" / "isnet-general-use.onnx"
WHISPER = APP_DIR / "engines" / "whisper"
UPSCALE = Path(__file__).resolve().parent / "resources" / "upscale.onnx"
