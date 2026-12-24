from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from . import motion, themes
from .controls import Button, List
from .styles import sheet
from .widgets import label, paint_shadow

WIDTH, _SHADOW, _RISE = 440, 30, 16


class Dialog(QDialog):
    _leaving = False

    def __init__(self, parent: QWidget | None, caption: str, title: str, text: str = "", bad: bool = False, width: int = WIDTH) -> None:
        super().__init__(parent.window() if parent is not None else None,
                         Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle(title)
        theme = themes.current()
        radius = max(8, theme.radius) if theme.radius else 0
        self.setStyleSheet(sheet(theme) + f"""
            QDialog {{ background: transparent; }}
            QFrame#dialog {{ background-color: {theme.panel}; border: 1px solid {theme.line}; border-radius: {radius}px; }}
            QPushButton#remove {{ background-color: {theme.bad}; border: 1px solid {theme.bad}; color: {themes.over(theme.bad)}; font-weight: 600; }}
            QPushButton#remove:hover {{ background-color: {themes.blend(theme.bad, theme.text, 0.18)}; }}
            QPushButton#remove:focus {{ border: 2px solid {theme.text}; }}
        """)
        self._radius, self._spot = radius, 1.0
        self._journey = motion.Journey(self, self._step, ms=motion.NORMAL)
        self.card = QFrame(self)
        self.card.setObjectName("dialog")
        self.card.setFixedWidth(width)
        self.inside = QVBoxLayout(self.card)
        self.inside.setContentsMargins(30, 24, 30, 26)
        self.inside.setSpacing(0)
        self.inside.addWidget(label(caption, "error" if bad else "emphasis"))
        self.inside.addSpacing(6)
        self.title = label(title, "sectionTitle")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.inside.addWidget(self.title)
        if text:
            self.inside.addSpacing(10)
            said = label(text.replace("\\", "\u200d\\\u200b"))
            said.setTextFormat(Qt.TextFormat.PlainText)
            said.setStyleSheet("font-size: 15px;")
            self.inside.addWidget(said)
        self.inside.addSpacing(18)

    def answers(self, *which: tuple[str, str, Callable[[], None]]) -> list[Button]:
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addStretch(1)
        output = []
        for text, kind, do_it in which:
            button = Button(text)
            button.setObjectName(kind)
            button.setMinimumWidth(96)
            button.clicked.connect(lambda _=False, h=do_it: h())
            row.addWidget(button)
            output.append(button)
        self.inside.addSpacing(6)
        self.inside.addLayout(row)
        return output

    def _place(self) -> None:
        self.card.layout().activate()
        self.card.adjustSize()
        width = self.card.width()
        self.card.resize(width, self.inside.totalHeightForWidth(width) if self.inside.hasHeightForWidth() else self.card.sizeHint().height())
        owner = self.parentWidget()
        self._dims = owner is not None and owner.isVisible() and not owner.isMinimized()
        if self._dims:
            self.setGeometry(QRect(owner.mapToGlobal(QPointF()).toPoint(), owner.size()))
        else:
            box = QRect(0, 0, width + 2 * _SHADOW, self.card.height() + 2 * _SHADOW)
            box.moveCenter(QGuiApplication.primaryScreen().availableGeometry().center())
            self.setGeometry(box)
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        self._home = QRect(0, 0, width, self.card.height())
        self._home.moveCenter(self.rect().center())

    def exec(self) -> int:
        self._place()
        self._step(0.0 if motion.enabled() else 1.0)
        return super().exec()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if motion.enabled():
            self._journey.go()

    def _step(self, spot: float) -> None:
        self._spot = 1 - spot if self._leaving else spot
        self.setWindowOpacity(self._spot)
        self.card.move(self._home.x(), self._home.y() + (0 if self._leaving else round(_RISE * (1 - spot))))

    def done(self, result: int) -> None:
        if self._leaving:
            return
        if not self.isVisible() or not motion.enabled():
            super().done(result)
            return
        self._journey.stop()
        self._leaving = True
        self._journey = motion.Journey(self, self._step, lambda: QDialog.done(self, result), motion.QUICK)
        self._journey.go()

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        self.update()

    def event(self, event) -> bool:
        if self._leaving and event.type() in (QEvent.Type.KeyPress, QEvent.Type.MouseButtonPress, QEvent.Type.Shortcut):
            return True
        return super().event(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._dims:
            theme = themes.current()
            veil = QColor("#1b2430" if theme.light else "#000000")
            veil.setAlpha(96 if theme.light else 150)
            corner = 0 if self.parentWidget().isMaximized() or self.parentWidget().isFullScreen() else 8
            path = QPainterPath()
            box = QRectF(self.rect())
            path.setFillRule(Qt.FillRule.WindingFill)
            path.addRoundedRect(box, corner, corner)
            path.addRect(box.adjusted(0, 0, 0, -20))
            p.fillPath(path, veil)
        paint_shadow(p, QRectF(self.card.geometry()), self._radius)


def tell(parent: QWidget | None, caption: str, title: str, text: str = "", bad: bool = False) -> None:
    dialog = Dialog(parent, caption, title, text, bad)
    close_it, = dialog.answers(("OK", "primary", dialog.accept))
    close_it.setDefault(True)
    close_it.setFocus()
    dialog.exec()
    dialog.deleteLater()


def ask(parent: QWidget | None, caption: str, title: str, text: str = "", yes: str = "Yes", no: str = "Cancel", danger: bool = False) -> bool:
    dialog = Dialog(parent, caption, title, text)
    cancel, accept = dialog.answers((no, "", dialog.reject), (yes, "remove" if danger else "primary", dialog.accept))
    first = cancel if danger else accept
    first.setDefault(True)
    first.setFocus()
    accepted = bool(dialog.exec())
    dialog.deleteLater()
    return accepted


def pick(parent: QWidget | None, caption: str, title: str, options: list[str], text: str = "", yes: str = "Choose") -> int:
    dialog = Dialog(parent, caption, title, text)
    listing = List()
    listing.setObjectName("choosable")
    listing.setAccessibleName(title)
    listing.addItems(options)
    listing.setCurrentRow(0)
    listing.setTextElideMode(Qt.TextElideMode.ElideMiddle)
    listing.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    listing.setFixedHeight(min(6, len(options)) * max(38, listing.sizeHintForRow(0)) + 4)
    listing.itemDoubleClicked.connect(lambda _row: dialog.accept())
    dialog.inside.addWidget(listing)
    dialog.inside.addSpacing(16)
    _cancel, accept = dialog.answers(("Cancel", "", dialog.reject), (yes, "primary", dialog.accept))
    accept.setDefault(True)
    listing.setFocus()
    chosen = listing.currentRow() if dialog.exec() else -1
    dialog.deleteLater()
    return chosen


def write(parent: QWidget | None, caption: str, title: str, text: str = "", value: str = "", check: Callable[[str], str] = lambda _text: "",
          hint: str = "", yes: str = "Save") -> str | None:
    dialog = Dialog(parent, caption, title, text)
    field = QLineEdit(value)
    field.setPlaceholderText(hint)
    field.setAccessibleName(title)
    field.selectAll()
    dialog.inside.addWidget(field)
    wrong = label("", "error")
    dialog.inside.addSpacing(6)
    dialog.inside.addWidget(wrong)
    dialog.inside.addSpacing(6)

    def accept() -> None:
        wrong.setText(check(field.text()))
        if not wrong.text():
            dialog.accept()

    field.textEdited.connect(lambda _text: wrong.clear())
    _cancel, button = dialog.answers(("Cancel", "", dialog.reject), (yes, "primary", accept))
    button.setDefault(True)
    field.setFocus()
    output = field.text() if dialog.exec() else None
    dialog.deleteLater()
    return output


def tick(parent: QWidget | None, caption: str, title: str, options: dict[str, str], text: str = "", yes: str = "Choose") -> list[str]:
    dialog = Dialog(parent, caption, title, text)
    checks = {}
    for key, name in options.items():
        checks[key] = QCheckBox(name)
        checks[key].setChecked(True)
        dialog.inside.addWidget(checks[key])
        dialog.inside.addSpacing(12)
    _cancel, button = dialog.answers(("Cancel", "", dialog.reject), (yes, "primary", dialog.accept))
    for check in checks.values():
        check.toggled.connect(lambda _=False: button.setEnabled(any(c.isChecked() for c in checks.values())))
    button.setDefault(True)
    button.setFocus()
    accepted = dialog.exec()
    dialog.deleteLater()
    return [key for key, check in checks.items() if check.isChecked()] if accepted else []


class _Field(QWidget):
    changed = Signal(QColor)
    _SIDE, _BAND = 190, 20

    def __init__(self, color: QColor) -> None:
        super().__init__()
        self.setFixedHeight(self._SIDE + 16 + self._BAND)
        self.setMinimumWidth(300)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Color")
        self._on_band = False
        self.hue = self.strong = self.bright = 0.0
        self.put(color)

    def put(self, color: QColor) -> None:
        tone = color.hsvHueF()
        self.hue = tone if tone >= 0 else self.hue
        self.strong, self.bright = color.hsvSaturationF(), color.valueF()
        self.update()

    def color(self) -> QColor:
        return QColor.fromHsvF(min(self.hue, 0.9999), self.strong, self.bright)

    def _square(self) -> QRectF:
        return QRectF(8, 8, self.width() - 16, self._SIDE - 8)

    def _band(self) -> QRectF:
        return QRectF(8, self._SIDE + 14, self.width() - 16, self._BAND - 6)

    def _point(self, at: QPointF) -> None:
        box = self._band() if self._on_band else self._square()
        x, y = max(0.0, min((at.x() - box.x()) / box.width(), 1.0)), max(0.0, min((at.y() - box.y()) / box.height(), 1.0))
        if self._on_band:
            self.hue = x
        else:
            self.strong, self.bright = x, 1 - y
        self.update()
        self.changed.emit(self.color())

    def mousePressEvent(self, event) -> None:
        self._on_band = event.position().y() > self._SIDE + 6
        self._point(event.position())

    def mouseMoveEvent(self, event) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._point(event.position())

    def keyPressEvent(self, event) -> None:
        key, step = event.key(), 0.02
        if key in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            self.hue = (self.hue + (step if key == Qt.Key.Key_PageUp else -step)) % 1
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.strong = max(0.0, min(self.strong + (step if key == Qt.Key.Key_Right else -step), 1.0))
        elif key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.bright = max(0.0, min(self.bright + (step if key == Qt.Key.Key_Up else -step), 1.0))
        else:
            super().keyPressEvent(event)
            return
        self.update()
        self.changed.emit(self.color())

    def paintEvent(self, _event) -> None:
        t = themes.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(t.accent if self.hasFocus() else t.line), 1))
        square, band = self._square(), self._band()
        across = QLinearGradient(square.topLeft(), square.topRight())
        across.setColorAt(0, QColor("white"))
        across.setColorAt(1, QColor.fromHsvF(min(self.hue, 0.9999), 1, 1))
        down = QLinearGradient(square.topLeft(), square.bottomLeft())
        down.setColorAt(0, QColor(0, 0, 0, 0))
        down.setColorAt(1, QColor("black"))
        for paint in (across, down):
            p.setBrush(paint)
            p.drawRoundedRect(square, 6, 6)
        tones = QLinearGradient(band.topLeft(), band.topRight())
        for step in range(7):
            tones.setColorAt(step / 6, QColor.fromHsvF(min(step / 6, 0.9999), 1, 1))
        p.setBrush(tones)
        p.drawRoundedRect(band, 7, 7)
        for center, color in ((QPointF(square.x() + self.strong * square.width(), square.y() + (1 - self.bright) * square.height()), self.color()),
                              (QPointF(band.x() + self.hue * band.width(), band.center().y()), QColor.fromHsvF(min(self.hue, 0.9999), 1, 1))):
            p.setBrush(color)
            p.setPen(QPen(QColor(0, 0, 0, 120), 4))
            p.drawEllipse(center, 8, 8)
            p.setPen(QPen(QColor("white"), 2.4))
            p.drawEllipse(center, 8, 8)


