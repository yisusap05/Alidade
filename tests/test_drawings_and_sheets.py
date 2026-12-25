import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image

from alidade.actions import actions_for
from alidade.config import Config
from alidade.converters import convert
from alidade.kinds import Format, Request
from alidade.processes import Cancelled, ConversionError, Helper, Task
from alidade.tools import cad, mathcad

_XPS = "http://schemas.microsoft.com/xps/2005/06"


def dwfx(path: Path, sheets: int = 2) -> Path:
    pages = [f"/s{n}.fpage" for n in range(sheets)]
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="fdseq" ContentType="application/vnd.ms-package.xps-fixeddocumentsequence+xml"/>'
                   '<Default Extension="fdoc" ContentType="application/vnd.ms-package.xps-fixeddocument+xml"/>'
                   '<Default Extension="fpage" ContentType="application/vnd.ms-package.xps-fixedpage+xml"/></Types>')
        z.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   f'<Relationship Id="a" Type="{_XPS}/fixedrepresentation" Target="/a.fdseq"/></Relationships>')
        z.writestr("a.fdseq", f'<FixedDocumentSequence xmlns="{_XPS}"><DocumentReference Source="/a.fdoc"/></FixedDocumentSequence>')
        z.writestr("a.fdoc", f'<FixedDocument xmlns="{_XPS}">' + "".join(f'<PageContent Source="{p}"/>' for p in pages) + "</FixedDocument>")
        for page in pages:
            z.writestr(page[1:], f'<FixedPage xmlns="{_XPS}" Width="960" Height="480"><Path Data="M 0,0 L 480,0 480,480 0,480 Z" Fill="#FFFF0000"/></FixedPage>')
    return path


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)


