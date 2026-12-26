import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer
from PySide6.QtWidgets import QApplication

from alidade import diary, update
from alidade.config import Config
from alidade.processes import ConversionError
from alidade.ui import handover
from alidade.ui.resident import Resident
from alidade.ui.watcher import Watcher

ROOT = Path(__file__).resolve().parent.parent

RESIDENT = r'''
import json, sys, threading
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from alidade.config import Config
from alidade.ui import handover
handover.CHANNEL, paper, folder = sys.argv[1:4]
from alidade.ui.resident import Resident
app = QApplication([])
app.setQuitOnLastWindowClosed(False)
Config.save = lambda self: None
c = Config(hotkey_enabled=False, drag_enabled=False, shake_enabled=False)
c.watch_folders = [{"folder": folder, "target_format": "jpg", "active": True}]
seen_files = None
if paper == "handover":
    said = handover.ask_for_place()
    if said is None:
        print("cannot", flush=True)
        sys.exit(3)
    seen_files = said["seen"]
elif not handover.enter({"show": False}):
    print("already another", flush=True)
    sys.exit(4)
r = Resident(app, c, seen_files)
if paper == "is_busy":
    r.wheel.state = "choose"
print("ready " + json.dumps(seen_files), flush=True)
sys.exit(app.exec())
'''


def _wait(condition, seconds: float = 15) -> bool:
    app = QApplication.instance() or QApplication([])
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            return False
        app.processEvents()
        time.sleep(0.01)
    return True


