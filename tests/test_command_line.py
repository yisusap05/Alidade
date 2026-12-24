import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from alidade import start as main

ROOT = Path(__file__).resolve().parent.parent


class CommandLine(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.photo = Path(temporary.name) / "photo.png"
        Image.new("RGB", (40, 30), "red").save(self.photo)

    def convert(self, target: str) -> tuple[int, str, str]:
        out, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errors):
            code = main.convert_cli(str(self.photo), target)
        return code, out.getvalue().strip(), errors.getvalue()

    def test_format_and_tool(self):
        for target in ("webp", ".jpg", "img-gray"):
            code, output, errors = self.convert(target)
            self.assertEqual((code, errors), (0, ""), target)
            self.assertTrue(Path(output).is_file(), target)

    def test_explains_what_it_cannot_do(self):
        self.assertIn("Options: ", self.convert("nonsense")[2])
        self.assertIn("has its own window", self.convert("img-adjust")[2])
        self.photo.unlink()
        self.assertIn("Not found", self.convert("webp")[2])

    def test_real_process(self):
        done = subprocess.run([sys.executable, "-c", "import tests; from alidade.start import main; main()", "--convert", str(self.photo), "webp"],
                              cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertTrue(self.photo.with_suffix(".webp").is_file())
