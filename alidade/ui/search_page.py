from __future__ import annotations

import html
import json
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPointF, QRectF, QSize, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QFontMetrics, QImage, QPainter, QPixmap, QTextCharFormat, QTextLayout, QTextOption
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QListWidgetItem, QStackedWidget,
    QStyle, QStyledItemDelegate, QTextBrowser, QVBoxLayout, QWidget,
)

from .. import search
from ..kinds import IMAGE_FORMATS, format_of
from .controls import Button, Field, List, Scroll
from . import dialogs, motion, themes
from .convert_page import show_in_folder
from .previews import size_value
from .shelf import drag_out
from .widgets import Flow, Switch, empty_out, initial_folder, label

_FOUND = Qt.ItemDataRole.UserRole
_FRESH = 600
_SUGGESTED = (("Documents", QStandardPaths.StandardLocation.DocumentsLocation, True), ("Desktop", QStandardPaths.StandardLocation.DesktopLocation, True),
              ("Downloads", QStandardPaths.StandardLocation.DownloadLocation, True), ("Pictures", QStandardPaths.StandardLocation.PicturesLocation, False))


class Latest(QObject):
    arrived = Signal(int, object)

    def __init__(self, then: Callable[[object], None], parent: QObject) -> None:
        super().__init__(parent)
        self._then = then
        self._number = 0
        self._next: tuple[int, Callable[[], object]] | None = None
        self._running = False
        self._lock = threading.Lock()
        self.arrived.connect(self._receive)

    def ask(self, job: Callable[[], object]) -> None:
        with self._lock:
            self._number += 1
            self._next = (self._number, job)
            if self._running:
                return
            self._running = True
        threading.Thread(target=self._work, daemon=True, name="latest").start()

    def drop(self) -> None:
        with self._lock:
            self._number += 1
            self._next = None

    def _work(self) -> None:
        while True:
            with self._lock:
                if self._next is None:
                    self._running = False
                    return
                (number, job), self._next = self._next, None
            try:
                output = job()
            except Exception as e:
                output = e
            try:
                self.arrived.emit(number, output)
            except RuntimeError:
                return

    def _receive(self, number: int, output: object) -> None:
        if number == self._number:
            self._then(output)


