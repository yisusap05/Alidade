import os
import re
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
from PIL import Image
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from alidade import engines
from alidade.config import Config
from alidade.ui import themes, widgets
from alidade.ui.styles import sheet
from alidade.ui.main_window import _PAGES, MainWindow
from alidade.ui.previews import Previews


class Themes(unittest.TestCase):
    def test_everything_is_readable_in_every_theme(self):
        self.assertGreaterEqual(len(themes.THEMES), 12)
        for t in themes.THEMES.values():
            for letter, background, minimum in ((t.text, t.background, 7), (t.text, t.height, 6), (t.soft, t.panel, 4.5), (t.soft, t.height, 4.5),
                                         (t.accent, t.panel, 4.5), (t.on_accent, t.accent, 4.5), (t.good, t.panel, 4), (t.bad, t.panel, 4)):
                self.assertGreaterEqual(themes.contrast(letter, background), minimum, f"{t.id}: {letter} on {background}")
            self.assertEqual(re.findall(r"@\w+", sheet(t)), [], t.id)

    def test_every_accent_is_readable_in_every_theme(self):
        for theme in themes.THEMES:
            for accent in themes.ACCENTS:
                t = themes.of_app(Config(theme=theme, accent=accent))
                self.assertGreaterEqual(themes.contrast(t.accent, t.panel), 4.5, (theme, accent))

    def test_old_and_broken_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "config.json"
            with unittest.mock.patch("alidade.config.CONFIG_FILE", file):
                for text, theme, wheel_steps in (('{"theme": "wine"}', "wine", "wine"),
                                           ('{"theme": "no-longer-exists", "wheel_theme": 5, "wheel_transparency": 900}', "gold", "gold"),
                                           ('{"theme": "brass", "wheel_theme": "glass"}', "brass", "glass")):
                    file.write_text(text)
                    c = Config.load()
                    self.assertEqual((themes.of_app(c).id, themes.of_wheel(c).id), (theme, wheel_steps))
                    self.assertLessEqual(c.wheel_transparency, 60)


