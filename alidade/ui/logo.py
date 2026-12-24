from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPen, QPixmap, QPolygonF

WHITE = "#ffffff"
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def paint(p: QPainter, side: float) -> None:
    tiny = side < 28
    small = side < 44
    top, half, foot, leg = (48, 78, 206, 36) if tiny else (50, 74, 203, 32) if small else (52, 72, 200, 30)
    peak, base = (152, 24) if tiny else (143, 28) if small else (140, 29)
    above, below, grey = ("#343438", "#232326", "#b4b4ba") if small else ("#1c1c1e", "#0b0b0c", "#8e8e93")
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(side / 256, side / 256)
    margin = 0 if small else 6
    fill = QLinearGradient(0, 0, 0, 256)
    fill.setColorAt(0, QColor(above))
    fill.setColorAt(1, QColor(below))
    p.setPen(Qt.PenStyle.NoPen if small else QPen(QColor(255, 255, 255, 41), 3))
    p.setBrush(fill)
    p.drawRoundedRect(QRectF(margin, margin, 256 - 2 * margin, 256 - 2 * margin), 56, 56)

    round_ends = (Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(QPen(QColor(grey), 12, *round_ends))
    p.setBrush(QColor(grey))
    p.drawPolygon(QPolygonF([QPointF(128, peak), QPointF(128 + base, foot), QPointF(128 - base, foot)]))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(WHITE), leg, *round_ends))
    p.drawPolyline([QPointF(128 - half, foot), QPointF(128, top), QPointF(128 + half, foot)])
    p.restore()


def picture(side: int, ratio: float = 1.0) -> QPixmap:
    output = QPixmap(round(side * ratio), round(side * ratio))
    output.fill(Qt.GlobalColor.transparent)
    p = QPainter(output)
    paint(p, output.width())
    p.end()
    output.setDevicePixelRatio(ratio)
    return output


def app_icon() -> QIcon:
    icon = QIcon()
    for side in SIZES:
        icon.addPixmap(picture(side))
    return icon
