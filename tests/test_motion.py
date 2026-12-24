import os
import time
import unittest
import unittest.mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QScrollArea, QVBoxLayout, QWidget

from alidade.config import Config
from alidade.ui import controls, dialogs, motion, themes
from alidade.ui.card import Card, Notice
from alidade.ui.styles import sheet


class _Base(unittest.TestCase):
    moving = False

    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        themes.use(Config())
        patch = unittest.mock.patch.object(motion, "enabled", lambda: self.moving)
        patch.start()
        self.addCleanup(patch.stop)
        self.window = QWidget()
        self.window.setStyleSheet(sheet(themes.current()))
        self.window.resize(700, 500)
        self.box = QVBoxLayout(self.window)
        self.addCleanup(self.window.deleteLater)

    def wait(self, ready, seconds=5):
        until = time.monotonic() + seconds
        while not ready():
            self.assertLess(time.monotonic(), until, "It never happened")
            QTest.qWait(5)

    def answer(self, do_it, ask):
        seen = []

        def look():
            dialog = QApplication.activeModalWidget()
            if dialog is None:
                QTimer.singleShot(10, look)
                return
            seen.append(dialog)
            do_it(dialog)

        self.window.show()
        QTimer.singleShot(0, look)
        output = ask()
        self.assertTrue(seen)
        self.assertFalse(seen[0].isVisible())
        return output


def _press(text):
    return lambda d: next(b for b in d.findChildren(controls.Button) if b.text() == text).click()


class Dialogs(_Base):
    def test_ask(self):
        ask = lambda **k: dialogs.ask(self.window, "Binder", "Delete it?", "For good.", "Delete", **k)
        self.assertTrue(self.answer(_press("Delete"), ask))
        self.assertFalse(self.answer(_press("Cancel"), ask))
        self.assertFalse(self.answer(lambda d: QTest.keyClick(d, Qt.Key.Key_Escape), ask))
        self.assertTrue(self.answer(lambda d: QTest.keyClick(d, Qt.Key.Key_Return), ask))
        self.assertFalse(self.answer(lambda d: QTest.keyClick(d, Qt.Key.Key_Return), lambda: ask(danger=True)))

    def test_it_covers_its_window_and_fits(self):
        def look(d):
            self.assertEqual(d.size(), self.window.size())
            self.assertTrue(d.rect().contains(d.card.geometry()))
            for text in d.card.findChildren(QLabel):
                self.assertGreaterEqual(text.height(), text.heightForWidth(text.width()) if text.wordWrap() else text.sizeHint().height(), text.text())
            d.accept()

        long = "The folder C:\\Users\\someone\\AppData\\Roaming\\Alidade\\engines\\libreoffice can't be used. " * 3
        self.answer(look, lambda: dialogs.tell(self.window, "Engines", "Couldn't install it, and the reason is quite long to tell", long, bad=True))

    def test_without_a_window_in_view(self):
        self.window.hide()
        QTimer.singleShot(50, lambda: QApplication.activeModalWidget().accept())
        dialogs.tell(self.window, "Settings", "Couldn't save the settings")
        QTimer.singleShot(50, lambda: QApplication.activeModalWidget().accept())
        self.assertTrue(dialogs.ask(None, "Settings", "Go on?"))

    def test_pick(self):
        pick = lambda: dialogs.pick(self.window, "To a binder", "Which one?", ["One", "Two", "Three"])
        self.assertEqual(self.answer(_press("Choose"), pick), 0)
        self.assertEqual(self.answer(lambda d: (d.findChild(controls.List).setCurrentRow(2), d.accept()), pick), 2)
        self.assertEqual(self.answer(_press("Cancel"), pick), -1)

    def test_write(self):
        def check(text):
            return "" if text.isdigit() else "Write a number."

        def twice(d):
            field = d.findChild(QLineEdit)
            field.setText("x")
            _press("Save")(d)
            self.assertTrue(d.isVisible())
            self.assertIn("Write a number.", [w.text() for w in d.findChildren(QLabel)])
            field.setText("12")
            _press("Save")(d)

        write = lambda: dialogs.write(self.window, "Pages", "Which ones?", value="3", check=check)
        self.assertEqual(self.answer(twice, write), "12")
        self.assertIsNone(self.answer(_press("Cancel"), write))

    def test_tick(self):
        tick = lambda: dialogs.tick(self.window, "Settings", "What?", {"a": "One", "b": "Two"}, yes="Bring")
        self.assertEqual(self.answer(_press("Bring"), tick), ["a", "b"])

        def only_one(d):
            boxes = d.findChildren(dialogs.QCheckBox)
            for box in boxes:
                box.setChecked(False)
            self.assertFalse(next(b for b in d.findChildren(controls.Button) if b.text() == "Bring").isEnabled())
            boxes[1].setChecked(True)
            _press("Bring")(d)

        self.assertEqual(self.answer(only_one, tick), ["b"])
        self.assertEqual(self.answer(_press("Cancel"), tick), [])

    def test_color(self):
        color = lambda: dialogs.color(self.window, "Edit photo", "#cdb27a")
        self.assertEqual(self.answer(_press("Use"), color), "#cdb27a")
        self.assertIsNone(self.answer(_press("Cancel"), color))

        def write_it(d):
            code = d.findChild(QLineEdit)
            code.selectAll()
            QTest.keyClicks(code, "#12ab34")
            _press("Use")(d)

        self.assertEqual(self.answer(write_it, color), "#12ab34")

        def click_it(d):
            field = d.findChild(dialogs._Field)
            square, band = field._square(), field._band()
            QTest.mouseClick(field, Qt.MouseButton.LeftButton, pos=QPointF(band.x() + band.width() / 3, band.center().y()).toPoint())
            QTest.mouseClick(field, Qt.MouseButton.LeftButton, pos=square.topRight().toPoint())
            _press("Use")(d)

        got = QColor(self.answer(click_it, color))
        self.assertGreater(got.green(), 250)
        self.assertLess(got.red() + got.blue(), 12)


