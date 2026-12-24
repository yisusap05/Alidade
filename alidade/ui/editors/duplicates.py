from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QFile, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ...tools import duplicates
from ...processes import Task
from .. import dialogs
from ..controls import Button, Scroll
from .base import Editor, label

_AT_A_TIME = 40


def _weight(byte_count: float) -> str:
    return f"{byte_count / 1e9:.2f} GB" if byte_count >= 1e9 else f"{byte_count / 1e6:.1f} MB" if byte_count >= 1e5 else f"{byte_count / 1e3:.0f} KB"


class _Photo(QFrame):
    def __init__(self, photo: duplicates.Photo, best: bool, on_change) -> None:
        super().__init__()
        self.photo = photo
        self.setObjectName("card")
        self.setFixedWidth(196)
        box = QVBoxLayout(self)
        box.setContentsMargins(10, 10, 10, 10)
        box.setSpacing(4)
        self.view_item = QLabel()
        self.view_item.setFixedSize(176, 130)
        self.view_item.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.view_item.setCursor(Qt.CursorShape.PointingHandCursor)
        self.view_item.setToolTip(f"{photo.path}\nClick to open it")
        self.view_item.mouseReleaseEvent = lambda _e: QDesktopServices.openUrl(QUrl.fromLocalFile(str(photo.path)))
        box.addWidget(self.view_item)
        name = QLabel(self.fontMetrics().elidedText(photo.path.name, Qt.TextElideMode.ElideMiddle, 172))
        name.setToolTip(str(photo.path))
        box.addWidget(name)
        box.addWidget(label(f"{photo.width} × {photo.height} · {_weight(photo.weight)}\n{datetime.fromtimestamp(photo.date_text):%Y-%m-%d} · {photo.path.parent.name or photo.path.anchor}"))
        self.delete_item = QCheckBox("Delete" if not best else "Delete (the best one)")
        self.delete_item.setAccessibleName(f"Delete {photo.path.name}")
        self.delete_item.setChecked(not best)
        self.delete_item.toggled.connect(lambda _s: on_change())
        box.addWidget(self.delete_item)


class Duplicates(Editor):
    title = "Duplicate photos"
    save_text = "Send to the Recycle Bin"
    close_text = "Close"

    def build(self) -> None:
        self.setWindowTitle(self.title)
        self.groups: list[list[duplicates.Photo]] = []
        self.cards: list[list[_Photo]] = []
        self.task = Task()
        area_rect = Scroll()
        area_rect.setWidgetResizable(True)
        inside = QWidget()
        self.listing = QVBoxLayout(inside)
        self.listing.setContentsMargins(0, 0, 8, 0)
        self.listing.setSpacing(14)
        area_rect.setWidget(inside)
        self.center.addWidget(area_rect, 1)
        self.state = label("Looking for photos…")
        self.panel.addWidget(self.state)
        self.selected = label("", "sectionTitle")
        self.panel.addWidget(self.selected)
        for text, mark_it in (("Keep only the best of each group", True), ("Don't delete any", False)):
            button = Button(text)
            button.clicked.connect(lambda _c=False, m=mark_it: self._mark_it(m))
            self.panel.addWidget(button)
        self.panel.addStretch(1)
        self.panel.addWidget(label("The best one is the one with the highest resolution. Nothing is gone for good: you can get it back from the Recycle Bin."))
        self._clock = QTimer(self, interval=150)
        self._advance = (0, 0)
        self._clock.timeout.connect(self._view_progress)
        self._clock.start()
        self.button.setEnabled(False)

        def do_it():
            with self.task:
                return duplicates.search(self.paths, lambda n, t: setattr(self, "_advance", (n, t)))

        self.in_background(do_it, self._found_ones)

    def _view_progress(self) -> None:
        n, total = self._advance
        if total:
            self.state.setText(f"Checking {n} of {total} photos…")

    def failure(self, text: str) -> None:
        self._clock.stop()
        self.state.setText(text)

    def _found_ones(self, result) -> None:
        self._clock.stop()
        self.groups, glances = result
        self.state.setText(f"Groups of similar photos: {len(self.groups)}, among {glances} photos." if self.groups else
                            f"There are no duplicates among the {glances} photos checked.")
        self._more()

    def _more(self) -> None:
        start_at = len(self.cards)
        for group in self.groups[start_at : start_at + _AT_A_TIME]:
            frame = QWidget()
            row = QHBoxLayout(frame)
            row.setContentsMargins(0, 0, 0, 0)
            cards = [_Photo(f, i == 0, self._count_of) for i, f in enumerate(group[:12])]
            for t in cards:
                row.addWidget(t, 0, Qt.AlignmentFlag.AlignTop)
            if len(group) > 12:
                row.addWidget(label(f"and {len(group) - 12} more, which will show up once you delete these"))
            row.addStretch(1)
            container = Scroll()
            container.setWidgetResizable(True)
            container.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            container.setWidget(frame)
            container.setFixedHeight(frame.sizeHint().height() + 14)
            self.listing.addWidget(container)
            self.cards.append(cards)
        remaining = len(self.groups) - len(self.cards)
        if remaining > 0:
            button = Button(f"Show more ({remaining})")
            button.clicked.connect(lambda: (button.setParent(None), button.deleteLater(), self._more()))
            self.listing.addWidget(button)
        elif not start_at:
            self.listing.addStretch(1)
        new_ones = [t for g in self.cards[start_at:] for t in g]
        self.in_background(lambda: [(t, duplicates.thumbnail(t.photo.path)) for t in new_ones], self._thumbnails)
        self._count_of()

    def _thumbnails(self, pairs) -> None:
        for card, data in pairs:
            map_view = QPixmap()
            if data and map_view.loadFromData(data):
                card.view_item.setPixmap(map_view.scaled(card.view_item.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def _marked_ones(self) -> list[_Photo]:
        return [t for g in self.cards for t in g if t.delete_item.isChecked() and t.isEnabled()]

    def _mark_it(self, on: bool) -> None:
        for group in self.cards:
            for i, t in enumerate(group):
                t.delete_item.setChecked(on and i > 0)

    def _count_of(self) -> None:
        marked_ones = self._marked_ones()
        self.selected.setText(f"{len(marked_ones)} to delete\n{_weight(sum(t.photo.weight for t in marked_ones))} freed" if marked_ones else "Nothing ticked")
        self.button.setEnabled(bool(marked_ones))

    def save(self) -> None:
        marked_ones = self._marked_ones()
        integers = sum(all(t.delete_item.isChecked() for t in g if t.isEnabled()) for g in self.cards if any(t.isEnabled() for t in g))
        notice = f"Careful: groups where you've ticked every copy: {integers}." if integers else "You can still get them back from there."
        if not dialogs.ask(self, self.title, f"Send {len(marked_ones)} photo{'s' * (len(marked_ones) != 1)} to the Recycle Bin?", notice, "Send", danger=True):
            return
        failures = 0
        for t in marked_ones:
            done = self._to_recycle_bin(t.photo.path)
            if done:
                t.delete_item.setChecked(False)
                t.delete_item.setText("In the Recycle Bin")
                t.setEnabled(False)
            failures += not done
        self.notify(f"Sent to the Recycle Bin: {len(marked_ones) - failures}." + (f" {failures} couldn't be deleted." if failures else ""))
        self._count_of()

    @staticmethod
    def _to_recycle_bin(path: Path) -> bool:
        good = QFile.moveToTrash(str(path))
        return good[0] if isinstance(good, tuple) else good

    def closeEvent(self, event) -> None:
        self.task.cancel()
        super().closeEvent(event)
