import contextlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import numpy as np

from alidade.tools import coordinates as c
from alidade.tools import geo
from alidade.processes import ConversionError


class Coordinates(unittest.TestCase):
    def test_known_values(self):
        osgb = c.System("OSGB", "tm", (6377563.396, 299.32496), lon0=-2, lat0=49, k0=0.9996012717, east=400000, north=-100000)
        x, y = osgb.from_degrees(0.5, 50.5)
        self.assertAlmostEqual(float(x), 577274.99, delta=0.01)
        self.assertAlmostEqual(float(y), 69740.50, delta=0.01)
        footer = 12 / 39.37
        texas = c.System("NAD27 Texas SC", "lcc", (6378206.4, 294.97870), lon0=-99, lat0=27 + 50 / 60, parallels=(28 + 23 / 60, 30 + 17 / 60),
                          east=2_000_000 * footer, unit=footer)
        x, y = texas.from_degrees(-96, 28.5)
        self.assertAlmostEqual(float(x), 2963503.91, delta=0.02)
        self.assertAlmostEqual(float(y), 254759.80, delta=0.02)
        jamaica = c.System("JAD69", "lcc", (6378206.4, 294.97870), lon0=-77, lat0=18, parallels=(18, 18), east=250000, north=150000)
        x, y = jamaica.from_degrees(-(76 + 56 / 60 + 37.26 / 3600), 17 + 55 / 60 + 55.80 / 3600)
        self.assertAlmostEqual(float(x), 255966.58, delta=0.01)
        self.assertAlmostEqual(float(y), 142493.51, delta=0.01)
        web = c.by_epsg(3857)
        x, y = web.from_degrees(-(100 + 20 / 60), 24 + 22 / 60 + 54.433 / 3600)
        self.assertAlmostEqual(float(x), -11169055.58, delta=0.01)
        self.assertAlmostEqual(float(y), 2800000.00, delta=0.01)

    def test_utm_round_trip(self):
        random_source = np.random.default_rng(2)
        for area_rect, south in ((19, False), (30, False), (21, True), (60, True)):
            s = c.utm(area_rect, south)
            lon = area_rect * 6 - 183 + random_source.uniform(-4, 4, 500)
            lat = random_source.uniform(0.1, 83, 500) * (-1 if south else 1)
            x, y = s.from_degrees(lon, lat)
            lon2, lat2 = s.to_degrees(x, y)
            self.assertLess(max(np.abs((lon - lon2 + 180) % 360 - 180).max() * np.cos(np.radians(83)), np.abs(lat - lat2).max()), 1e-10)
        self.assertTrue(np.allclose(c.utm(19).from_degrees(-69, 0), (500000, 0), atol=1e-6))
        self.assertAlmostEqual(float(c.utm(31).from_degrees(3, 45)[1]) / 0.9996, 4984944.378, places=2)

    def test_datum(self):
        s = c.by_wkt('GEOGCS["WGS 72",DATUM["WGS_1972",SPHEROID["WGS 72",6378135,298.26],TOWGS84[0,0,4.5,0,0,0.554,0.219]],PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433]]')
        lon, lat = s.to_degrees(4, 55)
        self.assertAlmostEqual(float(lat), 55 + 0.09 / 3600, delta=0.02 / 3600)
        self.assertAlmostEqual(float(lon), 4 + 0.554 / 3600, delta=0.02 / 3600)
        self.assertTrue(np.allclose(s.from_degrees(lon, lat), (4, 55), atol=1e-9))
        with self.assertRaisesRegex(ConversionError, "North American 1927"):
            c.by_wkt('GEOGCS["GCS_North_American_1927",DATUM["D_North_American_1927",SPHEROID["Clarke_1866",6378206.4,294.9786982]],PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]]')

    def test_prj(self):
        for s in (c.utm(19), c.utm(20, True)):
            read_so_far = c.by_wkt(c.prj_text(s))
            self.assertTrue(np.allclose(read_so_far.from_degrees(-66.2, 18.3), s.from_degrees(-66.2, 18.3), atol=1e-6))
        self.assertEqual(c.by_wkt(c.prj_text(c.DEGREES)).kind, "degrees")
        self.assertEqual([c.read_zone(t).epsg for t in ("19N", "zone 19", "UTM 19Q", "21 S", "21K", "EPSG:32619", "25830")],
                         [32619, 32619, 32619, 32721, 32721, 32619, 25830])
        self.assertIsNone(c.read_zone("north"))
        self.assertEqual((c.area_of(-69.9, 18.5), c.area_of(5, 60), c.area_of(180, -10)), ((19, False), (32, False), (1, True)))


