from __future__ import annotations

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QLineEdit, QListWidget, QMenu, QProgressBar, QPushButton, QScrollArea, QStyle, QStyledItemDelegate, QStyleOptionButton, QStylePainter,
    QTableWidget, QTreeWidget, QWidget,
)

from . import motion, themes

_S = QStyle.StateFlag
_LOOKS = _S.State_MouseOver | _S.State_On | _S.State_Enabled | _S.State_HasFocus


class Button(QPushButton):
    _state = None
    _change: motion.Journey | None = None
    _before: QImage | None = None
    _after: QImage | None = None
    _of: tuple = ()

    def paintEvent(self, _event) -> None:
        option = QStyleOptionButton()
        self.initStyleOption(option)
        if motion.drawing_still:
            self._plain(option)
            return
        look, of = option.state & _LOOKS, (option.text, self.size(), self.objectName())
        moving = self._change is not None and self._change.moving
        if look != self._state:
            before, self._state = self._state, look
            if before is not None and (moving or motion.enabled()):
                self._before = self._mixed() if moving and of == self._of else self._picture(option, before)
                self._after, self._of = self._picture(option, look), of
                if self._change is None:
                    self._change = motion.Journey(self, lambda _spot: self.update(), self._settle, motion.QUICK)
                self._change.go()
                moving = True
        if moving and of == self._of and self._before is not None:
            QPainter(self).drawImage(0, 0, self._mixed())
        else:
            self._plain(option)

    def _plain(self, option: QStyleOptionButton) -> None:
        self._draw(QStylePainter(self), option)

    def _draw(self, p: QPainter, option: QStyleOptionButton) -> None:
        self.style().drawControl(QStyle.ControlElement.CE_PushButton, option, p, self)

    def _settle(self) -> None:
        self._before = self._after = None
        self.update()

    def _blank(self) -> QImage:
        ratio = self.devicePixelRatioF()
        output = QImage(QSize(round(self.width() * ratio), round(self.height() * ratio)), QImage.Format.Format_ARGB32_Premultiplied)
        output.setDevicePixelRatio(ratio)
        output.fill(0)
        return output

    def _picture(self, option: QStyleOptionButton, look) -> QImage:
        output, state = self._blank(), option.state
        option.state = state & ~_LOOKS | look
        p = QPainter(output)
        p.setFont(self.font())
        self._draw(p, option)
        p.end()
        option.state = state
        return output

    def _mixed(self) -> QImage:
        spot, output = float(self._change.currentValue() or 0), self._blank()
        p = QPainter(output)
        p.setOpacity(1 - spot)
        p.drawImage(0, 0, self._before)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        p.setOpacity(spot)
        p.drawImage(0, 0, self._after)
        p.end()
        return output


_SIGNS = {
    "cross": (((-4.5, -4.5), (4.5, 4.5)), ((4.5, -4.5), (-4.5, 4.5))),
    "up": (((0, 5), (0, -5)), ((-4, -1), (0, -5), (4, -1))),
    "down": (((0, -5), (0, 5)), ((-4, 1), (0, 5), (4, 1))),
}


