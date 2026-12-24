import os
import re
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from alidade import format_request, update
from alidade.actions import Action
from alidade.config import Config
from alidade.ui import request_card
from alidade.ui.release import ReleaseCard
from alidade.ui.request_card import RequestCard
from alidade.ui.resident import Resident

ROOT = Path(__file__).resolve().parent.parent


class Requests(unittest.TestCase):
    def test_only_when_nothing_can_be_read(self):
        def unknown(*names):
            return format_request.unknown([Path(n) for n in names])

        self.assertEqual(unknown("beam.SLDPRT", "other.sldprt", "a.sm"), ["sldprt", "sm"])
        self.assertEqual(unknown("beam.sldprt", "photo.png"), [])
        self.assertEqual(unknown("a.aa1", "a.aa2", "a.aa3", "a.aa4"), ["aa1", "aa2", "aa3"])
        for nothing in ("photo.png", "plan.dwg", "notes.py", "LICENSE", "setup.exe", "film.crdownload", "Mr. John Smith and family"):
            self.assertEqual(unknown(nothing), [], nothing)

    def test_the_link_carries_the_two_formats_and_nothing_else(self):
        link = urlsplit(format_request.url(["sldprt"], "PDF & Word", "someone/alidade"))
        self.assertEqual((link.netloc, link.path), ("github.com", "/someone/alidade/issues/new"))
        self.assertEqual({k: v[0] for k, v in parse_qs(link.query).items()}, {
            "template": "format_request.yml", "title": "[Format] .sldprt → PDF & Word", "source": ".sldprt", "target": "PDF & Word"})
        self.assertEqual(format_request.url(["sldprt"], "PDF", ""), "")

    def test_the_form_has_those_boxes(self):
        form = (ROOT / ".github" / "ISSUE_TEMPLATE" / "format_request.yml").read_text(encoding="utf-8")
        self.assertLessEqual({"source", "target"}, set(re.findall(r"^    id: (\w+)$", form, re.M)))


