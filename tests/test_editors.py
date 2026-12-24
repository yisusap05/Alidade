import io
import os
import tempfile
import unittest
import unittest.mock
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pymupdf
from PIL import Image, ImageDraw, ImageFont
from PySide6.QtCore import QPointF, QPoint, Qt
from PySide6.QtTest import QTest

from alidade.actions import actions_for
from alidade.config import Config
from alidade.tools import signature, photo, media, private, duplicates, raw_develop
from alidade.converters import find_ffmpeg
from alidade.processes import ConversionError
from tests.samples import create, dng

ARIAL = r"C:\Windows\Fonts\arial.ttf"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def pdf(self, texts, turn=0) -> Path:
        with pymupdf.open() as d:
            for text in texts:
                p = d.new_page()
                p.insert_text((60, 100), text, fontsize=12)
                p.set_rotation(turn)
            d.set_metadata({"author": "Ana Secret"})
            d.save(self.dir / "doc.pdf")
        return self.dir / "doc.pdf"


class Private(Base):
    def test_recognizes_data_without_false_hits(self):
        def kinds(text):
            text_line, x = [], 0
            for word in text.split():
                text_line.append((word, x, 0, x + 10, 10))
                x += 12
            return [t for t, *_ in private.search([[text_line]], set(private.NAMES))]

        for text, wait_time in {
            "Write to ana.lopez@mail.es today": ["email"], "IBAN ES91 2100 0418 4502 0005 1332": ["account"],
            "Card 4111 1111 1111 1111": ["card"], "DNI 12345678Z": ["document"], "NIE X1234567L": ["document"],
            "ID 001-1234567-8": ["document"], "Tel. +34 612 345 678": ["phone_number"], "Llama al (809) 555-1234": ["phone_number"],
            "Date 05/03/2026": [], "Total 1.234,56 euros": [], "Order 12345678A": [], "Year 2026 and 1.500.000 people": [],
        }.items():
            with self.subTest(text):
                self.assertEqual(kinds(text), wait_time)

    def test_pdf_redaction_really_deletes(self):
        for turn in (0, 90):
            with self.subTest(turn=turn):
                path = self.pdf(["My email is ana@mail.es and done"], turn)
                (_t, n, box), = private.search(private.words_of(path), {"email"})
                output = private.redact_pdf(path, self.dir / "t.pdf", {n: [box]})
                with pymupdf.open(output) as d:
                    text = d[0].get_text()
                    self.assertNotIn("ana@", text)
                    self.assertIn("My email is", text)
                    self.assertIn("and done", text)
                    self.assertFalse(d.metadata["author"])
                    everything = b"".join(d.xref_stream(x) or b"" for x in range(1, d.xref_length()) if d.xref_is_stream(x))
                self.assertNotIn(b"ana@", everything)

    def test_image(self):
        photo = Image.new("RGB", (900, 300), "white")
        ImageDraw.Draw(photo).text((40, 100), "Ring me 612 345 678 now", font=ImageFont.truetype(ARIAL, 44), fill="black")
        exif = photo.getexif()
        exif[271] = "Camera"
        photo.save(self.dir / "f.jpg", exif=exif)
        pages = private.words_of(self.dir / "f.jpg")
        located_files = private.search(pages, {"phone_number"})
        self.assertEqual(len(located_files), 1)
        x0, y0, x1, y1 = located_files[0][2]
        self.assertTrue(200 < x0 < 260 and 440 < x1 < 540 and 90 < y0 < 125, located_files)
        for mode_name in ("black", "pixel", "blur_background"):
            output = private.redact_image(self.dir / "f.jpg", self.dir / f"{mode_name}.jpg", [located_files[0][2]], mode_name)
            with Image.open(output) as i:
                self.assertEqual(len(i.getexif()), 0)
                inside = np.asarray(i.convert("L").crop([int(v) for v in located_files[0][2]]), float)
            self.assertLess(inside.std(), 40, mode_name)
        self.assertEqual(len(private.find_text(pages, "RING ME")), 1)
        with self.assertRaises(ConversionError):
            private.redact_image(self.dir / "f.jpg", self.dir / "n.jpg", [])

    def test_uncover_image(self):
        Image.effect_noise((300, 200), 60).convert("RGB").save(self.dir / "f.png")
        raw_data = (self.dir / "f.png").read_bytes()
        for ext in ("png", "jpg", "webp", "bmp", "tiff", "heic", "avif"):
            with self.subTest(ext):
                covered_one = private.redact_image(self.dir / "f.png", self.dir / f"f (redacted).{ext}", [(10, 10, 90, 60)], key="a password ñ")
                self.assertNotIn(raw_data[200:400], covered_one.read_bytes())
                with Image.open(covered_one) as i:
                    self.assertEqual(i.size, (300, 200))
                    self.assertLess(max(i.convert("RGB").getpixel((50, 30))), 40)
                self.assertEqual(private.seal(covered_one)[0], "png")
                with self.assertRaisesRegex(ConversionError, "isn't the password"):
                    private.original(covered_one, "another password")
                outside = private.uncover(covered_one, self.dir / "x.tmp", "a password ñ")
                self.assertEqual((outside.name, outside.read_bytes()), ("f (unredacted).png", raw_data))

    def test_uncover_pdf(self):
        path = self.pdf(["My email is ana@mail.es and done"])
        (_t, n, box), = private.search(private.words_of(path), {"email"})
        covered = private.redact_pdf(path, self.dir / "doc (redacted).pdf", {n: [box]}, key="long password")
        with pymupdf.open(covered) as d:
            self.assertFalse(d.is_repaired)
            self.assertNotIn("ana@", d[0].get_text())
            everything = b"".join(d.xref_stream(x) or b"" for x in range(1, d.xref_length()) if d.xref_is_stream(x))
        self.assertNotIn(b"ana@", everything + covered.read_bytes())
        self.assertNotIn(b"Ana Secret", everything + covered.read_bytes())
        outside = private.uncover(covered, self.dir / "x.pdf", "long password")
        self.assertEqual(outside.read_bytes(), path.read_bytes())
        another = private.redact_pdf(covered, self.dir / "without.pdf", {0: [(0, 0, 20, 20)]})
        with pymupdf.open(another) as d:
            self.assertEqual(d.embfile_count(), 0)
        self.assertIsNone(private.seal(another))
        with self.assertRaisesRegex(ConversionError, "without a password"):
            private.original(another, "long password")

    def test_uncover_only_shows_for_redacted_files(self):
        path = self.pdf(["hello"])
        ids = lambda r: [a.id for a in actions_for([r], Config())]
        self.assertNotIn("pdf-uncover", ids(path))
        self.assertIn("pdf-uncover", ids(private.redact_pdf(path, self.dir / "another name.pdf", {0: [(0, 0, 9, 9)]}, key="12345678")))
        self.assertIn("pdf-uncover", ids(private.redact_pdf(path, self.dir / "doc (redacted).pdf", {0: [(0, 0, 9, 9)]})))
        (self.dir / "bad.png").write_bytes(b"x" * 99 + b"\n%ALIDADE-SEAL exe      000000000010\n")
        self.assertIsNone(private.seal(self.dir / "bad.png"))

    def test_faces_without_faces(self):
        self.assertEqual(private.faces(Image.new("RGB", (400, 300), "white")), [])


