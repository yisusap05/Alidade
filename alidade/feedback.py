from __future__ import annotations

import platform
import re
import sys
from pathlib import Path
from urllib.parse import quote

from . import REPOSITORY, __version__, problems

_LONGEST = 7000
_FORMS = {"problem": ("problem.yml", "[Problem] ", "what"), "idea": ("idea.yml", "[Idea] ", "what")}


def _windows() -> str:
    build = sys.getwindowsversion().build if hasattr(sys, "getwindowsversion") else 0
    return f"Windows {11 if build >= 22000 else platform.release()} (build {build})" if build else platform.system()


def anonymous(text: str, source: str = "") -> str:
    if source:
        path = Path(source)
        for piece in (source, path.name, path.stem if len(path.stem) > 2 else ""):
            if piece:
                text = re.sub(re.escape(piece), "[file]", text, flags=re.I)
    text = re.sub(r"(?:[A-Za-z]:|\\\\[\w.-]+)[\\/](?:[^\"'<>|\r\n:*?]|'(?=\w))*", "[path]", text)
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[email]", text)
    person = Path.home().name
    return re.sub(rf"(?<!\w){re.escape(person)}(?!\w)", "[user]", text, flags=re.I) if len(person) > 2 else text


def last_error(history: list[dict]) -> str:
    for entry in history[:10]:
        if entry.get("ok") is False and entry.get("error"):
            reason = anonymous(str(entry["error"]), str(entry.get("source") or ""))
            return f"{entry.get('source_format') or 'file'} → {entry.get('target_format') or '?'}: {' '.join(reason.split())[:400]}"
    return ""


def details(engines: list[str], history: list[dict]) -> str:
    lines = [f"Alidade {__version__}", _windows(), f"Engines: {', '.join(engines) or 'only the included ones'}"]
    if error := last_error(history):
        lines.append(f"Last error: {error}")
    if unexpected := problems.latest():
        lines.append(f"Unexpected: {anonymous(unexpected)}")
    return "\n".join(lines)


def message(kind: str, text: str, technical: str = "") -> str:
    title = {"problem": "Problem with Alidade", "idea": "Idea for Alidade"}.get(kind, "Message about Alidade")
    return f"{title}\n\n{text.strip()}" + (f"\n\n{technical}" if technical else "")


def _title(text: str) -> str:
    first = " ".join(text.split())
    return first if len(first) <= 70 else first[:70].rsplit(" ", 1)[0] + "…"


def url(kind: str, text: str, technical: str = "", repository: str = REPOSITORY) -> tuple[str, bool]:
    if not repository:
        return "", True
    if kind in _FORMS:
        template, prefix, box = _FORMS[kind]
        values = {"template": template, "title": prefix + _title(text), box: text.strip(), "details": technical}
    else:
        box, values = "body", {"title": _title(text), "body": text.strip()}

    def join(what: dict[str, str]) -> str:
        return f"https://github.com/{repository}/issues/new?" + "&".join(f"{k}={quote(v, safe='')}" for k, v in what.items() if v)

    address = join(values)
    if len(address) <= _LONGEST:
        return address, True
    return join({**values, box: ""}), False
