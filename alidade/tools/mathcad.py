from __future__ import annotations

import atexit
import hashlib
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import winreg
import zipfile
from collections import defaultdict
from concurrent.futures import Future
from pathlib import Path

from ..processes import SYSTEM, Cancelled, ConversionError, Helper, _kill_it, current_task, explain

_PROGRAM = "MathcadPrime.Application"
_LIMIT = 300.0
_IDLE = 15.0
_KEPT, _HOURS = 8, 24
_DISCARD = 2
_INSIDE = "mathcad/worksheet.xml"


class _Order:
    def __init__(self, source: Path, output: Path) -> None:
        self.source, self.output = source, output
        self.answer: Future = Future()
        self.dropped = threading.Event()
        self.began: float | None = None


class _NoAnswer(Exception):
    pass


_requests: queue.Queue[_Order] = queue.Queue()
_lock = threading.Lock()
_turns: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)
_thread: threading.Thread | None = None
_mine: Helper | None = None


def locate() -> Path | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{_PROGRAM}\CLSID") as key:
            clsid = winreg.QueryValue(key, None)
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"CLSID\{clsid}\LocalServer32") as key:
            command = winreg.QueryValue(key, None).strip()
    except OSError:
        return None
    text = command[1:].partition('"')[0] if command.startswith('"') else command[: command.lower().find(".exe") + 4]
    path = Path(text)
    return path if path.is_file() else None


def _running() -> set[int]:
    done = subprocess.run([str(SYSTEM / "tasklist.exe"), "/FI", "IMAGENAME eq MathcadPrime.exe", "/FO", "CSV", "/NH"], capture_output=True, text=True, errors="replace",
                          creationflags=subprocess.CREATE_NO_WINDOW, check=False)
    lines = [text_line.split('","') for text_line in done.stdout.splitlines() if text_line.startswith('"')]
    return {int(p[1]) for p in lines if len(p) > 1 and p[1].isdigit()}


def _check(source: Path) -> str:
    try:
        with source.open("rb") as file:
            if file.read(4) != b"PK\3\4":
                raise zipfile.BadZipFile
            file.seek(0)
            content = hashlib.file_digest(file, "sha1").hexdigest()
            with zipfile.ZipFile(file) as inside:
                sheet = inside.read(_INSIDE)
                edges = b"".join(inside.read(n) for n in inside.namelist() if n.startswith(("mathcad/header", "mathcad/footer")) and n.endswith(".xml"))
    except OSError as e:
        raise ConversionError(explain(e, source)) from e
    except Exception as e:
        raise ConversionError(f"{source.name} isn't a valid Mathcad Prime worksheet: it may be damaged or empty.") from e
    return "" if b"READ" in sheet or b"xcel" in sheet or b"date" in edges.lower() else content


def convert(source: Path, target: Path) -> Path:
    content = _check(source)
    if (program := locate()) is None:
        raise ConversionError("Worksheets need Mathcad Prime installed on this PC.")
    with tempfile.TemporaryDirectory(prefix="alidade-mathcad-", ignore_cleanup_errors=True) as tmp:
        output = Path(tmp) / f"{target.stem}.pdf"
        if content:
            turn = _turns[content]
            while not turn.acquire(timeout=0.1):
                current_task().verify()
            try:
                kept = _shelf() / f"{hashlib.sha1(f'{content} {program}'.encode()).hexdigest()}.pdf"
                if not _copy(kept, output):
                    _wait(source.resolve(), output)
                    _keep(output, kept)
            finally:
                turn.release()
        else:
            _wait(source.resolve(), output)
        if target.suffix.lower() == ".pdf":
            shutil.move(output, target)
            return target
        from ..converters import render_pdf_to_image
        from ..kinds import format_of

        return render_pdf_to_image(output, target, format_of(target)).output_path or target


def _shelf() -> Path:
    return Path(tempfile.gettempdir()) / "alidade-mathcad-kept"


def _copy(kept: Path, output: Path) -> bool:
    try:
        if time.time() - kept.stat().st_mtime > _HOURS * 3600:
            return False
        shutil.copyfile(kept, output)
        return True
    except OSError:
        return False


