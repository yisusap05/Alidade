import tempfile
import unittest
from pathlib import Path
from unittest import mock

from alidade.actions import actions_for
from alidade.config import Config
from alidade.engines import detect_engines, usable_ones
from alidade.tools import cad, libredwg
from alidade.converters import resolve_it
from alidade.processes import ConversionError
from alidade.kinds import Format


class Choice(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dwg = Path(self._tmp.name) / "a.dwg"
        self.dwg.write_bytes(b"AC1032")
        self.dxf = self.dwg.with_suffix(".dxf")

    def use(self, autocad, turned_off=(), installed=True, fails=False):
        config = Config(offline_engines=list(turned_off))
        with mock.patch.object(cad, "locate_autocad", return_value=Path("x") if autocad else None), \
                mock.patch.object(Config, "load", return_value=config), \
                mock.patch.object(libredwg, "locate", return_value=Path("y") if installed else None), \
                mock.patch.object(cad, "_autocad", side_effect=ConversionError("license") if fails else None) as theirs, \
                mock.patch.object(libredwg, "to_dxf") as free:
            cad.to_dxf(self.dwg, self.dxf)
        return theirs.called, free.called

    def test_autocad_goes_first(self):
        self.assertEqual(self.use(autocad=True), (True, False))
        self.assertEqual(self.use(autocad=False), (False, True))
        self.assertEqual(self.use(autocad=True, turned_off=["autocad"]), (False, True))
        self.assertEqual(self.use(autocad=True, fails=True), (True, True))
        with self.assertRaisesRegex(ConversionError, "license"):
            self.use(autocad=True, fails=True, installed=False)

    def test_with_none_says_how_to_get_one(self):
        with mock.patch.object(libredwg, "locate", return_value=None), self.assertRaisesRegex(ConversionError, "Engines page"):
            libredwg.to_dxf(self.dwg, self.dxf)

    def test_requested_engine(self):
        self.assertEqual(resolve_it(Format.DWG, Format.PDF)[0], "libredwg")
        self.assertEqual(resolve_it(Format.DWG, Format.DXF)[0], "libredwg")
        self.assertEqual(resolve_it(Format.DXF, Format.DWG)[0], "autocad")
        engine_list = {m.id: m for m in detect_engines(Config())}
        with_it = [engine_list["internal"], mock.Mock(id="autocad", available=True), mock.Mock(id="libredwg", available=False)]
        without = [engine_list["internal"], mock.Mock(id="autocad", available=False), mock.Mock(id="libredwg", available=False)]
        self.assertIn("libredwg", usable_ones(with_it))
        self.assertNotIn("libredwg", usable_ones(without))

    def test_notice_in_the_wheel(self):
        config = Config()
        pdf = lambda there_is: next(a for a in actions_for([self.dwg], config, there_is) if a.id == "pdf")
        self.assertIn("check the result", pdf({"internal", "libredwg"}).detail)
        self.assertNotIn("check the result", pdf({"internal", "libredwg", "autocad"}).detail)
        self.assertTrue(pdf({"internal"}).engine_missing)

    def test_paragraph_measurements(self):
        self.assertEqual(libredwg._rescale("i-9,l9,t9", 1 / 3), "i-3,l3,t3")
        self.assertEqual(libredwg._rescale("t9,12,c48", 1 / 3), "t3,4,c16")
        self.assertEqual(libredwg._rescale("xqc,sm1.5,l6", 0.5), "xqc,sm1.5,l3")

    def test_what_autocad_rejects(self):
        import ezdxf

        document = ezdxf.new("R2010")
        document.styles.add("X|REF", font="ltypeshp.shx", dxfattribs={"flags": 17})
        covered = document.modelspace().add_wipeout([(0, 0), (4, 0), (4, 3)])
        covered._boundary_path = covered._boundary_path[:3]
        libredwg._complete(document)
        self.assertEqual(len(covered.boundary_path), 4)
        self.assertTrue(covered.boundary_path[0].isclose(covered.boundary_path[-1]))
        self.assertFalse(document.styles.has_entry("X|REF"))
        self.assertTrue(any(e.dxf.name == "" for e in document.entitydb.values() if e.dxftype() == "STYLE"))
        self.assertTrue(libredwg._CONTROLS_LIST.match("BLOCKROTATEACTION"))
        self.assertFalse(libredwg._CONTROLS_LIST.match("BLOCK_RECORD") or libredwg._CONTROLS_LIST.match("DICTIONARY"))


@unittest.skipUnless(cad.locate_autocad() and libredwg.locate(), "needs AutoCAD, which creates the DWG files, and LibreDWG")
class Versions(unittest.TestCase):
    def test_all_come_out_equal(self):
        import ezdxf

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp = Path(tmp) / "Drawing ñ"
            tmp.mkdir()
            document = ezdxf.new("R2010", setup=True)
            document.layers.add("Axes ñ", color=3)
            model = document.modelspace()
            model.add_lwpolyline([(0, 0), (30, 0), (30, 20)], close=True, dxfattribs={"layer": "Axes ñ"})
            model.add_text("Pipe Ø 4 ²", height=2).set_placement((3, 3))
            model.add_mtext("Concrete façade\\PSecond line", dxfattribs={"char_height": 1.5, "insert": (3, 15)})
            model.add_linear_dim(base=(0, -5), p1=(0, 0), p2=(30, 0)).render()
            model.add_hatch(color=1).paths.add_polyline_path([(5, 5), (9, 5), (9, 9)], is_closed=True)
            document.saveas(tmp / "base.dxf")
            for version in ("2000", "2004", "2010", "2018"):
                with self.subTest(version):
                    dwg, dxf = tmp / f"p {version}.dwg", tmp / f"p {version}.dxf"
                    write = Path.write_text
                    with mock.patch.object(Path, "write_text", lambda s, t, **k: write(s, t.replace("_.SAVEAS\n2018", f"_.SAVEAS\n{version}"), **k)):
                        cad._autocad(tmp / "base.dxf", dwg)
                    libredwg.to_dxf(dwg, dxf)
                    done = cad._read(dxf)
                    m = done.modelspace()
                    self.assertEqual(sorted(e.dxftype() for e in m), ["DIMENSION", "HATCH", "LWPOLYLINE", "MTEXT", "TEXT"])
                    self.assertEqual(m.query("TEXT")[0].dxf.text, "Pipe Ø 4 ²")
                    self.assertEqual(m.query("MTEXT")[0].text, "Concrete façade\\PSecond line")
                    self.assertEqual(m.query("LWPOLYLINE")[0].dxf.layer, "Axes ñ")
                    self.assertAlmostEqual(m.query("DIMENSION")[0].get_measurement(), 30)
                    self.assertGreater(cad.convert(dxf, dxf.with_suffix(".pdf")).stat().st_size, 1000)


if __name__ == "__main__":
    unittest.main()
