from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLineEdit

from .. import format_request
from ..config import Config
from .controls import Button
from .card import Card
from .widgets import label

_USUAL = ("PDF", "Word", "Excel", "Image")


class RequestCard(Card):
    settled = Signal(list)

    def __init__(self, extensions: list[str], config: Config, target: str = "") -> None:
        super().__init__("Alidade format request", "A format is missing", config)
        self.extensions = extensions
        names = format_request.label(extensions)
        inside = self.inside
        inside.addWidget(label(names, "pageTitle"))
        inside.addSpacing(6)
        inside.addWidget(label("Alidade can't turn it into that yet. Tell its author, and it may come in a future version." if target
                               else "Alidade can't convert this yet. Tell its author what you need, and it may come in a future version."))
        inside.addSpacing(16)
        inside.addWidget(label("What do you need it as?", "group"))
        inside.addSpacing(10)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.group = QButtonGroup(self)
        self.group.setExclusive(False)
        for name in _USUAL:
            chip = Button(name)
            chip.setObjectName("chip")
            chip.setCheckable(True)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            self.group.addButton(chip)
            row.addWidget(chip, 1)
        self.group.buttonClicked.connect(self._pick)
        inside.addLayout(row)
        inside.addSpacing(10)
        self.other = QLineEdit()
        self.other.setMaxLength(40)
        self.other.setPlaceholderText("Or type another one")
        self.other.setAccessibleName("Format you need")
        self.other.textEdited.connect(self._typed)
        self.other.returnPressed.connect(lambda: self.ask.click())
        inside.addWidget(self.other)
        inside.addSpacing(16)
        self.state = label()
        inside.addWidget(self.state)
        inside.addSpacing(18)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self.ask = Button("Ask for it")
        self.ask.setObjectName("primary")
        self.ask.clicked.connect(self._send)
        self.later = Button("Not now")
        self.later.clicked.connect(self.close)
        self.never = Button("Don't ask again")
        self.never.setObjectName("danger")
        self.never.clicked.connect(lambda: (self.settled.emit(self.extensions), self.close()))
        for button in (self.ask, self.later):
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(self.never)
        inside.addLayout(buttons)

        self.other.setText(target)
        self._mark_it()

    @property
    def target(self) -> str:
        chosen = next((b.text() for b in self.group.buttons() if b.isChecked()), "")
        return chosen or " ".join(self.other.text().split())

    def _pick(self, chosen) -> None:
        for chip in self.group.buttons():
            if chip is not chosen:
                chip.setChecked(False)
        self.other.clear()
        self._mark_it()

    def _typed(self) -> None:
        for chip in self.group.buttons():
            chip.setChecked(False)
        self._mark_it()

    def _mark_it(self) -> None:
        self.ask.setEnabled(bool(self.target))
        what = f"“{format_request.text(self.extensions, self.target)}”" if self.target else "the two formats"
        self.state.setText(f"Only {what} is shared. Never your file, nor its name." if self.target
                           else f"Only {what} are shared. Never your file, nor its name.")

    def _send(self) -> None:
        address = format_request.url(self.extensions, self.target)
        if address:
            if not QDesktopServices.openUrl(QUrl(address)):
                self.state.setText("The browser couldn't be opened.")
                return
            self.state.setText("It's ready in your browser. Read it and send it from there; GitHub asks for a free account.")
        else:
            QGuiApplication.clipboard().setText(f"Format request for Alidade: {format_request.text(self.extensions, self.target)}")
            self.state.setText("Copied. Alidade isn't on GitHub yet, so for now paste it in a message to its author.")
        self.settled.emit(self.extensions)
        for spent in (*self.group.buttons(), self.other):
            spent.setEnabled(False)
        self.ask.hide()
        self.never.hide()
        self.later.setText("Close")
        QTimer.singleShot(12_000, self, self.close)
