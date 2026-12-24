from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QPainter
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QVBoxLayout, QWidget

from ..config import Config
from .controls import Sign
from . import motion, themes
from .styles import sheet
from .widgets import label, paint_shadow

WIDTH, SHADOW, _MARGIN = 400, 26, 16


def would_disturb() -> bool:
    import ctypes

    state = ctypes.c_int()
    try:
        ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
    except (AttributeError, OSError):
        return False
    return state.value in (2, 3, 4)


class Card(QWidget):
    stacks = True
    _leaving = _gone = False

    @property
    def fading(self) -> bool:
        return self._leaving and not self._gone

    def __init__(self, title: str, caption: str, config: Config) -> None:
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(title)
        self.dress(config)
        self.setFixedWidth(WIDTH + 2 * SHADOW)

        outside = QVBoxLayout(self)
        outside.setContentsMargins(SHADOW, SHADOW, SHADOW, SHADOW)
        self._frame = frame = QFrame()
        frame.setObjectName("notice")
        outside.addWidget(frame)
        self.inside = QVBoxLayout(frame)
        self.inside.setContentsMargins(26, 20, 26, 22)
        self.inside.setSpacing(0)

        top = QHBoxLayout()
        top.addWidget(label(caption, "emphasis", False), 1)
        close_it = Sign("cross", "Close", 30)
        close_it.clicked.connect(self.close)
        top.addWidget(close_it)
        self.inside.addLayout(top)
        self.inside.addSpacing(6)

    def dress(self, config: Config) -> None:
        self.theme = theme = themes.of_app(config)
        self._radius = max(12, theme.radius)
        self.setStyleSheet(sheet(theme) + f"QFrame#notice {{ border-radius: {self._radius}px; }}")

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint_shadow(p, QRectF(self._frame.geometry()), self._radius)

    def _floor(self) -> int:
        gap = QGuiApplication.primaryScreen().availableGeometry()
        floor = gap.bottom() - _MARGIN
        for other in QApplication.topLevelWidgets():
            if isinstance(other, Card) and other.stacks and not other._leaving and other is not self and other.isVisible():
                floor = min(floor, other.y() + SHADOW - _MARGIN)
        return floor if floor - self.height() + 2 * SHADOW >= gap.top() else gap.bottom() - _MARGIN

    def adjustSize(self) -> None:
        width = min(max(self.sizeHint().width(), self.minimumSizeHint().width(), self.minimumWidth()), self.maximumWidth())
        height = self.heightForWidth(width) if self.hasHeightForWidth() else self.sizeHint().height()
        screen = self.screen() or QGuiApplication.primaryScreen()
        self.resize(width, min(height, screen.availableGeometry().height()))

    def appear(self) -> None:
        self.adjustSize()
        gap = QGuiApplication.primaryScreen().availableGeometry()
        final = QPoint(gap.right() - self.width() + SHADOW - _MARGIN, self._floor() - self.height() + SHADOW)
        self.move(final)
        self._come_in(24)

    def _come_in(self, rise: int = 0) -> None:
        self._leaving = self._gone = False
        motion.stay(self)
        motion.appear(self, rise)

    def closeEvent(self, event) -> None:
        if not self._gone and self.isVisible() and motion.enabled():
            event.ignore()
            if not self._leaving:
                self._leaving = True
                motion.leave(self, self._go)
            return
        super().closeEvent(event)

    def _go(self) -> None:
        self._gone = True
        self.close()


class Notice(Card):
    chosen = Signal()

    def __init__(self, title: str, text: str, config: Config, ms: int) -> None:
        super().__init__("Alidade notice", "Alidade", config)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.inside.addWidget(label(title, "sectionTitle"))
        self.inside.addSpacing(6)
        said = label(text)
        said.setTextFormat(Qt.TextFormat.PlainText)
        self.inside.addWidget(said)
        self._wait = QTimer(self, singleShot=True, interval=ms)
        self._wait.timeout.connect(self.close)

    def appear(self) -> None:
        super().appear()
        self._wait.start()

    def enterEvent(self, event) -> None:
        self._wait.stop()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._wait.start(2500)
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.chosen.emit()
            self.close()
