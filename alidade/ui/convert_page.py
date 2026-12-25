from __future__ import annotations

import copy
import os
import subprocess
import threading
from contextlib import nullcontext
from pathlib import Path

from PySide6.QtCore import QByteArray, QMimeData, QPointF, QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QDrag, QFontMetricsF, QGuiApplication, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from .. import SLOGAN, format_request, phrases, recipes, web
from ..actions import (
    FOLDER, Action, Page, ActionResult, Work, Variant, output_extension, common_family, available_engines, name,
    pages_for, all_for,
)
from ..processes import Cancelled
from ..kinds import format_of
from .controls import Button, Choice, Menu, Progress, Scroll
from . import motion, themes
from .previews import LARGE, SMALL_SIZE, Previews, weight, has_preview
from .widgets import ICONS, Flow, Switch, choose_files, label, font, empty_out

_MIME = "application/x-alidade-action"
_FORMATS, _TOOLS = 5, 6
_WHAT_IS = {"pdf": "PDF", "image": "photo", "video": "video", "audio": "audio", "document": "document", "drawing": "drawing", "folder": "folder",
           "book": "book", "mail": "email", "3d": "3D model", "map": "map", "font": "font", "data": "data file", "file": "archive", "subtitles": "subtitle file"}


def show_in_folder(path: Path) -> None:
    explorer = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "explorer.exe"
    subprocess.Popen(f'"{explorer}" /select,"{path}"')


def _paint_sheet(p: QPainter, box: QRectF, map_view: QPixmap, radius: float = 3) -> None:
    route = QPainterPath()
    route.addRoundedRect(box, radius, radius)
    p.save()
    p.setClipPath(route)
    p.fillRect(box, QColor("#ffffff"))
    p.drawPixmap(box, map_view, QRectF(map_view.rect()))
    p.restore()
    if themes.current().light:
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(themes.current().line), 1))
        p.drawPath(route)


def _fit_in(width: float, height: float, box: QRectF) -> QRectF:
    k = min(box.width() / max(1, width), box.height() / max(1, height))
    return QRectF(box.center().x() - width * k / 2, box.center().y() - height * k / 2, width * k, height * k)


class Sheets(QWidget):
    chosen = Signal(int)
    open_one = Signal(int)

    def __init__(self, previews: Previews) -> None:
        super().__init__()
        self.previews = previews
        self.path: Path | None = None
        self.total = self.current = 0
        self.ratio_value = 1.29
        self._on_top = -1
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Pages")

    @property
    def step(self) -> int:
        return self._height + 14

    @property
    def _height(self) -> int:
        return round(min(190.0, 140 * self.ratio_value))

    def put(self, path: Path | None, total: int) -> None:
        if path != self.path:
            self.current = 0
        self.path, self.total = path, total
        self.setFixedHeight(max(1, total * self.step + 24))
        self.update()

    def go(self, n: int) -> None:
        if 0 <= n < self.total and n != self.current:
            self.current = n
            self.update()
            self.chosen.emit(n)

    def box(self, n: int) -> QRectF:
        return QRectF(40, 18 + n * self.step, 140, self._height)

    def _at(self, y: float) -> int:
        n = int((y - 11) // self.step)
        return n if 0 <= n < self.total else -1

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.go(self._at(event.position().y()))

    def mouseDoubleClickEvent(self, event) -> None:
        if (n := self._at(event.position().y())) >= 0:
            self.open_one.emit(n)

    def mouseMoveEvent(self, event) -> None:
        if (n := self._at(event.position().y())) != self._on_top:
            self._on_top = n
            self.update()

    def leaveEvent(self, _event) -> None:
        self._on_top = -1
        self.update()

    def keyPressEvent(self, event) -> None:
        jump = {Qt.Key.Key_Down: 1, Qt.Key.Key_Right: 1, Qt.Key.Key_PageDown: 1, Qt.Key.Key_Up: -1, Qt.Key.Key_Left: -1, Qt.Key.Key_PageUp: -1}
        if event.key() in jump:
            self.go(self.current + jump[event.key()])
        elif event.key() == Qt.Key.Key_Home:
            self.go(0)
        elif event.key() == Qt.Key.Key_End:
            self.go(self.total - 1)
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event) -> None:
        if self.path is None:
            return
        t = themes.current()
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        area_rect = event.rect()
        for n in range(max(0, int((area_rect.top() - 18) // self.step)), min(self.total, int(area_rect.bottom() // self.step) + 1)):
            box, chosen = self.box(n), n == self.current
            map_view = self.previews.view(self.path, n)
            p.setFont(font(14))
            p.setPen(QColor(t.accent if chosen else t.soft))
            p.drawText(QRectF(0, box.y(), 30, 20), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), str(n + 1))
            sheet = _fit_in(map_view.width(), map_view.height(), box) if map_view else box
            if map_view is not None:
                p.setOpacity(1.0 if chosen or n == self._on_top else 0.68)
                _paint_sheet(p, sheet, map_view)
                p.setOpacity(1.0)
            else:
                p.fillRect(sheet, QColor(t.height))
            if chosen:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(t.accent), 2))
                p.drawRoundedRect(sheet.adjusted(-4, -4, 4, 4), 5, 5)


