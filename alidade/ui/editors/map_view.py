from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QListWidgetItem, QSpinBox, QWidget

from ...tools import coordinates, geo
from ...processes import ConversionError
from ..controls import Button, Choice, List
from .. import themes
from .base import Editor, label

_UNITS = (("Meters", 1.0), ("Feet", 0.3048), ("US survey feet", 1200 / 3937), ("Centimeters", 0.01), ("Millimeters", 0.001), ("Inches", 0.0254), ("Kilometers", 1000.0))
_TARGETS = (("Google Earth (KMZ)", "kmz"), ("KML", "kml"), ("GeoJSON", "geojson"), ("Shapefile", "shp"), ("GeoPackage", "gpkg"), ("GPX, for a GPS", "gpx"),
             ("DXF in UTM meters", "dxf"), ("Table (CSV)", "csv"))
_COLORS = ("#4f7cff", "#2fb344", "#ff9f1c", "#e5342b", "#8a4bff", "#14a3b8", "#d6409f", "#9aa0a6")


def _colors() -> tuple[str, ...]:
    return (themes.current().accent, *_COLORS)


class _Sketch(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.notice = "Opening…"
        self.layers: dict[str, tuple[QPainterPath, list[QPointF]]] = {}
        self.previews: set[str] = set()
        self.meters = 1.0
        self.setMinimumSize(320, 240)
        self.setAccessibleName("Drawing preview")

    def put(self, elements: list[dict]) -> None:
        for e in elements:
            route, points = self.layers.setdefault(str(e["properties"].get("layer", "")), (QPainterPath(), []))
            g = e["geometry"]
            if g["type"] == "Point":
                points.append(QPointF(g["coordinates"][0], g["coordinates"][1]))
                continue
            for chunk in [g["coordinates"]] if g["type"] == "LineString" else g["coordinates"]:
                step = max(1, len(chunk) // 400)
                route.moveTo(*chunk[0][:2])
                for p in [*chunk[step::step], chunk[-1]]:
                    route.lineTo(*p[:2])
        self.previews = set(self.layers)
        self.notice = ""
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        background = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor(themes.current().line), 1))
        p.setBrush(QColor(themes.current().height))
        p.drawRoundedRect(background, 10, 10)
        text = QColor(themes.current().soft)
        box = QRectF()
        for name in self.previews:
            route, points = self.layers[name]
            if not route.isEmpty():
                box = route.boundingRect() if box.isNull() else box.united(route.boundingRect())
            for q in points:
                box = QRectF(q.x() - 1e-9, q.y() - 1e-9, 2e-9, 2e-9) if box.isNull() else box.united(QRectF(q.x(), q.y(), 1e-9, 1e-9))
        if box.isNull():
            p.setPen(text)
            p.drawText(background.adjusted(20, 20, -20, -20), int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), self.notice or "Choose at least one layer.")
            return
        width, height = max(box.width(), 1e-9), max(box.height(), 1e-9)
        e = min((self.width() - 60) / width, (self.height() - 90) / height)
        e = min(e, 1e9)
        p.save()
        p.translate(self.width() / 2, self.height() / 2 - 12)
        p.scale(e, -e)
        p.translate(-box.center())
        for n, (name, (route, points)) in enumerate(self.layers.items()):
            if name not in self.previews:
                continue
            pen = QPen(QColor(_colors()[n % len(_colors())]), 1.4)
            pen.setCosmetic(True)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(route)
            pen.setWidthF(5)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            for q in points[:4000]:
                p.drawPoint(q)
        p.restore()
        length = self.width() / 5 / e * self.meters
        round_text = 10 ** math.floor(math.log10(length))
        round_text *= next(k for k in (5, 2, 1) if k * round_text <= length * 1.0001)
        pix = round_text / self.meters * e
        y = self.height() - 20
        p.setPen(QPen(text, 1.6))
        p.drawLine(QPointF(18, y), QPointF(18 + pix, y))
        for x in (18, 18 + pix):
            p.drawLine(QPointF(x, y - 5), QPointF(x, y + 5))
        p.drawText(QPointF(26 + pix, y + 4), f"{round_text / 1000:g} km" if round_text >= 1000 else f"{round_text:g} m" if round_text >= 1 else f"{round_text * 100:g} cm")


