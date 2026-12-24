from __future__ import annotations

import ctypes
from collections.abc import Callable
from contextlib import contextmanager
from functools import wraps

from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QObject, QPoint, QPointF, QRect, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QGuiApplication, QPainter, QPixmap
from PySide6.QtWidgets import QScrollBar, QWidget

QUICK, NORMAL, SLOW = 130, 190, 260
_NOTCH = 120

at_once = False
drawing_still = False


def windows_animates() -> bool:
    value = ctypes.c_int(1)
    ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(value), 0)
    return bool(value.value)


def enabled() -> bool:
    return not at_once and QGuiApplication.platformName() == "windows" and windows_animates()


class Journey(QVariantAnimation):
    def __init__(self, owner: QObject, step: Callable[[float], None], done: Callable[[], None] | None = None, ms: int = NORMAL,
                 curve: QEasingCurve.Type = QEasingCurve.Type.OutCubic) -> None:
        super().__init__(owner)
        self.setDuration(ms)
        self.setEasingCurve(curve)
        self.setStartValue(0.0)
        self.setEndValue(1.0)
        self.valueChanged.connect(step)
        if done is not None:
            self.finished.connect(done)

    @property
    def moving(self) -> bool:
        return self.state() == QAbstractAnimation.State.Running

    def go(self) -> None:
        self.stop()
        self.start()


class _Swap(QWidget):
    def __init__(self, area: QWidget, before: QPixmap, after: QPixmap, come_from: QPoint, ms: int, piece: QRect | None, leaving: bool) -> None:
        super().__init__(area)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setGeometry(area.rect())
        self._before, self._after, self._from, self._spot = before, after, QPointF(come_from), 0.0
        self._piece, self._leaving = piece, leaving
        self._journey = Journey(self, self._step, self.over, ms)
        self.show()
        self.raise_()
        self._journey.go()

    def _step(self, spot: float) -> None:
        self._spot = spot
        if self.parentWidget().size() == self.size():
            self.update()
        else:
            self.over()

    def over(self) -> None:
        self._journey.stop()
        self.hide()
        self.setParent(None)
        self.deleteLater()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if self._piece is not None:
            still, moves = (self._after, self._before) if self._leaving else (self._before, self._after)
            at = self._from * (self._spot if self._leaving else 1 - self._spot)
            p.drawPixmap(0, 0, still)
            p.setClipRect(QRectF(self._piece).translated(at))
            p.drawPixmap(at, moves)
            return
        p.drawPixmap(0, 0, self._before)
        p.setOpacity(self._spot)
        p.drawPixmap(self._from * (1 - self._spot), self._after)


def picture_of(area: QWidget) -> QPixmap:
    global drawing_still
    top = area.window()
    drawing_still = True
    try:
        return top.grab(QRect(area.mapTo(top, QPoint()), area.size()))
    finally:
        drawing_still = False


_swapping = False


@contextmanager
def swap(area: QWidget, come_from: tuple[int, int] = (0, 0), ms: int = NORMAL, piece: QRect | None = None, leaving: bool = False):
    global _swapping
    if _swapping or not area.isVisible() or area.window().isMinimized() or not enabled():
        yield
        return
    before = picture_of(area)
    for other in area.findChildren(_Swap, options=Qt.FindChildOption.FindDirectChildrenOnly):
        other.over()
    _swapping = True
    try:
        yield
    finally:
        _swapping = False
        if area.isVisible():
            _Swap(area, before, picture_of(area), QPoint(*come_from), ms, piece, leaving)


def softly(what: str = "", ms: int = NORMAL):
    def wrap(method):
        @wraps(method)
        def softened(self, *args, **kwargs):
            with swap(getattr(self, what) if what else self, ms=ms):
                return method(self, *args, **kwargs)

        return softened

    return wrap


def appear(window: QWidget, rise: int = 0, ms: int = SLOW) -> None:
    if not enabled():
        window.show()
        return
    final = window.pos()

    def step(spot: float) -> None:
        window.setWindowOpacity(spot)
        if rise:
            window.move(final + QPoint(0, round(rise * (1 - spot))))

    step(0.0)
    window.show()
    window._motion = Journey(window, step, ms=ms)
    window._motion.go()


def leave(window: QWidget, done: Callable[[], None], ms: int = QUICK) -> None:
    if not enabled() or not window.isVisible():
        done()
        return
    if (before := getattr(window, "_motion", None)) is not None:
        before.stop()
    start = window.windowOpacity()
    window._motion = Journey(window, lambda spot: window.setWindowOpacity(start * (1 - spot)), done, ms)
    window._motion.go()


def stay(window: QWidget) -> None:
    if (before := getattr(window, "_motion", None)) is not None:
        before.stop()
        window._motion = None
    window.setWindowOpacity(1.0)


class Closer(Journey):
    def __init__(self, owner: QObject, put: Callable[[float, QPointF | None], None]) -> None:
        super().__init__(owner, self._go_on, ms=NORMAL)
        self._put, self._start, self.target, self._around = put, 1.0, 1.0, None

    def _go_on(self, spot: float) -> None:
        self._put(self.target if spot >= 1 else self._start * (self.target / self._start) ** spot, self._around)

    def to(self, now: float, target: float, around: QPointF | None = None) -> None:
        self.stop()
        self._start, self.target, self._around = now, target, around
        if enabled() and target != now:
            self.go()
        else:
            self._put(target, around)

    def aim(self, now: float) -> float:
        return self.target if self.moving else now


class _Glide(Journey):
    def __init__(self, bar: QScrollBar) -> None:
        super().__init__(bar, self._go_on)
        self.bar, self.start_at, self.target, self._put = bar, 0, 0, 0

    def _go_on(self, spot: float) -> None:
        if self.bar.value() != self._put:
            self.stop()
            return
        self.bar.setValue(round(self.start_at + (self.target - self.start_at) * spot))
        self._put = self.bar.value()

    def to(self, target: int, ms: int) -> None:
        self.stop()
        self.start_at = self._put = self.bar.value()
        self.target = target
        self.setDuration(ms)
        self.go()


def _glide_of(bar: QScrollBar) -> _Glide:
    if not hasattr(bar, "_glide"):
        bar._glide = _Glide(bar)
    return bar._glide


def scroll_to(bar: QScrollBar, value: int, ms: int = NORMAL) -> None:
    value = max(bar.minimum(), min(value, bar.maximum()))
    if enabled() and bar.isEnabled() and value != bar.value():
        _glide_of(bar).to(value, ms)
    else:
        bar.setValue(value)


def turn(bar: QScrollBar, event) -> bool:
    delta = event.angleDelta().y()
    if not delta or delta % _NOTCH or event.modifiers() or not event.pixelDelta().isNull() or not enabled():
        return False
    glide = _glide_of(bar)
    going = glide.moving and (glide.target - bar.value()) * delta < 0
    from_here = glide.target if going else bar.value()
    lines = QGuiApplication.styleHints().wheelScrollLines()
    target = max(bar.minimum(), min(from_here - round(delta / _NOTCH * min(lines * 34, bar.pageStep())), bar.maximum()))
    if target == bar.value():
        return False
    glide.to(target, NORMAL)
    event.accept()
    return True
