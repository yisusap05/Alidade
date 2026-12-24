from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage, QPixmap

from ..config import Config
from ..processes import explain
from ..kinds import (
    TARGETS_BY_SOURCE, FORMATS_3D, AUDIO_FORMATS, FONT_FORMATS, IMAGE_FORMATS, DRAWING_FORMATS, VIDEO_FORMATS, Format, Request,
    format_of,
)

SMALL_SIZE, LARGE = 300, 1700
_SAVED_ONES = {SMALL_SIZE: 160, LARGE: 5}
_REST = 1.5
_TEXT = 150_000
_AS_TEXT = {"txt", "md", "csv", "tsv", "json", "jsonl", "xml", "yaml", "toml", "sql", "srt", "vtt", "ass", "lrc", "tex", "rst", "org", "adoc", "html",
               "kml", "geojson", "gpx", "py", "js", "ts", "css", "java", "c", "cpp", "cs", "go", "rs", "sh", "ps1", "bat", "ini", "log", "url"}
_BOOKS = {"epub", "fb2", "mobi", "cbz", "xps", "dwfx"}


def size_value(byte_count: float) -> str:
    for unit in ("B", "KB", "MB"):
        if byte_count < 1000:
            return f"{byte_count:.0f} {unit}" if byte_count >= 10 or unit == "B" else f"{byte_count:.1f} {unit}"
        byte_count /= 1000
    return f"{byte_count:.1f} GB"


def weight(path: Path) -> str:
    try:
        return "Folder" if path.is_dir() else size_value(path.stat().st_size)
    except OSError:
        return ""


def has_preview(path: Path) -> str:
    if path.is_dir():
        return ""
    fmt, extension = format_of(path), path.suffix.lower().lstrip(".")
    if fmt == Format.PDF or fmt in IMAGE_FORMATS | VIDEO_FORMATS | DRAWING_FORMATS | FORMATS_3D | FONT_FORMATS:
        return "yes"
    if extension in _AS_TEXT or extension in _BOOKS:
        return "yes"
    return "ask" if fmt and fmt not in AUDIO_FORMATS and Format.PDF in TARGETS_BY_SOURCE.get(fmt, []) else ""


class Previews(QObject):
    measurement = Signal(object, int, str)
    listing = Signal(object, int, int)
    failure = Signal(object, str)

    def __init__(self, config: Config, parent_item: QObject | None = None) -> None:
        super().__init__(parent_item)
        self.config = config
        self.pages: dict[Path, int] = {}
        self.notes: dict[Path, str] = {}
        self._maps: dict[int, OrderedDict[tuple[Path, int], QPixmap]] = {SMALL_SIZE: OrderedDict(), LARGE: OrderedDict()}
        self._requests_made: list[tuple[Path, int, int]] = []
        self._bad_items: set[tuple[Path, int, int]] = set()
        self._allowed: set[Path] = set()
        self._lock = threading.Condition()
        self._thread: threading.Thread | None = None
        self._arrives.connect(self._receive)
        self._count_of.connect(self._count_items)

    _arrives = Signal(object, int, int, object)
    _count_of = Signal(object, int, str)

    def view(self, path: Path, page: int = 0, side: int = SMALL_SIZE) -> QPixmap | None:
        saved_ones = self._maps[side]
        if (map_view := saved_ones.get((path, page))) is not None:
            saved_ones.move_to_end((path, page))
            return map_view
        requested = (path, page, side)
        if requested in self._bad_items or not (has_preview(path) == "yes" or path in self._allowed):
            return None
        with self._lock:
            if requested in self._requests_made:
                self._requests_made.remove(requested)
            self._requests_made.append(requested)
            del self._requests_made[:-60]
            if self._thread is None:
                self._thread = threading.Thread(target=self._draw, daemon=True, name="previews")
                self._thread.start()
            self._lock.notify()
        return None

    def allow(self, path: Path) -> None:
        self._allowed.add(path)
        self._bad_items = {p for p in self._bad_items if p[0] != path}

    def drawing_now(self, path: Path) -> bool:
        return not any(m[0] == path for m in self._bad_items) and (has_preview(path) == "yes" or path in self._allowed)

    def forget(self, path: Path | None = None) -> None:
        with self._lock:
            self._requests_made = [p for p in self._requests_made if path and p[0] != path]
        for saved_ones in self._maps.values():
            for key in [c for c in saved_ones if path is None or c[0] == path]:
                del saved_ones[key]
        self._bad_items = {p for p in self._bad_items if path and p[0] != path}
        for d in (self.pages, self.notes):
            d.pop(path, None) if path else d.clear()

    def _count_items(self, path: Path, how_many: int, note: str) -> None:
        self.pages[path], self.notes[path] = how_many, note
        self.measurement.emit(path, how_many, note)

    def _receive(self, path: Path, page: int, side: int, image: object) -> None:
        if isinstance(image, QImage) and not image.isNull():
            saved_ones = self._maps[side]
            saved_ones[path, page] = QPixmap.fromImage(image)
            while len(saved_ones) > _SAVED_ONES[side]:
                saved_ones.popitem(last=False)
        else:
            self._bad_items.add((path, page, side))
            if page == 0:
                self.failure.emit(path, str(image or ""))
        self.listing.emit(path, page, side)

    def _draw(self) -> None:
        open_files: dict[Path, object] = {}
        workshop = ""
        try:
            while True:
                with self._lock:
                    if not self._requests_made and not self._lock.wait_for(lambda: bool(self._requests_made), _REST):
                        self._thread = None
                        return
                    path, page, side = self._requests_made.pop()
                try:
                    if path not in open_files:
                        workshop = workshop or tempfile.mkdtemp(prefix="alidade-preview-")
                        while len(open_files) >= 3:
                            self._close_it(open_files.pop(next(iter(open_files))))
                        open_files[path] = font = _open_item(path, Path(workshop), self.config)
                        self._count_of.emit(path, _how_many(font), _note(path, font))
                    image: object = _page(open_files[path], page, side)
                except Exception as e:
                    image = explain(e, path) if not isinstance(e, ValueError) else str(e)
                self._arrives.emit(path, page, side, image)
        except RuntimeError:
            pass
        finally:
            for font in open_files.values():
                self._close_it(font)
            if workshop:
                shutil.rmtree(workshop, ignore_errors=True)

    @staticmethod
    def _close_it(font: object) -> None:
        if hasattr(font, "close"):
            font.close()


