from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from .. import diary, shelf, web
from ..actions import Action, ActionResult
from ..config import Config
from ..format_request import unknown
from .controls import Menu
from .activation import Hotkey, Lookout, explorer_selection
from . import handover, motion
from .autobinder import AutoBinder
from .fits_watch import Openings
from .logo import app_icon
from .wheel import WheelWindow
from .watcher import Watcher

_GROWTH = 15_000_000
_SPARE = 12_000_000
_LOOK_EVERY = 4 * 3600
_LOOK_AGAIN = 10 * 60


class Resident(QObject):
    _release = Signal(object)
    _looked = Signal(bool)

    def __init__(self, application: QApplication, config: Config, seen_files: dict[str, list[str]] | None = None) -> None:
        super().__init__(application)
        self.config = config
        self.main_window = None
        self.hotkey_taken = False
        self._quitting = False
        self._pending: list[Path] = []
        self.fits = None
        self.openings = Openings(self)
        self.openings.opened.connect(self._offer_fit)

        self.wheel = WheelWindow(config)
        self.wheel.winId()
        self.wheel.converted.connect(self.record)
        self.wheel.config_changed.connect(self.save)
        self.wheel.open_editor.connect(self.open_editor)
        self._editors: list = []
        self.wheel.open_engines.connect(lambda: self.show_window("Engines"))
        self.wheel.open_window.connect(self.open_in_window)
        self.wheel.unused.connect(self._offer_request)
        self._offered: set[str] = set()
        self._request_card = None

        self.lookout = Lookout(self)
        self.lookout.starts.connect(self.wheel.probe)
        self.lookout.moves.connect(self.wheel.follow)
        self.lookout.drops.connect(self.wheel.released)
        self.hotkey = Hotkey(self)
        self.hotkey.pressed.connect(self.open_with_selection)

        self._join_all = QTimer(self, singleShot=True, interval=220)
        self._join_all.timeout.connect(self._open_pending)

        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._serve)
        self.server.listen(handover.CHANNEL)

        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip("Alidade")
        self.menu = Menu()
        self.menu.addAction("Open Alidade", self.show_window)
        self.menu.addAction("Wheel with what's copied", self.open_with_clipboard)
        self.menu.addAction("Search files", self.show_search)
        self._shelf_entry = self.menu.addAction("Shelf", self.show_shelf)
        self.menu.addAction("Receive from phone", lambda: self.open_editor("phone", []))
        self.menu.addSeparator()
        self.menu.addAction("Help and feedback", lambda: self.show_window("Help"))
        self.menu.addAction("Quit", lambda: self.quit_app("Quit, next to the clock"))
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(
            lambda reason: self.show_window()
            if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick)
            else None
        )
        self._notice_page: str | None = None
        self._notice = None
        self.tray.messageClicked.connect(lambda: self.show_window(self._notice_page))
        self.tray.show()
        self.apply_config()
        self.watcher = Watcher(config, self)
        self.watcher.history_changed.connect(self._refresh_recent)
        self.watcher.apply(seen_files)
        self.auto_binder = AutoBinder(config, self._open_binders, self)
        self.auto_binder.made.connect(self._on_auto_made)
        self.auto_binder.failed.connect(lambda b, why: self.notify(f"“{b.title}” couldn't be updated", why.splitlines()[0], "Binder"))
        QTimer.singleShot(3000, self, self.auto_binder.apply)
        self._release.connect(self._announce)
        self._looked.connect(self._after_look)
        self._looking = False
        self._next_look = 0.0
        self.shelf = None
        said = shelf.load()
        self._count_shelf(len(said["paths"]))
        if said["open"] and said["paths"]:
            self.show_shelf()
        self._card = None
        self._daily = QTimer(self, interval=60_000)
        self._daily.timeout.connect(self._look_for_version)
        self._daily.start()

        QTimer.singleShot(2000, self, lambda: threading.Thread(target=self._get_ready, daemon=True, name="get-ready").start())

        self._light_memory = 0
        self._quiet = 0
        self._still_since = time.monotonic()
        self._requested = 0.0
        self._rest = QTimer(self, interval=5000)
        self._rest.timeout.connect(self._rest_now)
        self._rest.start()

    def _get_ready(self) -> None:
        from ..actions import available_engines

        try:
            available_engines(self.config)
            from . import main_window
        except Exception:
            pass

    def _look_for_version(self) -> None:
        from .. import REPOSITORY

        if not REPOSITORY or not self.config.check_updates or self._looking or time.time() < self._next_look:
            return
        try:
            if 0 <= (datetime.now() - datetime.fromisoformat(self.config.last_check)).total_seconds() < _LOOK_EVERY:
                return
        except (ValueError, TypeError):
            pass
        self._looking = True
        shown = f"{datetime.now():%Y-%m-%d}"

        def look() -> None:
            from ..update import search

            try:
                release, well = search(), True
            except Exception:
                release, well = None, False
            try:
                if release and release.version != self.config.skipped_version and self.config.last_notice != f"{release.version} {shown}":
                    self._release.emit(release)
                else:
                    self._looked.emit(well)
            except RuntimeError:
                pass

        threading.Thread(target=look, daemon=True, name="new-version").start()

    def _after_look(self, well: bool) -> None:
        self._looking = False
        if well:
            self.config.last_check = f"{datetime.now():%Y-%m-%dT%H:%M:%S}"
            self.save()
        else:
            self._next_look = time.time() + _LOOK_AGAIN

    def _announce(self, release) -> None:
        from .card import would_disturb
        from .release import ReleaseCard

        if self._quitting:
            return
        if self._card is not None:
            self._after_look(True)
            return
        if would_disturb() or self.wheel.state != "hidden":
            QTimer.singleShot(300_000, lambda: self._announce(release))
            return

        def skip(version: str) -> None:
            self.config.skipped_version = version
            self.save()

        def see_all() -> None:
            self.show_window("About")
            self.main_window.page("About").releases.show_it(release)

        self._card = ReleaseCard(release, self.config, self._why_wait,
                                 lambda: self.main_window is not None and self.main_window.isVisible())
        self._card.setWindowIcon(app_icon())
        self._card.skipped.connect(skip)
        self._card.see_all.connect(see_all)
        self._card.destroyed.connect(lambda: setattr(self, "_card", None))
        self._card.appear()
        self.config.last_notice = f"{release.version} {datetime.now():%Y-%m-%d}"
        self._after_look(True)

    def _offer_request(self, paths: list[Path]) -> None:
        missing = [e for e in unknown(paths) if e not in self._offered and e not in self.config.formats_settled]
        if missing:
            QTimer.singleShot(700, self, lambda: self._offer(missing))

    def forget_offers(self) -> None:
        self._offered.clear()

    def _offer(self, extensions: list[str]) -> None:
        if not self._quitting and self._request_card is None and self.wheel.state == "hidden":
            self._offered.update(extensions)
            self.request_format(extensions)

    def request_format(self, extensions: list[str], target: str = "") -> None:
        from .request_card import RequestCard

        def settle(done: list[str]) -> None:
            self.config.formats_settled = list(dict.fromkeys([*self.config.formats_settled, *done]))[-200:]
            self.save()

        def forget() -> None:
            if self._request_card is card:
                self._request_card = None

        if self._request_card is not None:
            self._request_card.close()
        card = self._request_card = RequestCard(extensions, self.config, target)
        card.setWindowIcon(app_icon())
        card.settled.connect(settle)
        card.destroyed.connect(forget)
        card.appear()

    def _why_wait(self) -> str:
        if self.wheel.state == "work" or self.watcher.is_busy or self.auto_binder.is_busy or self.main_window is not None and self.main_window.working():
            return "Ready. It installs as soon as your files are done."
        return "Ready. It installs when you close the tool you have open." if self._editors else ""

    def apply_config(self) -> None:
        c = self.config
        self.lookout.configure(c.drag_enabled, c.drag_modifier, c.shake_enabled)
        self.hotkey.take_away()
        self.hotkey_taken = c.hotkey_enabled and not self.hotkey.put(c.hotkey)
        self.openings.listen(c.fits_enabled)

    def _open_binders(self) -> list | None:
        page = self.main_window.built("Binder") if self.main_window is not None else None
        return None if page is None else page.binders

    def _on_auto_made(self, done, pdf: Path, changed: list[str]) -> None:
        from .. import binder

        page = self.main_window.built("Binder") if self.main_window is not None else None
        if page is None or not page.made_by_itself(done, changed):
            if (kept := next((b for b in binder.load_all() if b.id == done.id), None)) is None:
                return
            binder.take_in(kept, done)
            try:
                binder.save(kept)
            except OSError:
                pass
        self.config.add_history(Path(done.items[0].path), pdf, "binder", "pdf", True, save=False)
        self.save()
        self._refresh_recent()
        names = changed[0] if len(changed) == 1 else f"{len(changed)} files"
        self.notify(f"{pdf.name} is up to date", f"It was made again because {names} changed.", "Binder")

    def _offer_fit(self, picker) -> None:
        if self._quitting or not self.config.fits_enabled or picker.program in self.config.fits_quiet or not picker.is_there:
            return
        if self.fits is not None and self.fits.picker.window == picker.window:
            return
        from .. import fits
        from .fits import FitsCard

        if picker.takes and not fits.formats(picker.takes):
            return

        def forget() -> None:
            if self.fits is card:
                self.fits = None

        def changed() -> None:
            self.save()
            self.openings.listen(self.config.fits_enabled)

        if self.fits is not None:
            self.fits.close()
        card = self.fits = FitsCard(picker, self.config)
        card.setWindowIcon(app_icon())
        card.recorded.connect(self.record)
        card.config_changed.connect(changed)
        card.destroyed.connect(forget)
        card.appear()

    def save(self) -> None:
        try:
            self.config.save()
        except OSError:
            pass

    def open_wheel(self, paths: list[Path]) -> bool:
        return self.wheel.open_item(paths, QCursor.pos())

    def open_in_window(self, paths: list[Path]) -> None:
        self.show_window()
        self.main_window.open_files_now(paths)

    def open_editor(self, name: str, paths: list[Path], on_ready=None) -> None:
        from .editors import create

        if name == "shelf":
            self.show_shelf().add(paths)
            return
        if name == "binder":
            self.show_window("Binder")
            self.main_window.page_of("Binder").receive(paths)
            return
        editor = create(name, paths, self.config)
        editor.setWindowIcon(app_icon())
        editor.ready.connect(on_ready or self._from_editor)
        if name == "phone":
            editor.open_wheel.connect(lambda r: r and self.wheel.open_item(r, QCursor.pos()))
        editor.destroyed.connect(lambda _o=None, e=editor: self._editors.remove(e) if e in self._editors else None)
        self._editors.append(editor)
        editor.show()
        editor.raise_()
        editor.activateWindow()

    def show_shelf(self):
        if self.shelf is None:
            from .shelf import Shelf

            self.shelf = Shelf(self.config)
            self.shelf.setWindowIcon(app_icon())
            self.shelf.open_wheel.connect(self.open_wheel)
            self.shelf.open_binder.connect(lambda paths: self.open_editor("binder", paths))
            self.shelf.count_changes.connect(self._count_shelf)
        if not self.shelf.isVisible() or self.shelf.fading:
            self.shelf.appear()
        self.shelf.raise_()
        return self.shelf

    def show_search(self) -> None:
        self.show_window()
        self.main_window.go_to("Search")

    def theme_changed(self) -> None:
        if self.shelf is not None:
            self.shelf.dress(self.config)

    def _count_shelf(self, count: int) -> None:
        self._shelf_entry.setText(f"Shelf ({count})" if count else "Shelf")

    def _from_editor(self, action: Action, variant, paths: list[Path]) -> None:
        if self.wheel.open_item(paths, QCursor.pos()):
            self.wheel.run_action(action, variant)

    def open_with_selection(self) -> None:
        paths = explorer_selection()
        if paths:
            self.open_wheel(paths)
        else:
            self.open_with_clipboard()

    def open_with_clipboard(self) -> None:
        data = QGuiApplication.clipboard().mimeData()
        paths = [Path(u.toLocalFile()) for u in data.urls() if u.isLocalFile()]
        if not paths and data.hasImage():
            image = QGuiApplication.clipboard().image()
            if not image.isNull():
                folder = Path.home() / "Pictures" / "Alidade"
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / f"Screenshot {datetime.now():%Y-%m-%d %H.%M.%S}.png"
                if image.save(str(path)):
                    paths = [path]
        links = [] if paths else web.from_text(data.text())
        if links and self.wheel.open_item([], QCursor.pos(), remotes=links):
            return
        if not paths or not self.open_wheel(paths):
            self.notify("Nothing chosen yet", "Select files in File Explorer, or copy a file or a screenshot.", "Wheel", 3500)

    def notify(self, title: str, text: str, page: str, ms: int = 10000) -> None:
        from .card import Notice, would_disturb

        self._notice_page = page
        if would_disturb():
            self.tray.showMessage(title, text, QSystemTrayIcon.MessageIcon.Information, ms)
            return

        def forget() -> None:
            if self._notice is card:
                self._notice = None

        if self._notice is not None:
            self._notice.close()
        card = self._notice = Notice(title, text, self.config, ms)
        card.setWindowIcon(app_icon())
        card.chosen.connect(lambda: self.show_window(page))
        card.destroyed.connect(forget)
        card.appear()

    def staying(self) -> None:
        diary.note("window closed, the app stays")
        if not self.config.tray_notice_shown:
            self.config.tray_notice_shown = True
            self.save()
            self.notify("Alidade is still here", "It waits next to the clock so the wheel is always ready. To close it, right-click its icon and choose Quit.", "Wheel")

    def receive(self, paths: list[Path]) -> None:
        self._pending += paths
        self._join_all.start()

    def _open_pending(self) -> None:
        paths, self._pending = self._pending, []
        self.open_wheel(paths)

    def _serve(self) -> None:
        while socket_link := self.server.nextPendingConnection():
            socket_link.readyRead.connect(lambda e=socket_link: self._read(e))
            socket_link.disconnected.connect(socket_link.deleteLater)
            if socket_link.canReadLine():
                self._read(socket_link)

    def _read(self, socket_link: QLocalSocket) -> None:
        while socket_link.canReadLine():
            try:
                message = json.loads(bytes(socket_link.readLine().data()))
            except ValueError:
                continue
            if not isinstance(message, dict):
                continue
            if paths := message.get("wheel"):
                self.receive([Path(r) for r in paths if isinstance(r, str)])
            elif message.get("handover"):
                self._yield_place(socket_link)
            elif message.get("quit"):
                self.quit_app("the installer or --quit")
            elif message.get("show"):
                self.show_window()

    def show_window(self, page: str | None = None) -> None:
        if self.main_window is None:
            from .main_window import MainWindow

            self.main_window = MainWindow(self.config, self)
        if isinstance(page, str):
            self.main_window.go_to(page)
        self.main_window.showNormal() if self.main_window.isMinimized() else self.main_window.show()
        self.main_window.raise_()
        self.main_window.activateWindow()
        diary.note("window shown")

    def record(self, action: Action, result: ActionResult) -> None:
        target = action.label if action.group != "fmt" else action.ext
        for source, output in result.outputs:
            self.config.add_history(source, output, source.suffix.lstrip("."), target, True, save=False)
        for source, error in result.errors:
            self.config.add_history(source, Path(), source.suffix.lstrip("."), target, False, error, save=False)
        self.save()
        self._refresh_recent()

    def _refresh_recent(self) -> None:
        if self.main_window is not None:
            self.main_window.refresh_history()

    def _nothing_pending(self) -> bool:
        return not (
            self._quitting or self._editors or self._pending or self._join_all.isActive()
            or self.wheel.state != "hidden" or self.lookout.dragging or self.watcher.is_busy or self.auto_binder.is_busy
            or self.main_window is not None and self.main_window.busy()
            or any(w.isVisible() for w in QApplication.topLevelWidgets() if w is not self.shelf)
            or any(h is not threading.main_thread() and not isinstance(h, threading._DummyThread) for h in threading.enumerate())
        )

    def _rest_now(self) -> None:
        now = time.monotonic()
        if not self._nothing_pending():
            self._still_since = now
            return
        if not self._light_memory:
            if self.main_window is None:
                self._light_memory = handover.memory()
                return
            self._light_memory = 1
        if now - self._still_since >= 10 and handover.occupied() > self._quiet + _SPARE:
            handover.give_back()
            self._quiet = handover.occupied()
        wait_time = 30 if self.main_window is not None else 180
        if now - self._still_since < wait_time or now < self._requested + 600 or handover.memory() < self._light_memory + _GROWTH:
            return
        self._requested = now
        try:
            handover.spawn_copy()
        except OSError:
            pass

    def _yield_place(self, socket_link: QLocalSocket) -> None:
        on = self._nothing_pending()
        seen_files = {c: sorted(n) for c, n in self.watcher.seen_files.items()}
        if on:
            self.hotkey.take_away()
            self.server.close()
            self.quit_app("a clean copy takes over")
        socket_link.write(json.dumps({"ok": on, "seen": seen_files}).encode() + b"\n")
        socket_link.waitForBytesWritten(2000)
        if on:
            handover.release_place()

    def quit_app(self, reason: str) -> None:
        if self._quitting:
            return
        if self.main_window is not None and not self.main_window.close_completely():
            diary.note(f"stays open, something is being made: {reason}")
            return
        diary.closing(reason)
        self.watcher.wait()
        self._quitting = motion.at_once = True
        if self.shelf is not None:
            self.shelf.leaving = True
        self.wheel.cancel()
        self.hotkey.take_away()
        self.openings.listen(False)
        self.auto_binder.cancel()
        self.tray.hide()
        self.save()
        QApplication.quit()
