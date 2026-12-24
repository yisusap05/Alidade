from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from . import dialogs, motion
from .controls import Button, Scroll
from .widgets import RecentCard, label, empty_out

_HOW_MANY = 80


def _day(date_text: str) -> str:
    try:
        when = date.fromisoformat(date_text[:10])
    except ValueError:
        return "Earlier"
    if when == date.today():
        return "Today"
    return "Yesterday" if when == date.today() - timedelta(1) else f"{when:%B} {when.day}, {when.year}"


class HistoryPage(QWidget):
    def __init__(self, main_window) -> None:
        super().__init__()
        self.main_window = main_window
        self.setObjectName("seeThrough")
        outside = QVBoxLayout(self)
        outside.setContentsMargins(56, 32, 56, 24)
        outside.setSpacing(12)
        row = QHBoxLayout()
        row.addWidget(label("History", "pageTitle"), 1)
        self.delete_item = Button("Clear history")
        self.delete_item.setObjectName("danger")
        self.delete_item.clicked.connect(self._clean)
        row.addWidget(self.delete_item)
        outside.addLayout(row)
        self.search_field = QLineEdit()
        self.search_field.setObjectName("search_box")
        self.search_field.setPlaceholderText("Search by name or format")
        self.search_field.setAccessibleName("Search the history")
        self.search_field.textChanged.connect(self._look_for)
        outside.addWidget(self.search_field)
        area_rect = self.area_rect = Scroll()
        area_rect.setWidgetResizable(True)
        inside = QWidget()
        self.listing = QVBoxLayout(inside)
        self.listing.setContentsMargins(0, 6, 10, 6)
        self.listing.setSpacing(9)
        area_rect.setWidget(inside)
        outside.addWidget(area_rect, 1)
        self.refresh()

    def _look_for(self) -> None:
        self.refresh()
        self.area_rect.verticalScrollBar().setValue(0)

    def refresh(self) -> None:
        bar = self.area_rect.verticalScrollBar()
        place = bar.value()
        if self.area_rect.isAncestorOf(self.focusWidget()):
            self.search_field.setFocus()
        self._fill()
        for n in range(self.listing.count()):
            if (thing := self.listing.itemAt(n).widget()) is not None:
                thing.show()
        self.listing.activate()
        self.area_rect.widget().adjustSize()
        bar.setValue(place)

    def _fill(self) -> None:
        empty_out(self.listing)
        filter_text = self.search_field.text().strip().lower()
        history = self.main_window.config.history
        self.delete_item.setVisible(bool(history))
        day, put_ones = "", 0
        for entry in history:
            text = " ".join((Path(str(entry.get("source", ""))).name, Path(str(entry.get("target", ""))).name,
                              str(entry.get("source_format", "")), str(entry.get("target_format", "")))).lower()
            if filter_text and filter_text not in text:
                continue
            if (today := _day(str(entry.get("date_text", "")))) != day:
                day = today
                self.listing.addSpacing(6)
                self.listing.addWidget(label(day, "sectionTitle"))
            card = RecentCard(entry)
            card.removed.connect(self._remove_item)
            card.requested_one.connect(self._do_it)
            self.listing.addWidget(card)
            put_ones += 1
            if put_ones == _HOW_MANY:
                self.listing.addWidget(label(f"These are the last {_HOW_MANY}. Search to find older ones."))
                break
        if not put_ones:
            self.listing.addWidget(label("Nothing matches." if filter_text else "What you convert shows up here, so you can open it or use it again."))
        self.listing.addStretch(1)

    def _do_it(self, what: str, entry: dict) -> None:
        path = Path(str(entry.get("source" if what == "retry" else "target", "")))
        if not path.exists():
            self.refresh()
        elif what == "open":
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        elif what == "folder":
            from .convert_page import show_in_folder

            show_in_folder(path)
        else:
            self.main_window.go_to("Convert")
            self.main_window.convert_page.add_files([path])

    def _remove_item(self, entry: dict) -> None:
        history = self.main_window.config.history
        history[:] = [e for e in history if e is not entry]
        self.main_window.save_config()
        with motion.swap(self):
            self.refresh()

    def _clean(self) -> None:
        if dialogs.ask(self, "History", "Clear the whole history?", "Your files aren't touched.", "Clear it", danger=True):
            self.main_window.config.history.clear()
            self.main_window.save_config()
            with motion.swap(self):
                self.refresh()