class Dwfx(Base):
    def test_to_pdf_and_picture(self):
        source = dwfx(self.dir / "plan.dwfx")
        output = cad.from_dwfx(source, self.dir / "plan.pdf")
        with pymupdf.open(output) as d:
            self.assertEqual((d.page_count, [round(v) for v in d[0].rect]), (2, [0, 0, 720, 360]))
            self.assertTrue(d[0].get_drawings())
        result = convert(Request(source, self.dir / "plan.png", Format.DWFX, Format.PNG))
        self.assertTrue(result.ok, result.error)
        done = result.output_path
        with Image.open(next(done.rglob("*.png")) if done.is_dir() else done) as i:
            a = np.asarray(i.convert("RGB"))
        self.assertEqual((a[a.shape[0] // 2, a.shape[1] // 4].tolist(), a[a.shape[0] // 2, a.shape[1] * 3 // 4].tolist()), ([255, 0, 0], [255, 255, 255]))

    def test_damaged(self):
        (self.dir / "x.dwfx").write_bytes(b"nothing")
        with self.assertRaises(ConversionError):
            cad.from_dwfx(self.dir / "x.dwfx", self.dir / "x.pdf")
        self.assertFalse((self.dir / "x.pdf").exists())

    def test_what_is_offered(self):
        for name in ("a.dwfx", "a.mcdx"):
            ids = [a.id for a in actions_for([Path(name)], Config(), {"internal", "pymupdf", "mathcad"})]
            self.assertLessEqual({"pdf", "png", "jpg"}, set(ids), name)


class _Sheets:
    Count = 0


class _Stand:
    Worksheets = _Sheets()

    def __init__(self, failures: int = 0, wait: float = 0.0, closing: int = 0) -> None:
        self.failures, self.wait, self.closing, self.opened = failures, wait, closing, []

    def Open(self, path):
        time.sleep(self.wait)
        if self.failures:
            self.failures -= 1
            raise RuntimeError("the server is gone")
        if self.closing:
            self.closing -= 1
            return None
        self.opened.append(Path(path).name)
        return self

    def SaveAs(self, path):
        with pymupdf.open() as d:
            d.new_page().insert_text((72, 90), "x := 2")
            d.save(path)

    def Close(self, _how):
        pass


class Mathcad(Base):
    def setUp(self):
        super().setUp()
        for name, value in (("locate", unittest.mock.Mock(return_value=Path("MathcadPrime.exe"))), ("_IDLE", 0.3)):
            patch = unittest.mock.patch.object(mathcad, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        patch = unittest.mock.patch.object(mathcad, "_shelf", return_value=self.dir / "kept")
        patch.start()
        self.addCleanup(patch.stop)
        self.sheet = self.write("beam.mcdx")

    def write(self, name: str, inside: str = "") -> Path:
        with zipfile.ZipFile(self.dir / name, "w") as z:
            z.writestr(zipfile.ZipInfo("mathcad/worksheet.xml"), f"<worksheet>{name}{inside}</worksheet>")
        return self.dir / name

    def with_stand(self, *stands):
        patch = unittest.mock.patch.object(mathcad, "_start", side_effect=list(stands))
        self.addCleanup(patch.stop)
        return patch.start()

    def tearDown(self):
        end = time.monotonic() + 5
        while mathcad._thread is not None and time.monotonic() < end:
            time.sleep(0.02)
        self.assertIsNone(mathcad._thread)

    def test_to_pdf_and_picture_with_a_single_mathcad(self):
        mathcad._IDLE = 2.0
        stand = _Stand()
        starts = self.with_stand(stand)
        mathcad.convert(self.sheet, self.dir / "beam.pdf")
        with pymupdf.open(self.dir / "beam.pdf") as d:
            self.assertIn("x := 2", d[0].get_text())
        mathcad.convert(self.sheet, self.dir / "beam.png")
        self.assertTrue((self.dir / "beam.png").exists())
        mathcad.convert(self.write("wind.mcdx"), self.dir / "wind.pdf")
        self.assertEqual((starts.call_count, stand.opened), (1, ["beam.mcdx", "wind.mcdx"]))

    def test_what_can_change_by_itself_is_printed_again(self):
        stand = _Stand()
        self.with_stand(stand)
        for name, inside in (("data.mcdx", "READEXCEL"), ("beam.mcdx", "x"), ("beam.mcdx", "y")):
            for _ in range(2):
                mathcad.convert(self.write(name, inside), self.dir / "out.pdf")
        self.assertEqual(stand.opened, ["data.mcdx", "data.mcdx", "beam.mcdx", "beam.mcdx"])

    def test_its_window_was_closed(self):
        starts = self.with_stand(_Stand(closing=9), _Stand())
        names = ["one.mcdx", "two.mcdx", "three.mcdx"]
        with ThreadPoolExecutor(3) as group:
            list(group.map(lambda n: mathcad.convert(self.write(n), self.dir / f"{n}.pdf"), names))
        self.assertEqual((starts.call_count, all((self.dir / f"{n}.pdf").exists() for n in names)), (2, True))
        starts.side_effect = [_Stand(closing=9), _Stand(closing=9)]
        self.tearDown()
        with self.assertRaisesRegex(ConversionError, "newer version"):
            mathcad.convert(self.write("new.mcdx"), self.dir / "new.pdf")

    def test_it_does_not_start(self):
        starts = self.with_stand()
        starts.side_effect = lambda: time.sleep(0.2) or (_ for _ in ()).throw(RuntimeError("Server execution failed"))
        with ThreadPoolExecutor(3) as group:
            tasks = [group.submit(mathcad.convert, self.write(f"{n}.mcdx"), self.dir / f"{n}.pdf") for n in range(3)]
        self.assertTrue(all("isn't answering" in str(t.exception()) for t in tasks))
        self.assertEqual(starts.call_count, 2)

    def test_canceling_one_in_the_queue_does_not_stop_the_other(self):
        self.with_stand(_Stand(wait=0.6))
        with ThreadPoolExecutor(2) as group, unittest.mock.patch.object(mathcad, "_mine", unittest.mock.Mock(pid=0)), \
                unittest.mock.patch.object(mathcad, "_finish"), unittest.mock.patch.object(mathcad, "_kill_it") as kill:
            first = group.submit(mathcad.convert, self.sheet, self.dir / "beam.pdf")
            time.sleep(0.2)
            task = Task()

            def second() -> None:
                with task:
                    mathcad.convert(self.write("wind.mcdx"), self.dir / "wind.pdf")

            other = group.submit(second)
            time.sleep(0.1)
            task.cancel()
            self.assertIsInstance(other.exception(), Cancelled)
            self.assertTrue(first.result().exists())
            kill.assert_not_called()

    def test_starts_another_if_the_first_one_was_closed(self):
        starts = self.with_stand(_Stand(failures=1), _Stand())
        mathcad.convert(self.sheet, self.dir / "beam.pdf")
        self.assertEqual(starts.call_count, 2)
        starts.side_effect = [_Stand(failures=9), _Stand(failures=9)]
        self.tearDown()
        with self.assertRaisesRegex(ConversionError, "isn't answering"):
            mathcad.convert(self.write("other.mcdx"), self.dir / "other.pdf")

    def test_cancelled(self):
        self.with_stand(_Stand(wait=1), _Stand())
        task = Task()
        threading.Timer(0.2, task.cancel).start()
        start = time.monotonic()
        with self.assertRaises(Cancelled), task:
            mathcad.convert(self.sheet, self.dir / "beam.pdf")
        self.assertLess(time.monotonic() - start, 0.9)
        self.assertFalse((self.dir / "beam.pdf").exists())
        mathcad.convert(self.sheet, self.dir / "beam.pdf")

    def test_what_is_not_a_worksheet(self):
        whole = self.sheet.read_bytes()
        for content in (b"\0" * 5000, whole[: len(whole) // 2], b""):
            self.sheet.write_bytes(content)
            with self.assertRaisesRegex(ConversionError, "isn't a valid Mathcad Prime worksheet"):
                mathcad.convert(self.sheet, self.dir / "beam.pdf")


class Helpers(unittest.TestCase):
    def alive_after(self, let_go: bool) -> bool:
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        helper = Helper(process.pid)
        self.assertIsNone(helper.poll())
        if let_go:
            helper.let_go()
        del helper
        try:
            process.wait(1)
        except subprocess.TimeoutExpired:
            return True
        return False

    def test_it_leaves_with_alidade(self):
        self.assertFalse(self.alive_after(let_go=False))

    def test_the_persons_stays(self):
        self.assertTrue(self.alive_after(let_go=True))


if __name__ == "__main__":
    unittest.main()