class DialogsMoving(Dialogs):
    moving = True

    def test_a_second_answer_does_not_count(self):
        def both(d):
            _press("Delete")(d)
            d.reject()

        self.assertTrue(self.answer(both, lambda: dialogs.ask(self.window, "Binder", "Delete it?", yes="Delete")))


class Movements(_Base):
    moving = True

    def test_swap(self):
        text = QLabel("before")
        self.box.addWidget(text)
        self.window.show()
        with motion.swap(self.window, (20, 0)):
            text.setText("after")
            with motion.swap(text):
                pass
        veils = self.window.findChildren(motion._Swap)
        self.assertEqual(len(veils), 1)
        self.assertTrue(veils[0].testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        with motion.swap(self.window):
            text.setText("later")
        self.wait(lambda: not self.window.findChildren(motion._Swap))
        self.assertEqual(text.text(), "later")

    def test_swap_ends_even_if_it_fails_or_changes_size(self):
        self.window.show()
        with self.assertRaises(ZeroDivisionError), motion.swap(self.window):
            1 / 0
        self.assertFalse(motion._swapping)
        with motion.swap(self.window):
            pass
        self.window.resize(500, 400)
        self.wait(lambda: not self.window.findChildren(motion._Swap))

    def test_button(self):
        button, still = controls.Button("Merge"), controls.QPushButton("Merge")
        for b in (button, still):
            b.setCheckable(True)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.box.addWidget(b)
        self.window.show()
        QTest.qWait(30)
        off = button.grab().toImage()
        self.assertEqual(off, still.grab().toImage())
        for b in (button, still):
            b.setChecked(True)
        button.repaint()
        self.assertTrue(button._change.moving)
        middle = []
        self.wait(lambda: middle.append(button.grab().toImage().pixelColor(8, 12).name()) or not button._change.moving)
        self.assertGreater(len(set(middle)), 2)
        QTest.qWait(30)
        self.assertEqual(button.grab().toImage(), still.grab().toImage())
        self.assertIsNone(button._before)

    def test_progress(self):
        bar = controls.Progress()
        self.box.addWidget(bar)
        self.window.show()
        bar.setRange(0, 0)
        self.assertTrue(bar._light.moving)
        bar.setRange(0, 100)
        self.assertFalse(bar._light.moving)
        bar.setValue(40)
        self.assertEqual(bar.value(), 40)
        self.assertLess(bar._shown, 0.4)
        self.wait(lambda: abs(bar._shown - 0.4) < 1e-6)
        bar.setValue(0)
        self.assertEqual(bar._shown, 0)
        bar.setRange(0, 0)
        bar.hide()
        self.assertFalse(bar._light.moving)

    def _turn(self, area, notches):
        spot = QPointF(20, 20)
        area.wheelEvent(QWheelEvent(spot, spot, QPoint(), QPoint(0, 120 * notches), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                    Qt.ScrollPhase.NoScrollPhase, False))

    def test_scrolling(self):
        area = controls.Scroll()
        inside = QWidget()
        inside.setFixedSize(200, 5000)
        area.setWidget(inside)
        self.assertIsInstance(area, QScrollArea)
        self.box.addWidget(area)
        self.window.show()
        QTest.qWait(20)
        bar = area.verticalScrollBar()
        self._turn(area, -1)
        self.assertEqual(bar.value(), 0)
        glide = bar._glide
        one = glide.target
        self.assertGreater(one, 40)
        self._turn(area, -1)
        self.assertEqual(glide.target, 2 * one)
        self.wait(lambda: not glide.moving)
        self.assertEqual(bar.value(), 2 * one)
        self._turn(area, -1)
        QTest.qWait(40)
        bar.setValue(3000)
        self.wait(lambda: not glide.moving)
        self.assertEqual(bar.value(), 3000)
        motion.scroll_to(bar, 99_999)
        self.wait(lambda: not glide.moving)
        self.assertEqual(bar.value(), bar.maximum())

    def test_card_fades_and_then_closes(self):
        card = Card("Test", "Test", Config())
        gone = []
        card.destroyed.connect(lambda: gone.append(True))
        card.appear()
        card.close()
        self.assertTrue(card.isVisible() and card.fading)
        card.close()
        self.wait(lambda: gone)

    def test_a_card_cannot_stop_the_app_from_quitting(self):
        card = Card("Test", "Test", Config())
        card.appear()
        self.moving = False
        self.assertTrue(card.close())

    def test_notice(self):
        notice, chosen = Notice("Done", "Three files.", Config(), 80), []
        notice.chosen.connect(lambda: chosen.append(True))
        gone = []
        notice.destroyed.connect(lambda: gone.append(True))
        notice.appear()
        self.wait(lambda: gone)
        self.assertFalse(chosen)
        notice = Notice("Done", "Three files.", Config(), 5000)
        notice.chosen.connect(lambda: chosen.append(True))
        notice.appear()
        QTest.mouseClick(notice, Qt.MouseButton.LeftButton, pos=QPoint(100, 80))
        self.assertTrue(chosen)

    def test_the_wheel_goes_away_softly_and_can_come_back_halfway(self):
        import tempfile
        from pathlib import Path

        from alidade.ui.wheel import WheelWindow

        with tempfile.TemporaryDirectory() as folder:
            photo = Path(folder) / "photo.jpg"
            photo.write_bytes(b"x")
            wheel, unused = WheelWindow(Config()), []
            self.addCleanup(wheel.deleteLater)
            wheel.unused.connect(unused.append)
            wheel.open_item([photo], QPoint(300, 300))
            wheel.close_it()
            self.assertEqual((wheel.state, wheel.isVisible(), wheel._fading), ("hidden", True, True))
            with unittest.mock.patch.object(wheel, "mousePressEvent") as pressed, unittest.mock.patch.object(wheel, "keyPressEvent") as typed:
                QTest.mouseClick(wheel, Qt.MouseButton.LeftButton, pos=wheel.rect().center())
                QTest.keyClick(wheel, Qt.Key.Key_A)
            pressed.assert_not_called()
            typed.assert_not_called()
            wheel.close_it()
            self.assertEqual(len(unused), 1)
            self.assertTrue(wheel.open_item([photo], QPoint(300, 300)))
            self.assertEqual((wheel.windowOpacity(), wheel.updatesEnabled(), wheel._fading), (1.0, True, False))
            QTest.qWait(200)
            self.assertTrue(wheel.isVisible())
            wheel.close_it()
            self.wait(lambda: not wheel.isVisible())
            self.assertEqual((wheel.windowOpacity(), wheel.updatesEnabled()), (1.0, True))
            wheel.probe(QPoint(300, 300))
            wheel.close_it()
            self.assertFalse(wheel.isVisible())

    def test_the_shelf_comes_back_halfway(self):
        from alidade.ui.shelf import Shelf

        with unittest.mock.patch("alidade.ui.shelf.store.save"), unittest.mock.patch("alidade.ui.shelf.store.load", return_value={"paths": [], "at": None, "open": False}):
            shelf = Shelf(Config())
            self.addCleanup(shelf.deleteLater)
            for _ in range(2):
                shelf.appear()
                shelf.close()
                self.assertTrue(shelf.fading)
                shelf.appear()
                QTest.qWait(400)
                self.assertTrue(shelf.isVisible())
                self.assertEqual(shelf.windowOpacity(), 1.0)
                shelf.close()
                self.wait(lambda: not shelf.isVisible())

    def test_signs_are_drawn_the_same_on_both_sides(self):
        from alidade.ui.controls import Field, Sign

        for name in ("cross", "up", "down"):
            button = Sign(name, "Close")
            self.addCleanup(button.deleteLater)
            for width, height in ((32, 30), (30, 27), (28, 31)):
                button.setFixedSize(width, height)
                picture = button.grab().toImage()
                middle, seen = width // 2, 0
                for y in range(height):
                    for x in range(1, 9):
                        left, right = picture.pixelColor(middle - x, y), picture.pixelColor(middle + x - 1, y)
                        self.assertLessEqual(abs(left.lightness() - right.lightness()), 20, (name, x, y))
                        seen += left != picture.pixelColor(0, 0)
                self.assertGreater(seen, 8, name)
            self.assertEqual((button.text(), button.accessibleName()), ("", "Close"))
        field = Field()
        self.addCleanup(field.deleteLater)
        self.assertEqual(field._color, themes.current().soft)
        with unittest.mock.patch.object(themes, "_current", themes.THEMES["wine"]):
            field.setStyleSheet("color: red")
            self.assertEqual(field._color, themes.THEMES["wine"].soft)

    def test_enabled(self):
        self.assertTrue(motion.windows_animates() in (True, False))
        unittest.mock.patch.stopall()
        self.assertFalse(motion.enabled())


class WindowMoving(unittest.TestCase):
    def setUp(self):
        from alidade.ui.main_window import MainWindow

        self.app = QApplication.instance() or QApplication([])
        patch = unittest.mock.patch.object(motion, "enabled", lambda: True)
        patch.start()
        self.addCleanup(patch.stop)
        self.v = MainWindow(Config(), unittest.mock.Mock(hotkey_taken=False))
        self.v.save_config = lambda: True
        self.v.show()
        self.addCleanup(self.v.deleteLater)

    def test_in_a_hurry(self):
        for _ in range(2):
            for name in ("Settings", "Engines", "Help", "History", "Recipes", "Themes", "Convert", "Binder", "General"):
                self.v.go_to(name)
                QTest.qWait(15)
        self.v.page("Themes")._app(theme="glass")
        self.v.go_to("Convert")
        drawer = self.v.convert_page.drawer
        drawer.open_item()
        self.assertTrue(drawer.isVisible())
        drawer.save()
        self.assertFalse(drawer.isVisible())
        until = time.monotonic() + 5
        while self.v.findChildren(motion._Swap) and time.monotonic() < until:
            QTest.qWait(10)
        self.assertFalse(self.v.findChildren(motion._Swap))
        self.assertIs(self.v.stack.currentWidget(), self.v.convert_page)


if __name__ == "__main__":
    unittest.main()
