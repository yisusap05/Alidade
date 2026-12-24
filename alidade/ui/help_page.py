from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QButtonGroup, QCheckBox, QFrame, QHBoxLayout, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget

from .. import REPOSITORY, feedback, format_request
from . import motion
from .controls import Button, Scroll
from .widgets import Flow, label

_KINDS = {
    "problem": ("Something went wrong", "Sorry about that. Tell us what you were trying to do and what happened instead. Just write it as you would say it.",
                "I tried to turn a video into a GIF and…"),
    "idea": ("I have an idea", "We'd love to hear it. What would you like Alidade to do, and what would you use it for?", "It would be great if…"),
    "format": ("A format is missing", "Tell us what you have and what you need it as. It may come in a future version.", ""),
    "other": ("Something else", "Questions, complaints, or just saying hello: everything is welcome.", "Hi!"),
}
_ANSWERS = (
    ("The wheel doesn't come up", "Hold Ctrl while you drag a file, or shake the mouse while dragging it. You can change how it opens, or try it with a file.", "Wheel settings", "Wheel"),
    ("How do I put many files in one PDF?", "Drop them in Binder. It adds a cover, contents and page numbers, and tells you when a file changes. It can also make the PDF again by itself.", "Open Binder", "Binder"),
    ("A website doesn't take my file", "When it asks you to choose one, a small card comes up beside that window. Give it your file and it goes in as the right kind and size.",
     "Fits here settings", "Wheel"),
    ("I don't remember which file said something", "Search looks inside PDFs, Office files, drawings and photos, and shows the page.", "Open Search", "Search"),
    ("Where are my converted files?", "Next to the original, unless you chose another folder. History remembers all of them.", "Open History", "History"),
    ("Is my original safe?", "Yes. Alidade makes a new file and leaves the original as it was. Your files are never uploaded anywhere either.", "", ""),
    ("It says something needs an engine", "Some conversions use a free program that's downloaded only once. In Engines you can see which ones you have.", "Open Engines", "Engines"),
)


