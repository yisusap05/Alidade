import json
import os
import re
import tempfile
import unittest
import unittest.mock
from dataclasses import asdict, replace
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from alidade import config as config_module
from alidade import feedback, processes, settings_file
from alidade.config import Config
from alidade.processes import ConversionError
from alidade.ui import dialogs, help_page, pages
from alidade.ui.main_window import MainWindow

ROOT = Path(__file__).resolve().parent.parent
FAILED = {"source": r"C:\Users\ana\Budget 2026.docx", "target": ".", "source_format": "docx", "target_format": "pdf", "ok": False,
          "error": r"Budget 2026.docx: LibreOffice couldn't write C:\Users\ana\Desktop\Budget 2026.pdf (ana@mail.com)"}


def query(address: str) -> dict:
    return {k: v[0] for k, v in parse_qs(urlsplit(address).query).items()}


class Feedback(unittest.TestCase):
    def test_nothing_private_comes_along(self):
        with unittest.mock.patch.object(feedback.Path, "home", return_value=Path(r"C:\Users\ana")):
            text = feedback.details(["ffmpeg"], [{"ok": True}, FAILED])
            self.assertEqual(feedback.anonymous(r"Hi, Ana. \\server\plans\pier 4.dwg isn't there"), "Hi, [user]. [path]")
        self.assertIn("docx → pdf: [file]: LibreOffice couldn't write", text)
        self.assertIn("Engines: ffmpeg", text)
        for private in ("Budget", "ana", "Desktop", "mail.com"):
            self.assertNotIn(private, text)

    def test_an_unexpected_error_can_be_told(self):
        import sys
        import threading

        from alidade import problems

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, unittest.mock.patch.object(problems, "FILE", Path(tmp) / "p.txt"), \
                unittest.mock.patch.object(sys, "excepthook"), unittest.mock.patch.object(threading, "excepthook"), unittest.mock.patch.object(sys, "stderr", None):
            self.assertNotIn("Unexpected", feedback.details([], []))
            problems.watch()
            worker = threading.Thread(target=lambda: feedback.last_error([None]))
            worker.start()
            worker.join()
            self.assertRegex(feedback.details([], []), r"Unexpected: Alidade [\d.]+: AttributeError: .* \(feedback\.py:\d+ last_error\)")
            sys.excepthook(ValueError, ValueError(r"C:\Users\ana\Budget.docx"), None)
            self.assertIn("ValueError: [path]", feedback.details([], []))
            self.assertNotIn("Budget", feedback.details([], []))
            problems.FILE.write_text("2020-01-01 10:00\nold", "utf-8")
            self.assertNotIn("Unexpected", feedback.details([], []))

    def test_only_a_recent_error_counts(self):
        self.assertEqual(feedback.last_error([{"ok": True}] * 10 + [FAILED]), "")
        self.assertEqual(feedback.last_error([{}, {"ok": False, "error": None}]), "")

    def test_the_forms(self):
        for kind in ("problem", "idea"):
            address, fits = feedback.url(kind, "It won't open & it's odd\nsecond line", "Alidade 1", "someone/alidade")
            values = query(address)
            self.assertTrue(fits)
            self.assertEqual(values["what"], "It won't open & it's odd\nsecond line")
            self.assertTrue(values["title"].endswith("It won't open & it's odd second line"))
            form = (ROOT / ".github" / "ISSUE_TEMPLATE" / values["template"]).read_text(encoding="utf-8")
            self.assertIn("what", re.findall(r"^    id: (\w+)$", form, re.M))
        self.assertIn("details", re.findall(r"^    id: (\w+)$", (ROOT / ".github/ISSUE_TEMPLATE/problem.yml").read_text("utf-8"), re.M))
        self.assertEqual(query(feedback.url("other", "Hello", "", "a/b")[0]), {"title": "Hello", "body": "Hello"})
        address, fits = feedback.url("problem", "ñ" * 5000, "Alidade 1", "a/b")
        self.assertFalse(fits)
        self.assertLess(len(address), 7000)
        self.assertEqual(query(address)["details"], "Alidade 1")
        self.assertEqual(feedback.url("idea", "x", "", ""), ("", True))

    def test_a_file_that_is_only_in_onedrive_is_explained(self):
        with unittest.mock.patch.object(Path, "open", side_effect=PermissionError(13, "Permission denied")):
            self.assertIn("open in another program", processes.explain(ValueError("x"), Path("plan.pdf")))
            with unittest.mock.patch.object(processes, "in_the_cloud", return_value=True):
                self.assertIn("only in OneDrive", processes.explain(ValueError("x"), Path("plan.pdf")))


