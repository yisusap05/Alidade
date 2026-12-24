from __future__ import annotations

import io
import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from ..processes import current_task
from ..kinds import IMAGE_FORMATS, Format, format_of


@dataclass
class Photo:
    path: Path
    width: int
    height: int
    weight: int
    date_text: float
    fingerprint: int = 0
    color: np.ndarray = field(default_factory=lambda: np.zeros(48, np.int16))
    thumbnail: bytes = b""


def _candidate_ones(paths: list[Path]) -> list[Path]:
    output: dict[Path, None] = {}
    for path in paths:
        if path.is_dir():
            for folder, inside, files in os.walk(path):
                inside[:] = [d for d in inside if not d.startswith((".", "$"))]
                output.update(dict.fromkeys(Path(folder) / a for a in files if _is_photo(Path(a))))
        elif _is_photo(path):
            output[path] = None
    return list(output)


def _is_photo(path: Path) -> bool:
    return format_of(path) in IMAGE_FORMATS - {Format.SVG, Format.ICO, Format.ICNS}


def _open_item(path: Path, side: int) -> tuple[Image.Image, int, int]:
    from .image import open_item

    if format_of(path) == Format.RAW:
        image = open_item(path)
        return image, *image.size
    with Image.open(path) as open_one:
        width, height = open_one.size
        open_one.draft("RGB", (side * 2, side * 2))
        image = ImageOps.exif_transpose(open_one)
        return image.copy() if image is open_one else image, width, height


def _fingerprint(path: Path) -> Photo | None:
    from .image import _rgb

    try:
        data = path.stat()
        image, width, height = _open_item(path, 64)
        image = _rgb(image)
    except Exception:
        return None
    gray = np.asarray(image.convert("L").resize((9, 8), Image.Resampling.BOX), np.int16)
    bits = (gray[:, 1:] > gray[:, :-1]).ravel()
    color = np.asarray(image.resize((4, 4), Image.Resampling.BOX), np.int16).ravel()
    return Photo(path, width, height, data.st_size, data.st_mtime, int(np.packbits(bits).view(">u8")[0]), color)


def thumbnail(path: Path, side: int = 260) -> bytes:
    from .image import _rgb

    try:
        image = _rgb(_open_item(path, side)[0])
    except Exception:
        return b""
    image.thumbnail((side, side))
    memory = io.BytesIO()
    image.save(memory, "JPEG", quality=85)
    return memory.getvalue()


def search(paths: list[Path], on_progress: Callable[[int, int], None] | None = None) -> tuple[list[list[Photo]], int]:
    files = _candidate_ones(paths)
    task = current_task()
    photos: list[Photo] = []
    with ThreadPoolExecutor(min(6, os.cpu_count() or 2)) as group:
        for n, photo in enumerate(group.map(_fingerprint, files), 1):
            if task.was_cancelled:
                group.shutdown(wait=False, cancel_futures=True)
            task.verify()
            if photo is not None:
                photos.append(photo)
            if on_progress and (n % 20 == 0 or n == len(files)):
                on_progress(n, len(files))
    photos.sort(key=lambda f: (-f.width * f.height, -f.weight, f.date_text))
    if len(photos) < 2:
        return [], len(files)
    fingerprints = np.array([f.fingerprint for f in photos], np.uint64)
    colors = np.stack([f.color for f in photos])
    free_ones = np.ones(len(photos), bool)
    groups = []
    for i in range(len(photos)):
        if not free_ones[i]:
            continue
        free_ones[i] = False
        near = np.flatnonzero(free_ones & (np.bitwise_count(fingerprints ^ fingerprints[i]) <= 6))
        near = near[np.abs(colors[near] - colors[i]).mean(axis=1) < 9]
        if len(near):
            free_ones[near] = False
            groups.append([photos[i], *(photos[k] for k in near)])
    groups.sort(key=lambda g: -sum(f.weight for f in g[1:]))
    return groups, len(files)
