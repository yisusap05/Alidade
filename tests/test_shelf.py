import os
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QEvent, QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QGuiApplication
from PySide6.QtWidgets import QApplication

from alidade import shelf as store
from alidade import web
from alidade.actions import actions_for
from alidade.config import Config
from alidade.processes import ConversionError
from alidade.ui.shelf import Shelf


class OnTheShelf(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        for name, value in (("FILE", self.dir / "shelf.json"), ("KEPT", self.dir / "kept")):
            patch = unittest.mock.patch.object(store, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.temporary = unittest.mock.patch("alidade.actions._is_temporary", side_effect=lambda p: "from-a-zip" in str(p) or store.is_ours(p))
        self.temporary.start()
        self.addCleanup(self.temporary.stop)
        self.photo, self.text = self.dir / "photo.jpg", self.dir / "notes.txt"
        Image.new("RGB", (800, 600), "red").save(self.photo)
        self.text.write_text("hello")
        self.s = self.new()

    def new(self) -> Shelf:
        s = Shelf(Config())
        self.addCleanup(s.deleteLater)
        return s

    def wait(self, ready, seconds=10):
        end = time.monotonic() + seconds
        while not ready() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(ready())

    def drop(self, data: QMimeData) -> bool:
        at, copy, left, none = QPointF(60, 60), Qt.DropAction.CopyAction, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
        enters = QDragEnterEvent(at.toPoint(), copy, data, left, none)
        enters.ignore()
        self.s.dragEnterEvent(enters)
        if enters.isAccepted():
            self.s.dropEvent(QDropEvent(at, copy, data, left, none, QEvent.Type.Drop))
        return enters.isAccepted()

    def test_gathering_and_using_them(self):
        s, used, counts = self.s, [], []
        s.open_wheel.connect(used.append)
        s.count_changes.connect(counts.append)
        s.appear()
        self.assertFalse(s.buttons["Wheel"].isEnabled())
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(self.photo)), QUrl.fromLocalFile(str(self.dir))])
        self.assertTrue(self.drop(data))
        s.add([self.text, self.photo, self.dir / "none"])
        self.assertEqual(s.paths, [self.photo, self.dir, self.text])
        self.assertEqual(counts[-1], 3)
        s.buttons["Wheel"].click()
        s.pile.item(2).setSelected(True)
        self.assertIn("1 of 3", s.state.text())
        s.buttons["Wheel"].click()
        self.assertEqual(used, [[self.photo, self.dir, self.text], [self.text]])
        s.take_out([self.text])
        self.photo.unlink()
        s.pile.clearSelection()
        s.buttons["Wheel"].click()
        self.assertEqual(used[-1], [self.dir])
        s.clear()
        self.assertTrue(self.text.exists() and self.dir.exists())
        self.assertFalse(s.buttons["Clear"].isEnabled())
        plain = QMimeData()
        plain.setText("just some words")
        self.assertFalse(self.drop(plain))

    def test_what_will_disappear_is_kept_and_then_deleted(self):
        passing = self.dir / "from-a-zip" / "plan.txt"
        passing.parent.mkdir()
        passing.write_text("x")
        self.s.add([passing])
        passing.unlink()
        mine = self.s.paths[0]
        self.assertEqual((mine.name, mine.read_text(), store.is_ours(mine)), ("plan.txt", "x", True))
        self.s.take_out([mine])
        self.assertEqual(list(store.KEPT.iterdir()), [])

    def test_from_a_website(self):
        def bring(remote, folder, _stop, _progress):
            if remote.name == "bad.png":
                raise ConversionError("Couldn't download: check your connection.")
            (folder / remote.name).write_bytes(b"x")
            return folder / remote.name

        with unittest.mock.patch.object(web, "bring", side_effect=bring):
            data = QMimeData()
            data.setHtml('<img src="https://example.com/cat.png">')
            self.assertTrue(self.drop(data))
            self.assertIn("Fetching", self.s.state.text())
            self.wait(lambda: self.s.paths)
            self.assertEqual(self.s.paths[0].name, "cat.png")
            self.s._bring([web.Remote("bad.png", "https://example.com/bad.png")])
            self.wait(lambda: "check your connection" in self.s.state.text())
            self.s._bring([web.Remote("late.png", "https://example.com/late.png")])
            self.s.clear()
            self.wait(lambda: not self.s._bringing)
        self.assertEqual(self.s.paths, [])

    def test_it_is_remembered(self):
        self.s.add([self.photo, self.text])
        self.s.appear()
        self.s.at = [40, 50]
        self.s._remember()
        self.text.unlink()
        self.assertEqual(store.load(), {"paths": [self.photo], "open": True, "at": [40, 50]})
        self.assertEqual(self.new().paths, [self.photo])
        self.s.leaving = True
        self.s.close()
        self.assertTrue(store.load()["open"])
        self.s.leaving = False
        self.s.appear()
        self.s.close()
        self.assertFalse(store.load()["open"])
        for text in ("", "[]", '{"paths": 3}', '{"paths": [5, "x"], "at": ["a", 2], "open": 1}'):
            store.FILE.write_text(text)
            self.assertEqual(store.load(), {"paths": [], "open": False, "at": None}, text)

    def test_it_never_ends_up_off_the_screen(self):
        self.s.at = [90_000, -5_000]
        self.s.appear()
        self.assertTrue(QGuiApplication.primaryScreen().availableGeometry().intersects(self.s.geometry()))

    def test_notices_ignore_where_it_is(self):
        from alidade.ui.card import Card

        self.s.at = [300, 100]
        self.s.appear()
        notice = Card("x", "x", Config())
        self.addCleanup(notice.deleteLater)
        notice.adjustSize()
        self.assertGreater(notice._floor(), QGuiApplication.primaryScreen().availableGeometry().bottom() - 30)

    def test_the_wheel_offers_it_for_anything(self):
        for name in ("a.pdf", "b.mp3", "c.whatever"):
            self.assertIn("shelf", [a.id for a in actions_for([Path(name)], Config(), set())])


if __name__ == "__main__":
    unittest.main()
