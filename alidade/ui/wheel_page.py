from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .. import shell_ext
from ..config import HOTKEYS, MODIFIERS
from . import dialogs
from .controls import Button, Choice, Scroll
from .wheel_taste import WheelTaste
from .widgets import Switch, choose_files


def _label(text: str, name: str = "secondary") -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(True)
    return label


class WheelPage(QWidget):
    def __init__(self, main_window) -> None:
        super().__init__()
        self.main_window = main_window
        self.config = main_window.config
        outer = QVBoxLayout(self)
        outer.setContentsMargins(38, 28, 38, 28)
        outer.setSpacing(12)
        header = QHBoxLayout()
        header.addWidget(_label("Wheel", "pageTitle"), 1)
        try_it = Button("Try it with a file…")
        try_it.setObjectName("primary")
        try_it.clicked.connect(self._try_it)
        header.addWidget(try_it)
        outer.addLayout(header)
        outer.addWidget(_label(
            "It opens next to the cursor with everything you can do with your files. Choose how to call it; its look is in Themes."))

        scroll = Scroll()
        scroll.setWidgetResizable(True)
        inside = QWidget()
        self.listing = QVBoxLayout(inside)
        self.listing.setContentsMargins(0, 8, 8, 8)
        self.listing.setSpacing(10)
        scroll.setWidget(inside)
        outer.addWidget(scroll, 1)

        self.modifier = Choice()
        for value in MODIFIERS:
            self.modifier.addItem("+".join(t.capitalize() for t in value.split("+")), value)
        self.modifier.setCurrentIndex(MODIFIERS.index(self.config.drag_modifier))
        self.modifier.currentIndexChanged.connect(
            lambda _i: self._change("drag_modifier", self.modifier.currentData()))
        self._row("Drag with a key",
                   "Drag files with the key held down and drop them on what you want to do. You can also press it halfway through the drag.",
                   self._option("drag_enabled"), self.modifier)
        self._row("Shake while dragging",
                   "No keys: move the mouse quickly from side to side while holding the files.", self._option("shake_enabled"))
        self.hotkey = Choice()
        self.hotkey.addItems(HOTKEYS)
        self.hotkey.setCurrentText(self.config.hotkey)
        self.hotkey.currentTextChanged.connect(lambda t: self._change("hotkey", t))
        self.hotkey_state = self._row(
            "Keyboard shortcut", "", self._option("hotkey_enabled"), self.hotkey)
        self.menu = Switch(shell_ext.menu_installed())
        self.menu.toggled.connect(self.set_menu)
        self._row("Right-click in File Explorer",
                   "Adds “Convert with Alidade”. In Windows 11 it's under “Show more options”.", self.menu)
        self._row("Close when it's done",
                   "After converting, the wheel tells you where the file is and goes away. Off, it stays a moment with Open, Copy, Continue and Undo.",
                   self._option("wheel_closes"))
        fits = self._option("fits_enabled")
        fits.toggled.connect(self._forget_quiet)
        self._row("Fits here",
                   "When any program or website asks for a file, a small card comes up beside that window. Give it any file: it turns it into what is asked for and puts it in place.", fits)
        self.start = Switch(shell_ext.starts_with_windows())
        self.start.toggled.connect(self._set_startup)
        self._row("Open when Windows starts",
                   "Starts in the background, next to the clock, so the wheel is always at hand.", self.start)
        self._row("Keep running when the window is closed",
                   "If you turn this off, closing the window quits Alidade and the wheel stops responding.", self._option("keep_running"))

        self.listing.addSpacing(6)
        self.listing.addWidget(_label("Make it yours", "sectionTitle"))
        self.taste = WheelTaste(main_window)
        self.listing.addWidget(self.taste)
        learns = self._option("wheel_learns")
        learns.toggled.connect(lambda _a: self.taste.refresh())
        self._row("Most used first",
                   "Within each topic, puts anything you've used three times or more in front. File types you've ordered yourself don't change.", learns)

        tips = QFrame()
        tips.setObjectName("card")
        content = QVBoxLayout(tips)
        content.setContentsMargins(16, 14, 16, 14)
        content.addWidget(_label("Inside the wheel", "sectionTitle"))
        text = _label(
            "<table cellspacing=6>"
            "<tr><td><b>Topics</b></td><td>Pick one and its options open beside it. The thin ring keeps the other topics at hand: click one to jump there.</td></tr>"
            "<tr><td><b>Go back</b></td><td>Click the center or press Esc. While dragging, just return to the center.</td></tr>"
            "<tr><td><b>While dragging</b></td><td>Pause over a topic to open it, or drop on it and choose at your own pace.</td></tr>"
            "<tr><td><b>Click the center</b></td><td>Opens the same files in the big window.</td></tr>"
            "<tr><td><b>Tab or mouse wheel</b></td><td>Goes through the topics.</td></tr>"
            "<tr><td><b>Outer ring</b></td><td>Quality, size or format before you drop.</td></tr>"
            "<tr><td><b>Type</b></td><td>Searches all the actions. Numbers 1–8 pick a topic or an option.</td></tr>"
            "<tr><td><b>Enter</b></td><td>Repeats the last thing you did with that type of file.</td></tr>"
            "<tr><td><b>Right-click an option</b></td><td>Keeps it in Favorites, here and in the window.</td></tr>"
            "<tr><td><b>When it's done</b></td><td>Drag the center into another app, or press Continue to chain another conversion.</td></tr>"
            "</table>")
        text.setTextFormat(Qt.TextFormat.RichText)
        content.addWidget(text)
        self.listing.addWidget(tips)
        self.listing.addStretch(1)
        self._view_hotkey()

    def _row(self, title: str, detail: str, toggle_switch: QWidget | None, extra: QWidget | None = None) -> QLabel:
        card = QFrame()
        card.setObjectName("card")
        row = QHBoxLayout(card)
        row.setContentsMargins(16, 12, 16, 12)
        row.setSpacing(12)
        texts = QVBoxLayout()
        texts.setSpacing(3)
        name = _label(title, "")
        name.setStyleSheet("font-weight: 600; font-size: 14px;")
        texts.addWidget(name)
        description = _label(detail)
        texts.addWidget(description)
        row.addLayout(texts, 1)
        if extra is not None:
            extra.setMinimumWidth(150)
            extra.setAccessibleName(title)
            row.addWidget(extra)
        if toggle_switch is not None:
            toggle_switch.setAccessibleName(title)
            row.addWidget(toggle_switch)
        self.listing.addWidget(card)
        return description

    def _option(self, name: str) -> Switch:
        toggle_switch = Switch(getattr(self.config, name))
        toggle_switch.toggled.connect(lambda active: self._change(name, active))
        return toggle_switch

    def _change(self, name: str, value: object) -> None:
        setattr(self.config, name, value)
        self.main_window.save_config()
        self.main_window.resident.apply_config()
        self._view_hotkey()

    def _forget_quiet(self, active: bool) -> None:
        if active and self.config.fits_quiet:
            self.config.fits_quiet = []
            self.main_window.save_config()

    def _view_hotkey(self) -> None:
        if self.main_window.resident.hotkey_taken:
            text = "Another app already uses this shortcut. Pick another one from the list."
        else:
            text = "Opens the wheel with what's selected in File Explorer. If nothing is, with whatever you copied, including a screenshot."
        self.hotkey_state.setText(text)

    def _registry(self, action, toggle_switch: Switch, real) -> None:
        try:
            action()
        except OSError as e:
            dialogs.tell(self, "Wheel", "Windows doesn't allow it", f"The registry couldn't be changed.\n{e}", bad=True)
        toggle_switch.blockSignals(True)
        toggle_switch.setChecked(real())
        toggle_switch.setText("On" if real() else "Off")
        toggle_switch.blockSignals(False)

    def set_menu(self, active: bool) -> None:
        self._registry(shell_ext.install_menu if active else shell_ext.remove_menu, self.menu, shell_ext.menu_installed)

    def _set_startup(self, active: bool) -> None:
        self._registry(lambda: shell_ext.set_startup(active), self.start, shell_ext.starts_with_windows)

    def _try_it(self) -> None:
        paths = choose_files(self, "Choose one or more files")
        if paths:
            self.main_window.resident.open_wheel([Path(r) for r in paths])
