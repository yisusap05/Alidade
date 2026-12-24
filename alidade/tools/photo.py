from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import numpy as np

from ..processes import ConversionError, current_task
from ..kinds import Format, format_of
from . import sheet, raw_develop

Point = tuple[float, float]
_WHOLE = (0.0, 0.0, 1.0, 1.0)


@dataclass(frozen=True)
class Shape:
    turn: int = 0
    flip_mode: bool = False
    angle: float = 0.0
    corners: tuple[Point, ...] | None = None
    crop: tuple[float, float, float, float] = _WHOLE
    is_round: bool = False


@dataclass(frozen=True)
class Stroke:
    kind: str
    points: tuple[Point, ...]
    color: str = "#e5342b"
    thickness: float = 0.005
    text: str = ""
    fill_brush: bool = False


@dataclass(frozen=True)
class EditState:
    shape: Shape = field(default_factory=Shape)
    light_level: raw_develop.Settings = field(default_factory=raw_develop.Settings)
    paper: str = ""
    strokes: tuple[Stroke, ...] = ()

    def as_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> EditState:
        f = d["shape"]
        return EditState(Shape(f["turn"], f["flip_mode"], f["angle"], tuple(map(tuple, f["corners"])) if f["corners"] else None, tuple(f["crop"]), f.get("is_round", False)),
                       raw_develop.Settings(**d["light_level"]), d["paper"], tuple(Stroke(**{**t, "points": tuple(map(tuple, t["points"]))}) for t in d["strokes"]))


def place(shape: Shape, width: int, height: int) -> tuple[np.ndarray, int, int]:
    m, w, h = np.eye(3), width, height
    if shape.corners:
        import cv2

        w, h = sheet.measurements_list(list(shape.corners), width, height)
        q = (np.array(shape.corners) * (width, height)).astype(np.float32)
        m = cv2.getPerspectiveTransform(q, np.array([(0, 0), (w, 0), (w, h), (0, h)], np.float32))
    if shape.flip_mode:
        m = np.array([(-1, 0, w), (0, 1, 0), (0, 0, 1)], float) @ m
    for _ in range(shape.turn % 4):
        m = np.array([(0, -1, h), (1, 0, 0), (0, 0, 1)], float) @ m
        w, h = h, w
    if shape.angle:
        r = math.radians(shape.angle)
        c, s = math.cos(r), math.sin(r)
        zoom = max(abs(c) + abs(s) * h / w, abs(c) + abs(s) * w / h)
        turn = np.array([(c * zoom, -s * zoom, 0), (s * zoom, c * zoom, 0), (0, 0, 1)])
        m = np.array([(1, 0, w / 2), (0, 1, h / 2), (0, 0, 1)]) @ turn @ np.array([(1, 0, -w / 2), (0, 1, -h / 2), (0, 0, 1)]) @ m
    return m, w, h


def move_strokes(strokes: tuple[Stroke, ...], before: Shape, after: Shape, width: int, height: int) -> tuple[Stroke, ...]:
    if not strokes or replace(before, crop=_WHOLE) == replace(after, crop=_WHOLE):
        return strokes
    m1, w1, h1 = place(before, width, height)
    m2, w2, h2 = place(after, width, height)
    m = m2 @ np.linalg.inv(m1)

    def pass_on(p: Point) -> Point:
        x, y, z = m @ (p[0] * w1, p[1] * h1, 1)
        return float(x / z / w2), float(y / z / h2)

    return tuple(replace(t, points=tuple(pass_on(p) for p in t.points)) for t in strokes)


