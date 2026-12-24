import json
import os
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
from PIL import Image
from PySide6.QtWidgets import QApplication

from alidade import binder as engine
from alidade.actions import actions_for
from alidade.config import Config
from alidade.processes import Cancelled, ConversionError


def pdf(path: Path, pages: int = 1, size: tuple[int, int] = (612, 792), rotation: int = 0) -> Path:
    with pymupdf.open() as d:
        for n in range(pages):
            page = d.new_page(width=size[0], height=size[1])
            page.insert_text((90, 200), f"{path.stem} {n + 1}", fontsize=30)
            page.set_rotation(rotation)
        d.save(path)
    return path


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / "project"
        self.dir.mkdir()
        patch = unittest.mock.patch.object(engine, "FOLDER", Path(tmp.name) / "binders")
        patch.start()
        self.addCleanup(patch.stop)
        self.out = Path(tmp.name) / "out.pdf"
        self.a, self.b = pdf(self.dir / "Sheet 2.pdf", 3), pdf(self.dir / "Sheet 10.pdf")
        self.photo = self.dir / "site.jpg"
        Image.effect_noise((900, 600), 60).convert("RGB").save(self.photo)
        self.big = pdf(self.dir / "floor plan.pdf", 2, (1684, 1191), 90)


class Making(Base):
    def binder(self, *paths) -> engine.Binder:
        b = engine.new_one("Final report")
        b.language, b.paper = "en", "letter"
        engine.add(b, list(paths))
        return b

    def make(self, b) -> list[str]:
        engine.Making(b, Config()).run_it(self.out)
        with pymupdf.open(self.out) as d:
            return [" ".join(p.get_text().split()) for p in d]

    def test_cover_contents_sections_and_numbers(self):
        b = self.binder(self.a, self.b, self.photo, self.big)
        b.by, b.subtitle, b.date = "Ana Núñez y 山田", "Phase 4", "May 1"
        self.assertEqual([g.name for g in b.groups], ["Documents", "Photos", "Drawings"])
        text = self.make(b)
        self.assertEqual(len(text), 2 + 1 + 4 + 1 + 1 + 1 + 2)
        for word in ("Final report", "Phase 4", "PREPARED BY", "Ana Núñez y 山田", "May 1"):
            self.assertIn(word, text[0])
        self.assertNotIn("/ 12", text[0])
        for n, page in enumerate(text[1:], 2):
            self.assertIn(f"{n} / 12", page)
        with pymupdf.open(self.out) as d:
            self.assertEqual([e[1:] for e in d.get_toc()], [["Final report", 1], ["Contents", 2], ["Documents", 3], ["Sheet 2", 4], ["Sheet 10", 7],
                                                           ["Photos", 8], ["site", 9], ["Drawings", 10], ["floor plan", 11]])
            links = [k["page"] for k in d[1].get_links()]
            self.assertEqual(links, [2, 3, 6, 7, 8, 9, 10])
            self.assertEqual((d[10].rotation, round(d[10].rect.width)), (0, 1191))
            self.assertEqual((d[8].rect.width, d[8].rect.height), (792, 612))
            self.assertGreater(len(d[8].get_images(full=True)), 0)

    def test_only_the_files(self):
        b = self.binder(self.a)
        b.cover = b.contents = b.dividers = b.numbers = False
        b.items[0].pages = "3, 1"
        self.assertEqual(self.make(b), ["Sheet 2 3", "Sheet 2 1"])
        b.items[0].pages = "7"
        with self.assertRaisesRegex(ConversionError, "Sheet 2.pdf has 3 pages"):
            self.make(b)

    def test_which_pages(self):
        for text, output in (("", [0, 1, 2, 3, 4]), ("2", [1]), ("1 - 3, 5", [0, 1, 2, 4]), ("4-", [3, 4]), ("-2", [0, 1]), ("4-99", [3, 4])):
            self.assertEqual(engine.which_pages(text, 5), output, text)
        for bad in ("0", "3-1", "x", "-", "9", "1..3"):
            with self.assertRaises(ValueError, msg=bad):
                engine.which_pages(bad, 5)

    def test_long_contents_take_several_pages(self):
        b = self.binder(self.b)
        for g in range(5):
            b.groups.append(engine.Group(f"Part {g}", [engine.Item(str(self.b), f"A very long name for a file, so long that it can't fit in one line of any contents page {n}" * 2) for n in range(25)]))
        b.dividers = b.numbers = False
        text = self.make(b)
        with pymupdf.open(self.out) as d:
            toc = {e[1]: e[2] for e in d.get_toc()}
            pages = toc["Documents"] - 2
            self.assertGreater(pages, 3)
            self.assertEqual(sum(len(d[n].get_links()) for n in range(1, 1 + pages)), 1 + 1 + 5 + 125)
        self.assertEqual(len(text), 1 + pages + 126)

    def test_nothing_is_delivered_with_a_file_missing(self):
        b = self.binder(self.a, self.b)
        bad = self.dir / "broken.pdf"
        bad.write_bytes(b"%PDF-1.7 broken")
        locked = self.dir / "locked.pdf"
        with pymupdf.open(self.a) as d:
            d.save(locked, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")
        engine.add(b, [bad])
        with self.assertRaisesRegex(ConversionError, "broken.pdf: it's damaged"):
            self.make(b)
        b.items[-1].path = str(locked)
        with self.assertRaisesRegex(ConversionError, "locked.pdf is password-protected"):
            self.make(b)
        b.items[-1].path = str(self.dir / "gone.pdf")
        with self.assertRaises(engine.Troubles) as e:
            self.make(b)
        self.assertIn("gone.pdf isn't there anymore", e.exception.which[0][1])
        self.assertFalse(self.out.exists())
        self.assertEqual(list(self.out.parent.glob(".alidade*")), [])
        with self.assertRaisesRegex(ConversionError, "Add some files"):
            self.make(engine.new_one())
        with self.assertRaisesRegex(ConversionError, "one of the files"):
            engine.Making(self.binder(self.a), Config()).run_it(self.a)

    def test_a_pdf_open_elsewhere_and_canceling(self):
        import win32file

        b = self.binder(self.a)
        self.make(b)
        taken = win32file.CreateFile(str(self.out), win32file.GENERIC_READ, 0, None, win32file.OPEN_EXISTING, 0, None)
        with self.assertRaisesRegex(ConversionError, "out.pdf is open in another program"):
            engine.Making(b, Config()).run_it(self.out)
        taken.Close()
        making = engine.Making(b, Config(), lambda _f, text: making.cancel() if "together" in text else None)
        with self.assertRaises(Cancelled):
            making.run_it(self.out)
        self.assertEqual(list(self.out.parent.glob(".alidade*")), [])

    def test_the_largest_size(self):
        photo = self.dir / "noise.jpg"
        Image.effect_noise((3000, 2400), 90).convert("RGB").save(photo, quality=97)
        b = self.binder(photo)
        b.limit = 1
        self.make(b)
        self.assertLessEqual(self.out.stat().st_size, 1_000_000)


class Changes(Base):
    def test_only_what_changed_is_noticed(self):
        b = engine.new_one("x")
        engine.add(b, [self.a, self.b])
        states = lambda: [engine.state_of(i) for i in b.items]
        self.assertEqual(states(), ["new", "new"])
        engine.Making(b, Config()).run_it(self.out)
        engine.save(b)
        b = engine.load_all()[0]
        self.assertEqual((states(), engine.outdated(b, states())), (["same", "same"], False))
        os.utime(self.a, (1, 1))
        self.assertEqual(states(), ["same", "same"])
        pdf(self.a, 4)
        self.b.unlink()
        self.assertEqual(states(), ["changed", "missing"])
        b.items[0].stamp = engine._stamp(self.a)
        b.groups[0].items.pop()
        self.assertTrue(engine.outdated(b, ["same"]))

    def test_folders_become_sections(self):
        (self.dir / "Calculations" / "old").mkdir(parents=True)
        pdf(self.dir / "Calculations" / "beam.pdf")
        pdf(self.dir / "Calculations" / "old" / "beam.pdf")
        (self.dir / "sound.mp3").write_bytes(b"x")
        (self.dir / "~$x.docx").write_bytes(b"x")
        b = engine.new_one()
        self.assertEqual(engine.add(b, [self.dir]), (6, []))
        self.assertEqual({g.name: [i.shown for i in g.items] for g in b.groups},
                         {"project": ["floor plan", "Sheet 2", "Sheet 10", "site"], "Calculations": ["beam"], "old": ["beam"]})
        self.assertEqual(engine.add(b, [self.dir, self.dir / "sound.mp3"]), (0, ["sound.mp3"]))

    def test_a_damaged_binder_does_not_hide_the_others(self):
        good = engine.new_one("Good")
        engine.add(good, [self.a])
        engine.save(good)
        for name, text in (("a", "{"), ("b", "[]"), ("c", '{"groups": 3}'), ("d", '{"title": 5, "paper": "x", "limit": "9", "groups": [{"items": [{}, 4]}]}')):
            (engine.FOLDER / name).mkdir()
            (engine.FOLDER / name / "binder.json").write_text(text)
        found = {b.id: b for b in engine.load_all()}
        self.assertEqual((found[good.id].title, found[good.id].items[0].path), ("Good", str(self.a)))
        self.assertEqual((found["d"].title, found["d"].paper, found["d"].limit), ("New binder", "a4", 0))
        engine.delete(good)
        self.assertNotIn(good.id, [b.id for b in engine.load_all()])
        self.assertTrue(self.a.exists())

    def test_every_language_has_every_word(self):
        for code, words in engine.WORDS.items():
            self.assertEqual(set(words), set(engine.WORDS["en"]), code)
            self.assertEqual(len(words["months"].split()), 12, code)
            self.assertRegex(engine.written_date(engine.Binder(language=code)), r"\d{4}")

    def test_the_wheel_offers_it_when_it_makes_sense(self):
        has = lambda *names: any(a.id == "binder" for a in actions_for([Path(n) for n in names], Config(), set()))
        self.assertTrue(has("a.pdf") and has("a.docx", "b.png") and has("song.mp3", "a.pdf"))
        self.assertFalse(has("song.mp3") or has("a.zip"))


class ByItself(Base):
    def setUp(self):
        super().setUp()
        from alidade.ui.autobinder import AutoBinder

        self.app = QApplication.instance() or QApplication([])
        self.binder = engine.new_one("House")
        self.binder.auto = True
        engine.add(self.binder, [self.a, self.b])
        engine.Making(self.binder, Config()).run_it(self.out)
        engine.save(self.binder)
        self.open_ones = None
        self.auto = AutoBinder(Config(), lambda: self.open_ones)
        self.auto.QUIET = 0
        self.made, self.failed = [], []
        self.auto.made.connect(lambda b, path, changed: self.made.append((b, path, changed)))
        self.auto.failed.connect(lambda b, why: self.failed.append(why))

    def look(self):
        self.auto.look()
        end = time.monotonic() + 20
        while (self.auto._looking or self.auto.is_busy) and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertFalse(self.auto._looking or self.auto.is_busy)

    def test_saving_a_file_makes_it_again(self):
        self.look()
        self.assertEqual(self.made, [])
        before = self.out.stat().st_mtime_ns
        pdf(self.a, 5)
        self.auto.QUIET = 30
        self.look()
        self.assertEqual(self.made, [])
        self.auto.QUIET = 0
        self.look()
        [(done, path, changed)] = self.made
        self.assertEqual((path, changed), (self.out, ["Sheet 2.pdf"]))
        self.assertGreater(self.out.stat().st_mtime_ns, before)
        engine.take_in(self.binder, done)
        engine.save(self.binder)
        self.assertFalse(engine.outdated(self.binder, [engine.state_of(i) for i in self.binder.items]))
        self.look()
        self.assertEqual(len(self.made), 1)

    def test_when_it_does_not_have_to(self):
        os.utime(self.a, (5_000, 5_000))
        with unittest.mock.patch.object(engine, "state_of", wraps=engine.state_of) as looked:
            self.look()
            self.look()
        self.assertEqual((looked.call_count, self.made), (2, []))
        pdf(self.a, 5)
        self.b.unlink()
        self.look()
        self.assertEqual((self.made, self.failed), ([], []))
        self.binder.auto = False
        self.open_ones = [self.binder]
        self.auto.apply()
        self.assertFalse(self.auto._clock.isActive())

    def test_what_goes_wrong_is_said_once_and_tried_again(self):
        pdf(self.a, 5)
        with unittest.mock.patch.object(engine.Making, "run_it", side_effect=ConversionError("out.pdf is open in another program.")):
            self.look()
            self.look()
            self.auto._settled[self.binder.id] = self.auto._settled[self.binder.id][0], 0.0
            self.look()
        self.assertEqual(self.failed, ["out.pdf is open in another program."])
        self.auto._settled.clear()
        self.look()
        self.assertEqual(len(self.made), 1)

    def test_the_open_window_takes_it_in(self):
        from alidade.ui.main_window import MainWindow

        v = MainWindow(Config(), unittest.mock.Mock(hotkey_taken=False))
        v.save_config = lambda: True
        self.addCleanup(v.deleteLater)
        self.assertIsNone(v.built("Binder"))
        page = v.page_of("Binder")
        self.assertIs(v.built("Binder"), page)
        self.open_ones = page.binders
        page.switches["auto"].click()
        page.switches["auto"].click()
        self.assertTrue(engine.load_all()[0].auto)
        pdf(self.a, 5)
        self.look()
        done, _path, changed = self.made[0]
        page.add([self.photo])
        self.assertTrue(page.made_by_itself(done, changed))
        self.assertEqual([engine.state_of(i) for i in page.binder.items], ["same", "same", "new"])
        self.assertFalse(page.made_by_itself(engine.new_one("Another"), []))
        self.assertFalse(engine.duplicate(page.binder).auto)


class Page(Base):
    def setUp(self):
        super().setUp()
        from alidade.ui.main_window import MainWindow

        self.app = QApplication.instance() or QApplication([])
        self.resident = unittest.mock.Mock(hotkey_taken=False)
        self.v = MainWindow(Config(), self.resident)
        self.v.save_config = lambda: True
        self.addCleanup(self.v.deleteLater)
        self.v.show()
        self.v.go_to("Binder")
        self.p = self.v.page_of("Binder")

    def wait(self, ready, seconds=20):
        end = time.monotonic() + seconds
        while not ready() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(ready())

    def names(self):
        return {g.name: [i.shown for i in g.items] for g in self.p.binder.groups}

    def select(self, *things):
        self.p._paint_tree(list(things))

    def test_from_dropping_to_updating(self):
        p = self.p
        self.assertIsNone(p.binder)
        self.assertEqual(p.stack.currentIndex(), 0)
        p.add([self.a, self.b, self.photo, self.dir / "none.pdf"])
        self.assertEqual((p.binder.title, p.stack.currentIndex()), ("project", 1))
        p.fields["title"].setText("My house")
        p.fields["title"].textEdited.emit("My house")
        self.assertEqual(p.listing.item(0).text(), "My house")
        self.wait(lambda: "ready to become one PDF" in p.notice.text())
        with unittest.mock.patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(str(self.out.with_suffix("")), "")) as ask:
            p.make_button.click()
            self.assertEqual(Path(ask.call_args.args[2]), self.dir / "My house.pdf")
        self.assertEqual(p.make_button.text(), "Cancel")
        self.assertTrue(self.v.working())
        self.assertFalse(p.stop_it())
        self.wait(lambda: p.making is None)
        self.assertIn("Done: out.pdf", p.notice.text())
        self.assertEqual((self.v.config.history[0]["target_format"], p.make_button.text()), ("pdf", "Update PDF"))
        p._say("")
        self.wait(lambda: "Up to date" in p.notice.text())
        pdf(self.a, 5)
        p.check()
        self.wait(lambda: "1 file changed" in p.notice.text())
        p.make_button.click()
        self.wait(lambda: p.making is None)
        with pymupdf.open(self.out) as d:
            self.assertEqual(d.page_count, 2 + 2 + 5 + 1 + 1)
        self.assertEqual(engine.load_all()[0].title, "My house")

    def test_moving_undoing_and_removing(self):
        p = self.p
        p.add([self.a, self.b, self.photo])
        docs, photos = p.binder.groups
        p._move([docs.items[1]], photos, 0)
        self.assertEqual(self.names(), {"Documents": ["Sheet 2"], "Photos": ["Sheet 10", "site"]})
        p._undo()
        self.assertEqual(self.names(), {"Documents": ["Sheet 2", "Sheet 10"], "Photos": ["site"]})
        p._undo()
        self.assertEqual(self.names()["Documents"], ["Sheet 2"])
        docs, photos = p.binder.groups
        p._move([photos], None, 0)
        self.assertEqual(list(self.names()), ["Photos", "Documents"])
        self.select(p.binder.groups[0].items[1])
        for expected in ({"Photos": ["Sheet 10"], "Documents": ["site", "Sheet 2"]}, {"Photos": ["Sheet 10"], "Documents": ["Sheet 2", "site"]},
                         {"Photos": ["Sheet 10"], "Documents": ["Sheet 2", "site"]}):
            p.tools["down"].click()
            self.assertEqual(self.names(), expected)
        for expected in (["site", "Sheet 2"], ["Sheet 2"]):
            p.tools["up"].click()
            self.assertEqual(self.names()["Documents"], expected)
        p.tools["remove"].click()
        self.assertEqual(self.names(), {"Photos": ["Sheet 10"], "Documents": ["Sheet 2"]})
        self.assertTrue(self.photo.exists())
        self.select(p.binder.groups[0])
        p.tools["down"].click()
        self.assertEqual(list(self.names()), ["Documents", "Photos"])

    def test_renaming_and_pages(self):
        p = self.p
        p.add([self.a])
        row = p.tree.topLevelItem(0).child(0)
        row.setText(0, "  Sheet   one ")
        self.assertEqual((p.binder.items[0].title, row.text(0)), ("Sheet one", "Sheet one"))
        row.setText(0, "")
        self.assertEqual((p.binder.items[0].title, row.text(0)), ("", "Sheet 2"))
        p.tree.topLevelItem(0).setText(0, "")
        self.assertEqual(p.binder.groups[0].name, "Documents")
        self.select(p.binder.items[0])
        with unittest.mock.patch("alidade.ui.dialogs.write", return_value="2-3"):
            p.tools["pages"].click()
        self.assertEqual((p.binder.items[0].pages, p.tree.topLevelItem(0).child(0).text(2)), ("2-3", "2-3"))

    def test_a_lost_file_is_found_with_its_neighbors(self):
        p = self.p
        p.add([self.a, self.b])
        moved = self.dir.with_name("moved")
        self.dir.rename(moved)
        p.check()
        self.wait(lambda: "2 files are not where they were" in p.notice.text())
        self.select(p.binder.items[0])
        self.assertTrue(p.tools["find"].isEnabled())
        with unittest.mock.patch("alidade.ui.binder_page.choose_files", return_value=[str(moved / self.a.name)]):
            p.tools["find"].click()
        self.assertEqual([Path(i.path).parent for i in p.binder.items], [moved, moved])

    def test_what_fails_is_told_and_marked(self):
        p = self.p
        (self.dir / "bad.jpg").write_bytes(b"nothing")
        p.add([self.a, self.dir / "bad.jpg"])
        p.make(self.out)
        self.wait(lambda: p.making is None, 60)
        self.assertIn("bad.jpg", p.notice.text())
        self.assertFalse(self.out.exists())
        self.assertEqual(p.tree.topLevelItem(1).child(0).text(3), "Problem")
        self.assertEqual((p.without.isHidden(), p.without.text()), (False, "Make it without it"))
        p.without.click()
        self.wait(lambda: p.making is None, 60)
        self.assertIn("Without bad.jpg", p.notice.text())
        with pymupdf.open(self.out) as d:
            self.assertNotIn("bad", "".join(page.get_text() for page in d))
        self.assertEqual((len(p.binder.items), p.without.isHidden()), (2, True))

    def test_a_second_binder_and_the_wheel(self):
        p = self.p
        p.add([self.a])
        p.fields["by"].setText("Ana")
        p.fields["by"].textEdited.emit("Ana")
        first = p.binder
        with unittest.mock.patch("alidade.ui.dialogs.pick", side_effect=lambda *a, **k: len(a[3]) - 1):
            p.receive([self.b])
        self.assertIsNot(p.binder, first)
        self.assertEqual((p.binder.by, [i.shown for i in p.binder.items], len(first.items)), ("Ana", ["Sheet 10"], 1))
        with unittest.mock.patch("alidade.ui.dialogs.pick", return_value=1):
            p.receive([self.b])
        self.assertEqual((p.binder, len(first.items)), (first, 2))
        p._save()
        with unittest.mock.patch("alidade.ui.dialogs.ask", return_value=True):
            p._delete_button.click()
        self.assertEqual(len(p.binders), 1)
        self.assertEqual(len(list(engine.FOLDER.glob("*/binder.json"))), 1)
        self.assertEqual(json.loads(next(engine.FOLDER.glob("*/binder.json")).read_text("utf-8"))["by"], "Ana")


if __name__ == "__main__":
    unittest.main()
