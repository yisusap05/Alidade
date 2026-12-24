from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QGridLayout, QHeaderView, QLabel, QLineEdit, QSpinBox, QTableWidgetItem

from ...actions import SAME, Action, Variant
from ...processes import ConversionError
from ...tools import details
from ..controls import Button, Choice, Table
from .base import Editor, label

_AMOUNTS = (("Days", 36500, 86400), ("Hours", 23, 3600), ("Minutes", 59, 60), ("Seconds", 59, 1))


def _shown(when: datetime) -> str:
    return f"{when:%Y-%m-%d %H:%M:%S}"


class Dates(Editor):
    title = "Fix dates"

    def build(self) -> None:
        self.photos: list[tuple[Path, datetime | None]] = []
        self.table = Table(0, 3)
        self.table.setAccessibleName("Photos, with their date before and after")
        self.table.setHorizontalHeaderLabels(["Photo", "Date now", "Fixed date"])
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        head = self.table.horizontalHeader()
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2):
            head.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        head.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.itemSelectionChanged.connect(self._selected)
        self.center.addWidget(self.table, 1)

        self.panel.addWidget(label("If you know when one was taken", "sectionTitle"))
        self.which_one = label("Choose a photo in the list.")
        self.panel.addWidget(self.which_one)
        self.right_time = QLineEdit()
        self.right_time.setPlaceholderText("2026-12-23 14:30")
        self.right_time.setAccessibleName("The right date and time of the chosen photo")
        self.right_time.returnPressed.connect(self._from_one)
        self.panel.addWidget(self.right_time)
        self.use_it = Button("Set it, and move the rest with it")
        self.use_it.clicked.connect(self._from_one)
        self.panel.addWidget(self.use_it)
        self.panel.addSpacing(10)
        self.panel.addWidget(label("If you know how far off they are", "sectionTitle"))
        self.direction = Choice()
        self.direction.setAccessibleName("Direction")
        self.direction.addItem("Move them forward", 1)
        self.direction.addItem("Move them back", -1)
        self.direction.currentIndexChanged.connect(self._refresh)
        self.panel.addWidget(self.direction)
        grid = QGridLayout()
        self.amounts: list[QSpinBox] = []
        for n, (name, most, _seconds) in enumerate(_AMOUNTS):
            box = QSpinBox()
            box.setRange(0, most)
            box.setAccessibleName(name)
            box.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            box.valueChanged.connect(self._refresh)
            self.amounts.append(box)
            grid.addWidget(QLabel(name), n // 2 * 2, n % 2)
            grid.addWidget(box, n // 2 * 2 + 1, n % 2)
        self.panel.addLayout(grid)
        self.panel.addWidget(label("Only the date changes: the photo itself and the rest of its details stay the same. The originals are kept."))
        self.panel.addStretch(1)
        self.button.setEnabled(False)
        self.use_it.setEnabled(False)
        self.notify("Reading the dates…")
        self.in_background(lambda: [(r, details.taken(r) if details.editable(r) else None) for r in self.paths], self._was_read)

    @property
    def seconds(self) -> int:
        return self.direction.currentData() * sum(box.value() * each for box, (_n, _m, each) in zip(self.amounts, _AMOUNTS))

    def _was_read(self, photos) -> None:
        self.photos = sorted(photos, key=lambda p: (p[1] is None, p[1] or datetime.max, p[0].name.lower()))
        self.table.setRowCount(len(self.photos))
        for row, (path, when) in enumerate(self.photos):
            texts = (path.name, _shown(when) if when else "No date" if details.editable(path) else "Can't be changed: convert it to JPG first", "")
            for column, text in enumerate(texts):
                cell = QTableWidgetItem(text)
                cell.setToolTip(text)
                if when is None:
                    cell.setFlags(Qt.ItemFlag.NoItemFlags)
                self.table.setItem(row, column, cell)
        if self.photos and self.photos[0][1]:
            self.table.selectRow(0)
        self._refresh()

    def _selected(self) -> None:
        row = self.table.currentRow()
        when = self.photos[row][1] if 0 <= row < len(self.photos) else None
        self.use_it.setEnabled(when is not None)
        if when is not None:
            self.which_one.setText(f"Right date and time of {self.photos[row][0].name}:")
            self.right_time.setText(_shown(when + timedelta(seconds=self.seconds)))

    def _from_one(self) -> None:
        row = self.table.currentRow()
        when = self.photos[row][1] if 0 <= row < len(self.photos) else None
        if when is None:
            return
        try:
            right = details.read_date(self.right_time.text())
        except ConversionError as e:
            self.notify(str(e))
            return
        total = round((right - when).total_seconds())
        rest = abs(total)
        if rest // 86400 > _AMOUNTS[0][1]:
            self.notify("That's more than a hundred years away. Check the year.")
            return
        self.direction.setCurrentIndex(self.direction.findData(-1 if total < 0 else 1))
        for box, (_name, _most, each) in zip(self.amounts, _AMOUNTS):
            box.setValue(rest // each)
            rest %= each
        self._refresh()

    def _refresh(self, *_nothing) -> None:
        with_date, step = [w for _p, w in self.photos if w], timedelta(seconds=self.seconds)
        possible = True
        for row, (_path, when) in enumerate(self.photos):
            if when and (cell := self.table.item(row, 2)):
                try:
                    cell.setText(_shown(when + step))
                except (OverflowError, ValueError):
                    cell.setText("Out of range")
                    possible = False
        self.changes = bool(self.seconds and with_date)
        self.button.setEnabled(self.changes and possible)
        without = len(self.photos) - len(with_date)
        if not with_date:
            self.notify("None of these photos says when it was taken. You can write the date in Details." if self.photos else "")
        else:
            text = f"{len(with_date)} photo{'s' * (len(with_date) != 1)} will change" if self.seconds else "Say how far off the dates are"
            self.notify(f"{text}. {without} without a date stay{'s' * (without == 1)} as {'it is' if without == 1 else 'they are'}." if without else f"{text}.")

    def save(self) -> None:
        if not self.button.isEnabled():
            return
        action = Action("ed-dates", "Fix dates", "", "tool", SAME, details.shift_dates, suffix=" (date fixed)")
        chosen = [r for r in self.paths if any(r == p and w for p, w in self.photos)]
        self.changes = False
        self.ready.emit(action, Variant("", {"seconds": self.seconds}), chosen)
        self.close()