def _carry(photo: np.ndarray, shape: Shape) -> np.ndarray:
    import cv2

    height, width = photo.shape[:2]
    if not shape.corners and not shape.angle:
        if shape.flip_mode:
            photo = photo[:, ::-1]
        return np.ascontiguousarray(np.rot90(photo, -shape.turn))
    m, w, h = place(shape, width, height)
    if max(width, height, w, h) >= 32767:
        raise ConversionError("The photo is too big to straighten.")
    return cv2.warpPerspective(photo, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def crop_box(crop: tuple[float, float, float, float], width: int, height: int) -> tuple[int, int, int, int]:
    x0, y0 = min(width - 1, max(0, round(crop[0] * width))), min(height - 1, max(0, round(crop[1] * height)))
    return x0, y0, max(x0 + 1, min(width, round(crop[2] * width))), max(y0 + 1, min(height, round(crop[3] * height)))


def rounded(photo: np.ndarray) -> np.ndarray:
    height, width = photo.shape[:2]
    y = (np.arange(height, dtype=np.float32)[:, None] + 0.5 - height / 2) / (height / 2)
    x = (np.arange(width, dtype=np.float32)[None] + 0.5 - width / 2) / (width / 2)
    cover = np.clip((1 - np.hypot(x, y)) * min(width, height) / 2 + 0.5, 0, 1)
    alpha = cover * (photo[..., 3] if photo.shape[2] == 4 else 255)
    output = np.dstack([photo[..., :3], np.rint(alpha).astype(np.uint8)])
    output[cover == 0] = 0
    return output


def prepare(linear: np.ndarray, edit_state: EditState, alpha: np.ndarray | None = None) -> np.ndarray:
    photo = _carry(raw_develop.apply(linear, edit_state.light_level), edit_state.shape)
    if edit_state.paper:
        photo = sheet.clean(photo, edit_state.paper == "black")
    return photo if alpha is None else np.dstack([photo, _carry(alpha, edit_state.shape)])


def _curve(points: list):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QPainterPath

    route = QPainterPath(points[0])
    if len(points) == 1:
        route.lineTo(points[0] + QPointF(0.1, 0))
    for a, b in zip(points[1:], points[2:]):
        route.quadTo(a, (a + b) / 2)
    if len(points) > 1:
        route.lineTo(points[-1])
    return route


def _font(height: float):
    from PySide6.QtGui import QFont

    font = QFont("Segoe UI")
    font.setPixelSize(max(4, round(height)))
    font.setWeight(QFont.Weight.DemiBold)
    return font


def letter_height(stroke: Stroke, side: float) -> float:
    return stroke.thickness * side * 6


def box_of(stroke: Stroke, width: float, height: float):
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QFontMetricsF

    xs, ys = [p[0] * width for p in stroke.points], [p[1] * height for p in stroke.points]
    side = max(width, height)
    if stroke.kind == "text":
        measurements_list = QFontMetricsF(_font(letter_height(stroke, side)))
        text_lines = stroke.text.split("\n")
        return QRectF(xs[0], ys[0], max(measurements_list.horizontalAdvance(r) for r in text_lines), measurements_list.lineSpacing() * len(text_lines))
    if stroke.kind == "number":
        r = stroke.thickness * side * 4
        return QRectF(xs[0] - r, ys[0] - r, 2 * r, 2 * r)
    g = stroke.thickness * side * (2.5 if stroke.kind in ("arrow", "marker") else 0.5)
    return QRectF(min(xs) - g, min(ys) - g, max(xs) - min(xs) + 2 * g, max(ys) - min(ys) + 2 * g)


def paint(p, strokes: tuple[Stroke, ...], width: float, height: float) -> None:
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF

    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    side = max(width, height)
    for t in strokes:
        color, g = QColor(t.color), max(1.0, t.thickness * side)
        q = [QPointF(x * width, y * height) for x, y in t.points]
        pen = QPen(color, g, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        if t.kind == "arrow":
            a, b = q[0], q[-1]
            length = math.hypot(b.x() - a.x(), b.y() - a.y())
            if length < 1:
                continue
            u = QPointF((b.x() - a.x()) / length, (b.y() - a.y()) / length)
            n = QPointF(-u.y(), u.x())
            tip = min(g * 5, length * 0.6)
            base = b - u * tip
            p.drawLine(a, b - u * tip * 0.75)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawPolygon(QPolygonF([b, base + n * tip * 0.55, b - u * tip * 0.78, base - n * tip * 0.55]))
        elif t.kind == "line":
            p.drawLine(q[0], q[-1])
        elif t.kind in ("box", "ellipse"):
            if t.fill_brush:
                light = QColor(color)
                light.setAlphaF(0.22)
                p.setBrush(light)
            box = QRectF(q[0], q[-1]).normalized()
            p.drawRoundedRect(box, g, g) if t.kind == "box" else p.drawEllipse(box)
        elif t.kind == "pencil":
            p.drawPath(_curve(q))
        elif t.kind == "marker":
            p.save()
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
            pen.setWidthF(g * 5)
            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            p.setPen(pen)
            p.drawPath(_curve(q))
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            p.setOpacity(0.22)
            p.drawPath(_curve(q))
            p.restore()
        elif t.kind == "text":
            font = _font(letter_height(t, side))
            box = box_of(t, width, height)
            route = QPainterPath()
            from PySide6.QtGui import QFontMetricsF

            measurements_list = QFontMetricsF(font)
            for i, text_line in enumerate(t.text.split("\n")):
                route.addText(box.x(), box.y() + measurements_list.ascent() + i * measurements_list.lineSpacing(), font, text_line)
            border = QColor("#ffffff" if color.lightnessF() < 0.6 else "#16181b")
            p.setPen(QPen(border, max(2.0, font.pixelSize() * 0.14), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPath(route)
            p.fillPath(route, color)
        elif t.kind == "number":
            box = box_of(t, width, height)
            p.setPen(QPen(QColor("#ffffff"), max(1.0, g * 0.5)))
            p.setBrush(color)
            p.drawEllipse(box)
            p.setFont(_font(box.height() * (0.58 if len(t.text) < 2 else 0.46)))
            p.setPen(QColor("#ffffff" if color.lightnessF() < 0.7 else "#16181b"))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, t.text)


def blur_area(photo: np.ndarray, strokes: tuple[Stroke, ...]) -> np.ndarray:
    import cv2

    height, width = photo.shape[:2]
    copied = False
    for t in strokes:
        if t.kind != "blur":
            continue
        (xa, ya), (xb, yb) = t.points[0], t.points[-1]
        x0, y0, x1, y1 = crop_box((max(0, min(xa, xb)), max(0, min(ya, yb)), min(1, max(xa, xb)), min(1, max(ya, yb))), width, height)
        if not copied:
            photo, copied = photo.copy(), True
        block = max(8, round(max(width, height) / 60), min(x1 - x0, y1 - y0) // 5)
        chunk = photo[y0:y1, x0:x1]
        small = cv2.resize(chunk, (max(1, (x1 - x0) // block), max(1, (y1 - y0) // block)), interpolation=cv2.INTER_AREA)
        photo[y0:y1, x0:x1] = cv2.resize(small, (x1 - x0, y1 - y0), interpolation=cv2.INTER_NEAREST)
    return photo


def _with_drawings(photo: np.ndarray, strokes: tuple[Stroke, ...]) -> np.ndarray:
    from PySide6.QtGui import QImage, QPainter

    photo = np.ascontiguousarray(blur_area(photo, strokes))
    if all(t.kind == "blur" for t in strokes):
        return photo
    height, width, channels = photo.shape
    fmt = QImage.Format.Format_RGBA8888 if channels == 4 else QImage.Format.Format_RGB888
    canvas = QImage(photo.data, width, height, width * channels, fmt).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    p = QPainter(canvas)
    paint(p, strokes, width, height)
    p.end()
    canvas = canvas.convertToFormat(fmt)
    return np.frombuffer(canvas.constBits(), np.uint8).reshape(height, canvas.bytesPerLine())[:, : width * channels].reshape(height, width, channels).copy()


def save(source: Path, target: Path, edit_state: dict, quality: int = 94, metadata: bool = True) -> Path:
    from PIL import Image

    from .details import pack
    from .image import _PIL_FORMAT, _encode_it, _prepare, open_item

    e = EditState.from_dict(edit_state)
    current_task().progress(0.1)
    original = None if format_of(source) == Format.RAW else open_item(source)
    alpha = None
    if original is not None and ("A" in original.mode or "transparency" in original.info):
        alpha = np.asarray(original.convert("RGBA").getchannel("A"))
    photo = prepare(raw_develop.read(source), e, alpha)
    current_task().verify()
    current_task().progress(0.6)
    if e.strokes:
        photo = _with_drawings(photo, e.strokes)
    x0, y0, x1, y1 = crop_box(e.shape.crop, photo.shape[1], photo.shape[0])
    photo = np.ascontiguousarray(photo[y0:y1, x0:x1])
    image = Image.fromarray(rounded(photo) if e.shape.is_round else photo)
    fmt = _PIL_FORMAT[target.suffix.lower().lstrip(".")]
    extra: dict = {}
    if metadata and original is not None and fmt in ("JPEG", "PNG", "WEBP", "TIFF", "AVIF", "HEIF"):
        exif = original.getexif()
        exif.pop(0x0112, None)
        if len(exif):
            extra["exif"] = pack(exif)
        if original.info.get("icc_profile") and original.mode in ("RGB", "RGBA"):
            extra["icc_profile"] = original.info["icc_profile"]
    target.write_bytes(_encode_it(_prepare(image, fmt), fmt, quality, extra))
    return target