class Cards(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.config = Config()

    def wait(self, condition, seconds=4):
        end = time.monotonic() + seconds
        while not condition() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        return condition()

    def card(self, target=""):
        card = RequestCard(["sldprt"], self.config, target)
        self.addCleanup(card.close)
        self.settled = []
        card.settled.connect(self.settled.append)
        return card

    def test_the_target_is_chosen_or_typed(self):
        card = self.card()
        self.assertFalse(card.ask.isEnabled())
        word = card.group.buttons()[1]
        word.click()
        self.assertEqual(card.target, "Word")
        word.click()
        self.assertFalse(card.ask.isEnabled())
        word.click()
        card.other.setText("  LaTeX ")
        card.other.textEdited.emit("LaTeX")
        self.assertEqual(card.target, "LaTeX")
        card.group.buttons()[0].click()
        self.assertEqual((card.target, card.other.text()), ("PDF", ""))
        self.assertEqual(self.card("STEP").target, "STEP")

    def test_asking_opens_the_form_once(self):
        card = self.card("PDF")
        with unittest.mock.patch.object(format_request, "url", return_value="https://github.com/a/b/issues/new?x=1"), \
                unittest.mock.patch.object(request_card.QDesktopServices, "openUrl", return_value=True) as opened:
            card.ask.click()
        self.assertEqual(opened.call_args.args[0].toString(), "https://github.com/a/b/issues/new?x=1")
        self.assertEqual(self.settled, [["sldprt"]])
        self.assertFalse(card.ask.isVisibleTo(card))

    def test_without_a_browser_it_can_be_tried_again(self):
        card = self.card("PDF")
        with unittest.mock.patch.object(format_request, "url", return_value="https://github.com/a"), \
                unittest.mock.patch.object(request_card.QDesktopServices, "openUrl", return_value=False):
            card.ask.click()
        self.assertEqual(self.settled, [])
        self.assertTrue(card.ask.isVisibleTo(card))

    def test_before_publishing_it_is_copied(self):
        card = self.card("PDF")
        with unittest.mock.patch.object(format_request, "url", return_value=""):
            card.ask.click()
        self.assertIn(".sldprt → PDF", self.app.clipboard().text())

    def test_cards_do_not_cover_each_other(self):
        first, second = self.card(), ReleaseCard(update.Release("9.0.0", "https://x", 1, "0" * 64), self.config)
        self.addCleanup(second.close)
        with unittest.mock.patch("alidade.ui.card.QGuiApplication.primaryScreen") as screen:
            from PySide6.QtCore import QRect
            screen.return_value.availableGeometry.return_value = QRect(0, 0, 1920, 1040)
            first.appear()
            self.wait(lambda: first.windowOpacity() == 1, 1)
            second.appear()
            self.wait(lambda: second.windowOpacity() == 1, 1)
        from alidade.ui.card import SHADOW
        self.assertLess(second.geometry().bottom() - SHADOW, first.y() + SHADOW)

    def test_the_tests_do_not_touch_the_real_app(self):
        from alidade import config
        from alidade.ui import handover

        self.assertNotIn(config.APP_DIR, config.CONFIG_FILE.parents)
        self.assertTrue(handover.CHANNEL.startswith("Alidade-tests-"))

    def test_settled_formats_are_remembered(self):
        self.config.formats_settled = ["sldprt"]
        self.config.save()
        self.assertEqual(Config.load().formats_settled, ["sldprt"])


class FromTheWheel(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "beam.sldprt"
        self.file.write_bytes(b"x")
        self.photo = Path(folder.name) / "photo.png"
        self.photo.write_bytes(b"x")
        self.resident = Resident(self.app, Config())
        self.addCleanup(self.resident.deleteLater)
        self.addCleanup(self.resident.server.close)
        self.addCleanup(self.resident.hotkey.take_away)
        self.addCleanup(self.resident.tray.hide)
        self.addCleanup(lambda: self.resident._request_card and self.resident._request_card.close())

    def spin(self, seconds=1.1):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)

    def close_on(self, path):
        self.assertTrue(self.resident.wheel.open_item([path], QPoint(300, 300)))
        self.resident.wheel.close_it()
        self.spin()
        return self.resident._request_card

    def test_offers_once_after_closing(self):
        card = self.close_on(self.file)
        self.assertEqual(card.extensions, ["sldprt"])
        card.close()
        self.spin(0.2)
        self.assertIsNone(self.resident._request_card)
        self.assertIsNone(self.close_on(self.file))

    def test_never_for_what_it_reads_or_was_settled(self):
        self.assertIsNone(self.close_on(self.photo))
        self.resident.config.formats_settled = ["sldprt"]
        self.assertIsNone(self.close_on(self.file))

    def test_not_after_using_the_wheel(self):
        wheel = self.resident.wheel
        wheel.open_item([self.file], QPoint(300, 300))
        with unittest.mock.patch.object(self.resident, "open_editor"):
            wheel.run_action(Action("phone", "To phone", "", "tool", "", editor="phone"))
        self.spin()
        self.assertIsNone(self.resident._request_card)

    def test_do_not_ask_again_is_kept(self):
        self.close_on(self.file).never.click()
        self.assertEqual(Config.load().formats_settled, ["sldprt"])

    def test_an_open_window_does_not_hold_an_update(self):
        self.resident.open_in_window([self.photo])
        self.assertTrue(self.resident.main_window.busy())
        self.assertEqual(self.resident._why_wait(), "")
        self.resident.wheel.state = "work"
        self.assertIn("files are done", self.resident._why_wait())
        self.resident.wheel.state = "hidden"
        self.resident._editors.append(object())
        self.assertIn("close the tool", self.resident._why_wait())
        self.resident._editors.clear()
        self.resident.main_window.convert_page.empty_out()
        self.resident.main_window.close_completely()

    def test_the_window_offers_it_too(self):
        self.resident.open_in_window([self.file])
        self.spin(0.4)
        page = self.resident.main_window.convert_page
        self.assertTrue(any("No conversions for .sldprt" in w.text() for w in page.findChildren(QLabel)))
        next(b for b in page.findChildren(QPushButton) if b.text().startswith("Ask for this format")).click()
        self.assertEqual(self.resident._request_card.extensions, ["sldprt"])
        self.resident._request_card.close()
        page.selected = [self.photo]
        page.request_link(["png"], "step").click()
        self.assertEqual(self.resident._request_card.target, "step")
        self.resident.main_window.close_completely()


if __name__ == "__main__":
    unittest.main()
