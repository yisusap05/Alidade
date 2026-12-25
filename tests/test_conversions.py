import base64
import json
import os
import re
import sqlite3
import tempfile
import threading
import time
import tomllib
import unittest
import unittest.mock
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image

from alidade import engines, converters, processes
from alidade.actions import Work, actions_for, put
from alidade.config import Config
from alidade.tools import files, data, fonts, geo, image, media, models3d, pdf, subtitles, text
from alidade.tools.cad import locate_autocad
from alidade.converters import _docx_from_xml, find_ffmpeg, find_pandoc, convert, resolve_it
from alidade.processes import Cancelled, ConversionError, NoChanges, Task, explain
from alidade.kinds import TARGETS_BY_SOURCE, Format, Request, format_of
from tests.samples import create


class Base(unittest.TestCase):
    media = False

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.dir = Path(cls._tmp.name)
        cls.m = create(cls.dir, cls.media)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def a(self, source: Path, ext: str) -> Path:
        target = self.dir / f"{self._testMethodName}_{source.stem}.{ext}"
        r = convert(Request(source, target, format_of(source), format_of(ext)), Config())
        self.assertTrue(r.ok, f"{source.name} -> {ext}: {r.error}")
        self.assertGreater(r.output_path.stat().st_size, 0)
        return r.output_path

    def salt(self, name: str) -> Path:
        return self.dir / f"{self._testMethodName}_{name}"


class Paths(unittest.TestCase):
    def test_every_offered_target_has_a_function(self):
        without_path = [(o.value, d.value) for o, ds in TARGETS_BY_SOURCE.items() for d in ds if resolve_it(o, d) is None]
        self.assertEqual(without_path, [])

    def test_no_target_repeats_or_equals_the_source(self):
        for o, ds in TARGETS_BY_SOURCE.items():
            self.assertEqual(len(ds), len(set(ds)), o)
            self.assertNotIn(o, ds)

    def test_alias(self):
        self.assertEqual(format_of(Path("a.TIF")), Format.TIFF)
        self.assertEqual(format_of(Path("x/photo.jfif")), Format.JPG)
        self.assertEqual(format_of(Path("IMG_1.HEIF")), Format.HEIC)
        self.assertEqual(format_of(Path("DSC1.NEF")), Format.RAW)
        self.assertIsNone(format_of(Path("no_extension")))


class Leftovers(unittest.TestCase):
    def test_only_our_own_old_files_are_deleted(self):
        with tempfile.TemporaryDirectory() as tmp, unittest.mock.patch("tempfile.gettempdir", return_value=tmp), \
                unittest.mock.patch.object(processes, "_sweep", threading.Lock()):
            long_ago = time.time() - 10 * 86400
            names = ("alidade-strip-abc", "alidade_lo_profile_1", "alidade-strip-new", f"alidade_lo_profile_{os.getpid()}",
                       "alidade-site photos", "Alidade-web", "another thing")
            for n in names:
                (Path(tmp) / n / "inside").mkdir(parents=True)
                if n != "alidade-strip-new":
                    os.utime(Path(tmp) / n, (long_ago, long_ago))
            processes.sweep_leftovers()
            self.assertEqual({p.name for p in Path(tmp).iterdir()}, set(names[2:]))


