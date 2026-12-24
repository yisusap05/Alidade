from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

from PySide6.QtCore import QObject, QTimer, Signal

from .. import pickers
from ..pickers import Picker

_u32 = ctypes.WinDLL("user32", use_last_error=True)
_Notice = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
_u32.SetWinEventHook.argtypes = [wintypes.UINT, wintypes.UINT, wintypes.HMODULE, _Notice, wintypes.DWORD, wintypes.DWORD, wintypes.UINT]
_u32.SetWinEventHook.restype = wintypes.HANDLE
_u32.UnhookWinEvent.argtypes = [wintypes.HANDLE]


class Openings(QObject):
    opened = Signal(object)
    _seen = Signal(int, int, object)
    _WAITS = (60, 250, 600, 1200)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._hook = None
        self._call = _Notice(self._on_front)
        self._last = 0
        self._seen.connect(self._on_seen)

    def listen(self, on: bool) -> None:
        if on and not self._hook:
            self._hook = _u32.SetWinEventHook(3, 3, None, self._call, 0, 0, 2)
        elif not on and self._hook:
            _u32.UnhookWinEvent(self._hook)
            self._hook = None

    def _on_front(self, _hook, _event, window, thing, _child, _thread, _time) -> None:
        if window and not thing and pickers.might_be(window):
            self._last = window
            self._try(window, 0)

    def _try(self, window: int, turn: int) -> None:
        def ask() -> None:
            try:
                found = pickers.recognize(window)
            except OSError:
                found = None
            try:
                self._seen.emit(window, turn, found)
            except RuntimeError:
                pass

        QTimer.singleShot(self._WAITS[turn], self, lambda: threading.Thread(target=ask, daemon=True, name="picker").start())

    def _on_seen(self, window: int, turn: int, found: Picker | None) -> None:
        if window != self._last:
            return
        half_made = found is not None and not found.replaced and not found.takes and not found.folder and turn < 2
        if found is not None and not half_made:
            self.opened.emit(found)
        elif turn + 1 < len(self._WAITS):
            self._try(window, turn + 1)
