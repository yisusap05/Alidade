import io
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image
from PIL.TiffImagePlugin import IFDRational

from alidade.config import Config
from alidade.tools import details, image
from alidade.converters import find_ffmpeg
from alidade.processes import ConversionError

XMP = b"""<?xpacket begin='' id='W5M0MpCehiHzreSzNTczkc9d'?><x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:exif="http://ns.adobe.com/exif/1.0/" xmlns:xmp="http://ns.adobe.com/xap/1.0/"
 exif:GPSLatitude="18,29.1N" xmp:Rating="4"><dc:title><rdf:Alt><rdf:li xml:lang="x-default">Old XMP title</rdf:li></rdf:Alt></dc:title>
<dc:subject><rdf:Bag><rdf:li>bridge</rdf:li><rdf:li>pier</rdf:li></rdf:Bag></dc:subject></rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end='w'?>"""
NEW_ITEM = {"title": "Beam ñ № 4", "author": "Ana Pérez", "text": "2 mm crack\nnorth side", "keys": "bridge, beam", "copyright": "© 2026",
         "date_text": "2026-12-01 09:30", "place_name": "18.486100, -69.931200"}


class Details(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def photo(self, ext, turn=6, xmp=XMP) -> Path:
        im = Image.fromarray(np.random.default_rng(1).integers(0, 255, (60, 90, 3), np.uint8)).resize((360, 240), Image.Resampling.BICUBIC)
        exif = im.getexif()
        exif[0x0112], exif[0x010F], exif[0x0110], exif[0x013B] = turn, "Canon", "Canon EOS R5", "Someone"
        inside = exif.get_ifd(0x8769)
        inside[0x9003], inside[0x829A], inside[0x8827] = "2025:05:06 07:08:09", IFDRational(1, 250), 200
        gps = exif.get_ifd(0x8825)
        gps[1], gps[2], gps[3], gps[4] = "N", (IFDRational(40), IFDRational(30), IFDRational(0)), "W", (IFDRational(3), IFDRational(15), IFDRational(0))
        path = self.dir / f"f.{ext}"
        im.save(path, exif=exif, **({"xmp": xmp} if ext != "png" else {}), quality=90)
        return path

    def test_photos(self):
        for ext in ("jpg", "png", "webp"):
            with self.subTest(ext):
                path = self.photo(ext)
                fields, other_ones = details.read(path)
                self.assertEqual((fields["author"], fields["date_text"], fields["place_name"]), ("Someone", "2025-05-06 07:08", "40.500000, -3.250000"))
                if ext != "png":
                    self.assertEqual((fields["title"], fields["keys"]), ("Old XMP title", "bridge, pier"))
                self.assertEqual({k: v for k, v in other_ones if k in ("Camera", "Exposure", "ISO")}, {"Camera": "Canon EOS R5", "Exposure": "1/250 s", "ISO": "200"})
                self.assertIn(("Size", "240 × 360 px · 0.1 MP"), other_ones)
                output = details.write(path, self.dir / f"s.{ext}", NEW_ITEM)
                self.assertEqual(details.read(output)[0], NEW_ITEM)
                self.assertEqual(details.read(output)[1], other_ones)
                with Image.open(path) as a, Image.open(output) as b:
                    self.assertTrue((np.asarray(a) == np.asarray(b)).all())
                    self.assertEqual(b.getexif()[0x0112], 6)
                data = output.read_bytes()
                self.assertNotIn(b"Old XMP", data)
                self.assertNotIn(b"18,29.1N", data)
                if ext != "png":
                    self.assertIn(b"Rating", data)
                another = details.write(output, self.dir / f"t.{ext}", {"place_name": ""})
                self.assertEqual(details.read(another)[0], NEW_ITEM | {"place_name": ""})

    def test_moving_the_date(self):
        from datetime import datetime

        dated = XMP.replace(b'xmp:Rating="4"', b'xmp:Rating="4" exif:DateTimeOriginal="2025-05-06T07:08:09.120+02:00" xmp:CreateDate="2025-05-06T07:08"')
        for ext in ("jpg", "png", "webp"):
            with self.subTest(ext):
                path = self.photo(ext, xmp=dated)
                output = details.shift_dates(path, self.dir / f"s.{ext}", -8 * 3600)
                self.assertEqual(details.taken(output), datetime(2025, 5, 5, 23, 8, 9))
                before, after = details.read(path), details.read(output)
                self.assertEqual({k for k in before[0] if before[0][k] != after[0][k]}, {"date_text"})
                self.assertEqual(before[1], after[1])
                with Image.open(path) as a, Image.open(output) as b:
                    self.assertTrue((np.asarray(a) == np.asarray(b)).all())
                if ext != "png":
                    data = output.read_bytes()
                    self.assertIn(b"2025-05-05T23:08:09.120+02:00", data)
                    self.assertIn(b'"2025-05-05T23:08"', data)
                self.assertEqual(datetime.fromtimestamp(output.stat().st_mtime), datetime(2025, 5, 5, 23, 8, 9))
        day, hour = b"\x1c\x02\x37\x00\x0820250506", b"\x1c\x02\x3c\x00\x0b230809+0200"
        moved = details._shift_iptc(b"Photoshop" + day + hour + b"end", lambda w: w + details.timedelta(hours=1))
        self.assertEqual(moved, b"Photoshop" + day.replace(b"0506", b"0507") + hour.replace(b"23", b"00") + b"end")
        Image.new("RGB", (9, 9)).save(self.dir / "no.jpg")
        self.assertIsNone(details.taken(self.dir / "no.jpg"))
        with self.assertRaisesRegex(ConversionError, "doesn't say when"):
            details.shift_dates(self.dir / "no.jpg", self.dir / "x.jpg", 60)
        self.assertFalse((self.dir / "x.jpg").exists())
        with self.assertRaisesRegex(ConversionError, "out of range"):
            details.shift_dates(self.photo("jpg"), self.dir / "x.jpg", 10**12)

    def test_empty_photo(self):
        for ext in ("jpg", "png", "webp"):
            for turn in (1, 6):
                with self.subTest(ext, turn=turn):
                    path = self.photo(ext, turn)
                    with path.open("ab") as f:
                        f.write(b"MotionPhoto_Data")
                    output = image.remove_metadata(path, self.dir / f"s.{ext}")
                    data = output.read_bytes()
                    for remainder in (b"Canon", b"Someone", b"Old XMP", b"MotionPhoto", b"2025"):
                        self.assertNotIn(remainder, data)
                    with Image.open(path) as a, Image.open(output) as b:
                        self.assertTrue((np.asarray(a) == np.asarray(b)).all())
                        self.assertEqual(dict(b.getexif()), {0x0112: 6} if turn == 6 else {})

    def test_progressive_jpg_and_profile(self):
        from PIL import ImageCms

        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        Image.effect_noise((300, 200), 60).convert("RGB").save(self.dir / "p.jpg", progressive=True, icc_profile=profile, comment=b"secret")
        with Image.open(image.remove_metadata(self.dir / "p.jpg", self.dir / "q.jpg")) as i:
            i.load()
            self.assertEqual(i.info["icc_profile"], profile)
            self.assertNotIn("comment", i.info)

    def test_pdf(self):
        with pymupdf.open() as d:
            d.new_page().insert_text((50, 50), "Hello")
            d.set_metadata({"title": "Old", "author": "Ana", "creator": "Word"})
            d.set_xml_metadata(XMP.decode())
            d.save(self.dir / "a.pdf")
        new_item = {k: v for k, v in NEW_ITEM.items() if k in details.fields_of(self.dir / "a.pdf")}
        output = details.write(self.dir / "a.pdf", self.dir / "b.pdf", new_item)
        fields, other_ones = details.read(output)
        self.assertEqual(fields, new_item)
        self.assertIn(("Made with", "Word"), other_ones)
        output = details.write(output, self.dir / "c.pdf", {"title": "Only this"}, everything=True)
        self.assertEqual({k: v for k, v in details.read(output)[0].items() if v}, {"title": "Only this"})
        self.assertNotIn(b"Word", output.read_bytes())

    def test_office(self):
        from docx import Document
        from openpyxl import Workbook

        d = Document()
        d.add_paragraph("Hello")
        d.core_properties.last_modified_by = "Boss"
        d.save(self.dir / "a.docx")
        Workbook().save(self.dir / "a.xlsx")
        for ext in ("docx", "xlsx"):
            new_item = {k: v for k, v in NEW_ITEM.items() if k in details.fields_of(self.dir / f"a.{ext}")}
            output = details.write(self.dir / f"a.{ext}", self.dir / f"b.{ext}", new_item)
            self.assertEqual(details.read(output)[0], new_item)
        self.assertEqual(Document(self.dir / "b.docx").core_properties.author, "Ana Pérez")
        self.assertIn(("Last changed by", "Boss"), details.read(self.dir / "b.docx")[1])
        output = details.write(self.dir / "b.docx", self.dir / "c.docx", everything=True)
        self.assertFalse(any(details.read(output)[0].values()))
        self.assertEqual(Document(output).paragraphs[0].text, "Hello")

    @unittest.skipUnless(find_ffmpeg(Config()), "without FFmpeg")
    def test_media(self):
        from tests.samples import create

        m = create(self.dir, True)
        new_item = {"title": "Minutes; nº 3 = final", "author": "Ana Pérez", "album": "Site", "text": "One\nTwo", "copyright": "© 2026", "date_text": "2026-12-01 09:30"}
        from alidade.tools import media

        media.audio(m["voice"], self.dir / "v.mp3")
        for path in (self.dir / "v.mp3", m["video"]):
            with self.subTest(path.suffix):
                output = details.write(path, self.dir / f"s{path.suffix}", new_item)
                self.assertEqual(details.read(output)[0], new_item | ({"date_text": "2026-12-01"} if path.suffix == ".mp3" else {}))
                is_empty = details.write(output, self.dir / f"t{path.suffix}", everything=True)
                self.assertFalse(any(details.read(is_empty)[0].values()), details.read(is_empty))

    def test_rejects_what_is_not_valid(self):
        path = self.photo("jpg")
        for bad in ({"date_text": "ayer"}, {"place_name": "Madrid"}, {"place_name": "95, 10"}):
            with self.assertRaises(ConversionError):
                details.write(path, self.dir / "x.jpg", bad)
        self.assertEqual(details.read_place("18.5° N, 69.9° W"), (18.5, -69.9))
        im = io.BytesIO()
        Image.new("RGB", (40, 40)).save(im, "TIFF")
        (self.dir / "t.tiff").write_bytes(im.getvalue())
        self.assertFalse(details.editable(self.dir / "t.tiff"))
        with self.assertRaises(ConversionError):
            details.write(self.dir / "t.tiff", self.dir / "u.tiff", {"title": "a"})


if __name__ == "__main__":
    unittest.main()
