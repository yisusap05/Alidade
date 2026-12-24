import hashlib
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import numpy as np
from PIL import Image

from alidade import engines, phrases
from alidade.config import Config
from alidade.tools import ai, media
from alidade.converters import find_ffmpeg
from alidade.processes import ConversionError


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)


class NoModels(Base):
    def test_whisper_text(self):
        output = ("noise\n[00:00:00.000 --> 00:00:02.500]   Hello everyone.\n[00:00:02.500 --> 00:00:03.000]  [Music]\n"
                  "[00:00:03.000 --> 00:00:05.000]  Today we talk about houses.\n[01:00:09.120 --> 01:00:10.000]  The end.\n")
        chunks = ai.read_lines(output)
        self.assertEqual([t[2] for t in chunks], ["Hello everyone.", "Today we talk about houses.", "The end."])
        self.assertEqual(chunks[2][0], 3609.12)
        self.assertEqual(ai.to_paragraphs(chunks), "Hello everyone. Today we talk about houses.\n\nThe end.")

    def test_upscale_leaves_no_seams(self):
        def repeat(_path, x):
            self.assertEqual(x.shape, (1, 3, 192, 192))
            return np.repeat(np.repeat(x, 4, 2), 4, 3)

        for shape in ((1, 1), (50, 400), (337, 169), (168, 168)):
            rgb = np.random.default_rng(1).integers(0, 255, (*shape, 3), np.uint8)
            with unittest.mock.patch.object(ai, "_pass_on", repeat):
                output = ai.upscale_rgb(rgb)
            self.assertTrue(np.array_equal(output, np.repeat(np.repeat(rgb, 4, 0), 4, 1)), shape)

    def test_background_with_known_mask(self):
        rgb = np.zeros((600, 800, 3), np.uint8) + np.array([0, 200, 0], np.uint8)
        rgb[150:450, 200:600] = (220, 30, 30)
        Image.fromarray(rgb).resize((800, 600)).save(self.dir / "f.png")

        def network(_path, _x):
            m = np.zeros((1024, 1024), np.float32)
            m[256:768, 256:768] = 1
            return m[None, None]

        with unittest.mock.patch.object(ai, "_pass_on", network):
            ai.remove_background(self.dir / "f.png", self.dir / "t.png")
            ai.remove_background(self.dir / "f.png", self.dir / "b.jpg", background="white")
            ai.remove_background(self.dir / "f.png", self.dir / "d.jpg", background="blur_background")
        t = np.asarray(Image.open(self.dir / "t.png")).astype(int)
        self.assertEqual((t[300, 400, 3], t[20, 20, 3]), (255, 0))
        border = t[(t[..., 3] > 60)]
        self.assertGreater((border[:, 0] > border[:, 1]).mean(), 0.995)
        self.assertGreater(min(Image.open(self.dir / "b.jpg").getpixel((10, 10))), 250)
        self.assertGreater(Image.open(self.dir / "d.jpg").getpixel((180, 300))[1], 150)
        with unittest.mock.patch.object(ai, "_pass_on", lambda *_: np.zeros((1, 1, 1024, 1024), np.float32)), self.assertRaises(ConversionError):
            ai.remove_background(self.dir / "f.png", self.dir / "x.png")

    def test_download_checks_the_fingerprint(self):
        def fetch(_url, target, progress):
            target.write_bytes(b"another thing")
            progress(100)

        steps = []
        with unittest.mock.patch.object(engines, "APP_DIR", self.dir), unittest.mock.patch.object(engines, "_download_file", fetch):
            for engine in ("background", "whisper"):
                with self.assertRaises(RuntimeError):
                    engines.download_engine(engine, steps.append)
                self.assertEqual(list((self.dir / "engines" / engine).iterdir()), [])
        self.assertLessEqual(max(steps), 99)

    def test_phrases(self):
        def ids(text, name):
            (self.dir / name).touch()
            reading = phrases.read(text, [self.dir / name], Config(), {"internal", "pillow", "ffmpeg", "background", "whisper"})
            return [(p["action"], p["options"]) for p in reading.steps], reading.is_extra

        self.assertEqual(ids("amplíala x4", "a.jpg"), ([("img-upscale", {"factor": 4})], []))
        self.assertEqual(ids("quita el fondo y hazla más grande", "a.jpg"), ([("img-background", {}), ("img-upscale", {"factor": 2})], []))
        self.assertEqual(ids("a x2", "a.mp4")[0], [("vid-speed", {"factor": 2.0})])
        self.assertEqual(ids("transcríbelo", "a.mp3")[0], [("aud-transcribe", {})])
        self.assertEqual(ids("upscale it x4", "a.jpg"), ([("img-upscale", {"factor": 4})], []))
        self.assertEqual(ids("speech to text", "a.mp4")[0], [("vid-transcribe", {})])

    def test_installs_and_uninstalls_libreoffice(self):
        content, orders = b"installer", []

        def fetch(_url, target, _progress):
            target.write_bytes(content)

        def msiexec(order, **_):
            orders.append(order)
            new_one = Path(order.split('TARGETDIR="')[1].rstrip('"'))
            for path in ("program/soffice.com", "share/x", "help/y", "copy.msi"):
                (new_one / path).parent.mkdir(parents=True, exist_ok=True)
                (new_one / path).touch()
            return unittest.mock.Mock(returncode=code)

        package = engines.Package("", "libreoffice.msi", len(content), hashlib.sha256(content).hexdigest())
        folder = self.dir / "engines" / "libreoffice"
        with unittest.mock.patch.object(engines, "APP_DIR", self.dir), unittest.mock.patch.object(engines, "_download_file", fetch), \
                unittest.mock.patch.dict(engines._PINNED_FILES, libreoffice=(package,)), unittest.mock.patch.object(engines.subprocess, "run", msiexec):
            code = 1618
            with self.assertRaisesRegex(RuntimeError, "busy"):
                engines.download_engine("libreoffice")
            self.assertEqual(list(folder.iterdir()), [])
            code = 0
            for _ in range(2):
                self.assertTrue(engines.download_engine("libreoffice").is_file())
            self.assertEqual(sorted(p.name for p in folder.iterdir()), ["program", "share"])
            engine = next(m for m in engines.detect_engines(Config(engine_paths={"libreoffice": str(folder / "program")})) if m.id == "libreoffice")
            self.assertTrue(engines.is_downloaded(engine))
            engines.delete_download("libreoffice")
            self.assertFalse(folder.exists())