class WithWindow(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.photos = []
        for i in range(3):
            self.photos.append(self.dir / f"photo{i}.jpg")
            Image.effect_noise((900, 600), 60).convert("RGB").save(self.photos[-1], quality=95)
        self.pdf = self.dir / "doc.pdf"
        with pymupdf.open() as d:
            for n in range(12):
                d.new_page().insert_text((72, 90), f"Page {n + 1}")
            d.save(self.pdf)
        self.resident = unittest.mock.Mock(hotkey_taken=False)
        self.v = MainWindow(Config(), self.resident)
        self.v.save_config = lambda: True
        self.addCleanup(self.v.deleteLater)
        self.p = self.v.convert_page

    def wait(self, ready, seconds=20):
        end = time.monotonic() + seconds
        while not ready() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(ready())

    def action(self, id_):
        return next(a for a in self.p.all_ones if a.id == id_)

    def test_pages_and_strip(self):
        self.p.add_files([self.pdf])
        self.p.sheets.grab()
        self.p.paper.grab()
        self.wait(lambda: self.p.sheets.total == 12 and self.p.previews._maps[1700])
        self.assertFalse(self.p.left.isHidden())
        self.p.sheets.go(5)
        self.assertEqual(self.p.paper.page, 5)
        self.p.add_files(self.photos)
        self.assertEqual(self.p.selected, self.photos)
        self.assertTrue(self.p.left.isHidden())
        self.p.take_away(self.photos[0])
        self.assertEqual((self.p.selected, len(self.p.paths)), (self.photos[1:], 3))
        self.p.empty_out()
        self.assertTrue(self.p.right.isHidden() and self.p.bottom.isHidden())

    def test_convert_several_and_undo(self):
        self.p.add_files(self.photos)
        self.assertFalse(self.p.button.isEnabled())
        self.p.choose_action(self.action("webp"))
        self.assertEqual(self.p.button.text(), "Convert 3 files to WEBP")
        self.p.button.click()
        self.assertEqual((self.p.button.text(), self.v.busy()), ("Cancel", True))
        self.assertTrue(self.v.working())
        self.wait(lambda: self.p.work is None)
        self.assertEqual([s.name for _, s in self.p.result.outputs], [f"photo{i}.webp" for i in range(3)])
        self.assertEqual(self.p.notice_title.text(), "3 files are ready")
        self.resident.record.assert_called_once()
        self.assertFalse(self.v.working())
        self.assertFalse(self.v.busy())
        self.p.release_memory()
        self.assertEqual(self.p.paths, [])

    def test_joining_comes_first_with_several_files(self):
        def in_view():
            row = self.p.panel
            return [w.text() for i in range(row.count()) if row.itemAt(i).widget() for w in row.itemAt(i).widget().findChildren(QLabel)]

        other = self.dir / "other.pdf"
        other.write_bytes(self.pdf.read_bytes())
        self.p.add_files([self.pdf, other])
        self.assertEqual(in_view()[0], "Merge")

    def test_history_says_what_happened(self):
        for target, done, wait_time in ((self.photos[0], "Merge", "→  Merge"), (self.photos[0], "pdf", "→  PDF"), (self.dir / "not here.pdf", "pdf", "Undone, moved or deleted")):
            card = widgets.RecentCard({"source": str(self.pdf), "target": str(target), "target_format": done, "ok": True, "date_text": "2026-01-02T10:00"})
            self.assertIn(wait_time, " ".join(w.text() for w in card.findChildren(QLabel)))

    def test_removing_one_from_the_history(self):
        history = self.v.config.history
        history.extend({"source": f"C:/a{n}.docx", "target": f"C:/a{n}.pdf", "source_format": "docx", "target_format": "pdf", "ok": True,
                        "date_text": f"2026-01-{28 - n // 5:02}T10:00"} for n in range(60))
        self.v.save_config = unittest.mock.Mock()
        self.v.show()
        self.v.go_to("History")
        page = self.v.page_of("History")
        bar = page.area_rect.verticalScrollBar()
        self.wait(lambda: bar.maximum() > 2000)
        for name in ("C:/a13.docx", "C:/a14.docx"):
            bar.setValue(900)
            card = next(c for c in page.findChildren(widgets.RecentCard) if c.isVisible() and c.entry["source"] == name)
            cross = next(b for b in card.findChildren(QPushButton) if b.accessibleName() == "Remove from history")
            cross.setFocus()
            cross.click()
            QTest.qWait(350)
            self.assertNotIn(name, [e["source"] for e in history])
            self.assertEqual(bar.value(), 900)
        self.assertEqual((len(history), self.v.save_config.call_count), (58, 2))
        page.search_field.setText("a59")
        self.assertEqual([c.entry["source"] for c in page.findChildren(widgets.RecentCard) if c.isVisible()], ["C:/a59.docx"])

    def test_switches_plus_format(self):
        self.p.add_files(self.photos[:1])
        for id_ in ("img-gray", "png"):
            self.p.choose_action(self.action(id_))
        self.assertEqual(([a.id for a in self.p.steps], self.p.main_one.id), (["img-gray"], "png"))
        self.assertIn("Grayscale, then PNG", self.p.order.text())
        self.p.convert()
        self.wait(lambda: self.p.work is None)
        self.assertEqual(self.p.result.errors, [])
        output = self.p.result.outputs[0][1]
        with Image.open(output) as f:
            r, g, b = f.convert("RGB").getpixel((30, 30))
        self.assertEqual((output.suffix, r == g == b), (".png", True))
        self.p.choose_action(self.action("img-gray"))
        self.assertEqual(self.p.steps, [])

    def test_quality(self):
        self.p.add_files(self.photos[:1])
        self.p.choose_action(self.action("webp"))
        weights = []
        for variant in (0, 2):
            self.p.variants["webp"] = variant
            self.p.convert()
            self.wait(lambda: self.p.work is None)
            weights.append(self.p.result.outputs[0][1].stat().st_size)
        self.assertGreater(weights[0], weights[1] * 1.3)

    def test_error_and_cancel(self):
        broken = self.dir / "broken.jpg"
        broken.write_bytes(b"I am not a photo")
        self.p.add_files([broken])
        self.p.choose_action(self.action("png"))
        self.p.convert()
        self.wait(lambda: self.p.work is None)
        self.assertEqual(self.p.notice_title.text(), "It didn't work")
        self.assertIn("broken.jpg", self.p.notice_text.text())
        self.p.add_files([self.pdf])
        self.p.choose_action(self.action("png"))
        self.p.convert()
        self.p.cancel()
        self.assertEqual((self.p.work, self.p.bar.isHidden()), (None, True))

    def test_editors_and_their_result(self):
        self.p.add_files([self.pdf])
        self.p.choose_action(next(a for a in self.p.all_ones if a.editor == "sign"))
        name, paths, on_ready = self.resident.open_editor.call_args.args
        self.assertEqual((name, paths), ("sign", [self.pdf]))
        on_ready(self.action("txt"), None, [self.pdf])
        self.wait(lambda: self.p.work is None)
        self.assertEqual(self.p.result.outputs[0][1].suffix, ".txt")

    def test_first_time(self):
        paper = self.p.paper
        paper._place()
        self.assertIn("shake", paper.tip_button.text())
        paper.tip_button.click()
        self.assertEqual(self.v.findChildren(type(self.v.page("Wheel")))[0].isVisibleTo(self.v), True)
        self.v.config.shake_enabled = self.v.config.drag_enabled = False
        paper._place()
        self.assertFalse(paper.tip_button.isVisibleTo(paper))
        self.v.show()
        self.v.close()
        self.resident.staying.assert_called()

    def test_missing_engine_is_explained_and_installed(self):
        video = self.dir / "a.mp4"
        video.write_bytes(b"x")
        with unittest.mock.patch("alidade.converters.locate_ffmpeg", return_value=None), \
                unittest.mock.patch("alidade.engines.locate_ffmpeg", return_value=None):
            engines._seen_files.clear()
            self.p.add_files([str(video)])
            notes = [e.text() for e in self.p.findChildren(QLabel) if e.text().startswith("↓")]
            self.assertEqual(notes, ["↓  Installs FFmpeg first (119 MB, free)"])
            self.assertEqual(set(engines.DOWNLOADABLES), set(engines._PINNED_FILES))
            trim = self.action("vid-trim")
            self.assertTrue(trim.engine_missing and trim.editor)
            with unittest.mock.patch("alidade.engines.download_engine") as download_it:
                self.p.choose_action(trim)
                self.wait(lambda: self.resident.open_editor.called)
        engines._seen_files.clear()
        download_it.assert_called_once()
        self.assertEqual(self.resident.open_editor.call_args.args[:2], (trim.editor, [video]))
        self.assertFalse(self.p._fetching)

    def test_warns_on_libreoffice_first_run(self):
        self.p.add_files([str(self.pdf)])
        self.p.work = object()
        with unittest.mock.patch("alidade.converters.libreoffice_first_run", return_value=False):
            self.p._notify_first_run(self.p._series)
            self.assertNotIn("LibreOffice", self.p.notice_title.text())
        with unittest.mock.patch("alidade.converters.libreoffice_first_run", return_value=True):
            self.p._notify_first_run(self.p._series - 1)
            self.assertNotIn("LibreOffice", self.p.notice_title.text())
            self.p._notify_first_run(self.p._series)
        self.assertIn("LibreOffice", self.p.notice_title.text())
        self.p.work = None

    def test_every_option(self):
        for paths in ([self.pdf], self.photos, [self.pdf, self.photos[0]]):
            self.p.empty_out()
            self.p.add_files(paths)
            drawer = self.p.drawer
            drawer.open_item()
            self.assertEqual({f.action.id for f in drawer.chips}, {a.id for a in self.p.all_ones})
            drawer.search_box.setText("zip")
            self.assertEqual(drawer.chips[0].action.id, "zip")
            drawer.search_box.setText("nosuchthing")
            self.assertEqual(drawer.chips, [])
            drawer.save()

    def test_type_what_you_want(self):
        self.p.add_files(self.photos[:1])
        self.p.drawer.open_item("under 100 kb and as webp")
        self.assertEqual(self.p.drawer.chips[0].action.id, "phrase")
        self.p.drawer._first_one()
        self.p.convert()
        self.wait(lambda: self.p.work is None)
        self.assertEqual(self.p.result.errors, [])
        output = self.p.result.outputs[0][1]
        self.assertEqual(output.suffix, ".webp")
        self.assertLessEqual(output.stat().st_size, 100_000)

    def test_favorites_and_presets(self):
        self.p.add_files([self.pdf])
        self.p.pin("sha256")
        self.assertEqual(self.p.config.wheel_pinned["pdf"], ["sha256"])
        self.assertEqual(self.p._switches[0][1].id, "sha256")
        self.p.config.presets = [{"name": "For the client", "target_format": "docx"}, {"name": "No", "target_format": "mp4"}]
        self.assertEqual([(a.id, a.label) for a in self.p.presets()], [("docx", "For the client")])

    def test_every_page_in_two_themes(self):
        self.v.config.history = [{"source": str(self.pdf), "target": str(self.photos[0]), "source_format": "pdf", "target_format": "jpg",
                                    "date_text": "2026-01-02T03:04:05", "ok": True, "error": None}, {}]
        for theme in ("glass", "wine"):
            self.v.config.theme = theme
            self.v.apply_theme()
            for name in (*_PAGES, "Convert", "Automate", "History", "Settings", "Help"):
                self.v.go_to(name)
                self.assertFalse(self.v.grab().isNull())
        self.v._section("History")._do_it("continue", self.v.config.history[0])
        self.assertEqual(self.p.selected, [self.photos[0]])

    def test_choose_app_and_wheel_theme(self):
        self.v.go_to("Themes")
        page = self.v._done_ones["Themes"]
        next(b for b in page.of_app.buttons() if b.theme.id == "forest").click()
        self.assertEqual((themes.current().id, themes.of_wheel(self.v.config).id), ("forest", "forest"))
        next(b for b in page.of_wheel.buttons() if b.theme.id == "glass").click()
        self.assertEqual((self.v.config.wheel_theme, page.same.isChecked(), themes.current().id), ("glass", False, "forest"))
        page.same.click()
        self.assertEqual(self.v.config.wheel_theme, "")


class PreviewsTest(unittest.TestCase):
    def test_does_not_hold_the_file_or_leave_threads(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            data, is_closed = Path(tmp) / "points.csv", Path(tmp) / "key.pdf"
            data.write_text("P,X,Y\n1,2,3\n")
            with pymupdf.open() as d:
                d.new_page()
                d.save(is_closed, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")
            v = Previews(Config())
            failures = []
            v.failure.connect(lambda r, m: failures.append((r.name, m)))
            end = time.monotonic() + 15
            while time.monotonic() < end and not (v.view(data) and failures):
                v.view(is_closed)
                app.processEvents()
                time.sleep(0.01)
            self.assertIn("password", failures[0][1])
            self.assertFalse(v.drawing_now(is_closed))
            while time.monotonic() < end and v._thread is not None:
                time.sleep(0.05)
            self.assertIsNone(v._thread)
            data.unlink()
            is_closed.unlink()

    def test_picker_does_not_open_in_the_windows_folder(self):
        with tempfile.TemporaryDirectory() as tmp, unittest.mock.patch.object(widgets, "_last_folder", ""), \
                unittest.mock.patch.object(widgets.QFileDialog, "getOpenFileNames") as dialog:
            dialog.side_effect = [([], ""), ([str(Path(tmp) / "a.pdf")], ""), ([], "")]
            for expected in (widgets.initial_folder(), widgets.initial_folder(), tmp):
                widgets.choose_files(None, "Choose files")
                self.assertTrue(expected)
                self.assertEqual(Path(dialog.call_args.args[2]), Path(expected))


if __name__ == "__main__":
    unittest.main()
