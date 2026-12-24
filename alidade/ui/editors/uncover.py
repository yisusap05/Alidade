from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import QLineEdit

from ...tools import private
from ...kinds import Format, format_of
from .base import Editor, Canvas, to_qimage, label, pdf_page


class Uncover(Editor):
    title = "Unredact"
    save_text = "Unredact"

    def build(self) -> None:
        self.canvas = Canvas(create_areas=False)
        self.canvas.setAccessibleName("Preview of the redacted file")
        self.center.addWidget(self.canvas, 1)
        self.seal = private.seal(self.path)
        self.previous: Path | None = None
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setMaxLength(30)
        self.key.setPlaceholderText("Password")
        self.key.setAccessibleName("Password")
        self.key.textChanged.connect(lambda t: self.button.setEnabled(bool(t)))
        self.key.returnPressed.connect(self.button.click)
        if self.seal:
            self.panel.addWidget(label("The original is inside this file, encrypted. Enter the password you set when you redacted it."))
            self.panel.addWidget(self.key)
            self.key.setFocus()
            self.button.setEnabled(False)
        else:
            self.previous = self._find_original()
            self.panel.addWidget(label(
                "This file was redacted without a password, so what was underneath was truly deleted and can't be recovered from here."))
            self.panel.addWidget(label(
                f"But the original is still next to it: {self.previous.name}" if self.previous else
                "Look for the original in the folder where it was: Alidade never touches it when redacting."))
            self.panel.addWidget(label("Next time, tick “Let me unredact it with a password” in Redact."))
            self.button.setText("Open the original")
            self.button.setEnabled(self.previous is not None)
        self.panel.addStretch(1)
        self.in_background(self._open_item, self._is_open)

    def _find_original(self) -> Path | None:
        stem = self.path.stem.split(private.COVERED)[0]
        family = format_of(self.path) == Format.PDF
        for other in sorted(self.path.parent.iterdir()):
            if other.stem == stem and other.is_file() and format_of(other) is not None and (format_of(other) == Format.PDF) == family:
                return other
        return None

    def _open_item(self):
        if format_of(self.path) == Format.PDF:
            from ...tools.pdf import _open_pdf

            return _open_pdf(self.path)
        from ...tools.image import open_item

        return to_qimage(open_item(self.path).convert("RGBA"))

    def _is_open(self, is_open) -> None:
        if format_of(self.path) == Format.PDF:
            with is_open:
                self.canvas.put(pdf_page(is_open, 0)[0])
        else:
            self.canvas.put(QPixmap.fromImage(is_open))

    def failure(self, text: str) -> None:
        super().failure(text)
        self.button.setEnabled(bool(self.key.text()) if self.seal else self.previous is not None)
        self.key.selectAll()

    def save(self) -> None:
        if not self.seal:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.previous)))
            self.close()
            return
        key = self.key.text()
        self.button.setEnabled(False)
        self.notify("Checking…")
        self.in_background(lambda: private.original(self.path, key), lambda _d: self._deliver(key))

    def _deliver(self, key: str) -> None:
        self.deliver("uncover", "Unredact", self.seal[0], private.uncover, "", key=key)
