import tempfile
import unittest
from pathlib import Path

import pymupdf
from PIL import Image
from pptx import Presentation

from alidade.tools.slides import pdf_to_pptx


class Slides(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        with pymupdf.open() as d:
            p = d.new_page()
            p.draw_rect((0, 0, 595, 70), fill=(0.1, 0.2, 0.5), color=None)
            p.insert_text((40, 45), "Bridge report", fontsize=26, color=(1, 1, 1), fontname="hebo")
            p.insert_textbox((40, 90, 300, 160), "The deck shows light cracking near pier 4 and needs one lane closed for repairs.", fontsize=11)
            for i, row in enumerate((("Item", "Qty"), ("Steel", "8,400"), ("Concrete", "120"))):
                for j, t in enumerate(row):
                    r = pymupdf.Rect(40 + j * 125, 220 + i * 24, 165 + j * 125, 244 + i * 24)
                    p.draw_rect(r)
                    p.insert_text((r.x0 + 5, r.y0 + 16), t, fontsize=10)
            photo = Image.new("RGBA", (300, 200), (200, 90, 10, 255))
            photo.putpixel((0, 0), (0, 0, 0, 0))
            photo.save(self.dir / "f.png")
            p.insert_image((60, 350, 260, 484), filename=str(self.dir / "f.png"))
            p.insert_text((570, 480), "Side note", fontsize=12, rotate=90)
            q = d.new_page(width=842, height=595)
            q.insert_text((50, 50), "Wide page")
            d.save(self.dir / "o.pdf")

    def test_editable(self):
        plates = Presentation(pdf_to_pptx(self.dir / "o.pdf", self.dir / "s.pptx")).slides
        self.assertEqual(len(plates), 2)
        frames_list = {f.text_frame.text.replace("\x0b", " "): f for f in plates[0].shapes if f.has_text_frame}
        title = frames_list["Bridge report"].text_frame.paragraphs[0].runs[0].font
        self.assertEqual((title.size.pt, title.bold, title.name, str(title.color.rgb)), (26, True, "Arial", "FFFFFF"))
        self.assertTrue(any(t.startswith("The deck shows") and t.endswith("repairs.") for t in frames_list), list(frames_list))
        self.assertAlmostEqual(frames_list["Side note"].rotation % 360, 270)
        table = next(f.table for f in plates[0].shapes if f.has_table)
        self.assertEqual([[c.text for c in row.cells] for row in table.rows], [["Item", "Qty"], ["Steel", "8,400"], ["Concrete", "120"]])
        photos = [f for f in plates[0].shapes if f.shape_type == 13]
        self.assertEqual(len(photos), 2)
        self.assertAlmostEqual(photos[1].left.pt, 60, delta=1)
        self.assertEqual([f.text_frame.text for f in plates[1].shapes], ["Wide page"])

    def test_as_images(self):
        plates = Presentation(pdf_to_pptx(self.dir / "o.pdf", self.dir / "s.pptx", editable=False)).slides
        self.assertEqual([[f.shape_type for f in l.shapes] for l in plates], [[13], [13]])

    def test_scanned(self):
        from alidade.tools.text import searchable_pdf

        with pymupdf.open(self.dir / "o.pdf") as d, pymupdf.open() as e:
            e.new_page().insert_image((0, 0, 595, 842), stream=d[0].get_pixmap(dpi=150).tobytes("png"))
            e.save(self.dir / "e.pdf")
        searchable_pdf(self.dir / "e.pdf", self.dir / "b.pdf")
        plate, = Presentation(pdf_to_pptx(self.dir / "b.pdf", self.dir / "s.pptx")).slides
        self.assertEqual([f.shape_type for f in plate.shapes], [13])


if __name__ == "__main__":
    unittest.main()