class Paper(QWidget):
    pass_on = Signal(int)
    choose = Signal()
    prepare = Signal()
    wheel_steps = Signal()

    def __init__(self, previews: Previews) -> None:
        super().__init__()
        self.previews = previews
        self.path: Path | None = None
        self.page = 0
        self.ratio_value = 0.7
        self.releasing = False
        self.bare = True
        self._wheel_steps = 0
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setMinimumSize(260, 220)
        self.button = Button("Choose files…", self)
        self.button.setObjectName("primary")
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.clicked.connect(lambda: (self.choose if self.path is None else self.prepare).emit())

        self.tip_button = Button(self)
        self.tip_button.setObjectName("link")
        self.tip_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tip_button.clicked.connect(self.wheel_steps.emit)

    def put(self, path: Path | None, page: int = 0) -> None:
        self.path, self.page = path, page
        self._place()
        self.update()

    def _place(self) -> None:
        ask = self.path is not None and has_preview(self.path) == "ask" and not self.previews.drawing_now(self.path) \
            and self.previews.view(self.path) is None
        self.button.setText("Choose files…" if self.path is None else "Show a preview")
        self.button.setVisible(self.path is None or ask)
        self.button.adjustSize()
        self.button.move((self.width() - self.button.width()) // 2, self.height() // 2 + (64 if self.path is None else 92))
        c = self.previews.config
        self.tip_button.setText("Or drag files anywhere in Windows and shake the mouse: the wheel opens" if c.shake_enabled else
                           f"Or drag files anywhere in Windows holding {c.drag_modifier.capitalize()}: the wheel opens")
        self.tip_button.setVisible(self.path is None and c.keep_running and (c.shake_enabled or c.drag_enabled))
        self.tip_button.adjustSize()
        self.tip_button.move((self.width() - self.tip_button.width()) // 2, self.height() // 2 + 122)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place()

    def wheelEvent(self, event) -> None:
        self._wheel_steps += event.angleDelta().y()
        if abs(self._wheel_steps) >= 120:
            self.pass_on.emit(-1 if self._wheel_steps > 0 else 1)
            self._wheel_steps = 0

    def mouseDoubleClickEvent(self, _event) -> None:
        if self.path is None:
            self.choose.emit()
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.path)))

    def paintEvent(self, _event) -> None:
        t = themes.current()
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        box, middle = QRectF(self.rect()), QRectF(self.rect()).center()
        if self.releasing:
            p.setPen(QPen(QColor(t.accent), 2, Qt.PenStyle.DashLine))
            p.drawRoundedRect(box.adjusted(14, 14, -14, -14), 14, 14)
        if self.path is None:
            p.setPen(QColor(t.text))
            p.setFont(font(38, True, True))
            p.drawText(QRectF(0, middle.y() - 92, self.width(), 56), Qt.AlignmentFlag.AlignCenter, "Drop your files here")
            p.setPen(QColor(t.soft))
            p.setFont(font(17))
            p.drawText(QRectF(0, middle.y() - 26, self.width(), 60), int(Qt.AlignmentFlag.AlignHCenter | Qt.TextFlag.TextWordWrap),
                       "Documents, photos, videos, drawings, maps…\nYou'll see everything you can do with them.")
            if self.height() > 420:
                p.setFont(font(15, titles=True))
                p.drawText(box.adjusted(0, 0, 0, -30), int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom), SLOGAN)
            return
        inside = box.adjusted(56, 44, -56, -44) if self.width() > 520 else box.adjusted(18, 18, -18, -18)
        map_view = self.previews.view(self.path, self.page, LARGE) if self.previews.drawing_now(self.path) else None
        map_view = map_view or self.previews.view(self.path, self.page, SMALL_SIZE)
        self.bare = map_view is None
        if map_view is not None:
            measurement = QSize(map_view.size())
            sheet = _fit_in(measurement.width(), measurement.height(), inside)
            if max(measurement.width(), measurement.height()) > SMALL_SIZE and sheet.width() > measurement.width() * 1.5:
                sheet = _fit_in(measurement.width(), measurement.height(), QRectF(0, 0, measurement.width() * 1.5, measurement.height() * 1.5))
                sheet.moveCenter(middle)
            p.setBrush(Qt.BrushStyle.NoBrush)
            for i in range(16):
                p.setPen(QPen(QColor(0, 0, 0, round((20 if t.light else 34) * (1 - i / 16) ** 2)), 2))
                p.drawRoundedRect(sheet.adjusted(-i * 1.4, 3 - i, i * 1.4, 5 + i * 1.8), 5 + i, 5 + i)
            _paint_sheet(p, sheet, map_view, 4)
            return
        sheet = QRectF(middle.x() - 66, middle.y() - 118, 132, 164)
        p.setPen(QPen(QColor(t.line if not t.glass else t.soft), 1.4))
        p.setBrush(QColor(t.height))
        p.drawRoundedRect(sheet, 8, 8)
        folder = self.path.is_dir()
        p.setPen(QColor(t.accent))
        p.setFont(font(26, True))
        if folder:
            letter = font(48)
            letter.setFamilies(ICONS)
            p.setFont(letter)
        p.drawText(sheet, Qt.AlignmentFlag.AlignCenter, "\ue8b7" if folder else (self.path.suffix.lstrip(".").upper()[:6] or "FILE"))
        p.setPen(QColor(t.soft))
        p.setFont(font(15))
        text = "Preparing the preview…" if self.previews.drawing_now(self.path) else self.path.name
        p.drawText(QRectF(20, sheet.bottom() + 14, self.width() - 40, 26), Qt.AlignmentFlag.AlignCenter,
                   QFontMetricsF(p.font()).elidedText(text, Qt.TextElideMode.ElideMiddle, self.width() - 60))