GAP = [[[-69.95, 18.45], [-69.90, 18.45], [-69.90, 18.50], [-69.95, 18.50], [-69.95, 18.45]], [[-69.93, 18.47], [-69.93, 18.48], [-69.92, 18.48], [-69.93, 18.47]]]
PLACES = {"type": "FeatureCollection", "features": [
    {"type": "Feature", "properties": {"name": "Well ñ 1", "Diameter in meters": 1.25, "Diameter in feet": 4.1, "ok": True, "n": 7}, "geometry": {"type": "Point", "coordinates": [-69.93, 18.48, 12.5]}},
    {"type": "Feature", "properties": {"name": "Well 2", "n": 12}, "geometry": {"type": "Point", "coordinates": [-69.94, 18.47, 11]}},
    {"type": "Feature", "properties": {"name": "Road é"}, "geometry": {"type": "LineString", "coordinates": [[-69.95, 18.45], [-69.93, 18.46], [-69.90, 18.50]]}},
    {"type": "Feature", "properties": {"name": "Plot"}, "geometry": {"type": "Polygon", "coordinates": GAP}}]}


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.source = self.dir / "site.geojson"
        self.source.write_text(json.dumps(PLACES), encoding="utf-8")

    def compare(self, read_items, tolerance=1e-9, kinds=("Point", "LineString", "Polygon")):
        for kind in kinds:
            a = [e for e in PLACES["features"] if e["geometry"]["type"] == kind]
            b = [e for e in read_items if e["geometry"]["type"] == kind]
            self.assertEqual(len(a), len(b), kind)
            for x, y in zip(a, b):
                self.assertEqual(x["properties"]["name"], y["properties"]["name"])
                p, q = (sorted(map(tuple, (r[:2] for r in c.points_of(e["geometry"])))) for e in (x, y))
                self.assertTrue(np.allclose(p, q, atol=tolerance, rtol=0), (kind, p, q))

    def test_shapefile(self):
        for meters in (False, True):
            folder = self.dir / f"shp{meters}"
            folder.mkdir()
            geo.convert(self.source, folder / "site.shp", meters=meters)
            self.assertEqual(sorted({p.name for p in folder.glob("*.shp")}), ["site areas.shp", "site lines.shp", "site points.shp"])
            self.assertEqual(len(list(folder.iterdir())), 15)
            read_items = [e for p in ("points", "lines", "areas") for e in geo.read(folder / f"site {p}.shp")]
            self.compare(read_items)
            well = read_items[0]
            self.assertEqual(well["geometry"]["coordinates"][2], 12.5)
            self.assertEqual({k: v for k, v in well["properties"].items() if k != "name"}, {"Diameter_i": 1.25, "Diameter_2": 4.1, "ok": True, "n": 7})
            self.assertEqual(len(read_items[-1]["geometry"]["coordinates"]), 2)
            raw_data = (folder / "site areas.shp").read_bytes()
            self.assertEqual(int.from_bytes(raw_data[24:28], "big") * 2, len(raw_data))
            x = np.frombuffer(raw_data[36:44], "<f8")[0]
            self.assertTrue(388_000 < x < 401_000 if meters else x == -69.95, x)
        (folder / "site lines.prj").unlink()
        with self.assertRaisesRegex(ConversionError, "prj is missing"):
            geo.read(folder / "site lines.shp")

    def test_geopackage(self):
        for meters in (False, True):
            output = geo.convert(self.source, self.dir / f"s{meters}.gpkg", meters=meters)
            read_items = geo.read(output)
            self.compare(read_items)
            self.assertEqual(read_items[0]["properties"], {**PLACES["features"][0]["properties"], "ok": 1, "layer": "points"})
            with contextlib.closing(sqlite3.connect(output)) as b:
                self.assertEqual(b.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
                self.assertEqual(b.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual({f[0] for f in b.execute("SELECT srs_id FROM gpkg_contents")}, {32619 if meters else 4326})

    def test_dxf_and_back(self):
        import ezdxf

        output = geo.convert(self.source, self.dir / "s.dxf")
        d = ezdxf.readfile(output)
        point = d.modelspace().query("POINT")[0].dxf.location
        x, y = c.utm(19).from_degrees(-69.93, 18.48)
        self.assertTrue(np.allclose(tuple(point), (float(x), float(y), 12.5), atol=1e-6))
        self.assertEqual({t.dxf.text for t in d.modelspace().query("TEXT")}, {"Well ñ 1", "Well 2", "Road é", "Plot"})
        self.assertFalse(d.audit().errors)
        kml = geo.to_map(output, self.dir / "s.kml", "19N")
        read_items = geo.read(kml)
        via = next(e for e in read_items if e["geometry"]["type"] == "LineString")
        self.assertTrue(np.allclose(np.array(via["geometry"]["coordinates"])[:, :2], PLACES["features"][2]["geometry"]["coordinates"], atol=1e-8))
        self.assertEqual(via["properties"]["layer"], "LINES")
        self.assertIn("Plot", [e["properties"].get("name") for e in read_items])

    def test_drawing_in_millimeters(self):
        import ezdxf

        x, y = (float(v) for v in c.utm(19).from_degrees(-69.9, 18.5))
        d = ezdxf.new(units=4)
        b = d.blocks.new("POLE")
        b.add_circle((0, 0), 500)
        b.add_line((0, 0), (0, 3000))
        d.modelspace().add_blockref("POLE", (x * 1000, y * 1000), dxfattribs={"layer": "LIGHT_LEVEL"})
        d.saveas(self.dir / "mm.dxf")
        _, at, unit = geo.raw_files(self.dir / "mm.dxf")
        self.assertEqual((at, unit), ("", 0.001))
        circle, line = geo.read(geo.to_map(self.dir / "mm.dxf", self.dir / "mm.geojson", "19N", unit))
        self.assertEqual((circle["geometry"]["type"], line["geometry"]["type"]), ("Polygon", "LineString"))
        a, b = line["geometry"]["coordinates"]
        self.assertTrue(np.allclose(a[:2], (-69.9, 18.5), atol=1e-9))
        self.assertAlmostEqual((b[1] - a[1]) * 110_700, 3, delta=0.02)

    def test_tables(self):
        csv_ = geo.convert(self.source, self.dir / "s.csv")
        rows = csv_.read_text("utf-8-sig").splitlines()
        self.assertTrue(rows[0].startswith("item,type,lat,lon,elevation,easting,northing,utm zone,name"))
        x, y = c.utm(19).from_degrees(-69.93, 18.48)
        self.assertIn(f"{round(float(x), 3)},{round(float(y), 3)},19N,Well ñ 1", rows[1])
        self.assertEqual(len(geo.read(csv_)), 2 + 3 + 5)
        (self.dir / "l.csv").write_text(f"1,{float(y)},{float(x)},12.5,BM\n2,{float(y) + 100},{float(x)},13,TREE\n")
        points, at, _ = geo.raw_files(self.dir / "l.csv")
        self.assertEqual((at, len(points), points[1]["properties"]), ("", 2, {"name": 2, "description": "TREE"}))
        with self.assertRaisesRegex(ConversionError, "UTM zone"):
            geo.read(self.dir / "l.csv")
        read_so_far = geo.read(geo.to_map(self.dir / "l.csv", self.dir / "l.kml", "19N"))
        self.assertTrue(np.allclose(read_so_far[0]["geometry"]["coordinates"], (-69.93, 18.48, 12.5), atol=1e-7))
        (self.dir / "z.csv").write_text(f"name,easting,northing,zone\nA,{float(x)},{float(y)},19N\n")
        self.assertTrue(np.allclose(geo.read(self.dir / "z.csv")[0]["geometry"]["coordinates"], (-69.93, 18.48), atol=1e-7))


if __name__ == "__main__":
    unittest.main()
