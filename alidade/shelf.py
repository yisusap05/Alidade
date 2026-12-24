from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

from .config import APP_DIR, write_whole

FILE = APP_DIR / "shelf.json"
KEPT = Path(tempfile.gettempdir()) / "Alidade-shelf"
MAXIMUM = 300


def load() -> dict:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
        paths = [Path(p) for p in data["paths"] if isinstance(p, str)]
        at = data.get("at")
        good = isinstance(at, list) and len(at) == 2 and all(type(n) is int for n in at)
        return {"paths": [p for p in paths if p.exists()][:MAXIMUM], "open": data.get("open") is True, "at": at if good else None}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {"paths": [], "open": False, "at": None}


def save(paths: list[Path], is_open: bool, at: list[int] | None) -> None:
    try:
        write_whole(FILE, json.dumps({"paths": [str(p) for p in paths], "open": is_open, "at": at}, ensure_ascii=False))
    except OSError:
        pass


def new_folder() -> Path:
    KEPT.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(dir=KEPT))


def is_ours(path: Path) -> bool:
    return KEPT in path.parents


def keep(path: Path) -> Path:
    return Path(shutil.copy2(path, new_folder() / path.name))


def let_go(path: Path) -> None:
    if is_ours(path):
        shutil.rmtree(path.parent if path.parent != KEPT else path, ignore_errors=True)
