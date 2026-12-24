from __future__ import annotations

import errno
import base64
import binascii
import html
import io
import os
import re
import shutil
import struct
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, unquote_to_bytes, urlsplit

from PySide6.QtCore import QUrl

from .processes import Cancelled, ConversionError
from .kinds import Format, format_of

_NATIVE = 'application/x-qt-windows-mime;value="{}"'
_DESCRIPTOR = _NATIVE.format("FileGroupDescriptorW")
_CONTENT = _NATIVE.format("FileContents") + ";index={}"
_CHIP = 592
_MAXIMUM = 2 * 1024**3
_IMG = re.compile(r"""<img\b[^>]*?\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.IGNORECASE)
_RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)$", re.IGNORECASE)
_IMAGE_EXT = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "GIF": "gif", "AVIF": "avif", "BMP": "bmp", "HEIF": "heic", "TIFF": "tiff"}


@dataclass
class Remote:
    name: str
    url: str = ""
    index: int | None = None
    data: bytes | None = None


def _safe_name(name: str, backup: str = "download") -> str:
    name = re.sub(r'[<>:"|?*\x00-\x1f]', "_", name.replace("\\", "/").rpartition("/")[2]).strip(" .")
    stem, point, ext = name.rpartition(".")
    if not point:
        stem, ext = name, ""
    stem = stem[:120].rstrip(" .") or backup
    if _RESERVED.match(stem.partition(".")[0]):
        stem = f"_{stem}"
    return f"{stem}.{ext[:12]}" if ext else stem


def _usable(name: str) -> bool:
    from .tools.files import EXTENSIONS

    fmt = format_of(Path(name))
    return fmt not in (None, Format.HTML) or Path(name).suffix.lower().lstrip(".") in EXTENSIONS


def _descriptor(data: bytes) -> list[tuple[int, str]]:
    if len(data) < 4:
        return []
    how_many_files = struct.unpack_from("<I", data)[0]
    if not 0 < how_many_files <= 1000 or len(data) < 4 + how_many_files * _CHIP:
        return []
    chips = []
    for i in range(how_many_files):
        chip = data[4 + i * _CHIP : 4 + (i + 1) * _CHIP]
        flags, attributes = struct.unpack_from("<I", chip)[0], struct.unpack_from("<I", chip, 36)[0]
        name = chip[72:].decode("utf-16-le", "replace").partition("\0")[0]
        is_folder = flags & 0x4 and attributes & 0x10
        if name and not is_folder and not name.lower().endswith(".url"):
            chips.append((i, name))
    return chips


def _single_image(fragment: str) -> str:
    chunk = re.search(r"<!--StartFragment-->(.*)<!--EndFragment-->", fragment, re.IGNORECASE | re.DOTALL)
    fragment = chunk[1] if chunk else fragment
    found_ones = _IMG.findall(fragment)
    text = html.unescape(re.sub(r"<!--.*?-->|<(style|title)\b.*?</\1>|<[^>]*>", "", fragment, flags=re.IGNORECASE | re.DOTALL))
    if len(found_ones) != 1 or text.strip():
        return ""
    return html.unescape("".join(found_ones[0])).strip()


def _from_data(address: str) -> Remote | None:
    header, comma, body = address[5:].partition(",")
    kind = header.partition(";")[0].lower()
    ext = {"image/jpeg": "jpg", "image/svg+xml": "svg"}.get(kind, kind.rpartition("/")[2])
    if not comma or not kind.startswith("image/") or format_of(ext) is None:
        return None
    try:
        raw_data = unquote_to_bytes(body)
        data = base64.b64decode(raw_data) if header.lower().endswith(";base64") else raw_data
    except (binascii.Error, ValueError):
        return None
    return Remote(f"image.{ext}", data=data)


def _from_url(address: str, is_image: bool = False) -> Remote | None:
    address = bytes(QUrl(address).toEncoded().data()).decode("ascii", "replace")
    try:
        parts = urlsplit(address)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    name = _safe_name(unquote(parts.path), "image" if is_image else "download")
    if _usable(name):
        return Remote(name, address)
    return Remote(f"{Path(name).stem}.jpg", address) if is_image else None


def from_text(text: str) -> list[Remote]:
    text = text.strip()
    remote = _from_url(text) if text and not re.search(r"\s", text) else None
    return [remote] if remote else []


def detect(mime) -> list[Remote]:
    image = _single_image(mime.html()) if mime.hasHtml() else ""
    if mime.hasFormat(_DESCRIPTOR):
        chips = _descriptor(bytes(mime.data(_DESCRIPTOR).data()))
        if chips:
            url = image if len(chips) == 1 and image.startswith(("http://", "https://")) else ""
            return [Remote(_safe_name(name), url, i) for i, name in chips]
    if image.startswith("data:"):
        remote = _from_data(image)
    elif image:
        remote = _from_url(image, is_image=True)
    else:
        remote = None
    if remote:
        return [remote]
    links = [_from_url(u.toString(u.ComponentFormattingOption.FullyEncoded)) for u in mime.urls()]
    return [r for r in links if r]


def read_contents(mime, remotes: list[Remote]) -> None:
    for remote in remotes:
        if remote.index is not None and remote.data is None:
            remote.data = bytes(mime.data(_CONTENT.format(remote.index)).data()) or None


def _fetch(url: str, target: Path, stop: threading.Event, on_progress_step: Callable[[float], None]) -> None:
    import urllib.error
    import urllib.request

    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; Alidade)"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response, target.open("wb") as file:
            if response.headers.get_content_type() in ("text/html", "application/xhtml+xml"):
                raise ConversionError("The link leads to a page, not a file. You may need to sign in.")
            total, done = int(response.headers.get("Content-Length") or 0), 0
            while chunk := response.read(256 * 1024):
                if stop.is_set():
                    raise Cancelled()
                done += len(chunk)
                if done > _MAXIMUM:
                    raise ConversionError("The file is over 2 GB: download it with your browser.")
                file.write(chunk)
                if total:
                    on_progress_step(min(1.0, done / total))
            if total and done < total:
                raise ConversionError("The download was cut off halfway.")
    except urllib.error.HTTPError as e:
        reason = "the website doesn't allow downloading it" if e.code in (401, 403) else "it no longer exists" if e.code in (404, 410) else f"error {e.code}"
        raise ConversionError(f"Couldn't download: {reason}.") from e
    except (OSError, ValueError) as e:
        if getattr(e, "errno", None) == errno.ENOSPC:
            raise ConversionError("The disk is full.") from e
        raise ConversionError("Couldn't download: check your connection.") from e


def _real_extension(path: Path) -> str:
    from PIL import Image

    from .tools import image

    if format_of(path) in (Format.RAW, Format.SVG):
        return ""
    try:
        with path.open("rb") as file, Image.open(io.BytesIO(file.read(4 * 1024 * 1024))) as open_one:
            return _IMAGE_EXT.get(open_one.format or "", "")
    except (OSError, SyntaxError, ValueError):
        return ""


def temp_folder() -> Path:
    from .actions import IN_PASSING

    IN_PASSING.mkdir(parents=True, exist_ok=True)
    for old_one in IN_PASSING.iterdir():
        try:
            if time.time() - old_one.stat().st_mtime > 86_400:
                shutil.rmtree(old_one, ignore_errors=True)
        except OSError:
            pass
    return Path(tempfile.mkdtemp(dir=IN_PASSING))


def save(path: Path, folder: Path) -> Path:
    from .actions import put

    folder.mkdir(parents=True, exist_ok=True)
    partial = folder / f".alidade-{os.getpid()}-{threading.get_ident()}.parte"
    try:
        shutil.move(path, partial)
        final = put(partial, folder / path.name)
    finally:
        partial.unlink(missing_ok=True)
    mark_from_outside(final)
    return final


def bring(remote: Remote, folder: Path, stop: threading.Event, on_progress_step: Callable[[float], None]) -> Path:
    from .actions import put
    from .kinds import IMAGE_FORMATS

    if not remote.data and not remote.url:
        raise ConversionError("The source program didn't hand over the file: save it first.")
    folder.mkdir(parents=True, exist_ok=True)
    partial = folder / f".alidade-{os.getpid()}-{threading.get_ident()}-{id(remote)}.parte"
    try:
        if remote.data:
            partial.write_bytes(remote.data)
        else:
            _fetch(remote.url, partial, stop, on_progress_step)
        if stop.is_set():
            raise Cancelled()
        name = Path(remote.name)
        if format_of(name) in IMAGE_FORMATS:
            real = _real_extension(partial) if name.suffix.lower() != ".svg" else ""
            if real and format_of(real) != format_of(name) and format_of(name) != Format.RAW:
                name = name.with_suffix(f".{real}")
        final = put(partial, folder / name)
    finally:
        partial.unlink(missing_ok=True)
    mark_from_outside(final)
    return final


def mark_from_outside(path: Path) -> None:
    try:
        with open(f"{path}:Zone.Identifier", "w", encoding="ascii") as mark:
            mark.write("[ZoneTransfer]\nZoneId=3\n")
    except OSError:
        pass
