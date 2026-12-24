from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, QStandardPaths, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QAbstractButton, QFileDialog, QFrame, QHBoxLayout, QLabel, QLayout, QVBoxLayout, QWidget

from .controls import Button, Sign
from . import themes

ICONS = ["Segoe Fluent Icons", "Segoe MDL2 Assets"]

_last_folder = ""


def initial_folder() -> str:
    return _last_folder or QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)


def choose_files(parent_item: QWidget, title: str, filter_text: str = "", one_item: bool = False) -> list[str]:
    global _last_folder
    if one_item:
        path, _ = QFileDialog.getOpenFileName(parent_item, title, initial_folder(), filter_text)
        paths = [path] if path else []
    else:
        paths, _ = QFileDialog.getOpenFileNames(parent_item, title, initial_folder(), filter_text)
    if paths:
        _last_folder = str(Path(paths[0]).parent)
    return paths


def label(text: str = "", name: str = "secondary", wrap: bool = True) -> QLabel:
    output = QLabel(text)
    output.setObjectName(name)
    output.setWordWrap(wrap)
    return output


def font(size_value: int, strong: bool = False, titles: bool = False) -> QFont:
    output = QFont()
    classic = titles and themes.current().classic
    output.setFamilies(["Sitka Heading", "Georgia"] if classic else ["Segoe UI Variable Text", "Segoe UI"])
    output.setPixelSize(size_value)
    if strong and not classic:
        output.setWeight(QFont.Weight.DemiBold)
    return output


def paint_background(p: QPainter, box: QRectF, theme: themes.Theme) -> None:
    p.fillRect(box, QColor(theme.background))
    width, height = box.width(), box.height()
    for x, y, radius, color in theme.lights:
        center = QPointF(box.x() + x * width, box.y() + y * height)
        light_level = QRadialGradient(center, radius * max(width, height))
        border = QColor(color)
        border.setAlpha(0)
        light_level.setColorAt(0, QColor(color))
        light_level.setColorAt(1, border)
        p.fillRect(box, light_level)


def paint_shadow(p: QPainter, box: QRectF, radius: float, strength: int = 34) -> None:
    p.setBrush(Qt.BrushStyle.NoBrush)
    for i in range(18):
        p.setPen(QPen(QColor(0, 0, 0, round(strength * (1 - i / 18) ** 2)), 2))
        p.drawRoundedRect(box.adjusted(-i * 1.4, 4 - i, i * 1.4, 4 + i * 1.3), radius + i, radius + i)


class Background(QWidget):
    def paintEvent(self, _event) -> None:
        paint_background(QPainter(self), QRectF(self.rect()), themes.current())


class Switch(QAbstractButton):
    def __init__(self, active: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(active)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(42, 26)
        self._spot = float(active)
        self._step = QVariantAnimation(self, duration=120)
        self._step.valueChanged.connect(self._move_it)
        self.toggled.connect(self._change)

    def _change(self, active: bool) -> None:
        if not self.isVisible():
            self._move_it(float(active))
            return
        self._step.stop()
        self._step.setStartValue(self._spot)
        self._step.setEndValue(float(active))
        self._step.start()

    def _move_it(self, spot: float) -> None:
        self._spot = spot
        self.update()

    def setChecked(self, active: bool) -> None:
        super().setChecked(active)
        if self.signalsBlocked():
            self._move_it(float(active))

    def paintEvent(self, _event) -> None:
        t = themes.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.4)
        if self.hasFocus():
            p.setPen(QPen(QColor(t.text), 1.4))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 12, 12)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(themes.blend(t.line, t.accent, self._spot)))
        p.drawRoundedRect(QRectF(2, 3, 38, 20), 10, 10)
        button = "#ffffff" if t.light else t.text if t.line != t.text else t.background
        p.setBrush(QColor(themes.blend(button, t.on_accent, self._spot)))
        p.drawEllipse(QPointF(12 + 18 * self._spot, 13), 7.5, 7.5)


class Flow(QLayout):
    def __init__(self, parent_item: QWidget | None = None, gap: int = 9) -> None:
        super().__init__(parent_item)
        self._things: list = []
        self._gap = gap
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, thing) -> None:
        self._things.append(thing)

    def count(self) -> int:
        return len(self._things)

    def itemAt(self, i: int):
        return self._things[i] if 0 <= i < len(self._things) else None

    def takeAt(self, i: int):
        return self._things.pop(i) if 0 <= i < len(self._things) else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._put(QRect(0, 0, width, 0), False)

    def setGeometry(self, box: QRect) -> None:
        super().setGeometry(box)
        self._put(box, True)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        measurement = QSize()
        for thing in self._things:
            measurement = measurement.expandedTo(thing.minimumSize())
        return measurement

    def _put(self, box: QRect, for_real: bool) -> int:
        x, y, height = box.x(), box.y(), 0
        for thing in self._things:
            measurement = thing.sizeHint()
            if x > box.x() and x + measurement.width() > box.right() + 1:
                x, y, height = box.x(), y + height + self._gap, 0
            if for_real:
                thing.setGeometry(QRect(QPoint(x, y), measurement))
            x += measurement.width() + self._gap
            height = max(height, measurement.height())
        return y + height - box.y()


def empty_out(box) -> None:
    while (thing := box.takeAt(0)) is not None:
        if (w := thing.widget()) is not None:
            w.hide()
            w.deleteLater()
        elif thing.layout() is not None:
            empty_out(thing.layout())


class RecentCard(QFrame):
    removed = Signal(object)
    requested_one = Signal(str, object)

    def __init__(self, entry: dict, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.entry = entry
        self.setObjectName("card")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 13, 12, 13)
        layout.setSpacing(12)
        source, target = Path(str(entry.get("source", ""))), Path(str(entry.get("target", "")))
        good = bool(entry.get("ok"))
        a = str(entry.get("target_format", ""))
        texts = QVBoxLayout()
        texts.setSpacing(3)
        title = label(target.name if good and target.name else source.name, "", False)
        title.setStyleSheet("font-weight: 600; font-size: 15px;")
        texts.addWidget(title)
        a = a.upper() if a.islower() and len(a) <= 5 else a
        done = f"{source.name}  →  {a}" if good else f"Couldn't do {a}: {entry.get('error', '')}"
        detail = label(done, "secondary" if good else "error", not good)
        detail.setToolTip(str(target if good else source))
        texts.addWidget(detail)
        layout.addLayout(texts, 1)
        layout.addWidget(label(str(entry.get("date_text", ""))[11:16], wrap=False))
        if good and target.exists():
            for text, what in (("Open", "open"), ("Folder", "folder"), ("Use again", "continue")):
                button = Button(text)
                button.clicked.connect(lambda _=False, q=what: self.requested_one.emit(q, self.entry))
                layout.addWidget(button)
        elif good:
            layout.addWidget(label("Undone, moved or deleted", wrap=False))
        elif source.exists():
            button = Button("Try again")
            button.clicked.connect(lambda _=False: self.requested_one.emit("retry", self.entry))
            layout.addWidget(button)
        take_away = Sign("cross", "Remove from history")
        take_away.setToolTip("Remove from history")
        take_away.clicked.connect(lambda _=False: self.removed.emit(self.entry))
        layout.addWidget(take_away)