def color(parent: QWidget | None, caption: str, start: str) -> str | None:
    dialog = Dialog(parent, caption, "Pick a color")
    field = _Field(QColor(start))
    dialog.inside.addWidget(field)
    dialog.inside.addSpacing(14)
    row = QHBoxLayout()
    row.setSpacing(12)
    sample = QLabel()
    sample.setFixedSize(38, 38)
    code = QLineEdit(QColor(start).name())
    code.setMaxLength(7)
    code.setFixedWidth(110)
    code.setAccessibleName("Color code")
    row.addWidget(sample)
    row.addWidget(code)
    row.addStretch(1)
    dialog.inside.addLayout(row)
    dialog.inside.addSpacing(10)

    def paint(now: QColor) -> None:
        sample.setStyleSheet(f"background: {now.name()}; border: 1px solid {themes.current().line}; border-radius: 6px;")

    def typed(text: str) -> None:
        now = QColor("#" + text.strip().lstrip("#"))
        if now.isValid():
            field.put(now)
            paint(now)

    field.changed.connect(lambda now: (code.setText(now.name()), paint(now)))
    code.textEdited.connect(typed)
    paint(QColor(start))
    _cancel, button = dialog.answers(("Cancel", "", dialog.reject), ("Use", "primary", dialog.accept))
    button.setDefault(True)
    field.setFocus()
    output = field.color().name() if dialog.exec() else None
    dialog.deleteLater()
    return output