class Watch(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        patch_obj = unittest.mock.patch.object(Config, "save", lambda _s: None)
        patch_obj.start()
        self.addCleanup(patch_obj.stop)
        self.config = Config(watch_folders=[{"folder": str(self.dir), "target_format": "jpg", "active": True}])

    def watch(self, seen_files=None) -> Watcher:
        v = Watcher(self.config)
        v.apply(seen_files)
        self.addCleanup(lambda: (v.wait(), v.deleteLater()))
        return v

    def test_converts_new_files_and_only_those(self):
        Image.new("RGB", (20, 20), "red").save(self.dir / "old.png")
        v = self.watch()
        Image.new("RGB", (20, 20), "blue").save(self.dir / "new.png")
        self.assertTrue(_wait(lambda: self.config.history and not v.is_busy))
        self.assertTrue((self.dir / "new.jpg").is_file())
        self.assertFalse((self.dir / "old.jpg").exists())
        self.assertTrue(self.config.history[0]["ok"])

    def test_waits_until_the_copy_ends(self):
        Image.effect_noise((300, 300), 90).save(self.dir / "source.bin", "PNG")
        data = (self.dir / "source.bin").read_bytes()
        v = self.watch()
        with (self.dir / "large.png").open("wb") as f:
            for i in range(3):
                f.write(data[i * len(data) // 3 : (i + 1) * len(data) // 3])
                f.flush()
                _wait(lambda: False, 0.5)
                self.assertFalse((self.dir / "large.jpg").exists())
        self.assertTrue(_wait(lambda: self.config.history and not v.is_busy))
        self.assertTrue(self.config.history[0]["ok"], self.config.history[0])

    def test_does_not_convert_when_off(self):
        self.config.watch_folders[0]["active"] = False
        v = self.watch()
        Image.new("RGB", (20, 20)).save(self.dir / "a.png")
        _wait(lambda: False, 0.5)
        self.assertFalse(v.is_busy)

    def test_nothing_is_lost_during_the_handover(self):
        Image.new("RGB", (20, 20)).save(self.dir / "known.png")
        Image.new("RGB", (20, 20)).save(self.dir / "meanwhile.png")
        v = self.watch({str(self.dir): ["known.png"]})
        self.assertTrue(_wait(lambda: self.config.history and not v.is_busy))
        self.assertEqual([p.name for p in self.dir.glob("*.jpg")], ["meanwhile.jpg"])


class QuickPass(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.user = f"test-{uuid.uuid4().hex}"
        patch = unittest.mock.patch.dict(os.environ, {"LOGNAME": self.user})
        patch.start()
        self.addCleanup(patch.stop)

    def launch(self, *arguments):
        code = "import sys; from alidade import start; start.interface = lambda *a, **k: 7; start.main(); "
        return subprocess.Popen([sys.executable, "-c", code + "sys.exit(9)", *arguments], cwd=ROOT)

    def test_the_running_copy_gets_every_click_and_file(self):
        server = QLocalServer()
        self.assertTrue(server.listen(f"Alidade-{self.user}"))
        self.addCleanup(server.close)
        heard = []

        def serve():
            while link := server.nextPendingConnection():
                read = lambda e=link: [heard.append(json.loads(bytes(e.readLine().data()))) for _ in iter(e.canReadLine, False)]
                link.readyRead.connect(read)
                read()

        server.newConnection.connect(serve)
        file = str(ROOT / "ñandú é.txt")
        for arguments in ([], ["--shell", file]):
            process = self.launch(*arguments)
            _wait(lambda: process.poll() is not None, 20)
            self.assertEqual(process.returncode, 0)
        _wait(lambda: len(heard) == 2, 5)
        self.assertEqual(heard, [{"show": True}, {"wheel": [os.path.realpath(file)]}])

    def test_with_nobody_running_it_opens_as_always(self):
        self.assertEqual(self.launch().wait(20), 7)


class NewVersion(unittest.TestCase):
    def setUp(self):
        from alidade.ui import card, release

        self.app = QApplication.instance() or QApplication([])
        self.cards = []

        class Stand(QObject):
            skipped, see_all = Signal(str), Signal()

            def __init__(card_self, found, *_rest):
                super().__init__()
                self.cards.append(found.version)

            setWindowIcon = appear = lambda *_: None

        self.found, self.disturb = [], False
        for where, name, value in ((Config, "save", lambda _s: None), (release, "ReleaseCard", Stand), (update, "search", self.search),
                                   (card, "would_disturb", lambda: self.disturb), (handover, "CHANNEL", f"alidade-test-{uuid.uuid4().hex}")):
            patch = unittest.mock.patch.object(where, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.asked = 0
        self.config = Config(hotkey_enabled=False, drag_enabled=False)
        self.resident = Resident(self.app, self.config)
        self.addCleanup(self.resident.deleteLater)

    def search(self):
        self.asked += 1
        answer = self.found[0] if self.found else None
        if isinstance(answer, Exception):
            raise answer
        return answer

    def look(self):
        self.resident._look_for_version()
        _wait(lambda: not self.resident._looking, 5)

    def test_a_version_published_the_same_day_is_announced(self):
        self.look()
        self.look()
        self.assertEqual((self.asked, self.cards), (1, []))
        self.found = [update.Release("9.0.0", "https://x", 1, "0" * 64)]
        self.config.last_check = f"{datetime.now() - timedelta(hours=5):%Y-%m-%dT%H:%M:%S}"
        self.look()
        self.assertEqual((self.asked, self.cards), (2, ["9.0.0"]))
        self.resident._card = None
        self.config.last_check = "2020-01-01"
        self.look()
        self.assertEqual(self.cards, ["9.0.0"])
        self.config.last_check, self.config.last_notice = "2020-01-01", "9.0.0 2020-01-01"
        self.look()
        self.assertEqual(self.cards, ["9.0.0"] * 2)

    def test_without_internet_it_tries_again(self):
        self.found = [ConversionError("offline")]
        self.look()
        self.assertEqual(self.config.last_check, "")
        self.look()
        self.assertEqual(self.asked, 1)
        self.resident._next_look = 0
        self.found = [update.Release("9.0.0", "https://x", 1, "0" * 64)]
        self.look()
        self.assertEqual((self.asked, self.cards), (2, ["9.0.0"]))
        self.assertTrue(self.config.last_check)

    def test_it_waits_during_a_full_screen_and_is_not_forgotten(self):
        self.disturb = True
        self.found = [update.Release("9.0.0", "https://x", 1, "0" * 64)]
        self.resident._look_for_version()
        _wait(lambda: False, 0.4)
        self.assertEqual((self.cards, self.config.last_check, self.resident._looking), ([], "", True))

    def test_a_skipped_version_or_turned_off(self):
        self.found = [update.Release("9.0.0", "https://x", 1, "0" * 64)]
        self.config.skipped_version = "9.0.0"
        self.look()
        self.config.check_updates, self.config.last_check = False, ""
        self.look()
        self.assertEqual((self.asked, self.cards), (1, []))


class Lightness(unittest.TestCase):
    def test_resident_and_window_do_not_load_heavy_modules(self):
        code = ("import sys, alidade.ui.resident, alidade.ui.main_window\n"
                  "print([m for m in ('numpy', 'cv2', 'PIL', 'pymupdf', 'docx', 'openpyxl', 'http.client') if m in sys.modules])")
        r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.stdout.strip(), "[]", r.stderr)


class AtRest(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])

    def test_gives_the_ram_back(self):
        filled = bytearray(os.urandom(1 << 20) * 40)
        before = handover.occupied()
        handover.give_back()
        self.assertLess(handover.occupied(), before - 30_000_000)
        self.assertEqual(len(filled), 40 << 20)

    def test_only_when_it_has_rested_and_there_is_something_to_give(self):
        from alidade.ui import resident

        def resting(still, occupied, pending=False):
            me = unittest.mock.Mock(_light_memory=30_000_000, _quiet=3_000_000, main_window=None, _requested=0.0)
            me._still_since = time.monotonic() - still
            me._nothing_pending.return_value = not pending
            with unittest.mock.patch.multiple(resident.handover, give_back=unittest.mock.DEFAULT, occupied=lambda: occupied, memory=lambda: 30_000_000) as fake:
                resident.Resident._rest_now(me)
            return fake["give_back"].called

        self.assertTrue(resting(20, 60_000_000))
        self.assertFalse(resting(5, 60_000_000))
        self.assertFalse(resting(20, 9_000_000))
        self.assertFalse(resting(20, 60_000_000, pending=True))

    def test_looks_at_the_mouse_less_often_with_nobody_there(self):
        from alidade.ui import activation

        look = activation.Lookout()
        self.addCleanup(look.deleteLater)
        look.configure(True, "ctrl", True)
        with unittest.mock.patch.object(activation, "_pressed_one", return_value=False):
            for quiet, pace in ((10_000, look.AWAY), (0, look.IDLE), (10_000, look.AWAY)):
                with unittest.mock.patch.object(activation, "_quiet_for", return_value=quiet):
                    look._look()
                self.assertEqual(look._clock.interval(), pace)
        with unittest.mock.patch.object(activation, "_pressed_one", return_value=True), unittest.mock.patch.object(look, "_is_own", return_value=False):
            look._look()
        self.assertEqual(look._clock.interval(), look.ACTIVE)
        look._clock.stop()


class Handover(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.channel = f"Alidade-test-{uuid.uuid4().hex}"
        patch_obj = unittest.mock.patch.object(handover, "CHANNEL", self.channel)
        patch_obj.start()
        self.addCleanup(patch_obj.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def spawn(self, paper: str) -> subprocess.Popen:
        p = subprocess.Popen([sys.executable, "-c", RESIDENT, self.channel, paper, self._tmp.name], cwd=ROOT, stdout=subprocess.PIPE,
                             text=True, env=os.environ | {"QT_QPA_PLATFORM": "offscreen", "APPDATA": self._tmp.name})
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close()))
        return p

    def test_clean_copy_takes_the_place(self):
        (Path(self._tmp.name) / "done.txt").write_text("x")
        old_one = self.spawn("normal")
        self.assertTrue(old_one.stdout.readline().startswith("ready"))
        new_one = self.spawn("handover")
        self.assertEqual(json.loads(new_one.stdout.readline().removeprefix("ready ")), {self._tmp.name: ["done.txt"]})
        self.assertEqual(old_one.wait(10), 0)
        self.assertEqual(self.spawn("normal").wait(20), 4)
        self.assertTrue(handover.notify_other({"quit": True}))
        self.assertEqual(new_one.wait(10), 0)

    def test_does_not_leave_while_busy(self):
        old_one = self.spawn("is_busy")
        self.assertTrue(old_one.stdout.readline().startswith("ready"))
        self.assertEqual(self.spawn("handover").wait(20), 3)
        self.assertIsNone(old_one.poll())
        self.assertTrue(handover.notify_other({"quit": True}))
        self.assertEqual(old_one.wait(10), 0)

    def test_two_at_once_do_not_both_stay(self):
        several = [self.spawn("normal") for _ in range(3)]
        self.assertEqual(sorted(p.stdout.readline().split()[0] for p in several), ["already", "already", "ready"])
        self.assertTrue(handover.notify_other({"quit": True}))

    def test_the_diary_says_why_it_closed(self):
        old_one = self.spawn("normal")
        old_one.stdout.readline()
        new_one = self.spawn("handover")
        new_one.stdout.readline()
        self.assertTrue(handover.notify_other({"quit": True}))
        new_one.wait(10)
        lines = (Path(self._tmp.name) / "Alidade" / diary.FILE.name).read_text("utf-8").splitlines()[-2:]
        self.assertEqual([line.partition("asked to close: ")[2] for line in lines], ["a clean copy takes over", "the installer or --quit"])

    def test_does_not_stay_with_nobody_to_relieve(self):
        self.assertEqual(self.spawn("handover").wait(20), 3)


class Diary(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, value in (("FILE", Path(tmp.name) / "diary.txt"), ("_reason", "")):
            patch = unittest.mock.patch.object(diary, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def last(self) -> str:
        return diary.FILE.read_text("utf-8").splitlines()[-1]

    def test_one_that_vanished_is_told_once(self):
        diary.FILE.write_text("2026-12-24 11:02:28  999999  starts, in the background\nsomething else\n", "utf-8")
        diary.begin("with its window")
        self.assertIn("(999999 never wrote its end", self.last())
        diary.closing("one")
        diary.closing("two")
        self.assertIn("asked to close: one", self.last())
        diary.end(0)
        self.assertTrue(self.last().endswith("ends, code 0"))
        diary.begin("again")
        self.assertTrue(self.last().endswith("starts, again"))
        diary.begin("while the other is still open")
        self.assertTrue(self.last().endswith("still open"))

    def test_leaving_without_a_reason_and_not_growing(self):
        diary.end(3)
        self.assertIn("nobody in the app asked", self.last())
        diary.FILE.write_text("x\n" * 5000, "utf-8")
        diary.begin("now")
        self.assertLess(len(diary.FILE.read_text("utf-8").splitlines()), 150)
        with unittest.mock.patch.object(diary, "FILE", Path("Z:/nowhere/diary.txt")):
            diary.begin("without a disk")


if __name__ == "__main__":
    unittest.main()