class Signature(Base):
    def test_signature_photo(self):
        paper = Image.fromarray(np.tile(np.linspace(200, 235, 400, dtype=np.uint8), (200, 1))).convert("RGB")
        ImageDraw.Draw(paper).line([(100, 120), (180, 60), (260, 140)], fill=(20, 20, 90), width=6)
        clean_one = signature.prepare(paper)
        self.assertLess(clean_one.width, 180)
        alpha = np.asarray(clean_one)[..., 3]
        self.assertEqual((alpha.min(), alpha.max()), (0, 255))
        with self.assertRaises(ConversionError):
            signature.prepare(Image.new("RGB", (50, 50), "white"))

    def test_sign(self):
        seal = signature.png(Image.new("RGBA", (200, 100), (0, 0, 200, 255)))
        for turn in (0, 90, 180, 270):
            with self.subTest(turn=turn):
                path = self.pdf(["one", "two", "three"], turn)
                signature.sign(path, self.dir / "f.pdf", [{"page": 1, "box": (300, 400, 400, 450), "png": seal}])
                with pymupdf.open(self.dir / "f.pdf") as d:
                    self.assertEqual([len(p.get_images()) for p in d], [0, 1, 0])
                    map_view = d[1].get_pixmap()
                    blue = np.frombuffer(map_view.samples, np.uint8).reshape(map_view.h, map_view.w, 3)
                    ys, xs = np.nonzero((blue[..., 2] > 150) & (blue[..., 0] < 60))
                self.assertTrue(np.allclose((xs.min(), ys.min(), xs.max() + 1, ys.max() + 1), (300, 400, 400, 450), atol=2))
        signature.sign(path, self.dir / "g.pdf", [{"page": -1, "box": (10, 10, 60, 40), "png": seal}])
        with pymupdf.open(self.dir / "g.pdf") as d:
            self.assertEqual(len({p.get_images()[0][0] for p in d}), 1)


