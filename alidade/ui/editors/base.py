from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ...actions import Action, Variant
from ...config import Config
from ...processes import ConversionError, explain
from ..controls import Button, Scroll
from .. import dialogs, motion, themes
from ..styles import sheet


def to_qimage(image: Image.Image) -> QImage:
    rgba = image.convert("RGBA")
    return QImage(rgba.tobytes(), rgba.width, rgba.height, rgba.width * 4, QImage.Format.Format_RGBA8888).copy()


def label(text: str, name: str = "secondary") -> QLabel:
    output = QLabel(text)
    output.setObjectName(name)
    output.setWordWrap(True)
    return output


class Editor(QWidget):
    ready = Signal(object, object, object)
    _done = Signal(object, object)

    title = ""
    save_text = "Save a copy"
    close_text = "Cancel"

    def __init__(self, paths: list[Path], config: Config) -> None:
        super().__init__()
        self.paths, self.config = paths, config
        self.path = paths[0] if paths else Path()
        self.changes = False
        self._is_closed = False
        self.setObjectName("content")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.theme = themes.use(config)
        self.setStyleSheet(sheet(self.theme))
        self.setWindowTitle(f"{self.title} · {self.path.name}")
        self.resize(1080, 720)
        self.setMinimumSize(760, 520)
        self._done.connect(self._receive)
        outside = QVBoxLayout(self)
        outside.setContentsMargins(16, 16, 16, 14)
        outside.setSpacing(12)
        body = QHBoxLayout()
        body.setSpacing(16)
        self.center = QVBoxLayout()
        body.addLayout(self.center, 1)
        side = QWidget()
        side.setFixedWidth(270)
        self.panel = QVBoxLayout(side)
        self.panel.setContentsMargins(0, 0, 0, 0)
        self.panel.setSpacing(9)
        self.panel.addWidget(label(self.title, "pageTitle"))
        area_rect = Scroll()
        area_rect.setWidgetResizable(True)
        area_rect.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area_rect.setFixedWidth(284)
        area_rect.setWidget(side)
        body.addWidget(area_rect)
        outside.addLayout(body, 1)
        footer = QHBoxLayout()
        self.note = label("")
        footer.addWidget(self.note, 1)
        cancel = Button(self.close_text)
        cancel.clicked.connect(self.close)
        footer.addWidget(cancel)
        self.button = Button(self.save_text)
        self.button.setObjectName("primary")
        self.button.clicked.connect(self.save)
        footer.addWidget(self.button)
        outside.addLayout(footer)
        QShortcut(QKeySequence.StandardKey.Save, self, self.button.click)
        self.build()

    def build(self) -> None:
        raise NotImplementedError

    def save(self) -> None:
        raise NotImplementedError

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if QApplication.platformName() == "windows":
            themes.windows_title_bar(int(self.winId()), self.theme)

    def deliver(self, identifier: str, text: str, ext: str, function: Callable, suffix: str, engine: str = "internal", **options: object) -> None:
        action = Action(f"ed-{identifier}", text, "", "tool", ext, function, engine, suffix=suffix)
        self.changes = False
        self.ready.emit(action, Variant("", options), [self.path])
        self.close()

    def notify(self, text: str) -> None:
        self.note.setText(text)

    def in_background(self, do_it: Callable[[], object], after: Callable[[object], None]) -> None:
        def run_it() -> None:
            try:
                result: object = do_it()
            except Exception as e:
                result = ConversionError(explain(e, self.path))
            if not self._is_closed:
                try:
                    self._done.emit(after, result)
                except RuntimeError:
                    pass

        threading.Thread(target=run_it, daemon=True).start()

    def _receive(self, after: Callable, result: object) -> None:
        if self._is_closed:
            return
        if isinstance(result, ConversionError):
            self.failure(str(result))
        else:
            after(result)

    def failure(self, text: str) -> None:
        self.notify(text)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        if self.changes and not dialogs.ask(self, self.title, "Leave without saving?", "What you've done here will be lost.", "Leave", "Stay", danger=True):
            event.ignore()
            return
        self._is_closed = True
        super().closeEvent(event)