def _keep(output: Path, kept: Path) -> None:
    try:
        kept.parent.mkdir(exist_ok=True)
        draft = kept.with_suffix(f".{threading.get_ident()}")
        shutil.copyfile(output, draft)
        os.replace(draft, kept)
        others = sorted(kept.parent.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
        for n, old in enumerate(others):
            if n >= _KEPT or time.time() - old.stat().st_mtime > _HOURS * 3600:
                old.unlink(missing_ok=True)
    except OSError:
        pass


def _wait(source: Path, output: Path) -> None:
    global _thread
    task, order = current_task(), _Order(source, output)
    task.verify()
    with _lock:
        _requests.put(order)
        if _thread is None:
            _thread = threading.Thread(target=_work, daemon=True, name="mathcad")
            _thread.start()
    while not order.answer.done():
        passed = time.monotonic() - order.began if order.began else 0.0
        if task.was_cancelled or passed > _LIMIT:
            order.dropped.set()
            if order.began and _mine is not None and not _in_sight(_mine.pid):
                _kill_it(_mine)
            if task.was_cancelled:
                raise Cancelled()
            raise ConversionError("Mathcad took too long. Open it once by hand: it may be asking for something, such as its license.")
        task.progress(min(0.95, passed / (passed + 12)))
        time.sleep(0.1)
    order.answer.result()


def _work() -> None:
    global _thread
    import pythoncom

    pythoncom.CoInitialize()
    app = None
    try:
        while True:
            try:
                order = _requests.get(timeout=_IDLE)
            except queue.Empty:
                with _lock:
                    if not _requests.empty():
                        continue
                    _thread = None
                break
            if order.dropped.is_set():
                continue
            order.began = time.monotonic()
            app = _attend(order, app)
    finally:
        _finish(app)
        app = None
        pythoncom.CoUninitialize()


def _attend(order: _Order, app):
    error: Exception | None = None
    for attempt in (1, 2):
        try:
            if app is None:
                app = _start()
            if not order.dropped.is_set():
                _save(app, order.source, order.output)
            order.answer.set_result(None)
            return app
        except ConversionError as e:
            order.answer.set_exception(e)
            return app
        except Exception as e:
            error = e
            _finish(app)
            app = None
            if order.dropped.is_set():
                break
    if isinstance(error, _NoAnswer):
        error = ConversionError(f"Mathcad couldn't open {order.source.name}. It may have been made with a newer version.")
        order.answer.set_exception(error)
        return None
    error = ConversionError(f"Mathcad isn't answering. Open it once by hand to see if it asks for something, close it and try again. ({_reason(error)})")
    order.answer.set_exception(error)
    if not order.dropped.is_set():
        while not _requests.empty():
            _requests.get().answer.set_exception(error)
    return None


def _start():
    global _mine
    import win32com.client

    before = _running()
    try:
        app = win32com.client.DispatchEx(_PROGRAM)
    except Exception:
        for pid in _running() - before:
            _kill_it(Helper(pid))
        raise
    new_ones = _running() - before
    _mine = Helper(new_ones.pop()) if not before and new_ones else None
    if _mine is not None:
        atexit.register(_kill_it, _mine)
        ready = threading.Event()
        threading.Thread(target=_keep_hidden, args=(_mine.pid, ready), daemon=True, name="mathcad-hidden").start()
        try:
            app.Worksheets.Count
        finally:
            ready.set()
    return app


def _windows(pid: int) -> list[tuple[int, str]]:
    import win32gui
    import win32process

    found: list[tuple[int, str]] = []

    def each(window: int, _: object) -> bool:
        if win32gui.IsWindowVisible(window) and win32process.GetWindowThreadProcessId(window)[1] == pid:
            if "Mathcad" in (title := win32gui.GetWindowText(window)):
                found.append((window, title))
        return True

    win32gui.EnumWindows(each, None)
    return found


def _in_sight(pid: int) -> bool:
    try:
        return bool(_windows(pid))
    except Exception:
        return False


def _keep_hidden(pid: int, ready: threading.Event) -> None:
    import win32con
    import win32gui

    while not ready.wait(0.015):
        try:
            for window, title in _windows(pid):
                if title.endswith("Untitled"):
                    win32gui.ShowWindowAsync(window, win32con.SW_HIDE)
        except Exception:
            pass


def _finish(app) -> None:
    global _mine
    helper, _mine = _mine, None
    if helper is None:
        return
    atexit.unregister(_kill_it)
    try:
        if _in_sight(helper.pid) or app is not None and app.Visible:
            helper.let_go()
            return
        if app is not None:
            app.Quit(_DISCARD)
    except Exception:
        if _in_sight(helper.pid):
            helper.let_go()
            return
    end = time.monotonic() + 5
    while helper.poll() is None and time.monotonic() < end:
        time.sleep(0.1)
    _kill_it(helper)


def _save(app, source: Path, output: Path) -> None:
    sheets = app.Worksheets
    open_ones = {os.path.normcase(sheets.Item(i).FullName or "") for i in range(sheets.Count)}
    if os.path.normcase(str(source)) in open_ones:
        copy = output.with_name(f"{source.stem} (copy).mcdx")
        shutil.copyfile(source, copy)
        source = copy
    sheet = app.Open(str(source))
    if sheet is None:
        raise _NoAnswer(source.name)
    try:
        sheet.SaveAs(str(output))
    finally:
        sheet.Close(_DISCARD)
    if not output.is_file() or not output.stat().st_size:
        raise ConversionError("Mathcad didn't produce the PDF. It needs Mathcad Prime 6 or newer and the “Microsoft Print to PDF” printer.")


def _reason(error: Exception | None) -> str:
    info = getattr(error, "excepinfo", None)
    return str((info and info[2]) or getattr(error, "strerror", None) or error).strip()