class RawDevelop(Base):
    def test_adjustments(self):
        Image.new("RGB", (60, 40), (100, 120, 140)).save(self.dir / "a.png")
        base = raw_develop.read(self.dir / "a.png")

        def color(**a):
            return raw_develop.apply(base, raw_develop.Settings(**a))[20, 30].astype(int)

        self.assertTrue(np.allclose(color(), (100, 120, 140), atol=1))
        self.assertTrue((color(exposure=1) > color()).all())
        self.assertGreater(color(temperature=50)[0], 100)
        self.assertLess(color(temperature=50)[2], 140)
        self.assertEqual(np.ptp(color(saturation=-100)), 0)
        self.assertGreater(color(shadows=80).sum(), color().sum())

    def test_raw_and_transparency(self):
        def develop(source, target, **light_level):
            return photo.save(source, target, photo.EditState(light_level=raw_develop.Settings(**light_level)).as_dict())

        output = develop(dng(self.dir / "c.dng"), self.dir / "c.jpg", exposure=0.3)
        with Image.open(output) as i:
            left, right = i.getpixel((40, 100)), i.getpixel((280, 100))
        self.assertGreater(left[0], left[2])
        self.assertGreater(right[2], right[0])
        Image.new("RGBA", (20, 20), (200, 0, 0, 90)).save(self.dir / "t.png")
        with Image.open(develop(self.dir / "t.png", self.dir / "u.png", contrast=20)) as i:
            self.assertEqual(i.getpixel((5, 5))[3], 90)


class Duplicates(Base):
    def test_groups(self):
        random_source = np.random.default_rng(3)

        def photo(color_seed):
            small_one = Image.fromarray(random_source.integers(0, 255, (6, 8, 3), np.uint8))
            return small_one.resize((800, 600), Image.Resampling.BICUBIC)

        a, b = photo(1), photo(2)
        sub = self.dir / "sub"
        sub.mkdir()
        a.save(self.dir / "a.png")
        a.resize((400, 300)).save(sub / "a small.jpg", quality=60)
        a.save(self.dir / "a.webp", quality=70)
        b.save(self.dir / "b.jpg")
        Image.new("RGB", (300, 200), "white").save(self.dir / "white.png")
        Image.new("RGB", (300, 200), "navy").save(self.dir / "blue.png")
        (self.dir / "rota.jpg").write_bytes(b"nothing")
        groups, glances = duplicates.search([self.dir])
        self.assertEqual(glances, 7)
        self.assertEqual([[f.path.name for f in g] for g in groups], [["a.png", "a.webp", "a small.jpg"]])
        self.assertTrue(duplicates.thumbnail(self.dir / "a.png").startswith(b"\xff\xd8"))


@unittest.skipUnless(find_ffmpeg(Config()), "without FFmpeg")
class Trim(Base):
    def test_trim(self):
        m = create(self.dir, True)
        total = media.Info(m["video"]).duration
        for ext, exact in (("mp4", True), ("mp4", False)):
            output = media.trim(m["video"], self.dir / f"r{exact}.{ext}", 0.5, 1.5, exact)
            length = media.Info(output).duration
            self.assertLess(abs(length - 1), 0.12 if exact else 1.1)
        self.assertLess(abs(media.Info(media.trim(m["voice"], self.dir / f"v{m['voice'].suffix}", 0.2, 0.8)).duration - 0.6), 0.12)
        with self.assertRaises(ConversionError):
            media.trim(m["video"], self.dir / "x.mp4", total + 5, total + 9)
        for key in ("video", "voice"):
            with Image.open(media.strip_view(m[key], self.dir / f"{key}-t.png")) as i:
                self.assertEqual(i.height, 64)


