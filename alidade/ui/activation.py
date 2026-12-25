from __future__ import annotations

import ctypes
import time
from collections import deque
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QObject, QPoint, QTimer, Signal
from PySide6.QtGui import QCursor

_u32 = ctypes.WinDLL("user32", use_last_error=True)
_u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
_u32.GetAsyncKeyState.restype = ctypes.c_short
_u32.WindowFromPoint.argtypes = [wintypes.POINT]
_u32.WindowFromPoint.restype = wintypes.HWND
_u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_u32.GetForegroundWindow.restype = wintypes.HWND
_u32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
_u32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
_u32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
_u32.FindWindowExW.restype = wintypes.HWND
_u32.IsWindowVisible.argtypes = [wintypes.HWND]
_u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]

_KEY_NAMES = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10}
_THRESHOLD = 8
_WM_HOTKEY = 0x0312


def _pressed_one(key_name: int) -> bool:
    return bool(_u32.GetAsyncKeyState(key_name) & 0x8000)


class _LastInput(ctypes.Structure):
    _fields_ = [("size", wintypes.UINT), ("time", wintypes.DWORD)]


_last_input = _LastInput(ctypes.sizeof(_LastInput))
_ticks = ctypes.WinDLL("kernel32").GetTickCount
_ticks.restype = wintypes.DWORD


def _quiet_for() -> int:
    if not _u32.GetLastInputInfo(ctypes.byref(_last_input)):
        return 0
    return (_ticks() - _last_input.time) & 0xFFFFFFFF


class _Device(ctypes.Structure):
    _fields_ = [("page", wintypes.USHORT), ("use", wintypes.USHORT), ("mode_name", wintypes.DWORD), ("window", wintypes.HWND)]


class _Entry(ctypes.Structure):
    _fields_ = [
        ("kind", wintypes.DWORD), ("size", wintypes.DWORD), ("device", wintypes.HANDLE), ("wparam", wintypes.WPARAM),
        ("marks", wintypes.USHORT), ("_gap", wintypes.USHORT), ("buttons", wintypes.USHORT), ("wheel_steps", wintypes.USHORT),
        ("raw_data", wintypes.ULONG), ("x", wintypes.LONG), ("y", wintypes.LONG), ("extra", wintypes.ULONG),
    ]


_WM_INPUT = 0x00FF
_HEADER = _Entry.marks.offset
_DOWNLOADS_DONE = 0x0001 | 0x0004 | 0x0010
_u32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(_Device), wintypes.UINT, wintypes.UINT]
_u32.GetRawInputData.argtypes = [
    wintypes.HANDLE, wintypes.UINT, ctypes.c_void_p, ctypes.POINTER(wintypes.UINT), wintypes.UINT,
]


def listen_clicks(main_window: int | None) -> bool:
    device = _Device(1, 2, 0x0100 if main_window else 0x0001, main_window)
    return bool(_u32.RegisterRawInputDevices(ctypes.byref(device), 1, ctypes.sizeof(device)))


def click_outside(message: int, main_window: int) -> bool:
    msg = wintypes.MSG.from_address(message)
    if msg.message != _WM_INPUT:
        return False
    entry = _Entry()
    fits = wintypes.UINT(ctypes.sizeof(entry))
    read_so_far = _u32.GetRawInputData(msg.lParam, 0x10000003, ctypes.byref(entry), ctypes.byref(fits), _HEADER)
    if read_so_far in (0, 0xFFFFFFFF, -1) or entry.kind != 0 or not entry.buttons & _DOWNLOADS_DONE:
        return False
    return _u32.WindowFromPoint(msg.pt) != main_window


class Shake:
    CHANGES, AMPLITUDE, MAIN_WINDOW = 4, 45, 0.9

    def __init__(self) -> None:
        self.restart()

    def restart(self) -> None:
        self._end_point: int | None = None
        self._direction = 0
        self._turns: deque[float] = deque()

    def move_it(self, x: int, now: float) -> bool:
        if self._end_point is None:
            self._end_point = x
            return False
        delta = x - self._end_point
        if self._direction and delta * self._direction > 0:
            self._end_point = x
            return False
        if abs(delta) < self.AMPLITUDE:
            return False
        if self._direction:
            self._turns.append(now)
        self._direction, self._end_point = (1 if delta > 0 else -1), x
        while self._turns and now - self._turns[0] > self.MAIN_WINDOW:
            self._turns.popleft()
        return len(self._turns) >= self.CHANGES