def _open_item(path: Path, workshop: Path, config: Config) -> object:
    import pymupdf

    fmt, extension = format_of(path), path.suffix.lower().lstrip(".")
    if fmt == Format.PDF or extension in _BOOKS:
        document = pymupdf.open(path, filetype="xps") if extension == "dwfx" else pymupdf.open(path)
        if document.needs_pass:
            document.close()
            raise ValueError("It's locked with a password")
        return document
    if fmt in IMAGE_FORMATS:
        from ..tools import image

        photo = image.open_item(path)
        measurements_list = photo.size
        photo.thumbnail((LARGE, LARGE))
        photo = photo.convert("RGBA")
        output = QImage(photo.tobytes(), photo.width, photo.height, photo.width * 4, QImage.Format.Format_RGBA8888).copy()
        output.setText("measurements_list", f"{measurements_list[0]} × {measurements_list[1]}")
        return output
    if fmt in VIDEO_FORMATS:
        from ..tools import media

        for moment in ("1", "0"):
            done = subprocess.run(
                [media._ffmpeg(), "-v", "error", "-ss", moment, "-i", str(path), "-frames:v", "1", "-vf", "scale='min(1700,iw)':-2",
                 "-f", "image2pipe", "-c:v", "png", "-"], capture_output=True, timeout=40, creationflags=0x08000000)
            if done.stdout:
                return QImage.fromData(done.stdout)
        raise ValueError("No preview for this video")
    if extension in _AS_TEXT:
        with path.open("rb") as f:
            raw_data = f.read(_TEXT)
        text = raw_data.decode("utf-8-sig", "replace") if b"\0" not in raw_data[:200] else raw_data.decode("utf-16", "replace")
        document = pymupdf.open(stream=text.encode() or b" ", filetype="txt")
        document.layout(width=595, height=842, fontsize=10)
        return document
    from ..converters import convert

    target = Format.PDF if Format.PDF in TARGETS_BY_SOURCE.get(fmt, []) else Format.PNG
    output_ = workshop / f"{abs(hash(path))}.{target.value}"
    done_ = convert(Request(path, output_, fmt, target), config)
    if not done_.ok:
        raise ValueError(done_.error or "No preview for this file")
    return pymupdf.open(output_) if target == Format.PDF else QImage(str(output_))


def _how_many(font: object) -> int:
    return 1 if isinstance(font, QImage) else len(font)


def _note(path: Path, font: object) -> str:
    if isinstance(font, QImage):
        return font.text("measurements_list") or weight(path)
    n = _how_many(font)
    return f"{n} page{'s' if n != 1 else ''}" if format_of(path) not in DRAWING_FORMATS and path.suffix.lower().lstrip(".") not in _AS_TEXT else weight(path)


def _page(font: object, n: int, side: int) -> QImage:
    from PySide6.QtCore import Qt

    if isinstance(font, QImage):
        if max(font.width(), font.height()) <= side:
            return font
        return font.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    import pymupdf

    sheet = font[n]
    zoom = min(4.0, side / max(sheet.rect.width, sheet.rect.height, 1))
    map_view = sheet.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    return QImage(map_view.samples, map_view.w, map_view.h, map_view.stride, QImage.Format.Format_RGB888).copy()
