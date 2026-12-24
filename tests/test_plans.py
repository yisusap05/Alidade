import math
import tempfile
import unittest
from pathlib import Path

import ezdxf
from openpyxl import load_workbook

from alidade.tools import measurements
from alidade.processes import ConversionError


def sheet(path: Path, name: str) -> list[dict]:
    rows = list(load_workbook(path)[name].iter_rows(values_only=True))
    return [dict(zip(rows[1], f)) for f in rows[2:] if any(v is not None for v in f)]


class Measurements(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def measure_it(self, document, unit="auto") -> Path:
        document.saveas(self.dir / "p.dxf")
        return measurements.measure_it(self.dir / "p.dxf", self.dir / "m.xlsx", unit)

    def house(self, code=4):
        d = ezdxf.new("R2018", units=code)
        d.header["$INSUNITS"] = code
        e = d.modelspace()
        e.add_lwpolyline([(0, 0), (6000, 0), (6000, 4000), (0, 4000)], close=True, dxfattribs={"layer": "WALLS"})
        e.add_lwpolyline([(1000, 1000), (1500, 1000), (1500, 1500), (1000, 1500)], close=True, dxfattribs={"layer": "PILLARS"})
        e.add_text("CAFÉ", height=200, dxfattribs={"insert": (3000, 2000)})
        e.add_text("P1", height=100, dxfattribs={"insert": (1100, 1100)})
        e.add_line((0, 0), (3000, 4000), dxfattribs={"layer": "AXES"})
        e.add_line((3000, 4000), (0, 0), dxfattribs={"layer": "AXES"})
        e.add_circle((8000, 0), 1000, dxfattribs={"layer": "CIRC"})
        e.add_arc((8000, 0), 1000, 0, 90, dxfattribs={"layer": "ARCO"})
        gate = d.blocks.new("GATE")
        gate.add_line((0, 0), (800, 0), dxfattribs={"layer": "0"})
        for x in range(3):
            e.add_blockref("GATE", (x * 1000, 0), dxfattribs={"layer": "CARPENTRY"})
        e.add_blockref("GATE", (0, 0), dxfattribs={"layer": "CARPENTRY", "xscale": 2, "yscale": 2})
        h = e.add_hatch(dxfattribs={"layer": "FLOORING"})
        h.paths.add_polyline_path([(0, 0), (6000, 0), (6000, 4000), (0, 4000)], is_closed=True)
        h.paths.add_polyline_path([(1000, 1000), (1500, 1000), (1500, 1500), (1000, 1500)], is_closed=True)
        return d

    def test_exact_sums(self):
        output = self.measure_it(self.house())
        layers = {f["Layer"]: f for f in sheet(output, "By layer")}
        self.assertAlmostEqual(layers["WALLS"]["Length (m)"], 20)
        self.assertAlmostEqual(layers["WALLS"]["Closed outlines (m²)"], 24)
        self.assertAlmostEqual(layers["AXES"]["Length (m)"], 5)
        self.assertAlmostEqual(layers["FLOORING"]["Hatches (m²)"], 23.75)
        self.assertAlmostEqual(layers["CIRC"]["Closed outlines (m²)"], math.pi, places=3)
        self.assertAlmostEqual(layers["ARCO"]["Length (m)"], math.pi / 2, places=4)
        self.assertEqual(layers["CARPENTRY"]["Blocks"], 4)
        self.assertAlmostEqual(layers["CARPENTRY"]["Length in blocks (m)"], 0.8 * 3 + 1.6)
        self.assertEqual([(f["Block"], f["Units"]) for f in sheet(output, "Blocks")], [("GATE", 4)])
        outlines = {f["Texts inside"]: round(f["Area (m²)"], 2) for f in sheet(output, "Outlines")}
        self.assertEqual((outlines["CAFÉ"], outlines["P1"]), (24, 0.25))
        notices = " ".join(str(f[0]) for f in load_workbook(output)["Summary"].iter_rows(values_only=True))
        self.assertIn("counted only once: 1.", notices)
        self.assertNotIn("WARNING", notices)

    def test_without_units_it_assumes_and_says_so(self):
        output = self.measure_it(self.house(0))
        self.assertAlmostEqual({f["Layer"]: f for f in sheet(output, "By layer")}["WALLS"]["Length (m)"], 20)
        self.assertIn("WARNING", " ".join(str(f[0]) for f in load_workbook(output)["Summary"].iter_rows(values_only=True)))
        output = self.measure_it(self.house(0), "cm")
        self.assertAlmostEqual({f["Layer"]: f for f in sheet(output, "By layer")}["WALLS"]["Length (m)"], 200)

    def test_arcs_in_polylines_and_far_coordinates(self):
        d = ezdxf.new("R2018", units=6)
        d.header["$INSUNITS"] = 6
        x, y = 440_000.0, 4_474_000.0
        d.modelspace().add_lwpolyline([(x, y, 0, 0, 1), (x + 2, y, 0, 0, 1)], close=True)
        row = sheet(self.measure_it(d), "By layer")[0]
        self.assertAlmostEqual(row["Closed outlines (m²)"], math.pi, places=3)
        self.assertAlmostEqual(row["Length (m)"], 2 * math.pi, places=3)

    def test_empty_and_formula_like_texts(self):
        with self.assertRaises(ConversionError):
            self.measure_it(ezdxf.new())
        d = self.house()
        d.modelspace().add_text("=1+1", height=100, dxfattribs={"insert": (5000, 3000)})
        self.assertTrue(any("=1+1" in (f["Texts inside"] or "") for f in sheet(self.measure_it(d), "Outlines")))


if __name__ == "__main__":
    unittest.main()