class Lookout(QObject):
    starts = Signal(QPoint)
    moves = Signal(QPoint)
    drops = Signal()

    AWAY, IDLE, ACTIVE = 120, 30, 12

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.modifier = "ctrl"
        self.with_key = True
        self.with_shake = True
        self._bottom = self._armed = self._ignore = False
        self._start = QPoint()
        self._shake = Shake()
        self._clock = QTimer(self)
        self._clock.timeout.connect(self._look)

    def configure(self, with_key: bool, modifier: str, with_shake: bool) -> None:
        self.with_key, self.modifier, self.with_shake = with_key, modifier, with_shake
        if with_key or with_shake:
            self._clock.start(self.IDLE)
        else:
            self._clock.stop()

    @property
    def dragging(self) -> bool:
        return self._bottom

    def _exact_keys(self) -> bool:
        requested_ones = set(self.modifier.split("+"))
        return all(_pressed_one(code) == (name in requested_ones) for name, code in _KEY_NAMES.items())

    @staticmethod
    def _is_own() -> bool:
        point = wintypes.POINT()
        _u32.GetCursorPos(ctypes.byref(point))
        process = wintypes.DWORD()
        _u32.GetWindowThreadProcessId(_u32.WindowFromPoint(point), ctypes.byref(process))
        return process.value == QCoreApplication.applicationPid()

    def _look(self) -> None:
        bottom = _pressed_one(0x02 if _u32.GetSystemMetrics(23) else 0x01)
        if not bottom:
            if self._bottom:
                self._bottom = False
                self._clock.setInterval(self.IDLE)
                if self._armed:
                    self._armed = False
                    self.drops.emit()
            pace = self.AWAY if _quiet_for() > 3000 else self.IDLE
            if self._clock.interval() != pace:
                self._clock.setInterval(pace)
            return
        point = QCursor.pos()
        if not self._bottom:
            self._bottom, self._armed = True, False
            self._start = point
            self._ignore = self._is_own()
            self._shake.restart()
            self._clock.setInterval(self.ACTIVE)
            return
        if self._ignore:
            return
        if self._armed:
            self.moves.emit(point)
            return
        if (point - self._start).manhattanLength() < _THRESHOLD:
            return
        shaken = self.with_shake and self._shake.move_it(point.x(), time.monotonic())
        if shaken or (self.with_key and self._exact_keys()):
            self._armed = True
            self.starts.emit(point)


class _KeyFilter(QAbstractNativeEventFilter):
    def __init__(self, number: int, notify) -> None:
        super().__init__()
        self._number, self._notify = number, notify

    def nativeEventFilter(self, _kind, message):
        notice = wintypes.MSG.from_address(int(message))
        if notice.message == _WM_HOTKEY and notice.wParam == self._number:
            self._notify()
            return True, 0
        return False, 0


class Hotkey(QObject):
    pressed = Signal()
    _ID = 0xC0

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._place_held = False
        listener = _KeyFilter(self._ID, self.pressed.emit)
        QCoreApplication.instance().installNativeEventFilter(listener)

        def remove() -> None:
            if app := QCoreApplication.instance():
                app.removeNativeEventFilter(listener)

        self.destroyed.connect(remove)

    def put(self, text: str) -> bool:
        self.take_away()
        *modifiers, key_name = text.split("+")
        value = 0x4000
        for name in modifiers:
            value |= {"Alt": 1, "Ctrl": 2, "Shift": 4, "Win": 8}[name]
        code = 0x20 if key_name == "Space" else ord(key_name)
        self._place_held = bool(_u32.RegisterHotKey(None, self._ID, value, code))
        return self._place_held

    def take_away(self) -> None:
        if self._place_held:
            _u32.UnregisterHotKey(None, self._ID)
            self._place_held = False


def _active_tab(main_window: int) -> int:
    daughter = first_one = 0
    while daughter := _u32.FindWindowExW(main_window, daughter, "ShellTabWindowClass", None) or 0:
        if _u32.IsWindowVisible(daughter):
            return daughter
        first_one = first_one or daughter
    return first_one


def explorer_selection() -> list[Path]:
    import pythoncom
    import win32com.client
    from win32com.shell import shell

    front = _u32.GetForegroundWindow() or 0
    class_name = ctypes.create_unicode_buffer(64)
    _u32.GetClassNameW(front, class_name, 64)
    try:
        windows = win32com.client.Dispatch("Shell.Application").Windows()
        candidate_ones = []
        if class_name.value in ("Progman", "WorkerW"):
            empty = win32com.client.VARIANT(pythoncom.VT_EMPTY, None)
            candidate_ones.append(windows.FindWindowSW(0, empty, 8, 0, 1))
        else:
            tab = _active_tab(front)
            for i in range(windows.Count):
                main_window = windows.Item(i)
                if main_window is None or int(main_window.HWND) != front:
                    continue
                if tab:
                    vendor = main_window._oleobj_.QueryInterface(pythoncom.IID_IServiceProvider)
                    browser = vendor.QueryService(shell.SID_STopLevelBrowser, shell.IID_IShellBrowser)
                    if browser.GetWindow() != tab:
                        continue
                candidate_ones.append(main_window)
        for main_window in candidate_ones:
            if isinstance(main_window, tuple):
                main_window = main_window[0]
            elements = main_window.Document.SelectedItems()
            paths = [Path(elements.Item(i).Path) for i in range(elements.Count)]
            paths = [r for r in paths if r.exists()]
            if paths:
                return paths
    except (pythoncom.com_error, AttributeError):
        pass
    return []
