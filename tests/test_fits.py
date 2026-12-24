import ctypes
import os
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication

from alidade import fits, pickers
from alidade.actions import ActionResult
from alidade.config import Config
from alidade.kinds import Format
from alidade.pickers import Picker
from alidade.processes import ConversionError
from alidade.ui import fits as card
from alidade.ui.fits_watch import Openings

WINDOW = r'''
import ctypes, sys, win32con, win32gui
name, kinds, title = sys.argv[1:4]
def item(kind, text, number, style=0):
    return [kind, text, number, (5, 5, 90, 60), win32con.WS_CHILD | win32con.WS_VISIBLE | style]
def handle(window, message, w, l):
    if message == win32con.WM_INITDIALOG:
        box = win32gui.GetDlgItem(window, 1136)
        win32gui.SendMessage(box, win32con.CB_ADDSTRING, 0, kinds)
        win32gui.SendMessage(box, win32con.CB_SETCURSEL, 0, 0)
        print(window, flush=True)
    elif message == win32con.WM_COMMAND and w & 0xFFFF == 1:
        print(win32gui.GetWindowText(win32gui.GetDlgItem(window, int(name))), flush=True)
        win32gui.EndDialog(window, 1)
    return 0
parts = [["Test", (0, 0, 200, 100), win32con.WS_POPUP | win32con.WS_VISIBLE | win32con.WS_CAPTION, None, None],
         item("EDIT", "", int(name)), item("COMBOBOX", "", 1136, win32con.CBS_DROPDOWNLIST), item(128, title, 1), item(128, "Cancel", 2)]
win32gui.DialogBoxIndirect(0, parts, 0, handle)
'''


def _photo(path: Path, size=(400, 300)) -> Path:
    Image.effect_noise(size, 90).convert("RGB").save(path)
    return path


class Reading(unittest.TestCase):
    def test_what_a_window_says_it_takes(self):
        self.assertEqual(pickers.extensions("Images (*.JPG;*.png; *.jpg)"), ("jpg", "png"))
        self.assertEqual(pickers.extensions("All files (*.*)"), ())
        self.assertEqual(pickers.extensions("Homework ( * . pdf ; *.docx )"), ("pdf", "docx"))
        self.assertIn("jpg", pickers.named("Image Files"))
        self.assertEqual(pickers.named("Adobe Acrobat Document"), ("pdf",))
        self.assertEqual(pickers.named("Custom Files"), ())

    def test_a_real_window_of_another_program(self):
        def window(*arguments: str):
            process = subprocess.Popen([sys.executable, "-c", WINDOW, *arguments], stdout=subprocess.PIPE, text=True)
            self.addCleanup(process.stdout.close)
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
            return process, int(process.stdout.readline())

        process, number = window("1148", "Homework (*.pdf;*.docx)", "Open")
        end = time.monotonic() + 5
        while not ((found := pickers.recognize(number)) and found.takes) and time.monotonic() < end:
            time.sleep(0.02)
        self.assertEqual((found.takes, found.folder, found.replaced), (("pdf", "docx"), "", False))
        self.assertTrue(found.program.startswith("python"))
        self.assertTrue(found.is_there)
        paths = [Path(r"C:\Façade\beam 1.pdf"), Path(r"C:\b.pdf")]
        self.assertTrue(pickers.put(found, paths))
        ctypes.windll.user32.PostMessageW(ctypes.c_void_p(ctypes.windll.user32.GetDlgItem(ctypes.c_void_p(number), 1)), 0xF5, 0, 0)
        self.assertEqual(process.stdout.readline().count(".pdf"), 2)
        process.wait(5)
        self.assertFalse(found.is_there)
        self.assertFalse(pickers.put(found, paths))
        self.assertIsNone(pickers.recognize(window("1149", "x", "OK")[1]))

    def test_one_that_is_not_ready_is_asked_again(self):
        app = QApplication.instance() or QApplication([])
        ready, empty = Picker(7, "a.exe", ("pdf",), "C:\\"), Picker(7, "a.exe")
        for answers, wanted in (([None, empty, ready], ready), ([empty, empty, empty], empty)):
            openings, told = Openings(), []
            openings._WAITS = (0, 0, 0, 0)
            openings.opened.connect(told.append)
            openings._last = 7
            with unittest.mock.patch.object(pickers, "recognize", side_effect=answers):
                openings._try(7, 0)
                end = time.monotonic() + 5
                while not told and time.monotonic() < end:
                    app.processEvents()
            self.assertEqual(told, [wanted])


