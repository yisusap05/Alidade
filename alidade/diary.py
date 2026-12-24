from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from datetime import datetime

from .config import APP_DIR

FILE = APP_DIR / "diary.txt"
_MOST = 200
_reason = ""


def note(text: str) -> None:
    try:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        _add(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {os.getpid():>6}  {text}\r\n".encode())
    except OSError:
        pass


def _add(line: bytes) -> None:
    kernel = ctypes.WinDLL("kernel32")
    kernel.CreateFileW.restype = wintypes.HANDLE
    file = kernel.CreateFileW(str(FILE), 0x0004, 7, None, 4, 0x80, None)
    if file in (None, wintypes.HANDLE(-1).value):
        return
    kernel.WriteFile(wintypes.HANDLE(file), line, len(line), ctypes.byref(wintypes.DWORD()), None)
    kernel.CloseHandle(wintypes.HANDLE(file))


def begin(how: str) -> None:
    try:
        lines = FILE.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    if len(lines) > _MOST:
        lines = lines[-_MOST // 2 :]
        try:
            FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass
    cut = [pid for pid in _without_end(lines) if not _alive(int(pid))]
    note(f"starts, {how}" + (f" ({', '.join(cut)} never wrote its end: closed by force, by a crash or by turning off the computer)" if cut else ""))


def _alive(pid: int) -> bool:
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = wintypes.HANDLE
    process = kernel.OpenProcess(0x00100000, False, pid)
    if not process:
        return False
    running = kernel.WaitForSingleObject(wintypes.HANDLE(process), 0) == 0x102
    kernel.CloseHandle(wintypes.HANDLE(process))
    return running


def _without_end(lines: list[str]) -> list[str]:
    open_ones: dict[str, None] = {}
    for line in lines:
        parts = line.split(maxsplit=3)
        if len(parts) < 4 or not parts[2].isdigit():
            continue
        if parts[3].startswith("starts"):
            open_ones = {parts[2]: None} if "never wrote" in parts[3] else open_ones | {parts[2]: None}
        elif parts[3].startswith("ends"):
            open_ones.pop(parts[2], None)
    return list(open_ones)


def closing(reason: str) -> None:
    global _reason
    if not _reason:
        _reason = reason
        note(f"asked to close: {reason}")


def end(code: int) -> None:
    note(f"ends, code {code}" + ("" if _reason else ", and nobody in the app asked for it"))