class HelpPage(QWidget):
    def __init__(self, main_window) -> None:
        super().__init__()
        self.main_window = main_window
        self.kind = "problem"
        self.setObjectName("seeThrough")
        outside = QVBoxLayout(self)
        outside.setContentsMargins(56, 32, 40, 16)
        scroll = Scroll()
        scroll.setWidgetResizable(True)
        scroll.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        outside.addWidget(scroll)
        inside = QWidget()
        inside.setMaximumWidth(860)
        scroll.setWidget(inside)
        box = QVBoxLayout(inside)
        box.setContentsMargins(0, 0, 16, 20)
        box.setSpacing(10)
        box.addWidget(label("How can we help?", "pageTitle"))
        box.addWidget(label("Tell us what you need. Any language is fine, and there are no silly questions."))
        box.addSpacing(8)

        row = QWidget()
        flow = Flow(row)
        self.group = QButtonGroup(self)
        self.chips: dict[str, Button] = {}
        for key, (name, _text, _example) in _KINDS.items():
            chip = Button(name)
            chip.setObjectName("chip")
            chip.setCheckable(True)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.clicked.connect(lambda _=False, k=key: self.choose(k))
            self.group.addButton(chip)
            self.chips[key] = chip
            flow.addWidget(chip)
        box.addWidget(row)

        card = QFrame()
        card.setObjectName("card")
        box.addWidget(card)
        self.card = QVBoxLayout(card)
        self.card.setContentsMargins(22, 18, 22, 18)
        self.card.setSpacing(12)
        self.greeting = label("", "")
        self.card.addWidget(self.greeting)
        self.text = QPlainTextEdit()
        self.text.setAccessibleName("Your message")
        self.text.setTabChangesFocus(True)
        self.text.setFixedHeight(130)
        self.text.textChanged.connect(self._refresh)
        self.card.addWidget(self.text)
        self.formats = QWidget()
        pair = QHBoxLayout(self.formats)
        pair.setContentsMargins(0, 0, 0, 0)
        pair.setSpacing(12)
        self.source, self.target = QLineEdit(), QLineEdit()
        for field, name, example in ((self.source, "What you have", ".sldprt"), (self.target, "What you need", "PDF")):
            column = QVBoxLayout()
            column.addWidget(label(name))
            field.setPlaceholderText(example)
            field.setMaxLength(40)
            field.setAccessibleName(name)
            field.textEdited.connect(self._refresh)
            column.addWidget(field)
            pair.addLayout(column, 1)
        self.card.addWidget(self.formats)
        self.include = QCheckBox("Include these details, so it can be fixed sooner")
        self.include.setChecked(True)
        self.include.toggled.connect(self._refresh)
        self.card.addWidget(self.include)
        self.technical = label("")
        self.technical.setTextFormat(Qt.TextFormat.PlainText)
        self.technical.setContentsMargins(26, 0, 0, 0)
        self.technical.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.card.addWidget(self.technical)
        self.state = label("")
        self.card.addWidget(self.state)
        buttons = QHBoxLayout()
        self.send = Button("Continue in the browser" if REPOSITORY else "Copy the message")
        self.send.setObjectName("primary")
        self.send.clicked.connect(self._send)
        buttons.addWidget(self.send)
        buttons.addStretch(1)
        self.card.addLayout(buttons)

        box.addSpacing(18)
        box.addWidget(label("Quick answers", "sectionTitle"))
        for question, answer, button, page in _ANSWERS:
            card = QFrame()
            card.setObjectName("card")
            line = QHBoxLayout(card)
            line.setContentsMargins(22, 14, 22, 14)
            line.setSpacing(18)
            words = QVBoxLayout()
            words.setSpacing(3)
            title = label(question, "")
            title.setStyleSheet("font-weight: 600;")
            words.addWidget(title)
            words.addWidget(label(answer))
            line.addLayout(words, 1)
            if button:
                go = Button(button)
                go.clicked.connect(lambda _=False, p=page: main_window.go_to(p))
                line.addWidget(go)
            box.addWidget(card)
        box.addStretch(1)
        self.choose("problem")

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.update_details()

    def update_details(self) -> None:
        from ..actions import available_engines

        config = self.main_window.config
        self.technical.setText(feedback.details(sorted(available_engines(config) - {"internal", "pymupdf", "pillow", "pdf2docx"}), config.history))
        self._refresh()

    @motion.softly()
    def choose(self, kind: str) -> None:
        self.kind = kind
        self.chips[kind].setChecked(True)
        _name, greeting, example = _KINDS[kind]
        self.greeting.setText(greeting)
        self.text.setPlaceholderText(example)
        self.text.setVisible(kind != "format")
        self.formats.setVisible(kind == "format")
        self.include.setVisible(kind == "problem")
        self.technical.setVisible(kind == "problem")
        self._refresh()

    @property
    def _details(self) -> str:
        return self.technical.text() if self.kind == "problem" and self.include.isChecked() else ""

    def _refresh(self, *_nothing) -> None:
        if self.kind == "format":
            ready = bool(self._extensions() and self.target.text().strip())
        else:
            ready = bool(self.text.toPlainText().strip())
        self.technical.setEnabled(self.include.isChecked())
        self.send.setEnabled(ready)
        self.state.setText("You'll see it all before sending it. Messages are public on GitHub, so leave out anything private." if REPOSITORY else
                           "Alidade isn't on GitHub yet. For now this copies the message, and you paste it wherever you talk to its author.")

    def _extensions(self) -> list[str]:
        cleaned = (format_request.clean(p) for p in self.source.text().replace(",", " ").split())
        return list(dict.fromkeys(e for e in cleaned if e))

    def _send(self) -> None:
        fits = True
        if self.kind == "format":
            target = " ".join(self.target.text().split())
            address = format_request.url(self._extensions(), target)
            text = f"Format request for Alidade: {format_request.text(self._extensions(), target)}"
        else:
            address, fits = feedback.url(self.kind, self.text.toPlainText(), self._details)
            text = feedback.message(self.kind, self.text.toPlainText(), self._details)
        if not address or not fits:
            QGuiApplication.clipboard().setText(text)
        if not address:
            self.state.setText("Copied. Thank you! Paste it in a message to Alidade's author.")
        elif not QDesktopServices.openUrl(QUrl(address)):
            QGuiApplication.clipboard().setText(text)
            self.state.setText("The browser couldn't be opened, so the message was copied instead.")
        elif not fits:
            self.state.setText("It's a long message, so it was copied: paste it with Ctrl+V in the page that just opened. Thank you!")
        else:
            self.state.setText("It's ready in your browser. Read it and send it from there; GitHub asks for a free account. Thank you!")