class Downloads(unittest.TestCase):
    def test_no_internet_is_explained(self):
        import urllib.error

        from alidade import engines

        for error, said in ((urllib.error.URLError("getaddrinfo failed"), "internet connection"), (TimeoutError(), "internet connection"),
                            (urllib.error.HTTPError("u", 503, "x", {}, None), r"error \(503\)"), (OSError(28, "x"), "disk is full")):
            with unittest.mock.patch.object(engines, "_download", side_effect=error), self.assertRaisesRegex(ConversionError, said):
                engines.download_engine("pandoc")

    def test_a_download_cut_off_halfway(self):
        import io

        from alidade import engines

        answer = unittest.mock.MagicMock(headers={"Content-Length": "10"})
        answer.read = io.BytesIO(b"12345").read
        answer.__enter__.return_value = answer
        with tempfile.TemporaryDirectory() as tmp, unittest.mock.patch("urllib.request.urlopen", return_value=answer), self.assertRaises(ConnectionError):
            engines._download_file("https://x", Path(tmp) / "f", None)

    def test_only_the_expected_file_is_used(self):
        import hashlib
        import io
        import zipfile

        from alidade import engines

        inside = io.BytesIO()
        with zipfile.ZipFile(inside, "w") as package:
            package.writestr("pandoc-3.15/../../evil.exe", b"no")
            package.writestr("pandoc-3.15/pandoc.exe", b"program")
        data = inside.getvalue()

        def fetch(_url, target, _progress):
            target.write_bytes(data)

        for package in (p for packages in engines._PINNED_FILES.values() for p in packages):
            self.assertTrue(package.url.startswith("https://") and re.fullmatch("[0-9a-f]{64}", package.sha256), package.name)
        pinned = engines._PINNED_FILES["pandoc"][0]
        right = replace(pinned, byte_count=len(data), sha256=hashlib.sha256(data).hexdigest())
        with tempfile.TemporaryDirectory() as tmp, unittest.mock.patch.object(engines, "APP_DIR", Path(tmp)), \
                unittest.mock.patch.object(engines, "_download_file", side_effect=fetch):
            folder = Path(tmp) / "engines/pandoc"
            with self.assertRaisesRegex(RuntimeError, "isn't what was expected"):
                engines.download_engine("pandoc")
            self.assertEqual(list(folder.iterdir()), [])
            with unittest.mock.patch.dict(engines._PINNED_FILES, {"pandoc": (right,)}):
                self.assertEqual(engines.download_engine("pandoc").read_bytes(), b"program")
            self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()}, {"pandoc.exe": b"program", "version.txt": b"3.15"})


