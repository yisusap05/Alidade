from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QAbstractItemView, QFrame, QHBoxLayout, QLabel, QListWidgetItem, QVBoxLayout

from ..actions import family, name, sorted_ones, theme_of, all_for
from .controls import Button, List
from .wheel import R_OUTER, WheelWindow
from .recipes_page import _label, _List

_SAMPLES = (
    ("Photos", "jpg"), ("PDF", "pdf"), ("Videos", "mp4"), ("Audio", "mp3"), ("Documents", "docx"), ("CAD drawings", "dxf"), ("Data", "csv"),
    ("E-books", "epub"), ("Subtitles", "srt"), ("3D models", "stl"), ("Maps", "kml"), ("Fonts", "ttf"), ("Archives", "zip"), ("Code", "py"),
)
_ROL = Qt.ItemDataRole.UserRole


class WheelTaste(QFrame):
    def __init__(self, main_window) -> None:
        super().__init__()
        self.main_window, self.config = main_window, main_window.config
        self._loading = False
        self.setObjectName("card")
        box = QVBoxLayout(self)
        box.setContentsMargins(16, 14, 16, 14)
        box.setSpacing(10)
        header = QHBoxLayout()
        texts = QVBoxLayout()
        texts.addWidget(_label("Your options", "sectionTitle"))
        texts.addWidget(_label("Drag to reorder and untick the ones you don't use. Anything you remove can still be found by typing in the wheel."))
        header.addLayout(texts, 1)
        self.kind = _List()
        self.kind.setMinimumWidth(150)
        self.kind.setAccessibleName("File type")
        for text, ext in _SAMPLES:
            self.kind.addItem(text, ext)
        self.kind.currentIndexChanged.connect(lambda _i: self.refresh())
        header.addWidget(self.kind, 0, Qt.AlignmentFlag.AlignTop)
        box.addLayout(header)
        body = QHBoxLayout()
        body.setSpacing(16)
        self.listing = List()
        self.listing.setAccessibleName("Wheel options, in order")
        self.listing.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.listing.setFixedHeight(340)
        self.listing.itemChanged.connect(lambda _i: self._save(False))
        self.listing.model().rowsMoved.connect(lambda *_: self._save(True))
        body.addWidget(self.listing, 1)
        side = QVBoxLayout()
        self.sample = QLabel()
        self.sample.setFixedSize(270, 270)
        self.sample.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sample.setAccessibleName("How the wheel looks")
        side.addWidget(self.sample)
        row = QHBoxLayout()
        for text, help_text, jump in (("Up", "Moves the selected option up", -1), ("Down", "Moves the selected option down", 1)):
            button = Button(text)
            button.setToolTip(help_text)
            button.clicked.connect(lambda _c=False, s=jump: self._move_it(s))
            row.addWidget(button)
        self.restore = Button("Reset")
        self.restore.clicked.connect(self._restore)
        row.addWidget(self.restore)
        side.addLayout(row)
        side.addStretch(1)
        body.addLayout(side)
        box.addLayout(body)
        self._wheel = WheelWindow(self.config)
        self._soon = QTimer(self, singleShot=True, interval=0)
        self._soon.timeout.connect(self._draw)

    @property
    def _paths(self) -> list[Path]:
        return [Path(f"example.{self.kind.currentData()}")]

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refresh()

    def refresh(self) -> None:
        self._loading = True
        row = self.listing.currentRow()
        self.listing.clear()
        self.key = family(self._paths[0])
        all_ones = all_for(self._paths, self.config)
        hidden = set(self.config.wheel_hidden.get(self.key, []))
        in_order = sorted_ones(all_ones, self.key, self.config)
        for action in in_order + [a for a in all_ones if a not in in_order]:
            element = QListWidgetItem(f"{name(action)}   ·   {theme_of(action, self.key)}")
            element.setData(_ROL, action.id)
            element.setToolTip(action.detail)
            element.setFlags((element.flags() | Qt.ItemFlag.ItemIsUserCheckable) & ~Qt.ItemFlag.ItemIsDropEnabled)
            element.setCheckState(Qt.CheckState.Unchecked if action.id in hidden else Qt.CheckState.Checked)
            self.listing.addItem(element)
        if row >= 0:
            self.listing.setCurrentRow(min(row, self.listing.count() - 1))
        self._loading = False
        self.restore.setEnabled(any(self.key in d for d in (self.config.wheel_order, self.config.wheel_hidden, self.config.wheel_pinned)))
        self._soon.start()

    def _save(self, ordered: bool) -> None:
        if self._loading:
            return
        elements = [self.listing.item(i) for i in range(self.listing.count())]
        hidden = [e.data(_ROL) for e in elements if e.checkState() == Qt.CheckState.Unchecked]
        if len(hidden) == len(elements):
            self._soon.stop()
            QTimer.singleShot(0, self.refresh)
            return
        self._put(self.config.wheel_hidden, hidden)
        if ordered:
            self._put(self.config.wheel_order, [e.data(_ROL) for e in elements])
        self.main_window.save_config()
        self.restore.setEnabled(True)
        self._soon.start()

    def _put(self, where: dict, listing: list[str]) -> None:
        if listing:
            where[self.key] = listing
        else:
            where.pop(self.key, None)

    def _move_it(self, jump: int) -> None:
        row = self.listing.currentRow()
        if row < 0 or not 0 <= row + jump < self.listing.count():
            return
        self._loading = True
        self.listing.insertItem(row + jump, self.listing.takeItem(row))
        self.listing.setCurrentRow(row + jump)
        self._loading = False
        self._save(True)

    def _restore(self) -> None:
        for d in (self.config.wheel_order, self.config.wheel_hidden, self.config.wheel_pinned):
            d.pop(self.key, None)
        self.main_window.save_config()
        self.refresh()

    def _draw(self) -> None:
        map_view = self._wheel.sample(self._paths, 270 / (2 * R_OUTER + 24), self.devicePixelRatioF())
        self.sample.setPixmap(map_view)