class StripView(QWidget):
    changes_it = Signal()
    take_away = Signal(object)
    append_item = Signal()
    HEIGHT, CELL = 78, 206

    def __init__(self, previews: Previews) -> None:
        super().__init__()
        self.previews = previews
        self.paths: list[Path] = []
        self.selected: list[Path] = []
        self._anchor = 0
        self._on_top = -1
        self._tight: QPointF | None = None
        self.setMouseTracking(True)
        self.setFixedHeight(self.HEIGHT)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Your files")

    def measure_it(self) -> None:
        self.setFixedWidth(max(1, len(self.paths) * self.CELL + 86))
        self.update()

    def _box(self, n: int) -> QRectF:
        return QRectF(n * self.CELL + 1, 1, self.CELL - 12, self.HEIGHT - 2)

    def _close_it(self, n: int) -> QRectF:
        c = self._box(n)
        return QRectF(c.right() - 26, c.y() + 5, 21, 21)

    def _more(self) -> QRectF:
        return QRectF(len(self.paths) * self.CELL + 4, 12, 66, self.HEIGHT - 24)

    def _at(self, point: QPointF) -> int:
        n = int(point.x() // self.CELL)
        return n if 0 <= n < len(self.paths) and self._box(n).contains(point) else -1

    def choose(self, which_ones: list[Path]) -> None:
        wanted = set(which_ones)
        self.selected = [r for r in self.paths if r in wanted]
        self.update()
        self.changes_it.emit()

    def mousePressEvent(self, event) -> None:
        point, n = event.position(), self._at(event.position())
        if event.button() == Qt.MouseButton.MiddleButton and n >= 0:
            self.take_away.emit(self.paths[n])
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if n < 0:
            if self._more().contains(point):
                self.append_item.emit()
            return
        path = self.paths[n]
        if self._close_it(n).contains(point):
            self.take_away.emit(path)
            return
        self._tight = point
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            remaining = [r for r in self.selected if r != path] if path in self.selected else [*self.selected, path]
            self.choose(remaining or [path])
        elif event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            a, b = sorted((self._anchor, n))
            self.choose(self.paths[a:b + 1])
            return
        else:
            self.choose([path])
        self._anchor = n

    def mouseMoveEvent(self, event) -> None:
        n = self._at(event.position())
        if n != self._on_top:
            self._on_top = n
            self.setToolTip(str(self.paths[n]) if n >= 0 else "")
        self.setCursor(Qt.CursorShape.PointingHandCursor if n >= 0 or self._more().contains(event.position()) else Qt.CursorShape.ArrowCursor)
        self.update()

    def leaveEvent(self, _event) -> None:
        self._on_top = -1
        self.update()

    def keyPressEvent(self, event) -> None:
        if not self.paths:
            return
        current = self.paths.index(self.selected[0]) if self.selected else 0
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            n = min(len(self.paths) - 1, max(0, current + (1 if event.key() == Qt.Key.Key_Right else -1)))
            self._anchor = n
            self.choose([self.paths[n]])
        elif event.key() == Qt.Key.Key_Delete:
            for path in list(self.selected):
                self.take_away.emit(path)
        elif event.key() == Qt.Key.Key_A and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.choose(list(self.paths))
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event) -> None:
        t = themes.current()
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        area_rect = QRectF(event.rect())
        radius = min(12, t.radius + 4)
        for n, path in enumerate(self.paths):
            box = self._box(n)
            if not box.intersects(area_rect):
                continue
            chosen = path in self.selected
            if chosen or n == self._on_top:
                background = QColor("#ffffff" if t.glass else t.height)
                background.setAlpha(46 if t.glass and chosen else 26 if t.glass else 255 if chosen else 130)
                p.setPen(QPen(QColor(t.accent), 1.4) if chosen else Qt.PenStyle.NoPen)
                p.setBrush(background)
                p.drawRoundedRect(box, radius, radius)
            spot = QRectF(box.x() + 11, box.y() + 12, 64, 52)
            map_view = self.previews.view(path)
            if map_view is not None:
                _paint_sheet(p, _fit_in(map_view.width(), map_view.height(), spot), map_view)
            else:
                p.setPen(QPen(QColor(t.line if not t.glass else t.soft), 1))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(spot.adjusted(6, 0, -6, 0), 4, 4)
                p.setPen(QColor(t.soft))
                caption_text = "Folder" if path.is_dir() else path.suffix.lstrip(".").upper()[:8]
                p.setFont(font(12 if len(caption_text) < 6 else 9, True))
                p.drawText(spot, Qt.AlignmentFlag.AlignCenter, caption_text)
            x, width = spot.right() + 11, box.right() - spot.right() - 20
            p.setFont(font(14, True))
            p.setPen(QColor(t.text))
            free = width - (16 if n == self._on_top else 0)
            p.drawText(QRectF(x, box.y() + 16, width, 22), int(Qt.AlignmentFlag.AlignVCenter),
                       QFontMetricsF(p.font()).elidedText(path.name, Qt.TextElideMode.ElideMiddle, free))
            p.setFont(font(13))
            p.setPen(QColor(t.soft))
            p.drawText(QRectF(x, box.y() + 38, width, 20), int(Qt.AlignmentFlag.AlignVCenter),
                       QFontMetricsF(p.font()).elidedText(self.previews.notes.get(path) or weight(path), Qt.TextElideMode.ElideRight, width))
            if n == self._on_top:
                p.setPen(QPen(QColor(t.soft), 1.5))
                c = self._close_it(n).center()
                p.drawLine(c + QPointF(-4, -4), c + QPointF(4, 4))
                p.drawLine(c + QPointF(-4, 4), c + QPointF(4, -4))
        p.setPen(QPen(QColor(t.accent), 1, Qt.PenStyle.DashLine))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(self._more(), radius, radius)
        p.setPen(QColor(t.accent))
        p.setFont(font(15))
        p.drawText(self._more(), Qt.AlignmentFlag.AlignCenter, "Add")


class Chip(Button):
    dragged = Signal(bool)

    def __init__(self, action: Action, style_text: str) -> None:
        super().__init__(name(action) + ("  ↓" if action.engine_missing else ""))
        self.action = action
        self.setObjectName(style_text)
        self.setCheckable(not action.editor)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(action.detail + (f"\nNeeds {action.engine}, which installs itself the first time." if action.engine_missing else ""))
        self._start_at: QPointF | None = None

    def mousePressEvent(self, event) -> None:
        self._start_at = event.position()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._start_at is None or (event.position() - self._start_at).manhattanLength() < 14 or not event.buttons() & Qt.MouseButton.LeftButton:
            super().mouseMoveEvent(event)
            return
        self._start_at = None
        self.setDown(False)
        data = QMimeData()
        data.setData(_MIME, QByteArray(self.action.id.encode()))
        drag = QDrag(self)
        drag.setMimeData(data)
        drag.setPixmap(self.grab())
        self.dragged.emit(True)
        drag.exec(Qt.DropAction.CopyAction)
        self.dragged.emit(False)


