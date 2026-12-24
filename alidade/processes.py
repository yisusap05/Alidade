from __future__ import annotations

import ctypes
import errno
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

_LEFTOVERS = ("alidade-strip-", "alidade-preview-", "alidade-txt-", "alidade-map-", "alidade-recipe-", "alidade-cad-", "alidade-mathcad-",
           "alidade-svg-", "alidade-phone-", "alidade-look-", "alidade_lo_profile")
_sweep = threading.Lock()
SYSTEM = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_local = threading.local()


class ConversionError(Exception):
    pass


class NoChanges(ConversionError):
    pass


class Cancelled(ConversionError):
    def __init__(self) -> None:
        super().__init__("Canceled.")


def sweep_leftovers(days: float = 3) -> None:
    if not _sweep.acquire(blocking=False):
        return
    limit = time.time() - days * 86400
    try:
        for remainder in Path(tempfile.gettempdir()).iterdir():
            if remainder.name.startswith(_LEFTOVERS) and not remainder.name.endswith(f"_{os.getpid()}") and remainder.stat().st_mtime < limit:
                shutil.rmtree(remainder, ignore_errors=True)
    except OSError:
        pass


_swept: set[Path] = set()


def sweep_unfinished(folder: Path) -> None:
    if folder in _swept:
        return
    _swept.add(folder)
    limit = time.time() - 86400
    try:
        for remainder in folder.glob(".alidade-*"):
            if remainder.stat().st_mtime < limit:
                shutil.rmtree(remainder, ignore_errors=True) if remainder.is_dir() else remainder.unlink(missing_ok=True)
    except OSError:
        pass


class Task:
    def __init__(self, on_progress_step: Callable[[float], None] | None = None) -> None:
        self._was_cancelled = threading.Event()
        self._lock = threading.Lock()
        self._processes: set[subprocess.Popen] = set()
        self._on_progress_step = on_progress_step
        self._segment = (0.0, 1.0)

    @contextmanager
    def segment(self, start: float, width: float) -> Iterator[None]:
        previous, self._segment = self._segment, (start, width)
        try:
            yield
        finally:
            self._segment = previous
        self.progress(start + width)

    @property
    def was_cancelled(self) -> bool:
        return self._was_cancelled.is_set()

    def cancel(self) -> None:
        self._was_cancelled.set()
        with self._lock:
            processes = list(self._processes)
        for process in processes:
            _kill_it(process)

    def verify(self) -> None:
        if self.was_cancelled:
            raise Cancelled()

    def progress(self, fraction: float) -> None:
        if self._on_progress_step is not None:
            start, width = self._segment
            self._on_progress_step(start + width * max(0.0, min(1.0, fraction)))

    def _register(self, process: subprocess.Popen) -> None:
        with self._lock:
            self._processes.add(process)
        if self.was_cancelled:
            _kill_it(process)

    def _forget(self, process: subprocess.Popen) -> None:
        with self._lock:
            self._processes.discard(process)

    def __enter__(self) -> Task:
        self._previous = getattr(_local, "task", None)
        _local.task = self
        return self

    def __exit__(self, *_exc: object) -> None:
        _local.task = self._previous


def current_task() -> Task:
    return getattr(_local, "task", None) or Task()


