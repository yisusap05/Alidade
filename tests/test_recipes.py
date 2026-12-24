import os
import tempfile
import unittest
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
from PIL import Image

from alidade import phrases, recipes
from alidade.actions import Work, available_engines, pages_for
from alidade.config import Config
from alidade.processes import Task
from alidade.recipes import step
from tests.samples import create


class Recipes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.dir = Path(cls._tmp.name)
        cls.m = create(cls.dir, False)
        cls.config = Config(output_folder=str(cls.dir / "output"))
        cls.there_is = available_engines(cls.config)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def run_it(self, steps, paths, name="Mine", progress=None):
        action = recipes.as_action(recipes.new_one(name, steps), paths, self.config, self.there_is)
        self.assertIsNotNone(action)
        config = Config(output_folder=tempfile.mkdtemp(dir=self.dir))
        return Work(action, None, paths, config, progress).run_it()

    def test_chains_and_keeps_only_the_last(self):
        advances = []
        r = self.run_it([step("img-gray"), step("img-side", max_side=50), step("webp")], [self.m["photo"]], progress=lambda f, *_: advances.append(f))
        self.assertEqual(r.errors, [])
        output = r.outputs[0][1]
        self.assertEqual(output.name, "photo.webp")
        with Image.open(output) as i:
            self.assertEqual(max(i.size), 50)
        self.assertEqual(advances, sorted(advances))
        self.assertGreater(len(set(advances)), 2)
        self.assertEqual([p.name for p in output.parent.iterdir() if p.name.startswith(".")], [])

    def test_same_format_carries_the_recipe_name(self):
        r = self.run_it([step("img-gray")], [self.m["photo"]], 'Gray: "fine"/2')
        self.assertEqual(r.outputs[0][1].name, "photo (Gray fine2).jpg")

    def test_join_in_the_middle(self):
        r = self.run_it([step("img-gray"), step("img-pdf"), step("pdf-compress", dpi=90, quality=40)], [self.m["photo"], self.m["logo"]])
        self.assertEqual((r.errors, len(r.outputs)), ([], 1))
        with pymupdf.open(r.outputs[0][1]) as d:
            self.assertEqual(d.page_count, 2)

    def test_loose_pages_to_zip(self):
        r = self.run_it([step("pdf-split"), step("png"), step("zip")], [self.m["doc"]])
        self.assertEqual(r.errors, [])
        with zipfile.ZipFile(r.outputs[0][1]) as z:
            self.assertEqual(len(z.namelist()), 3)
            self.assertTrue(all(n.endswith(".png") for n in z.namelist()))
        r = self.run_it([step("img-gray"), step("zip", "7Z", "7z")], [self.m["photo"], self.m["logo"]])
        self.assertEqual((r.errors, r.outputs[0][1].suffix), ([], ".7z"))

    def test_already_in_that_format(self):
        r = self.run_it([step("jpg", "quality", quality=40)], [self.m["photo"]])
        self.assertLess(r.outputs[0][1].stat().st_size, self.m["photo"].stat().st_size)

    def test_one_failure_does_not_stop_the_rest(self):
        broken = self.dir / "broken.jpg"
        broken.write_bytes(b"nada")
        r = self.run_it([step("img-gray"), step("png")], [broken, self.m["photo"]])
        self.assertEqual((len(r.outputs), len(r.errors)), (1, 1))

    def test_only_shown_where_they_work(self):
        def ids(name):
            return {a.id for p in pages_for([self.m[name]], self.config) for a in p.actions}

        self.assertIn("recipe-web", ids("photo"))
        self.assertNotIn("recipe-web", ids("doc"))
        self.assertIsNone(recipes.preview_it([step("zip"), step("webp")], [self.m["photo"]], self.config, self.there_is))
        self.assertIsNone(recipes.preview_it([step("no-existe")], [self.m["photo"]], self.config, self.there_is))

    def test_tampered_settings(self):
        dirty = [{"name": "x"}, 3, {"id": "recipe-a", "name": 5, "steps": [{"action": "webp", "options": {"quality": 50, "bad": [1]}}, "no"]},
                  {"id": "recipe-a", "steps": []}]
        clean_ones = recipes.clean(dirty)
        self.assertEqual(len(clean_ones), 2)
        self.assertEqual(clean_ones[0]["steps"], [{"action": "webp", "label": "", "ext": None, "options": {"quality": 50}}])
        self.assertNotEqual(clean_ones[0]["id"], clean_ones[1]["id"])
        r = self.run_it([step("webp", quality=50, metadata=False, anything=1)], [self.m["photo"]])
        self.assertEqual(r.errors, [])

    def test_segments(self):
        seen_files = []
        task = Task(seen_files.append)
        with task.segment(0.5, 0.25):
            task.progress(0.5)
        self.assertEqual(seen_files, [0.625, 0.75])