class Drawer(QFrame):
    is_closed = Signal()

    def __init__(self, page: ConvertPage) -> None:
        super().__init__(page)
        self.page = page
        self.setObjectName("drawer")
        box = QVBoxLayout(self)
        box.setContentsMargins(40, 28, 40, 24)
        box.setSpacing(10)
        top = QHBoxLayout()
        self.title = label("", "pageTitle", False)
        top.addWidget(self.title, 1)
        close_it = Button("Close")
        close_it.setObjectName("link")
        close_it.setCursor(Qt.CursorShape.PointingHandCursor)
        close_it.clicked.connect(self.save)
        top.addWidget(close_it)
        box.addLayout(top)
        self.search_box = QLineEdit()
        self.search_box.setObjectName("search_box")
        self.search_box.setAccessibleName("Search the options")
        self.search_box.textChanged.connect(lambda _t: self.pad())
        self.search_box.returnPressed.connect(self._first_one)
        box.addWidget(self.search_box)
        area_rect = Scroll()
        area_rect.setWidgetResizable(True)
        area_rect.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inside = QWidget()
        self.listing = QVBoxLayout(inside)
        self.listing.setContentsMargins(0, 8, 10, 8)
        self.listing.setSpacing(0)
        area_rect.setWidget(inside)
        box.addWidget(area_rect, 1)
        bottom = QHBoxLayout()
        bottom.addWidget(label("Drag your favorites to the main panel, or right-click them."), 1)
        self.button = Button()
        self.button.setObjectName("bigButton")
        self.button.setMinimumWidth(238)
        self.button.clicked.connect(lambda: (self.save(), page.convert()))
        bottom.addWidget(self.button)
        box.addLayout(bottom)
        self.chips: list[Chip] = []
        self.hide()

    def _spot(self) -> QRect:
        parent_item = self.parentWidget()
        width = min(parent_item.width(), max(620, round(parent_item.width() * 0.56)))
        return QRect(parent_item.width() - width, 0, width, parent_item.height())

    def open_item(self, text: str = "") -> None:
        self.search_box.setText(text)
        self.pad()
        spot = self._spot()
        with motion.swap(self.page, (spot.width(), 0), motion.SLOW, spot):
            self.setGeometry(spot)
            self.raise_()
            self.show()
        self.search_box.setFocus()

    def save(self) -> None:
        with motion.swap(self.page, (self.width(), 0), piece=self.geometry(), leaving=True):
            self.hide()
        self.is_closed.emit()

    def reposition(self) -> None:
        if self.isVisible():
            self.setGeometry(self._spot())

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.save()
        else:
            super().keyPressEvent(event)

    def _first_one(self) -> None:
        if self.search_box.text().strip() and self.chips:
            self.chips[0].click()

    def pad(self) -> None:
        page, text = self.page, self.search_box.text().strip()
        empty_out(self.listing)
        self.chips = []
        n = len(page.all_ones)
        self.title.setText(f"Everything for {page.what_is()}")
        self.search_box.setPlaceholderText(f"Search {n} options, or type what you need")
        groups = [Page("Convert to" if g.title == "Convert" else g.title, g.actions) for g in page.groups if g.title != "Favorites"]
        if text:
            seeks = text.lower()
            groups = [Page(g.title, tuple(a for a in g.actions if seeks in f"{name(a)} {a.label} {a.detail} {g.title}".lower())) for g in groups]
            phrase = phrases.as_action(text, page.selected, page.config) if len(text) > 2 else None
            if phrase is not None and (len(phrase.steps) > 1 or phrase.steps[0]["label"]):
                groups.insert(0, Page("What you typed", (phrase,)))
        elif presets := page.presets():
            groups.insert(1, Page("Presets", tuple(presets)))
        for group in groups:
            if not group.actions:
                continue
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 14, 0, 14)
            line.setSpacing(14)
            caption_text = label(group.title, "group")
            caption_text.setFixedWidth(126)
            line.addWidget(caption_text, 0, Qt.AlignmentFlag.AlignTop)
            gap = QWidget()
            flow = Flow(gap)
            for action in group.actions:
                chip = Chip(action, "chip")
                chip.setChecked(page.put_on(action))
                chip.clicked.connect(lambda _=False, a=action: self._choose(a))
                chip.dragged.connect(lambda va: self.setVisible(not va))
                chip.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                chip.customContextMenuRequested.connect(lambda _p, a=action: page.menu_of(a))
                flow.addWidget(chip)
                self.chips.append(chip)
            line.addWidget(gap, 1)
            self.listing.addWidget(row)
            rule = QFrame()
            rule.setObjectName("rule")
            self.listing.addWidget(rule)
        if not self.chips and (typing := phrases.unfinished(text, page.selected, page.config)) is not None:
            self.listing.addWidget(label(f"Keep typing. So far: {typing.detail}" if typing.detail else "Keep typing…"))
        elif not self.chips:
            self.listing.addWidget(label("Nothing matches. Try with fewer words, or with a format: “pdf”."))
            if extensions := [e for e in dict.fromkeys(format_request.clean(r.suffix) for r in page.selected) if e][:3]:
                self.listing.addWidget(page.request_link(extensions, text[:40]), 0, Qt.AlignmentFlag.AlignLeft)
        self.listing.addStretch(1)
        self.mark_it()

    def mark_it(self) -> None:
        for chip in self.chips:
            chip.setChecked(self.page.put_on(chip.action))
        self.button.setText(self.page.button.text())
        self.button.setEnabled(self.page.button.isEnabled())

    def _choose(self, action: Action) -> None:
        if action.editor:
            self.save()
        self.page.choose_action(action)


