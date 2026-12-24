import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np
import pymupdf
from PIL import Image, ImageDraw, ImageFont

from alidade.tools import sheet, text
from alidade.processes import NoChanges

TEXT = ["CONCRETE DELIVERY NOTE", "Project: Northern bridge, pier 4", "Mix strength 4000 psi and slump 5 inches", "Trucks 12 and total volume 96 cubic yards",
         "Approved by the site engineer"]


def paper(width=1240, height=1754) -> Image.Image:
    im = Image.new("RGB", (width, height), "white")
    d = ImageDraw.Draw(im)
    for i, line in enumerate(TEXT * 3):
        d.text((110, 130 + i * 95), line, font=ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 44), fill=(25, 25, 30))
    return im


def on_canvas(canvas_area=(92, 66, 48)) -> tuple[np.ndarray, np.ndarray]:
    sheet_ = np.asarray(paper())
    h, w = sheet_.shape[:2]
    t, r = np.radians(28), np.radians(5)
    turn = np.array([(1, 0, 0), (0, np.cos(t), -np.sin(t)), (0, np.sin(t), np.cos(t))]) @ np.array([(np.cos(r), -np.sin(r), 0), (np.sin(r), np.cos(r), 0), (0, 0, 1)])
    corners_ = np.array([(-w / 2, -h / 2, 0), (w / 2, -h / 2, 0), (w / 2, h / 2, 0), (-w / 2, h / 2, 0)]) @ turn.T + (0, 0, 2500)
    q = (corners_[:, :2] / corners_[:, 2:] * 2700 + (950, 1200)).astype(np.float32)
    m = cv2.getPerspectiveTransform(np.array([(0, 0), (w, 0), (w, h), (0, h)], np.float32), q)
    background = np.full((2400, 1900, 3), canvas_area, np.uint8)
    photo = cv2.warpPerspective(sheet_, m, (1900, 2400), dst=background, borderMode=cv2.BORDER_TRANSPARENT, flags=cv2.INTER_AREA)
    shadow = np.linspace(1.0, 0.45, 1900)[None, :, None] * np.linspace(1, 0.85, 2400)[:, None, None]
    noise = np.random.default_rng(3).normal(0, 4, photo.shape)
    return np.clip(photo * shadow + noise, 0, 255).astype(np.uint8), q / (1900, 2400)


class Sheet(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_finds_the_corners(self):
        for canvas_area in ((92, 66, 48), (30, 30, 34), (170, 140, 100)):
            photo, truth = on_canvas(canvas_area)
            located_ones = sheet.corners(photo)
            self.assertIsNotNone(located_ones, canvas_area)
            self.assertLess(np.abs(np.array(located_ones) - truth).max(), 0.015, canvas_area)
        self.assertIsNone(sheet.corners(np.asarray(paper())))
        self.assertIsNone(sheet.corners(np.asarray(Image.effect_noise((900, 700), 80).convert("RGB"))))

    def test_removes_the_shadow(self):
        photo, _ = on_canvas()
        for black in (False, True):
            clean_one = sheet.scan(photo, black)
            self.assertLess(abs(clean_one.shape[0] / clean_one.shape[1] - 1754 / 1240), 0.12)
            gray = clean_one.mean(2)
            for x in (0.04, 0.96):
                self.assertGreater(np.median(gray[:, int(x * gray.shape[1])]), 245, (black, x))
            self.assertLess(np.percentile(gray, 1), 90)

    def test_deskews(self):
        for degrees in (-3.0, 2.0):
            skewed = np.asarray(paper().rotate(degrees, fillcolor="white"))
            self.assertAlmostEqual(sheet.skewed(skewed), -degrees, delta=0.3)
        self.assertEqual(sheet.skewed(np.asarray(paper())), 0)

    def test_pdf_with_text(self):
        for i in range(2):
            Image.fromarray(on_canvas()[0]).save(self.dir / f"f{i}.jpg")
        output = sheet.scan_result([self.dir / "f0.jpg", self.dir / "f1.jpg"], self.dir / "s.pdf")
        with pymupdf.open(output) as d:
            self.assertEqual(d.page_count, 2)
            self.assertEqual({round(p.rect.width) for p in d}, {595})
            read_so_far = d[1].get_text()
        self.assertIn("Northern bridge", read_so_far)
        self.assertIn("total volume 96", read_so_far)


class Searchable(unittest.TestCase):
    setUp = Sheet.setUp

    def test_over_each_word(self):
        for turn in (0, 90, 180, 270):
            with self.subTest(turn=turn), pymupdf.open() as d:
                p = d.new_page()
                data = self.dir / "p.png"
                paper().rotate(turn, expand=True).save(data)
                if turn % 180:
                    p.set_mediabox(pymupdf.Rect(0, 0, 842, 595))
                p.insert_image(p.rect, filename=str(data))
                p.set_rotation(turn)
                d.new_page().insert_text((60, 90), "This page already has text")
                d.save(self.dir / f"o{turn}.pdf")
                output = text.searchable_pdf(self.dir / f"o{turn}.pdf", self.dir / f"b{turn}.pdf")
                with pymupdf.open(output) as b:
                    self.assertIn("Mix strength 4000 psi", b[0].get_text())
                    self.assertEqual(b[1].get_text().strip(), "This page already has text")
                    box = b[0].search_for("Northern bridge")[0]
                    view_item = box * b[0].rotation_matrix
                    view_item.normalize()
                    e = 595 / 1240
                    self.assertLess(abs(view_item.y0 - 225 * e), 8, (turn, view_item))
                    self.assertLess(abs(view_item.x0 - 295 * e), 12, (turn, view_item))
                    self.assertGreater(view_item.width, view_item.height)
                    with pymupdf.open(self.dir / f"o{turn}.pdf") as o:
                        self.assertEqual(b[0].get_pixmap().samples, o[0].get_pixmap().samples)
                with self.assertRaises(NoChanges):
                    text.searchable_pdf(output, self.dir / "x.pdf")

    def test_foreign_letters(self):
        self.assertEqual(text._letter_for("año ü")[0], "helv")
        self.assertIsNotNone(text._letter_for("Привет Łódź")[1])
        self.assertGreater(len(text._letter_for("漢字")[1]), 1_000_000)
