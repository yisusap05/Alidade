import bz2
import gzip
import lzma
import os
import random
import shutil
import subprocess
import tarfile
import tempfile
import unittest
import unittest.mock
from compression import zstd
from pathlib import Path

from alidade.processes import ConversionError
from alidade.tools import files, sevenzip

SEVEN = shutil.which("7z") or next((p for p in (r"C:\Program Files\7-Zip\7z.exe",) if Path(p).is_file()), None)
HAS_LZMA = "liblzma" in subprocess.run([files._tar(), "--version"], capture_output=True, text=True).stdout


class Archives(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.tree = self.dir / "tree"
        (self.tree / "deep" / "empty").mkdir(parents=True)
        (self.tree / "ñandú.txt").write_text("hello " * 9000, "utf-8")
        (self.tree / "nothing.txt").touch()
        (self.tree / "deep" / "noise.bin").write_bytes(random.Random(4).randbytes(2_300_000))
        shutil.copy(files._tar(), self.tree / "deep" / "program.exe")
        os.utime(self.tree / "nothing.txt", (1_600_000_000, 1_600_000_000))

    def same(self, out):
        kept = lambda base: {p.relative_to(base).as_posix(): p.read_bytes() if p.is_file() else None for p in base.rglob("*")}
        self.assertEqual(kept(out), kept(self.tree))

    def pack(self, name, *options):
        subprocess.run([files._tar(), "-a", "-cf", str(self.dir / name), *options, "-C", str(self.dir), "tree"], check=True, capture_output=True)
        return self.dir / name

    def test_every_compression_that_windows_writes(self):
        for method in ("copy", "deflate") + (("lzma1", "lzma2", "bzip2") if HAS_LZMA else ()):
            with self.subTest(method):
                out = self.dir / method
                out.mkdir()
                sevenzip.extract(self.pack(f"{method}.7z", "--options", f"7zip:compression={method}"), out)
                self.same(out / "tree")
                self.assertAlmostEqual((self.tree / "deep" / "noise.bin").stat().st_mtime, (out / "tree" / "deep" / "noise.bin").stat().st_mtime, delta=2)

    @unittest.skipUnless(SEVEN, "without 7-Zip")
    def test_what_7zip_writes(self):
        cases = {"plain": [], "small": ["-mx=1"], "old": ["-m0=LZMA"], "branch": ["-m0=BCJ", "-m1=LZMA"], "delta": ["-m0=Delta:4", "-m1=LZMA2"],
                 "loose": ["-ms=off"], "bz": ["-m0=BZip2"], "flat": ["-mx=0"], "deflated": ["-m0=Deflate"], "open": ["-mhc=off"]}
        for name, options in cases.items():
            with self.subTest(name):
                path, out = self.dir / f"{name}.7z", self.dir / name
                extra = [] if any("m0" in o for o in options) else ["-mf=BCJ"]
                subprocess.run([SEVEN, "a", str(path), ".", *options, *extra], cwd=self.tree, check=True, capture_output=True)
                out.mkdir()
                sevenzip.extract(path, out)
                self.same(out)
        for name, options, said in (("secret", ["-pabc"], "password"), ("hidden", ["-pabc", "-mhe=on"], "password"), ("four", ["-m0=PPMd"], "7-Zip")):
            with self.subTest(name):
                path, out = self.dir / f"{name}.7z", self.dir / name
                subprocess.run([SEVEN, "a", str(path), ".", *options], cwd=self.tree, check=True, capture_output=True)
                out.mkdir()
                with self.assertRaisesRegex(ConversionError, said):
                    sevenzip.extract(path, out)

    def test_damage_is_noticed(self):
        good = self.pack("a.7z").read_bytes()
        chance = random.Random(7)
        for n in range(60):
            data = bytearray(good)
            if n % 3:
                data[chance.randrange(len(data) if n % 3 == 1 else 32)] ^= 1 << chance.randrange(8)
            else:
                del data[chance.randrange(len(data)):]
            (self.dir / "b.7z").write_bytes(data)
            out = self.dir / f"b{n}"
            out.mkdir()
            try:
                sevenzip.extract(self.dir / "b.7z", out)
            except ConversionError:
                continue
            self.assertTrue(data == good or n % 3, n)

    def test_it_stays_in_its_folder(self):
        for name in ("../a.txt", "/a.txt", "C:/a.txt", "b/../../a.txt", "..\\a.txt"):
            with self.assertRaises(ConversionError):
                sevenzip._inside(self.dir, name)
        self.assertEqual(sevenzip._inside(self.dir, "./b//a.txt"), self.dir / "b" / "a.txt")

    def test_when_windows_cannot(self):
        with tarfile.open(self.dir / "t.tar.xz", "w:xz") as t:
            t.add(self.tree, ".")
        with tarfile.open(self.dir / "t.tar.zst", "w:zst") as t:
            t.add(self.tree, ".")
        with unittest.mock.patch.object(files, "_run_it", side_effect=ConversionError("codec")):
            for name in ("t.tar.xz", "t.tar.zst"):
                with self.subTest(name):
                    self.same(files.extract(self.dir / name, self.dir / f"out-{name}"))
            with self.assertRaisesRegex(ConversionError, "codec"):
                (self.dir / "a.rar").write_bytes(b"no")
                files.extract(self.dir / "a.rar", self.dir / "rar")

    def test_what_alidade_writes(self):
        shutil.rmtree(self.tree / "deep" / "empty")
        (self.tree / "中文 📷.txt").write_text("hello", "utf-8")
        for n in range(300):
            (self.tree / "deep" / f"{n}.txt").write_text(f"{n} " * n)
        path = files.compress([self.tree], self.dir / "own.7z")
        self.same(files.extract(path, self.dir / "own") / "tree")
        self.assertEqual((self.dir / "own" / "tree" / "nothing.txt").stat().st_mtime, 1_600_000_000)
        if SEVEN:
            out = self.dir / "seven"
            subprocess.run([SEVEN, "x", str(path), f"-o{out}"], check=True, capture_output=True)
            self.same(out / "tree")
        (self.dir / "alone.txt").touch()
        path = files.compress([self.dir / "alone.txt", self.tree / "nothing.txt"], self.dir / "none.7z")
        self.assertEqual(len(list(files.extract(path, self.dir / "none").iterdir())), 2)
        for value in (0, 127, 128, 16383, 16384, 2**31, 2**35, 2**56 - 1, 2**56, 2**63):
            self.assertEqual(sevenzip._Reader(sevenzip._number(value)).number(), value)

    @unittest.skipUnless(HAS_LZMA, "this Windows can't open LZMA")
    def test_windows_opens_what_alidade_writes(self):
        shutil.rmtree(self.tree / "deep" / "empty")
        path, out = files.compress([self.tree], self.dir / "own.7z"), self.dir / "windows"
        out.mkdir()
        subprocess.run([files._tar(), "-xf", str(path), "-C", str(out)], check=True, capture_output=True)
        self.same(out / "tree")

    def test_a_single_compressed_file(self):
        for ext, module in ((".gz", gzip), (".bz2", bz2), (".xz", lzma), (".zst", zstd)):
            with self.subTest(ext):
                path = self.dir / f"notes.txt{ext}"
                path.write_bytes(module.compress(b"hello"))
                self.assertEqual((files.extract(path, self.dir / f"one{ext}") / "notes.txt").read_bytes(), b"hello")
                path.write_bytes(b"nothing good")
                with self.assertRaises(ConversionError):
                    files.extract(path, self.dir / f"bad{ext}")


if __name__ == "__main__":
    unittest.main()