@unittest.skipUnless(ai.UPSCALE.is_file(), "without the upscale model")
class Upscale(Base):
    def test_gains_sharpness(self):
        import cv2

        sharp = np.full((480, 640, 3), 255, np.uint8)
        for i in range(12):
            cv2.line(sharp, (20 + i * 50, 20), (320, 460), (20, 20 * i, 200 - 15 * i), 5, cv2.LINE_AA)
        cv2.putText(sharp, "Drawing 1:50", (90, 260), cv2.FONT_HERSHEY_SIMPLEX, 3, (0, 0, 0), 10, cv2.LINE_AA)
        small_one = Image.fromarray(sharp).resize((160, 120), Image.Resampling.BOX)
        small_one.save(self.dir / "c.png")
        ai.upscale(self.dir / "c.png", self.dir / "g.png", 4)
        done_one = np.asarray(Image.open(self.dir / "g.png"), float)
        normal = np.asarray(small_one.resize((640, 480), Image.Resampling.BICUBIC), float)
        self.assertEqual(done_one.shape, sharp.shape)
        self.assertLess(np.abs(done_one - sharp).mean(), np.abs(normal - sharp).mean())


@unittest.skipUnless(ai.BACKGROUND.is_file(), "without the background model")
class Background(Base):
    def test_object_on_background(self):
        import cv2

        photo = np.full((700, 900, 3), (190, 205, 215), np.uint8)
        cv2.ellipse(photo, (450, 380), (170, 230), 0, 0, 360, (170, 40, 30), -1, cv2.LINE_AA)
        cv2.ellipse(photo, (400, 300), (40, 70), 20, 0, 360, (230, 120, 110), -1, cv2.LINE_AA)
        Image.fromarray(photo).save(self.dir / "f.png")
        ai.remove_background(self.dir / "f.png", self.dir / "t.png")
        alpha = np.asarray(Image.open(self.dir / "t.png"))[..., 3]
        self.assertGreater(alpha[250:500, 380:520].mean(), 240)
        self.assertLess(alpha[:80].mean(), 10)


@unittest.skipUnless((ai.WHISPER / "ggml-base.bin").is_file() and find_ffmpeg(Config()), "without Whisper")
class Voice(Base):
    def test_transcribes_what_windows_reads(self):
        from alidade.tools.text import audiobook

        (self.dir / "ñ.txt").write_text("Good morning. The meeting is tomorrow at five in the afternoon, and it will be in the central office of the company.", encoding="utf-8")
        audiobook(self.dir / "ñ.txt", self.dir / "voïce.mp3")
        text = ai.transcribe(self.dir / "voïce.mp3", self.dir / "t.txt").read_text(encoding="utf-8").lower()
        for word in ("meeting", "tomorrow", "office"):
            self.assertIn(word, text)
        srt = ai.transcribe(self.dir / "voïce.mp3", self.dir / "t.srt").read_text(encoding="utf-8")
        self.assertRegex(srt, r"^1\n00:00:0\d,\d{3} --> 00:00:\d\d,\d{3}\n")
        media.run_it(["-f", "lavfi", "-i", "sine=440:d=2"], self.dir / "beep.wav")
        with self.assertRaises(ConversionError):
            ai.transcribe(self.dir / "beep.wav", self.dir / "p.txt")


if __name__ == "__main__":
    unittest.main()
