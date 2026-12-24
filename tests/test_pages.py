import tempfile
import unittest
from pathlib import Path

import pymupdf
from PIL import Image

from alidade.tools import pages
from alidade.processes import ConversionError


class Assemble(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.a = self.pdf("a", 5, [[1, "one", 1], [1, "two", 2], [2, "three", 3], [1, "five", 5]])
        self.b = self.pdf("b", 2, [], (400, 300))

    def pdf(self, name, how_many, index, size_value=(595, 842)):
        with pymupdf.open() as d:
            for i in range(how_many):
                d.new_page(width=size_value[0], height=size_value[1]).insert_text((60, 90), f"{name}{i + 1}")
            d.set_toc(index)
            d.save(self.dir / f"{name}.pdf")
        return self.dir / f"{name}.pdf"

    def read(self, path):
        with pymupdf.open(path) as d:
            return [p.get_text().split() for p in d], [p.rotation for p in d], d.get_toc(), [tuple(round(v) for v in p.rect.br) for p in d]

    def p(self, path, n, **more):
        return {"path": str(path) if path else None, "page": n, **more}

    def test_mixes_sorts_rotates_and_repeats(self):
        Image.new("RGB", (800, 400), "red").save(self.dir / "f.jpg")
        listing = [self.p(self.a, 4), self.p(self.b, 1), self.p(self.a, 0), self.p(self.a, 0, turn=90), self.p(None, 0), self.p(self.dir / "f.jpg", 0),
                 self.p(self.a, 2, turn=270)]
        texts, turns, index, boxes = self.read(pages.assemble(self.a, self.dir / "s.pdf", listing))
        self.assertEqual(texts, [["a5"], ["b2"], ["a1"], ["a1"], [], [], ["a3"]])
        self.assertEqual(turns, [0, 0, 0, 90, 0, 0, 270])
        self.assertEqual([(n, t) for n, t, _ in index], [(1, "one"), (2, "three"), (1, "five")])
        self.assertEqual(boxes[1], (400, 300))
        self.assertEqual(boxes[5], (842, 595))

    def test_cuts_and_numbers(self):
        listing = [self.p(self.a, i, cut=i in (2, 3)) for i in range(5)]
        folder = pages.assemble(self.a, self.dir / "s.pdf", listing, enumerate_items=True)
        parts = sorted(folder.iterdir())
        self.assertEqual([p.name for p in parts], ["a_1.pdf", "a_2.pdf", "a_3.pdf"])
        self.assertEqual([self.read(p)[0] for p in parts],
                         [[["a1", "1", "/", "5"], ["a2", "2", "/", "5"]], [["a3", "3", "/", "5"]], [["a4", "4", "/", "5"], ["a5", "5", "/", "5"]]])

    def test_number_at_the_bottom_even_when_rotated(self):
        for turn in (0, 90, 180, 270):
            output = pages.assemble(self.a, self.dir / f"g{turn}.pdf", [self.p(self.a, 0, turn=turn)], enumerate_items=True)
            with pymupdf.open(output) as d:
                box = d[0].search_for("1 / 1")[0]
                seen = box * d[0].rotation_matrix if turn else box
                seen.normalize()
                self.assertGreater(seen.y0, d[0].rect.height - 40, turn)
                self.assertLess(abs((seen.x0 + seen.x1) / 2 - d[0].rect.width / 2), 4, turn)

    def test_photos_only(self):
        Image.new("RGB", (400, 800), "blue").save(self.dir / "f.png")
        self.assertEqual(self.read(pages.assemble(self.dir / "f.png", self.dir / "s.pdf", [self.p(self.dir / "f.png", 0)]))[3], [(595, 842)])
        with self.assertRaises(ConversionError):
            pages.assemble(self.a, self.dir / "n.pdf", [])

    def test_choose(self):
        for text, wait_time in {"1-3, 8": {0, 1, 2, 7}, "odd": {0, 2, 4, 6, 8}, "even": {1, 3, 5, 7, 9}, "9-": {8, 9}, "-2": {0, 1}, "3 - 1": {0, 1, 2},
                              "last": {9}, "all": set(range(10)), "": set(), "40": set()}.items():
            self.assertEqual(pages.choose(text, 10), wait_time, text)
        for bad_item in ("x", "0", "1-b"):
            with self.assertRaises(ConversionError):
                pages.choose(bad_item, 10)


if __name__ == "__main__":
    unittest.main()