class Area:
    def __init__(self, box: QRectF, image: QPixmap | None = None, datum_value: object = None) -> None:
        self.box, self.image, self.datum_value = box, image, datum_value


class Canvas(QWidget):
    changed = Signal()
    chosen = Signal()
    zoomed = Signal()

    def __init__(self, create_areas: bool = True) -> None:
        super().__init__()
        self.map_view: QPixmap | None = None
        self.areas: list[Area] = []
        self.current = -1
        self.create_areas = create_areas
        self.notice = "Opening…"
        self.paint_area: Callable[[QPainter, Area, QRectF], None] | None = None
        self._gesture: tuple[str, QPointF, QRectF] | None = None
        self.zoom, self.middle = 1.0, QPointF(0.5, 0.5)
        self._hand: tuple[QPointF, QPointF] | None = None
        self._closer = motion.Closer(self, self.zoom_to)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(320, 240)

    @motion.softly(ms=motion.QUICK)
    def put(self, map_view: QPixmap | None, areas: list[Area] | None = None, notice: str = "") -> None:
        self._closer.stop()
        self.map_view, self.notice, self.current = map_view, notice, -1
        self.zoom_to(1.0)
        if areas is not None:
            self.areas = areas
        self.update()

    @property
    def frame(self) -> QRectF:
        if self.map_view is None:
            return QRectF()
        size_value = self.map_view.size().toSizeF().scaled(self.size().toSizeF(), Qt.AspectRatioMode.KeepAspectRatio)
        width, height = size_value.width() * self.zoom, size_value.height() * self.zoom
        return QRectF(self.width() / 2 - self.middle.x() * width, self.height() / 2 - self.middle.y() * height, width, height)

    @property
    def scale(self) -> float:
        return self.frame.width() / self.map_view.width() if self.map_view and self.map_view.width() else 1.0

    def to_image(self, p: QPointF) -> QPointF:
        frame = self.frame
        x = min(max(p.x(), frame.left()), frame.right())
        y = min(max(p.y(), frame.top()), frame.bottom())
        return QPointF((x - frame.x()) / self.scale, (y - frame.y()) / self.scale)

    def to_screen(self, box: QRectF) -> QRectF:
        frame, e = self.frame, self.scale
        return QRectF(frame.x() + box.x() * e, frame.y() + box.y() * e, box.width() * e, box.height() * e)

    def closer(self, times: float, around: QPointF | None = None) -> None:
        self._closer.to(self.zoom, min(8.0, max(1.0, self._closer.aim(self.zoom) * times)), around)

    def zoom_to(self, zoom: float, around: QPointF | None = None) -> None:
        around = around or self.rect().toRectF().center()
        before = self.frame
        fixed = QPointF((around.x() - before.x()) / before.width(), (around.y() - before.y()) / before.height()) if before.width() else self.middle
        self.zoom = min(8.0, max(1.0, zoom))
        if self.zoom < 1.01:
            self.zoom, self.middle = 1.0, QPointF(0.5, 0.5)
        elif (now := self.frame).width():
            self._center_on(QPointF(fixed.x() - (around.x() - self.width() / 2) / now.width(), fixed.y() - (around.y() - self.height() / 2) / now.height()))
        self.zoomed.emit()
        self.update()

    def _center_on(self, middle: QPointF) -> None:
        frame = self.frame

        def limit(value: float, visible: float, whole: float) -> float:
            half = visible / whole / 2 if whole else 0.5
            return 0.5 if half >= 0.5 else min(max(value, half), 1 - half)

        self.middle = QPointF(limit(middle.x(), self.width(), frame.width()), limit(middle.y(), self.height(), frame.height()))
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._center_on(self.middle)

    def wheelEvent(self, event) -> None:
        if self.map_view is None or not event.angleDelta().y():
            return
        self.closer(1.0015 ** event.angleDelta().y(), event.position())

    def _touched(self, point: QPointF) -> tuple[int, str]:
        if 0 <= self.current < len(self.areas):
            box = self.to_screen(self.areas[self.current].box)
            for name, corner in (("nw", box.topLeft()), ("ne", box.topRight()), ("sw", box.bottomLeft()), ("se", box.bottomRight())):
                if (corner - point).manhattanLength() < 14:
                    return self.current, name
        for i in range(len(self.areas) - 1, -1, -1):
            if self.to_screen(self.areas[i].box).adjusted(-2, -2, 2, 2).contains(point):
                return i, "move"
        return -1, ""

    def mousePressEvent(self, event) -> None:
        if self.map_view is None:
            return
        point = event.position()
        i, part = self._touched(point)
        if event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton) or i < 0 and not self.create_areas and self.zoom > 1:
            self._hand = (point, QPointF(self.middle))
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        if event.button() != Qt.MouseButton.LeftButton:
            return
        where = self.to_image(point)
        if i < 0 and self.create_areas and self.frame.contains(point):
            self.areas.append(Area(QRectF(where, where)))
            i, part = len(self.areas) - 1, "new"
        self.current = i
        self._gesture = (part, where, QRectF(self.areas[i].box)) if i >= 0 else None
        self.chosen.emit()
        self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._hand is not None:
            start, middle = self._hand
            moved, frame = event.position() - start, self.frame
            self._center_on(middle - QPointF(moved.x() / frame.width(), moved.y() / frame.height()))
            return
        if self._gesture is None:
            part = self._touched(event.position())[1]
            self.setCursor({"nw": Qt.CursorShape.SizeFDiagCursor, "se": Qt.CursorShape.SizeFDiagCursor, "ne": Qt.CursorShape.SizeBDiagCursor,
                            "sw": Qt.CursorShape.SizeBDiagCursor, "move": Qt.CursorShape.SizeAllCursor}.get(
                part, Qt.CursorShape.CrossCursor if self.create_areas else Qt.CursorShape.OpenHandCursor if self.zoom > 1 else Qt.CursorShape.ArrowCursor))
            return
        part, start_at, before = self._gesture
        area_rect, now = self.areas[self.current], self.to_image(event.position())
        if part == "new":
            area_rect.box = QRectF(start_at, now).normalized()
        elif part == "move":
            area_rect.box = self._inside(before.translated(now - start_at))
        else:
            pinned_one = {"nw": before.bottomRight(), "ne": before.bottomLeft(), "sw": before.topRight(), "se": before.topLeft()}[part]
            box = QRectF(pinned_one, now).normalized()
            if area_rect.image is not None:
                width = max(12.0, box.width())
                height = width * before.height() / before.width()
                box = QRectF(pinned_one.x() if now.x() >= pinned_one.x() else pinned_one.x() - width, pinned_one.y() if now.y() >= pinned_one.y() else pinned_one.y() - height, width, height)
            area_rect.box = box
        self.changed.emit()
        self.update()

    def mouseReleaseEvent(self, _event) -> None:
        if self._hand is not None:
            self._hand = None
            self.unsetCursor()
        if self._gesture is None:
            return
        part, self._gesture = self._gesture[0], None
        if part == "new" and min(self.areas[-1].box.width(), self.areas[-1].box.height()) * self.scale < 5:
            self.areas.pop()
            self.current = -1
        self.changed.emit()
        self.chosen.emit()
        self.update()

    def _inside(self, box: QRectF) -> QRectF:
        x = min(max(box.x(), 0.0), max(0.0, self.map_view.width() - box.width()))
        y = min(max(box.y(), 0.0), max(0.0, self.map_view.height() - box.height()))
        return QRectF(x, y, box.width(), box.height())

    def take_away(self) -> None:
        if 0 <= self.current < len(self.areas):
            del self.areas[self.current]
            self.current = -1
            self.changed.emit()
            self.chosen.emit()
            self.update()

    def keyPressEvent(self, event) -> None:
        key_name = event.key()
        if key_name in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.take_away()
        elif 0 <= self.current < len(self.areas) and key_name in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            step = (10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1) / self.scale
            dx = {Qt.Key.Key_Left: -step, Qt.Key.Key_Right: step}.get(key_name, 0)
            dy = {Qt.Key.Key_Up: -step, Qt.Key.Key_Down: step}.get(key_name, 0)
            self.areas[self.current].box = self._inside(self.areas[self.current].box.translated(dx, dy))
            self.changed.emit()
            self.update()
        elif key_name in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.closer(1.25)
        elif key_name == Qt.Key.Key_Minus:
            self.closer(1 / 1.25)
        elif key_name == Qt.Key.Key_0:
            self.closer(0)
        else:
            super().keyPressEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        if self.map_view is None:
            p.setPen(QColor(themes.current().soft))
            p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), self.notice)
            return
        p.drawPixmap(self.frame, self.map_view, QRectF(self.map_view.rect()))
        for i, area_rect in enumerate(self.areas):
            box = self.to_screen(area_rect.box)
            if self.paint_area is not None:
                self.paint_area(p, area_rect, box)
            elif area_rect.image is not None:
                p.drawPixmap(box, area_rect.image, QRectF(area_rect.image.rect()))
            if i == self.current:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(themes.current().mark), 1.6))
                p.drawRect(box)
                p.setBrush(QColor("#ffffff"))
                for corner in (box.topLeft(), box.topRight(), box.bottomLeft(), box.bottomRight()):
                    p.drawEllipse(corner, 4.5, 4.5)