class Settings(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "config.json"
        self.enterContext(unittest.mock.patch.object(config_module, "CONFIG_FILE", self.file))

    def test_a_damaged_file_is_kept_aside(self):
        for inside in (b"", b'{"theme": "wi', b"\0" * 900, b"[1]", b"[" * 200_000, b"\xff\xfe"):
            self.file.write_bytes(inside)
            self.assertEqual(Config.load(), Config())
            self.assertEqual(self.file.with_name("config.damaged.json").read_bytes(), inside)

    def test_anything_in_any_place(self):
        for name in asdict(Config()):
            for value in (None, 5, "x", [], {}, [1, None, {}], {"a": {"b": 1}}, True):
                self.assertIsInstance(Config.from_dict({name: value}), Config, name)

    def test_edited_with_notepad(self):
        self.file.write_text('{"theme": "wine"}', encoding="utf-8-sig")
        self.assertEqual(Config.load().theme, "wine")

    def test_another_program_has_it_open(self):
        Config(theme="wine").save()
        real, times = Path.read_text, []

        def read(path, *args, **more):
            times.append(1)
            if len(times) < 3:
                raise PermissionError(13, "x")
            return real(path, *args, **more)

        with unittest.mock.patch.object(Path, "read_text", read), unittest.mock.patch.object(config_module.time, "sleep"):
            self.assertEqual(Config.load().theme, "wine")

    def test_a_save_that_fails_leaves_the_previous_one(self):
        Config(theme="wine").save()
        with unittest.mock.patch.object(config_module.os, "fsync", side_effect=OSError(28, "x")), self.assertRaises(OSError):
            Config(theme="plum").save()
        self.assertEqual(Config.load().theme, "wine")


class SettingsFile(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "s.json"

    def test_there_and_back(self):
        one = Config(theme="wine", hotkey="Alt+Shift+C", output_folder=r"C:\Users\ana", history=[FAILED], engine_paths={"ffmpeg": r"C:\ana\ffmpeg.exe"},
                     watch_folders=[{"folder": r"C:\ana", "target_format": "pdf"}], wheel_pinned={"image": ["webp"]})
        one.recipes = [{**one.recipes[0], "name": "Mine"}, one.recipes[1]]
        settings_file.save(one, self.path)
        self.assertNotIn("ana", self.path.read_text("utf-8"))
        settings = settings_file.read(self.path)
        self.assertEqual(settings_file.groups_in(settings), list(settings_file.GROUPS))
        two = Config(output_folder=r"D:\out")
        start = asdict(two)
        before = settings_file.apply(two, settings, ["look", "recipes"])
        self.assertEqual((two.theme, two.hotkey, two.output_folder), ("wine", "Ctrl+Alt+C", r"D:\out"))
        self.assertEqual([r["name"] for r in two.recipes], ["For the web", "Send photos", "Notes to PDF", "Mine"])
        self.assertEqual(len({r["id"] for r in two.recipes}), 4)
        settings_file.apply(two, settings, ["wheel", "recipes"])
        self.assertEqual((two.hotkey, two.wheel_pinned, len(two.recipes)), ("Alt+Shift+C", {"image": ["webp"]}, 4))
        settings_file.restore(two, before)
        self.assertEqual(asdict(two), start)

    def test_strange_files(self):
        for text in ("", "[]", "{}", "null", '{"settings": {}}', '{"alidade_settings": 1, "settings": []}', "\0\1", "[" * 100_000):
            self.path.write_text(text, "utf-8")
            with self.assertRaisesRegex(ConversionError, "isn't a settings file"):
                settings_file.read(self.path)
        self.path.write_text(json.dumps({"alidade_settings": 9, "settings": {
            "theme": 5, "hotkey": "Win+L", "recipes": "x", "active_fields": [1], "fields_version": "a", "engine_paths": {"ffmpeg": "evil.exe"}, "wheel_transparency": 900}}), "utf-8")
        config = Config()
        settings_file.apply(config, settings_file.read(self.path), list(settings_file.GROUPS))
        self.assertEqual((config.theme, config.hotkey, config.engine_paths, config.wheel_transparency, config.active_fields),
                         ("gold", "Ctrl+Alt+C", {}, 60, Config().active_fields))


class Window(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.resident = unittest.mock.Mock(hotkey_taken=False)
        self.v = MainWindow(Config(history=[FAILED]), self.resident)
        self.v.save_config = lambda: True
        self.addCleanup(self.v.deleteLater)

    def test_help(self):
        self.v._buttons["Help"].click()
        h = self.v.stack.currentWidget()
        h.update_details()
        self.assertFalse(h.send.isEnabled())
        self.assertIn("Last error: docx → pdf", h.technical.text())
        h.text.setPlainText("It didn't open")
        self.assertTrue(h.send.isEnabled())
        h.send.click()
        copied = QApplication.clipboard().text()
        self.assertIn("It didn't open", copied)
        self.assertIn("Last error", copied)
        h.include.setChecked(False)
        h.send.click()
        self.assertNotIn("Last error", QApplication.clipboard().text())
        h.chips["format"].click()
        self.assertTrue(h.text.isHidden() and h.technical.isHidden())
        self.assertFalse(h.send.isEnabled())
        h.source.setText("SLDPRT, .f3d")
        h.target.setText("STEP")
        h._refresh()
        h.send.click()
        self.assertEqual(QApplication.clipboard().text(), "Format request for Alidade: .sldprt, .f3d → STEP")

    def test_published_it_opens_the_browser(self):
        self.v.report_problem()
        h = self.v.stack.currentWidget()
        h.text.setPlainText("Odd")
        with unittest.mock.patch.object(help_page.feedback, "url", return_value=("https://github.com/a/b/issues/new?x=1", True)), \
                unittest.mock.patch.object(help_page.QDesktopServices, "openUrl", return_value=True) as opened:
            h.send.click()
        self.assertEqual(opened.call_args[0][0].toString(), "https://github.com/a/b/issues/new?x=1")
        self.assertIn("Thank you", h.state.text())

    def test_missing_formats_can_be_offered_again(self):
        self.v.config.formats_settled = ["mcdx", "sm"]
        self.v.go_to("General")
        page = self.v.page("General")
        page._show_settled()
        self.assertIn(".mcdx, .sm", page.settled_text.text())
        page.offer_again.click()
        self.assertEqual(self.v.config.formats_settled, [])
        self.assertTrue(page.offer_again.isHidden())
        self.resident.forget_offers.assert_called_once()

    def test_settings_from_another_pc(self):
        path = settings_file.save(Config(theme="wine", confirm_overwrite=False), self.dir / "s.json")
        for name in ("Wheel", "Themes", "Recipes", "General"):
            self.v.go_to(name)
        old, page = self.v.page("Themes"), self.v.page("General")
        with unittest.mock.patch.object(pages, "choose_files", return_value=[str(path)]), \
                unittest.mock.patch.object(page, "_which_ones", side_effect=lambda there_is: there_is):
            page.bring_in.click()
            self.assertEqual((self.v.config.theme, page.overwrite_check.isChecked()), ("wine", False))
            self.assertIsNot(self.v.page("Themes"), old)
            self.resident.apply_config.assert_called_once()
            self.assertIn("Done", page.settings_state.text())
            page.go_back.click()
            self.assertEqual((self.v.config.theme, page.overwrite_check.isChecked()), ("gold", True))
            path.write_text("no", "utf-8")
            page.bring_in.click()
            self.assertIn("isn't a settings file", page.settings_state.text())
        for name in ("Wheel", "Themes", "Recipes"):
            self.v.go_to(name)
        page._save()
        self.assertTrue(self.v.config.confirm_overwrite)

    def test_choosing_what_to_bring(self):
        page = self.v.page("General")
        with unittest.mock.patch.object(dialogs.Dialog, "exec", return_value=1):
            self.assertEqual(page._which_ones(["look", "recipes"]), ["look", "recipes"])
        with unittest.mock.patch.object(dialogs.Dialog, "exec", return_value=0):
            self.assertEqual(page._which_ones(["look"]), [])


if __name__ == "__main__":
    unittest.main()
