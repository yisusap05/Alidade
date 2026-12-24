from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import quote

from . import REPOSITORY

_MOST = 3

_NOT_DOCUMENTS = frozenset(
    "exe dll sys msi msix com scr lnk url tmp temp part crdownload partial download lock bak old ini log1 dat db "
    "cache pdb obj lib cab ocx drv cat inf reg theme".split()
)


def clean(extension: str) -> str:
    text = extension.strip().lower().lstrip(".")
    return text if re.fullmatch(r"[a-z0-9][a-z0-9_+-]{0,9}", text) else ""


def unknown(paths: Iterable[Path]) -> list[str]:
    from .actions import family

    output: list[str] = []
    for path in paths:
        if family(path) != "other":
            return []
        extension = clean(path.suffix)
        if extension and extension not in _NOT_DOCUMENTS and extension not in output:
            output.append(extension)
    return output[:_MOST]


def label(extensions: Iterable[str]) -> str:
    return ", ".join(f".{e}" for e in extensions)


def text(extensions: list[str], target: str) -> str:
    return f"{label(extensions)} → {target}"


def url(extensions: list[str], target: str, repository: str = REPOSITORY) -> str:
    if not repository:
        return ""
    fields = {"template": "format_request.yml", "title": f"[Format] {text(extensions, target)}",
              "source": label(extensions), "target": target}
    return f"https://github.com/{repository}/issues/new?" + "&".join(f"{k}={quote(v, safe='')}" for k, v in fields.items())
