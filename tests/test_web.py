import base64
import http.server
import io
import os
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication

from alidade import web
from alidade.actions import Action
from alidade.config import Config
from alidade.processes import Cancelled, ConversionError
from alidade.ui.wheel import CENTER, WheelWindow, _point


def image_bytes(fmt: str = "PNG") -> bytes:
    memory = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 40, 40)).save(memory, format=fmt)
    return memory.getvalue()


def descriptor(*names: str) -> bytes:
    data = struct.pack("<I", len(names))
    for name in names:
        data += bytes(72) + name.encode("utf-16-le").ljust(520, b"\0")
    return data


def drag(url: str = "", html: str = "", names: tuple[str, ...] = (), content: bytes = b"") -> QMimeData:
    mime = QMimeData()
    if url:
        mime.setUrls([QUrl(url)])
    if html:
        mime.setHtml(html)
    if names:
        mime.setData(web._DESCRIPTOR, descriptor(*names))
    if content:
        mime.setData(web._CONTENT.format(0), content)
    return mime


class Server(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        kind, body = {
            "/photo.png": ("image/png", image_bytes()),
            "/café": ("image/webp", image_bytes("WEBP")),
            "/liar.jpg": ("image/webp", image_bytes("WEBP")),
            "/page.pdf": ("text/html", b"<html>Sign in</html>"),
            "/slow.zip": ("application/zip", b"x" * 300_000),
        }.get(self.path.replace("/caf%C3%A9", "/café"), (None, b""))
        if kind is None:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body) * (2 if self.path == "/slow.zip" else 1)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


class Detect(unittest.TestCase):
    def names(self, **k) -> list[str]:
        return [r.name for r in web.detect(drag(**k))]

    def test_what_is_accepted(self):
        img = '<html><body><!--StartFragment--><a href="x"><img alt="a" src="https://a.b/c/f%20o.png?x=1&amp;y=2"></a><!--EndFragment--></body></html>'
        self.assertEqual(self.names(html=img), ["f o.png"])
        self.assertEqual(web.detect(drag(html=img))[0].url, "https://a.b/c/f%20o.png?x=1&y=2")
        self.assertEqual(self.names(html='<img src="https://a.b/images?q=abc">'), ["images.jpg"])
        self.assertEqual(self.names(url="https://a.b/report.pdf?download"), ["report.pdf"])
        odd_one = web.detect(drag(html='<img src="https://ñu.es/my photo ñ.png">'))[0]
        self.assertEqual((odd_one.name, odd_one.url), ("my photo ñ.png", f"https://{'ñu.es'.encode('idna').decode()}/my%20photo%20%C3%B1.png"))
        self.assertEqual(self.names(names=("cat.webp",)), ["cat.webp"])
        self.assertEqual(self.names(names=("a.docx", "b.xlsx")), ["a.docx", "b.xlsx"])
        datum_value = "data:image/png;base64," + base64.b64encode(image_bytes()).decode()
        self.assertEqual(web.detect(drag(html=f'<img src="{datum_value}">'))[0].data, image_bytes())

    def test_what_is_ignored(self):
        self.assertEqual(self.names(url="https://a.b/article", names=("Article.url",)), [])
        self.assertEqual(self.names(url="https://a.b/index.html"), [])
        self.assertEqual(self.names(html='<p>Text <img src="https://a.b/c.png"></p>'), [])
        self.assertEqual(self.names(url="javascript:alert(1)"), [])
        self.assertEqual(self.names(html='<img src="file:///C:/Windows/win.png">'), [])
        self.assertEqual(web.detect(drag()), [])
        mime = QMimeData()
        mime.setData(web._DESCRIPTOR, b"\xff\xff\xff\xff short")
        self.assertEqual(web.detect(mime), [])

    def test_dangerous_names(self):
        for bad_item, good_one in {"..\\..\\Windows\\a.png": "a.png", "/etc/../b.png": "b.png", "con.png": "_con.png",
                            'x:"y|z?.png': "x__y_z_.png", "": "download", "...": "download", "a.png::$DATA": "a.png__$DATA"}.items():
            self.assertEqual(web._safe_name(bad_item), good_one)
        self.assertLess(len(web._safe_name("a" * 500 + ".png")), 130)

    def test_copied_text(self):
        self.assertEqual(web.from_text(" https://a.b/v.mp4 \n")[0].name, "v.mp4")
        for no in ("hello", "https://a.b/", "look https://a.b/v.mp4", ""):
            self.assertEqual(web.from_text(no), [])


class WithServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def bring(self, remote: web.Remote, stop: threading.Event | None = None) -> Path:
        return web.bring(remote, self.dir, stop or threading.Event(), lambda _f: None)

    def test_download(self):
        first = self.bring(web.Remote("photo.png", f"{self.base}/photo.png"))
        self.assertEqual(first.read_bytes(), image_bytes())
        self.assertIn("ZoneId=3", Path(f"{first}:Zone.Identifier").read_text())
        self.assertEqual(self.bring(web.Remote("photo.png", f"{self.base}/photo.png")).name, "photo (2).png")
        self.assertEqual(self.bring(web.Remote("m.jpg", f"{self.base}/liar.jpg")).name, "m.webp")

    def test_clear_failures_without_leftovers(self):
        for path, text in {"/no.png": "no longer exists", "/page.pdf": "leads to a page", "/slow.zip": "halfway|connection"}.items():
            with self.subTest(path), self.assertRaisesRegex(ConversionError, text):
                self.bring(web.Remote(f"x{path[-4:]}", self.base + path))
        stop = threading.Event()
        stop.set()
        with self.assertRaises(Cancelled):
            self.bring(web.Remote("photo.png", f"{self.base}/photo.png"), stop)
        with self.assertRaises(ConversionError):
            self.bring(web.Remote("a.docx", index=0))
        self.assertEqual(list(self.dir.iterdir()), [])

    def release_it(self, mime: QMimeData, point: QPointF | None = None) -> WheelWindow:
        self.step = self.dir / "step"
        self.downloads_done = self.dir / "Downloads"
        for what, value in {"alidade.actions.IN_PASSING": self.step, "alidade.actions.downloads": lambda: self.downloads_done,
                           "alidade.ui.wheel.downloads": lambda: self.downloads_done}.items():
            patch_obj = mock.patch(what, value)
            patch_obj.start()
            self.addCleanup(patch_obj.stop)
        wheel = WheelWindow(Config())
        self.addCleanup(wheel.deleteLater)
        wheel.probe(QPoint(500, 500))
        enters = QDragEnterEvent(QPoint(int(CENTER), int(CENTER)), Qt.DropAction.CopyAction, mime,
                                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        wheel.dragEnterEvent(enters)
        self.assertTrue(enters.isAccepted())
        self.assertEqual(wheel.state, "choose")
        if point is None:
            wheel.open_topic(0)
            point = _point(150, sum(wheel._angles(0)) / 2) + QPointF(CENTER, CENTER)
        wheel.dropEvent(QDropEvent(point, Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        return wheel

    def wait(self, wheel: WheelWindow, state: str) -> None:
        end = time.monotonic() + 20
        seen = False
        while time.monotonic() < end and not (seen and wheel.state == state):
            self.app.processEvents()
            seen = seen or wheel.state == "work"
            time.sleep(0.005)
        self.assertEqual(wheel.state, state, wheel.notice)

    def test_drop_a_chrome_image_on_a_slice(self):
        mime = drag(html=f'<img src="{self.base}/no.png">', names=("cat.png",), content=image_bytes())
        wheel = self.release_it(mime)
        self.wait(wheel, "end")
        self.assertEqual(wheel.result.errors, [])
        self.assertEqual(sorted(f.name for f in self.downloads_done.iterdir()), ["cat.jpg"])

    def test_drop_a_link_in_the_center(self):
        wheel = self.release_it(drag(url=f"{self.base}/photo.png"), QPointF(CENTER, CENTER))
        self.wait(wheel, "choose")
        self.assertEqual([r.name for r in wheel.paths], ["photo.png"])
        self.assertIn(self.step, wheel.paths[0].parents)
        self.assertFalse(self.downloads_done.exists())
        wheel.close_it()

    def test_requested_format_was_already_the_real_one(self):
        wheel = self.release_it(drag(html=f'<img src="{self.base}/café">'), QPointF(CENTER, CENTER))
        self.wait(wheel, "choose")
        self.assertEqual(wheel.paths[0].suffix, ".webp")
        wheel.close_it()

    def test_files_already_in_that_format_are_saved(self):
        wheel = self.release_it(drag(url=f"{self.base}/photo.png"), QPointF(CENTER, CENTER))
        self.wait(wheel, "choose")
        wheel._run_fetched(Action("png", "PNG", "", "fmt", "png"), None)
        self.assertEqual(wheel.result.errors, [])
        self.assertEqual([f.name for f in self.downloads_done.iterdir()], ["photo.png"])
        self.assertIn("ZoneId=3", Path(f"{self.downloads_done / 'photo.png'}:Zone.Identifier").read_text())

    def test_temp_folder_empties_itself(self):
        with mock.patch("alidade.actions.IN_PASSING", self.dir):
            old_one, new_one = self.dir / "old", self.dir / "new"
            old_one.mkdir()
            new_one.mkdir()
            os.utime(old_one, (1, 1))
            another = web.temp_folder()
        self.assertEqual(set(self.dir.iterdir()), {new_one, another})

    def test_error_and_retry(self):
        wheel = self.release_it(drag(url=f"{self.base}/no.png"))
        self.wait(wheel, "end")
        self.assertIn("no longer exists", wheel.notice)
        wheel._fetching[0].url = f"{self.base}/photo.png"
        wheel._final_action("retry")
        self.wait(wheel, "end")
        self.assertEqual(wheel.result.errors, [])
        self.assertEqual(len(wheel.result.outputs), 1)

    def in_window(self, mime: QMimeData):
        from alidade.ui.main_window import MainWindow

        patch_obj = mock.patch("alidade.actions.IN_PASSING", self.dir / "step")
        patch_obj.start()
        self.addCleanup(patch_obj.stop)
        self.v = MainWindow(Config(), mock.Mock(hotkey_taken=False))
        self.addCleanup(self.v.deleteLater)
        p = self.v.convert_page
        enters = QDragEnterEvent(QPoint(300, 300), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        p.dragEnterEvent(enters)
        if enters.isAccepted():
            p.dropEvent(QDropEvent(QPointF(300, 300), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
            end = time.monotonic() + 15
            while time.monotonic() < end and p._fetching:
                self.app.processEvents()
                time.sleep(0.005)
        return enters.isAccepted(), p

    def test_window_takes_images_and_links(self):
        for mime, name in ((drag(html=f'<img src="{self.base}/no.png">', names=("cat.png",), content=image_bytes()), "cat.png"),
                             (drag(url=f"{self.base}/photo.png"), "photo.png")):
            enters, p = self.in_window(mime)
            self.assertTrue(enters)
            self.assertEqual([r.name for r in p.selected], [name])
            self.assertFalse(p.right.isHidden() or p.busy is False)

    def test_window_says_if_it_could_not_download(self):
        enters, p = self.in_window(drag(url=f"{self.base}/no.png"))
        self.assertEqual((enters, p.selected), (True, []))
        self.assertIn("no longer exists", p.notice_text.text())
        self.assertFalse(self.in_window(drag(url="https://a.b/article"))[0])

    def test_files_from_zip_or_mail_go_to_downloads(self):
        from alidade.actions import _output_folder

        with mock.patch("alidade.actions.downloads", lambda: self.dir / "Downloads"):
            self.assertEqual(_output_folder(self.dir / "7zO1" / "a.jpg", Config()).name, "7zO1")
            with mock.patch("alidade.actions.TEMPORARY", self.dir.resolve()):
                self.assertEqual(_output_folder(self.dir / "7zO1" / "a.jpg", Config()), self.dir / "Downloads")

    def test_page_without_file_does_not_open_the_wheel(self):
        wheel = WheelWindow(Config())
        wheel.probe(QPoint(500, 500))
        mime = drag(url="https://a.b/article")
        enters = QDragEnterEvent(QPoint(320, 320), Qt.DropAction.CopyAction, mime,
                                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        wheel.dragEnterEvent(enters)
        self.assertEqual((enters.isAccepted(), wheel.state), (False, "hidden"))
        wheel.deleteLater()


if __name__ == "__main__":
    unittest.main()
