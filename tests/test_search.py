import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
from PIL import Image, ImageDraw, ImageFont
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from alidade import search as engine
from alidade.config import Config
from alidade.tools import reading


def pdf(path: Path, *pages: str) -> Path:
    with pymupdf.open() as d:
        for text in pages:
            page = d.new_page()
            if text:
                page.insert_text((60, 90), text, fontsize=13)
        d.save(path)
    return path


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / "files"
        self.dir.mkdir()
        for name, value in (("INDEX", Path(tmp.name) / "search.db"), ("CHOICES", Path(tmp.name) / "search.json")):
            patch = unittest.mock.patch.object(engine, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        engine.choose([str(self.dir)], False)

    def index(self) -> list[dict]:
        said = []
        engine.Indexing(said.append).run_it()
        return said

    def ask(self, query: str, kind: str = "") -> list[engine.Found]:
        db = engine.open_index()
        try:
            return engine.search(db, query, kind)[0]
        finally:
            db.close()

    def names(self, query: str, kind: str = "") -> list[str]:
        return [f.path.name for f in self.ask(query, kind)]

    def totals(self) -> dict:
        db = engine.open_index()
        try:
            return engine.totals(db)
        finally:
            db.close()


class Reading(Base):
    def said(self, name: str) -> str:
        return " | ".join(f"{p.place}:{' '.join(p.text.split())}" for p in reading.read(self.dir / name))

    def test_office_files(self):
        from docx import Document
        from openpyxl import Workbook
        from pptx import Presentation

        d = Document()
        p = d.add_paragraph("Beam ")
        p.add_run("B-").bold = True
        p.add_run("12")
        t = d.add_table(1, 2)
        t.cell(0, 0).text, t.cell(0, 1).text = "left", "right"
        d.sections[0].header.paragraphs[0].text = "Running head"
        d.save(self.dir / "a.docx")
        self.assertEqual(self.said("a.docx"), ":Beam B-12 left right | :Running head")
        b = Workbook()
        b.active.title = "Loads"
        b.active.append(["Slab", 2.1 + 0.35, True])
        b.create_sheet("Façade").append(["=1+1", "depth"])
        b.save(self.dir / "a.xlsx")
        self.assertEqual(self.said("a.xlsx"), "Loads:Slab 2.45 1 | Façade:depth")
        s = Presentation()
        for text in ("First", "Second"):
            slide = s.slides.add_slide(s.slide_layouts[5])
            slide.shapes.title.text = text
        slide.notes_slide.notes_text_frame.text = "only for me"
        s.save(self.dir / "a.pptx")
        self.assertRegex(self.said("a.pptx"), r"^slide 1:.*First.* \| slide 2:.*Second")
        self.assertIn("only for me", self.said("a.pptx"))

    def test_others(self):
        import ezdxf

        for ext, content in (("odt", '<o xmlns:t="t"><t:h>Title</t:h><t:p>Hello <t:span>big</t:span><t:s/>world<t:tab/>end</t:p></o>'),
                             ("ods", '<o xmlns:t="t"><t:table-row><t:table-cell><t:p>one</t:p></t:table-cell><t:table-cell><t:p>two</t:p></t:table-cell></t:table-row></o>')):
            with zipfile.ZipFile(self.dir / f"a.{ext}", "w") as z:
                z.writestr("content.xml", content)
        self.assertEqual((self.said("a.odt"), self.said("a.ods")), (":Title Hello big world end", ":one two"))
        d = ezdxf.new("R2010")
        d.modelspace().add_text("CAFÉ A-A")
        d.modelspace().add_mtext(r"\A1;{\fArial|b0;Footing\P2.50 m} %%c12")
        d.modelspace().add_line((0, 0), (1, 1))
        d.saveas(self.dir / "a.dxf")
        self.assertEqual(self.said("a.dxf"), ":CAFÉ A-A Footing 2.50 m Ø12")
        (self.dir / "a.rtf").write_text(r"{\rtf1\ansi{\fonttbl{\f0 Arial;}}\f0 Slab \b solid\b0\par caf\'e9 \u241?}", "ascii")
        self.assertEqual(self.said("a.rtf"), ":Slab solid café ñ")
        (self.dir / "a.eml").write_bytes("Subject: =?utf-8?b?UsOpc3Vtw6k=?=\nFrom: ana@example.com\nContent-Type: text/html; charset=utf-8\n\n<style>x</style><p>On <b>Tuesday</b></p>".encode())
        self.assertEqual(self.said("a.eml"), ":Subject: Résumé From: ana@example.com On Tuesday")
        for name, data, expected in (("u8.txt", "naïve".encode(), "naïve"), ("ansi.txt", "naïve".encode("cp1252"), "naïve"), ("u16.txt", "naïve".encode("utf-16"), "naïve"),
                                     ("w.html", b"<head><script>no</script></head><p>one</p><p>two &amp; 3</p>", "one two & 3")):
            (self.dir / name).write_bytes(data)
            self.assertEqual(self.said(name), f":{expected}")

    def test_mathcad(self):
        import io

        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as z:
            z.writestr("Xaml/Document.xaml", '<Section xmlns="x"><Paragraph><Run>Façade </Run><Run>wall</Run></Paragraph></Section>')
        with zipfile.ZipFile(self.dir / "a.mcdx", "w") as z:
            z.writestr("mathcad/worksheet.xml", '<w xmlns="a" xmlns:ml="b"><region><ml:define><ml:id>B</ml:id><ml:real>2.5</ml:real></ml:define></region></w>')
            z.writestr("mathcad/xaml/FlowDocument0.XamlPackage", inner.getvalue())
        self.assertEqual(self.said("a.mcdx"), ":B 2.5 Façade wall")

    def test_long_texts_are_cut_between_words(self):
        words = " ".join(f"word{n}" for n in range(5000))
        (self.dir / "a.txt").write_text(words)
        pages = list(reading.read(self.dir / "a.txt"))
        self.assertGreater(len(pages), 5)
        self.assertEqual(" ".join(p.text for p in pages), words)


class Searching(Base):
    def setUp(self):
        super().setUp()
        pdf(self.dir / "Report.pdf", "Contents", "The footing strip is 2.5 m wide", "The footings carry rebar", "Concrete of 280 kg/cm²")
        (self.dir / "minute.txt").write_text("Change the Footing Z-3 to 2.5m for the load", "utf-8")
        (self.dir / "other.txt").write_text("footing of 2.51 m; part A36; cafe", "utf-8")
        (self.dir / "footing.zip").write_bytes(b"x")
        self.index()

    def test_words_numbers_and_phrases(self):
        self.assertEqual(set(self.names("footing 2.5 m")), {"Report.pdf", "minute.txt"})
        self.assertEqual(set(self.names("FÓOTING")), {"Report.pdf", "minute.txt", "other.txt", "footing.zip"})
        self.assertEqual(self.names("footing")[0], "footing.zip")
        for query, expected in (("2.5m", {"Report.pdf", "minute.txt"}), ("2,5 m", {"Report.pdf", "minute.txt"}), ("a36", {"other.txt"}), ("A 36", {"other.txt"}), ("café", {"other.txt"}),
                                ("280 kg/cm2", {"Report.pdf"}), ('"footing strip"', {"Report.pdf"}), ('"strip footing"', set()), ("“footing strip”", {"Report.pdf"}),
                                ("nothing", set()), ("", set()), ("...", set()), ('"', set()), ("AND OR NOT", set()), ("footing*", {"Report.pdf", "minute.txt", "other.txt", "footing.zip"}),
                                ("text:footing", set()), ("foo", {"Report.pdf", "minute.txt", "other.txt", "footing.zip"})):
            self.assertEqual(set(self.names(query)), expected, query)

    def test_where_it_says_it(self):
        found = self.ask("footing")
        report = next(f for f in found if f.path.name == "Report.pdf")
        self.assertEqual((report.place, report.number, [r % engine._ROOM for r in report.rows]), ("page 3", 3, [2, 3]))
        self.assertEqual(report.snippet, "The \x02footings\x03 carry rebar")
        spread = self.ask("strip concrete")
        self.assertEqual((spread[0].path.name, [r % engine._ROOM for r in spread[0].rows]), ("Report.pdf", [2, 4]))
        self.assertEqual(self.names("report rebar"), ["Report.pdf"])
        db = engine.open_index()
        self.addCleanup(db.close)
        self.assertEqual(engine.page_text(db, "footing", report.rows[1]), ("The \x02footings\x03 carry rebar", 3, "page 3"))

    def test_by_kind(self):
        self.assertEqual(self.names("footing 2.5", "PDF"), ["Report.pdf"])
        self.assertEqual(self.names("footing 2.5", "Documents"), ["minute.txt"])
        self.assertEqual(self.names("footing", "Photos"), [])

    def test_what_is_highlighted(self):
        said = [(n, 0, n + 1, 1, w) for n, w in enumerate("The footing of 2.5 m and 2.51 m, footings, at 2.5m m".split())]
        self.assertEqual([b[0] for b in engine.spots(said, "Fóoting 2.5")], [1, 8, 3, 10])
        self.assertEqual([b[0] for b in engine.spots(said, '"2.5 m"')], [3, 4, 10])


class KeepingUp(Base):
    def test_only_what_changed_is_read(self):
        a, b = pdf(self.dir / "a.pdf", "alpha"), pdf(self.dir / "b.pdf", "beta")
        self.index()
        read = []
        real = reading.read
        with unittest.mock.patch.object(reading, "read", side_effect=lambda p: read.append(p.name) or real(p)):
            self.index()
            self.assertEqual(read, [])
            pdf(a, "gamma and more")
            b.rename(self.dir / "c.pdf")
            self.index()
            self.assertEqual(sorted(read), ["a.pdf", "c.pdf"])
        self.assertEqual((self.names("alpha"), self.names("gamma"), self.names("beta")), ([], ["a.pdf"], ["c.pdf"]))
        self.assertEqual(self.totals()["files"], 2)
        engine.choose([], False)
        self.index()
        self.assertEqual((self.names("gamma"), self.totals()["files"]), ([], 0))

    def test_an_unplugged_drive_is_remembered(self):
        pdf(self.dir / "a.pdf", "alpha")
        self.index()
        away = self.dir.with_name("away")
        self.dir.rename(away)
        self.index()
        self.assertEqual(self.names("alpha"), ["a.pdf"])
        away.rename(self.dir)

    def test_what_is_left_out(self):
        for folder in ("node_modules", ".git", "good"):
            (self.dir / folder).mkdir()
            (self.dir / folder / "x.txt").write_text("alpha")
        (self.dir / "~$x.docx").write_bytes(b"alpha")
        (self.dir / "bad.pdf").write_bytes(b"%PDF nothing alpha")
        with pymupdf.open(pdf(self.dir / "plain.pdf", "secret")) as d:
            d.save(self.dir / "locked.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")
        (self.dir / "bad.docx").write_bytes(b"PK")
        self.index()
        self.assertEqual([f.path for f in self.ask("alpha")], [self.dir / "good" / "x.txt"])
        self.assertEqual((self.names("secret"), self.names("locked")), (["plain.pdf"], ["locked.pdf"]))
        self.assertEqual((self.totals()["files"], self.totals()["bad"]), (5, 3))
        with unittest.mock.patch.object(engine, "in_the_cloud", return_value=True):
            (self.dir / "cloud.txt").write_text("alpha")
            self.index()
        self.assertEqual((len(self.ask("alpha")), self.totals()["online"]), (1, 1))

    def test_stopping_and_going_on(self):
        for n in range(6):
            (self.dir / f"{n}.txt").write_text(f"alpha {n}")
        work = engine.Indexing(lambda _s: None)
        real = reading.read

        def read(path):
            if path.name == "3.txt":
                work.stop.set()
            return real(path)

        with unittest.mock.patch.object(reading, "read", side_effect=read):
            work.run_it()
        t = self.totals()
        self.assertGreater(t["waiting"], 0)
        self.assertEqual(t["checked"], 0)
        self.index()
        self.assertEqual((len(self.names("alpha")), self.totals()["waiting"]), (6, 0))

    def test_a_file_that_brings_it_down_twice_is_left_alone(self):
        (self.dir / "killer.txt").write_text("alpha")
        for _ in range(2):
            with unittest.mock.patch.object(reading, "read", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                self.index()
        self.index()
        self.assertEqual((self.names("alpha"), self.names("killer"), self.totals()["bad"]), ([], ["killer.txt"], 1))

    def test_a_damaged_index_is_made_again(self):
        (self.dir / "a.txt").write_text("alpha")
        engine.INDEX.write_bytes(b"this is not a database at all" * 50)
        self.index()
        self.assertEqual(self.names("alpha"), ["a.txt"])
        engine.forget()
        self.assertEqual(engine.weight(), 0)
        for text in ("", "[]", '{"folders": 4}'):
            engine.CHOICES.write_text(text)
            self.assertEqual(engine.choices(), {"folders": [], "photos": True})

    def test_photos_and_scans(self):
        image = Image.new("RGB", (1500, 700), "white")
        ImageDraw.Draw(image).text((90, 200), "RETAINING WALL SECTION\nconcrete footing", font=ImageFont.truetype("arial.ttf", 80), fill="black")
        image.save(self.dir / "board.png", compress_level=0)
        image.save(self.dir / "scan.jpg")
        with pymupdf.open() as d:
            d.new_page().insert_text((60, 90), "This page has several words of its own", fontsize=12)
            d.new_page().insert_image((40, 40, 550, 300), filename=str(self.dir / "scan.jpg"))
            d.save(self.dir / "mixed.pdf")
        (self.dir / "scan.jpg").unlink()
        (self.dir / "broken.jpg").write_bytes(b"x" * 30_000)
        self.index()
        self.assertEqual((self.names("retaining"), self.totals()["pictures"]), ([], 3))
        engine.choose([str(self.dir)], True)
        self.index()
        if self.names("retaining") == []:
            self.skipTest("Windows has no OCR here")
        self.assertEqual(set(self.names("retaining wall")), {"board.png", "mixed.pdf"})
        self.assertEqual(next(f.place for f in self.ask("footing") if f.path.suffix == ".pdf"), "page 2")
        self.assertEqual(self.totals()["pictures"], 0)


class Page(Base):
    def setUp(self):
        super().setUp()
        from alidade.ui.main_window import MainWindow

        self.app = QApplication.instance() or QApplication([])
        pdf(self.dir / "Report.pdf", "First page", "The footing is wide", "Another footing here")
        (self.dir / "notes.txt").write_text("footing and column")
        self.resident = unittest.mock.Mock(hotkey_taken=False)
        self.v = MainWindow(Config(), self.resident)
        self.v.save_config = lambda: True
        self.addCleanup(self.v.deleteLater)

    def open(self):
        self.v.show()
        self.v.go_to("Search")
        self.p = self.v.page_of("Search")
        self.addCleanup(self.p.indexer.stop)
        return self.p

    def wait(self, ready, seconds=20):
        end = time.monotonic() + seconds
        while not ready() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(ready())

    def test_searching_and_using_what_is_found(self):
        self.index()
        p = self.open()
        self.wait(lambda: "2 files" in p.state.text())
        self.assertFalse(p.indexer.running)
        self.assertFalse(p.right.isVisible())
        QTest.keyClicks(p.field, "footing")
        self.wait(lambda: p.results.count() == 2)
        self.assertIn("2 found", p.state.text())
        QTest.keyClick(p.field, Qt.Key.Key_Down)
        row = next(n for n in range(2) if p.results.item(n).data(0x100).path.suffix == ".pdf")
        p.results.setCurrentRow(row)
        self.wait(lambda: " of 2" in p.place.text())
        self.assertEqual((p.paper.currentIndex(), p.picture.pixmap().isNull()), (0, False))
        if p.previous.isEnabled():
            p.previous.click()
        self.wait(lambda: "Page 2   1 of 2" in p.place.text())
        p.next.click()
        self.wait(lambda: "Page 3   2 of 2" in p.place.text())
        self.assertFalse(p.next.isEnabled())
        p.results.setCurrentRow(1 - row)
        self.wait(lambda: "footing" in p.words.toPlainText())
        p.results.selectAll()
        both = {self.dir / "Report.pdf", self.dir / "notes.txt"}
        p.buttons["Wheel"].click()
        p.buttons["Shelf"].click()
        p.buttons["Binder"].click()
        self.assertEqual(set(self.resident.open_wheel.call_args.args[0]), both)
        self.assertEqual(set(self.resident.show_shelf().add.call_args.args[0]), both)
        self.assertEqual(set(self.resident.open_editor.call_args.args[1]), both)
        with unittest.mock.patch("alidade.ui.search_page.QDesktopServices.openUrl") as opened:
            p.buttons["Open"].click()
            self.assertEqual(opened.call_count, 2)
            (self.dir / "notes.txt").unlink()
            p.buttons["Open"].click()
            self.assertEqual(opened.call_count, 3)
        self.assertIn("isn't there anymore", p.state.text())
        p._choose_kind("Sheets")
        self.wait(lambda: "No file says that among sheets" in p.message.text())
        p.field.clear()
        p.search_now()
        self.assertFalse(p.right.isVisible())

    def test_the_first_time_and_deleting_it(self):
        engine.CHOICES.unlink()
        p = self.open()
        self.assertEqual((p.stack.currentIndex(), p.start_button.text(), p.indexer.running), (0, "Start", False))
        for check, _path in p.checks:
            check.setChecked(False)
        self.assertFalse(p.start_button.isEnabled())
        with unittest.mock.patch("alidade.ui.search_page.QFileDialog.getExistingDirectory", return_value=str(self.dir)):
            p._add_folder()
            p._add_folder()
        self.assertEqual([path for c, path in p.checks if c.isChecked()], [str(self.dir)])
        with unittest.mock.patch.object(p.indexer, "start") as start:
            p.start_button.click()
            start.assert_called_once()
        self.assertEqual((engine.choices()["folders"], p.stack.currentIndex()), ([str(self.dir)], 1))
        self.index()
        p.where_button.click()
        self.assertIn("Delete the index", p.delete_button.text())
        with unittest.mock.patch("alidade.ui.dialogs.ask", return_value=True):
            p.delete_button.click()
        self.assertEqual((engine.weight(), engine.choices()["folders"]), (0, []))
        self.assertTrue((self.dir / "Report.pdf").exists())

    def test_a_file_that_never_ends(self):
        home = self.dir.parent / "home"
        (home / "Alidade").mkdir(parents=True)
        (home / "Alidade/search.json").write_text(json.dumps({"folders": [str(self.dir)], "photos": False}))
        code = ("import time; from alidade import search; from alidade.tools import reading; real = reading.read; search._TOO_LONG = 1\n"
                "reading.read = lambda p: time.sleep(60) if p.name == 'notes.txt' else real(p)\nsearch.serve()")
        for expected in (9, 9, 0):
            p = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, env={**os.environ, "APPDATA": str(home)},
                                 cwd=Path(__file__).resolve().parent.parent)
            self.assertEqual(p.wait(30), expected)
            p.stdin.close()
        with unittest.mock.patch.object(engine, "INDEX", home / "Alidade/search.db"):
            self.assertEqual((self.names("footing"), self.totals()["bad"]), (["Report.pdf"], 1))

    def test_the_process_apart(self):
        home = self.dir.parent / "home"
        (home / "Alidade").mkdir(parents=True)
        with unittest.mock.patch.object(engine, "INDEX", home / "Alidade/search.db"), unittest.mock.patch.object(engine, "CHOICES", home / "Alidade/search.json"), \
                unittest.mock.patch.dict(os.environ, {"APPDATA": str(home)}), unittest.mock.patch.object(sys, "frozen", False, create=True):
            engine.choose([str(self.dir)], False)
            p = self.open()
            self.wait(lambda: p.indexer.running)
            self.assertEqual(p.again_button.text(), "Stop")
            self.wait(lambda: not p.indexer.running, 40)
            self.assertEqual(self.names("column"), ["notes.txt"])
            self.wait(lambda: "checked today" in p.state.text())
            p.update_index()
            process = p.indexer.process
            self.v.close()
            self.assertFalse(p.indexer.running)
            process.wait(10)


if __name__ == "__main__":
    unittest.main()
