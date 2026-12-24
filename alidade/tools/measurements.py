from __future__ import annotations

import math
import statistics
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from ..processes import ConversionError, current_task
from .cad import _read, to_dxf

_METERS = {"mm": 0.001, "cm": 0.01, "m": 1.0}
_LINEAR_ONES = {"LINE", "LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "ELLIPSE", "SPLINE"}
_NAMES = {"LINE": "Line", "LWPOLYLINE": "Polyline", "POLYLINE": "Polyline", "ARC": "Arc", "CIRCLE": "Circle",
            "ELLIPSE": "Ellipse", "SPLINE": "Curve", "HATCH": "Hatch"}
_MAX_DETAIL = 200_000


@dataclass
class Piece:
    layer: str
    kind: str
    total_length: float = 0.0
    area: float = 0.0
    closed: bool = False
    points: list[tuple[float, float]] = field(default_factory=list)


@dataclass
class Layer:
    objects: int = 0
    total_length: float = 0.0
    in_blocks: float = 0.0
    closed_area: float = 0.0
    hatch_area: float = 0.0
    blocks: int = 0
    texts: int = 0


def _area(points: list[tuple[float, float]]) -> float:
    if len(points) < 3:
        return 0.0
    x0, y0 = points[0]
    return abs(sum((a[0] - x0) * (b[1] - y0) - (b[0] - x0) * (a[1] - y0) for a, b in zip(points, points[1:] + points[:1]))) / 2


def _points(route) -> list:
    sides = [max(c) - min(c) for c in zip(*((v.x, v.y, v.z) for v in route.control_vertices()))]
    return list(route.flattening(max(max(sides, default=1.0) * 1e-5, 1e-9)))


def _measure_it(entity) -> Piece | None:
    from ezdxf import path

    kind, layer = entity.dxftype(), entity.dxf.layer
    if kind == "LINE":
        a, b = entity.dxf.start, entity.dxf.end
        return Piece(layer, kind, a.distance(b), points=[(a.x, a.y), (b.x, b.y)])
    if kind == "HATCH":
        return Piece(layer, kind, area=_hatch_area(entity))
    if kind == "POLYLINE" and not (entity.is_2d_polyline or entity.is_3d_polyline):
        return None
    points = _points(path.make_path(entity))
    if len(points) < 2:
        return None
    length = sum(a.distance(b) for a, b in zip(points, points[1:]))
    joined = points[0].distance(points[-1]) <= length * 1e-6
    closed = kind == "CIRCLE" or (kind in ("LWPOLYLINE", "POLYLINE") and bool(entity.is_closed)) or (joined and len(points) > 3)
    plan = [(p.x, p.y) for p in (points[:-1] if joined else points)]
    area = _area(plan) if closed else 0.0
    if kind == "CIRCLE":
        radius = abs(entity.dxf.radius)
        length, area = 2 * math.pi * radius, math.pi * radius**2
    elif kind == "ARC":
        length = abs(entity.dxf.radius) * math.radians((entity.dxf.end_angle - entity.dxf.start_angle) % 360 or 360)
    elif kind == "LWPOLYLINE":
        length, area = _polyline(entity.get_points("xyb"), closed, bool(entity.is_closed))
    return Piece(layer, kind, length, area, closed, plan)


def _polyline(vertices: list[tuple[float, float, float]], closed: bool, merges: bool) -> tuple[float, float]:
    x0, y0, _ = vertices[0]
    length = double = arcs = 0.0
    segments = list(zip(vertices, vertices[1:] + vertices[:1]))
    for n, ((ax, ay, curve), (bx, by, _b)) in enumerate(segments):
        if n == len(segments) - 1 and not merges:
            curve, segment = 0.0, 0.0
        else:
            segment = math.hypot(bx - ax, by - ay)
        double += (ax - x0) * (by - y0) - (bx - x0) * (ay - y0)
        if curve and segment:
            angle = 4 * math.atan(curve)
            radius = segment / (2 * math.sin(abs(angle) / 2))
            arcs += radius**2 * (angle - math.sin(angle)) / 2
            segment = radius * abs(angle)
        length += segment
    return length, abs(double / 2 + arcs) if closed else 0.0


def _hatch_area(hatch) -> float:
    from ezdxf import path
    from ezdxf.math import Vec2, is_point_in_polygon_2d

    rings = [[(p.x, p.y) for p in _points(c)] for c in path.from_hatch(hatch) if len(c)]
    rings = sorted((a for a in rings if _area(a) > 0), key=_area, reverse=True)
    total = 0.0
    for i, ring in enumerate(rings):
        middle = Vec2(sum(p[0] for p in ring[:2]) / 2, sum(p[1] for p in ring[:2]) / 2)
        inside = sum(is_point_in_polygon_2d(middle, [Vec2(p) for p in other]) > 0 for other in rings[:i])
        total += _area(ring) * (-1 if inside % 2 else 1)
    return abs(total)


def _block_name(document, name: str) -> str:
    if not name.startswith("*"):
        return name
    try:
        registry = document.blocks.get(name).block_record
        handler_name = next(v for c, v in registry.get_xdata("AcDbBlockRepBTag") if c == 1005)
        return document.entitydb[handler_name].dxf.name
    except (AttributeError, KeyError, StopIteration, ValueError):
        return name


class _Blocks:
    def __init__(self, document) -> None:
        self.document = document
        self._done_count: dict[str, Counter] = {}

    def of(self, insertion, stack: tuple[str, ...] = ()) -> Counter:
        name = insertion.dxf.name
        if name in stack or name not in self.document.blocks:
            return Counter()
        if name not in self._done_count:
            total_sum: Counter = Counter()
            for entity in self.document.blocks.get(name):
                if entity.dxftype() == "INSERT":
                    total_sum.update(self.of(entity, (*stack, name)))
                elif entity.dxftype() in _LINEAR_ONES and (piece := _is_safe(entity)):
                    total_sum[piece.layer] += piece.total_length
            self._done_count[name] = total_sum
        x, y = abs(insertion.dxf.get("xscale", 1)), abs(insertion.dxf.get("yscale", 1))
        scale = (x + y) / 2 * max(1, insertion.mcount)
        layer = insertion.dxf.layer
        output: Counter = Counter()
        for c, length in self._done_count[name].items():
            output[layer if c == "0" else c] += length * scale
        return output


def _is_safe(entity) -> Piece | None:
    try:
        return _measure_it(entity)
    except (ArithmeticError, IndexError, TypeError, ValueError):
        return None


def _unit(document, chosen: str, pieces: list[Piece]) -> tuple[float, str, bool]:
    from ezdxf import units

    if chosen in _METERS:
        return _METERS[chosen], f"{chosen} (chosen by you)", False
    code = document.header.get("$INSUNITS", 0)
    doubtful_inches = code == 1 and document.header.get("$MEASUREMENT", 0) == 1
    if code and not doubtful_inches:
        try:
            factor = units.conversion_factor(units.InsertUnits(code), units.InsertUnits.Meters)
            return factor, {1: "in", 2: "ft", 4: "mm", 5: "cm", 6: "m"}.get(code, units.unit_name(code)), False
        except (KeyError, TypeError, ValueError):
            pass
    heights = [t.dxf.get("height", 0) if t.dxftype() == "TEXT" else t.dxf.get("char_height", 0)
               for t in document.modelspace().query("TEXT MTEXT")]
    heights = [a for a in heights if a > 0]
    measurement = statistics.median(heights) if heights else 0
    if measurement:
        name = "mm" if measurement > 60 else "cm" if measurement > 4 else "m"
    else:
        xs = [x for p in pieces for x, _ in p.points]
        width = max(xs) - min(xs) if xs else 0
        name = "mm" if width > 5000 else "cm" if width > 700 else "m"
    return _METERS[name], name, True


def _text(entity) -> tuple[str, float, float]:
    point = entity.dxf.get("align_point") if entity.dxftype() == "TEXT" and entity.dxf.get("halign", 0) else None
    point = point or entity.dxf.insert
    return " ".join(entity.plain_text().split()), point.x, point.y


def _name_it(enclosures: list[Piece], texts: list[tuple[str, float, float]]) -> list[str]:
    import numpy as np
    from ezdxf.math import Vec2, is_point_in_polygon_2d

    names: list[list[str]] = [[] for _ in enclosures]
    if not enclosures:
        return []
    boxes = np.array([[min(p[0] for p in r.points), min(p[1] for p in r.points), max(p[0] for p in r.points), max(p[1] for p in r.points)]
                      for r in enclosures])
    areas = np.array([r.area for r in enclosures])
    outlines: dict[int, list] = {}
    for text, x, y in texts:
        candidates = np.flatnonzero((boxes[:, 0] <= x) & (x <= boxes[:, 2]) & (boxes[:, 1] <= y) & (y <= boxes[:, 3]))
        for i in candidates[np.argsort(areas[candidates])]:
            outline = outlines.setdefault(int(i), [Vec2(p) for p in enclosures[i].points])
            if is_point_in_polygon_2d(Vec2(x, y), outline) >= 0:
                if text and text not in names[i]:
                    names[i].append(text)
                break
    return [" · ".join(n)[:120] for n in names]


def _key(piece: Piece, step: float) -> tuple | None:
    if not piece.points:
        return None
    points = [(round(x / step), round(y / step)) for x, y in piece.points]
    return (piece.layer, piece.closed, min(tuple(points), tuple(reversed(points))))


def measure_it(source: Path, target: Path, unit: str = "auto") -> Path:
    if source.suffix.lower() == ".dwg":
        with tempfile.TemporaryDirectory(prefix="alidade-cad-", ignore_cleanup_errors=True) as tmp:
            step = Path(tmp) / "drawing.dxf"
            to_dxf(source, step)
            document = _read(step)
    else:
        document = _read(source)
    model = document.modelspace()
    total = len(model)
    if not total:
        raise ConversionError("The drawing's model space is empty: there is nothing to measure.")

    layers: dict[str, Layer] = defaultdict(Layer)
    pieces: list[Piece] = []
    insertions: Counter = Counter()
    texts: list[tuple[str, float, float]] = []
    blocks, unmeasured = _Blocks(document), 0
    for n, entity in enumerate(model):
        if n % 200 == 0:
            current_task().verify()
            current_task().progress(0.8 * n / total)
        kind, layer = entity.dxftype(), entity.dxf.get("layer", "0")
        if kind in _LINEAR_ONES or kind == "HATCH":
            piece = _is_safe(entity)
            if piece is None:
                unmeasured += 1
            else:
                pieces.append(piece)
        elif kind == "INSERT":
            how_many_files = max(1, entity.mcount)
            insertions[(_block_name(document, entity.dxf.name), layer)] += how_many_files
            layers[layer].blocks += how_many_files
            for another, length in blocks.of(entity).items():
                layers[another].in_blocks += length
        elif kind in ("TEXT", "MTEXT"):
            layers[layer].texts += 1
            texts.append(_text(entity))

    factor, unit_name, assumed = _unit(document, unit, pieces)
    previews, unique_ones, duplicates = set(), [], 0
    for piece in pieces:
        key = _key(piece, 0.0001 / factor)
        if key is not None and key in previews:
            duplicates += 1
            continue
        previews.add(key)
        unique_ones.append(piece)
    for piece in unique_ones:
        layer = layers[piece.layer]
        layer.objects += 1
        layer.total_length += piece.total_length
        if piece.kind == "HATCH":
            layer.hatch_area += piece.area
        elif piece.closed:
            layer.closed_area += piece.area
    if not layers:
        raise ConversionError("The drawing has no lines, outlines or blocks to measure.")
    enclosures = sorted((p for p in unique_ones if p.closed and p.area * factor**2 >= 0.05), key=lambda p: -p.area)
    _write(target, source, document, layers, unique_ones, insertions, enclosures, _name_it(enclosures, texts),
              factor, unit_name, assumed, duplicates, unmeasured)
    return target


def _write(target, source, document, layers, pieces, insertions, enclosures, names, f, unit, assumed, duplicates, unmeasured) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    blue, blank = PatternFill("solid", fgColor="2F5597"), Font(bold=True, color="FFFFFF")

    def table(title: str, columns: list[tuple[str, int, str | None]], rows: list[tuple], add_up: tuple[int, ...] = ()) -> None:
        sheet = book.create_sheet(title)
        sheet.append([("Total of what is visible" if i == 0 else None) for i in range(len(columns))])
        sheet.append([c[0] for c in columns])
        for row in rows:
            sheet.append([_cleaned(v) for v in row])
        last_one = max(3, len(rows) + 2)
        for i, (_name, width, fmt) in enumerate(columns, 1):
            letter = get_column_letter(i)
            sheet.column_dimensions[letter].width = width
            head = sheet.cell(2, i)
            head.fill, head.font = blue, blank
            head.alignment = Alignment(wrap_text=True, vertical="center")
            sheet.cell(1, i).font = Font(bold=True)
            if i in add_up:
                sheet.cell(1, i, f"=SUBTOTAL(109,{letter}3:{letter}{last_one})")
            if fmt:
                sheet.cell(1, i).number_format = fmt
                for n in range(3, last_one + 1):
                    sheet.cell(n, i).number_format = fmt
        sheet.freeze_panes = "A3"
        sheet.auto_filter.ref = f"A2:{get_column_letter(len(columns))}{last_one}"

    m, m2, integer = "#,##0.00", "#,##0.00", "#,##0"
    summary = book.active
    summary.title = "Summary"
    xs = [x for p in pieces for x, _ in p.points]
    ys = [y for p in pieces for _, y in p.points]
    sides = f"{(max(xs) - min(xs)) * f:,.2f} × {(max(ys) - min(ys)) * f:,.2f} m" if xs else "—"
    data: list[tuple[str, object, str | None]] = [
        ("Drawing", source.name, None),
        ("Drawing unit", unit, None),
        ("Overall drawing size", sides.translate(str.maketrans(",.", ".,")), None),
        ("Total length (m)", sum(c.total_length for c in layers.values()) * f, m),
        ("Length inside blocks (m)", sum(c.in_blocks for c in layers.values()) * f, m),
        ("Area of closed outlines (m²)", sum(c.closed_area for c in layers.values()) * f * f, m2),
        ("Area of hatches (m²)", sum(c.hatch_area for c in layers.values()) * f * f, m2),
        ("Inserted blocks", sum(insertions.values()), integer),
        ("Layers with content", len(layers), integer),
    ]
    summary.append(["Measurements"])
    summary["A1"].font = Font(bold=True, size=16)
    for name, value, fmt in data:
        summary.append([name, _cleaned(value)])
        summary.cell(summary.max_row, 1).font = Font(bold=True)
        cell = summary.cell(summary.max_row, 2)
        cell.alignment = Alignment(horizontal="left")
        if fmt:
            cell.number_format = fmt
    notices = ["Check the overall size: if it doesn't match reality, run it again choosing mm, cm or m."]
    if assumed:
        notices.insert(0, f"WARNING: the drawing doesn't say which unit it uses. “{unit}” was assumed.")
    notices.append("Areas come from closed outlines and hatches. Anything inside another outline is counted separately, not subtracted.")
    if duplicates:
        notices.append(f"Objects lying exactly on top of another one in the same layer, counted only once: {duplicates}.")
    if unmeasured:
        notices.append(f"Objects that couldn't be measured (meshes or damaged geometry): {unmeasured}.")
    summary.append([])
    for notice in notices:
        summary.append([notice])
        summary.merge_cells(start_row=summary.max_row, start_column=1, end_row=summary.max_row, end_column=2)
        cell = summary.cell(summary.max_row, 1)
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        cell.font = Font(bold=notice.startswith("OJO"), color="C00000" if notice.startswith("OJO") else "595959")
        summary.row_dimensions[summary.max_row].height = 32
    summary.column_dimensions["A"].width, summary.column_dimensions["B"].width = 40, 46

    def hidden_one(name: str) -> str:
        if name not in document.layers:
            return "Yes"
        layer = document.layers.get(name)
        return "Off" if layer.is_off() else "Frozen" if layer.is_frozen() else "Yes"

    table("By layer",
          [("Layer", 34, None), ("Objects", 10, integer), ("Length (m)", 14, m), ("Length in blocks (m)", 16, m),
           ("Closed outlines (m²)", 16, m2), ("Hatches (m²)", 14, m2), ("Blocks", 10, integer), ("Texts", 10, integer), ("Visible", 12, None)],
          [(n, c.objects, c.total_length * f, c.in_blocks * f, c.closed_area * f * f, c.hatch_area * f * f, c.blocks, c.texts, hidden_one(n))
           for n, c in sorted(layers.items(), key=lambda t: t[0].lower())], (2, 3, 4, 5, 6, 7, 8))
    table("Outlines",
          [("Nº", 8, integer), ("Texts inside", 44, None), ("Layer", 30, None), ("Area (m²)", 16, m2), ("Perimeter (m)", 14, m)],
          [(i, name, r.layer, r.area * f * f, r.total_length * f)
           for i, (r, name) in enumerate(zip(enclosures, names), 1)], (4, 5))
    table("Blocks", [("Block", 40, None), ("Layer", 30, None), ("Units", 12, integer)],
          [(b, c, n) for (b, c), n in sorted(insertions.items(), key=lambda t: (-t[1], t[0]))], (3,))
    table("Detail", [("Layer", 34, None), ("Type", 14, None), ("Length (m)", 14, "#,##0.000"), ("Area (m²)", 16, "#,##0.000")],
          [(p.layer, _NAMES[p.kind], p.total_length * f or None, p.area * f * f or None) for p in pieces[:_MAX_DETAIL]], (3, 4))
    book.save(target)


def _cleaned(value: object) -> object:
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    if isinstance(value, str):
        value = ILLEGAL_CHARACTERS_RE.sub("", value)
        return f"'{value}" if value.startswith("=") else value
    return value
