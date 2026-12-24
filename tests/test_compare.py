import os
import tempfile
import unittest
from pathlib import Path

import ezdxf
import pymupdf

from alidade.tools import compare


class Compare(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def pdf(self, name, pages, age, drawing=None) -> Path:
        with pymupdf.open() as d:
            for text in pages:
                p = d.new_page()
                p.insert_textbox((50, 50, 545, 800), text, fontsize=12)
                if drawing:
                    p.draw_rect(drawing, fill=(0, 0, 0))
            d.save(self.dir / name)
        os.utime(self.dir / name, (1_700_000_000 - age,) * 2)
        return self.dir / name

    def compare(self, a, b):
        output = compare.pdfs([b, a], self.dir / "c.pdf")
        with pymupdf.open(output) as d:
            return [p.get_text() for p in d], [len(p.get_drawings()) for p in d]

    def test_text(self):
        one_item = "The price is 100 euros per month.\nThe contract lasts one year.\nSigned in Madrid."
        a = self.pdf("a.pdf", ["Cover of the contract", one_item, "Final annex without changes"], 1000)
        b = self.pdf("b.pdf", ["Cover of the contract", one_item.replace("100", "120"), "New sheet inserted", "Final annex without changes"], 0)
        texts, _ = self.compare(a, b)
        self.assertIn("Before: a.pdf", texts[0])
        self.assertIn("2 pages with changes · 1 word removed · 4 new words", texts[0])
        self.assertIn("New page", texts[0])
        self.assertEqual(len(texts), 3)

    def test_moving_a_paragraph_is_not_a_change(self):
        phrase = "one two three four five six seven eight nine ten " * 4
        a = self.pdf("a.pdf", [phrase], 1000)
        with pymupdf.open() as d:
            d.new_page().insert_textbox((50, 50, 300, 800), phrase, fontsize=12)
            d.save(self.dir / "b.pdf")
        texts, _ = self.compare(a, self.dir / "b.pdf")
        self.assertIn("0 words removed · 0 new words", texts[0])

    def test_same_and_drawings(self):
        a = self.pdf("a.pdf", ["Hello"], 1000)
        self.assertIn("no differences", self.compare(a, self.pdf("b.pdf", ["Hello"], 0))[0][0])
        texts, _ = self.compare(a, self.pdf("b.pdf", ["Hello"], 0, (300, 300, 400, 400)))
        self.assertIn("Drawings or images", texts[0])

    def test_drawings_cad(self):
        def plan(name, gate, age, extra=False):
            d = ezdxf.new("R2018", setup=True)
            block = d.blocks.new("GATE")
            block.add_line((0, 0), (1, 0))
            e = d.modelspace()
            e.add_lwpolyline([(0, 0), (10, 0), (10, 5), (0, 5)], close=True, dxfattribs={"layer": "WALLS"})
            e.add_blockref("GATE", (gate, 0), dxfattribs={"layer": "DOORS"})
            if extra:
                e.add_circle((5, 2), 1, dxfattribs={"layer": "PILLAR"})
            d.saveas(self.dir / name)
            os.utime(self.dir / name, (1_700_000_000 - age,) * 2)
            return self.dir / name

        a = plan("a.dxf", 2, 1000)
        with pymupdf.open(compare.plans([a, plan("b.dxf", 4, 0, True)], self.dir / "c.pdf")) as d:
            text = d[1].get_text()
            colors = {tuple(round(c, 1) for c in x["color"]) for x in d[0].get_drawings() if x.get("color")}
        self.assertIn("1 object removed or moved. Green: 2 new", text)
        self.assertIn("PILLAR:", text)
        self.assertNotIn("WALLS:", text)
        self.assertEqual(len(colors), 3)
        with pymupdf.open(compare.plans([a, plan("d.dxf", 2, 0)], self.dir / "e.pdf")) as d:
            self.assertIn("identical", d[1].get_text())


if __name__ == "__main__":
    unittest.main()