def draw_sign(p: QPainter, sign: str, center: QPointF, color: QColor) -> None:
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(color, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    for line in _SIGNS[sign]:
        p.drawPolyline([center + QPointF(x, y) for x, y in line])
    p.restore()


class Sign(Button):
    def __init__(self, sign: str, name: str, width: int = 32, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sign = sign
        self.setObjectName("danger")
        self.setAccessibleName(name)
        self.setFixedWidth(width)

    def sizeHint(self) -> QSize:
        return QSize(self.width(), self.fontMetrics().height() + 10)

    def _draw(self, p: QPainter, option: QStyleOptionButton) -> None:
        super()._draw(p, option)
        theme = getattr(self.window(), "theme", None) or themes.current()
        color = QColor(theme.soft)
        if not option.state & _S.State_Enabled:
            color.setAlphaF(0.35)
        elif option.state & (_S.State_MouseOver | _S.State_HasFocus):
            color = QColor(theme.bad)
        draw_sign(p, self.sign, QPointF(self.width() // 2, self.height() // 2), color)


class Field(QLineEdit):
    _color = ""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setClearButtonEnabled(True)
        self._sign()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.StyleChange:
            self._sign()

    def _sign(self) -> None:
        color, action = themes.current().soft, self.findChild(QAction, "_q_qlineeditclearaction")
        if color == self._color or action is None:
            return
        action.setText("Clear")
        self._color, icon = color, QIcon()
        for ratio in (1, 1.25, 1.5, 1.75, 2, 3):
            picture = QPixmap(round(16 * ratio), round(16 * ratio))
            picture.setDevicePixelRatio(ratio)
            picture.fill(Qt.GlobalColor.transparent)
            p = QPainter(picture)
            draw_sign(p, "cross", QPointF(8, 8), QColor(color))
            p.end()
            icon.addPixmap(picture)
        action.setIcon(icon)


class Progress(QProgressBar):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setTextVisible(False)
        self._shown = self._from = 0.0
        self._travel = motion.Journey(self, self._move, ms=320)
        self._light = motion.Journey(self, lambda _spot: self.update(), ms=1500)
        self._light.setEasingCurve(self._light.easingCurve().Type.InOutSine)
        self._light.setLoopCount(-1)

    @property
    def _unknown(self) -> bool:
        return self.minimum() == self.maximum()

    def _part(self) -> float:
        return 0.0 if self._unknown else max(0.0, min((self.value() - self.minimum()) / (self.maximum() - self.minimum()), 1.0))

    def setRange(self, minimum: int, maximum: int) -> None:
        if (minimum, maximum) == (self.minimum(), self.maximum()):
            return
        super().setRange(minimum, maximum)
        self._follow()

    def setValue(self, value: int) -> None:
        super().setValue(value)
        self._follow()

    def _follow(self) -> None:
        in_view = self.isVisible() and motion.enabled()
        if self._unknown:
            self._shown = 0.0
            if in_view and not self._light.moving:
                self._light.go()
        else:
            self._light.stop()
            if (part := self._part()) > self._shown and in_view:
                self._from = self._shown
                self._travel.go()
            else:
                self._travel.stop()
                self._shown = part
        self.update()

    def _move(self, spot: float) -> None:
        self._shown = self._from + (self._part() - self._from) * spot
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._follow()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._light.stop()
        self._travel.stop()

    def paintEvent(self, _event) -> None:
        t = themes.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        box = QRectF(self.rect())
        round_off = box.height() / 2
        p.setBrush(QColor(themes.blend(t.line, t.panel, 0.25)))
        p.drawRoundedRect(box, round_off, round_off)
        p.setBrush(QColor(t.accent))
        if self._unknown:
            spot = float(self._light.currentValue() or 0) if self._light.moving else 0.5
            spot = 1 - abs(2 * spot - 1)
            wide = box.width() * 0.28
            p.drawRoundedRect(QRectF((box.width() - wide) * spot, 0, wide, box.height()), round_off, round_off)
        elif self._shown > 0:
            p.drawRoundedRect(QRectF(0, 0, max(box.height(), box.width() * self._shown), box.height()), round_off, round_off)


class _Glides:
    def wheelEvent(self, event) -> None:
        if not motion.turn(self.verticalScrollBar(), event):
            super().wheelEvent(event)


class Scroll(_Glides, QScrollArea):
    def ensureVisible(self, *spot) -> None:
        bars = (self.horizontalScrollBar(), self.verticalScrollBar())
        before = [bar.value() for bar in bars]
        super().ensureVisible(*spot)
        if self.isVisible() and motion.enabled():
            for bar, was in zip(bars, before):
                target = bar.value()
                if target != was:
                    bar.setValue(was)
                    motion.scroll_to(bar, target)


class List(_Glides, QListWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setVerticalScrollMode(self.ScrollMode.ScrollPerPixel)


class Tree(_Glides, QTreeWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setVerticalScrollMode(self.ScrollMode.ScrollPerPixel)


class Table(_Glides, QTableWidget):
    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.setVerticalScrollMode(self.ScrollMode.ScrollPerPixel)


_FLOATING = Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint


class Menu(QMenu):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(self.windowFlags() | _FLOATING)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if motion.enabled():
            motion.appear(self, ms=motion.QUICK)


class Choice(QComboBox):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setItemDelegate(QStyledItemDelegate(self))

    def showPopup(self) -> None:
        box = self.view().window()
        if box is not self.window() and not box.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground):
            box.setObjectName("unfolded")
            box.setWindowFlags(box.windowFlags() | _FLOATING)
            box.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        if motion.enabled():
            box.setWindowOpacity(0.0)
        super().showPopup()
        if motion.enabled():
            motion.appear(box, ms=motion.QUICK)
