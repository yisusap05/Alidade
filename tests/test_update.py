import hashlib
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from alidade import update
from alidade.processes import ConversionError

FINGERPRINT = hashlib.sha256(b"installer").hexdigest()


def published(version="v0.6.0", **changes):
    clean_one = version.lstrip("v")
    active = {"name": f"Alidade-Setup-{clean_one}.exe", "size": 9, "digest": f"sha256:{FINGERPRINT}",
              "browser_download_url": f"https://github.com/yo/app/releases/download/{version}/Alidade-Setup-{clean_one}.exe"} | changes
    return {"tag_name": version, "body": "Improvements", "assets": [{"name": "other.zip"}, active]}


class Update(unittest.TestCase):
    def test_only_newer_versions(self):
        view = lambda data, current="0.5.0": update.interpret(data, "yo/app", current)
        self.assertEqual(view(published()).version, "0.6.0")
        self.assertEqual(view(published("v0.10.0"), "0.9.1").version, "0.10.0")
        self.assertIsNone(view(published("v0.5.0")))
        self.assertIsNone(view(published("v0.4.9")))
        self.assertIsNone(view(published() | {"prerelease": True}))

    def test_installer_finds_the_version(self):
        first_one = Path(update.__file__).with_name("__init__.py").read_text("utf-8").splitlines()[0]
        self.assertEqual(first_one[first_one.index('"') + 1:first_one.rindex('"')], update.__version__)

    def test_rejects_what_cannot_be_verified(self):
        for changes in ({"digest": None}, {"digest": "md5:abc"}, {"browser_download_url": "https://github.com/other/app/releases/download/x.exe"},
                        {"name": "odd.exe"}):
            with self.subTest(changes), self.assertRaises(ConversionError):
                update.interpret(published(**changes), "yo/app", "0.5.0")
        with self.assertRaises(ConversionError):
            update.interpret(published("last"), "yo/app", "0.5.0")

    def test_the_small_one_only_over_the_same_libraries(self):
        data = published()
        name = "Alidade-Update-0.6.0-0123456789abcdef.exe"
        data["assets"].insert(0, data["assets"][-1] | {"name": name, "size": 3, "browser_download_url": f"https://github.com/yo/app/releases/download/v0.6.0/{name}"})
        view = lambda installed: update.interpret(data, "yo/app", "0.5.0", installed)
        with tempfile.TemporaryDirectory() as tmp, unittest.mock.patch.object(update, "FOLDER", Path(tmp)):
            self.assertEqual((view("0123456789abcdef").name, view("0123456789abcdef").small), (name, True))
            for other in ("", "fedcba9876543210"):
                self.assertEqual((view(other).name, view(other).small, view(other).byte_count), ("Alidade-Setup-0.6.0.exe", False, 9))
            (Path(tmp) / name).write_bytes(b"x")
            self.assertFalse(view("0123456789abcdef").small)
            (Path(tmp) / name).unlink()
            data["assets"][0]["digest"] = None
            self.assertFalse(view("0123456789abcdef").small)

    def test_the_installed_fingerprint(self):
        with tempfile.TemporaryDirectory() as tmp, unittest.mock.patch.object(update.sys, "_MEIPASS", tmp, create=True):
            self.assertEqual(update.libraries(), "")
            for text, expected in (("0123456789abcdef\n", "0123456789abcdef"), ("../../x", ""), ("0123456789ABCDEF", "")):
                (Path(tmp) / "libraries.txt").write_text(text, "ascii")
                self.assertEqual(update.libraries(), expected)
        self.assertEqual(update.libraries(), "")

    def test_download(self):
        with tempfile.TemporaryDirectory() as tmp, unittest.mock.patch.object(update, "FOLDER", Path(tmp)):
            release = update.interpret(published(), "yo/app", "0.5.0")
            for data, is_ok in ((b"installer", True), (b"installeX", False)):
                with unittest.mock.patch.object(update, "_download_file", lambda _u, d, _p, data=data: d.write_bytes(data)):
                    if is_ok:
                        self.assertEqual(update.download_it(release).read_bytes(), b"installer")
                    else:
                        with self.assertRaises(ConversionError):
                            update.download_it(release)
                        self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_used_installers_are_deleted(self):
        with tempfile.TemporaryDirectory() as tmp, unittest.mock.patch.object(update, "FOLDER", Path(tmp)):
            for name in (f"Alidade-Setup-{update.__version__}.exe", "Alidade-Update-0.1.0-0123456789abcdef.exe", "Alidade-Update-99.0.0-0123456789abcdef.exe"):
                (Path(tmp) / name).write_bytes(b"x")
            update.tidy()
            self.assertEqual([f.name for f in Path(tmp).iterdir()], ["Alidade-Update-99.0.0-0123456789abcdef.exe"])

    def test_does_not_connect_without_repository(self):
        with unittest.mock.patch.object(update, "REPOSITORY", ""), unittest.mock.patch("urllib.request.urlopen") as network:
            self.assertIsNone(update.search())
            network.assert_not_called()


if __name__ == "__main__":
    unittest.main()
