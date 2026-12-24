from __future__ import annotations

import sys
import threading
import traceback
from datetime import datetime, timedelta
from pathlib import Path

from . import __version__
from .config import APP_DIR

FILE = APP_DIR / "last_problem.txt"


def _where(trace) -> str:
    steps = []
    for frame in reversed(traceback.extract_tb(trace)):
        path = Path(frame.filename)
        parts = path.parts
        if "alidade" in parts:
            name = "/".join(parts[len(parts) - 1 - parts[::-1].index("alidade") + 1 :])
            steps.append(f"{name}:{frame.lineno} {frame.name}")
    return " < ".join(steps[:4])


def note_down(kind: type[BaseException], error: BaseException | None, trace) -> None:
    if issubclass(kind, (KeyboardInterrupt, SystemExit)):
        return
    try:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        text = " ".join(str(error).split())[:300]
        FILE.write_text(f"{datetime.now():%Y-%m-%d %H:%M}\nAlidade {__version__}: {kind.__name__}: {text} ({_where(trace) or 'elsewhere'})", encoding="utf-8")
    except OSError:
        pass


def watch() -> None:
    def in_the_window(kind, error, trace) -> None:
        note_down(kind, error, trace)
        if sys.stderr is not None:
            sys.__excepthook__(kind, error, trace)

    def in_a_thread(args) -> None:
        note_down(args.exc_type, args.exc_value, args.exc_traceback)
        if sys.stderr is not None:
            threading.__excepthook__(args)

    sys.excepthook, threading.excepthook = in_the_window, in_a_thread


def latest() -> str:
    try:
        when, _, what = FILE.read_text(encoding="utf-8").partition("\n")
        return what.strip() if datetime.now() - datetime.strptime(when, "%Y-%m-%d %H:%M") < timedelta(days=7) else ""
    except (OSError, ValueError):
        return ""
