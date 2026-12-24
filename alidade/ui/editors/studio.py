from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import replace

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QShortcut
from PySide6.QtWidgets import QButtonGroup, QCheckBox, QHBoxLayout, QLabel, QPlainTextEdit, QSlider, QToolButton, QVBoxLayout, QWidget

from ...tools import photo as engine
from ...tools import sheet, raw_develop
from ...tools.photo import EditState, Shape, Stroke
from ...kinds import Format, format_of
from ..controls import Button, Choice
from .. import dialogs, motion, themes
from .bar import Bar
from .base import Editor, label

_LIGHTS = (
    ("exposure", "Exposure", 30, 10), ("temperature", "Temperature", 100, 1), ("tint", "Tint", 100, 1), ("lights", "Highlights", 100, 1),
    ("shadows", "Shadows", 100, 1), ("contrast", "Contrast", 100, 1), ("saturation", "Saturation", 100, 1), ("sharpness", "Sharpness", 100, 1),
)
_CIRCLE = "circle"
_RATIOS = (("Free", 0.0), ("Original", -1.0), ("Square 1:1", 1.0), ("Circle", _CIRCLE), ("4:3", 4 / 3), ("3:2", 1.5), ("16:9", 16 / 9), ("9:16", 9 / 16), ("4:5", 0.8),
                 ("Letter page", 8.5 / 11), ("A4 page", 1 / math.sqrt(2)), ("ID photo 35×45", 35 / 45))
_COLORS = ("#e5342b", "#ff9f1c", "#ffd60a", "#2fb344", "#2f6bff", "#8a4bff", "#111418", "#ffffff")
_USEFUL_ONES = (("choose", "Select and move", "V"), ("arrow", "Arrow", "A"), ("line", "Line", "L"), ("box", "Box", "B"), ("ellipse", "Circle", "C"),
           ("pencil", "Pen", "P"), ("marker", "Highlighter", "H"), ("text", "Text", "T"), ("number", "Numbered mark", "N"), ("blur", "Pixelate", "X"))
_IN_TWOS = ("arrow", "line", "box", "ellipse", "blur")


class Slider(QSlider):
    def mouseDoubleClickEvent(self, _event) -> None:
        self.setValue(0)

    def wheelEvent(self, event) -> None:
        event.ignore()


