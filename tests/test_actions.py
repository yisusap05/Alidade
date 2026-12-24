import importlib
import re
import tempfile
import threading
import unittest
from pathlib import Path

from alidade import actions
from alidade.actions import TOOLS, Work, actions_for, family, available_engines, pages_for, all_for
from alidade.config import Config
from alidade.tools.ai import UPSCALE
from alidade.converters import find_ffmpeg
from tests.samples import create


class Actions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.dir = Path(cls._tmp.name)
        cls.m = create(cls.dir, find_ffmpeg(Config()) is not None)
        cls.config = Config()

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def run_it(self, id_, paths, variant=None):
        action = next(a for a in actions_for(paths, self.config) if a.id == id_)
        return Work(action, action.variants[variant] if variant is not None else None, paths, self.config).run_it()

    def test_pages(self):
        for path in self.m.values():
            pages = pages_for([path], self.config)
            ids = [a.id for p in pages for a in p.actions]
            self.assertEqual(len(ids), len(set(ids)), path.name)
            self.assertTrue(all(p.actions for p in pages))
            self.assertEqual(set(ids), {a.id for a in all_for([path], self.config)})
            self.assertLessEqual(len(pages), 9)
        themes = {p.title: [a.id for a in p.actions] for p in pages_for([self.m["doc"]], self.config)}
        self.assertEqual(list(themes), ["Convert", "Pages", "Text", "Protect", "Share"])
        self.assertIn("pdf-searchable", themes["Text"])

    def test_unknown_file_and_folder_have_actions(self):
        odd = self.dir / "thing.qwerty"
        odd.write_text("x")
        for path in (odd, self.dir):
            self.assertIn("zip", [a.id for a in actions_for([path], self.config)])
        self.assertEqual(family(odd), "other")

    def test_several_formats_only_offer_what_they_share(self):
        ids = {a.id for a in actions_for([self.m["photo"], self.m["doc"]], self.config)}
        self.assertIn("docx", ids)
        self.assertNotIn("webp", ids)

    def test_pinned_go_first_and_offline_is_hidden(self):
        c = Config(wheel_pinned={"image": ["img-lithophane"]}, offline_engines=["ffmpeg"])
        self.assertEqual(pages_for([self.m["photo"]], c)[0].actions[0].id, "img-lithophane")
        self.assertNotIn("mp4", [a.id for a in actions_for([self.m["anim"]], c)])

    def test_wheel_to_your_taste(self):
        photo = [self.m["photo"]]
        c = Config(wheel_hidden={"image": ["png", "img-ascii"]})
        ids = [a.id for p in pages_for(photo, c) for a in p.actions]
        self.assertFalse({"png", "img-ascii"} & set(ids))
        c = Config(wheel_order={"image": ["zip", "no-longer-exists", "webp"]}, wheel_pinned={"image": ["img-ocr"]})
        pages = pages_for(photo, c)
        by_topic = {p.title: [a.id for a in p.actions] for p in pages}
        self.assertEqual((pages[0].title, by_topic["Favorites"]), ("Favorites", ["img-ocr"]))
        self.assertEqual((by_topic["Convert"][0], by_topic["Share"][0]), ("webp", "zip"))
        self.assertIn("img-ocr", by_topic["Text"])
        self.assertEqual({a.id for p in pages for a in p.actions}, {a.id for p in pages_for(photo, Config()) for a in p.actions})
        c = Config(wheel_uses={"image": {"avif": 5, "webp": 2}}, wheel_learns=True)
        self.assertEqual(pages_for(photo, c)[0].actions[0].id, "avif")
        all_ones = [a.id for p in pages_for(photo, Config()) for a in p.actions]
        self.assertTrue(pages_for(photo, Config(wheel_hidden={"image": all_ones})))

    def test_every_editor_exists(self):
        from alidade.ui.editors import _EDITORS

        source = Path(actions.__file__).read_text("utf-8")
        used = set(re.findall(r'editor="(\w+)"', source))
        self.assertEqual(used - {"binder", "shelf"}, set(_EDITORS))
        for name, class_name in _EDITORS.items():
            self.assertTrue(hasattr(importlib.import_module(f"alidade.ui.editors.{name}"), class_name), name)

    def test_every_topic_word_belongs_to_an_action(self):
        source = Path(actions.__file__).read_text("utf-8")
        ids = set(re.findall(r'Action\("([\w-]+)"', source))
        tails = {i.rpartition("-")[2] for i in ids} | {"uncover", "sha256", "zip"}
        self.assertEqual({w for words in actions._THEME_OF.values() for w in words} - tails, set())

    def test_preferences_in_the_window(self):
        import os
        import unittest.mock

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtWidgets import QApplication

        from alidade.ui.wheel import CENTER, WheelWindow, _point
        from alidade.ui.wheel_taste import WheelTaste

        app = QApplication.instance() or QApplication([])
        main_window = unittest.mock.Mock(config=Config())
        g = WheelTaste(main_window)
        g.refresh()
        g.listing.setCurrentRow(1)
        second_one = g.listing.item(1).data(Qt.ItemDataRole.UserRole)
        g._move_it(-1)
        g.listing.item(3).setCheckState(Qt.CheckState.Unchecked)
        taken_off = g.listing.item(3).data(Qt.ItemDataRole.UserRole)
        app.processEvents()
        self.assertFalse(g.sample.pixmap().isNull())
        main_window.config.wheel_size = "large"
        d = WheelWindow(main_window.config)
        d.open_item([self.m["photo"]], with_focus=False)
        self.assertEqual((d.page, d.action_list), (-1, ()))
        d.open_topic(0)
        self.assertEqual(d.action_list[0].id, second_one)
        self.assertNotIn(taken_off, [a.id for p in d.pages for a in p.actions])
        self.assertIn(taken_off, [a.id for a in d._all_ones])
        self.assertEqual(d.width(), 768)
        angle = sum(d._angles(0)) / 2
        point = _point(150, angle)
        d._point_at(QPointF((CENTER + point.x()) * 1.2, (CENTER + point.y()) * 1.2))
        self.assertEqual(d.highlight, 0)
        d.close_it()
        g._restore()
        self.assertEqual((main_window.config.wheel_order, main_window.config.wheel_hidden), ({}, {}))

    def test_never_overwrites_or_leaves_leftovers(self):
        before = self.m["photo"].read_bytes()
        names = [self.run_it("png", [self.m["photo"]]).outputs[0][1].name for _ in range(2)]
        self.assertEqual(names, ["photo.png", "photo (2).png"])
        self.assertEqual(self.m["photo"].read_bytes(), before)
        broken = self.dir / "broken.jpg"
        broken.write_bytes(b"I am not a photo")
        r = self.run_it("png", [broken])
        self.assertEqual(len(r.errors), 1)
        self.assertFalse((self.dir / "broken.png").exists())
        self.assertEqual(list(self.dir.glob(".alidade-*")), [])

    def test_several_pages_go_to_a_folder(self):
        output = self.run_it("jpg", [self.m["doc"]]).outputs[0][1]
        self.assertTrue(output.is_dir())
        self.assertEqual(len(list(output.iterdir())), 3)

    def test_one_failure_does_not_stop_the_rest(self):
        broken = self.dir / "broken2.jpg"
        broken.write_bytes(b"nothing")
        r = self.run_it("webp", [self.m["photo"], broken, self.m["photo"]], 1)
        self.assertEqual((len(r.outputs), len(r.errors)), (2, 1))

    def test_every_tool(self):
        ready_ones = available_engines(self.config) | {"ffmpeg"}
        entries = {"image": [self.m["photo"], self.m["logo"]], "pdf": [self.m["doc"]] * 2, "code": [self.m["code"]],
                    "font": [Path(r"C:\Windows\Fonts\arial.ttf")]}
        if "video" in self.m:
            entries |= {"video": [self.m["video"]], "audio": [self.m["voice"]] * 2}
        output = self.dir / "all"
        c = Config(output_folder=str(output))
        expected_without_result = {"vid-size", "img-qr", "img-ocr", "pdf-compress", "img-invoices", "pdf-invoices", "pdf-searchable"}
        for name, paths in entries.items():
            for action in TOOLS[name]:
                if action.editor:
                    continue
                if action.engine not in ready_ones or action.id == "img-upscale" and not UPSCALE.is_file():
                    continue
                for variant in (action.variants or (None,))[-1:]:
                    with self.subTest(action.id):
                        r = Work(action, variant, paths, c).run_it()
                        if action.id not in expected_without_result:
                            if action.id.endswith("-transcribe"):
                                self.assertTrue(r.errors and all("No speech" in e for _, e in r.errors), r.errors)
                                continue
                            self.assertEqual(r.errors, [])
                            self.assertTrue(r.outputs)

    @unittest.skipUnless(find_ffmpeg(Config()), "without FFmpeg")
    def test_cancel_leaves_nothing_behind(self):
        action = next(a for a in actions_for([self.m["video"]], self.config) if a.id == "vid-stabilize")
        before = set(self.dir.iterdir())
        work = Work(action, None, [self.m["video"]] * 4, self.config)
        threading.Timer(0.3, work.cancel).start()
        self.assertTrue(work.run_it().cancelled)
        self.assertEqual({p for p in set(self.dir.iterdir()) - before if p.name.startswith(".")}, set())


if __name__ == "__main__":
    unittest.main()
