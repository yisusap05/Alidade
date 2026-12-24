from __future__ import annotations

import ctypes
import os
import re
import uuid
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

_u32 = ctypes.WinDLL("user32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_ole = ctypes.WinDLL("ole32")
_aut = ctypes.WinDLL("oleaut32")
for _name, _arguments, _answer in (
    ("GetClassNameW", (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int), ctypes.c_int),
    ("GetDlgItem", (wintypes.HWND, ctypes.c_int), wintypes.HWND),
    ("FindWindowExW", (wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR), wintypes.HWND),
    ("SendMessageTimeoutW", (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_void_p, wintypes.UINT, wintypes.UINT, ctypes.c_void_p), wintypes.LPARAM),
    ("GetWindow", (wintypes.HWND, wintypes.UINT), wintypes.HWND),
    ("GetWindowRect", (wintypes.HWND, ctypes.POINTER(wintypes.RECT)), wintypes.BOOL),
    ("GetWindowThreadProcessId", (wintypes.HWND, ctypes.POINTER(wintypes.DWORD)), wintypes.DWORD),
    ("GetAncestor", (wintypes.HWND, wintypes.UINT), wintypes.HWND),
    ("WindowFromPoint", (wintypes.POINT,), wintypes.HWND),
    ("IsWindow", (wintypes.HWND,), wintypes.BOOL),
    ("IsIconic", (wintypes.HWND,), wintypes.BOOL),
    ("IsWindowVisible", (wintypes.HWND,), wintypes.BOOL),
    ("SetForegroundWindow", (wintypes.HWND,), wintypes.BOOL),
    ("GetForegroundWindow", (), wintypes.HWND),
):
    _function = getattr(_u32, _name)
    _function.argtypes, _function.restype = _arguments, _answer
_k32.OpenProcess.restype = wintypes.HANDLE
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
_aut.SysAllocString.argtypes, _aut.SysAllocString.restype = [wintypes.LPCWSTR], ctypes.c_void_p
_aut.SysFreeString.argtypes = [ctypes.c_void_p]

_NAME, _KINDS = 1148, 1136
_OPEN, _CANCEL, _NAME_THERE = "1", "2", "1001"


@dataclass(frozen=True)
class Picker:
    window: int
    program: str
    takes: tuple[str, ...] = ()
    folder: str = ""
    replaced: bool = False
    strip: tuple[int, int, int, int] = ()

    @property
    def is_there(self) -> bool:
        return bool(_u32.IsWindow(self.window)) and bool(_u32.IsWindowVisible(self.window))

    @property
    def is_covered(self) -> bool:
        left, top, right, bottom = self.place
        spots = ((left + (right - left) * x // 8, top + (bottom - top) * y // 8) for x in (1, 4, 7) for y in (1, 4, 7))
        return not any(_u32.GetAncestor(_u32.WindowFromPoint(wintypes.POINT(*spot)), 2) == self.window for spot in spots)

    @property
    def place(self) -> tuple[int, int, int, int]:
        r = wintypes.RECT()
        _u32.GetWindowRect(self.window, ctypes.byref(r))
        return r.left, r.top, r.right, r.bottom

    @property
    def is_minimized(self) -> bool:
        return bool(_u32.IsIconic(self.window))


def _send(window: int, message: int, number: int, data: object) -> int | None:
    answer = ctypes.c_size_t()
    done = _u32.SendMessageTimeoutW(window, message, number, data, 2, 700, ctypes.byref(answer))
    return answer.value if done else None


def _class(window: int) -> str:
    text = ctypes.create_unicode_buffer(80)
    _u32.GetClassNameW(window, text, 80)
    return text.value


def _text(window: int) -> str:
    text = ctypes.create_unicode_buffer(8192)
    _send(window, 0x000D, 8192, text)
    return text.value


def _process(window: int) -> int:
    number = wintypes.DWORD()
    _u32.GetWindowThreadProcessId(window, ctypes.byref(number))
    return number.value


def _program(number: int) -> str:
    process = _k32.OpenProcess(0x1000, False, number)
    if not process:
        return ""
    text, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
    done = _k32.QueryFullProcessImageNameW(process, 0, text, ctypes.byref(size))
    _k32.CloseHandle(process)
    return Path(text.value).name.lower() if done else ""


def in_front() -> int:
    return _u32.GetForegroundWindow() or 0


def _inside(window: int, wanted: str) -> int:
    found = 0

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def look(child, _data):
        nonlocal found
        if _class(child) == wanted:
            found = child
        return not found

    _u32.EnumChildWindows(wintypes.HWND(window), look, 0)
    return found


def extensions(text: str) -> tuple[str, ...]:
    found = [e.lower() for e in re.findall(r"\*\s*\.\s*([A-Za-z0-9_]{1,12}|\*)", text)]
    return () if "*" in found else tuple(dict.fromkeys(found))


_WORDS = (
    (("pdf", "acrobat"), ("pdf",)), (("image", "picture", "photo", "imagen", "imágen", "foto", "bild"), ("jpg", "jpeg", "png")),
    (("excel", "spreadsheet"), ("xlsx",)), (("word",), ("docx",)), (("audio",), ("mp3", "wav")), (("video", "vídeo"), ("mp4",)),
)


def named(text: str) -> tuple[str, ...]:
    text = text.casefold()
    return next((takes for words, takes in _WORDS if any(w in text for w in words)), ())


def might_be(window: int) -> bool:
    return _class(window) in ("#32770", "GPUI::Window")


def recognize(window: int) -> Picker | None:
    kind = _class(window)
    if kind == "#32770" and _process(window) != os.getpid():
        return _windows_own(window)
    owner = _u32.GetWindow(window, 4) if kind == "GPUI::Window" else 0
    if owner and _process(owner) not in (_process(window), os.getpid()):
        return _replaced(window, _program(_process(owner)))
    return None


def _windows_own(window: int) -> Picker | None:
    if not _u32.GetDlgItem(window, _NAME) or not _u32.GetDlgItem(window, 1):
        return None
    kinds = _u32.GetDlgItem(window, _KINDS)
    text = _text(kinds) if kinds and _u32.IsWindowVisible(kinds) else ""
    takes = extensions(text) if "*" in text else named(text)
    folder = ""
    if (bar := _inside(window, "Breadcrumb Parent")) and (address := _u32.FindWindowExW(bar, None, "ToolbarWindow32", None)):
        folder = _text(address).partition(": ")[2]
    return Picker(window, _program(_process(window)), takes, folder if os.path.isabs(folder) else "")


def _replaced(window: int, program: str) -> Picker | None:
    try:
        parts = _Parts(window)
    except OSError:
        return None
    with parts:
        name, accept = parts.get(_NAME_THERE), parts.get(_OPEN)
        if name is None or accept is None or parts.get(_CANCEL) is None:
            return None
        if _written_in(name) or re.search(r"save|folder|guardar|carpeta|speichern|ordner|enregistrer|dossier|salva|cartella|pasta", _said(_called, accept), re.I):
            return None
        x0, y0, _x1, _y1 = _place_of(name)
        a0, a1, _a2, a3 = _place_of(accept)
        return Picker(window, program, replaced=True, strip=(x0, max(a1, y0), a0, a3))


def written(paths: list[Path]) -> str:
    return str(paths[0]) if len(paths) == 1 else " ".join(f'"{p}"' for p in paths)


def put(picker: Picker, paths: list[Path]) -> bool:
    text = written(paths)
    if picker.replaced:
        try:
            with _Parts(picker.window) as parts:
                name = parts.get(_NAME_THERE)
                if name is None:
                    return False
                _write(name, text)
                return _written_in(name) == text
        except OSError:
            return False
    box = _u32.GetDlgItem(picker.window, _NAME)
    while box and _class(box) != "Edit":
        box = _u32.FindWindowExW(box, None, "ComboBox", None) or _u32.FindWindowExW(box, None, "Edit", None)
    if not box:
        return False
    _send(box, 0x000C, 0, ctypes.create_unicode_buffer(text))
    return _text(box) == text


def to_front(picker: Picker) -> None:
    _u32.SetForegroundWindow(picker.window)


_Call = Callable[..., int]


def _method(place: int, *kinds: object) -> _Call:
    return ctypes.WINFUNCTYPE(ctypes.HRESULT, *kinds)(place, "method")


def _guid(text: str) -> ctypes.Array:
    return (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


_out = ctypes.POINTER(ctypes.c_void_p)
_release = ctypes.WINFUNCTYPE(ctypes.c_ulong)(2, "Release")
_of_window = _method(6, wintypes.HWND, _out)
_everything = _method(21, _out)
_find_all = _method(6, ctypes.c_int, ctypes.c_void_p, _out)
_count = _method(3, ctypes.POINTER(ctypes.c_int))
_one = _method(4, ctypes.c_int, _out)
_called = _method(23, _out)
_identity = _method(29, _out)
_rectangle = _method(43, ctypes.POINTER(wintypes.RECT))
_pattern = _method(14, ctypes.c_int, ctypes.c_void_p, _out)
_set_value = _method(3, ctypes.c_void_p)
_get_value = _method(4, _out)
_VALUE = 10002, _guid("a94cd8b1-0844-4cd6-9d2d-640537ab39e9")


def _said(call: _Call, thing: ctypes.c_void_p) -> str:
    text = ctypes.c_void_p()
    call(thing, ctypes.byref(text))
    try:
        return ctypes.wstring_at(text) if text else ""
    finally:
        _aut.SysFreeString(text)


class _Parts:
    def __init__(self, window: int) -> None:
        self._mine: list[ctypes.c_void_p] = []
        self._by_name: dict[str, ctypes.c_void_p] = {}
        self._started = _ole.CoInitializeEx(None, 0) in (0, 1)
        try:
            root = self._new()
            _check(_ole.CoCreateInstance(_guid("ff48dba4-60ef-4201-aa87-54103eef594e"), None, 1, _guid("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee"), ctypes.byref(root)))
            element, condition, found = self._new(), self._new(), self._new()
            _of_window(root, window, ctypes.byref(element))
            _everything(root, ctypes.byref(condition))
            _find_all(element, 4, condition, ctypes.byref(found))
            total = ctypes.c_int()
            if found:
                _count(found, ctypes.byref(total))
            for n in range(min(total.value, 400)):
                part = self._new()
                _one(found, n, ctypes.byref(part))
                self._by_name.setdefault(_said(_identity, part), part)
        except BaseException:
            self.__exit__()
            raise

    def _new(self) -> ctypes.c_void_p:
        self._mine.append(ctypes.c_void_p())
        return self._mine[-1]

    def get(self, name: str) -> ctypes.c_void_p | None:
        return self._by_name.get(name)

    def __enter__(self) -> _Parts:
        return self

    def __exit__(self, *_error: object) -> None:
        for thing in reversed(self._mine):
            if thing:
                _release(thing)
        self._mine.clear()
        self._by_name.clear()
        if self._started:
            self._started = False
            _ole.CoUninitialize()


def _check(result: int) -> None:
    if result < 0:
        raise OSError(f"0x{result & 0xFFFFFFFF:08X}")


def _place_of(part: ctypes.c_void_p) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    _rectangle(part, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def _value(part: ctypes.c_void_p) -> ctypes.c_void_p:
    value = ctypes.c_void_p()
    _pattern(part, _VALUE[0], _VALUE[1], ctypes.byref(value))
    if not value:
        raise OSError("It can't be written in")
    return value


def _write(part: ctypes.c_void_p, text: str) -> None:
    value, words = _value(part), _aut.SysAllocString(text)
    try:
        _set_value(value, words)
    finally:
        _aut.SysFreeString(words)
        _release(value)


def _written_in(part: ctypes.c_void_p) -> str:
    value = _value(part)
    try:
        return _said(_get_value, value)
    finally:
        _release(value)
