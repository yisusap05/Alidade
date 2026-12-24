from __future__ import annotations

import ctypes
import gc
import getpass
import json
import os
import subprocess
import time
from ctypes import wintypes

from PySide6.QtNetwork import QLocalSocket

CHANNEL = f"Alidade-{getpass.getuser()}"

_k32 = ctypes.WinDLL("kernel32")
_k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_k32.CreateMutexW.restype = wintypes.HANDLE
_k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_k32.ReleaseMutex.argtypes = [wintypes.HANDLE]
_k32.GetCurrentProcess.restype = wintypes.HANDLE
_place_held = None


def _send(message: dict) -> QLocalSocket | None:
    socket_link = QLocalSocket()
    socket_link.connectToServer(CHANNEL)
    if not socket_link.waitForConnected(400):
        return None
    socket_link.write(json.dumps(message).encode() + b"\n")
    socket_link.waitForBytesWritten(1000)
    return socket_link


def notify_other(message: dict) -> bool:
    socket_link = _send(message)
    if socket_link is None:
        return False
    socket_link.disconnectFromServer()
    return True


def _take_place(wait_time: int) -> bool:
    global _place_held
    if _place_held is None:
        _place_held = _k32.CreateMutexW(None, False, f"Local\\{CHANNEL}")
    return _k32.WaitForSingleObject(_place_held, wait_time) in (0, 0x80)


def release_place() -> None:
    if _place_held is not None:
        _k32.ReleaseMutex(_place_held)


def enter(message: dict) -> bool:
    end = time.monotonic() + 8
    while not notify_other(message):
        if _take_place(100) or time.monotonic() > end:
            return True
    return False


def free() -> bool:
    if not _take_place(500):
        return False
    release_place()
    return True


def ask_for_place() -> dict | None:
    socket_link = _send({"handover": True})
    if socket_link is None:
        return None
    response = b""
    while not response.endswith(b"\n"):
        if not socket_link.waitForReadyRead(5000):
            return None
        response += bytes(socket_link.readAll().data())
    said = json.loads(response)
    return said if said.get("ok") and _take_place(10_000) else None


def spawn_copy() -> None:
    from ..shell_ext import _program

    subprocess.Popen(f"{_program()} --handover", env=os.environ | {"PYINSTALLER_RESET_ENVIRONMENT": "1"}, close_fds=True)


class _Memory(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("failures", wintypes.DWORD)] + [
        (n, ctypes.c_size_t) for n in ("peak", "busy", "a", "b", "c", "d", "paged", "peak_paged", "private")]


_k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
_k32.SetProcessWorkingSetSize.argtypes = [wintypes.HANDLE, ctypes.c_size_t, ctypes.c_size_t]


def _measure() -> _Memory:
    data = _Memory(cb=ctypes.sizeof(_Memory))
    _k32.K32GetProcessMemoryInfo(_k32.GetCurrentProcess(), ctypes.byref(data), data.cb)
    return data


def memory() -> int:
    return _measure().private


def occupied() -> int:
    return _measure().busy


def give_back() -> None:
    gc.collect()
    _k32.SetProcessWorkingSetSize(_k32.GetCurrentProcess(), ctypes.c_size_t(-1), ctypes.c_size_t(-1))