class ZoomBar(QWidget):
    def __init__(self, canvas: Canvas) -> None:
        super().__init__()
        self.canvas = canvas
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.out, self.whole, self.closer = Button("−"), Button("100%"), Button("+")
        for button, name, do_it in ((self.out, "Zoom out", lambda: canvas.closer(1 / 1.4)), (self.whole, "See the whole page", lambda: canvas.closer(0)),
                                    (self.closer, "Zoom in", lambda: canvas.closer(1.4))):
            button.setAccessibleName(name)
            button.setToolTip(name)
            button.clicked.connect(lambda _=False, h=do_it: h())
            row.addWidget(button)
        self.whole.setMinimumWidth(74)
        canvas.zoomed.connect(self._view)
        self._view()

    def _view(self) -> None:
        there_is = self.canvas.map_view is not None
        self.whole.setText(f"{round(self.canvas.zoom * 100)}%")
        self.out.setEnabled(there_is and self.canvas.zoom > 1)
        self.whole.setEnabled(there_is and self.canvas.zoom > 1)
        self.closer.setEnabled(there_is and self.canvas.zoom < 8)


class Pager(QWidget):
    was_changed = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.total, self.page = 1, 0
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch(1)
        self.before, self.text, self.after = Button("‹"), QLabel(), Button("›")
        self.before.setAccessibleName("Previous page")
        self.after.setAccessibleName("Next page")
        self.before.clicked.connect(lambda: self.go(self.page - 1))
        self.after.clicked.connect(lambda: self.go(self.page + 1))
        for w in (self.before, self.text, self.after):
            row.addWidget(w)
        row.addStretch(1)
        self.put(1)

    def put(self, total: int) -> None:
        self.total = total
        self.setVisible(total > 1)
        self._view()

    def go(self, page: int) -> None:
        if 0 <= page < self.total and page != self.page:
            self.page = page
            self._view()
            self.was_changed.emit(page)

    def _view(self) -> None:
        self.text.setText(f"Page {self.page + 1} of {self.total}")
        self.before.setEnabled(self.page > 0)
        self.after.setEnabled(self.page < self.total - 1)


def pdf_page(document, n: int, side: int = 1700) -> tuple[QPixmap, float]:
    import pymupdf

    page = document[n]
    zoom = min(3.0, side / max(page.rect.width, page.rect.height, 1))
    map_view = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    image = QImage(map_view.samples, map_view.w, map_view.h, map_view.stride, QImage.Format.Format_RGB888).copy()
    return QPixmap.fromImage(image), zoom
