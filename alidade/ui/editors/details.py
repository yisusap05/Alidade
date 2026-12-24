from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QCheckBox, QGridLayout, QLabel, QLineEdit, QPlainTextEdit, QWidget

from ...actions import SAME, Action, Variant
from ...tools import details
from ...processes import ConversionError
from ...kinds import AUDIO_FORMATS, VIDEO_FORMATS, Format, format_of
from ..controls import Scroll
from .base import Editor, to_qimage, label, pdf_page

_SEVERAL_ONES = "(different in each file)"
_HINTS = {"date_text": "2026-12-23 14:30", "place_name": "18.4861, -69.9312", "keys": "bridge, pier 4, inspection"}


class Details(Editor):
    title = "Details"

    def build(self) -> None:
        self.map_view: QPixmap | None = None
        self.view_item = QLabel("Reading…")
        self.view_item.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.view_item.setMinimumHeight(180)
        self.view_item.setAccessibleName("Preview")
        self.center.addWidget(self.view_item, 3)
        self.center.addWidget(label("Also in the file" if len(self.paths) == 1 else f"Also in {self.path.name}", "sectionTitle"))
        self.other_ones = QWidget()
        self.grid = QGridLayout(self.other_ones)
        self.grid.setContentsMargins(0, 0, 8, 0)
        self.grid.setHorizontalSpacing(22)
        self.grid.setVerticalSpacing(7)
        self.grid.setColumnStretch(1, 1)
        area_rect = Scroll()
        area_rect.setWidgetResizable(True)
        area_rect.setWidget(self.other_ones)
        self.center.addWidget(area_rect, 2)

        self.fields: dict[str, QLineEdit | QPlainTextEdit] = {}
        self.before: dict[str, str] = {}
        common_ones = [c for c in details.fields_of(self.path) if all(c in details.fields_of(r) for r in self.paths)]
        read_only = [r for r in self.paths if not details.editable(r)]
        media = format_of(self.path) in AUDIO_FORMATS | VIDEO_FORMATS
        for field_name in common_ones:
            name = "Artist" if field_name == "author" and media else details.NAMES[field_name]
            self.panel.addWidget(label(name))
            if field_name == "text":
                box: QLineEdit | QPlainTextEdit = QPlainTextEdit()
                box.setFixedHeight(66)
                box.setTabChangesFocus(True)
                box.textChanged.connect(self._change_made)
            else:
                box = QLineEdit()
                box.textEdited.connect(self._change_made)
            box.setPlaceholderText(_HINTS.get(field_name, ""))
            box.setAccessibleName(name)
            box.setEnabled(False)
            self.fields[field_name] = box
            self.panel.addWidget(box)
        self.everything = QCheckBox("Erase everything else it says")
        self.everything.setToolTip("Camera, serial numbers, programs, people who edited it… The photo, text or sound isn't touched.")
        self.everything.toggled.connect(self._change_made)
        self.panel.addWidget(self.everything)
        if read_only:
            self.everything.hide()
            self.panel.addWidget(label(f"The details of {read_only[0].suffix.upper().lstrip('.')} files can only be read. Convert it to JPG to change them."))
        self.panel.addStretch(1)
        self._locked = bool(read_only)
        self.button.setEnabled(False)
        self.in_background(self._read, self._read_so_far)

    def _read(self):
        read_items = [details.read(r) for r in self.paths]
        image = None
        try:
            f = format_of(self.path)
            if f not in AUDIO_FORMATS | VIDEO_FORMATS | {Format.PDF, Format.DOCX, Format.XLSX, Format.PPTX}:
                from ...tools.image import open_item

                photo = open_item(self.path).convert("RGBA")
                photo.thumbnail((1000, 1000))
                image = to_qimage(photo)
        except (ConversionError, OSError):
            pass
        return read_items, image

    def _read_so_far(self, read_so_far) -> None:
        read_items, image = read_so_far
        for field_name, box in self.fields.items():
            values = {fields[field_name] for fields, _ in read_items}
            self.before[field_name] = values.pop() if len(values) == 1 else _SEVERAL_ONES
            if self.before[field_name] == _SEVERAL_ONES:
                box.setPlaceholderText(_SEVERAL_ONES)
            elif isinstance(box, QPlainTextEdit):
                box.blockSignals(True)
                box.setPlainText(self.before[field_name])
                box.blockSignals(False)
            else:
                box.setText(self.before[field_name])
                box.setCursorPosition(0)
            box.setEnabled(not self._locked)
        for row, (name, value) in enumerate(read_items[0][1]):
            self.grid.addWidget(label(name), row, 0, Qt.AlignmentFlag.AlignTop)
            text = QLabel(value)
            text.setWordWrap(True)
            text.setTextFormat(Qt.TextFormat.PlainText)
            text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.grid.addWidget(text, row, 1)
        self.grid.setRowStretch(len(read_items[0][1]), 1)
        if image is not None:
            self.map_view = QPixmap.fromImage(image)
        elif format_of(self.path) == Format.PDF:
            from ...tools.pdf import _open_pdf

            with _open_pdf(self.path) as d:
                self.map_view = pdf_page(d, 0)[0]
        self._show_it()
        if len(self.paths) > 1:
            self.notify(f"{len(self.paths)} files. Only what you change here changes in them.")

    def failure(self, text: str) -> None:
        self.view_item.setText(text)

    def _show_it(self) -> None:
        if self.map_view is None:
            self.view_item.setText(self.path.name)
            return
        r = self.devicePixelRatioF()
        map_view = self.map_view.scaled(self.view_item.size() * r, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        map_view.setDevicePixelRatio(r)
        self.view_item.setPixmap(map_view)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.map_view is not None:
            self._show_it()

    def _text(self, field_name: str) -> str:
        box = self.fields[field_name]
        return (box.toPlainText() if isinstance(box, QPlainTextEdit) else box.text()).strip()

    def _different_ones(self) -> dict[str, str]:
        return {c: self._text(c) for c in self.fields if self._text(c) != ("" if self.before[c] == _SEVERAL_ONES else self.before[c])}

    def _change_made(self, *_nothing) -> None:
        if len(self.before) == len(self.fields):
            self.changes = bool(self._different_ones()) or self.everything.isChecked()
            self.button.setEnabled(self.changes)

    def save(self) -> None:
        changes, everything = self._different_ones(), self.everything.isChecked()
        try:
            details._review(changes)
        except ConversionError as e:
            self.notify(str(e))
            return
        if everything:
            changes = {c: self._text(c) for c in self.fields if self._text(c)}
        media = any(format_of(r) in AUDIO_FORMATS | VIDEO_FORMATS for r in self.paths)
        action = Action("ed-details", "Details", "", "tool", SAME, details.write, "ffmpeg" if media else "internal", suffix=" (details)")
        self.changes = False
        self.ready.emit(action, Variant("", {"changes": changes, "everything": everything}), list[Path](self.paths))
        self.close()