class ConvertPage(QWidget):
    _advance = Signal(int, float, int, int)
    _end = Signal(int, object)
    _installed = Signal(int, str)
    _brought = Signal(int, list, str)

    def __init__(self, main_window) -> None:
        super().__init__()
        self.main_window, self.config = main_window, main_window.config
        self.paths: list[Path] = []
        self.selected: list[Path] = []
        self.all_ones: list[Action] = []
        self.groups: list[Page] = []
        self.available_ones: set[str] = set()
        self.main_one: Action | None = None
        self.steps: list[Action] = []
        self.variants: dict[str, int] = {}
        self.work: Work | None = None
        self.result: ActionResult | None = None
        self._last: tuple[Action, Variant | None, list[Path]] | None = None
        self._series = 0
        self._stop = threading.Event()
        self._fetching = ""
        self._remotes: list[web.Remote] = []
        self._converted_ones: set[Path] = set()
        self.previews = Previews(self.config, self)
        self.setObjectName("seeThrough")
        self.setAcceptDrops(True)
        self._build()
        self.previews.measurement.connect(self._measurement)
        self.previews.listing.connect(self._view_ready)
        self.previews.failure.connect(lambda _r, _m: (self.paper._place(), self.paper.update()))
        self._advance.connect(self._on_progress)
        self._end.connect(self._on_done)
        self._installed.connect(self._on_installed)
        self._brought.connect(self._on_fetched)
        self._refresh()

    def _build(self) -> None:
        self.grid = grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)

        self.left = QFrame()
        self.left.setObjectName("left")
        self.left.setFixedWidth(204)
        box = QVBoxLayout(self.left)
        box.setContentsMargins(0, 4, 4, 4)
        self.sheets = Sheets(self.previews)
        self.sheets_area = Scroll()
        self.sheets_area.setWidgetResizable(True)
        self.sheets_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.sheets_area.setWidget(self.sheets)
        box.addWidget(self.sheets_area)
        self.sheets.chosen.connect(self._go_to_page)
        self.sheets.open_one.connect(lambda _n: self._organize())
        grid.addWidget(self.left, 0, 0)

        canvas_area = QFrame()
        canvas_area.setObjectName("canvas")
        box = QVBoxLayout(canvas_area)
        box.setContentsMargins(0, 0, 0, 0)
        self.paper = Paper(self.previews)
        self.paper.pass_on.connect(lambda jump: self.sheets.go(self.sheets.current + jump))
        self.paper.choose.connect(self.inspect_all)
        self.paper.wheel_steps.connect(lambda: self.main_window.go_to("Wheel"))
        self.paper.prepare.connect(self._prepare_view)
        box.addWidget(self.paper)
        grid.addWidget(canvas_area, 0, 1)

        self.bottom = QFrame()
        self.bottom.setObjectName("bottom")
        box = QHBoxLayout(self.bottom)
        box.setContentsMargins(20, 12, 12, 6)
        self.strip_view = StripView(self.previews)
        area_rect = Scroll()
        area_rect.setWidgetResizable(False)
        area_rect.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area_rect.setFixedHeight(StripView.HEIGHT + 14)
        area_rect.setWidget(self.strip_view)
        self.strip_area = area_rect
        box.addWidget(area_rect, 1)
        self.strip_view.changes_it.connect(self._choice_changes)
        self.strip_view.take_away.connect(self.take_away)
        self.strip_view.append_item.connect(self.inspect_all)
        grid.addWidget(self.bottom, 1, 0, 1, 2)

        self.right = QFrame()
        self.right.setObjectName("right")
        self.right.setFixedWidth(348)
        self.right.setAcceptDrops(True)
        grid.addWidget(self.right, 0, 2, 2, 1)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(0, 1)
        side = QVBoxLayout(self.right)
        side.setContentsMargins(28, 24, 18, 24)
        side.setSpacing(12)
        area_rect = Scroll()
        area_rect.setWidgetResizable(True)
        area_rect.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inside = QWidget()
        self.panel = QVBoxLayout(inside)
        self.panel.setContentsMargins(0, 0, 10, 0)
        self.panel.setSpacing(9)
        area_rect.setWidget(inside)
        side.addWidget(area_rect, 1)
        self.footer = QVBoxLayout()
        self.footer.setContentsMargins(0, 0, 10, 0)
        self.footer.setSpacing(9)
        side.addLayout(self.footer)

        self.notice = QFrame()
        self.notice.setObjectName("notice")
        box = QVBoxLayout(self.notice)
        box.setContentsMargins(14, 12, 14, 12)
        box.setSpacing(8)
        self.notice_title = label("", "")
        self.notice_title.setStyleSheet("font-weight: 600; font-size: 15px;")
        self.notice_text = label()
        self.notice_buttons = QWidget()
        self.notice_flow = Flow(self.notice_buttons, 7)
        for w in (self.notice_title, self.notice_text, self.notice_buttons):
            box.addWidget(w)
        self.footer.addWidget(self.notice)
        self.notice.hide()
        self.settings = QVBoxLayout()
        self.settings.setSpacing(6)
        self.footer.addLayout(self.settings)
        self.order = label()
        self.footer.addWidget(self.order)
        self.bar = Progress()
        self.bar.setTextVisible(False)
        self.footer.addWidget(self.bar)
        self.bar.hide()
        self.button = Button()
        self.button.setObjectName("bigButton")
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.clicked.connect(self._press)
        self.footer.addWidget(self.button)
        self.drawer = Drawer(self)

    def apply_theme(self, theme: themes.Theme) -> None:
        gap = 16 if theme.glass else 0
        self.grid.setContentsMargins(20 if gap else 0, 0, 20 if gap else 0, 18 if gap else 0)
        self.grid.setHorizontalSpacing(gap)
        self.grid.setVerticalSpacing(gap)
        if self.drawer.isVisible():
            self.drawer.pad()
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.drawer.reposition()

    def add_files(self, paths) -> None:
        new_ones = []
        for path in dict.fromkeys(map(Path, paths)):
            if path.exists():
                new_ones.append(path)
        if not new_ones:
            return
        self._converted_ones -= set(new_ones)
        were_there = set(self.paths)
        self.paths += [r for r in new_ones if r not in were_there]
        self.strip_view.paths = self.paths
        self.strip_view.measure_it()
        self.strip_view.choose(new_ones)
        QTimer.singleShot(0, lambda: self.strip_area.horizontalScrollBar().setValue(self.strip_area.horizontalScrollBar().maximum()))

    def take_away(self, path: Path) -> None:
        if path not in self.paths:
            return
        n = self.paths.index(path)
        self.paths.remove(path)
        self.previews.forget(path)
        self.strip_view.measure_it()
        remaining = [r for r in self.selected if r != path]
        self.strip_view.choose(remaining or self.paths[max(0, n - 1):max(0, n - 1) + 1])

    def empty_out(self) -> None:
        self.paths.clear()
        self.previews.forget()
        self.strip_view.measure_it()
        self.strip_view.choose([])

    def inspect_all(self) -> None:
        paths = choose_files(self, "Choose files")
        if paths:
            self.add_files(paths)

    @motion.softly(ms=motion.QUICK)
    def _choice_changes(self) -> None:
        if self.selected != self.strip_view.selected:
            self.selected = list(self.strip_view.selected)
            if self.work is None and not self._fetching:
                self.notice.hide()
            self._refresh()

    def what_is(self) -> str:
        n = len(self.selected)
        what = _WHAT_IS.get(common_family(self.selected), "file") if n else "file"
        return f"this {what}" if n == 1 else f"these {n} {what if what == 'audio' else what + 's'}"

    def _measurement(self, path: Path, how_many: int, _note: str) -> None:
        self.strip_view.update()
        if self.selected and path == self.selected[0]:
            self._put_sheets()

    def _view_ready(self, path: Path, page: int, _side: int) -> None:
        self.strip_view.update()
        if self.selected and path == self.selected[0]:
            if page == 0 and (map_view := self.previews.view(path)) is not None:
                ratio_value = map_view.height() / max(1, map_view.width())
                if abs(ratio_value - self.sheets.ratio_value) > 0.01:
                    self.sheets.ratio_value = ratio_value
                    self._put_sheets()
            self.sheets.update()
            with motion.swap(self.paper, ms=motion.QUICK) if self.paper.bare and page == self.paper.page else nullcontext():
                self.paper._place()
                self.paper.update()

    def _put_sheets(self) -> None:
        path = self.selected[0] if self.selected else None
        total = self.previews.pages.get(path, 0) if path else 0
        self.sheets.put(path, total)
        if self.left.isHidden() == (total > 1):
            with motion.swap(self, ms=motion.QUICK):
                self.left.setVisible(total > 1)

    def _go_to_page(self, n: int) -> None:
        with motion.swap(self.paper, (0, 30 if n > self.paper.page else -30)) if n != self.paper.page else nullcontext():
            self.paper.put(self.sheets.path, n)
        self.sheets_area.ensureVisible(20, round(self.sheets.box(n).center().y()), 0, self.sheets.step)

    def _organize(self) -> None:
        if action := next((a for a in self.all_ones if a.editor == "organize"), None):
            self.choose_action(action)

    def _prepare_view(self) -> None:
        if self.selected:
            self.previews.allow(self.selected[0])
            self.previews.view(self.selected[0])
            self.paper.put(self.selected[0])

    def refresh_targets(self, *_args: object) -> None:
        self._refresh()

    def presets(self) -> list[Action]:
        by_id = {a.id: a for a in self.all_ones}
        output = []
        for preset in self.config.presets:
            if (action := by_id.get(str(preset.get("target_format", "")))) is not None:
                output.append(Action(**{**action.__dict__, "label": str(preset.get("name", "Preset")), "group": "preset"}))
        return output

    def _refresh(self) -> None:
        there_is = bool(self.selected)
        self.right.setVisible(there_is)
        self.bottom.setVisible(bool(self.paths))
        self.paper.put(self.selected[0] if there_is else None)
        self._put_sheets()
        if there_is:
            self.available_ones = available_engines(self.config)
            self.all_ones = all_for(self.selected, self.config)
            self.groups = pages_for(self.selected, self.config, self.all_ones)
        else:
            self.all_ones, self.groups = [], []
        by_id = {a.id: a for a in self.all_ones}
        self.main_one = by_id.get(self.main_one.id) if self.main_one else None
        self.steps = [by_id[a.id] for a in self.steps if a.id in by_id]
        self._pad()
        if self.drawer.isVisible():
            self.drawer.pad() if there_is else self.drawer.save()

    def _continues(self, action: Action) -> bool:
        if action.merges or action.editor or action.steps or action.group in ("fmt", "creative", "recipe") or not self.selected:
            return False
        ext = output_extension(action, None, self.selected[0])
        return ext != FOLDER and format_of(Path(f"a.{ext}")) == format_of(self.selected[0]) is not None

    def put_on(self, action: Action) -> bool:
        return any(a.id == action.id for a in (*self.steps, *([self.main_one] if self.main_one else [])))

    def choose_action(self, action: Action) -> None:
        if action.editor:
            if action.engine_missing:
                self.run_action(action, None, list(self.selected))
            else:
                self.main_window.resident.open_editor(action.editor, list(self.selected), self._from_editor)
        elif self._continues(action):
            self.steps = [a for a in self.steps if a.id != action.id] if self.put_on(action) else [*self.steps, action]
        else:
            self.main_one = None if self.put_on(action) else action
        with motion.swap(self.right, ms=motion.QUICK) if action.variants or self.steps else nullcontext():
            self._mark_it()

    def _favorites(self) -> list[str]:
        return self.config.wheel_pinned.setdefault(common_family(self.selected), [])

    def pin(self, identifier: str, spot: int = 0) -> None:
        listing = self._favorites()
        if identifier in listing:
            listing.remove(identifier)
        listing.insert(spot, identifier)
        self.main_window.save_config()
        self._refresh()

    def menu_of(self, action: Action) -> None:
        menu = Menu(self)
        put_on = action.id in self._favorites()

        def change() -> None:
            if put_on:
                self._favorites().remove(action.id)
                self.main_window.save_config()
                self._refresh()
            else:
                self.pin(action.id)

        menu.addAction("Remove from the main panel" if put_on else "Keep it in the main panel", change)
        menu.exec(self.cursor().pos())

    def _pad(self) -> None:
        empty_out(self.panel)
        self._chips: list[Chip] = []
        self._switches: list[tuple[Switch, Action]] = []
        if not self.selected:
            return
        pinned_ids = set(self._favorites())
        unique_ones = list({a.id: a for g in self.groups for a in g.actions}.values())
        formats = [a for a in unique_ones if a.group == "fmt"]
        others = [a for a in unique_ones if a.group not in ("fmt", "recipe")]
        others.sort(key=lambda a: (a.id not in pinned_ids, a.minimum < 2, a.group == "creative", not (a.editor or self._continues(a)), a.id in ("sha256", "details", "phone", "zip")))
        others = [a for a in unique_ones if a.group == "recipe" and a.id in pinned_ids] + others
        if len(self.selected) > 1:
            self.panel.addWidget(label(f"{len(self.selected)} files selected", "emphasis"))
        if formats:
            self.panel.addWidget(label("Convert to", "sectionTitle"))
            grid = QGridLayout()
            grid.setSpacing(9)
            shown = formats if len(formats) <= _FORMATS + 1 else formats[:_FORMATS]
            if self.main_one and self.main_one.group == "fmt" and self.main_one not in shown:
                shown = [*shown[:-1], self.main_one]
            for n, action in enumerate(shown):
                chip = Chip(action, "fmt")
                chip.clicked.connect(lambda _=False, a=action: self.choose_action(a))
                self._chips.append(chip)
                grid.addWidget(chip, n // 2, n % 2)
            if len(formats) > len(shown):
                more = Button(f"{len(formats) - len(shown)} more")
                more.setObjectName("fmt")
                more.setCursor(Qt.CursorShape.PointingHandCursor)
                more.clicked.connect(lambda: self.drawer.open_item())
                grid.addWidget(more, len(shown) // 2, len(shown) % 2)
            self.panel.addLayout(grid)
            self.panel.addSpacing(14)
        if missing_ones := format_request.unknown(self.selected):
            self.panel.addWidget(label(f"No conversions for {format_request.label(missing_ones)} yet", "sectionTitle"))
            self.panel.addWidget(label("Tell Alidade's author what you need it as, and it may come in a future version."))
            self.panel.addWidget(self.request_link(missing_ones), 0, Qt.AlignmentFlag.AlignLeft)
            self.panel.addSpacing(14)
        if others:
            self.panel.addWidget(label("Tools", "sectionTitle"))
            others = others[:max(_TOOLS, len(pinned_ids & {a.id for a in others}))]
            for action in others:
                self.panel.addWidget(self._row(action))
        if missing := self._whats_missing([*others, *(f.action for f in self._chips)]):
            self.panel.addWidget(label(missing))
        link = Button(f"See all {len(self.all_ones)} options   ›")
        link.setObjectName("link")
        link.setCursor(Qt.CursorShape.PointingHandCursor)
        link.clicked.connect(lambda: self.drawer.open_item())
        self.panel.addWidget(link, 0, Qt.AlignmentFlag.AlignLeft)
        self.panel.addStretch(1)
        self._mark_it()

    def request_link(self, extensions: list[str], target: str = "") -> Button:
        link = Button(f"Ask for {format_request.text(extensions, target) if target else 'this format'}   ›")
        link.setObjectName("link")
        link.setCursor(Qt.CursorShape.PointingHandCursor)
        link.clicked.connect(lambda: self.main_window.resident.request_format(extensions, target))
        return link

    def _whats_missing(self, in_view: list[Action]) -> str:
        from ..engines import DOWNLOADABLES, download_size

        engine_list = sorted({a.engine for a in in_view if a.engine_missing and a.engine in DOWNLOADABLES})
        asking = " or ".join(DOWNLOADABLES[m] for m in engine_list)
        return f"↓  Installs {asking} first ({download_size(engine_list[0])}, free)" if len(engine_list) == 1 else f"↓  Installs {asking} first (free)" if engine_list else ""

    def _row(self, action: Action) -> QWidget:
        row = _Row(action)
        row.menu.connect(lambda a=action: self.menu_of(a))
        if action.editor:
            row.pressed_one.connect(lambda a=action: self.choose_action(a))
        else:
            row.pressed_one.connect(lambda i=row.toggle_switch: i.click())
            row.toggle_switch.clicked.connect(lambda _=False, a=action: self.choose_action(a))
            self._switches.append((row.toggle_switch, action))
        return row

    def _mark_it(self) -> None:
        if self.main_one and self.main_one.group == "fmt" and not any(f.action.id == self.main_one.id for f in self._chips):
            self._pad()
            return
        for chip in self._chips:
            chip.setChecked(self.put_on(chip.action))
        for toggle_switch, action in self._switches:
            toggle_switch.setChecked(self.put_on(action))
        empty_out(self.settings)
        listing = [*self.steps, *([self.main_one] if self.main_one else [])]
        for action in listing:
            if not action.variants:
                continue
            row = QHBoxLayout()
            row.addWidget(label(name(action)), 1)
            options = Choice()
            options.setAccessibleName(f"{name(action)}: how")
            if action.group in ("fmt", "preset") and action.function is None:
                options.addItem("Automatic", -1)
            for i, variant in enumerate(action.variants):
                options.addItem(variant.label, i)
            options.setCurrentIndex(max(0, options.findData(self.variants.get(action.id, 0))))
            options.activated.connect(lambda _i, a=action.id, c=options: self.variants.__setitem__(a, c.currentData()))
            row.addWidget(options)
            self.settings.addLayout(row)
        is_busy = self.work is not None or bool(self._fetching)
        n = len(self.selected)
        files = f" {n} files" if n > 1 else ""
        if is_busy:
            text = "Cancel"
        elif not listing:
            text = "Choose what to do"
        elif self.main_one and self.main_one.group in ("fmt", "preset"):
            text = f"Convert{files} to {'JPG' if self.main_one.id == 'jpg' else name(self.main_one)}"
        else:
            text = name(listing[-1]) if len(listing) < 3 else f"Do {len(listing)} things"
        self.button.setText(text)
        self.button.setEnabled(is_busy or bool(listing))
        self.order.setVisible(len(listing) > 1 and not is_busy)
        self.order.setText("In this order: " + ", then ".join(name(a) for a in listing))
        if self.drawer.isVisible():
            self.drawer.mark_it()

    def _press(self) -> None:
        self.cancel() if self.work is not None or self._fetching else self.convert()

    def _variant(self, action: Action) -> Variant | None:
        which = self.variants.get(action.id, 0 if action.function is not None else -1)
        return action.variants[which] if 0 <= which < len(action.variants) else None

    def convert(self) -> None:
        listing = [*self.steps, *([self.main_one] if self.main_one else [])]
        if not listing or not self.selected:
            return
        if len(listing) == 1:
            self.run_action(listing[0], self._variant(listing[0]), list(self.selected))
            return
        steps: list[dict] = []
        for action in listing:
            variant = self._variant(action)
            if action.steps:
                steps += action.steps
            else:
                steps.append(recipes.step(action.id, variant.label if variant else "", variant.ext if variant else None,
                                          **(variant.options if variant else {})))
        recipe = recipes.new_one(", ".join(name(a) for a in listing)[:40], steps)
        united = recipes.as_action(recipe, self.selected, self.config, self.available_ones)
        if united is None:
            self._say("These don't go together", "Turn one of them off and do it afterwards with the result.")
            return
        self.run_action(united, None, list(self.selected))

    def _from_editor(self, action: Action, variant: Variant | None, paths: list[Path]) -> None:
        if self.work is not None:
            self.cancel()
        self.run_action(action, variant, paths)

    @motion.softly("right")
    def run_action(self, action: Action, variant: Variant | None, paths: list[Path]) -> None:
        if self.work is not None or self._fetching:
            return
        paths = [r for r in paths if r.exists()]
        if not paths:
            self._say("The file is gone", "It was moved or deleted. Add it again.")
            return
        self._last = (action, variant, paths)
        self._series += 1
        series = self._series
        self._stop = stop = threading.Event()
        if action.engine_missing:
            self._install(series, action)
            return
        self.work = work = Work(action, variant, paths, copy.deepcopy(self.config),
                                         lambda f, h, t: self._advance.emit(series, f, h, t))
        self.notice.hide()
        self.bar.setRange(0, 0)
        self.bar.show()
        self._mark_it()

        QTimer.singleShot(4000, self, lambda: self._notify_first_run(series))

        def run_it() -> None:
            result = work.run_it()
            if not stop.is_set():
                try:
                    self._end.emit(series, result)
                except RuntimeError:
                    pass

        threading.Thread(target=run_it, daemon=True).start()

    def _notify_first_run(self, series: int) -> None:
        from ..converters import libreoffice_first_run

        if series == self._series and self.work is not None and libreoffice_first_run():
            self._say("Getting LibreOffice ready", "Only the first time. It can take up to a minute.")

    def _install(self, series: int, action: Action) -> None:
        from ..engines import downloadable, download_engine, detect_engines

        title = next((m.name.split(" (")[0] for m in detect_engines(self.config) if m.id == action.engine), action.engine)
        if not downloadable(action.engine):
            self._say(f"It needs {title}", "Install it and set it up in Engines.", (("Open Engines", lambda: self.main_window.go_to("Engines")),))
            return
        self._fetching, stop = title, self._stop
        self._say(f"Installing {title}", "Only this once. " + ("It opens right after." if action.editor else "The conversion starts right after."))
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.show()
        self._mark_it()

        def move_on(percent: int) -> None:
            if stop.is_set():
                raise Cancelled()
            self._advance.emit(series, percent / 100, 0, 1)

        def fetch() -> None:
            error = ""
            try:
                download_engine(action.engine, move_on)
            except Exception as e:
                error = str(e) or type(e).__name__
            if not stop.is_set():
                self._installed.emit(series, error)

        threading.Thread(target=fetch, daemon=True).start()

    def _on_installed(self, series: int, error: str) -> None:
        if series != self._series or self._last is None:
            return
        title, self._fetching = self._fetching, ""
        self.bar.hide()
        if error:
            self._say(f"Couldn't install {title}", error, (("Try again", self._once_more),), bad=True)
            self._mark_it()
            return
        action, variant, paths = self._last
        listing = Action(**{**action.__dict__, "engine_missing": False})
        if action.editor:
            self.notice.hide()
            self.main_window.engines_changed()
            self.main_window.resident.open_editor(action.editor, paths, self._from_editor)
            return
        self.run_action(listing, variant, paths)
        self.main_window.engines_changed()

    def bring(self, remotes: list[web.Remote]) -> None:
        if self.work is not None or self._fetching:
            return
        self._another_fetch = remotes
        self._series += 1
        self._stop = stop = threading.Event()
        series = self._series
        self._fetching = remotes[0].name if len(remotes) == 1 else f"{len(remotes)} files"
        self.right.show()
        self._say(f"Downloading {self._fetching}", "It will show up here in a moment.")
        self.bar.setRange(0, 0)
        self.bar.show()
        self._mark_it()

        def fetch() -> None:
            paths, error = [], ""
            try:
                folder = web.temp_folder()
                for i, remote in enumerate(remotes):
                    paths.append(web.bring(remote, folder, stop,
                                           lambda f, i=i: self._advance.emit(series, (i + f) / len(remotes), i, len(remotes))))
            except Exception as e:
                error = str(e) or type(e).__name__
            if not stop.is_set():
                self._brought.emit(series, paths, error)

        threading.Thread(target=fetch, daemon=True).start()

    @motion.softly()
    def _on_fetched(self, series: int, paths: list, error: str) -> None:
        if series != self._series:
            return
        self._fetching = ""
        self.bar.hide()
        self.notice.hide()
        self.add_files(paths)
        if error:
            self._say("Couldn't bring it in", error, (("Try again", lambda: self.bring(self._another_fetch)),), bad=True)
        self._mark_it()

    @motion.softly("right")
    def cancel(self) -> None:
        self._stop.set()
        self._series += 1
        if self.work is not None:
            self.work.cancel()
        self.work, self._fetching = None, ""
        self.bar.hide()
        self.notice.hide()
        self.right.setVisible(bool(self.selected))
        self._mark_it()

    def _on_progress(self, series: int, fraction: float, _done_count: int, _total: int) -> None:
        if series == self._series:
            self.bar.setRange(0, 100)
            self.bar.setValue(round(fraction * 100))

    @motion.softly("right")
    def _on_done(self, series: int, result: ActionResult) -> None:
        if series != self._series or self._last is None:
            return
        self.work, self.result = None, result
        self.bar.hide()
        self._converted_ones |= {o for o, _ in result.outputs} | (set(self._last[2]) if self._last[0].merges and result.outputs else set())
        self.main_window.resident.record(self._last[0], result)
        outputs, errors = [s for _, s in result.outputs], result.errors
        if outputs:
            title = f"{outputs[0].name} is ready" if len(outputs) == 1 else f"{len(outputs)} files are ready"
            before = sum(r.stat().st_size for r in self._last[2] if r.is_file())
            after = sum(s.stat().st_size for s in outputs if s.is_file())
            text = f"In {outputs[0].parent.name or outputs[0].parent}" + (f" · {_size_value(after)}" if after else "")
            if after and len(outputs) == len(self._last[2]) and after < before * 0.95:
                text += f", {round(100 - after / before * 100)}% smaller"
            if errors:
                text += f"\n{len(errors)} failed. {errors[0][0].name}: {errors[0][1]}"
            buttons = ([("Open", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(outputs[0]))))] if len(outputs) == 1 else []) + [
                ("Folder", lambda: show_in_folder(outputs[0])), ("Copy", lambda: self._copy_it(outputs)),
                ("Continue", lambda: self.add_files(outputs)), ("Undo", lambda: self._undo(outputs))]
            if errors:
                buttons.append(("Try again", self._once_more))
            self._say(title, text, buttons, bad=bool(errors))
        elif errors:
            self._say("It didn't work", f"{errors[0][0].name}: {errors[0][1]}", (("Try again", self._once_more), ("Report it", self.main_window.report_problem)), bad=True)
        self._mark_it()

    @motion.softly("right")
    def _say(self, title: str, text: str, buttons=(), bad: bool = False) -> None:
        self.notice_title.setText(title)
        self.notice_text.setText(text)
        self.notice_text.setObjectName("error" if bad else "secondary")
        self.notice_text.style().polish(self.notice_text)
        empty_out(self.notice_flow)
        for caption_text, do_it in buttons:
            button = Button(caption_text)
            button.setStyleSheet("padding: 6px 11px;")
            button.clicked.connect(lambda _=False, h=do_it: h())
            self.notice_flow.addWidget(button)
        self.notice_buttons.setVisible(bool(buttons))
        self.notice.show()

    def _once_more(self) -> None:
        if self._last:
            action, variant, paths = self._last
            failed_ones = [o for o, _ in self.result.errors] if self.result and not action.merges else []
            self.run_action(action, variant, failed_ones or paths)

    def _copy_it(self, outputs: list[Path]) -> None:
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(s)) for s in outputs])
        QGuiApplication.clipboard().setMimeData(data)
        self.notice_text.setText("Copied. Paste it with Ctrl+V.")

    def _undo(self, outputs: list[Path]) -> None:
        from .wheel import WheelWindow

        remaining = [s for s in outputs if s.exists() and not WheelWindow._to_recycle_bin(s)]
        if remaining:
            self._say("Couldn't undo it", f"{remaining[0].name} may be open in another program.", (("Folder", lambda: show_in_folder(remaining[0])),), bad=True)
        else:
            self._say("Undone", "The result is in the Recycle Bin. Your original wasn't touched.")

    def dragEnterEvent(self, event) -> None:
        data = event.mimeData()
        if data.hasFormat(_MIME) or any(u.isLocalFile() for u in data.urls()):
            event.acceptProposedAction()
            self.paper.releasing = not data.hasFormat(_MIME)
            self.paper.update()
        elif self.work is None and not self._fetching:
            self._remotes = web.detect(data)
            if self._remotes:
                event.setDropAction(Qt.DropAction.CopyAction)
                event.accept()
                self.paper.releasing = True
                self.paper.update()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasFormat(_MIME) and not self.right.geometry().contains(event.position().toPoint()):
            event.ignore()
        elif self._remotes:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.acceptProposedAction()

    def dragLeaveEvent(self, event) -> None:
        if event is not None:
            self._remotes = []
        self.paper.releasing = False
        self.paper.update()

    def dropEvent(self, event) -> None:
        self.dragLeaveEvent(None)
        event.acceptProposedAction()
        data = event.mimeData()
        if data.hasFormat(_MIME):
            identifier = bytes(data.data(_MIME).data()).decode()
            QTimer.singleShot(0, lambda: self.pin(identifier))
        elif local_ones := [u.toLocalFile() for u in data.urls() if u.isLocalFile()]:
            self.add_files(local_ones)
        elif self._remotes:
            remotes, self._remotes = self._remotes, []
            web.read_contents(data, remotes)
            self.bring(remotes)

    @property
    def working(self) -> bool:
        return self.work is not None or bool(self._fetching)

    @property
    def busy(self) -> bool:
        return self.working or bool(set(self.paths) - self._converted_ones)

    def release_memory(self) -> None:
        if self.paths and not self.busy:
            self.empty_out()

    def stop_it(self) -> bool:
        return self.work is None and not self._fetching