def _kill_it(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    subprocess.run(
        [str(SYSTEM / "taskkill.exe"), "/F", "/T", "/PID", str(process.pid)],
        capture_output=True,
        creationflags=_NO_WINDOW,
        check=False,
    )


_DAMAGED = {"PackageNotFoundError", "BadZipFile", "FileDataError", "EmptyFileError", "XMLSyntaxError", "InvalidFileException", "ParseError",
            "JSONDecodeError", "UnicodeDecodeError", "UnidentifiedImageError", "BadGzipFile", "DatabaseError",
            "TTLibError", "error"}


def in_the_cloud(path: Path) -> bool:
    try:
        return bool(path.stat().st_file_attributes & 0x400000)
    except (OSError, AttributeError):
        return False


def _only_online(path: Path) -> str:
    return f"{path.name} is only in OneDrive and couldn't be downloaded. Check your connection, open it once and try again."


def _unreadable(path: Path) -> str:
    if path.is_dir():
        return ""
    try:
        with path.open("rb") as file:
            file.read(1)
    except FileNotFoundError:
        return f"{path.name} isn't there anymore: it was moved, renamed or deleted."
    except OSError as e:
        if in_the_cloud(path):
            return _only_online(path)
        return f"{path.name} is open in another program. Close it there and try again." if isinstance(e, PermissionError) else ""
    return ""


_STARTS = ((b"%PDF-", "pdf"), (b"\x89PNG\r\n", "png"), (b"\xff\xd8\xff", "jpg"), (b"GIF8", "gif"), (b"{\\rtf", "rtf"), (b"AC10", "dwg"))
_ALSO = {"jpeg": "jpg", "jfif": "jpg", "ai": "pdf", "dwt": "dwg", "doc": "rtf"}
_PICTURES = frozenset("png jpg jpeg jfif gif webp bmp tif tiff heic heif avif ico".split())
_OFFICE = {"docx": "doc", "xlsx": "xls", "pptx": "ppt"}


def _really_is(path: Path) -> str:
    extension = path.suffix.lower().lstrip(".")
    try:
        with path.open("rb") as file:
            start = file.read(8)
            if not start and not file.read(1):
                return f"{path.name} is empty: there's nothing in it."
            if extension in _OFFICE and start == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
                if "EncryptedPackage".encode("utf-16-le") in start + file.read(64_000_000):
                    return f"{path.name} is password-protected."
                return f"{path.name} is really an old .{_OFFICE[extension]} file. Rename it with that ending and try again."
    except OSError:
        return ""
    real = next((e for s, e in _STARTS if start.startswith(s)), "")
    if real in _PICTURES and extension in _PICTURES:
        return ""
    if real and real not in (extension, _ALSO.get(extension)):
        return f"{path.name} is really a {real.upper()} file. Rename it to {path.stem}.{real} and try again."
    return ""


def explain(error: Exception, path: Path) -> str:
    if isinstance(error, Cancelled):
        return str(error)
    if isinstance(error, OSError) and error.errno == errno.ENOSPC:
        return "The disk is full."
    if reason := _unreadable(path) or _really_is(path):
        return reason
    if isinstance(error, ConversionError):
        return str(error)
    if isinstance(error, PermissionError):
        return f"Windows doesn't allow it: {path.name} or its result may be open in another program."
    if isinstance(error, MemoryError):
        return f"There isn't enough free memory for {path.name}. Close other programs and try again."
    if type(error).__name__ == "DecompressionBombError":
        return f"{path.name} is too big: pictures of up to 700 megapixels can be converted."
    if "encrypted" in str(error):
        return f"{path.name} is password-protected."
    if type(error).__name__ in _DAMAGED or type(error).__name__.startswith("FzError") or re.match(r"code=\d|bad xref|is no PDF|image file is truncated|broken data stream|unrecognized data stream", str(error)):
        return f"Couldn't open {path.name}: it's damaged or not valid."
    detail = f"{type(error).__name__}: {error}" if str(error) else type(error).__name__
    return f"{path.name} couldn't be converted. If it happens again, tell us in Help. ({detail})"


class _Throttling(ctypes.Structure):
    _fields_ = [("version", wintypes.ULONG), ("which", wintypes.ULONG), ("state", wintypes.ULONG)]


class _JobLimits(ctypes.Structure):
    _fields_ = [("times", ctypes.c_int64 * 2), ("flags", wintypes.DWORD), ("sizes", ctypes.c_size_t * 2), ("count", wintypes.DWORD),
                ("affinity", ctypes.c_size_t), ("classes", wintypes.DWORD * 2), ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]


class Helper:
    def __init__(self, pid: int) -> None:
        self.pid = pid
        self._kernel = k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = k.CreateJobObjectW.restype = wintypes.HANDLE
        self._process = k.OpenProcess(0x0001 | 0x0100 | 0x0200 | 0x1000 | 0x00100000, False, pid)
        self._job = None
        if not self._process:
            return
        full = _Throttling(1, 1, 0)
        k.SetProcessInformation(wintypes.HANDLE(self._process), 4, ctypes.byref(full), ctypes.sizeof(full))
        self._job = k.CreateJobObjectW(None, None)
        if self._job and self._limit(0x2000):
            k.AssignProcessToJobObject(wintypes.HANDLE(self._job), wintypes.HANDLE(self._process))

    def _limit(self, flags: int) -> bool:
        limits = _JobLimits(flags=flags)
        return bool(self._kernel.SetInformationJobObject(wintypes.HANDLE(self._job), 9, ctypes.byref(limits), ctypes.sizeof(limits)))

    def poll(self) -> int | None:
        return 0 if not self._process or self._kernel.WaitForSingleObject(wintypes.HANDLE(self._process), 0) == 0 else None

    def let_go(self) -> None:
        if self._job:
            self._limit(0)

    def __del__(self) -> None:
        for handle in (self._job, self._process):
            if handle:
                self._kernel.CloseHandle(wintypes.HANDLE(handle))


def run_action(
    command: list[str],
    timeout: float = 300,
    on_line: Callable[[str], None] | None = None,
    cwd: str | None = None,
) -> subprocess.CompletedProcess[str]:
    task = current_task()
    task.verify()
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=errors,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_NO_WINDOW,
            cwd=cwd,
        )
        task._register(process)
        try:
            if on_line is None:
                try:
                    output, _ = process.communicate(timeout=timeout)
                except subprocess.TimeoutExpired:
                    _kill_it(process)
                    process.communicate()
                    raise
            else:
                expired = threading.Event()

                def expire() -> None:
                    expired.set()
                    _kill_it(process)

                clock = threading.Timer(timeout, expire)
                clock.daemon = True
                clock.start()
                try:
                    lines = []
                    for line in process.stdout or ():
                        lines.append(line)
                        on_line(line.strip())
                    process.wait()
                finally:
                    clock.cancel()
                    if process.stdout:
                        process.stdout.close()
                if expired.is_set():
                    raise subprocess.TimeoutExpired(command, timeout)
                output = "".join(lines)
        finally:
            task._forget(process)
        task.verify()
        errors.seek(0)
        error_text = errors.read().decode("utf-8", errors="replace")
    return subprocess.CompletedProcess(command, process.returncode, output, error_text)