class MapView(Editor):
    title = "On the map"
    save_text = "Create the map"

    def build(self) -> None:
        self.elements: list[dict] = []
        self.prj = ""
        self.sketch = _Sketch()
        self.center.addWidget(self.sketch, 1)
        self.panel.addWidget(label("What are its coordinates?"))
        self.system = Choice()
        self.system.setAccessibleName("Coordinate system")
        for name, value in (("UTM", "utm"), ("Latitude and longitude", "degrees"), ("From a .prj file…", "prj")):
            self.system.addItem(name, value)
        self.system.currentIndexChanged.connect(self._system)
        self.panel.addWidget(self.system)
        row = QHBoxLayout()
        self.area_rect = QSpinBox()
        self.area_rect.setRange(0, 60)
        self.area_rect.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.area_rect.setSpecialValueText("Zone…")
        self.area_rect.setPrefix("Zone ")
        self.area_rect.setAccessibleName("UTM zone")
        self.side = Choice()
        self.side.addItems(["North", "South"])
        self.side.setAccessibleName("Hemisphere")
        row.addWidget(self.area_rect, 1)
        row.addWidget(self.side, 1)
        self.panel.addLayout(row)
        saved_one = coordinates.read_zone(self.config.map_zone) if self.config.map_zone else None
        if saved_one is not None:
            self.area_rect.setValue(round((saved_one.lon0 + 183) / 6))
            self.side.setCurrentIndex(int(saved_one.north > 0))
        self.unit_title = label("One unit of the drawing is one")
        self.panel.addWidget(self.unit_title)
        self.unit = Choice()
        self.unit.setAccessibleName("Units")
        for name, value in _UNITS:
            self.unit.addItem(name, value)
        self.panel.addWidget(self.unit)
        self.spot = label("")
        self.spot.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.panel.addWidget(self.spot)
        self.layers_title = label("Layers", "sectionTitle")
        self.panel.addWidget(self.layers_title)
        self.layers = List()
        self.layers.setAccessibleName("Layers")
        self.layers.setMinimumHeight(120)
        self.layers.itemChanged.connect(self._layers)
        self.panel.addWidget(self.layers, 1)
        self.all_ones = Button("All / none")
        self.all_ones.clicked.connect(self._all_ones)
        self.panel.addWidget(self.all_ones)
        self.panel.addWidget(label("Save as", "sectionTitle"))
        self.fmt = Choice()
        self.fmt.setAccessibleName("Format to save in")
        for name, ext in _TARGETS:
            self.fmt.addItem(name, ext)
        self.panel.addWidget(self.fmt)
        self.panel.addStretch(0)
        for control in (self.area_rect.valueChanged, self.side.currentIndexChanged, self.unit.currentIndexChanged):
            control.connect(self._verify)
        self.button.setEnabled(False)
        self.in_background(lambda: geo.raw_files(self.path), self._read_so_far)

    def _read_so_far(self, read_so_far) -> None:
        self.elements, at, unit = read_so_far
        self.sketch.put(self.elements)
        self.layers.blockSignals(True)
        counts: dict[str, int] = {}
        for e in self.elements:
            layer = str(e["properties"].get("layer", ""))
            counts[layer] = counts.get(layer, 0) + 1
        for layer, how_many_files in counts.items():
            item = QListWidgetItem(f"{layer}  ({how_many_files})")
            item.setData(Qt.ItemDataRole.UserRole, layer)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.layers.addItem(item)
        self.layers.blockSignals(False)
        for w in (self.layers, self.layers_title, self.all_ones):
            w.setVisible(len(counts) > 1)
        self.unit.setCurrentIndex(min(range(len(_UNITS)), key=lambda n: abs(_UNITS[n][1] - unit)))
        if at.startswith("degrees"):
            self.system.setCurrentIndex(1)
        elif (system := coordinates.read_zone(at)) is not None and system.kind == "tm":
            self.area_rect.setValue(round((system.lon0 + 183) / 6))
            self.side.setCurrentIndex(int(system.north > 0))
        self._system()

    def failure(self, text: str) -> None:
        self.sketch.notice = text
        self.sketch.update()

    def _system(self, *_nothing) -> None:
        which = self.system.currentData()
        if which == "prj":
            path, _ = QFileDialog.getOpenFileName(self, "Coordinate system", str(self.path.parent), "Coordinate system (*.prj)")
            try:
                text = Path(path).read_text("utf-8", "replace") if path else ""
                if text:
                    coordinates.by_wkt(text)
                    self.prj = text
            except (ConversionError, OSError) as e:
                text = ""
                self.notify(str(e))
            if not text:
                self.system.blockSignals(True)
                self.system.setCurrentIndex(0)
                self.system.blockSignals(False)
                which = "utm"
        for w in (self.area_rect, self.side):
            w.setVisible(which == "utm")
        for w in (self.unit, self.unit_title):
            w.setVisible(which == "utm" and self.path.suffix.lower() in (".dxf", ".dwg"))
        self._verify()

    @property
    def _chosen_one(self) -> str:
        which = self.system.currentData()
        if which == "utm":
            return f"{self.area_rect.value()}{'SN'[self.side.currentIndex() == 0]}" if self.area_rect.value() else ""
        return self.prj if which == "prj" else "degrees"

    @property
    def _unit(self) -> float:
        return self.unit.currentData() if self.system.currentData() == "utm" else 1.0

    def _layers(self, *_nothing) -> None:
        self.sketch.previews = {self.layers.item(n).data(Qt.ItemDataRole.UserRole) for n in range(self.layers.count())
                               if self.layers.item(n).checkState() == Qt.CheckState.Checked}
        self.sketch.update()
        self._verify()

    def _all_ones(self) -> None:
        put = Qt.CheckState.Unchecked if len(self.sketch.previews) == self.layers.count() else Qt.CheckState.Checked
        self.layers.blockSignals(True)
        for n in range(self.layers.count()):
            self.layers.item(n).setCheckState(put)
        self.layers.blockSignals(False)
        self._layers()

    def _verify(self, *_nothing) -> None:
        chosen_one, previews = self._chosen_one, self.sketch.previews
        points = [p for e in self.elements if str(e["properties"].get("layer", "")) in previews for p in coordinates.points_of(e["geometry"])]
        self.button.setEnabled(False)
        if not points:
            return
        x, y = ((min(p[k] for p in points) + max(p[k] for p in points)) / 2 for k in (0, 1))
        self.sketch.meters = 111_320 if chosen_one == "degrees" else self._unit
        if self.system.currentData() == "prj":
            self.sketch.meters = coordinates.by_wkt(self.prj).unit
        self.sketch.update()
        if not chosen_one:
            self.spot.setText("Type the UTM zone. The Dominican Republic and Puerto Rico are 19, Miami is 17, Mexico City is 14, Madrid is 30.")
            return
        lon, lat = (x, y) if chosen_one == "degrees" else (coordinates.read_zone(chosen_one) or coordinates.by_wkt(chosen_one)).to_degrees(x * self._unit, y * self._unit)
        lon, lat = float(lon), float(lat)
        in_utm = chosen_one != "degrees" and self.system.currentData() == "utm"
        outside = not (abs(lat) <= 90 and abs(lon) <= 180) or in_utm and not (50_000 < x * self._unit < 950_000 and 0 <= y * self._unit <= 10_000_000)
        if outside:
            self.spot.setText("With these settings the drawing lands nowhere real. If it was drawn around 0,0 it has no coordinates, and it can't be placed on a map.")
            return
        self.spot.setText(f"The center lands at {lat:.6f}, {lon:.6f}. Paste it in a map to check it's the right place.")
        self.button.setEnabled(True)

    def save(self) -> None:
        if self.system.currentData() == "utm" and self.config.map_zone != self._chosen_one:
            self.config.map_zone = self._chosen_one
            self.config.save()
        all_ones = len(self.sketch.previews) == len(self.sketch.layers)
        self.deliver("map_view", "On the map", self.fmt.currentData(), geo.to_map, " (map)", "libredwg" if self.path.suffix.lower() == ".dwg" else "internal",
                      system=self._chosen_one, unit=self._unit, layers=None if all_ones else sorted(self.sketch.previews))