class Unfinished(unittest.TestCase):
    def test_what_a_power_cut_left_beside_the_files_goes(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            folder, long_ago = Path(tmp), time.time() - 3 * 86400
            for name in (".alidade-abcd1234", ".alidade-new", "alidade-mine", ".hidden"):
                (folder / name).mkdir()
                (folder / name / "x.txt").write_text("x")
                if name != ".alidade-new":
                    os.utime(folder / name, (long_ago, long_ago))
            (folder / ".alidade-1-2.parte").write_text("x")
            os.utime(folder / ".alidade-1-2.parte", (long_ago, long_ago))
            processes.sweep_unfinished(folder)
            self.assertEqual({p.name for p in folder.iterdir()}, {".alidade-new", "alidade-mine", ".hidden"})


class Results(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_nothing_is_written_over_when_several_finish_at_once(self):
        ready = [self.dir / f"{n}.part" for n in range(30)]
        for path in ready:
            path.write_text(path.stem)
        (self.dir / "plan.pdf").write_text("the person's")
        with ThreadPoolExecutor(30) as group:
            finals = list(group.map(lambda p: put(p, self.dir / "plan.pdf"), ready))
        self.assertEqual(len(set(finals)), 30)
        self.assertEqual({p.read_text() for p in self.dir.iterdir()}, {"the person's", *(p.stem for p in ready)})

    def test_everybody_in_a_shared_folder_can_open_them(self):
        import win32security

        def people(path: Path) -> set[str]:
            entries = win32security.GetNamedSecurityInfo(str(path), 1, win32security.DACL_SECURITY_INFORMATION).GetSecurityDescriptorDacl()
            return {win32security.ConvertSidToStringSid(entries.GetAce(n)[2]) for n in range(entries.GetAceCount())}

        shared = self.dir / "shared"
        shared.mkdir()
        everyone = win32security.ConvertStringSidToSid("S-1-1-0")
        allowed = win32security.GetNamedSecurityInfo(str(shared), 1, win32security.DACL_SECURITY_INFORMATION).GetSecurityDescriptorDacl()
        allowed.AddAccessAllowedAceEx(win32security.ACL_REVISION, 3, 0x1F01FF, everyone)
        win32security.SetNamedSecurityInfo(str(shared), 1, win32security.DACL_SECURITY_INFORMATION, None, None, allowed, None)
        photo = shared / "photo.png"
        Image.new("RGB", (40, 30), "red").save(photo)
        config = Config(output_folder=str(shared))
        for wanted in ("jpg", "zip"):
            result = Work(next(a for a in actions_for([photo], config) if a.id == wanted), None, [photo], config).run_it()
            self.assertIn("S-1-1-0", people(result.outputs[0][1]), wanted)


class Notices(unittest.TestCase):
    def test_plain_language_errors(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "a.pdf"
        self.assertIn("isn't there anymore", explain(ValueError("x"), path))
        path.write_bytes(b"")
        self.assertIn("is empty", explain(ValueError("x"), path))
        path.write_bytes(b"%PDF-1.7 and so on")
        for error, said in (
            (ValueError("document closed or encrypted"), "a.pdf is password-protected."),
            (zipfile.BadZipFile("x"), "Couldn't open a.pdf: it's damaged or not valid."),
            (OSError(28, "No space left"), "The disk is full."), (ConversionError("Café"), "Café"), (json.JSONDecodeError("x", "y", 0), "Couldn't open a.pdf: it's damaged or not valid."),
            (RuntimeError("code=4: not a dict"), "Couldn't open a.pdf: it's damaged or not valid."),
            (MemoryError(), "There isn't enough free memory for a.pdf. Close other programs and try again."),
            (Image.DecompressionBombError("x"), "a.pdf is too big: pictures of up to 700 megapixels can be converted."),
            (OSError("image file is truncated (26 bytes not processed)"), "Couldn't open a.pdf: it's damaged or not valid."),
            (KeyError(), "a.pdf couldn't be converted. If it happens again, tell us in Help. (KeyError)"),
        ):
            self.assertEqual(explain(error, path), said)

    def test_what_ffmpeg_says_is_translated(self):
        for said, told in (
            ("x\n[vist#0:1/h264 @ 000001ff] [dec:h264 @ 0000022] Error number -1145393733 occurred", "damaged or not valid"), ("av: No space left on device", "disk is full"),
            ("[out#0/flac @ 0001] Nothing was written, streams received no packets.", "Nothing came out"),
            ("[out#0/mp4 @ 0001f] Unknown thing", "^FFmpeg couldn't convert it: Unknown thing$"), ("", "no details"),
        ):
            self.assertRegex(media._why(said), told)

    def test_open_in_another_program_is_not_damaged(self):
        import win32file

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / "a.pdf"
            path.write_bytes(b"%PDF-1.7")
            taken = win32file.CreateFile(str(path), win32file.GENERIC_READ, 0, None, win32file.OPEN_EXISTING, 0, None)
            for error in (ConversionError("Couldn't open a.pdf: it's damaged or not valid."), PermissionError(13, "x"), RuntimeError("code=2")):
                self.assertEqual(explain(error, path), "a.pdf is open in another program. Close it there and try again.")
            self.assertEqual(explain(processes.Cancelled(), path), "Canceled.")
            taken.Close()
            self.assertEqual(explain(ConversionError("Café"), path), "Café")

    def test_a_wrong_extension_is_noticed(self):
        old_word = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 900
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            for name, inside, said in (
                ("n.docx", b"%PDF-1.7", "n.docx is really a PDF file. Rename it to n.pdf and try again."),
                ("n.pdf", b"\x89PNG\r\n\x1a\n", "n.pdf is really a PNG file. Rename it to n.png and try again."),
                ("n.docx", old_word, "n.docx is really an old .doc file. Rename it with that ending and try again."),
                ("n.docx", old_word + "EncryptedPackage".encode("utf-16-le"), "n.docx is password-protected."),
                ("n.png", b"\xff\xd8\xff\xe0", "Café"), ("n.ai", b"%PDF-1.7", "Café"), ("n.doc", b"{\\rtf1", "Café"),
            ):
                path = Path(tmp) / name
                path.write_bytes(inside)
                self.assertEqual(explain(ConversionError("Café"), path), said)

    def test_old_mac_tables(self):
        from alidade.tools import data

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / "t.csv"
            path.write_bytes(b"a;b\r1;2\r3;4\r")
            self.assertEqual(data.read_tables(path), {"t": (["a", "b"], [[1, 2], [3, 4]])})

    def test_engines_are_cached_for_a_while(self):
        engines._seen_files.clear()
        with unittest.mock.patch.object(engines, "RECENT", 60), \
                unittest.mock.patch.object(engines, "usable_ones", side_effect=[{"a"}, {"b"}, {"c"}]):
            c = Config()
            self.assertEqual([engines.available_engines(c) for _ in range(3)], [{"a"}] * 3)
            self.assertEqual(engines.available_engines(Config(offline_engines=["x"])), {"b"})
            engines.detect_engines(c)
            self.assertEqual(engines.available_engines(c), {"c"})
        engines._seen_files.clear()


class Images(Base):
    def test_every_format(self):
        for key in ("photo", "logo", "anim", "phone", "camera"):
            source = self.m[key]
            for d in TARGETS_BY_SOURCE[format_of(source)]:
                if resolve_it(format_of(source), d)[0] != "ffmpeg":
                    with self.subTest(source=key, target=d.value):
                        self.a(source, d.value)

    def test_svg_with_styles_and_gradient(self):
        head = '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40"><defs>'
        plan = self.salt("drawing.svg")
        plan.write_text(head + '<style>.a,.b{fill:#00f}@media print{.a{fill:red}}rect.a{fill:#0a0}#x{fill:none}</style></defs>'
                         '<rect class="a" width="20" height="40"/><rect class="b" x="20" width="20" height="20"/>'
                         '<rect id="x" class="b" x="20" y="20" width="20" height="20"/></svg>', encoding="utf-8")
        im = image.open_item(plan)
        self.assertEqual(im.getpixel((500, 1000)), (0, 170, 0, 255))
        self.assertEqual(im.getpixel((1500, 500)), (0, 0, 255, 255))
        self.assertEqual(im.getpixel((1500, 1500))[3], 0)
        if pdf._find_edge() is None:
            self.skipTest("Sin Edge")
        gradient = self.salt("gradient.svg")
        gradient.write_text(head + '<linearGradient id="g"><stop offset="0" stop-color="red"/><stop offset="1" stop-color="yellow"/>'
                             '</linearGradient></defs><rect width="40" height="20" fill="url(#g)"/></svg>', encoding="utf-8")
        im = image.open_item(gradient)
        self.assertLess(im.getpixel((100, 500))[1], 60)
        self.assertGreater(im.getpixel((1950, 500))[1], 200)
        self.assertEqual(im.getpixel((1000, 1500))[3], 0)

    def test_image_to_pdf_is_not_blank(self):
        with pymupdf.open(self.a(self.m["photo"], "pdf")) as d:
            self.assertGreater(np.frombuffer(d[0].get_pixmap().samples, np.uint8).std(), 20)

    def test_animation_and_transparency_survive(self):
        with Image.open(self.a(self.m["anim"], "webp")) as im:
            self.assertEqual(im.n_frames, 3)
        with Image.open(self.a(self.m["logo"], "webp")) as im:
            self.assertEqual(im.convert("RGBA").getpixel((2, 2))[3], 0)
        with Image.open(self.a(self.m["logo"], "jpg")) as im:
            self.assertGreater(min(im.getpixel((2, 2))), 245)

    def test_heic_keeps_image_and_metadata(self):
        with Image.open(self.a(self.m["phone"], "jpg")) as im:
            self.assertEqual(im.size, (400, 300))
            self.assertGreater(im.getpixel((200, 150))[0], 200)
            self.assertEqual(im.getexif()[0x010F], "SecretCamera")
        with Image.open(self.a(self.m["photo"], "heic")) as im:
            self.assertEqual((im.format, im.size), ("HEIF", (400, 300)))

    def test_raw_is_developed_with_its_colors(self):
        with Image.open(self.a(self.m["camera"], "png")) as im:
            self.assertEqual(getattr(im, "n_frames", 1), 1)
            (r1, _, b1), (r2, _, b2) = im.getpixel((60, 120)), im.getpixel((260, 120))
            self.assertTrue(r1 > b1 + 80 and b2 > r2 + 80, (r1, b1, r2, b2))
        broken = self.salt("broken.cr2")
        broken.write_bytes(b"no soy un raw" * 50)
        with self.assertRaisesRegex(ConversionError, "develop"):
            image.convert(broken, self.salt("broken.jpg"))

    def test_byte_limit(self):
        for ext in ("jpg", "webp", "png"):
            d = image.convert(self.m["photo"], self.salt(f"x.{ext}"), max_bytes=9000)
            self.assertLessEqual(d.stat().st_size, 9000)

    def test_remove_metadata(self):
        self.assertIn(b"SecretCamera", self.m["photo"].read_bytes())
        self.assertIn(b"SecretCamera", self.a(self.m["photo"], "webp").read_bytes())
        for ext in ("jpg", "heic", "png", "webp", "avif", "tiff"):
            with self.subTest(ext), Image.open(self.m["photo"]) as im:
                exif = im.getexif()
                exif[0x010F] = "SecretCamera"
                with_it = self.salt(f"with.{ext}")
                im.save(with_it, exif=exif, xmp=b"<x:xmpmeta>SecretPlace</x:xmpmeta>")
                self.assertIn(b"SecretCamera", with_it.read_bytes())
                without = image.remove_metadata(with_it, self.salt(f"without.{ext}")).read_bytes()
                self.assertFalse(b"SecretCamera" in without or b"SecretPlace" in without)

    def test_svg_round_trip(self):
        svg = self.a(self.m["logo"], "svg")
        with Image.open(self.a(svg, "png")) as im:
            r, g, b, _ = im.convert("RGBA").getpixel((im.width // 2, im.height // 2))
            self.assertTrue(b > 200 and r < 80, (r, g, b))
            self.assertEqual(im.convert("RGBA").getpixel((3, 3))[3], 0)

    def test_qr_round_trip(self):
        qr = image.text_to_qr(self.m["link"], self.salt("qr.png"))
        self.assertEqual(image.read_qr(qr), ["https://example.com/café"])
        with self.assertRaises(ConversionError):
            image.qr_to_text(self.m["photo"], self.salt("no.txt"))

    def test_effects(self):
        f, l = self.m["photo"], self.m["logo"]
        for fn, ext in ((image.palette, "png"), (image.color_blindness, "png"), (image.ascii_text, "txt"),
                        (image.ascii_html, "html"), (image.excel_pixelart, "xlsx"), (image.grayscale, "jpg")):
            with self.subTest(fn.__name__):
                self.assertGreater(fn(f, self.salt(f"{fn.__name__}.{ext}")).stat().st_size, 500)
        s = image.sticker(l, self.salt("s.webp"))
        with Image.open(s) as im:
            self.assertEqual(im.size, (512, 512))
        self.assertLessEqual(s.stat().st_size, 100_000)
        with zipfile.ZipFile(image.favicon_package(l, self.salt("f.zip"))) as z:
            self.assertEqual(len(z.namelist()), 8)

    def test_several_in_one(self):
        several = [self.m["photo"], self.m["logo"], self.m["photo"]]
        for fn, ext in ((image.collage, "jpg"), (image.contact_sheet, "png"), (image.animated_gif, "gif")):
            fn(several, self.salt(f"{fn.__name__}.{ext}"))
        with pymupdf.open(image.merge_into_pdf(several, self.salt("u.pdf"))) as d:
            self.assertEqual(d.page_count, 3)


class Plans(Base):
    def test_dxf_to_pdf_png_svg(self):
        with pymupdf.open(self.a(self.m["drawing"], "pdf")) as d:
            self.assertEqual(d.page_count, 2)
            self.assertAlmostEqual(d[0].rect.width / 72 * 25.4, 420, delta=1)
            self.assertAlmostEqual(d[1].rect.width / 72 * 25.4, 297, delta=1)
            for sheet in d:
                pixels = np.frombuffer(sheet.get_pixmap(dpi=100).samples, np.uint8)
                self.assertGreater(pixels.max(), 250)
                self.assertLess(pixels.min(), 80)
        with Image.open(self.a(self.m["drawing"], "png")) as im:
            self.assertGreater(im.width, 3000)
        self.assertIn("<path", self.a(self.m["drawing"], "svg").read_text("utf-8"))

    def test_broken_and_empty_dxf(self):
        import ezdxf

        broken, empty = self.salt("broken.dxf"), self.salt("empty.dxf")
        broken.write_text("this is not a drawing")
        ezdxf.new().saveas(empty)
        for source in (broken, empty):
            with self.subTest(source.name):
                r = convert(Request(source, self.salt("x.pdf"), Format.DXF, Format.PDF), Config())
                self.assertFalse(r.ok)
                self.assertNotIn("Error:", r.error)

    @unittest.skipUnless(locate_autocad(), "without AutoCAD")
    def test_dwg_round_trip(self):
        import ezdxf

        dwg = self.a(self.m["drawing"], "dwg")
        self.assertEqual(dwg.read_bytes()[:4], b"AC10")
        texts = [t.dxf.text for t in ezdxf.readfile(self.a(dwg, "dxf")).modelspace().query("TEXT")]
        self.assertIn("CAFÉ 24 m²", texts)


class Documents(Base):
    def test_pdf_to_everything(self):
        with ThreadPoolExecutor(4) as group:
            done_count = {d.value: group.submit(self.a, self.m["doc"], d.value) for d in TARGETS_BY_SOURCE[Format.PDF]}
        for future in done_count.values():
            future.result()
        from docx import Document

        content = " ".join(p.text for p in Document(str(done_count["docx"].result())).paragraphs)
        self.assertIn("company sells", content)
        self.assertIn("# Chapter 1", done_count["md"].result().read_text("utf-8"))

    @unittest.skipUnless(find_pandoc(Config()), "without Pandoc")
    def test_markup_to_pdf(self):
        for key in ("note", "page"):
            with pymupdf.open(self.a(self.m[key], "pdf")) as d:
                self.assertIn("company sells", d[0].get_text().replace("\n", " "))
        epub = self.a(self.m["note"], "epub")
        with pymupdf.open(self.a(epub, "pdf")) as d:
            self.assertIn("company sells", " ".join(p.get_text() for p in d).replace("\n", " "))

    def test_pdf_tools(self):
        o = self.m["doc"]
        with pymupdf.open(pdf.merge([o, o], self.salt("u.pdf"))) as d:
            self.assertEqual(d.page_count, 6)
        self.assertEqual(len(list(pdf.split_up(o, self.salt("parts")).iterdir())), 3)
        self.assertEqual(len(list(pdf.extract_images(o, self.salt("imgs")).iterdir())), 1)
        pdf.long_image(o, self.salt("l.png"))
        with pymupdf.open(pdf.rotate(o, self.salt("g.pdf"))) as d:
            self.assertEqual(d[0].rotation, 90)

    def test_dark_mode_inverts_and_keeps_text(self):
        with pymupdf.open(pdf.dark_mode(self.m["doc"], self.salt("o.pdf"))) as d:
            self.assertIn("company sells", d[0].get_text())
            self.assertLess(max(d[0].get_pixmap().pixel(5, 5)), 40)

    def test_ocr_and_code(self):
        photo = self.salt("pag.png")
        with pymupdf.open(self.m["doc"]) as d:
            d[0].get_pixmap(dpi=150).save(str(photo))
        for source in (photo, self.m["doc"]):
            read_so_far = text.ocr(source, self.salt(f"{source.suffix[1:]}.txt")).read_text("utf-8")
            self.assertIn("sales", read_so_far)
        text.code_shot(self.m["code"], self.salt("c.png"))
        self.assertIn("greet", text.html_code(self.m["code"], self.salt("c.html")).read_text("utf-8"))

    def test_language_and_voice(self):
        self.assertEqual(text.language(self.m["note"].read_text("utf-8")), "en")
        self.assertEqual(text.language("El informe dice que la empresa vende más en los meses de verano."), "es")
        english = self.salt("en.txt")
        english.write_text("The report is ready and it was sent to all of the teams.", encoding="utf-8")
        self.assertGreater(text.audiobook(english, self.salt("en.wav")).stat().st_size, 20_000)


class Data(Base):
    def test_everything_to_everything(self):
        for key in ("table", "data", "base", "subs", "places", "tetra"):
            source = self.m[key]
            for d in TARGETS_BY_SOURCE[format_of(source)]:
                if resolve_it(format_of(source), d)[0] == "internal":
                    with self.subTest(source=key, target=d.value):
                        output = self.a(source, d.value)
                        if format_of(output) in TARGETS_BY_SOURCE and d not in (Format.PNG, Format.TXT, Format.HTML, Format.MD):
                            first = next(x for x in TARGETS_BY_SOURCE[d] if resolve_it(d, x)[0] == "internal")
                            self.a(output, first.value)

    def test_exact_values(self):
        rows = json.loads(self.a(self.m["table"], "json").read_text("utf-8"))
        self.assertEqual(rows[0], {"id": 1, "name": "Ñu", "price": 3.5, "zip": "08001"})
        with_it = sqlite3.connect(":memory:")
        with_it.executescript(self.a(self.m["table"], "sql").read_text("utf-8"))
        self.assertEqual(with_it.execute("SELECT name, zip FROM \"table\" WHERE id=2").fetchone(), ("O'Neil", "=1+1"))
        with_it.close()
        from openpyxl import load_workbook

        book = load_workbook(data.convert(self.m["table"], self.salt("t.xlsx")))
        self.assertEqual(book.active["D3"].data_type, "s")
        book.close()
        toml = tomllib.loads(self.a(self.m["data"], "toml").read_text("utf-8"))
        self.assertEqual(toml["clients"][0]["tags"], ["a", "b"])
        self.assertIn('version: "1.0"', self.a(self.m["data"], "yaml").read_text("utf-8"))

    def test_subtitles(self):
        for ext in ("vtt", "ass", "srt"):
            source = self.m["subs"] if ext != "srt" else subtitles.convert(self.m["subs"], self.salt("i.vtt"))
            lines = subtitles.read(subtitles.convert(source, self.salt(f"x.{ext}")))
            self.assertEqual([l[0] for l in lines], [1.0, 6.0])
            self.assertIn("Second line\nin two pieces, André", lines[1][2])

    def test_maps(self):
        self.assertEqual(len(geo.read(self.m["places"])), 4)
        kml = geo.read(self.a(self.m["places"], "kmz"))
        self.assertEqual(kml[0]["properties"]["name"], "Sun & Moon")
        self.assertEqual(geo.read(self.a(self.m["places"], "gpx"))[1]["geometry"]["coordinates"][0], [0, 1, 5])

    def test_3d(self):
        original = models3d.read(self.m["tetra"])
        for ext in ("obj", "ply", "glb", "3mf"):
            v, f = models3d.read(self.a(self.m["tetra"], ext))
            self.assertEqual(len(f), 4, ext)
            np.testing.assert_allclose(np.ptp(v, axis=0), np.ptp(original[0], axis=0), atol=1e-4)

    def test_lithophane_is_a_closed_solid(self):
        for fn in (models3d.lithophane, models3d.relief):
            v, f = models3d.read(fn(self.m["photo"], self.salt(f"{fn.__name__}.stl"), points=60))
            edges = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
            direct_ones = set(map(tuple, edges.tolist()))
            self.assertEqual(len(direct_ones), len(edges), "repeated edges")
            self.assertTrue(all((b, a) in direct_ones for a, b in direct_ones), "there are gaps")
            t = v[f]
            volume = np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6
            self.assertGreater(volume, 0, "normals pointing inwards")

    def test_fonts(self):
        arial = Path(r"C:\Windows\Fonts\arial.ttf")
        woff2 = fonts.convert(arial, self.salt("a.woff2"))
        self.assertEqual(woff2.read_bytes()[:4], b"wOF2")
        self.assertEqual(fonts.convert(woff2, self.salt("back.ttf")).read_bytes()[:4], b"\0\1\0\0")
        woff = fonts.convert(arial, self.salt("a.woff"))
        fonts.convert(woff, self.salt("a.ttf"))
        fonts.sample(woff, self.salt("a.png"))
        fonts.web_package(arial, self.salt("a.zip"))
        otf = next(Path("libreoffice").rglob("*.otf"), None)
        if otf:
            ttf = fonts.convert(otf, self.salt("o.ttf"))
            fonts.sample(ttf, self.salt("o.png"))

    def test_files(self):
        inside = self.salt("folder")
        inside.mkdir()
        (inside / "ñ.txt").write_text("hello", encoding="utf-8")
        for ext in ("zip", "7z"):
            package = files.compress([inside, self.m["table"]], self.salt(f"p.{ext}"))
            outside = files.extract(package, self.salt(f"outside_{ext}"))
            self.assertEqual((outside / inside.name / "ñ.txt").read_text("utf-8"), "hello")
        odd = self.salt("📷.zip")
        with zipfile.ZipFile(odd, "w") as z:
            z.writestr("中文/📷.txt", "hello")
        self.assertEqual((files.extract(odd, self.salt("odd")) / "中文" / "📷.txt").read_text("utf-8"), "hello")
        with zipfile.ZipFile(odd, "w") as z:
            z.writestr("a.txt", "hello")
        self.assertTrue((files.extract(odd, self.salt("odd2")) / "a.txt").is_file())
        with zipfile.ZipFile(odd, "w") as z:
            z.writestr("../📷escape_alidade.txt", "x")
        self.assertRaises(ConversionError, files.extract, odd, self.salt("cage2"))
        self.assertFalse((self.dir / "📷escape_alidade.txt").exists())
        again = files.extract(files.compress([odd, odd], self.salt("p2.7z")), self.salt("odd3"))
        self.assertEqual({p.name for p in again.iterdir()}, {odd.name, f"{odd.stem} (2).zip"})
        bad_item = self.salt("bad.zip")
        with zipfile.ZipFile(bad_item, "w") as z:
            z.writestr("../../escape_alidade.txt", "x")
        try:
            files.extract(bad_item, self.salt("cage"))
        except ConversionError:
            pass
        self.assertFalse((self.dir.parent / "escape_alidade.txt").exists())
        self.assertEqual(len(files.fingerprint([self.m["table"]], self.salt("h.sha256")).read_text().split()[0]), 64)
        folder = self.salt("whole folder")
        (folder / "in").mkdir(parents=True)
        (folder / "in" / "a.txt").write_text("a")
        self.assertRegex(files.fingerprint([folder], self.salt("f.sha256")).read_text(), rf"^[0-9a-f]{{64}} \*{folder.name}/in/a.txt\n$")


@unittest.skipUnless(find_ffmpeg(Config()), "without FFmpeg")
class Media(Base):
    media = True

    def _all_ones(self, works):
        with ThreadPoolExecutor(3) as group:
            futures = {n: group.submit(t) for n, t in works.items()}
        for name, future in futures.items():
            with self.subTest(name):
                self.assertGreater(future.result().stat().st_size, 0)
        return futures

    def test_formats(self):
        v, w, g = self.m["video"], self.m["voice"], self.m["anim"]
        self._all_ones({f"{o.stem}-{d.value}": lambda o=o, d=d: self.a(o, d.value)
                     for o, ds in ((v, TARGETS_BY_SOURCE[Format.MP4]), (w, TARGETS_BY_SOURCE[Format.WAV]),
                                   (g, [Format.MP4, Format.WEBM])) for d in ds})

    def test_difficult_sounds(self):
        s = self.salt
        tel = media.run_it(["-i", str(self.m["voice"]), "-ar", "8000", "-ac", "1"], s("tel.wav"))
        high = media.run_it(["-i", str(self.m["voice"]), "-ar", "96000", "-ac", "2"], s("high.flac"))
        cine = media.run_it(["-i", str(self.m["video"]), "-c:v", "copy", "-c:a", "ac3", "-ac", "6"], s("cine.mkv"))
        serious = media.run_it(["-i", str(self.m["video"]), "-c:v", "copy", "-c:a", "aac", "-ar", "22050", "-ac", "1"], s("low.mp4"))
        works = {f"{o.stem}-{d}": lambda o=o, d=d: self.a(o, d) for o in (tel, high, cine) for d in ("ogg", "opus", "wma", "mp3")}
        works |= {f"{o.stem}-{d}": lambda o=o, d=d: self.a(o, d) for o in (cine, serious) for d in ("webm", "mpeg", "wmv", "avi", "3gp")}
        works |= {f"ogg-{k}": lambda k=k: media.audio(tel, s(f"{k}.ogg"), k) for k in (320, 64)}
        self._all_ones(works)
        muted = media.mute_it(self.m["video"], s("muted.mp4"))
        for d in ("wav", "mp3", "opus"):
            r = convert(Request(muted, s(f"nothing.{d}"), Format.MP4, Format(d)), Config())
            self.assertEqual(r.error, "The file has no sound.")

    def test_effects(self):
        v, w, s = self.m["video"], self.m["voice"], self.salt
        r = self._all_ones({
            "720": lambda: media.video_height(v, s("720.mp4"), 240),
            "vertical": lambda: media.vertical(v, s("vert.mp4")),
            "boomerang": lambda: media.boomerang(v, s("boom.mp4"), 1),
            "x2": lambda: media.velocity(v, s("x2.mp4")),
            "muted": lambda: media.mute_it(v, s("muted.mp4")),
            "estable": lambda: media.stabilize(v, s("est.mp4")),
            "sheet": lambda: media.contact_sheet(v, s("sheet.png")),
            "script": lambda: media.pdf_script(v, s("script.pdf")),
            "silences": lambda: media.remove_silences(w, s("sil.wav")),
            "normalize": lambda: media.normalize(w, s("norm.mp3")),
            "nightcore": lambda: media.nightcore(w, s("night.mp3")),
            "slow": lambda: media.slowed_reverb(w, s("slow.mp3")),
            "tone": lambda: media.iphone_tone(w, s("ringtone.m4r")),
            "espectro": lambda: media.spectrogram(w, s("esp.png")),
            "audiogram": lambda: media.audiogram(w, s("wave.mp4")),
            "merge": lambda: media.merge_audio([w, w], s("joined.mp3")),
        })
        self.assertAlmostEqual(media.Info(r["x2"].result()).duration, 1.5, delta=0.2)
        self.assertLess(media.Info(r["silences"].result()).duration, 3.0)
        self.assertAlmostEqual(media.Info(r["merge"].result()).duration, 8, delta=0.3)
        self.assertFalse(media.Info(r["muted"].result()).audio)
        i = media.Info(r["vertical"].result())
        self.assertEqual((i.width, i.height), (1080, 1920))

    def test_does_not_grow_a_video_that_already_fits(self):
        with self.assertRaises(NoChanges):
            media.video_size(self.m["video"], self.salt("same.mp4"), 10)
        mkv = self.salt("v.mkv")
        media.run_it(["-i", str(self.m["video"]), "-c", "copy"], mkv, 3)
        d = media.video_size(mkv, self.salt("fits.mp4"), 100)
        self.assertLess(d.stat().st_size, mkv.stat().st_size * 1.5)

    def test_size_limit_and_progress(self):
        advances = []
        with Task(advances.append):
            d = media.video_size(self.m["video"], self.salt("peq.mp4"), 0.12)
        self.assertLessEqual(d.stat().st_size, 120_000)
        self.assertTrue(advances and max(advances) > 0.9)

    def test_cancel(self):
        task = Task()
        threading.Timer(0.6, task.cancel).start()
        start = time.monotonic()
        with task, self.assertRaises(Cancelled):
            media.run_it(["-f", "lavfi", "-i", "testsrc2=s=1920x1080:d=600", "-c:v", "libx264"], self.salt("c.mp4"), 600)
        self.assertLess(time.monotonic() - start, 5)


class Office(Base):
    @unittest.skipUnless(converters.locate_libreoffice(), "without LibreOffice")
    def test_several_documents_together(self):
        one, another = self.dir / "one", self.dir / "another"
        one.mkdir()
        another.mkdir()
        docs = [one / "a.txt", one / "b.txt", another / "a.txt", one / "broken.docx"]
        for i, d in enumerate(docs):
            d.write_text(f"Document {i}", "utf-8")
        docs[3].write_bytes(b"PK\x03\x04broken")
        with unittest.mock.patch.object(converters, "_launch_libreoffice", side_effect=converters._launch_libreoffice) as launches:
            action = next(a for a in actions_for(docs[:1], Config()) if a.id == "pdf")
            r = Work(action, None, docs, Config()).run_it()
        self.assertEqual([o.name for o, _ in r.errors], ["broken.docx"])
        for i, (source, output) in enumerate(r.outputs):
            self.assertEqual(source, docs[i])
            with pymupdf.open(output) as d:
                self.assertIn(f"Document {i}", d[0].get_text())
        self.assertLessEqual(launches.call_count, 4)

    @unittest.skipUnless(converters.locate_libreoffice(), "without LibreOffice")
    def test_libreoffice_first_run(self):
        saved, profile = self.dir / "saved", self.dir / "profile"
        with unittest.mock.patch.object(converters, "_SAVED_PROFILE", saved), \
                unittest.mock.patch.object(converters, "_libreoffice_profile", return_value=profile):
            seen = []
            (self.dir / "a.txt").write_text("Alidade", "utf-8")
            request = Request(self.dir / "a.txt", self.dir / "a.pdf", Format.TXT, Format.PDF)
            thread = threading.Thread(target=converters.convert_with_libreoffice, args=(request,))
            thread.start()
            while thread.is_alive():
                seen.append(converters.libreoffice_first_run())
                time.sleep(0.05)
            self.assertIn(True, seen)
            self.assertFalse(converters.libreoffice_first_run())
            self.assertTrue((saved / "mark.txt").is_file())

    @unittest.skipUnless(converters.locate_libreoffice(), "without LibreOffice")
    def test_diagrams(self):
        from tests.samples import visio

        path = self.salt("plan.vsdx")
        visio(path)
        with pymupdf.open(self.a(path, "pdf")) as d:
            self.assertIn("Pump station", d[0].get_text())
            self.assertTrue(d[0].get_drawings())
        self.a(path, "png")

    @unittest.skipUnless(converters.locate_libreoffice(), "without LibreOffice")
    def test_libreoffice(self):
        docx = self.a(self.m["doc"], "docx")
        with pymupdf.open(self.a(docx, "pdf")) as d:
            self.assertIn("Chapter", d[0].get_text())
        self.a(self.m["table"], "ods")

    @unittest.skipUnless(converters.locate_libreoffice(), "without LibreOffice")
    def test_txt_keeps_accents_in_any_encoding(self):
        for n, encoding in enumerate(("utf-8", "utf-8-sig", "cp1252", "utf-16")):
            with self.subTest(encoding):
                txt = self.salt(f"{n}.txt")
                txt.write_text("The café's crème brûlée, André", encoding=encoding)
                with pymupdf.open(self.a(txt, "pdf")) as d:
                    self.assertIn("The café's crème brûlée, André", d[0].get_text())
                self.assertIn("crème brûlée", self.a(txt, "html").read_text(encoding="utf-8"))

    @unittest.skipUnless(find_pandoc(Config()), "without Pandoc")
    def test_rtf_carries_its_header(self):
        self.assertTrue(self.a(self.m["note"], "rtf").read_bytes().startswith(b"{\\rtf1"))

    def test_docx_from_word_xml(self):
        import docx

        ns = "http://schemas.microsoft.com/office/2006/xmlPackage"
        source = self.salt("base.docx")
        document = docx.Document()
        document.add_paragraph("Café and façade")
        document.save(source)
        parts = []
        with zipfile.ZipFile(source) as z:
            kinds = z.read("[Content_Types].xml").decode()
            for name in z.namelist():
                if name == "[Content_Types].xml":
                    continue
                mark = re.search(rf'PartName="/{re.escape(name)}" ContentType="([^"]+)"', kinds)
                kind = mark[1] if mark else "application/vnd.openxmlformats-package.relationships+xml" if name.endswith(".rels") else "image/jpeg"
                if name.endswith((".xml", ".rels")):
                    body = "<pkg:xmlData>" + re.sub(r"<\?xml.*?\?>", "", z.read(name).decode()) + "</pkg:xmlData>"
                else:
                    body = "<pkg:binaryData>" + base64.b64encode(z.read(name)).decode() + "</pkg:binaryData>"
                parts.append(f'<pkg:part pkg:name="/{name}" pkg:contentType="{kind}">{body}</pkg:part>')
        xml, target = self.salt("w.xml"), self.salt("w.docx")
        xml.write_text(f'<?xml version="1.0" encoding="UTF-8"?><pkg:package xmlns:pkg="{ns}">{"".join(parts)}</pkg:package>', encoding="utf-8")
        _docx_from_xml(xml, target)
        self.assertEqual(docx.Document(target).paragraphs[0].text, "Café and façade")
        self.assertFalse(xml.exists())

    def test_without_libreoffice_offers_what_office_can_do(self):
        with unittest.mock.patch("alidade.converters._has_program", side_effect=lambda p: p == "Word"):
            are_missing = {a.id: a.engine_missing for a in actions_for([self.salt("a.docx")], Config(), {"internal"}) if a.engine == "libreoffice"}
            self.assertEqual({are_missing[f] for f in ("pdf", "txt", "odt", "rtf", "jpg")}, {False})
            sheet = {a.id: a.engine_missing for a in actions_for([self.salt("a.xls")], Config(), {"internal"}) if a.engine == "libreoffice"}
            self.assertTrue(all(sheet.values()))


if __name__ == "__main__":
    unittest.main()
