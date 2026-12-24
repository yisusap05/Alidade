import tempfile
import unittest
import unittest.mock
from pathlib import Path

import numpy as np
import pymupdf

from alidade import phrases
from alidade.config import Config
from alidade.processes import ConversionError
from alidade.tools import pdf


def _pixels(path: Path, n: int = 0):
    with pymupdf.open(path) as d:
        m = d[n].get_pixmap(dpi=60, alpha=False)
        return np.frombuffer(m.samples, np.uint8).reshape(m.h, m.w, 3).astype(int)


def loaded(path: Path) -> Path:
    with pymupdf.open() as d:
        page = d.new_page()
        page.insert_text((72, 90), "Quote for the bridge", fontsize=22)
        d.new_page(width=842, height=595).insert_text((72, 90), "Second page", fontsize=22)
        d.set_metadata({"title": "SECRETtitle", "author": "SECRETauthor", "creator": "SECRETcreator"})
        d.set_xml_metadata("<x:xmpmeta xmlns:x='adobe:ns:meta/'><a>SECRETxmp</a></x:xmpmeta>")
        d.embfile_add("budget", b"SECRETattachment", filename="SECRETbudget.txt")
        page = d[0]
        page.add_text_annot((300, 100), "SECRETnote").set_info(title="SECRETperson")
        page.add_file_annot((300, 200), b"SECRETfile", "SECRETfile.txt")
        mark = page.add_highlight_annot(pymupdf.Rect(72, 70, 200, 95))
        mark.set_info(content="SECREThighlight", title="SECRETperson")
        mark.update()
        page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(72, 300, 200, 320), "uri": "https://example.com"})
        page.insert_link({"kind": pymupdf.LINK_LAUNCH, "from": pymupdf.Rect(72, 330, 200, 350), "file": "SECRETprogram.exe"})
        field = pymupdf.Widget()
        field.field_type, field.field_name, field.field_value = pymupdf.PDF_WIDGET_TYPE_TEXT, "name", "Visible answer"
        field.rect = pymupdf.Rect(72, 400, 300, 425)
        page.add_widget(field)
        script = d.get_new_xref()
        d.update_object(script, "<</S/JavaScript/JS(app.alert\\('SECRETscript'\\))>>")
        d.xref_set_key(d.pdf_catalog(), "OpenAction", f"{script} 0 R")
        d.xref_set_key(page.xref, "AA", "<</O<</S/JavaScript/JS(SECRETaa)>>>>")
        d.set_toc([[1, "Start", 1], [1, "Second", 2]])
        d.save(path)
    return path


class Privacy(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_only_what_is_seen_remains(self):
        source, target = loaded(self.dir / "a.pdf"), self.dir / "b.pdf"
        before = _pixels(source, 1)
        pdf.clean(source, target)
        with pymupdf.open(target) as d:
            everything = b"".join(d.xref_object(x).encode() + (d.xref_stream(x) or b"" if d.xref_is_stream(x) else b"") for x in range(1, d.xref_length()))
            self.assertNotIn(b"SECRET", everything)
            self.assertNotIn(b"JavaScript", everything)
            self.assertEqual(d.embfile_count(), 0)
            self.assertEqual([t[1] for t in d.get_toc()], ["Start", "Second"])
            self.assertIn("Quote for the bridge", d[0].get_text())
            self.assertEqual([w.field_value for w in d[0].widgets()], ["Visible answer"])
            self.assertEqual([li.get("uri") for li in d[0].get_links() if li["kind"] == pymupdf.LINK_URI], ["https://example.com"])
        self.assertTrue(np.array_equal(before, _pixels(target, 1)))
        yellow = _pixels(target)[60:80, 62:165]
        self.assertTrue(((yellow[..., 0] > 200) & (yellow[..., 2] < 120)).any())
        self.assertNotIn(b"SECRET", target.read_bytes())

    def test_an_ordinary_one_also_works(self):
        with pymupdf.open() as d:
            d.new_page().insert_text((72, 90), "/JavaScript is only a word here")
            d.save(self.dir / "c.pdf")
        pdf.clean(self.dir / "c.pdf", self.dir / "d.pdf")
        self.assertIn("only a word", pymupdf.open(self.dir / "d.pdf")[0].get_text())

    def test_as_pictures_nothing_can_be_copied(self):
        source, target = loaded(self.dir / "a.pdf"), self.dir / "p.pdf"
        pdf.as_pictures(source, target)
        with pymupdf.open(source) as a, pymupdf.open(target) as b:
            self.assertEqual([p.rect for p in a], [p.rect for p in b])
            self.assertEqual("".join(p.get_text() for p in b).strip(), "")
            self.assertEqual([len(p.get_images()) for p in b], [1, 1])
        self.assertLess(np.abs(_pixels(source, 1) - _pixels(target, 1)).mean(), 4)

    def test_rotated_pages_keep_their_position(self):
        with pymupdf.open() as d:
            d.new_page().insert_text((72, 90), "Rotated", fontsize=40)
            d[0].set_rotation(90)
            d.save(self.dir / "r.pdf")
        pdf.as_pictures(self.dir / "r.pdf", self.dir / "r2.pdf")
        self.assertLess(np.abs(_pixels(self.dir / "r.pdf") - _pixels(self.dir / "r2.pdf")).mean(), 6)

    def test_in_plain_words(self):
        source = loaded(self.dir / "a.pdf")
        for text, expected in (("remove metadata", "pdf-clean"), ("sin metadatos", "pdf-clean"), ("que no se pueda copiar", "pdf-flat"), ("rasterize", "pdf-flat")):
            reading = phrases.read(text, [source], Config(), {"internal", "pymupdf"})
            self.assertEqual([s["action"] for s in reading.steps], [expected], text)
            self.assertEqual(reading.is_extra, [], text)

    def test_a_signed_one_is_left_alone(self):
        source = loaded(self.dir / "a.pdf")
        with unittest.mock.patch.object(pymupdf.Document, "get_sigflags", return_value=3), self.assertRaises(ConversionError):
            pdf.clean(source, self.dir / "s.pdf")
        self.assertFalse((self.dir / "s.pdf").exists())


if __name__ == "__main__":
    unittest.main()
