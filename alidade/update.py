from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import REPOSITORY, __version__
from .config import APP_DIR
from .engines import _download_file
from .processes import ConversionError

FOLDER = APP_DIR / "updates"


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    byte_count: int
    sha256: str
    notes: str = ""
    date_text: str = ""
    name: str = ""
    small: bool = False


def _numbers(version: str) -> tuple[int, ...]:
    m = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.(\d+))?", version.strip())
    if not m:
        raise ConversionError("The published version has a number that can't be understood.")
    return tuple(int(n or 0) for n in m.groups())


def libraries() -> str:
    try:
        text = (Path(sys._MEIPASS) / "libraries.txt").read_text("ascii").strip()
    except (AttributeError, OSError, ValueError):
        return ""
    return text if re.fullmatch(r"[0-9a-f]{16}", text) else ""


def interpret(data: dict, repository: str, current: str = __version__, installed: str = "") -> Release | None:
    version = str(data.get("tag_name", ""))
    if data.get("draft") or data.get("prerelease") or _numbers(version) <= _numbers(current):
        return None
    clean_one = version.lstrip("v")
    assets = {str(a.get("name")): a for a in data.get("assets") or []}
    small = f"Alidade-Update-{clean_one}-{installed}.exe"
    names = [small] if installed and not (FOLDER / small).exists() else []
    for name in [*names, f"Alidade-Setup-{clean_one}.exe"]:
        active = assets.get(name, {})
        url, fingerprint = str(active.get("browser_download_url", "")), str(active.get("digest") or "")
        if url.startswith(f"https://github.com/{repository}/releases/download/") and re.fullmatch(r"sha256:[0-9a-f]{64}", fingerprint):
            return Release(clean_one, url, int(active["size"]), fingerprint[7:], str(data.get("body") or "")[:4000],
                           str(data.get("published_at") or ""), name, name == small)
    raise ConversionError(f"Version {clean_one} is out, but its installer can't be verified.")


def tidy() -> None:
    for file in FOLDER.glob("Alidade-*.exe"):
        version = re.match(r"Alidade-(?:Setup|Update)-(\d+\.\d+(?:\.\d+)?)", file.name)
        if version and _numbers(version[1]) <= _numbers(__version__):
            try:
                file.unlink()
            except OSError:
                pass


def search() -> Release | None:
    if not REPOSITORY:
        return None
    tidy()
    request = urllib.request.Request(f"https://api.github.com/repos/{REPOSITORY}/releases/latest",
                                      headers={"User-Agent": "Alidade", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.loads(response.read(2_000_000))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise ConversionError(f"GitHub answered with an error ({e.code}).") from e
    except (OSError, ValueError) as e:
        raise ConversionError("Couldn't check. Are you connected to the internet?") from e
    return interpret(data, REPOSITORY, installed=libraries())


def download_it(release: Release, progress: Callable[[int], None] | None = None) -> Path:
    FOLDER.mkdir(parents=True, exist_ok=True)
    for old in FOLDER.glob("Alidade-*"):
        old.unlink(missing_ok=True)
    final = FOLDER / (release.name or f"Alidade-Setup-{release.version}.exe")
    temporary = final.with_suffix(".tmp")
    try:
        _download_file(release.url, temporary, progress)
        with temporary.open("rb") as file:
            fingerprint = hashlib.file_digest(file, "sha256").hexdigest()
        if temporary.stat().st_size != release.byte_count or fingerprint != release.sha256:
            raise ConversionError("The download doesn't match what was published, so it wasn't used.")
        temporary.rename(final)
    except OSError as e:
        raise ConversionError(f"Couldn't download: {e}") from e
    finally:
        temporary.unlink(missing_ok=True)
    return final


def install(installer: Path, with_window: bool = False) -> None:
    subprocess.Popen([str(installer), "/SILENT", "/NORESTART", *(["/REOPEN=--window"] if with_window else [])], close_fds=True,
                     creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