class Phrases(unittest.TestCase):
    def read(self, file, text):
        config = Config()
        there_is = available_engines(config) | {"ffmpeg"}
        reading = phrases.read(text, [Path(file)], config, there_is)
        return reading and ([(p["action"], *p["options"].values()) for p in reading.steps], reading.is_extra)

    def test_are_understood(self):
        for file, text, steps in (
            ("a.jpg", "Que pese menos de 2 MB y en PDF", [("img-pdf",), ("pdf-compress", 2_000_000)]),
            ("a.jpg", "no metadata, 1080 and webp", [("img-clean",), ("img-side", 1080), ("webp",)]),
            ("a.jpg", "under 2 MB and as PDF", [("img-pdf",), ("pdf-compress", 2_000_000)]),
            ("a.pdf", "rotate it 180 degrees", [("pdf-rotate", 180)]),
            ("a.pdf", "compress to 5 MB", [("pdf-compress", 5_000_000)]),
            ("a.mp4", "mute it and slow motion", [("vid-mute",), ("vid-speed", 0.5)]),
            ("a.jpg", "quita los metadatos, reduce a 1080 y pásalo a webp", [("img-clean",), ("img-side", 1080), ("webp",)]),
            ("a.jpg", "en zip y a 800", [("img-side", 800), ("zip",)]),
            ("a.jpg", "blanco y negro, 1200 px, jpg al 80% de calidad", [("img-gray",), ("img-side", 1200), ("jpg", 80)]),
            ("a.jpg", "1,5 mb", [("img-size", 1_500_000)]),
            ("a.jpg", "calidad 60", [("jpg", 60)]),
            ("a.mp4", "sin sonido a 720p", [("vid-mute",), ("vid-height", 720)]),
            ("a.mp4", "para discord", [("vid-size", 20.0)]),
            ("a.mp4", "x2 y mp3 a 128 kbps", [("vid-speed", 2.0), ("mp3", 128)]),
            ("a.pdf", "saca las fotos y mételas en un zip", [("pdf-images",), ("zip",)]),
            ("a.pdf", "gira a la izquierda", [("pdf-rotate", 270)]),
            ("a.pdf", "a Word", [("docx",)]),
            ("a.pdf", "make it searchable", [("pdf-searchable",)]),
            ("a.pdf", "buscable y a 5 MB", [("pdf-searchable",), ("pdf-compress", 5_000_000)]),
            ("a.jpg", "clean scan", [("img-scan",)]),
            ("a.jpg", "sin sombras", [("img-scan",)]),
            ("a.jpg", "scan the qr code", [("img-qr",)]),
            ("a.kml", "shp", [("shp",)]),
        ):
            with self.subTest(text):
                self.assertEqual(self.read(file, text), (steps, []))

    def test_makes_nothing_up(self):
        self.assertIsNone(self.read("a.jpg", "hazme un café"))
        self.assertIsNone(self.read("a.jpg", "docx y mp3"))
        self.assertEqual(self.read("a.jpg", "webp con marca de agua")[1], ["marca", "agua"])
        self.assertIsNone(phrases.as_action("webp con marca de agua", [Path("a.jpg")], Config()))

    def test_every_action_it_names_exists(self):
        ids = {a.id for g in recipes.TOOLS.values() for a in g} | {"txt-voice", "txt-qr", "zip", "zip7"}
        own_ones = {"searchable", "clean", "ocr", "background", "transcribe", "upscale", "merge", "light"}
        self.assertEqual({i for i, _ in phrases._VERBS} - ids - own_ones, set())


if __name__ == "__main__":
    unittest.main()