def _icon(util: str, color: str) -> QIcon:
    map_view = QPixmap(80, 80)
    map_view.fill(Qt.GlobalColor.transparent)
    p = QPainter(map_view)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    two = ((0.2, 0.8), (0.82, 0.2))
    if util == "choose":
        p.setPen(QPen(QColor(color), 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolygon(QPolygonF([QPointF(*q) for q in ((24, 14), (24, 62), (36, 51), (45, 68), (53, 64), (45, 48), (60, 46))]))
    elif util == "blur":
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(4):
            for j in range(4):
                tone = QColor(color)
                tone.setAlphaF((1.0, 0.35, 0.7, 0.15)[(i * 3 + j * j) % 4])
                p.fillRect(12 + i * 14, 12 + j * 14, 14, 14, tone)
    elif util == "marker":
        engine.paint(p, (Stroke("pencil", ((0.18, 0.5), (0.85, 0.5)), "#ffd60a", 0.32), Stroke("line", ((0.18, 0.5), (0.85, 0.5)), color, 0.06)), 80, 80)
    elif util == "text":
        p.setPen(QPen(QColor(color), 7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(18, 18, 62, 18)
        p.drawLine(40, 18, 40, 64)
    elif util == "number":
        p.setPen(QPen(QColor(color), 6))
        p.drawEllipse(12, 12, 56, 56)
        p.drawLine(41, 28, 41, 53)
        p.drawLine(41, 28, 34, 33)
    else:
        points = {"pencil": ((0.15, 0.7), (0.35, 0.25), (0.55, 0.8), (0.85, 0.3)), "box": ((0.17, 0.25), (0.83, 0.75)), "ellipse": ((0.15, 0.22), (0.85, 0.78))}.get(util, two)
        engine.paint(p, (Stroke(util, points, color, 0.085),), 80, 80)
    p.end()
    return QIcon(map_view)


class CanvasArea(QWidget):
    cropped = Signal(object, bool)
    corners_moved = Signal(object)
    is_drawn = Signal(object)
    changed = Signal(int, object, bool)
    chosen_one = Signal(int)
    write = Signal(object, int)

    def __init__(self) -> None:
        super().__init__()
        self.map_view: QPixmap | None = None
        self.notice = "Opening…"
        self.mode_name = "crop"
        self.edit_state = EditState()
        self.corners: list[tuple[float, float]] = []
        self.ratio = 0.0
        self.util, self.color, self.thickness, self.fill_brush = "arrow", _COLORS[0], 0.005, False
        self.current = -1
        self.zoom, self.center = 1.0, QPointF(0.5, 0.5)
        self._closer = motion.Closer(self, self._zoom_to)
        self._gesture: tuple | None = None
        self._new_item: Stroke | None = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(320, 240)
        self.setAccessibleName("Photo preview")

    @property
    def region(self) -> QRectF:
        if self.mode_name in ("crop", "corners"):
            return QRectF(0, 0, 1, 1)
        x0, y0, x1, y1 = self.edit_state.shape.crop
        return QRectF(x0, y0, x1 - x0, y1 - y0)

    @property
    def frame(self) -> QRectF:
        if self.map_view is None:
            return QRectF(0, 0, 1, 1)
        w, h, r = self.map_view.width(), self.map_view.height(), self.region
        margin = 26 if self.mode_name in ("crop", "corners") else 6
        bottom = 62 if self.mode_name == "sketch" else 0
        width, height = max(40, self.width() - 2 * margin), max(40, self.height() - 2 * margin - bottom)
        e = min(width / (r.width() * w), height / (r.height() * h)) * self.zoom
        middle = r.center() if self.zoom <= 1 else QPointF(r.x() + r.width() * self.center.x(), r.y() + r.height() * self.center.y())
        return QRectF(self.width() / 2 - middle.x() * w * e, (self.height() - bottom) / 2 - middle.y() * h * e, w * e, h * e)

    def to_screen(self, x: float, y: float) -> QPointF:
        m = self.frame
        return QPointF(m.x() + x * m.width(), m.y() + y * m.height())

    def to_photo(self, p: QPointF, inside: bool = True) -> tuple[float, float]:
        m, r = self.frame, self.region
        x, y = (p.x() - m.x()) / m.width(), (p.y() - m.y()) / m.height()
        return (min(max(x, r.left()), r.right()), min(max(y, r.top()), r.bottom())) if inside else (x, y)

    def fit_in(self) -> None:
        self.zoom, self.center = 1.0, QPointF(0.5, 0.5)
        self.update()

    def wheelEvent(self, event) -> None:
        if self.map_view is None:
            return
        target = self._closer.aim(self.zoom) * (1.25 if event.angleDelta().y() > 0 else 0.8)
        self._closer.to(self.zoom, min(16.0, max(1.0, target)), event.position())

    def _zoom_to(self, zoom: float, around: QPointF) -> None:
        x, y = self.to_photo(around, False)
        self.zoom = zoom
        if self.zoom <= 1.001:
            self.fit_in()
            return
        nx, ny = self.to_photo(around, False)
        r = self.region
        self._center_on(self.center + QPointF((x - nx) / r.width(), (y - ny) / r.height()))

    def _center_on(self, c: QPointF) -> None:
        self.center = QPointF(min(max(c.x(), 0), 1), min(max(c.y(), 0), 1))
        self.update()

    def _grip(self, p: QPointF) -> str:
        x0, y0, x1, y1 = self.edit_state.shape.crop
        a, b = self.to_screen(x0, y0), self.to_screen(x1, y1)
        near = lambda v, w: abs(v - w) < 13
        vertical = "n" if near(p.y(), a.y()) else "s" if near(p.y(), b.y()) else ""
        horizontal = "w" if near(p.x(), a.x()) else "e" if near(p.x(), b.x()) else ""
        if not (a.x() - 13 < p.x() < b.x() + 13 and a.y() - 13 < p.y() < b.y() + 13):
            return ""
        return vertical + horizontal or "move"

    def _low(self, p: QPointF) -> int:
        m = self.frame
        for n in range(len(self.edit_state.strokes) - 1, -1, -1):
            t = self.edit_state.strokes[n]
            q = [self.to_screen(*c) for c in t.points]
            if t.kind in ("arrow", "line", "pencil", "marker"):
                route = QPainterPath(q[0])
                for c in q[1:]:
                    route.lineTo(c)
                from PySide6.QtGui import QPainterPathStroker

                eraser = QPainterPathStroker()
                eraser.setWidth(max(16.0, t.thickness * max(m.width(), m.height()) * (5 if t.kind == "marker" else 1.5)))
                if eraser.createStroke(route).contains(p):
                    return n
            elif engine.box_of(t, m.width(), m.height()).translated(m.topLeft()).adjusted(-5, -5, 5, 5).contains(p):
                return n
        return -1

    def _tip(self, p: QPointF) -> int:
        if 0 <= self.current < len(self.edit_state.strokes) and (t := self.edit_state.strokes[self.current]).kind in _IN_TWOS:
            for n, c in enumerate(t.points):
                if (self.to_screen(*c) - p).manhattanLength() < 14:
                    return n
        return -1

    def mousePressEvent(self, event) -> None:
        if self.map_view is None:
            return
        p = event.position()
        if event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
            self._gesture = ("hand", p, self.center)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        where = self.to_photo(p)
        if self.mode_name == "crop":
            part = self._grip(p) or "new"
            if part == "move" and self.edit_state.shape.crop == (0.0, 0.0, 1.0, 1.0):
                part = "new"
            self._gesture = (part, where, self.edit_state.shape.crop)
        elif self.mode_name == "corners":
            distances = [(self.to_screen(*c) - p).manhattanLength() for c in self.corners]
            n = int(np.argmin(distances))
            self._gesture = ("corner", n, None) if distances[n] < 90 else None
        elif self.mode_name == "sketch":
            self._begin_drawing(p, where)
        self.update()

    def _begin_drawing(self, p: QPointF, where: tuple[float, float]) -> None:
        tip = self._tip(p)
        if tip >= 0:
            self._gesture = ("tip", tip, self.edit_state.strokes[self.current])
        elif self.util == "choose":
            self.choose(self._low(p))
            self._gesture = ("carry", where, self.edit_state.strokes[self.current]) if self.current >= 0 else None
        elif self.util == "text":
            self.write.emit(where, -1)
        elif self.util == "number":
            how_many_files = [int(t.text) for t in self.edit_state.strokes if t.kind == "number" and t.text.isdigit()]
            self.is_drawn.emit(Stroke("number", (where,), self.color, self.thickness, str(max(how_many_files, default=0) + 1)))
        else:
            self.choose(-1)
            self._new_item = Stroke(self.util, (where, where) if self.util in _IN_TWOS else (where,), self.color, self.thickness, fill_brush=self.fill_brush)
            self._gesture = ("stroke", where, None)

    def choose(self, n: int) -> None:
        if n != self.current:
            self.current = n
            self.chosen_one.emit(n)
            self.update()

    def mouseDoubleClickEvent(self, event) -> None:
        if self.mode_name == "sketch" and (n := self._low(event.position())) >= 0 and self.edit_state.strokes[n].kind in ("text", "number"):
            self._gesture = None
            self.write.emit(self.edit_state.strokes[n].points[0], n)
        elif self.mode_name == "light_level":
            self.fit_in()

    def mouseMoveEvent(self, event) -> None:
        p = event.position()
        if self._gesture is None:
            self._cursor(p)
            return
        what, datum_value, before = self._gesture
        m = self.frame
        if what == "hand":
            r = self.region
            self._center_on(before - QPointF((p.x() - datum_value.x()) / (m.width() * r.width()), (p.y() - datum_value.y()) / (m.height() * r.height())))
            return
        now = self.to_photo(p)
        straight = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if what == "corner":
            self.corners[datum_value] = now
            self.corners_moved.emit(list(self.corners))
        elif what == "stroke":
            self._new_item = replace(self._new_item, points=(datum_value, self._straight_line(self._new_item.kind, datum_value, now) if straight else now) if self.util in _IN_TWOS
                                  else (*self._new_item.points, now))
        elif what == "tip":
            another = before.points[1 - datum_value]
            points = list(before.points)
            points[datum_value] = self._straight_line(before.kind, another, now) if straight else now
            self.changed.emit(self.current, replace(before, points=tuple(points)), False)
        elif what == "carry":
            dx, dy = now[0] - datum_value[0], now[1] - datum_value[1]
            self.changed.emit(self.current, replace(before, points=tuple((x + dx, y + dy) for x, y in before.points)), False)
        else:
            self.cropped.emit(self._crop(what, datum_value, before, now, straight), False)
        self.update()

    def _straight_line(self, kind: str, start_at: tuple[float, float], until: tuple[float, float]) -> tuple[float, float]:
        w, h = self.map_view.width(), self.map_view.height()
        dx, dy = (until[0] - start_at[0]) * w, (until[1] - start_at[1]) * h
        if kind in ("arrow", "line"):
            angle, length = round(math.atan2(dy, dx) / (math.pi / 4)) * (math.pi / 4), math.hypot(dx, dy)
            dx, dy = length * math.cos(angle), length * math.sin(angle)
        else:
            side = max(abs(dx), abs(dy))
            dx, dy = math.copysign(side, dx), math.copysign(side, dy)
        return start_at[0] + dx / w, start_at[1] + dy / h

    def _crop(self, part: str, start_at, before, now, square: bool) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = before
        minimum = 0.02
        if part == "move":
            w, h = x1 - x0, y1 - y0
            x = min(max(x0 + now[0] - start_at[0], 0), 1 - w)
            y = min(max(y0 + now[1] - start_at[1], 0), 1 - h)
            return x, y, x + w, y + h
        ratio = self.ratio or (1.0 if square else 0.0)
        r = ratio * self.map_view.height() / self.map_view.width()
        if part == "new":
            x0, y0, x1, y1 = start_at[0], start_at[1], start_at[0], start_at[1]
            part = ("s" if now[1] >= y0 else "n") + ("e" if now[0] >= x0 else "w")
        x0 = min(now[0], x1 - minimum) if "w" in part else x0
        x1 = max(now[0], x0 + minimum) if "e" in part else x1
        y0 = min(now[1], y1 - minimum) if "n" in part else y0
        y1 = max(now[1], y0 + minimum) if "s" in part else y1
        if r:
            w, h = x1 - x0, y1 - y0
            if len(part) == 2:
                w = max(w, h * r)
                w = min(w, x1 if "w" in part else 1 - x0, (y1 if "n" in part else 1 - y0) * r)
                h = w / r
                x0, x1 = (x1 - w, x1) if "w" in part else (x0, x0 + w)
                y0, y1 = (y1 - h, y1) if "n" in part else (y0, y0 + h)
            else:
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                if part in "ns":
                    w = min(h * r, 2 * min(cx, 1 - cx))
                    h = w / r
                    x0, x1 = cx - w / 2, cx + w / 2
                    y0, y1 = (y1 - h, y1) if part == "n" else (y0, y0 + h)
                else:
                    h = min(w / r, 2 * min(cy, 1 - cy))
                    w = h * r
                    y0, y1 = cy - h / 2, cy + h / 2
                    x0, x1 = (x1 - w, x1) if part == "w" else (x0, x0 + w)
        return max(0.0, x0), max(0.0, y0), min(1.0, x1), min(1.0, y1)

    def mouseReleaseEvent(self, _event) -> None:
        if self._gesture is None:
            return
        what, datum_value, before = self._gesture
        self._gesture = None
        self.unsetCursor()
        if what == "stroke":
            new_item, self._new_item = self._new_item, None
            a, b = self.to_screen(*new_item.points[0]), self.to_screen(*new_item.points[-1])
            if new_item.kind in ("pencil",) or (a - b).manhattanLength() > 6 or len(new_item.points) > 3:
                self.is_drawn.emit(new_item)
        elif what in ("tip", "carry"):
            if self.edit_state.strokes[self.current] != before:
                self.changed.emit(self.current, self.edit_state.strokes[self.current], True)
        elif what not in ("hand", "corner"):
            x0, y0, x1, y1 = self.edit_state.shape.crop
            small = what == "new" and min((x1 - x0) * self.frame.width(), (y1 - y0) * self.frame.height()) < 12
            self.cropped.emit(before if small else self.edit_state.shape.crop, True)
        self.update()

    def _cursor(self, p: QPointF) -> None:
        shape = Qt.CursorShape.ArrowCursor
        if self.map_view is None:
            pass
        elif self.mode_name == "crop":
            shape = {"nw": Qt.CursorShape.SizeFDiagCursor, "se": Qt.CursorShape.SizeFDiagCursor, "ne": Qt.CursorShape.SizeBDiagCursor,
                     "sw": Qt.CursorShape.SizeBDiagCursor, "n": Qt.CursorShape.SizeVerCursor, "s": Qt.CursorShape.SizeVerCursor,
                     "e": Qt.CursorShape.SizeHorCursor, "w": Qt.CursorShape.SizeHorCursor, "move": Qt.CursorShape.SizeAllCursor,
                     }.get(self._grip(p), Qt.CursorShape.CrossCursor)
        elif self.mode_name == "corners":
            shape = Qt.CursorShape.CrossCursor
        elif self.mode_name == "sketch":
            if self._tip(p) >= 0:
                shape = Qt.CursorShape.PointingHandCursor
            elif self.util == "choose":
                shape = Qt.CursorShape.SizeAllCursor if self._low(p) >= 0 else Qt.CursorShape.ArrowCursor
            else:
                shape = Qt.CursorShape.IBeamCursor if self.util == "text" else Qt.CursorShape.CrossCursor
        self.setCursor(shape)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        if self.map_view is None:
            p.setPen(QColor(themes.current().soft))
            p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), self.notice)
            return
        m, r = self.frame, self.region
        seen = QRectF(m.x() + r.x() * m.width(), m.y() + r.y() * m.height(), r.width() * m.width(), r.height() * m.height())
        p.save()
        if self.edit_state.shape.is_round and self.mode_name not in ("crop", "corners"):
            circle = QPainterPath()
            circle.addEllipse(seen)
            p.setClipPath(circle)
        else:
            p.setClipRect(seen)
        if self.map_view.hasAlphaChannel():
            p.fillRect(seen, QColor("#cfd3d8"))
            p.fillRect(seen, Qt.BrushStyle.DiagCrossPattern)
        p.drawPixmap(m, self.map_view, QRectF(self.map_view.rect()))
        if self.mode_name != "corners":
            p.translate(m.topLeft())
            strokes = self.edit_state.strokes + ((self._new_item,) if self._new_item else ())
            engine.paint(p, tuple(t for t in strokes if t.kind != "blur"), m.width(), m.height())
            if self._new_item and self._new_item.kind == "blur":
                p.setPen(QPen(QColor("#ffffff"), 1, Qt.PenStyle.DashLine))
                p.setBrush(QColor(20, 22, 26, 130))
                p.drawRect(engine.box_of(self._new_item, m.width(), m.height()))
        p.restore()
        if self.mode_name == "crop":
            self._paint_crop(p, m)
        elif self.mode_name == "corners":
            self._paint_corners(p, m)
        elif self.mode_name == "sketch" and 0 <= self.current < len(self.edit_state.strokes):
            t = self.edit_state.strokes[self.current]
            p.setPen(QPen(QColor(themes.current().mark), 1.4, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            if t.kind not in ("arrow", "line"):
                p.drawRect(engine.box_of(t, m.width(), m.height()).translated(m.topLeft()).adjusted(-3, -3, 3, 3))
            p.setPen(QPen(QColor(themes.current().mark), 1.6))
            p.setBrush(QColor("#ffffff"))
            for c in t.points if t.kind in _IN_TWOS else ():
                p.drawEllipse(self.to_screen(*c), 5, 5)

    def _paint_crop(self, p: QPainter, m: QRectF) -> None:
        x0, y0, x1, y1 = self.edit_state.shape.crop
        box = QRectF(self.to_screen(x0, y0), self.to_screen(x1, y1))
        outside = QPainterPath()
        outside.addRect(m)
        inside = QPainterPath()
        inside.addEllipse(box) if self.edit_state.shape.is_round else inside.addRect(box)
        p.fillPath(outside - inside, QColor(10, 12, 15, 165))
        p.setPen(QPen(QColor(255, 255, 255, 110 if self._gesture else 60), 1))
        for i in (1, 2):
            p.drawLine(QPointF(box.x() + box.width() * i / 3, box.y()), QPointF(box.x() + box.width() * i / 3, box.bottom()))
            p.drawLine(QPointF(box.x(), box.y() + box.height() * i / 3), QPointF(box.right(), box.y() + box.height() * i / 3))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#ffffff"), 1.4))
        p.drawPath(inside)
        for color, thickness in ((QColor(10, 12, 15, 170), 7), (QColor("#ffffff"), 4)):
            p.setPen(QPen(color, thickness, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            self._corner_marks(p, box)

    @staticmethod
    def _corner_marks(p: QPainter, box: QRectF) -> None:
        l = min(20.0, box.width() / 4, box.height() / 4)
        for x, sx in ((box.left(), 1), (box.right(), -1)):
            for y, sy in ((box.top(), 1), (box.bottom(), -1)):
                p.drawLine(QPointF(x, y), QPointF(x + sx * l, y))
                p.drawLine(QPointF(x, y), QPointF(x, y + sy * l))
        c = box.center()
        for a, b in ((QPointF(c.x() - l / 2, box.top()), QPointF(c.x() + l / 2, box.top())), (QPointF(c.x() - l / 2, box.bottom()), QPointF(c.x() + l / 2, box.bottom())),
                     (QPointF(box.left(), c.y() - l / 2), QPointF(box.left(), c.y() + l / 2)), (QPointF(box.right(), c.y() - l / 2), QPointF(box.right(), c.y() + l / 2))):
            p.drawLine(a, b)

    def _paint_corners(self, p: QPainter, m: QRectF) -> None:
        q = QPolygonF([self.to_screen(*c) for c in self.corners])
        outside, inside = QPainterPath(), QPainterPath()
        outside.addRect(m)
        inside.addPolygon(q)
        inside.closeSubpath()
        p.fillPath(outside - inside, QColor(10, 12, 15, 150))
        p.setPen(QPen(QColor(themes.current().mark), 2.4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolygon(q)
        p.setBrush(QColor("#ffffff"))
        for c in q:
            p.drawEllipse(c, 8, 8)
        if self._gesture and self._gesture[0] == "corner":
            x, y = self.corners[self._gesture[1]]
            side, radius = 150.0, max(self.map_view.width(), self.map_view.height()) / 26
            spot = QRectF(14 if x > 0.5 else self.width() - side - 14, 14, side, side)
            crop = QPainterPath()
            crop.addEllipse(spot)
            p.save()
            p.setClipPath(crop)
            p.fillRect(spot, QColor("#111418"))
            p.drawPixmap(spot, self.map_view, QRectF(x * self.map_view.width() - radius, y * self.map_view.height() - radius, 2 * radius, 2 * radius))
            p.restore()
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor("#ffffff"), 2))
            p.drawEllipse(spot)
            p.setPen(QPen(QColor(themes.current().mark), 1.4))
            p.drawLine(spot.center() - QPointF(12, 0), spot.center() + QPointF(12, 0))
            p.drawLine(spot.center() - QPointF(0, 12), spot.center() + QPointF(0, 12))


class _Text(QPlainTextEdit):
    ready = Signal(str)

    def __init__(self, parent_item: QWidget, text: str, color: str, height: float) -> None:
        super().__init__(text, parent_item)
        self._done = False
        background = "#f4f5f7" if QColor(color).lightnessF() < 0.6 else "#22252a"
        self.setStyleSheet(f"QPlainTextEdit {{ color: {color}; background: {background}; border: 2px solid {themes.current().mark}; border-radius: 6px; padding: 2px;"
                           f" font-family: 'Segoe UI'; font-weight: 600; font-size: {max(12, round(height))}px; }}")
        self.setAccessibleName("Text on the photo")
        self.textChanged.connect(self._measure_it)
        self._measure_it()

    def _measure_it(self) -> None:
        measurements_list = self.fontMetrics()
        text_lines = self.toPlainText().split("\n")
        self.resize(max(140, max(measurements_list.horizontalAdvance(r) for r in text_lines) + 40), measurements_list.lineSpacing() * len(text_lines) + 24)

    def _finish(self) -> None:
        if not self._done:
            self._done = True
            self.ready.emit(self.toPlainText().strip())
            self.deleteLater()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self._finish()

    def keyPressEvent(self, event) -> None:
        ctrl = event.modifiers() & Qt.KeyboardModifier.ControlModifier
        if event.key() == Qt.Key.Key_Escape or ctrl and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._finish()
        else:
            super().keyPressEvent(event)


class Studio(Editor):
    title = "Edit photo"

    def build(self) -> None:
        self.light = self.theme.light
        self.base: np.ndarray | None = None
        self.alpha: np.ndarray | None = None
        self.edit_state = EditState()
        self.size_value = (0, 0)
        self._back: list[EditState] = []
        self._forward: list[EditState] = []
        self._group = ""
        self._was_round, self._format_before = False, ""
        self._cache: dict[str, tuple[object, np.ndarray]] = {}
        self._entry: _Text | None = None
        self.canvas_area = CanvasArea()
        self.center.addWidget(self.canvas_area, 1)

        row = QHBoxLayout()
        row.setSpacing(4)
        self.modes = QButtonGroup(self)
        self.pages: list[QWidget] = []
        for n, (text, page) in enumerate((("Crop", self._crop_panel()), ("Light", self._light_panel()), ("Draw", self._drawing_panel()))):
            button = Button(text)
            button.setObjectName("switch")
            button.setCheckable(True)
            button.setChecked(n == 0)
            self.modes.addButton(button, n)
            row.addWidget(button, 1)
            self.pages.append(page)
        self.modes.idClicked.connect(self._mode_name)
        self.panel.addLayout(row)
        for n, page in enumerate(self.pages):
            page.setVisible(n == 0)
            self.panel.addWidget(page)
        self.panel.addStretch(1)

        row = QHBoxLayout()
        self.undo, self.redo = Button("Undo"), Button("Redo")
        self.undo.clicked.connect(lambda: self._go_back(self._back, self._forward))
        self.redo.clicked.connect(lambda: self._go_back(self._forward, self._back))
        for button in (self.undo, self.redo):
            row.addWidget(button)
        self.panel.addLayout(row)
        self.compare = Button("Hold to see the original")
        self.compare.pressed.connect(lambda: self._view_original(True))
        self.compare.released.connect(lambda: self._view_original(False))
        self.panel.addWidget(self.compare)
        row = QHBoxLayout()
        row.addWidget(QLabel("Save as"), 1)
        self.fmt = Choice()
        self.fmt.setAccessibleName("Format to save in")
        own = self.path.suffix.lower().lstrip(".")
        options = [own] if own in ("jpg", "jpeg", "png", "webp", "avif", "tiff", "heic") else []
        for ext in dict.fromkeys([*options, "jpg", "png", "webp", "avif", "tiff"]):
            self.fmt.addItem(ext.upper(), ext)
        self.fmt.activated.connect(lambda _i: self._refresh())
        row.addWidget(self.fmt)
        self.panel.addLayout(row)
        self.metadata = QCheckBox("Keep date, camera and location")
        self.metadata.setChecked(True)
        self.panel.addWidget(self.metadata)

        self.bar = Bar(self.canvas_area)
        self.useful_ones: dict[str, QToolButton] = {}
        letter = self.theme.text
        for util, name, key_name in _USEFUL_ONES:
            button = self.bar.button("", name, lambda u=util: self._util(u), key_name, choosable=True)
            button.setIcon(_icon(util, letter))
            self.useful_ones[util] = button
            QShortcut(QKeySequence(key_name), self.canvas_area, lambda u=util: self.canvas_area.mode_name == "sketch" and self._util(u), context=Qt.ShortcutContext.WidgetShortcut)
        self.bar.hide()
        self._util("arrow")

        for key_name, do_it in ((QKeySequence.StandardKey.Undo, self.undo.click), (QKeySequence.StandardKey.Redo, self.redo.click)):
            QShortcut(QKeySequence(key_name), self, do_it)
        for key_name in ("Delete", "Backspace"):
            QShortcut(QKeySequence(key_name), self.canvas_area, self._delete_item, context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence("0"), self.canvas_area, self.canvas_area.fit_in, context=Qt.ShortcutContext.WidgetShortcut)
        self.canvas_area.cropped.connect(self._cropped)
        self.canvas_area.is_drawn.connect(self._is_drawn)
        self.canvas_area.changed.connect(self._changed)
        self.canvas_area.chosen_one.connect(self._chosen_one)
        self.canvas_area.write.connect(self._write)
        self._soon = QTimer(self, singleShot=True, interval=12)
        self._soon.timeout.connect(self._draw)
        self.button.setEnabled(False)
        self._refresh()
        self.in_background(self._read, self._was_read)

    def _panel_sheet(self) -> tuple[QWidget, QVBoxLayout]:
        w = QWidget()
        box = QVBoxLayout(w)
        box.setContentsMargins(0, 6, 0, 0)
        box.setSpacing(8)
        return w, box

    def _slider(self, box: QVBoxLayout, name: str, minimum: int, maximum: int, move_it: Callable[[int], None], read: Callable[[int], str]) -> Slider:
        row = QHBoxLayout()
        row.addWidget(QLabel(name), 1)
        value = QLabel(read(0))
        value.setObjectName("secondary")
        row.addWidget(value)
        box.addLayout(row)
        control = Slider(Qt.Orientation.Horizontal)
        control.setRange(minimum, maximum)
        control.setAccessibleName(name)
        control.valueChanged.connect(lambda v: (value.setText(read(v)), move_it(v)))
        box.addWidget(control)
        return control

    def _crop_panel(self) -> QWidget:
        w, box = self._panel_sheet()
        self.ratio = Choice()
        self.ratio.setAccessibleName("Shape")
        for name, value in _RATIOS:
            self.ratio.addItem(name, value)
        self.ratio.currentIndexChanged.connect(self._ratio)
        box.addWidget(self.ratio)
        row = QHBoxLayout()
        for text, do_it in (("⟲ Left", lambda: self._rotate(3)), ("⟳ Right", lambda: self._rotate(1)), ("⇋ Flip", self._flip)):
            button = Button(text)
            button.setStyleSheet("padding: 8px 4px;")
            button.clicked.connect(lambda _=False, h=do_it: h())
            row.addWidget(button)
        box.addLayout(row)
        self.angle = self._slider(box, "Straighten", -300, 300, lambda v: self._shape(angle=v / 10, group="angle"), lambda v: f"{v / 10:+.1f}°" if v else "0°")
        box.addSpacing(6)
        box.addWidget(label("Paper, sign or whiteboard", "sectionTitle"))
        self.fix_it = Button("Fix the perspective…")
        self.fix_it.clicked.connect(self._fix_it)
        box.addWidget(self.fix_it)
        self.remove_correction = Button("Undo the perspective")
        self.remove_correction.clicked.connect(lambda: self._put_corners(None))
        box.addWidget(self.remove_correction)
        self.paper = Choice()
        self.paper.setAccessibleName("Clean up the paper")
        for name, value in (("Leave it as a photo", ""), ("Clean up like a scan", "color"), ("Black and white scan", "black")):
            self.paper.addItem(name, value)
        self.paper.currentIndexChanged.connect(lambda _i: self._apply(replace(self.edit_state, paper=self.paper.currentData())))
        box.addWidget(self.paper)
        return w

    def _light_panel(self) -> QWidget:
        w, box = self._panel_sheet()
        row = QHBoxLayout()
        auto, zeros = Button("Auto"), Button("Reset")
        auto.clicked.connect(lambda: self.base is not None and self._apply(replace(self.edit_state, light_level=raw_develop.automatic(self.base))))
        zeros.clicked.connect(lambda: self._apply(replace(self.edit_state, light_level=raw_develop.Settings())))
        row.addWidget(auto)
        row.addWidget(zeros)
        box.addLayout(row)
        self.controls: dict[str, tuple[Slider, int]] = {}
        for key, name, cap, divider in _LIGHTS:
            control = self._slider(box, name, 0 if key == "sharpness" else -cap, cap,
                                       lambda v, c=key, d=divider: self._apply(replace(self.edit_state, light_level=replace(self.edit_state.light_level, **{c: v / d})), c),
                                       lambda v, d=divider: f"{v / d:+g}" if v else "0")
            self.controls[key] = (control, divider)
        box.addWidget(label("Double-click a slider to reset it."))
        return w

    def _drawing_panel(self) -> QWidget:
        w, box = self._panel_sheet()
        box.addWidget(label("Color", "sectionTitle"))
        self.samples: dict[str, Button] = {}
        for n in range(0, len(_COLORS), 4):
            row = QHBoxLayout()
            for color in _COLORS[n : n + 4]:
                button = Button()
                button.setFixedHeight(30)
                button.setCheckable(True)
                button.setAccessibleName(f"Color {color}")
                button.setStyleSheet(f"QPushButton {{ background: {color}; border: 1px solid #7d858f; border-radius: 15px; }}"
                                    f"QPushButton:checked {{ border: 3px solid {self.theme.accent}; }}")
                button.clicked.connect(lambda _=False, c=color: self._style_text(color=c))
                row.addWidget(button)
                self.samples[color] = button
            box.addLayout(row)
        other = Button("Another color…")
        other.clicked.connect(self._other_color)
        box.addWidget(other)
        self.thickness = self._slider(box, "Size", 1, 40, lambda v: self._style_text(thickness=v / 2000), lambda v: str(v))
        self.thickness.setValue(10)
        self.fill_brush = QCheckBox("Fill boxes and circles")
        self.fill_brush.toggled.connect(lambda on: self._style_text(fill_brush=on))
        box.addWidget(self.fill_brush)
        box.addSpacing(4)
        box.addWidget(label("Shift draws straight lines and squares. The wheel zooms and the right button moves the photo. Double-click a text to change it."))
        return w

    def _read(self):
        import cv2

        from ...tools.image import open_item

        linear = raw_develop.read(self.path, fast=True)
        height, width = linear.shape[:2]
        alpha = None
        if format_of(self.path) != Format.RAW:
            original = open_item(self.path)
            if "A" in original.mode or "transparency" in original.info:
                alpha = np.asarray(original.convert("RGBA").getchannel("A"))
        else:
            width, height = width * 2, height * 2
        scale = 1400 / max(linear.shape[:2])
        if scale < 1:
            linear = cv2.resize(linear, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            if alpha is not None:
                alpha = cv2.resize(alpha, linear.shape[1::-1], interpolation=cv2.INTER_AREA)
        return linear, alpha, (width, height)

    def _was_read(self, read_so_far) -> None:
        self.base, self.alpha, self.size_value = read_so_far
        self.button.setEnabled(True)
        self._draw()
        self.canvas_area.setFocus()

    def failure(self, text: str) -> None:
        if self.base is None:
            self.canvas_area.notice = text
            self.canvas_area.update()
        else:
            self.notify(text)

    def _apply(self, new_one: EditState, group: str = "", settle: bool = True) -> None:
        if new_one == self.edit_state or getattr(self, "_putting", False):
            return
        if not group or group != self._group:
            self._back.append(self.edit_state)
            self._forward.clear()
        self._group = group if settle or group else ""
        self.edit_state = new_one
        self._refresh()
        self._soon.start()

    def _go_back(self, origin: list, a: list) -> None:
        if origin:
            a.append(self.edit_state)
            self.edit_state = origin.pop()
            self._group = ""
            self.canvas_area.choose(-1)
            self._refresh()
            self._soon.start()

    def _refresh(self) -> None:
        self._putting = True
        e = self.edit_state
        self.angle.setValue(round(e.shape.angle * 10))
        if e.shape.is_round != (self.ratio.currentData() == _CIRCLE):
            self.ratio.setCurrentIndex(self.ratio.findData(_CIRCLE) if e.shape.is_round else 0)
            self.canvas_area.ratio = 1.0 if e.shape.is_round else 0.0
        if e.shape.is_round != self._was_round:
            self._was_round = e.shape.is_round
            if e.shape.is_round:
                self._format_before = self.fmt.currentData()
                if self._format_before in ("jpg", "jpeg"):
                    self.fmt.setCurrentIndex(self.fmt.findData("png"))
            elif self._format_before in ("jpg", "jpeg") and self.fmt.currentData() == "png":
                self.fmt.setCurrentIndex(self.fmt.findData(self._format_before))
        self.paper.setCurrentIndex(self.paper.findData(e.paper))
        for key, (control, divider) in self.controls.items():
            control.setValue(round(getattr(e.light_level, key) * divider))
        self._putting = False
        self.remove_correction.setVisible(bool(e.shape.corners))
        self.canvas_area.edit_state = e
        self.canvas_area.update()
        self.undo.setEnabled(bool(self._back))
        self.redo.setEnabled(bool(self._forward))
        self.changes = e != EditState()
        if self.size_value[0] and self.canvas_area.mode_name != "corners":
            _m, w, h = engine.place(replace(e.shape, crop=(0, 0, 1, 1)), *self.size_value)
            x0, y0, x1, y1 = engine.crop_box(e.shape.crop, w, h)
            self.notify(f"{x1 - x0} × {y1 - y0} px" + (". The corners will be see-through." if e.shape.is_round and self.fmt.currentData() not in ("jpg", "jpeg") else
                                                       ". JPG has no transparency: the corners will be white." if e.shape.is_round else ""))

    def _shape(self, group: str = "", **changes) -> None:
        before, after = self.edit_state.shape, replace(self.edit_state.shape, **changes)
        strokes = engine.move_strokes(self.edit_state.strokes, before, after, *self.size_value) if self.size_value[0] else self.edit_state.strokes
        self._apply(replace(self.edit_state, shape=after, strokes=strokes), group)

    def _rotate(self, quarters: int) -> None:
        x0, y0, x1, y1 = self.edit_state.shape.crop
        for _ in range(quarters):
            x0, y0, x1, y1 = 1 - y1, x0, 1 - y0, x1
        self._shape(turn=(self.edit_state.shape.turn + quarters) % 4, crop=(x0, y0, x1, y1))

    def _flip(self) -> None:
        f = self.edit_state.shape
        x0, y0, x1, y1 = f.crop
        self._shape(flip_mode=not f.flip_mode, turn=-f.turn % 4, angle=-f.angle, crop=(1 - x1, y0, 1 - x0, y1))

    def _cropped(self, crop, released: bool) -> None:
        self._apply(replace(self.edit_state, shape=replace(self.edit_state.shape, crop=tuple(crop))), "crop")
        if released:
            self._group = ""

    def _ratio(self) -> None:
        value = self.ratio.currentData()
        if self.canvas_area.map_view is None or getattr(self, "_putting", False):
            return
        is_round = value == _CIRCLE
        value = 1.0 if is_round else value
        w, h = self.canvas_area.map_view.width(), self.canvas_area.map_view.height()
        self.canvas_area.ratio = w / h if value < 0 else value
        crop = self.edit_state.shape.crop
        if value:
            r = self.canvas_area.ratio * h / w
            x0, y0, x1, y1 = self.edit_state.shape.crop
            width = min(1.0, r)
            height = width / r
            x = min(max((x0 + x1 - width) / 2, 0), 1 - width)
            y = min(max((y0 + y1 - height) / 2, 0), 1 - height)
            crop = (x, y, x + width, y + height)
        self._apply(replace(self.edit_state, shape=replace(self.edit_state.shape, crop=crop, is_round=is_round)))

    def _fix_it(self) -> None:
        if self.base is None:
            return
        if self.canvas_area.mode_name == "corners":
            self.canvas_area.mode_name = "crop"
            self.fix_it.setText("Fix the perspective…")
            self.fix_it.setObjectName("")
            self._repaint_button()
            self._put_corners(tuple(self.canvas_area.corners))
            return
        put_ones = self.edit_state.shape.corners
        located_ones = put_ones or sheet.corners(self._with_light(raw_develop.Settings()))
        self.canvas_area.corners = [tuple(c) for c in located_ones or ((0.08, 0.08), (0.92, 0.08), (0.92, 0.92), (0.08, 0.92))]
        self.canvas_area.mode_name = "corners"
        self.canvas_area.fit_in()
        self.fix_it.setText("Apply the corners")
        self.fix_it.setObjectName("primary")
        self._repaint_button()
        self.notify("Put the four dots on the corners of the paper, then apply." if put_ones or not located_ones else "Found the paper. Move the dots if needed, then apply.")
        self._draw()

    def _repaint_button(self) -> None:
        self.fix_it.style().unpolish(self.fix_it)
        self.fix_it.style().polish(self.fix_it)

    def _put_corners(self, corners) -> None:
        if corners:
            q = np.array(corners) * self.size_value
            sides = np.roll(q, -1, 0) - q
            crosses = sides[:, 0] * np.roll(sides, -1, 0)[:, 1] - sides[:, 1] * np.roll(sides, -1, 0)[:, 0]
            if not (crosses > 0).all():
                self._draw()
                self.notify("Those corners cross each other. Try again.")
                return
        self._shape(corners=corners, crop=(0.0, 0.0, 1.0, 1.0), is_round=False)
        self._draw()

    def _util(self, util: str) -> None:
        self.canvas_area.util = util
        for name, button in self.useful_ones.items():
            button.setChecked(name == util)
        if util != "choose":
            self.canvas_area.choose(-1)
        if util == "marker" and self.canvas_area.color == _COLORS[0]:
            self._style_text(color="#ffd60a")
        elif util != "marker" and util != "choose" and self.canvas_area.color == "#ffd60a":
            self._style_text(color=_COLORS[0])
        self.canvas_area.setFocus()

    def _style_text(self, **changes) -> None:
        for key, value in changes.items():
            setattr(self.canvas_area, key, value)
        for color, button in self.samples.items():
            button.setChecked(color == self.canvas_area.color)
        if getattr(self, "_putting", False):
            return
        n = self.canvas_area.current
        if 0 <= n < len(self.edit_state.strokes):
            self._strokes(tuple(replace(t, **changes) if i == n else t for i, t in enumerate(self.edit_state.strokes)), f"style{n}")

    def _other_color(self) -> None:
        if color := dialogs.color(self, self.title, self.canvas_area.color):
            self._style_text(color=color)

    def _strokes(self, strokes: tuple[Stroke, ...], group: str = "") -> None:
        self._apply(replace(self.edit_state, strokes=strokes), group)

    def _is_drawn(self, stroke: Stroke) -> None:
        self._strokes((*self.edit_state.strokes, stroke))
        if stroke.kind in _IN_TWOS:
            self.canvas_area.choose(len(self.edit_state.strokes) - 1)

    def _changed(self, n: int, stroke: Stroke, released: bool) -> None:
        self._strokes(tuple(stroke if i == n else t for i, t in enumerate(self.edit_state.strokes)), f"mover{n}")
        if released:
            self._group = ""

    def _chosen_one(self, n: int) -> None:
        if 0 <= n < len(self.edit_state.strokes):
            t = self.edit_state.strokes[n]
            self._putting = True
            self._style_text(color=t.color)
            self.thickness.setValue(round(t.thickness * 2000))
            self.fill_brush.setChecked(t.fill_brush)
            self._putting = False

    def _delete_item(self) -> None:
        n = self.canvas_area.current
        if self.canvas_area.mode_name == "sketch" and 0 <= n < len(self.edit_state.strokes):
            self.canvas_area.choose(-1)
            self._strokes(tuple(t for i, t in enumerate(self.edit_state.strokes) if i != n))

    def _write(self, where, n: int) -> None:
        old = self.edit_state.strokes[n] if n >= 0 else None
        model = old or Stroke("text", (tuple(where),), self.canvas_area.color, self.canvas_area.thickness)
        m = self.canvas_area.frame
        self._entry = _Text(self.canvas_area, old.text if old else "", model.color, engine.letter_height(model, max(m.width(), m.height())))
        self._entry.move(self.canvas_area.to_screen(*where).toPoint())
        self._entry.ready.connect(lambda text: self._written(text, n, model))
        self._entry.show()
        self._entry.setFocus()

    def _written(self, text: str, n: int, model: Stroke) -> None:
        self._entry = None
        if n < 0:
            if text:
                self._strokes((*self.edit_state.strokes, replace(model, text=text)))
        elif n < len(self.edit_state.strokes):
            self._strokes(tuple(t for i, t in enumerate(self.edit_state.strokes) if i != n) if not text else
                         tuple(replace(t, text=text) if i == n else t for i, t in enumerate(self.edit_state.strokes)))

    @motion.softly()
    def _mode_name(self, n: int) -> None:
        if self.canvas_area.mode_name == "corners":
            self._fix_it()
        self.canvas_area.mode_name = ("crop", "light_level", "sketch")[n]
        self.modes.button(n).setChecked(True)
        for i, page in enumerate(self.pages):
            page.setVisible(i == n)
        self.canvas_area.choose(-1)
        self.canvas_area.fit_in()
        self.bar.setVisible(n == 2)
        self._refresh()
        self.canvas_area.setFocus()

    def _once(self, name: str, key: object, do_it: Callable[[], np.ndarray]) -> np.ndarray:
        if name not in self._cache or self._cache[name][0] != key:
            self._cache[name] = (key, do_it())
        return self._cache[name][1]

    def _with_light(self, light_level: raw_develop.Settings) -> np.ndarray:
        return self._once("light_level", replace(light_level), lambda: raw_develop.apply(self.base, light_level))

    def _draw(self) -> None:
        if self.base is None:
            return
        e = self.edit_state
        shape = Shape() if self.canvas_area.mode_name == "corners" else replace(e.shape, crop=(0.0, 0.0, 1.0, 1.0))
        paper = "" if self.canvas_area.mode_name == "corners" else e.paper
        blurs = () if self.canvas_area.mode_name == "corners" else tuple(t for t in e.strokes if t.kind == "blur")

        def placed() -> np.ndarray:
            photo = engine._carry(self._with_light(e.light_level), shape)
            photo = sheet.clean(photo, paper == "black") if paper else photo
            return photo if self.alpha is None else np.dstack([photo, engine._carry(self.alpha, shape)])

        photo = self._once("placed", (replace(e.light_level), shape, paper), placed)
        self._show_it(engine.blur_area(photo, blurs))

    def _show_it(self, photo: np.ndarray) -> None:
        photo = np.ascontiguousarray(photo)
        height, width, channels = photo.shape
        fmt = QImage.Format.Format_RGBA8888 if channels == 4 else QImage.Format.Format_RGB888
        self.canvas_area.map_view = QPixmap.fromImage(QImage(photo.data, width, height, width * channels, fmt))
        self.canvas_area.update()

    def _view_original(self, on: bool) -> None:
        if self.base is None:
            return
        if on:
            self._previous_mode, self.canvas_area.mode_name, self.canvas_area.edit_state = self.canvas_area.mode_name, "light_level", EditState()
            self._show_it(raw_develop.apply(self.base, raw_develop.Settings()))
        else:
            self.canvas_area.mode_name, self.canvas_area.edit_state = self._previous_mode, self.edit_state
            self._draw()

    def save(self) -> None:
        if self._entry is not None:
            self._entry._finish()
        if self.canvas_area.mode_name == "corners":
            self._fix_it()
        self.deliver("photo", "Edit", self.fmt.currentData(), engine.save, " (edited)", edit_state=self.edit_state.as_dict(),
                      metadata=self.metadata.isChecked())

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape and self.canvas_area.mode_name == "corners":
            self.canvas_area.corners = list(self.edit_state.shape.corners or ())
            self.canvas_area.mode_name = "crop"
            self.fix_it.setText("Fix the perspective…")
            self.fix_it.setObjectName("")
            self._repaint_button()
            self._refresh()
            self._draw()
        else:
            super().keyPressEvent(event)