class Windows(Base):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def wait(self, ready, seconds=20):
        import time

        end = time.monotonic() + seconds
        while not ready() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(ready())

    def save(self, editor) -> Path:
        from alidade.actions import Work

        received = []
        editor.ready.connect(lambda *a: received.append(a))
        editor.button.click()
        self.assertEqual(len(received), 1, editor.note.text())
        action, variant, paths = received[0]
        r = Work(action, variant, paths, Config()).run_it()
        self.assertEqual(r.errors, [])
        return r.outputs[0][1]

    def drag_item(self, canvas, a, b):
        def point(x, y):
            m, e = canvas.frame, canvas.scale
            return QPoint(round(m.x() + x * e), round(m.y() + y * e))

        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point(*a))
        QTest.mouseMove(canvas, point((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
        QTest.mouseMove(canvas, point(*b))
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point(*b))

    def test_redact_image_with_the_mouse(self):
        from alidade.ui.editors import create as open_item

        Image.new("RGB", (400, 300), "white").save(self.dir / "f.png")
        e = open_item("redact", [self.dir / "f.png"], Config())
        e.show()
        self.wait(lambda: e.canvas.map_view is not None)
        self.assertFalse(e.button.isEnabled())
        self.drag_item(e.canvas, (100, 100), (200, 150))
        self.assertEqual(len(e.areas[0]), 1)
        self.drag_item(e.canvas, (150, 125), (250, 125))
        self.drag_item(e.canvas, (20, 20), (20, 20))
        self.assertEqual(len(e.areas[0]), 1)
        with Image.open(self.save(e)) as i:
            self.assertEqual((i.getpixel((110, 125)), i.getpixel((280, 125))), ((255, 255, 255), (0, 0, 0)))

    def test_redact_with_password_and_uncover(self):
        from alidade.ui.editors import create as open_item

        path = self.pdf(["Email ana@mail.es"])
        e = open_item("redact", [path], Config())
        e.show()
        self.wait(lambda: e.canvas.map_view is not None)
        self.assertFalse(e.key.isVisible())
        e.search.click()
        self.wait(lambda: e.search.isEnabled())
        e.with_password.setChecked(True)
        for one, another, notice in (("short", "short", "at least"), ("a password", "another password", "don't match")):
            e.key.setText(one)
            e.key2.setText(another)
            e.button.click()
            self.assertIn(notice, e.note.text())
        e.key2.setText("a password")
        covered = self.save(e)
        self.assertEqual(covered.name, "doc (redacted).pdf")

        d = open_item("uncover", [covered], Config())
        d.show()
        self.wait(lambda: d.canvas.map_view is not None)
        self.assertFalse(d.button.isEnabled())
        d.key.setText("bad")
        d.button.click()
        self.wait(lambda: "isn't the password" in d.note.text())
        received = []
        d.ready.connect(lambda *a: received.append(a))
        d.key.setText("a password")
        d.button.click()
        self.wait(lambda: received)
        from alidade.actions import Work

        r = Work(*received[0][:2], received[0][2], Config()).run_it()
        self.assertEqual([x[1].name for x in r.outputs], ["doc (unredacted).pdf"], r.errors)
        self.assertEqual(r.outputs[0][1].read_bytes(), path.read_bytes())

    def test_uncover_without_password_leads_to_original(self):
        from alidade.ui.editors import create as open_item

        path = self.pdf(["hello"])
        covered = private.redact_pdf(path, self.dir / "doc (redacted).pdf", {0: [(0, 0, 9, 9)]})
        d = open_item("uncover", [covered], Config())
        self.assertEqual((d.previous, d.button.isEnabled()), (path, True))
        d.close()
        path.unlink()
        d = open_item("uncover", [covered], Config())
        self.assertEqual((d.previous, d.button.isEnabled()), (None, False))
        d.close()

    def test_redact_pdf_by_search(self):
        from alidade.ui.editors import create as open_item

        e = open_item("redact", [self.pdf(["Email ana@mail.es", "nothing", "Again ana@mail.es and Ana Pérez"])], Config())
        e.show()
        self.wait(lambda: e.canvas.map_view is not None)
        e.search.click()
        self.wait(lambda: e.search.isEnabled())
        self.assertEqual({n: len(z) for n, z in e.areas.items() if z}, {0: 1, 2: 1})
        e.text.setText("ana pérez")
        e.button_text.click()
        self.wait(lambda: e.search.isEnabled())
        with pymupdf.open(self.save(e)) as d:
            self.assertNotRegex("".join(p.get_text() for p in d), "@|Pérez")

    def test_sign(self):
        from alidade.ui.editors import create as open_item
        from alidade.ui.editors import sign

        with unittest.mock.patch.object(sign, "_SAVED_ONE", self.dir / "signature.png"):
            e = open_item("sign", [self.pdf(["one", "two"])], Config())
            e.show()
            self.wait(lambda: e.canvas.map_view is not None)
            self.assertEqual(e.page, 1)
            e.name.setText("Ana")
            e._write("Ana")
            e.remember.setChecked(True)
            self.assertTrue((self.dir / "signature.png").exists())
            e.remember.setChecked(False)
            self.assertFalse((self.dir / "signature.png").exists())
            e.place.click()
            e._put_text()
            e.all_ones.setChecked(True)
            with pymupdf.open(self.save(e)) as d:
                self.assertEqual([len(p.get_images()) for p in d], [1, 2])

    def test_adjust(self):
        from alidade.ui.editors import create as open_item

        Image.new("RGB", (400, 300), (90, 90, 90)).save(self.dir / "f.jpg")
        e = open_item("studio", [self.dir / "f.jpg"], Config())
        e.show()
        self.wait(lambda: e.canvas_area.map_view is not None)
        e.controls["exposure"][0].setValue(5)
        e.controls["exposure"][0].setValue(10)
        with Image.open(self.save(e)) as i:
            self.assertGreater(i.getpixel((50, 50))[0], 115)

    def _mouse(self, canvas_area, *points, button=Qt.MouseButton.LeftButton):
        q = [canvas_area.to_screen(*p).toPoint() for p in points]
        QTest.mousePress(canvas_area, button, pos=q[0])
        for p in q[1:]:
            QTest.mouseMove(canvas_area, p)
        QTest.mouseRelease(canvas_area, button, pos=q[-1])

    def test_studio(self):
        from alidade.ui.editors import create as open_item

        im = Image.new("RGB", (800, 600), (90, 90, 90))
        ImageDraw.Draw(im).rectangle((0, 0, 199, 149), fill=(0, 0, 255))
        im.save(self.dir / "f.png")
        e = open_item("studio", [self.dir / "f.png"], Config())
        e.show()
        self.wait(lambda: e.canvas_area.map_view is not None)
        self._mouse(e.canvas_area, (0.0, 0.0), (0.2, 0.2), (0.5, 0.5))
        self.assertTrue(np.allclose(e.edit_state.shape.crop, (0.5, 0.5, 1, 1), atol=0.01), e.edit_state.shape.crop)
        e.undo.click()
        self.assertEqual(e.edit_state, photo.EditState())
        e.redo.click()
        e.undo.click()
        e.ratio.setCurrentIndex(e.ratio.findText("Square 1:1"))
        x0, y0, x1, y1 = e.edit_state.shape.crop
        self.assertAlmostEqual((x1 - x0) * 800, (y1 - y0) * 600, delta=1)
        self._mouse(e.canvas_area, (x1, y1), (x1 - 0.2, y1 - 0.1))
        x0, y0, x1, y1 = e.edit_state.shape.crop
        self.assertAlmostEqual((x1 - x0) * 800, (y1 - y0) * 600, delta=1)
        e.ratio.setCurrentIndex(0)
        e._cropped((0.0, 0.0, 1.0, 1.0), True)
        e.modes.button(2).click()
        self._mouse(e.canvas_area, (0.125, 0.125), (0.4, 0.4), (0.5, 0.5))
        self.assertEqual([t.kind for t in e.edit_state.strokes], ["arrow"])
        self._mouse(e.canvas_area, (0.5, 0.5), (0.7, 0.5))
        self.assertAlmostEqual(e.edit_state.strokes[0].points[1][0], 0.7, delta=0.01)
        e._util("number")
        self._mouse(e.canvas_area, (0.125, 0.7))
        self._mouse(e.canvas_area, (0.3, 0.8))
        self.assertEqual([t.text for t in e.edit_state.strokes], ["", "1", "2"])
        e._util("choose")
        self._mouse(e.canvas_area, (0.3, 0.8), (0.4, 0.9))
        self.assertAlmostEqual(e.edit_state.strokes[2].points[0][0], 0.4, delta=0.01)
        QTest.keyClick(e.canvas_area, Qt.Key.Key_Delete)
        self.assertEqual(len(e.edit_state.strokes), 2)
        e._util("text")
        self._mouse(e.canvas_area, (0.5, 0.2))
        QTest.keyClicks(e._entry, "Pier 4")
        QTest.keyClick(e._entry, Qt.Key.Key_Escape)
        self.assertEqual(e.edit_state.strokes[-1].text, "Pier 4")
        e.modes.button(0).click()
        e._rotate(1)
        self.assertTrue(np.allclose(e.edit_state.strokes[0].points[0], (0.875, 0.125), atol=0.01))
        before = e.edit_state
        e._flip()
        e._flip()
        self.assertEqual(e.edit_state.shape, before.shape)
        with Image.open(self.save(e)) as i:
            self.assertEqual(i.size, (600, 800))
            self.assertEqual(i.getpixel((595, 5)), (0, 0, 255))

    def test_studio_circle(self):
        from alidade.ui.editors import create as open_item

        Image.new("RGB", (800, 600), (90, 90, 90)).save(self.dir / "f.jpg")
        e = open_item("studio", [self.dir / "f.jpg"], Config())
        e.show()
        self.wait(lambda: e.canvas_area.map_view is not None)
        e.ratio.setCurrentIndex(e.ratio.findText("Circle"))
        self.assertTrue(e.edit_state.shape.is_round)
        self.assertEqual(e.fmt.currentData(), "png")
        self.assertIn("see-through", e.note.text())
        e.undo.click()
        self.assertEqual((e.edit_state, e.ratio.currentText(), e.fmt.currentData()), (photo.EditState(), "Free", "jpg"))
        e.redo.click()
        self.assertEqual((e.ratio.currentText(), e.fmt.currentData(), e.canvas_area.ratio), ("Circle", "png", 1.0))
        x0, y0, x1, y1 = e.edit_state.shape.crop
        self._mouse(e.canvas_area, (x1, y1), (x1 - 0.2, y1 - 0.1))
        e.modes.button(1).click()
        e.grab()
        with Image.open(self.save(e)) as i:
            self.assertEqual((i.width, i.getpixel((0, 0))[3], i.getpixel((i.width // 2, i.height // 2))[3]), (i.height, 0, 255))

    def test_zoom_when_signing(self):
        from alidade.ui.editors import create as open_item

        with unittest.mock.patch("alidade.ui.editors.sign._SAVED_ONE", self.dir / "signature.png"):
            e = open_item("sign", [self.pdf(["one"])], Config())
            e.show()
            c = e.canvas
            self.wait(lambda: c.map_view is not None)
            whole = c.frame
            self.assertAlmostEqual(whole.center().x(), c.width() / 2, delta=1)
            under = QPointF(whole.x() + whole.width() * 0.7, whole.y() + whole.height() * 0.8)
            before = c.to_image(under)
            c.zoom_to(4, under)
            self.assertAlmostEqual(c.frame.width(), whole.width() * 4, delta=1)
            self.assertLess((c.to_image(under) - before).manhattanLength(), 2)
            for _ in range(3):
                QTest.mousePress(c, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
                QTest.mouseMove(c, QPoint(c.width() - 5, c.height() - 5))
                QTest.mouseRelease(c, Qt.MouseButton.LeftButton, pos=QPoint(c.width() - 5, c.height() - 5))
            self.assertAlmostEqual(c.frame.y(), 0, delta=1)
            e._write("Ana")
            e.place.click()
            box = c.to_screen(c.areas[0].box)
            self.assertTrue(c.rect().toRectF().contains(box.center()), box)
            before = c.areas[0].box.topLeft()
            QTest.mousePress(c, Qt.MouseButton.LeftButton, pos=box.center().toPoint())
            QTest.mouseMove(c, box.center().toPoint() + QPoint(40, 0))
            QTest.mouseRelease(c, Qt.MouseButton.LeftButton, pos=box.center().toPoint() + QPoint(40, 0))
            self.assertAlmostEqual((c.areas[0].box.topLeft() - before).x(), 40 / c.scale, delta=2)
            QTest.keyClick(c, Qt.Key.Key_0)
            self.assertEqual((c.zoom, c.frame), (1.0, whole))
            e.changes = False
            e.close()

    def test_fix_dates(self):
        from datetime import datetime

        from alidade.tools import details
        from alidade.ui.editors import create as open_item

        for n, when in enumerate(("2025:12:31 22:30:00", "2025:12:31 20:00:15", "")):
            im = Image.new("RGB", (60, 40), "gray")
            exif = im.getexif()
            if when:
                exif.get_ifd(0x8769)[0x9003] = when
            im.save(self.dir / f"{n}.jpg", exif=exif)
        e = open_item("dates", [self.dir / f"{n}.jpg" for n in range(3)], Config())
        e.show()
        self.wait(lambda: e.photos)
        self.assertEqual([p.name for p, _w in e.photos], ["1.jpg", "0.jpg", "2.jpg"])
        self.assertFalse(e.button.isEnabled())
        e.right_time.setText("nonsense")
        e.use_it.click()
        self.assertIn("Write the date like this", e.note.text())
        e.right_time.setText("2026-01-01 01:00:15")
        e.use_it.click()
        self.assertEqual((e.seconds, [e.table.item(n, 2).text() for n in range(3)]), (5 * 3600, ["2026-01-01 01:00:15", "2026-01-01 03:30:00", ""]))
        self.assertIn("2 photos will change", e.note.text())
        from alidade.actions import Work

        received = []
        e.ready.connect(lambda *a: received.append(a))
        e.button.click()
        r = Work(*received[0], Config()).run_it()
        self.assertEqual(r.errors, [])
        self.assertEqual([details.taken(o) for _s, o in r.outputs], [datetime(2026, 1, 1, 3, 30), datetime(2026, 1, 1, 1, 0, 15)])
        self.assertEqual(details.taken(self.dir / "0.jpg"), datetime(2025, 12, 31, 22, 30))

    def test_studio_paper(self):
        from alidade.ui.editors import create as open_item
        from tests.test_sheet import on_canvas

        Image.fromarray(on_canvas()[0]).save(self.dir / "p.jpg")
        e = open_item("studio", [self.dir / "p.jpg"], Config())
        e.show()
        self.wait(lambda: e.canvas_area.map_view is not None)
        e.fix_it.click()
        self._mouse(e.canvas_area, e.canvas_area.corners[0], (0.3, 0.3), e.canvas_area.corners[0])
        e.fix_it.click()
        self.assertTrue(e.edit_state.shape.corners)
        e.paper.setCurrentIndex(1)
        with Image.open(self.save(e)) as i:
            self.assertAlmostEqual(i.height / i.width, 1754 / 1240, delta=0.05)
            self.assertGreater(np.median(np.asarray(i)), 245)

    def test_details(self):
        from alidade.actions import Work
        from alidade.tools import details
        from alidade.ui.editors import create as open_item

        for n in (1, 2):
            Image.new("RGB", (80, 60)).save(self.dir / f"{n}.jpg")
            details.write(self.dir / f"{n}.jpg", self.dir / f"d{n}.jpg", {"title": f"Photo {n}", "author": "Ana", "text": "Same"})
        self.assertIn("details", [a.id for a in actions_for([self.dir / "d1.jpg", self.dir / "d2.jpg"], Config())])
        e = open_item("details", [self.dir / "d1.jpg", self.dir / "d2.jpg"], Config())
        e.show()
        self.wait(lambda: e.fields["author"].isEnabled())
        self.assertEqual((e.fields["title"].text(), e.fields["author"].text(), e.button.isEnabled()), ("", "Ana", False))
        QTest.keyClicks(e.fields["date_text"], "someday")
        received = []
        e.ready.connect(lambda *a: received.append(a))
        e.button.click()
        self.assertEqual(received, [])
        self.assertIn("2026-12-23", e.note.text())
        e.fields["date_text"].clear()
        QTest.keyClicks(e.fields["date_text"], "2026-01-02 03:04")
        e.button.click()
        action, variant, paths = received[0]
        r = Work(action, variant, paths, Config()).run_it()
        self.assertEqual(r.errors, [])
        for n, (_source, output) in enumerate(r.outputs, 1):
            fields = details.read(output)[0]
            self.assertEqual((fields["title"], fields["author"], fields["text"], fields["date_text"]), (f"Photo {n}", "Ana", "Same", "2026-01-02 03:04"))

    def test_map(self):
        import ezdxf

        from alidade.tools import coordinates, geo
        from alidade.ui.editors import create as open_item

        x, y = (float(v) for v in coordinates.utm(19).from_degrees(-69.9, 18.5))
        d = ezdxf.new(units=6)
        d.modelspace().add_line((x, y), (x + 100, y), dxfattribs={"layer": "AXIS"})
        d.modelspace().add_circle((x, y), 20, dxfattribs={"layer": "WELLS"})
        d.saveas(self.dir / "site.dxf")
        self.assertIn("pln-map", [a.id for a in actions_for([self.dir / "site.dxf"], Config())])
        c = Config()
        e = open_item("map_view", [self.dir / "site.dxf"], c)
        e.show()
        self.wait(lambda: e.layers.count() == 2)
        self.assertFalse(e.button.isEnabled())
        e.area_rect.setValue(19)
        self.assertIn("18.500", e.spot.text())
        e.layers.item(1).setCheckState(Qt.CheckState.Unchecked)
        with unittest.mock.patch.object(Config, "save"):
            output = self.save(e)
        self.assertEqual((c.map_zone, output.name), ("19N", "site (map).kmz"))
        line, = geo.read(output)
        self.assertTrue(np.allclose(line["geometry"]["coordinates"][0][:2], (-69.9, 18.5), atol=1e-8))
        (self.dir / "fieldbook.csv").write_text(f"1,{y},{x},12.5,BM\n2,{y + 100},{x},13,TREE\n")
        e = open_item("map_view", [self.dir / "fieldbook.csv"], c)
        e.show()
        self.wait(lambda: e.button.isEnabled())
        e.fmt.setCurrentIndex(e.fmt.findData("shp"))
        output = self.save(e)
        self.assertEqual(sorted(p.suffix for p in output.iterdir()), [".cpg", ".dbf", ".prj", ".shp", ".shx"])

    def test_organize(self):
        from alidade.ui.editors import create as open_item

        path = self.pdf([f"Page {n}" for n in range(1, 6)])
        e = open_item("organize", [path], Config())
        e.show()
        self.wait(lambda: len(e.grid.sheets) == 5)
        grid = e.grid
        grid.choose({0})
        e.delete_item()
        e.undo.click()
        self.assertEqual(len(e.grid.sheets), 5)
        grid.choose({1})
        e.delete_item()
        QTest.mousePress(grid, Qt.MouseButton.LeftButton, pos=grid.box(3).center().toPoint())
        for x in (0.7, 0.3, 0.05):
            c = grid.box(0)
            QTest.mouseMove(grid, QPoint(round(c.x() + c.width() * x), round(c.center().y())))
        QTest.mouseRelease(grid, Qt.MouseButton.LeftButton, pos=QPoint(round(c.x() + 4), round(c.center().y())))
        with pymupdf.open(self.save(e)) as d:
            self.assertEqual([p.get_text().strip() for p in d], ["Page 5", "Page 1", "Page 3", "Page 4"])

    @unittest.skipUnless(find_ffmpeg(Config()), "without FFmpeg")
    def test_trim(self):
        from alidade.ui.editors import create as open_item
        from alidade.ui.editors.trim import in_time, from_time

        self.assertEqual([in_time(t) for t in (0, 65.25, 3723.9, 59.97)], ["00:00.0", "01:05.2", "1:02:03.9", "01:00.0"])
        self.assertEqual([from_time(t) for t in ("1:05,2", "90", "1:0:1", "x", "-3")], [65.2, 90, 3601, None, None])
        m = create(self.dir, True)
        e = open_item("trim", [m["video"]], Config())
        e.show()
        self.wait(lambda: e.line.duration > 0 and e.line.strip_view is not None)
        e.fields["start"].setText("0,5")
        e._written("start")
        e._moved("end", 1.2)
        self.assertLess(abs(media.Info(self.save(e)).duration - 0.7), 0.12)

    def test_duplicates(self):
        from alidade.ui.editors import create as open_item
        from alidade.ui.editors import duplicates as window

        random_source = np.random.default_rng(5)
        a = Image.fromarray(random_source.integers(0, 255, (6, 8, 3), np.uint8)).resize((800, 600), Image.Resampling.BICUBIC)
        a.save(self.dir / "large.png")
        a.resize((300, 225)).save(self.dir / "small.jpg")
        e = open_item("duplicates", [self.dir], Config())
        e.show()
        self.wait(lambda: e.cards)
        deleted_ones = []
        with (unittest.mock.patch("alidade.ui.dialogs.ask", return_value=True),
              unittest.mock.patch.object(window.Duplicates, "_to_recycle_bin", staticmethod(lambda r: deleted_ones.append(r.name) or True))):
            e.button.click()
        self.assertEqual(deleted_ones, ["small.jpg"])
        self.assertFalse(e.button.isEnabled())
        e.close()


if __name__ == "__main__":
    unittest.main()