class Indexer(QObject):
    said = Signal(dict)
    ended = Signal(bool)
    _over = Signal(object, object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.process: subprocess.Popen | None = None
        self._falls = 0
        self._over.connect(self._finish)

    @property
    def running(self) -> bool:
        return self.process is not None

    def start(self) -> None:
        if self.running:
            return
        base = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, str(Path(search.__file__).resolve().parent.parent / "main.py")]
        self.process = subprocess.Popen([*base, "--index"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
        threading.Thread(target=self._listen, args=(self.process,), daemon=True, name="indexer").start()

    def _listen(self, process: subprocess.Popen) -> None:
        try:
            for line in process.stdout:
                try:
                    self.said.emit(json.loads(line))
                except ValueError:
                    continue
            process.stdout.close()
            self._over.emit(process.wait(), process)
        except RuntimeError:
            pass

    def _finish(self, code: int, process: subprocess.Popen) -> None:
        if process is not self.process:
            return
        self.process = None
        try:
            process.stdin.close()
        except OSError:
            pass
        if code not in (0, 2) and self._falls < 12:
            self._falls += 1
            self.start()
            return
        self._falls = 0
        self.ended.emit(code == 0)

    def stop(self) -> None:
        process, self.process = self.process, None
        if process is None:
            return
        try:
            process.stdin.write(b"x")
            process.stdin.close()
        except OSError:
            pass

        def make_sure() -> None:
            try:
                process.wait(8)
            except subprocess.TimeoutExpired:
                process.kill()

        threading.Thread(target=make_sure, daemon=True).start()
        self.ended.emit(True)


class _Row(QStyledItemDelegate):
    HEIGHT = 86

    def sizeHint(self, _option, _index) -> QSize:
        return QSize(200, self.HEIGHT)

    def paint(self, p: QPainter, option, index) -> None:
        found: search.Found = index.data(_FOUND)
        theme = themes.current()
        box = QRectF(option.rect).adjusted(0, 0, -8, 0)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if option.state & QStyle.StateFlag.State_Selected:
            p.setPen(Qt.PenStyle.NoPen)
            color = QColor(theme.accent)
            color.setAlpha(38)
            p.setBrush(color)
            p.drawRoundedRect(box.adjusted(0, 2, 0, -2), theme.radius, theme.radius)
        else:
            p.setPen(QColor(theme.line))
            p.drawLine(box.bottomLeft(), box.bottomRight())
        inner = box.adjusted(12, 11, -12, -8)
        strong = QFont(option.font)
        strong.setWeight(QFont.Weight.DemiBold)
        small = QFont(option.font)
        small.setPixelSize(max(12, QFontMetrics(option.font).height() - 6))
        date = datetime.fromtimestamp(found.time).strftime("%b %d, %Y") if found.time > 0 else ""
        p.setFont(small)
        side = QFontMetrics(small).horizontalAdvance(date)
        p.setPen(QColor(theme.soft))
        p.drawText(QRectF(inner.right() - side, inner.top(), side + 2, 20), Qt.AlignmentFlag.AlignVCenter, date)
        p.setFont(strong)
        p.setPen(QColor(theme.text))
        name = QFontMetrics(strong).elidedText(found.path.name, Qt.TextElideMode.ElideMiddle, int(inner.width() - side - 16))
        p.drawText(QRectF(inner.left(), inner.top(), inner.width() - side - 10, 20), Qt.AlignmentFlag.AlignVCenter, name)
        self._say(p, option.font, theme, found, inner.adjusted(0, 24, 0, 0))
        p.restore()

    def _say(self, p: QPainter, font: QFont, theme, found: search.Found, box: QRectF) -> None:
        place = found.place[:1].upper() + found.place[1:]
        if len(found.rows) > 1:
            place = f"{place or 'Here'} and {len(found.rows) - 1} more"
        text, formats = "", []

        def add(piece: str, color: str, strong: bool = False) -> None:
            nonlocal text
            shape = QTextCharFormat()
            shape.setForeground(QColor(color))
            if strong:
                shape.setFontWeight(QFont.Weight.DemiBold)
            r = QTextLayout.FormatRange()
            r.start, r.length, r.format = len(text), len(piece), shape
            formats.append(r)
            text += piece

        if found.snippet:
            if place:
                add(f"{place}   ", theme.accent)
            for n, piece in enumerate(found.snippet.replace(search._OFF, search._ON).split(search._ON)):
                add(piece, theme.text if n % 2 else theme.soft, bool(n % 2))
        else:
            add(str(found.path.parent), theme.soft)
        layout = QTextLayout(text, font)
        options = QTextOption()
        options.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(options)
        layout.setFormats(formats)
        layout.beginLayout()
        y = 0.0
        for _ in range(2):
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(box.width())
            line.setPosition(QPointF(0, y))
            y += line.height()
        layout.endLayout()
        layout.draw(p, box.topLeft())


class _Results(List):
    opened = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setAccessibleName("Files found")
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setUniformItemSizes(True)
        self.setDragEnabled(True)
        self.setItemDelegate(_Row(self))
        self.itemDoubleClicked.connect(lambda _row: self.opened.emit())

    def chosen(self) -> list[search.Found]:
        return [self.item(n).data(_FOUND) for n in sorted(i.row() for i in self.selectedIndexes())]

    def startDrag(self, _actions) -> None:
        drag_out(self, [f.path for f in self.chosen()])

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.opened.emit()
        else:
            super().keyPressEvent(event)


class SearchPage(QWidget):
    def __init__(self, main_window) -> None:
        super().__init__()
        self.setObjectName("seeThrough")
        self.main_window = main_window
        self.query = ""
        self.kind = ""
        self.found: search.Found | None = None
        self._spot = 0
        self._held = False
        self._count = 0
        self.indexer = Indexer(self)
        self.indexer.said.connect(self._on_progress)
        self.indexer.ended.connect(self._on_end)
        self._searching = Latest(self._show, self)
        self._previewing = Latest(self._show_preview, self)
        self._counting = Latest(self._show_totals, self)
        self._typing = QTimer(self, singleShot=True, interval=130)
        self._typing.timeout.connect(self.search_now)
        self._again = QTimer(self, interval=4000)
        self._again.timeout.connect(self._while_reading)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(0)
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_setup())
        self.stack.addWidget(self._build_results())
        self.row.addWidget(self.stack, 1)
        self.right = self._build_right()
        self.row.addWidget(self.right)
        self.right.hide()
        self.stack.setCurrentIndex(1 if search.choices()["folders"] else 0)
        self._fill_setup()

    def _build_setup(self) -> QWidget:
        page = QFrame()
        page.setObjectName("canvas")
        outside = QVBoxLayout(page)
        outside.setContentsMargins(0, 0, 0, 0)
        area = Scroll()
        area.setWidgetResizable(True)
        inside = QWidget()
        center = QHBoxLayout(inside)
        center.addStretch(1)
        column = QWidget()
        column.setMaximumWidth(560)
        column.setMinimumWidth(420)
        box = QVBoxLayout(column)
        box.setContentsMargins(0, 40, 0, 32)
        box.setSpacing(10)
        box.addStretch(1)
        box.addWidget(label("Find files by what they say", "pageTitle"))
        box.addWidget(label("Type a few words and see which PDF, Word, Excel, slide, drawing or photo says them, and on which page.\n\n"
                            "Alidade reads your files once and remembers their words on this computer. Nothing is sent anywhere, and it only reads while this window is open."))
        box.addSpacing(12)
        box.addWidget(label("Where to look", "group"))
        self.places = QVBoxLayout()
        self.places.setSpacing(8)
        box.addLayout(self.places)
        add = Button("Add folder…")
        add.clicked.connect(self._add_folder)
        row = QHBoxLayout()
        row.addWidget(add)
        row.addStretch(1)
        box.addLayout(row)
        box.addSpacing(12)
        row = QHBoxLayout()
        text = QVBoxLayout()
        text.setSpacing(2)
        text.addWidget(label("Read photos and scans too", ""))
        text.addWidget(label("With Windows OCR, after everything else. About 3 photos a second."))
        row.addLayout(text, 1)
        self.photos = Switch(True)
        self.photos.setAccessibleName("Read photos and scans too")
        row.addWidget(self.photos)
        box.addLayout(row)
        box.addSpacing(16)
        row = QHBoxLayout()
        self.start_button = Button("Start")
        self.start_button.setObjectName("primary")
        self.start_button.clicked.connect(self._save_setup)
        row.addWidget(self.start_button)
        self.back_button = Button("Cancel")
        self.back_button.clicked.connect(self._leave_setup)
        row.addWidget(self.back_button)
        row.addStretch(1)
        self.delete_button = Button("Delete the index")
        self.delete_button.setObjectName("danger")
        self.delete_button.setToolTip("Your files aren't touched")
        self.delete_button.clicked.connect(self._delete_index)
        row.addWidget(self.delete_button)
        box.addLayout(row)
        box.addStretch(2)
        center.addWidget(column, 6)
        center.addStretch(1)
        area.setWidget(inside)
        outside.addWidget(area)
        return page

    def _fill_setup(self) -> None:
        empty_out(self.places)
        said = search.choices()
        self.checks: list[tuple[QCheckBox, str]] = []
        first = not said["folders"]
        for name, where, wanted in _SUGGESTED:
            path = QStandardPaths.writableLocation(where)
            if path and Path(path).is_dir():
                path = str(Path(path))
                self._place(path, path in said["folders"] or first and wanted, name)
        for path in said["folders"]:
            if path not in [p for _c, p in self.checks]:
                self._place(path, True)
        self.photos.setChecked(said["photos"])
        self.start_button.setText("Start" if first else "Save")
        self.back_button.setVisible(not first)
        weight = search.weight()
        self.delete_button.setVisible(weight > 0)
        self.delete_button.setText(f"Delete the index ({size_value(weight)})")

    def _place(self, path: str, on: bool, name: str = "") -> None:
        check = QCheckBox(f"{name}   {path}" if name else path)
        check.setChecked(on)
        check.toggled.connect(self._refresh_start)
        self.places.addWidget(check)
        self.checks.append((check, path))
        self._refresh_start()

    def _refresh_start(self) -> None:
        self.start_button.setEnabled(any(c.isChecked() for c, _p in self.checks))

    def _add_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Folder to search in", initial_folder())
        if not path:
            return
        path = str(Path(path))
        for check, other in self.checks:
            if other.lower() == path.lower():
                check.setChecked(True)
                return
        self._place(path, True)

    def _save_setup(self) -> None:
        try:
            search.choose([p for c, p in self.checks if c.isChecked()], self.photos.isChecked())
        except OSError as e:
            dialogs.tell(self, "Search", "Couldn't save it", str(e.strerror or e), bad=True)
            return
        self.indexer.stop()
        with motion.swap(self):
            self.stack.setCurrentIndex(1)
        self.field.setFocus()
        self._held = False
        self.update_index()

    @motion.softly()
    def _leave_setup(self) -> None:
        self.stack.setCurrentIndex(1)
        self._share_out()

    @motion.softly()
    def _open_setup(self) -> None:
        self._fill_setup()
        self.stack.setCurrentIndex(0)
        self.right.hide()

    def _delete_index(self) -> None:
        if not dialogs.ask(self, "Search", "Forget what your files say?", "Your files aren't touched. To search again, they have to be read again.",
                           "Forget it", danger=True):
            return
        process = self.indexer.process
        self.indexer.stop()
        try:
            if process is not None:
                process.wait(9)
            search.forget()
            search.choose([], self.photos.isChecked())
        except (OSError, subprocess.TimeoutExpired):
            dialogs.tell(self, "Search", "It's still in use", "Try again in a moment.", bad=True)
            return
        self.field.clear()
        self.results.clear()
        self._fill_setup()

    def _build_results(self) -> QWidget:
        page = QFrame()
        page.setObjectName("canvas")
        box = QVBoxLayout(page)
        box.setContentsMargins(34, 22, 28, 20)
        box.setSpacing(12)
        self.field = Field()
        self.field.setObjectName("search_box")
        self.field.setPlaceholderText("What does the file say?")
        self.field.setAccessibleName("Search inside your files")
        self.field.textChanged.connect(lambda _text: self._typing.start())
        self.field.returnPressed.connect(self._go_down)
        self.field.installEventFilter(self)
        box.addWidget(self.field)
        chips = QWidget()
        flow = Flow(chips, 6)
        self.kinds = QButtonGroup(self)
        for name in ("All", *search.KINDS):
            chip = Button(name)
            chip.setCheckable(True)
            chip.setChecked(name == "All")
            chip.setStyleSheet("padding: 6px 12px;")
            chip.clicked.connect(lambda _=False, n=name: self._choose_kind("" if n == "All" else n))
            self.kinds.addButton(chip)
            flow.addWidget(chip)
        box.addWidget(chips)
        self.middle = QStackedWidget()
        self.message = label("")
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.middle.addWidget(self.message)
        self.results = _Results()
        self.results.itemSelectionChanged.connect(self._on_choice)
        self.results.opened.connect(self._open)
        self.middle.addWidget(self.results)
        box.addWidget(self.middle, 1)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.state = label("", wrap=True)
        row.addWidget(self.state, 1)
        self.again_button = Button("Check again")
        self.again_button.setToolTip("Reads what is new or has changed")
        self.again_button.clicked.connect(self._start_or_stop)
        row.addWidget(self.again_button)
        self.where_button = Button("Folders…")
        self.where_button.clicked.connect(self._open_setup)
        row.addWidget(self.where_button)
        box.addLayout(row)
        self._say_nothing()
        return page

    def eventFilter(self, thing, event) -> bool:
        if thing is self.field and event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Down:
            self._go_down()
            return True
        return super().eventFilter(thing, event)

    def _go_down(self) -> None:
        if self.results.count():
            self.results.setFocus()
            if self.results.currentRow() < 0:
                self.results.setCurrentRow(0)

    def _choose_kind(self, kind: str) -> None:
        self.kind = kind
        self.search_now()

    def _say_nothing(self) -> None:
        self.message.setText("Words, numbers or a \"phrase in quotes\".\n\nFor example:  invoice march")
        self.middle.setCurrentIndex(0)

    def search_now(self) -> None:
        self._typing.stop()
        self.query = query = self.field.text().strip()
        if not search._terms(query):
            self._searching.drop()
            self.results.clear()
            self._say_nothing()
            self._choose(None)
            return
        kind = self.kind

        def job():
            db = search.open_index()
            try:
                return search.search(db, query, kind)
            finally:
                db.close()

        self._searching.ask(job)

    def _show(self, output: object) -> None:
        if isinstance(output, Exception):
            self.message.setText("The index couldn't be read. Try again in a moment.")
            self.middle.setCurrentIndex(0)
            return
        found, total = output
        kept = [f.path for f in self.results.chosen()]
        scroll = self.results.verticalScrollBar().value()
        self.results.blockSignals(True)
        self.results.clear()
        for f in found:
            row = QListWidgetItem()
            row.setData(_FOUND, f)
            row.setData(Qt.ItemDataRole.AccessibleTextRole, f"{f.path.name}, {f.place}")
            row.setToolTip(str(f.path))
            self.results.addItem(row)
            if f.path in kept:
                row.setSelected(True)
        if found and not self.results.selectedIndexes():
            self.results.setCurrentRow(0)
            scroll = 0
        self.results.blockSignals(False)
        self.results.verticalScrollBar().setValue(scroll)
        self._count = total
        if not found:
            more = "\n\nIt is still reading your files: it may appear in a moment." if self.indexer.running else "\n\nTry fewer words, or another way to say it."
            self.message.setText(f"No file says that{' among ' + self.kind.lower() if self.kind else ''}.{more}")
        with motion.swap(self, ms=motion.QUICK) if self.middle.currentIndex() != bool(found) else nullcontext():
            self.middle.setCurrentIndex(bool(found))
            self._on_choice()
        self._tell_state()

    def _while_reading(self) -> None:
        if self.query and self.isVisible() and not self._typing.isActive():
            self.search_now()

    def _build_right(self) -> QWidget:
        side = QFrame()
        side.setObjectName("right")
        side.setFixedWidth(430)
        box = QVBoxLayout(side)
        box.setContentsMargins(18, 18, 14, 16)
        box.setSpacing(8)
        self.name = QLabel()
        self.name.setObjectName("sectionTitle")
        box.addWidget(self.name)
        self.folder = label("", wrap=False)
        box.addWidget(self.folder)
        row = QHBoxLayout()
        self.place = label("", "emphasis", False)
        row.addWidget(self.place, 1)
        self.previous, self.next = Button("‹"), Button("›")
        for button, step, text in ((self.previous, -1, "Previous page that says it"), (self.next, 1, "Next page that says it")):
            button.setToolTip(text)
            button.setAccessibleName(text)
            button.setStyleSheet("padding: 3px 11px;")
            button.clicked.connect(lambda _=False, s=step: self._turn(s))
            row.addWidget(button)
        box.addLayout(row)
        self.paper = QStackedWidget()
        self.picture_area = Scroll()
        self.picture = QLabel()
        self.picture.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.picture_area.setWidget(self.picture)
        self.picture_area.setWidgetResizable(True)
        self.paper.addWidget(self.picture_area)
        self.words = QTextBrowser()
        self.words.setOpenLinks(False)
        self.words.setStyleSheet("QTextBrowser { background: transparent; border: none; }")
        self.paper.addWidget(self.words)
        box.addWidget(self.paper, 1)
        holder = QWidget()
        flow = Flow(holder, 7)
        self.buttons: dict[str, Button] = {}
        for text, help_text, do_it in (("Open", "", self._open), ("Folder", "Show it in its folder", self._folder),
                                       ("Wheel", "Convert it, or anything else the wheel does", self._wheel), ("Shelf", "Leave it on the shelf", self._shelf),
                                       ("Binder", "Put it in a project that comes out as one PDF", self._binder)):
            button = Button(text)
            button.setObjectName("primary" if text == "Open" else "")
            button.setToolTip(help_text)
            button.setStyleSheet("padding: 8px 12px;")
            button.clicked.connect(lambda _=False, h=do_it: h())
            flow.addWidget(button)
            self.buttons[text] = button
        box.addWidget(holder)
        return side

    def _on_choice(self) -> None:
        chosen = self.results.chosen()
        current = self.results.currentItem()
        found = current.data(_FOUND) if current is not None and current.isSelected() else chosen[0] if chosen else None
        self._choose(found, len(chosen))

    def _choose(self, found: search.Found | None, how_many: int = 1) -> None:
        same = found is not None and self.found is not None and (found.path, found.row, found.rows) == (self.found.path, self.found.row, self.found.rows)
        self.found = found
        self._share_out()
        if found is None:
            self._previewing.drop()
            return
        self.buttons["Open"].setText("Open" if how_many < 2 else f"Open {how_many}")
        self.buttons["Folder"].setEnabled(how_many < 2)
        if same and self._shown_query == self.query:
            return
        self._spot = found.rows.index(found.row) if found.row in found.rows else 0
        self._preview()

    _shown_query = ""

    def _share_out(self) -> None:
        self.right.setVisible(self.found is not None and self.stack.currentIndex() == 1)
        self.right.setFixedWidth(max(300, min(560, int(self.width() * 0.4))))
        if self.found is not None:
            room = self.right.width() - 40
            for where, text, how in ((self.name, self.found.path.name, Qt.TextElideMode.ElideMiddle), (self.folder, str(self.found.path.parent), Qt.TextElideMode.ElideLeft)):
                where.setText(where.fontMetrics().elidedText(text, how, room))
                where.setToolTip(text)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._share_out()

    def _turn(self, step: int) -> None:
        self._spot = max(0, min(len(self.found.rows) - 1, self._spot + step))
        self._preview()

    def _preview(self) -> None:
        found, query = self.found, self.query
        self._shown_query = query
        row, many = found.rows[self._spot], len(found.rows)
        self.previous.setVisible(many > 1)
        self.next.setVisible(many > 1)
        self.previous.setEnabled(self._spot > 0)
        self.next.setEnabled(self._spot < many - 1)
        width = int((self.right.width() - 46) * self.devicePixelRatioF())
        mark = themes.current().mark
        spot = self._spot

        def job():
            db = search.open_index()
            try:
                text, number, place = search.page_text(db, query, row)
            finally:
                db.close()
            if many > 1:
                place = f"{place[:1].upper()}{place[1:]}   {spot + 1} of {many}".strip()
            if row % search._ROOM == 0:
                text, place = "", "Its name says it"
            image, at = _drawn(found.path, number, query, width, mark)
            return image, at, text, place

        self._previewing.ask(job)

    @motion.softly("paper", motion.QUICK)
    def _show_preview(self, output: object) -> None:
        if isinstance(output, Exception):
            output = (None, 0, "", "")
        image, at, text, place = output
        self.place.setText(place)
        if image is not None:
            picture = QPixmap.fromImage(image)
            picture.setDevicePixelRatio(self.devicePixelRatioF())
            self.picture.setPixmap(picture)
            self.paper.setCurrentIndex(0)
            top = int(at / self.devicePixelRatioF()) - self.picture_area.height() // 3
            QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
            self.picture_area.verticalScrollBar().setValue(max(0, top))
            return
        theme = themes.current()
        if not text:
            self.words.setHtml(f"<p style='color:{theme.soft}'>There is no preview of this file.</p>")
        else:
            shown = html.escape(text).replace("\n", "<br>")
            shown = shown.replace(search._ON, f"<a name='here'></a><span style='background:{theme.accent}; color:{theme.on_accent}'>").replace(search._OFF, "</span>")
            self.words.setHtml(f"<div style='color:{theme.text}; line-height:140%'>{shown}</div>")
            self.words.scrollToAnchor("here")
        self.paper.setCurrentIndex(1)

    def _paths(self) -> list[Path]:
        paths = [f.path for f in self.results.chosen()]
        here = [p for p in paths if p.exists()]
        if len(here) < len(paths):
            self.state.setText("It isn't there anymore: it was moved or deleted. “Check again” brings the list up to date.")
        return here

    def _open(self) -> None:
        paths = self._paths()
        if len(paths) > 8 and not dialogs.ask(self, "Search", f"Open {len(paths)} files at once?", yes="Open them"):
            return
        for path in paths:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _folder(self) -> None:
        if paths := self._paths():
            show_in_folder(paths[0])

    def _wheel(self) -> None:
        if paths := self._paths():
            self.main_window.resident.open_wheel(paths)

    def _shelf(self) -> None:
        if paths := self._paths():
            self.main_window.resident.show_shelf().add(paths)

    def _binder(self) -> None:
        if paths := self._paths():
            self.main_window.resident.open_editor("binder", paths)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.stack.currentIndex() == 1:
            self.field.setFocus()
            self._counting.ask(self._totals)

    @staticmethod
    def _totals() -> dict:
        db = search.open_index()
        try:
            return search.totals(db)
        finally:
            db.close()

    _known: dict = {}

    def _show_totals(self, output: object) -> None:
        if isinstance(output, Exception):
            return
        self._known = output
        old = time.time() - output["checked"] > _FRESH
        unfinished = output["waiting"] or output["pictures"] and search.choices()["photos"]
        if (old or unfinished) and not self._held and self.isVisible() and not self.indexer.running:
            self.update_index()
        self._tell_state()

    def update_index(self) -> None:
        if not search.choices()["folders"]:
            return
        self.state.setText("Looking for files…")
        self.again_button.setText("Stop")
        self._again.start()
        try:
            self.indexer.start()
        except OSError as e:
            self._on_end(False)
            self.state.setText(f"Couldn't start: {e.strerror or e}")

    def _start_or_stop(self) -> None:
        if self.indexer.running:
            self._held = True
            self.indexer.stop()
        else:
            self._held = False
            self.update_index()

    def stop_it(self) -> None:
        self.indexer.stop()
        self._held = False

    def _on_progress(self, said: dict) -> None:
        if not self.indexer.running:
            return
        phase, done, total = said["phase"], said.get("done", 0), said.get("total", 0)
        self._trouble = said.get("text", "") if phase == "error" else ""
        if phase == "look":
            text = f"Looking for files… {done:,}"
        elif phase == "read":
            text = f"Reading {done:,} of {total:,}. You can already search."
        else:
            text = f"Reading photos and scans: {done:,} of {total:,}. You can already search."
        if phase != "error":
            self.state.setText(text)
            self.state.setToolTip(said.get("name", ""))

    _trouble = ""

    def _on_end(self, good: bool) -> None:
        self._again.stop()
        self.again_button.setText("Check again")
        self.state.setToolTip("")
        if good:
            self._held = self._held or good
            self._counting.ask(self._totals)
            if self.query:
                self.search_now()
        else:
            self._held = True
            self.state.setText(self._trouble or "Something stopped it. Try “Check again”.")

    def _tell_state(self) -> None:
        if self.indexer.running or not self._known:
            return
        k = self._known
        text = f"{self._count:,} found · " if self.query else ""
        text += f"{k['files']:,} files"
        left = k["waiting"] + (k["pictures"] if search.choices()["photos"] else 0)
        if left:
            text += f" · {left:,} still to read"
        elif k["checked"]:
            when = datetime.fromtimestamp(k["checked"])
            text += f" · checked {'today ' if when.date() == datetime.now().date() else when.strftime('%b %d, ')}{when.strftime('%H:%M')}"
        self.state.setText(text)
        by_name = [t for t in (f"{k['bad']:,} couldn't be read" if k["bad"] else "", f"{k['online']:,} are only in OneDrive" if k["online"] else "") if t]
        self.state.setToolTip(f"{' and '.join(by_name)}: they are found by their name." if by_name else "")


def _drawn(path: Path, number: int, query: str, width: int, mark: str) -> tuple[QImage | None, int]:
    ext = path.suffix.lower()
    try:
        if ext in (".pdf", ".xps", ".oxps"):
            import pymupdf

            with pymupdf.open(str(path)) as document:
                page = document[max(0, min(number, document.page_count) - 1)]
                scale = width / max(1, page.rect.width)
                pixels = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
                image = QImage(pixels.samples, pixels.width, pixels.height, pixels.stride, QImage.Format.Format_RGB888).copy()
                boxes = [pymupdf.Rect(b) * page.rotation_matrix for b in search.spots(page.get_text("words", sort=False), query)]
            p = QPainter(image)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
            for b in boxes:
                color = QColor(mark)
                color.setHsv(color.hue(), min(color.saturation(), 120), 255)
                p.fillRect(QRectF(b.x0 * scale - 2, b.y0 * scale - 1, b.width * scale + 4, b.height * scale + 2), color)
            p.end()
            return image, int(min((b.y0 for b in boxes), default=0) * scale)
        if format_of(path) in IMAGE_FORMATS:
            from ..tools.image import _rgb, open_item

            picture = _rgb(open_item(path))
            picture.thumbnail((width, width * 3))
            return QImage(picture.tobytes(), picture.width, picture.height, picture.width * 3, QImage.Format.Format_RGB888).copy(), 0
    except Exception:
        pass
    return None, 0