def _size_value(byte_count: float) -> str:
    from .previews import size_value

    return size_value(byte_count)


class _Row(QWidget):
    pressed_one = Signal()
    menu = Signal()

    def __init__(self, action: Action) -> None:
        super().__init__()
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(action.detail)
        self.setMinimumHeight(42)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        text = QLabel(name(action) + ("  ↓" if action.engine_missing else ""))
        text.setStyleSheet("font-size: 16px;")
        row.addWidget(text, 1)
        self.toggle_switch = Switch()
        self.toggle_switch.setAccessibleName(name(action))
        self.toggle_switch.setVisible(not action.editor)
        if action.editor:
            button = Button("Open")
            button.setObjectName("link")
            button.setAccessibleName(f"Open {name(action)}")
            button.clicked.connect(self.pressed_one)
            row.addWidget(button)
        else:
            row.addWidget(self.toggle_switch)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.pressed_one.emit()

    def contextMenuEvent(self, _event) -> None:
        self.menu.emit()

    def paintEvent(self, _event) -> None:
        t = themes.current()
        p = QPainter(self)
        color = QColor("#ffffff" if t.glass else t.line)
        if t.glass:
            color.setAlpha(60)
        p.setPen(QPen(color, 1))
        p.drawLine(0, self.height() - 1, self.width(), self.height() - 1)
