import os
import time
import unittest
import unittest.mock
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import QApplication, QLabel

from alidade import update
from alidade.config import Config
from alidade.processes import ConversionError
from alidade.ui import logo
from alidade.ui.release import ReleaseCard, points

NOTES = """## What's new
- **Maps** open in the [new viewer](https://x.y) by @someone in https://github.com/a/b/pull/3
* The wheel is `faster`
1. Third <b>thing</b>
- Four
- Five
- Six
- Seven

**Full Changelog**: https://github.com/a/b/compare/v1...v2"""


class Releases(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.reason = ""
        self.t = ReleaseCard(update.Release("0.6.0", "https://x", 96_000_000, "0" * 64, NOTES, "2027-01-05T10:00:00Z"),
                                Config(), lambda: self.reason)
        self.addCleanup(self.t.close)

    def wait(self, condition):
        end = time.monotonic() + 5
        while not condition() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertTrue(condition())

    def test_notes_become_sentences(self):
        self.assertEqual(points(NOTES)[:3], ["Maps open in the new viewer", "The wheel is faster", "Third <b>thing</b>"])
        self.assertEqual(len(points(NOTES)), 7)
        self.assertEqual(points("# Title\n\nJust one fix."), ["Just one fix."])
        self.assertEqual(points(""), [])

    def test_shows_version_size_date_and_news(self):
        texts = " | ".join(w.text() for w in self.t.findChildren(QLabel))
        for said in ("Alidade 0.6.0", "96 MB", "January 5", f"You have {update.__version__}", "The wheel is faster", "Third <b>thing</b>"):
            self.assertIn(said, texts)
        self.assertNotIn("Six", texts)

    def test_nothing_is_cut_on_a_small_screen(self):
        notes = "\n".join("- " + "Something that takes a while to tell " * 3 for _ in range(5))
        card = ReleaseCard(update.Release("0.6.0", "https://x", 3_640_000, "0" * 64, notes, small=True), Config())
        self.addCleanup(card.deleteLater)
        card.adjustSize()
        self.assertGreater(card.height(), card.screen().availableGeometry().height() * 2 // 3)
        self.assertEqual(card.height(), card.heightForWidth(card.width()))

    def test_small_updates_say_so(self):
        card = ReleaseCard(update.Release("0.6.0", "https://x", 3_640_000, "0" * 64, small=True), Config())
        self.addCleanup(card.close)
        self.assertIn("only downloads what changed", card.state.text())
        card._make_progress(50)
        self.assertEqual(card.state.text(), "Downloading: 1.8 of 3.6 MB")

    def test_update_waits_for_running_files(self):
        self.reason = "Ready. It installs as soon as your files are done."
        with unittest.mock.patch.object(update, "download_it", lambda _n, advances_by: advances_by(50) or Path("x.exe")), \
                unittest.mock.patch.object(update, "install") as install:
            self.t.put.click()
            self.wait(lambda: "as soon as" in self.t.state.text())
            install.assert_not_called()
            self.reason = ""
            self.wait(lambda: install.called)
            install.assert_called_once_with(Path("x.exe"), False)

    def test_can_retry_after_a_failure(self):
        with unittest.mock.patch.object(update, "download_it", side_effect=ConversionError("Couldn't download: no internet")):
            self.t.put.click()
            self.wait(lambda: self.t.put.text() == "Try again")
        self.assertIn("no internet", self.t.state.text())
        self.assertFalse(self.t.put.isHidden())

    def test_cancel_stops_the_download(self):
        cut_off = []

        def slow(_n, advances_by):
            try:
                while True:
                    advances_by(1)
                    time.sleep(0.01)
            except Exception as e:
                cut_off.append(e)
                raise

        with unittest.mock.patch.object(update, "download_it", slow):
            self.t.put.click()
            self.t.later.click()
            self.wait(lambda: cut_off)

    def test_skipping_a_version_is_remembered(self):
        said_ones = []
        self.t.skipped.connect(said_ones.append)
        self.t.skip.click()
        self.assertEqual(said_ones, ["0.6.0"])


class Logo(unittest.TestCase):
    def test_the_icon_file_is_the_logo_of_the_app(self):
        app = QApplication.instance() or QApplication([])
        with Image.open(Path(logo.__file__).parent.parent / "resources" / "alidade.ico") as file:
            self.assertEqual({s for s, _ in file.info["sizes"]}, set(logo.SIZES))
            for side in (16, 48, 256):
                drawn, saved = logo.picture(side).toImage(), file.ico.getimage((side, side)).convert("RGBA")
                for x, y in ((side // 2, side // 4), (side // 2, round(side * 0.6)), (side // 8, side // 2)):
                    self.assertLessEqual(max(abs(a - b) for a, b in zip(drawn.pixelColor(x, y).getRgb(), saved.getpixel((x, y)))), 3)
        del app


if __name__ == "__main__":
    unittest.main()
