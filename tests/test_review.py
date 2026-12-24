import io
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

from alidade.actions import Work, actions_for
from alidade.config import Config
from alidade.processes import ConversionError
from alidade.tools import review as engine

TEXT = "The footing carries the load of the column down to the soil below, as shown in the drawing. "


def picture(width: int, height: int) -> bytes:
    data = io.BytesIO()
    Image.effect_noise((width, height), 80).convert("RGB").save(data, "JPEG", quality=95)
    return data.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / "report.pdf"

    def page(self, d, text="", turn=0, size=(612, 792), number=True):
        p = d.new_page(width=size[0], height=size[1])
        if text:
            p.insert_textbox((72, 90, size[0] - 72, 400), f"{text} {TEXT * 3}", fontsize=12, rotate=turn)
        if number:
            p.insert_text((290, 775), f"Page {d.page_count} of 9", fontsize=9)
        return p

    def found(self) -> dict[str, engine.Finding]:
        return {f.key: f for f in engine.review(self.path).findings}

    def messy(self) -> None:
        with pymupdf.open() as d:
            self.page(d, "One")
            self.page(d)
            self.page(d, "Two", 90)
            self.page(d, "Three")
            self.page(d, "Three")
            self.page(d, "Four", 180).set_rotation(180)
            self.page(d, "Five", number=False).set_rotation(90)
            d.new_page()
            self.page(d, "See Error! Reference source not found. for more.")
            d.set_metadata({"author": "Ana Secret"})
            d.save(self.path)


class Finding(Base):
    def test_a_good_one(self):
        with pymupdf.open() as d:
            for text in ("One", "Two", "Three"):
                self.page(d, text)
            d.save(self.path)
        self.assertEqual(self.found(), {})

    def test_what_slipped_by(self):
        self.messy()
        f = self.found()
        self.assertEqual({k: v.pages for k, v in f.items()}, {"leftovers": [8], "blank": [1, 7], "repeated": [4], "sideways": [2, 6], "hidden": []})
        self.assertEqual(f["sideways"].turns, {2: 90, 6: 270})
        self.assertIn("“Error! Reference source not found.” on page 9", f["leftovers"].detail)
        self.assertIn("Pages 4-5 are the same", f["repeated"].detail)
        self.assertIn("Ana Secret", f["hidden"].detail)
        self.assertEqual([k for k, v in f.items() if v.on], ["blank", "sideways"])
        self.assertEqual([v.grave for v in f.values()], [True] * 4 + [False])

    def test_pictures_and_what_is_hidden(self):
        with pymupdf.open() as d:
            self.page(d, "One").insert_image((72, 420, 540, 700), stream=picture(260, 156))
            self.page(d, "Two").insert_image((72, 420, 540, 700), stream=picture(1600, 957))
            p = self.page(d, "", number=False, size=(1684, 1191))
            p.insert_image(p.rect, stream=picture(2400, 1697))
            d[1].add_text_annot((100, 100), "Not sure about this")
            d[0].insert_link({"kind": pymupdf.LINK_LAUNCH, "file": r"C:\mine\a.xlsx", "from": pymupdf.Rect(72, 72, 200, 100)})
            box = pymupdf.Widget()
            box.field_name, box.field_type, box.rect = "name", pymupdf.PDF_WIDGET_TYPE_TEXT, pymupdf.Rect(72, 410, 300, 418)
            d[1].add_widget(box)
            d.save(self.path)
        f = self.found()
        self.assertEqual({k: v.pages for k, v in f.items()}, {"boxes": [1], "blurry": [0], "unread": [2], "hidden": [1], "links": [0], "sizes": [2]})
        self.assertIn("Most are Letter. Page 3: 16.5 × 23.4 in", f["sizes"].detail)
        self.assertIn("Notes on page 2", f["hidden"].detail)

    def test_words(self):
        self.assertEqual(engine.listed([4]), "page 5")
        self.assertEqual(engine.listed([0, 1, 2, 6]), "pages 1-3 and 7")
        self.assertTrue(engine.listed(list(range(0, 40, 2))).endswith("11 and 14 more"))
        for text in ("#REF!", "#¡REF!", "¡Error! No se encuentra el origen de la referencia.", "Lorem ipsum dolor sit", "[Insert name here]", "########"):
            self.assertTrue(engine._LEFTOVERS.search(text), text)
        for text in ("The error of 3% is small", "#4 @ 12 in", "Section #5", "[1] Smith", "XXI century", "a << b and c >> d"):
            self.assertIsNone(engine._LEFTOVERS.search(text), text)


class Correcting(Base):
    def test_everything_at_once(self):
        self.messy()
        out = engine.correct(self.path, self.dir / "o.pdf", remove=(1, 4, 7), turns={2: 90, 6: 270}, traces=True)
        with pymupdf.open(out) as d:
            self.assertEqual([p.get_text().split()[0] for p in d], ["One", "Two", "Three", "Four", "Five", "See"])
            self.assertEqual([p.rotation for p in d], [0, 90, 0, 180, 0, 0])
            self.assertFalse(d.metadata["author"])
        self.path = out
        self.assertEqual(set(self.found()), {"leftovers"})

    def test_what_it_does_not_do(self):
        self.messy()
        with self.assertRaisesRegex(ConversionError, "No page would be left"):
            engine.correct(self.path, self.dir / "o.pdf", remove=tuple(range(9)))
        with unittest.mock.patch.object(pymupdf.Document, "get_sigflags", return_value=3):
            found = engine.review(self.path)
            self.assertTrue(found.signed)
            self.assertFalse(any(f.fix or f.on for f in found.findings))
            with self.assertRaisesRegex(ConversionError, "digital signature"):
                engine.correct(self.path, self.dir / "o.pdf", remove=(1,))


class Window(Base):
    def open(self):
        from alidade.ui.editors import create

        self.app = QApplication.instance() or QApplication([])
        action = next(a for a in actions_for([self.path], Config()) if a.editor == "review")
        e = create(action.editor, [self.path], Config())
        e.show()
        self.addCleanup(e.close)
        end = time.monotonic() + 20
        while (e.found is None and e._clock.isActive() or any(m.picture.pixmap().isNull() for c in e.cards for m in c.minis)) and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        return e

    def test_from_looking_to_saving(self):
        self.messy()
        e = self.open()
        self.assertEqual((e.verdict.text(), len(e.cards)), ("4 things to fix before handing it in", 5))
        e.cards[1].minis[0].click()
        self.assertTrue(e.magnifier.isVisible())
        e.magnifier._put_away()
        next(c for c in e.cards if c.finding.key == "repeated").switch.click()
        received = []
        e.ready.connect(lambda *a: received.append(a))
        e.button.click()
        action, variant, paths = received[0]
        result = Work(action, variant, paths, Config(output_folder=str(self.dir / "out"))).run_it()
        self.assertEqual((result.errors, result.outputs[0][1].name), ([], "report (reviewed).pdf"))
        with pymupdf.open(result.outputs[0][1]) as d:
            self.assertEqual(d.page_count, 6)

    def test_nothing_to_say(self):
        with pymupdf.open() as d:
            self.page(d, "One")
            d.save(self.path)
        e = self.open()
        self.assertEqual(e.verdict.text(), "Good to go")
        self.assertFalse(e.button.isVisible())
        self.assertIn("Nothing slipped by", e.waiting.text())

    def test_one_that_does_not_open(self):
        self.path.write_bytes(b"nothing")
        self.assertIn("damaged", self.open().waiting.text())


if __name__ == "__main__":
    unittest.main()