class Making(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.config = Config(output_folder=str(self.dir / "out"))

    def fit(self, path, takes=(), want=None, limit=0):
        return fits.Fitting([path], takes, want, limit, self.config).run_it()

    def test_what_each_file_becomes(self):
        photo, sheet, page = Path("a.heic"), Path("b.mcdx"), Path("c.docx")
        self.assertEqual(fits.target_of(photo, ("pdf", "png", "jpg"), None), Format.JPG)
        self.assertEqual(fits.target_of(sheet, ("png", "pdf"), None), Format.PDF)
        self.assertEqual(fits.target_of(photo, (), Format.PDF), Format.PDF)
        self.assertIsNone(fits.target_of(Path("x.jpg"), ("jpeg",), None))
        self.assertTrue(fits.can(Path("x.jpg"), ("jpeg",), None))
        self.assertFalse(fits.can(page, ("mp3",), None))
        self.assertFalse(fits.can(Path("x.nothing"), (), None))
        self.assertEqual(fits.formats(("jpeg", "jpg", "docx", "pdf", "flp")), [Format.PDF, Format.JPG, Format.DOCX])

    def test_the_right_kind_and_size(self):
        photo = _photo(self.dir / "a.png", (1500, 1100))
        self.assertEqual(self.fit(photo, ("png",)), [photo])
        [out] = self.fit(photo, ("pdf",))
        self.assertEqual((out.name, out.parent.name), ("a.pdf", "out"))
        [out] = self.fit(photo, ("jpeg",))
        self.assertEqual(out.name, "a.jpeg")
        [out] = self.fit(photo, ("png", "jpg"), limit=0.3)
        self.assertEqual(out.suffix, ".jpg")
        self.assertLessEqual(out.stat().st_size, 300_000)
        self.assertEqual(sorted(p.suffix for p in (self.dir / "out").iterdir()), [".jpeg", ".jpg", ".pdf"])
        self.assertTrue(photo.exists())

    def test_what_cannot_be(self):
        text = self.dir / "a.txt"
        text.write_text("hello")
        with self.assertRaisesRegex(ConversionError, "can't become MP3"):
            self.fit(text, ("mp3",))

    def test_the_latest_files(self):
        for n, name in enumerate(("old.pdf", "new.docx", "~$new.docx", "x.unknown")):
            (self.dir / name).write_text("x")
            os.utime(self.dir / name, (1000 + n, 1000 + n))
        with unittest.mock.patch.object(fits, "_shortcuts", return_value=[self.dir / "old.pdf", self.dir / "gone.pdf", Path()]), \
                unittest.mock.patch.object(fits, "downloads", return_value=self.dir), unittest.mock.patch.object(Path, "home", return_value=self.dir / "none"):
            self.assertEqual([p.name for p in fits.recent()], ["new.docx", "old.pdf"])


class TheCard(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.photo = _photo(self.dir / "a.png")
        self.config = Config(output_folder=str(self.dir / "out"))
        self.put = []
        self.accepts = True
        for target, name, value in ((pickers, "put", lambda _p, paths: self.put.append(paths) or self.accepts), (pickers, "to_front", lambda _p: None),
                                    (fits, "recent", lambda _f: [self.photo, Path("b.mcdx"), Path("c.mp3")])):
            patch = unittest.mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def card(self, *takes: str) -> card.FitsCard:
        c = card.FitsCard(Picker(0, "chrome.exe", takes), self.config)
        self.addCleanup(c.deleteLater)
        c.show()
        return c

    def wait(self, ready, seconds=15):
        end = time.monotonic() + seconds
        while not ready() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(ready())

    def names(self, c) -> list[str]:
        return [c.listing.item(n).text() for n in range(c.listing.count())]

    def test_picking_a_recent_file(self):
        c, recorded = self.card("pdf", "docx"), []
        c.recorded.connect(lambda a, r: recorded.append((a.ext, r)))
        self.assertIn("PDF, Word", c.said.text())
        self.assertFalse(c.more.isVisible())
        c.main_button.click()
        self.wait(lambda: c.files is not None)
        self.assertEqual(self.names(c), ["a.png", "b.mcdx"])
        c.search.setText("a.p")
        self.assertEqual(self.names(c), ["a.png"])
        c.listing.itemClicked.emit(c.listing.item(0))
        self.assertEqual(c.main_button.text(), "Cancel")
        self.wait(lambda: self.put)
        self.assertEqual(self.put[0][0].name, "a.pdf")
        self.assertIn("press Open", c.said.text())
        self.assertEqual(recorded[0][0], "pdf")
        self.assertIsInstance(recorded[0][1], ActionResult)

    def test_when_the_window_does_not_say(self):
        c = self.card()
        c.open_up()
        self.assertEqual(c.want, Format.PDF)
        next(b for b in c.group.buttons() if b.text() == "JPG").click()
        self.assertEqual(self.config.fits_last, {"chrome.exe": "jpg"})
        again = self.card()
        again.open_up()
        self.assertEqual(again.want, Format.JPG)
        again._by_hand = False
        again._on_read("Homework (*.pdf;*.docx)")
        self.assertEqual((again.takes, again.want), (("pdf", "docx"), None))
        self.assertEqual([b.text() for b in again.group.buttons()], ["Best", "PDF", "Word"])

    def test_a_window_that_cannot_be_written_in(self):
        self.accepts = False
        c = self.card("png")
        c.go([self.photo])
        self.wait(lambda: c.fitting is None)
        self.assertIn("Paste it", c.said.text())
        self.assertEqual(self.app.clipboard().text(), str(self.photo))

    def test_what_goes_wrong_is_said(self):
        c = self.card("mp3")
        c.go([self.photo])
        self.wait(lambda: c.fitting is None)
        self.assertEqual((c.said.objectName(), self.put), ("error", []))
        self.assertIn("can't become MP3", c.said.text())

    def test_not_in_this_program(self):
        c, saved = self.card("pdf"), []
        c.config_changed.connect(lambda: saved.append(1))
        c._quiet("chrome.exe")
        self.assertEqual((self.config.fits_quiet, self.config.fits_enabled, len(saved)), (["chrome.exe"], True, 1))
        self.card("pdf")._quiet("")
        self.assertFalse(self.config.fits_enabled)
        kept = Config.from_dict({"fits_quiet": ["a.exe", 3], "fits_enabled": False, "fits_last": {"a.exe": "jpg", "b": 1}})
        self.assertEqual((kept.fits_quiet, kept.fits_enabled, kept.fits_last), (["a.exe"], False, {"a.exe": "jpg"}))

    def test_it_goes_beside_the_window(self):
        area = self.app.primaryScreen().availableGeometry()
        width, height = 372, 300
        for window in ((0, 0, 300, 400), (area.width() - 300, 0, area.width(), 400), (0, 0, area.width(), area.height()), (-9, -9, area.width() + 9, area.height() + 9)):
            at = card.spot(window, width, height)
            inner = QRect(at.x() + 26, at.y() + 26, width - 52, height - 52)
            self.assertTrue(area.contains(inner), (window, inner))


if __name__ == "__main__":
    unittest.main()
