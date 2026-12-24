import http.client
import json
import os
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from alidade.phone import Bridge, _model


class Phone(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.photo = self.dir / "Photo façade (1).jpg"
        self.photo.write_bytes(bytes(range(256)) * 4000)
        self.arriving, self.texts = [], []
        self.p = Bridge("127.0.0.1", [self.photo], self.dir / "downloads_done", self.arriving.append, to_plain_text=self.texts.append)
        self.addCleanup(self.p.close_it)

    def ask(self, method, path, body=None, cookie="", **headers):
        c = http.client.HTTPConnection(self.p.host, timeout=10)
        self.addCleanup(c.close)
        if cookie:
            headers["Cookie"] = f"other=1; phone={cookie}"
        c.request(method, path, body, {k.replace("_", "-"): v for k, v in headers.items()})
        r = c.getresponse()
        return r.status, r.read(), r.headers

    def enter(self):
        code, _, headers = self.ask("POST", "/link", self.p.link.partition("#")[2])
        self.assertEqual(code, 204)
        self.assertIn("HttpOnly; SameSite=Strict", headers["Set-Cookie"])
        return headers["Set-Cookie"].partition("=")[2].partition(";")[0]

    def test_no_entry_without_code(self):
        key = self.p.shared_files[0].key
        for method, path in (("GET", "/state"), ("GET", f"/download/{key}"), ("POST", "/upload"), ("POST", "/text")):
            self.assertEqual(self.ask(method, path, b"x" if method == "POST" else None)[0], 401)
            self.assertEqual(self.ask(method, path, b"x" if method == "POST" else None, cookie="made_up")[0], 401)
        self.assertEqual(self.ask("POST", "/link", "bad")[0], 401)
        self.assertFalse((self.dir / "downloads_done").exists())

    def test_code_works_only_once(self):
        secret = self.p.link.partition("#")[2]
        cookie = self.enter()
        self.assertEqual(self.ask("POST", "/link", secret)[0], 401)
        self.assertEqual(self.ask("GET", "/state", cookie=cookie)[0], 200)
        self.p.disconnect_all()
        self.assertEqual(self.ask("GET", "/state", cookie=cookie)[0], 401)

    def test_other_pages_are_not_allowed(self):
        cookie = self.enter()
        self.assertEqual(self.ask("GET", "/", Host="evil.example")[0], 403)
        self.assertEqual(self.ask("POST", "/text", b"x", cookie, Origin="http://evil.example")[0], 403)
        self.assertEqual(self.ask("POST", "/text", b"hello", cookie, Origin=f"http://{self.p.host}")[0], 204)
        self.assertEqual(self.texts, ["hello"])

    def test_download(self):
        cookie = self.enter()
        (a,) = json.loads(self.ask("GET", "/state", cookie=cookie)[1])["files"]
        self.assertEqual(a["name"], self.photo.name)
        code, data, headers = self.ask("GET", f"/download/{a['key']}", cookie=cookie)
        self.assertEqual((code, data), (200, self.photo.read_bytes()))
        self.assertIn("filename*=UTF-8''Photo%20fa%C3%A7ade", headers["Content-Disposition"])
        code, data, headers = self.ask("GET", f"/download/{a['key']}", cookie=cookie, Range="bytes=10-19")
        self.assertEqual((code, data, headers["Content-Range"]), (206, bytes(range(10, 20)), "bytes 10-19/1024000"))
        self.assertEqual(self.ask("GET", f"/download/{a['key']}", cookie=cookie, Range="bytes=-5")[1], bytes(range(251, 256)))
        self.assertEqual(self.ask("GET", f"/download/{a['key']}", cookie=cookie, Range="bytes=9999999-")[0], 416)
        for bad_one in ("/download/../phone.py", "/download/xxxx", "/C:/Windows/win.ini", "/download/%2e%2e"):
            self.assertEqual(self.ask("GET", bad_one, cookie=cookie)[0], 404)

    def test_upload(self):
        cookie = self.enter()
        data = os.urandom(700_000)
        for name in ("my%20photo.jpg", "my%20photo.jpg", "..%2F..%2Foutside.txt", "C%3A%5CWindows%5Cx.dll", "CON.txt", ""):
            self.assertEqual(self.ask("POST", "/upload", data, cookie, X_Name=name)[0], 204)
        for _ in range(100):
            if len(self.arriving) == 6:
                break
            time.sleep(0.01)
        inside = sorted(p.name for p in (self.dir / "downloads_done").iterdir())
        self.assertEqual(inside, sorted(r.name for r in self.arriving))
        self.assertEqual(len(inside), 6)
        self.assertTrue({"my photo.jpg", "outside.txt", "x.dll", "_CON.txt"} <= set(inside), inside)
        self.assertTrue(all(r.parent == self.dir / "downloads_done" and r.read_bytes() == data for r in self.arriving))
        self.assertFalse((self.dir / "outside.txt").exists())

    def test_interrupted_upload_leaves_nothing(self):
        cookie = self.enter()
        c = http.client.HTTPConnection(self.p.host, timeout=10)
        c.putrequest("POST", "/upload")
        for k, v in (("Cookie", f"phone={cookie}"), ("Content-Length", "500000"), ("X-Name", "a.jpg")):
            c.putheader(k, v)
        c.endheaders(b"some")
        c.close()
        for _ in range(200):
            if (self.dir / "downloads_done").exists() and not list((self.dir / "downloads_done").iterdir()):
                break
            time.sleep(0.01)
        time.sleep(0.05)
        self.assertEqual(list((self.dir / "downloads_done").iterdir()), [])
        self.assertEqual(self.arriving, [])

    def test_model(self):
        self.assertEqual(_model("Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X)"), "iPhone")
        self.assertEqual(_model("Mozilla/5.0 (Linux; Android 16; Pixel 9) AppleWebKit"), "Pixel 9")
        self.assertEqual(_model("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit"), "Android")

    def test_window(self):
        from PySide6.QtWidgets import QApplication

        from alidade.config import Config
        from alidade.tools.image import read_qr
        from alidade.ui.editors import create, phone

        app = QApplication.instance() or QApplication([])
        (self.dir / "folder").mkdir()
        (self.dir / "folder" / "a.txt").write_text("hello", encoding="utf-8")
        with unittest.mock.patch.object(phone, "addresses", lambda: ["127.0.0.1"]):
            v = create("phone", [self.photo, self.dir / "folder"], Config())
        v.folder = self.dir / "downloads_done"
        v.show()

        def wait(ready):
            end = time.monotonic() + 10
            while not ready() and time.monotonic() < end:
                app.processEvents()
                time.sleep(0.005)
            self.assertTrue(ready())

        wait(lambda: v.bridge is not None and not v.qr.pixmap().isNull())
        self.assertEqual([c.name for c in v.bridge.shared_files], [self.photo.name, "folder.zip"])
        v.qr.pixmap().save(str(self.dir / "qr.png"))
        self.assertEqual(read_qr(self.dir / "qr.png"), [v.bridge.link])
        self.p.close_it()
        self.p = v.bridge
        v.bridge.folder = self.dir / "downloads_done"
        cookie = self.enter()
        wait(lambda: not v.qr.isVisible() and "Connected" in v.state.text())
        self.ask("POST", "/upload", b"data", cookie, X_Name="from the phone.png")
        wait(lambda: v.received_files)
        self.assertEqual(v.received_files[0].name, "from the phone.png")
        v.close()
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
