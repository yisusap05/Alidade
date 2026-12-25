import ctypes
import os
import tempfile
import unittest
import unittest.mock
from ctypes import wintypes
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from alidade.actions import ActionResult
from alidade.config import Config
from alidade.ui import activation
from alidade.ui import wheel as wheel_steps
from alidade.ui.wheel import WheelWindow as Wheel


class ClickOutsideWheel(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.photo = Path(tmp.name) / "photo.jpg"
        self.photo.write_bytes(b"x")
        self.buttons, self.below = 0, 0
        fake = unittest.mock.Mock()
        fake.WindowFromPoint.side_effect = lambda _p: self.below
        fake.GetRawInputData.side_effect = self.read
        patch_obj = unittest.mock.patch.object(activation, "_u32", fake)
        patch_obj.start()
        self.addCleanup(patch_obj.stop)
        self.wheel = Wheel(Config())
        self.addCleanup(self.wheel.close_it)
        self.open_item()

    def open_item(self):
        self.wheel.open_item([self.photo], with_focus=False)
        self.wheel._dragging = False

    def read(self, _handle, _what, entry, _fits, _header):
        entry._obj.kind, entry._obj.buttons = 0, self.buttons
        return 48

    def click(self, outside, buttons=0x0001, message=0x00FF):
        main_window = int(self.wheel.winId())
        self.below, self.buttons = main_window + outside, buttons
        msg = wintypes.MSG(message=message)
        self.wheel.nativeEvent(b"windows_generic_MSG", ctypes.addressof(msg))
        self.app.processEvents()

    def test_closes_without_ever_having_focus(self):
        for state in ("choose", "end"):
            for buttons in (0x0001, 0x0004, 0x0010):
                with self.subTest(state, buttons=buttons):
                    self.open_item()
                    self.wheel.state = state
                    self.click(1, buttons)
                    self.assertEqual(self.wheel.state, "hidden")

    def test_closes_after_an_error_too(self):
        self.wheel.state = "end"
        self.wheel.result = ActionResult(errors=[(self.photo, "failed")])
        self.click(1)
        self.assertEqual(self.wheel.state, "hidden")

    def test_other_events_keep_it_open(self):
        self.click(0)
        self.click(1, buttons=0x0002)
        self.click(1, buttons=0)
        self.click(1, message=0x0200)
        self.assertEqual(self.wheel.state, "choose")
        self.wheel._dragging = True
        self.click(1)
        self.assertEqual(self.wheel.state, "choose")
        self.wheel._dragging = False
        self.wheel.state = "work"
        self.click(1)
        self.assertEqual(self.wheel.state, "work")
        self.wheel.state = "choose"


class Examples(unittest.TestCase):
    def test_suggested_phrases_are_understood(self):
        from alidade import phrases
        from alidade.actions import common_family

        QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            for name in "a.mp4 a.mp3 a.pdf a.jpg a.docx a.dxf a.csv a.srt a.stl a.kml a.ttf a.epub a.zip a.rar1".split():
                path = Path(tmp) / name
                path.write_bytes(b"x")
                with self.subTest(name):
                    phrase = wheel_steps.EXAMPLES.get(common_family([path]), "as PDF")
                    d = Wheel(Config())
                    d.open_item([path], with_focus=False)
                    self.assertTrue(phrases.as_action(phrase, [path], Config()) or d._search(phrase))
                    for n in range(1, len(phrase) + 1):
                        self.assertTrue(d._search(phrase[:n]), phrase[:n])
                    d.close_it()

    def test_waiting_while_a_phrase_is_unfinished(self):
        from alidade import phrases

        QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            photo = Path(tmp) / "a.jpg"
            photo.write_bytes(b"x")
            d = Wheel(Config())
            d.open_item([photo])
            self.addCleanup(d.close_it)
            for phrase in ("as PDF and under 2 MB", "under 2 MB and as PDF", "no background and bigger", "in grayscale and at 1920 px", "como PDF y menos de 2 MB"):
                for n in range(1, len(phrase) + 1):
                    d._filter_by(phrase[:n])
                    self.assertTrue(d.action_list, phrase[:n])
                self.assertEqual((phrase, d.action_list[0].id), (phrase, "phrase"))
            d._filter_by("as PDF and under 2")
            self.assertEqual([(a.id, a.label, a.detail) for a in d.action_list], [("typing", "Keep typing", "Single PDF → …")])
            before = dict(d.config.wheel_pinned)
            QTest.keyClick(d, Qt.Key.Key_Return)
            d._pin(0)
            self.assertEqual((d.state, d.filter_text, d.config.wheel_pinned), ("choose", "as PDF and under 2", before))
            for phrase in ("no sound", "as MP3", "for tiktok"):
                d._filter_by(phrase)
                self.assertEqual((phrase, d.action_list), (phrase, ()))
            for nonsense in ("qqq", "as PDF qqq", "as PDF qqq and", "under 2 cows"):
                d._filter_by(nonsense)
                self.assertEqual((nonsense, d.action_list), (nonsense, ()))
        for opening in phrases._BEGINNINGS:
            located, left = phrases._parse_phrase(opening)
            self.assertTrue(located, opening)
            self.assertEqual((opening, phrases._left_over(left)), (opening, []))


class ClosingRing(unittest.TestCase):
    def setUp(self):
        QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.photo = Path(tmp.name) / "photo.jpg"
        self.photo.write_bytes(b"x")
        self.d = Wheel(Config())
        self.d.open_item([self.photo], with_focus=False)
        self.d._animate = True
        self.addCleanup(self.d.hide)
        self.told = []
        self.d.converted.connect(lambda _a, r: self.told.append(r))
        self.d._last = (self.d.pages[0].actions[0], None)
        self.good = ActionResult(outputs=[(self.photo, self.photo)])

    def finish(self, result):
        series = self.d._begin(1)
        self.d._on_finished(series, result)

    def test_a_tiny_file_still_fills_the_ring(self):
        self.finish(self.good)
        self.assertEqual((self.d.state, len(self.told)), ("work", 1))
        seen = []
        while self.d.state == "work" and len(seen) < 100:
            seen.append(self.d._progress_seen)
            self.d._frame_box()
        self.assertEqual((self.d.state, self.d.result), ("end", self.good))
        self.assertEqual(seen, sorted(seen))
        self.assertTrue(any(0.4 < v < 0.6 for v in seen) and seen[-1] == 1.0)
        self.assertLess(len(seen) * 16, 550)

    def test_the_ring_goes_on_from_where_it_was(self):
        series = self.d._begin(1)
        self.d._progress_seen = 0.7
        self.d._on_finished(series, self.good)
        self.d._frame_box()
        self.assertGreaterEqual(self.d._progress_seen, 0.7)

    def test_no_waiting_without_animations_or_with_errors(self):
        self.finish(ActionResult(errors=[(self.photo, "failed")]))
        self.assertEqual(self.d.state, "end")
        self.d._animate = False
        self.finish(self.good)
        self.assertEqual(self.d.state, "end")

    def test_pressing_while_it_closes_shows_the_result(self):
        self.finish(self.good)
        self.d.cancel()
        self.assertEqual((self.d.state, self.d.result), ("end", self.good))


class OnFinished(unittest.TestCase):
    def finish(self, closes_itself, errors=False):
        QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        photo = Path(tmp.name) / "photo.jpg"
        photo.write_bytes(b"x")
        d = Wheel(Config(wheel_closes=closes_itself))
        self.addCleanup(d.close_it)
        d.open_item([photo], with_focus=False)
        d._dragging = False
        d._conclude(ActionResult(outputs=[(photo, photo)], errors=[(photo, "failed")] if errors else []))
        return d

    def test_leaves_even_with_the_mouse_on_it(self):
        d = self.finish(True)
        self.assertEqual((d.action_list, d._closing.interval()), ((), 1600))
        self.assertIn("Saved in ", d.notice)
        d._point_at(QPointF(wheel_steps.CENTER, wheel_steps.CENTER))
        self.assertEqual(d._closing.interval(), 1600)
        d._close_by_itself()
        self.assertEqual(d.state, "hidden")

    def test_stays_while_the_result_is_dragged(self):
        d = self.finish(True)
        d._pressed = QPointF(1, 1)
        d._close_by_itself()
        self.assertEqual(d.state, "end")
        d._pressed = None

    def test_an_error_waits(self):
        d = self.finish(True, errors=True)
        self.assertEqual(([a.id for a in d.action_list][-2:], d._closing.interval()), (["retry", "another"], 20_000))

    def test_stays_without_the_option(self):
        d = self.finish(False)
        self.assertEqual((d.action_list[0].id, d._closing.interval()), ("open", 6000))
        d._point_at(QPointF(wheel_steps.CENTER, wheel_steps.CENTER))
        d._close_by_itself()
        self.assertEqual(d.state, "end")


class Themes(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.d = Wheel(Config())
        self.addCleanup(self.d.close_it)
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.pdf = Path(tmp.name) / "report.pdf"
        self.pdf.write_bytes(b"%PDF-1.4")
        self.d.open_item([self.pdf], with_focus=False)
        self.d._dragging = False
        self.d._animate = False

    def at(self, r, angle):
        p = wheel_steps._point(r, angle)
        return QPointF(p.x() + wheel_steps.CENTER, p.y() + wheel_steps.CENTER)

    def click(self, point):
        QTest.mouseClick(self.d, Qt.MouseButton.LeftButton, pos=point.toPoint())

    def test_enter_switch_and_go_back_with_the_mouse(self):
        d = self.d
        titles = [p.title for p in d.pages]
        self.assertEqual((titles, d.seeing_topics, d.action_list), (["Convert", "Pages", "Text", "Protect", "Share"], True, ()))
        self.click(self.at(150, 72))
        self.assertEqual((d.pages[d.page].title, d.action_list[0].id), ("Pages", d.pages[1].actions[0].id))
        self.click(self.at(wheel_steps.R_RING, 0))
        self.assertEqual(d.pages[d.page].title, "Convert")
        self.click(self.at(0, 0))
        self.assertTrue(d.seeing_topics)

    def test_topic_click_does_not_pick_what_opens_below(self):
        d, spot = self.d, self.at(130, 0)
        with unittest.mock.patch.object(d, "_choose") as choose:
            d._point_at(spot)
            d._on_pause()
            self.assertEqual(d.pages[d.page].title, "Convert")
            self.click(spot)
            choose.assert_not_called()
            d._change_made = (d._change_made[0] - 5, d._change_made[1])
            self.click(spot)
            choose.assert_called_once()

    def test_quick_choice_after_moving_to_the_option(self):
        d = self.d
        with unittest.mock.patch.object(d, "_choose") as choose:
            self.click(self.at(130, 0))
            a, b = d._angles(0)
            self.click(self.at(130, (a + b) / 2))
            choose.assert_called_once_with(0, -1)

    def test_go_back_with_the_keyboard_then_close(self):
        d = self.d
        QTest.keyClick(d, Qt.Key.Key_3)
        self.assertEqual(d.pages[d.page].title, "Text")
        QTest.keyClick(d, Qt.Key.Key_Escape)
        self.assertTrue(d.seeing_topics)
        QTest.keyClick(d, Qt.Key.Key_Right)
        QTest.keyClick(d, Qt.Key.Key_Return)
        self.assertEqual((d.page, d.highlight), (0, 0))
        QTest.keyClick(d, Qt.Key.Key_Escape)
        QTest.keyClick(d, Qt.Key.Key_Escape)
        self.assertEqual(d.state, "hidden")

    def test_dragging_switches_topic_without_click(self):
        d = self.d
        d._dragging = True
        d._point_at(self.at(150, 72))
        self.assertTrue(d._paused.isActive())
        d._on_pause()
        self.assertEqual(d.pages[d.page].title, "Pages")
        d._point_at(self.at(wheel_steps.R_RING, 144))
        d._on_pause()
        self.assertEqual(d.pages[d.page].title, "Text")
        d._point_at(self.at(10, 0))
        self.assertTrue(d._pass_on.isActive())
        d.go_back()
        self.assertTrue(d.seeing_topics)

    def test_a_fresh_shake_gives_time_to_see_it(self):
        self.d.close_it()
        self.d.open_item([self.pdf], with_focus=False)
        self.d._point_at(self.at(150, 72))
        self.assertEqual(self.d._paused.interval(), 700)
        self.d._open_one -= 1
        self.d._point_at(self.at(150, 144))
        self.assertEqual(self.d._paused.interval(), 150)

    def test_every_option_is_hit_where_it_is_painted(self):
        d = self.d
        for theme in range(len(d.pages)):
            d.open_topic(theme)
            previews = []
            for i in range(len(d.action_list)):
                d._point_at(self.at(150, sum(d._angles(i)) / 2))
                previews.append(d.highlight)
            self.assertEqual(previews, list(range(len(d.action_list))))

    def test_what_does_not_fit_comes_in_batches(self):
        d = self.d
        d.open_topic(0)
        previews = {a.id for a in d.action_list}
        self.assertEqual((len(d.action_list), d.action_list[-1].id), (8, "more"))
        d._choose(7)
        previews |= {a.id for a in d.action_list}
        self.assertEqual(previews - {"more"}, {a.id for a in d.pages[0].actions})
        d._choose(len(d.action_list) - 1)
        self.assertEqual(d.batch_index, 0)

    def test_qualities_in_the_outer_ring(self):
        d = self.d
        d.open_topic(0)
        i = next(i for i, a in enumerate(d.action_list) if a.id == "pptx")
        d._point_at(self.at(150, sum(d._angles(i)) / 2))
        a, b = d._variant_angles()[1]
        d._point_at(self.at(240, (a + b) / 2))
        self.assertEqual((d.highlight, d.variant), (i, 1))

    def test_search_does_not_repeat_favorites(self):
        self.d.config.wheel_pinned["pdf"] = ["docx"]
        self.d._sort_out()
        self.assertEqual([a.id for a in self.d._search("word")].count("docx"), 1)

    def test_the_sentence_below_never_leaves_the_screen(self):
        area_rect = QApplication.primaryScreen().availableGeometry()
        for size in ("small", "normal", "large"):
            self.d.config.wheel_size = size
            self.d.open_item([self.pdf], QPoint(area_rect.center().x(), area_rect.bottom()))
            under = (wheel_steps.CENTER + wheel_steps.R_OUTER + 66) * self.d.scale
            self.assertLessEqual(self.d.y() + under, area_rect.bottom() + 1, size)

    def test_center_opens_the_window(self):
        received = []
        self.d.open_window.connect(received.append)
        self.click(self.at(0, 0))
        self.assertEqual(received, [[self.pdf]])


if __name__ == "__main__":
    unittest.main()
