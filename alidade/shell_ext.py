from __future__ import annotations

import sys
import winreg
from pathlib import Path

_CLASSES = r"Software\Classes"
_MENUS = (r"*\shell\Alidade", r"Directory\shell\Alidade")
_START = r"Software\Microsoft\Windows\CurrentVersion\Run"
_TITLE = "Convert with Alidade"


def _program() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    interpreter = Path(sys.executable)
    no_console = interpreter.with_name("pythonw.exe")
    main_py = Path(__file__).resolve().parent.parent / "main.py"
    return f'"{no_console if no_console.is_file() else interpreter}" "{main_py}"'


def _icon() -> str:
    if getattr(sys, "frozen", False):
        return sys.executable
    return str(Path(__file__).resolve().parent / "resources" / "alidade.ico")


def menu_command() -> str:
    return f'{_program()} --shell "%1"'


def _read(key: str, value: str = "") -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as open_one:
            return str(winreg.QueryValueEx(open_one, value)[0])
    except OSError:
        return None


def menu_installed() -> bool:
    return _read(rf"{_CLASSES}\{_MENUS[0]}\command") is not None


def install_menu() -> None:
    for menu in _MENUS:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{_CLASSES}\{menu}") as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, _TITLE)
            winreg.SetValueEx(key, "Icon", 0, winreg.REG_SZ, _icon())
            winreg.SetValueEx(key, "MultiSelectModel", 0, winreg.REG_SZ, "Player")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{_CLASSES}\{menu}\command") as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, menu_command())


def remove_menu() -> None:
    for menu in _MENUS:
        for key in (rf"{_CLASSES}\{menu}\command", rf"{_CLASSES}\{menu}"):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
            except FileNotFoundError:
                pass


def repair() -> None:
    if menu_installed() and _read(rf"{_CLASSES}\{_MENUS[0]}\command") != menu_command():
        install_menu()
    if starts_with_windows() and _read(_START, "Alidade") != _startup_command():
        set_startup(True)


def _startup_command() -> str:
    return f"{_program()} --background"


def starts_with_windows() -> bool:
    return _read(_START, "Alidade") is not None


def set_startup(active: bool) -> None:
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _START) as key:
        if active:
            winreg.SetValueEx(key, "Alidade", 0, winreg.REG_SZ, _startup_command())
        else:
            try:
                winreg.DeleteValue(key, "Alidade")
            except FileNotFoundError:
                pass
