import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PIL import Image, ImageDraw

from alidade.tools import photo
from alidade.tools.photo import EditState, Shape, Stroke


class Photo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        im = Image.new("RGB", (600, 400), (120, 120, 120))
        ImageDraw.Draw(im).rectangle((0, 0, 99, 99), fill=(255, 0, 0))
        exif = im.getexif()
        exif[0x010E] = "Pier 4"
        exif[0x0112] = 1
        im.save(self.dir / "f.png", exif=exif)

    def edit(self, edit_state, ext="png", **more):
        with Image.open(photo.save(self.dir / "f.png", self.dir / f"s.{ext}", edit_state.as_dict(), **more)) as i:
            i.load()
            return i

    def red(self, i):
        a = np.asarray(i.convert("RGB")).astype(int)
        ys, xs = np.nonzero((a[..., 0] > 200) & (a[..., 1] < 60))
        return (xs.min(), ys.min(), xs.max() + 1, ys.max() + 1)

    def test_no_changes_means_equal(self):
        i = self.edit(EditState())
        self.assertTrue((np.asarray(i) == np.asarray(Image.open(self.dir / "f.png"))).all())
        self.assertEqual(dict(i.getexif()), {0x010E: "Pier 4"})
        self.assertEqual(len(self.edit(EditState(), metadata=False).getexif()), 0)

    def test_rotate_flip_crop(self):
        i = self.edit(EditState(Shape(turn=1)))
        self.assertEqual((i.size, self.red(i)), ((400, 600), (300, 0, 400, 100)))
        i = self.edit(EditState(Shape(flip_mode=True)))
        self.assertEqual(self.red(i), (500, 0, 600, 100))
        i = self.edit(EditState(Shape(flip_mode=True, turn=1, crop=(0.5, 0.5, 1, 1))))
        self.assertEqual((i.size, self.red(i)), ((200, 300), (100, 200, 200, 300)))

    def test_round_crop(self):
        i = self.edit(EditState(Shape(crop=(0, 0, 2 / 3, 1), is_round=True)))
        self.assertEqual((i.size, i.mode), ((400, 400), "RGBA"))
        self.assertEqual([i.getpixel(p) for p in ((0, 0), (399, 399), (20, 20))], [(0, 0, 0, 0)] * 3)
        self.assertEqual([i.getpixel(p)[3] for p in ((200, 200), (200, 2), (2, 200), (397, 200))], [255] * 4)
        edge = np.asarray(i)[..., 3]
        self.assertTrue(((edge > 0) & (edge < 255)).any())
        self.assertAlmostEqual((edge / 255).sum(), np.pi * 200**2, delta=60)
        i = self.edit(EditState(Shape(crop=(0, 0, 2 / 3, 1), is_round=True)), "jpg")
        self.assertGreater(min(i.getpixel((3, 3))), 245)
        self.assertEqual(EditState.from_dict(EditState(Shape(is_round=True)).as_dict()), EditState(Shape(is_round=True)))

    def test_deskew_leaves_no_gaps(self):
        blank = np.ones((400, 600, 3), np.float32)
        for angle in (-12, 3.5, 40):
            _m, w, h = photo.place(Shape(angle=angle), 600, 400)
            self.assertEqual((w, h), (600, 400))
            e = EditState(Shape(angle=angle))
            m, *_ = photo.place(e.shape, 600, 400)
            corners = np.array([(0, 0, 1), (600, 0, 1), (600, 400, 1), (0, 400, 1)]) @ np.linalg.inv(m).T
            self.assertTrue(((corners[:, 0] > -0.5) & (corners[:, 0] < 600.5) & (corners[:, 1] > -0.5) & (corners[:, 1] < 400.5)).all(), angle)
        self.assertTrue((photo.prepare(blank, EditState(Shape(angle=5))) == 255).all())

    def test_drawings_follow_the_photo(self):
        t = (Stroke("number", ((1 / 12, 1 / 8),), text="1"),)
        for shape in (Shape(turn=1), Shape(turn=3, flip_mode=True), Shape(angle=8), Shape(corners=((0, 0), (0.9, 0.05), (1, 1), (0.02, 0.9)))):
            moved = photo.move_strokes(t, Shape(), shape, 600, 400)
            m, w, h = photo.place(shape, 600, 400)
            x, y, z = m @ (50, 50, 1)
            self.assertAlmostEqual(moved[0].points[0][0], x / z / w, places=5)
            inverse = photo.move_strokes(moved, shape, Shape(), 600, 400)[0].points[0]
            self.assertAlmostEqual(inverse[1], 1 / 8, places=5)

    def test_drawings(self):
        green = "#00c000"
        for kind, points, inside in (("arrow", ((0.3, 0.5), (0.8, 0.5)), (300, 200)), ("line", ((0.3, 0.5), (0.8, 0.5)), (300, 200)),
                                     ("box", ((0.4, 0.4), (0.8, 0.8)), (360, 160)), ("ellipse", ((0.4, 0.4), (0.8, 0.8)), (360, 160)),
                                     ("pencil", ((0.3, 0.5), (0.5, 0.5), (0.8, 0.5)), (300, 200)), ("number", ((0.5, 0.5),), (292, 208))):
            with self.subTest(kind):
                i = self.edit(EditState(strokes=(Stroke(kind, points, green, 0.01, "7"),)))
                r, g, b = i.getpixel(inside)
                self.assertTrue(g > 150 and r < 90 and b < 90, (r, g, b))
                self.assertEqual(i.getpixel((590, 10)), (120, 120, 120))
        i = self.edit(EditState(strokes=(Stroke("marker", ((0.3, 0.5), (0.8, 0.5)), "#ffff00", 0.01),)))
        r, g, b = i.getpixel((300, 200))
        self.assertTrue(120 < r == g < 170 and b < 10, (r, g, b))
        before = np.asarray(Image.open(self.dir / "f.png"))
        i = self.edit(EditState(strokes=(Stroke("text", ((0.3, 0.5),), green, 0.01, "Crack ñ\n2 mm"),)))
        self.assertGreater((np.asarray(i) != before).any(2).sum(), 1500)

    def test_blur_and_crop(self):
        noise = Image.effect_noise((600, 400), 90).convert("RGB")
        noise.save(self.dir / "f.png")
        i = self.edit(EditState(Shape(crop=(0.5, 0, 1, 1)), strokes=(Stroke("blur", ((0.5, 0.5), (0.75, 1.0))),)))
        a = np.asarray(i)
        self.assertEqual(i.size, (300, 400))
        self.assertLessEqual(len(np.unique(a[200:400, :150].reshape(-1, 3), axis=0)), 30)
        self.assertTrue((a[:200] == np.asarray(noise)[:200, 300:]).all())

    def test_transparency_and_formats(self):
        im = Image.new("RGBA", (300, 200), (0, 0, 255, 255))
        im.putpixel((0, 0), (0, 0, 0, 0))
        im.paste((0, 0, 0, 0), (0, 0, 100, 200))
        im.save(self.dir / "f.png")
        e = EditState(Shape(turn=2), strokes=(Stroke("line", ((0.0, 0.5), (1.0, 0.5)), "#ff0000", 0.02),))
        i = self.edit(e)
        self.assertEqual((i.mode, i.getpixel((250, 20))[3], i.getpixel((20, 20))), ("RGBA", 0, (0, 0, 255, 255)))
        self.assertEqual(i.getpixel((250, 100)), (255, 0, 0, 255))
        for ext in ("jpg", "webp", "avif", "tiff"):
            self.assertEqual(self.edit(e, ext).size, (300, 200))

    def test_paper(self):
        from tests.test_sheet import on_canvas

        f, q = on_canvas()
        Image.fromarray(f).save(self.dir / "f.png")
        i = self.edit(EditState(Shape(corners=tuple(map(tuple, q.tolist()))), paper="color"))
        self.assertAlmostEqual(i.height / i.width, 1754 / 1240, delta=0.03)
        self.assertGreater(np.median(np.asarray(i)), 245)


if __name__ == "__main__":
    unittest.main()
