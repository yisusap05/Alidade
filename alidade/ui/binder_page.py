from __future__ import annotations

import copy
import re
import threading
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QImage, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QStackedWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .. import binder as engine
from ..actions import available_engines, downloads
from ..binder import Binder, Group, Item
from ..config import APP_DIR
from ..processes import Cancelled, explain
from .controls import Button, List, Menu, Progress, Scroll, Sign, Tree
from . import dialogs, motion, themes
from .recipes_page import _List
from .widgets import Flow, Switch, choose_files, initial_folder, label

_THING = Qt.ItemDataRole.UserRole
_STATES = {"new": "New", "changed": "Changed", "missing": "Not found", "same": "In the PDF"}


class Files(Tree):
    moved = Signal(list, object, int)
    dropped = Signal(list, object, int)
    removed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setColumnCount(4)
        self.setHeaderLabels(["File", "Type", "Pages", "State"])
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.EditKeyPressed)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setIndentation(18)
        self.setRootIsDecorated(False)
        self.setItemsExpandable(False)
        self.setAccessibleName("Sections and files")
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        head = self.header()
        head.setStretchLastSection(False)
        head.setSectionsMovable(False)
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 62), (2, 66), (3, 112)):
            head.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.setColumnWidth(column, width)

    def things(self) -> list:
        output = []
        for g in range(self.topLevelItemCount()):
            section = self.topLevelItem(g)
            output += [r.data(0, _THING) for r in (section, *(section.child(i) for i in range(section.childCount()))) if r.isSelected()]
        return output

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Delete:
            self.removed.emit()
        else:
            super().keyPressEvent(event)

    @staticmethod
    def _paths(event) -> list[Path]:
        return [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]

    def dragEnterEvent(self, event) -> None:
        if event.source() is self:
            super().dragEnterEvent(event)
        elif self._paths(event):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        super().dragMoveEvent(event)
        if event.source() is not self:
            event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def _place(self, event) -> tuple[Group | None, int, int]:
        row = self.itemAt(event.position().toPoint())
        where = self.dropIndicatorPosition()
        after = where == QAbstractItemView.DropIndicatorPosition.BelowItem
        if row is None:
            return None, -1, self.topLevelItemCount()
        section = row.parent() or row
        g = self.indexOfTopLevelItem(section)
        if section is row:
            over = where == QAbstractItemView.DropIndicatorPosition.AboveItem
            return section.data(0, _THING), 0 if after else section.childCount(), g if over else g + 1
        return section.data(0, _THING), section.indexOfChild(row) + (where != QAbstractItemView.DropIndicatorPosition.AboveItem), g + 1

    def dropEvent(self, event) -> None:
        group, position, order = self._place(event)
        if event.source() is self:
            things = self.things()
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            self.setState(QAbstractItemView.State.NoState)
            if any(isinstance(t, Group) for t in things):
                self.moved.emit([t for t in things if isinstance(t, Group)], None, order)
            elif group is not None:
                self.moved.emit(things, group, position)
        elif paths := self._paths(event):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            self.setState(QAbstractItemView.State.NoState)
            self.dropped.emit(paths, group, position)
        self.viewport().update()


class BinderPage(QWidget):
    _advance = Signal(int, float, str)
    _ended = Signal(int, object)
    _states_ready = Signal(int, object, object)

    def __init__(self, main_window) -> None:
        super().__init__()
        self.main_window = main_window
        self.config = main_window.config
        self.binders = engine.load_all()
        self.making: engine.Making | None = None
        self._makes: Binder | None = None
        self._series = self._look = 0
        self._looking = self._loading = False
        self._before: tuple[Binder, list[Group]] | None = None
        self._reasons: dict[int, str] = {}
        self._troubled: tuple[engine.Binder, Path] | None = None
        self._target = Path()
        self._skipped: list[str] = []
        self.states: dict[int, str] = {}
        self.setObjectName("seeThrough")
        self.setAcceptDrops(True)
        row = self.row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.left = self._build_left()
        row.addWidget(self.left)
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_welcome())
        self.stack.addWidget(self._build_middle())
        row.addWidget(self.stack, 1)
        self.right = self._build_right()
        row.addWidget(self.right)

        self._advance.connect(self._on_progress)
        self._ended.connect(self._on_made)
        self._states_ready.connect(self._on_states)
        self._draw_cover = QTimer(self, singleShot=True, interval=250)
        self._draw_cover.timeout.connect(self._paint_cover)
        self._keep = QTimer(self, singleShot=True, interval=600)
        self._keep.timeout.connect(self._save)
        self._watch = QTimer(self, interval=4000)
        self._watch.timeout.connect(self.check)
        undo = QShortcut(QKeySequence.StandardKey.Undo, self.tree, context=Qt.ShortcutContext.WidgetShortcut)
        undo.activated.connect(self._undo)
        self._fill_list(0)

    def _build_left(self) -> QWidget:
        side = QFrame()
        side.setObjectName("left")
        side.setFixedWidth(212)
        box = QVBoxLayout(side)
        box.setContentsMargins(16, 26, 16, 20)
        box.setSpacing(10)
        self.listing = List()
        self.listing.setObjectName("choosable")
        self.listing.setAccessibleName("Your binders")
        self.listing.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.listing.currentRowChanged.connect(self._choose)
        self.listing.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.listing.customContextMenuRequested.connect(lambda _p: self._binder_menu())
        box.addWidget(self.listing, 1)
        for text, do_it, name in (("New binder", self.new_binder, "primary"), ("Duplicate", self._duplicate, ""), ("Delete", self._delete, "danger")):
            button = Button(text)
            button.setObjectName(name)
            button.clicked.connect(lambda _=False, h=do_it: h())
            box.addWidget(button)
            if name != "primary":
                setattr(self, f"_{text.lower()}_button", button)
        return side

    def _build_welcome(self) -> QWidget:
        page = QFrame()
        page.setObjectName("canvas")
        box = QVBoxLayout(page)
        box.setContentsMargins(48, 40, 48, 40)
        box.addStretch(2)
        for text, name in (("Everything in one PDF", "pageTitle"),
                           ("Drop a whole project here: drawings, calculations, Word, Excel, photos, PDFs.\n"
                            "You get a single PDF with a cover, contents, sections and page numbers.\n"
                            "When a file changes, Alidade tells you and makes it again.", "secondary")):
            words = label(text, name)
            words.setAlignment(Qt.AlignmentFlag.AlignCenter)
            box.addWidget(words)
            box.addSpacing(14)
        row = QHBoxLayout()
        row.addStretch(1)
        for text, do_it, name in (("Choose files…", self._choose_files, "primary"), ("Choose a folder…", self._choose_folder, "")):
            button = Button(text)
            button.setObjectName(name)
            button.clicked.connect(lambda _=False, h=do_it: h())
            row.addWidget(button)
        row.addStretch(1)
        box.addLayout(row)
        box.addStretch(3)
        return page

    def _build_middle(self) -> QWidget:
        page = QFrame()
        page.setObjectName("canvas")
        box = QVBoxLayout(page)
        box.setContentsMargins(34, 26, 28, 20)
        box.setSpacing(12)
        self.heading = label("", "pageTitle", False)
        self.heading.setMinimumWidth(80)
        box.addWidget(self.heading)
        top = QWidget()
        row = Flow(top, 8)
        for text, do_it in (("Add files…", self._choose_files), ("Add folder…", self._choose_folder), ("New section", self._new_section)):
            button = Button(text)
            button.clicked.connect(lambda _=False, h=do_it: h())
            row.addWidget(button)
        self.options_button = Button("Cover and options")
        self.options_button.setCheckable(True)
        self.options_button.toggled.connect(lambda _on: self._swap_sides())
        row.addWidget(self.options_button)
        box.addWidget(top)
        self.tree = Files()
        self.tree.moved.connect(self._move)
        self.tree.dropped.connect(self._drop_at)
        self.tree.removed.connect(self._remove)
        self.tree.itemChanged.connect(self._renamed)
        self.tree.itemDoubleClicked.connect(self._double)
        self.tree.itemSelectionChanged.connect(self._refresh_tools)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._file_menu)
        box.addWidget(self.tree, 1)
        tools = QHBoxLayout()
        tools.setSpacing(4)
        self.tools: dict[str, Button] = {}
        for key, text, help_text, do_it in (
            ("up", "↑", "Move up", lambda: self._nudge(-1)), ("down", "↓", "Move down", lambda: self._nudge(1)),
            ("rename", "Rename", "How it is called in the contents (F2)", self._rename), ("pages", "Pages…", "Use only some pages", self._pages),
            ("find", "Locate…", "Tell where the file is now", self._locate), ("remove", "Remove", "Take it out of the binder. The file isn't deleted", self._remove),
            ("undo", "Undo", "Bring back what was there before (Ctrl+Z)", self._undo)):
            button = Button(text)
            button.setObjectName("danger")
            button.setToolTip(help_text)
            button.setAccessibleName(help_text if len(text) == 1 else text.strip("…"))
            button.clicked.connect(lambda _=False, h=do_it: h())
            self.tools[key] = button
            tools.addWidget(button)
        tools.addStretch(1)
        box.addLayout(tools)
        self.notice = label("")
        self.notice.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(self.notice)
        self.bar = Progress()
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 1000)
        self.bar.hide()
        box.addWidget(self.bar)
        buttons = QWidget()
        bottom = Flow(buttons, 8)
        self.make_button = Button("Create PDF")
        self.make_button.setObjectName("primary")
        self.make_button.clicked.connect(self._make_or_cancel)
        bottom.addWidget(self.make_button)
        self.without = Button("Make it without them")
        self.without.setToolTip("The files with a problem stay in the binder, but not in this PDF")
        self.without.clicked.connect(self._make_without)
        self.without.hide()
        bottom.addWidget(self.without)
        self.after: list[Button] = []
        for text, do_it, help_text in (("Open", self._open, ""), ("Review", self._review, "Blank, repeated or sideways pages, blurry photos, hidden data…"), ("Folder", self._show, "Show it in its folder"),
                                       ("Wheel", self._wheel, "Sign it, shrink it, send it to your phone…"), ("Save as…", self._save_as, "")):
            button = Button(text)
            button.setToolTip(help_text)
            button.clicked.connect(lambda _=False, h=do_it: h())
            bottom.addWidget(button)
            self.after.append(button)
        box.addWidget(buttons)
        return page

    def _build_right(self) -> QWidget:
        side = QFrame()
        side.setObjectName("right")
        side.setFixedWidth(296)
        outer = QVBoxLayout(side)
        outer.setContentsMargins(20, 22, 6, 12)
        scroll = Scroll()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        inside = QWidget()
        scroll.setWidget(inside)
        box = QVBoxLayout(inside)
        box.setContentsMargins(0, 0, 14, 0)
        box.setSpacing(9)
        self.sample = QLabel()
        self.sample.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sample.setAccessibleName("How the cover looks")
        box.addWidget(self.sample)
        self.switches: dict[str, Switch] = {}
        self.fields: dict[str, QLineEdit] = {}
        box.addWidget(self._field("title", "Title", "Title"))

        def switch(key: str, text: str) -> None:
            line = QHBoxLayout()
            line.addWidget(label(text, ""), 1)
            self.switches[key] = s = Switch(True)
            s.setAccessibleName(text)
            s.toggled.connect(lambda on, k=key: self._set(k, on))
            line.addWidget(s)
            box.addLayout(line)

        switch("cover", "Cover")
        self.cover_options = QWidget()
        covers = QVBoxLayout(self.cover_options)
        covers.setContentsMargins(0, 0, 0, 6)
        covers.setSpacing(7)
        box.addWidget(self.cover_options)
        for key, name, example in (("subtitle", "Subtitle", "Subtitle"), ("by", "Prepared by", "Prepared by"), ("whom", "Prepared for", "Prepared for"),
                                   ("date", "Date", "")):
            covers.addWidget(self._field(key, name, example))
        self.pictures: dict[str, Button] = {}
        for key, text in (("logo", "Logo…"), ("signature", "Signature…")):
            line = QHBoxLayout()
            button = Button(text)
            button.clicked.connect(lambda _=False, k=key: self._picture(k))
            line.addWidget(button, 1)
            clear = Sign("cross", f"Remove the {key}", 30)
            clear.clicked.connect(lambda _=False, k=key: self._set(k, ""))
            line.addWidget(clear)
            covers.addLayout(line)
            self.pictures[key] = clear
        for key, text in (("contents", "Contents"), ("dividers", "A page before each section"), ("numbers", "Page numbers")):
            switch(key, text)
        self.lists: dict[str, _List] = {}
        for key, text, options in (
            ("ink", "Color", [(name, k) for k, (name, _c) in engine.INKS.items()]),
            ("paper", "Paper", [(p[0], k) for k, p in engine.PAPERS.items()]),
            ("language", "Printed words in", [(w["name"], k) for k, w in engine.WORDS.items()]),
            ("limit", "Largest size", [("No limit" if not s else f"{s} MB", s) for s in engine.SIZES])):
            line = QHBoxLayout()
            line.addWidget(label(text, "", False), 1)
            listing = self.lists[key] = _List()
            listing.setAccessibleName(text)
            listing.setMinimumWidth(116)
            for name, value in options:
                listing.addItem(name, value)
            listing.activated.connect(lambda _i, k=key, c=listing: self._set(k, c.currentData()))
            line.addWidget(listing, 1)
            box.addLayout(line)
        switch("auto", "Update by itself")
        self.auto_text = label("")
        box.addWidget(self.auto_text)
        box.addStretch(1)
        return side

    def _field(self, key: str, name: str, example: str) -> QLineEdit:
        field = self.fields[key] = QLineEdit()
        field.setAccessibleName(name)
        field.setPlaceholderText(example)
        field.setToolTip(name)
        field.setMaxLength(200)
        field.textEdited.connect(lambda text, k=key: self._set(k, text))
        return field

    @property
    def binder(self) -> Binder | None:
        row = self.listing.currentRow()
        return self.binders[row] if 0 <= row < len(self.binders) else None

    def _fill_list(self, row: int) -> None:
        self.listing.blockSignals(True)
        self.listing.clear()
        for b in self.binders:
            self.listing.addItem(b.title.strip() or "Untitled")
        self.listing.setCurrentRow(min(row, len(self.binders) - 1))
        self.listing.blockSignals(False)
        self._choose()

    @motion.softly()
    def _choose(self, _row: int = 0) -> None:
        self._save()
        b = self.binder
        self._reasons, self.states, self._before = {}, {}, None
        self.stack.setCurrentIndex(b is not None)
        self._share_out()
        self._duplicate_button.setEnabled(b is not None)
        self._delete_button.setEnabled(b is not None)
        if b is None:
            return
        self._loading = True
        for key, field in self.fields.items():
            field.setText(getattr(b, key))
            field.setCursorPosition(0)
        for key, s in self.switches.items():
            s.setChecked(getattr(b, key))
        for key, listing in self.lists.items():
            listing.setCurrentIndex(max(0, listing.findData(getattr(b, key))))
        self._loading = False
        self._refresh_options()
        self._paint_tree()
        self._paint_cover()
        self.check()

    def new_binder(self, title: str = "New binder") -> Binder:
        b = engine.new_one(title)
        if self.binders:
            last = self.binders[0]
            b.by, b.ink, b.paper, b.language, b.limit = last.by, last.ink, last.paper, last.language, last.limit
            if (logo := last.folder / (last.logo or "-")).is_file():
                try:
                    engine.keep_picture(b, "logo", logo)
                except (OSError, ValueError):
                    pass
        self.binders.insert(0, b)
        self._write(b)
        self._fill_list(0)
        self.fields["title"].setFocus()
        self.fields["title"].selectAll()
        return b

    def _duplicate(self) -> None:
        if self.binder is not None:
            self._save()
            self.binders.insert(0, engine.duplicate(self.binder))
            self._fill_list(0)

    def _delete(self) -> None:
        b = self.binder
        if b is None:
            return
        if self._makes is b:
            dialogs.tell(self, "Binder", "Its PDF is being made", "Wait for it to finish, or cancel it, and then delete the binder.")
            return
        if dialogs.ask(self, "Binder", f"Delete “{b.title.strip() or 'Untitled'}”?", "Your files and the PDFs you already made aren't touched.",
                       "Delete", danger=True):
            self._keep.stop()
            engine.delete(b)
            row = self.binders.index(b)
            self.binders.remove(b)
            self._fill_list(row)

    def _binder_menu(self) -> None:
        if self.binder is not None:
            menu = Menu(self)
            menu.addAction("Duplicate", self._duplicate)
            menu.addAction("Delete", self._delete)
            menu.exec(self.cursor().pos())

    def _write(self, b: Binder) -> None:
        try:
            engine.save(b)
        except OSError as e:
            dialogs.tell(self, "Binder", "Couldn't save the binder", str(e), bad=True)

    def _save(self) -> None:
        if self._keep.isActive():
            self._keep.stop()
            self._write(self._last_touched)

    def _touched(self) -> None:
        if self.binder is not None:
            if self._keep.isActive() and self._last_touched is not self.binder:
                self._save()
            self._last_touched = self.binder
            self._keep.start()

    _last_touched: Binder | None = None

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._watch.stop()
        self._save()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._watch.start()
        self.check()

    def _set(self, key: str, value) -> None:
        b = self.binder
        if self._loading or b is None:
            return
        setattr(b, key, value)
        if key == "auto":
            self._touched()
            self._save()
            self.main_window.resident.auto_binder.apply()
        if key == "title":
            self.listing.currentItem().setText(value.strip() or "Untitled")
        self._touched()
        self._refresh_options()
        self._refresh_state()
        self._draw_cover.start()

    def _refresh_options(self) -> None:
        b = self.binder
        self._share_out()
        self.cover_options.setVisible(b.cover)
        self.auto_text.setText("Save one of its files and the PDF is made again, also with this window closed. You get a notice."
                               if b.made or not b.auto else "It starts after the first time you create the PDF.")
        self.auto_text.setVisible(b.auto)
        self.sample.setVisible(b.cover)
        self.fields["date"].setPlaceholderText(engine.written_date(Binder(language=b.language)))
        for key, clear in self.pictures.items():
            clear.setVisible(bool(getattr(b, key)))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._share_out()

    @motion.softly()
    def _swap_sides(self) -> None:
        self._share_out()

    def _share_out(self) -> None:
        b, narrow = self.binder, self.width() < 1000
        self.options_button.setVisible(narrow)
        options = b is not None and (not narrow or self.options_button.isChecked())
        self.right.setVisible(options)
        self.left.setVisible(not (narrow and options))
        if b is not None:
            room = self.width() - (self.right.width() if options else 0) - (self.left.width() if not (narrow and options) else 0) - 110
            title = b.title.strip() or "Untitled"
            self.heading.setText(self.heading.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, max(120, room)))
            self.heading.setToolTip(title)

    def _paint_cover(self) -> None:
        b = self.binder
        if b is None or not b.cover:
            return
        ratio = self.devicePixelRatioF()
        try:
            drawn = engine.cover_picture(b, round(186 * ratio))
        except Exception:
            self.sample.clear()
            return
        image = QImage(drawn.samples, drawn.width, drawn.height, drawn.stride, QImage.Format.Format_RGB888).copy()
        framed = QPixmap(image.width() + 2, image.height() + 2)
        framed.fill(QColor(themes.current().line))
        p = QPainter(framed)
        p.drawImage(1, 1, image)
        p.end()
        framed.setDevicePixelRatio(ratio)
        self.sample.setPixmap(framed)

    def _picture(self, key: str) -> None:
        b = self.binder
        saved = APP_DIR / "signature.png"
        source = None
        if key == "signature" and saved.is_file() and not b.signature:
            answer = dialogs.pick(self, "Signature", "Which signature?", ["The one you saved in Sign", "A photo or a scan of another one"])
            if answer < 0:
                return
            source = saved if answer == 0 else None
        if source is None:
            chosen = choose_files(self, "Your logo" if key == "logo" else "Photo or scan of the signature",
                                  "Images (*.png *.jpg *.jpeg *.webp *.heic *.bmp *.tif *.tiff *.svg)", one_item=True)
            if not chosen:
                return
            source = Path(chosen[0])
        try:
            engine.keep_picture(b, key, source)
        except Exception as e:
            dialogs.tell(self, key.capitalize(), "That picture can't be used", explain(e, source), bad=True)
            return
        self._set(key, f"{key}.png")

    def _choose_files(self) -> None:
        if paths := choose_files(self, "Files for the binder"):
            self.add([Path(p) for p in paths])

    def _choose_folder(self) -> None:
        if folder := QFileDialog.getExistingDirectory(self, "Folder for the binder", initial_folder()):
            self.add([Path(folder)])

    def add(self, paths: list[Path], group: Group | None = None, position: int = -1) -> None:
        paths = [p for p in paths if p.exists()]
        if not paths:
            return
        if self.binder is None:
            place = paths[0] if paths[0].is_dir() else paths[0].parent
            self.new_binder(place.name if place.name.casefold() not in ("desktop", "downloads", "documents", "") else "New binder")
        b = self.binder
        self._remember()
        from ..actions import _is_temporary

        try:
            paths = [engine.keep_copy(b, p) if p.is_file() and _is_temporary(p) and engine.fits(p) else p for p in paths]
        except OSError:
            pass
        size = len(group.items) if group is not None else 0
        count, left_out = engine.add(b, paths, group)
        if group is not None and 0 <= position < size:
            new_ones = group.items[size:]
            del group.items[size:]
            group.items[position:position] = new_ones
        self._changed()
        if left_out:
            names = ", ".join(left_out[:4]) + (f" and {len(left_out) - 4} more" if len(left_out) > 4 else "")
            self._say(f"Can't be turned into pages: {names}.", "error")
        elif not count:
            self._say("Those files are already in the binder." if any(p.is_file() for p in paths) else "There's nothing in there that can become pages.")

    def receive(self, paths: list[Path]) -> None:
        if self.binders:
            names = [f"{n}. {b.title.strip() or 'Untitled'}" for n, b in enumerate(self.binders, 1)]
            chosen = dialogs.pick(self, "To a binder", "Which binder are they for?", [*names, "A new binder"])
            if chosen < 0:
                return
            if chosen < len(names):
                self.listing.setCurrentRow(chosen)
            else:
                self.new_binder()
        self.add(paths)

    def _drop_at(self, paths: list[Path], group: Group | None, position: int) -> None:
        self.add(paths, group, position)

    def dragEnterEvent(self, event) -> None:
        if any(u.isLocalFile() for u in event.mimeData().urls()) and event.source() is None:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()

    def dropEvent(self, event) -> None:
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.add(paths)

    def _remember(self) -> None:
        b = self.binder
        self._before = (b, copy.deepcopy(b.groups))

    def _undo(self) -> None:
        if self._before is not None and self._before[0] is self.binder:
            b, groups = self._before
            self._before = (b, b.groups)
            b.groups = groups
            self._changed()

    def _changed(self, keep: list | None = None) -> None:
        self._reasons = {}
        self._say("")
        self._touched()
        self._paint_tree(keep)
        self.check()

    def _paint_tree(self, keep: list | None = None) -> None:
        b = self.binder
        chosen = {id(t) for t in (self.tree.things() if keep is None else keep)}
        spot = self.tree.verticalScrollBar().value()
        self.tree.blockSignals(True)
        self.tree.clear()
        base = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEditable | Qt.ItemFlag.ItemIsDragEnabled | Qt.ItemFlag.ItemIsDropEnabled
        for group in b.groups:
            section = QTreeWidgetItem([group.name])
            section.setData(0, _THING, group)
            section.setFlags(base)
            font = self.tree.font()
            font.setPixelSize(16)
            font.setBold(True)
            section.setFont(0, font)
            section.setSizeHint(0, QSize(0, 42))
            section.setForeground(0, QColor(themes.current().accent))
            self.tree.addTopLevelItem(section)
            section.setFirstColumnSpanned(True)
            for item in group.items:
                row = QTreeWidgetItem([item.shown, Path(item.path).suffix.lstrip(".").upper(), item.pages or "All", ""])
                row.setData(0, _THING, item)
                row.setFlags(base)
                row.setToolTip(0, item.path)
                row.setSizeHint(0, QSize(0, 34))
                row.setForeground(1, QColor(themes.current().soft))
                row.setForeground(2, QColor(themes.current().soft))
                section.addChild(row)
                row.setSelected(id(item) in chosen)
            section.setExpanded(True)
            section.setSelected(id(group) in chosen)
        self.tree.verticalScrollBar().setValue(spot)
        self.tree.blockSignals(False)
        self._refresh_state()
        self._refresh_tools()

    def _rows(self):
        for g in range(self.tree.topLevelItemCount()):
            section = self.tree.topLevelItem(g)
            yield from (section.child(i) for i in range(section.childCount()))

    def _refresh_tools(self) -> None:
        things = self.tree.things()
        files = [t for t in things if isinstance(t, Item)]
        for key, on in (("up", things), ("down", things), ("rename", len(things) == 1), ("pages", len(things) == len(files) == 1), ("remove", things),
                        ("find", len(files) == 1 and self.states.get(id(files[0])) == "missing"), ("undo", self._before and self._before[0] is self.binder)):
            self.tools[key].setEnabled(bool(on))
        self.tools["find"].setVisible(self.tools["find"].isEnabled())
        self.tools["undo"].setVisible(self.tools["undo"].isEnabled())

    def _move(self, things: list, group: Group | None, position: int) -> None:
        b = self.binder
        self._remember()
        if group is None:
            before = [g for g in b.groups[:position] if not any(g is t for t in things)]
            rest = [g for g in b.groups if not any(g is t for t in things)]
            b.groups = [*rest[: len(before)], *things, *rest[len(before) :]]
        else:
            place = sum(not any(i is t for t in things) for i in group.items[:position])
            for g in b.groups:
                g.items = [i for i in g.items if not any(i is t for t in things)]
            group.items[place:place] = things
        self._changed(things)

    def _nudge(self, step: int) -> None:
        b, things = self.binder, self.tree.things()
        if not things:
            return
        groups = [t for t in things if isinstance(t, Group)]
        if groups:
            place = b.groups.index(groups[0] if step < 0 else groups[-1])
            if 0 <= place + step < len(b.groups):
                self._move(groups, None, place + (step if step < 0 else 2))
            return
        first = things[0] if step < 0 else things[-1]
        g = next(n for n, group in enumerate(b.groups) if any(i is first for i in group.items))
        place = next(n for n, i in enumerate(b.groups[g].items) if i is first)
        if 0 <= place + step < len(b.groups[g].items):
            self._move(things, b.groups[g], place + (step if step < 0 else 2))
        elif 0 <= g + step < len(b.groups):
            self._move(things, b.groups[g + step], len(b.groups[g + step].items) if step < 0 else 0)

    def _new_section(self) -> None:
        self._remember()
        group = Group("New section")
        self.binder.groups.append(group)
        self._changed([group])
        self._rename()

    def _rename(self) -> None:
        if chosen := self.tree.selectedItems():
            self.tree.setCurrentItem(chosen[0])
            self.tree.setFocus()
            self.tree.editItem(chosen[0], 0)

    def _renamed(self, row: QTreeWidgetItem, column: int) -> None:
        thing = row.data(0, _THING)
        if column or thing is None:
            return
        text = " ".join(row.text(0).split())
        if isinstance(thing, Group):
            thing.name = text or thing.name
        else:
            thing.title = "" if text == Path(thing.path).stem else text
        self.tree.blockSignals(True)
        row.setText(0, thing.name if isinstance(thing, Group) else thing.shown)
        self.tree.blockSignals(False)
        self._touched()
        self._refresh_state()

    def _double(self, row: QTreeWidgetItem, _column: int) -> None:
        thing = row.data(0, _THING)
        if isinstance(thing, Group):
            self._rename()
        elif Path(thing.path).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(thing.path))

    def _pages(self) -> None:
        item = next((t for t in self.tree.things() if isinstance(t, Item)), None)
        if item is None:
            return

        def check(text: str) -> str:
            try:
                engine.which_pages(text, 100_000)
            except ValueError:
                return "Write page numbers, like 1-3, 5."
            return ""

        text = dialogs.write(self, "Pages", f"Which pages of “{item.shown}”?", "Leave it empty for all of them.", item.pages, check, "For example: 1-3, 5")
        if text is None:
            return
        self._remember()
        item.pages = " ".join(text.split())
        self._changed()

    def _locate(self) -> None:
        item = next((t for t in self.tree.things() if isinstance(t, Item)), None)
        chosen = item and choose_files(self, f"Where is {Path(item.path).name}?", one_item=True)
        if not chosen:
            return
        new_one = Path(chosen[0])
        if not engine.fits(new_one):
            self._say(f"{new_one.name} can't be turned into pages.", "error")
            return
        self._remember()
        old_folder, item.path = Path(item.path).parent, str(new_one)
        for other in self.binder.items:
            old = Path(other.path)
            if other is not item and not old.exists() and old.is_relative_to(old_folder) and (there := new_one.parent / old.relative_to(old_folder)).is_file():
                other.path = str(there)
        self._changed()

    def _remove(self) -> None:
        things = self.tree.things()
        if not things:
            return
        self._remember()
        b = self.binder
        b.groups = [g for g in b.groups if not any(g is t for t in things)]
        for g in b.groups:
            g.items = [i for i in g.items if not any(i is t for t in things)]
        self._changed([])

    def _file_menu(self, point) -> None:
        things = self.tree.things()
        if not things:
            return
        menu = Menu(self)
        if len(things) == 1 and isinstance(things[0], Item):
            path = Path(things[0].path)
            if path.exists():
                from .convert_page import show_in_folder

                menu.addAction("Open", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))))
                menu.addAction("Show in folder", lambda: show_in_folder(path))
                menu.addSeparator()
        for key in ("rename", "pages", "find", "remove"):
            if self.tools[key].isEnabled():
                menu.addAction(self.tools[key].text(), self.tools[key].click)
        menu.exec(self.tree.viewport().mapToGlobal(point))

    def check(self) -> None:
        b = self.binder
        if b is None or self._looking or not self.isVisible() or self._makes is b:
            return
        self._looking = True
        self._look += 1
        mark, items, config = self._look, b.items, self.config

        def look() -> None:
            states = {}
            try:
                available = available_engines(config)
                for item in items:
                    states[id(item)] = engine.state_of(item)
                    if missing := states[id(item)] != "missing" and engine.needs(Path(item.path), config, available):
                        states[id(item)] = f"needs {missing}"
            finally:
                try:
                    self._states_ready.emit(mark, b, states)
                except RuntimeError:
                    pass

        threading.Thread(target=look, daemon=True, name="binder-look").start()

    def _on_states(self, _mark: int, b: Binder, states: dict) -> None:
        self._looking = False
        if b is not self.binder:
            self.check()
            return
        if any(id(i) not in states for i in b.items):
            self.states.update(states)
            self.check()
        else:
            self.states = states
        self._refresh_state()
        self._refresh_tools()

    def _refresh_state(self) -> None:
        b = self.binder
        if b is None:
            return
        t = themes.current()
        self.tree.blockSignals(True)
        for row in self._rows():
            item = row.data(0, _THING)
            state = self.states.get(id(item), "")
            reason = self._reasons.get(id(item), "")
            text = "Problem" if reason else f"Needs {state[6:].capitalize()}" if state.startswith("needs") else _STATES.get(state, "")
            row.setText(3, text)
            row.setToolTip(3, reason or ("Install it in Settings → Engines" if state.startswith("needs") else ""))
            row.setForeground(3, QColor(t.bad if reason or state == "missing" or state.startswith("needs") else t.accent if state == "changed" else t.soft))
        self.tree.blockSignals(False)
        mine = self._makes is b
        made = bool(b.made) and Path(b.output).is_file()
        for button in self.after:
            button.setVisible(made and not mine)
        self.make_button.setText("Cancel" if mine else "Update PDF" if made else "Create PDF")
        values = [self.states.get(id(i), "") for i in b.items]
        self.make_button.setEnabled(mine or bool(values) and self.making is None)
        self.bar.setVisible(mine)
        self.without.setVisible(self._troubled is not None and self._troubled[0] is b and not mine and 0 < len(self._reasons) < len(b.items))
        self.without.setText("Make it without it" if len(self._reasons) == 1 else f"Make it without those {len(self._reasons)}")
        if mine or self._reasons or self._sticky:
            return
        missing, changed = values.count("missing"), sum(v in ("changed", "new") for v in values)
        lacking = sum(v.startswith("needs") for v in values)
        if not values:
            text = "Drop files or folders here. A folder becomes a section."
        elif missing:
            text = f"{missing} {'file is' if missing == 1 else 'files are'} not where {'it was' if missing == 1 else 'they were'}. Select it and press Locate, or remove it."
        elif lacking:
            text = f"{lacking} {'file needs' if lacking == 1 else 'files need'} a program that isn't installed. See Settings → Engines."
        elif not made:
            text = f"{len(values)} {'file' if len(values) == 1 else 'files'}, ready to become one PDF."
        elif "" in values:
            text = ""
        elif changed:
            text = f"{changed} {'file' if changed == 1 else 'files'} changed since the last PDF."
        else:
            text = "The PDF needs updating: you changed the binder." if engine.outdated(b, values) else f"Up to date: {Path(b.output).name}"
        self._put(text)

    _sticky = False

    def _put(self, text: str, name: str = "secondary") -> None:
        if self.notice.objectName() != name:
            self.notice.setObjectName(name)
            self.notice.style().unpolish(self.notice)
            self.notice.style().polish(self.notice)
        self.notice.setText(text)

    def _say(self, text: str, name: str = "secondary") -> None:
        self._sticky = bool(text)
        if text:
            self._put(text, name)
        elif self.notice.objectName() != "secondary":
            self._put("")

    def _make_or_cancel(self) -> None:
        if self._makes is not None and self._makes is self.binder:
            self.making.cancel()
            self.make_button.setEnabled(False)
            return
        b = self.binder
        self.make(Path(b.output)) if b.made and Path(b.output).parent.is_dir() else self._save_as()

    def _save_as(self) -> None:
        b = self.binder
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", b.title)
        name = " ".join(name.split())[:120].strip(" .") or "Binder"
        first = Path(b.output).parent if b.output else next((Path(i.path).parent for i in b.items), Path())
        folder = first if first.is_dir() and b.folder not in (first, *first.parents) else downloads()
        chosen, _ = QFileDialog.getSaveFileName(self, "Save the PDF", str(folder / f"{name}.pdf"), "PDF (*.pdf)")
        if chosen:
            path = Path(chosen)
            self.make(path if path.suffix.lower() == ".pdf" else path.with_name(f"{path.name}.pdf"))

    def _make_without(self) -> None:
        if self._troubled is not None and self._troubled[0] is self.binder:
            self.make(self._troubled[1], frozenset(self._reasons))

    def make(self, target: Path, skip: frozenset[int] = frozenset()) -> None:
        b = self.binder
        if self.making is not None or b is None:
            return
        self._save()
        self.main_window.resident.auto_binder.cancel(b.id)
        self._troubled = None
        self._reasons = {}
        self._say("")
        self._series += 1
        series = self._series
        twin = copy.deepcopy(b)
        self._makes, self.making = b, engine.Making(twin, copy.deepcopy(self.config), lambda f, text: self._advance.emit(series, f, text))
        self._pairs = [(mine, theirs) for mine, theirs in zip(b.items, twin.items) if id(mine) not in skip]
        self._skipped = [Path(i.path).name for i in b.items if id(i) in skip]
        kept = {id(theirs) for _mine, theirs in self._pairs}
        for group in twin.groups:
            group.items = [i for i in group.items if id(i) in kept]
        self._target = target
        self.bar.setValue(0)
        self._put("Reading the files")
        self._refresh_state()
        making = self.making

        def work() -> None:
            try:
                result: object = making.run_it(target)
            except Exception as e:
                result = e if isinstance(e, (Cancelled, engine.Troubles)) else explain(e, target if target.exists() else Path(target.name)) \
                    if not isinstance(e, engine.ConversionError) else str(e)
            self._ended.emit(series, result)

        threading.Thread(target=work, daemon=True, name="binder-make").start()

    def _on_progress(self, series: int, fraction: float, text: str) -> None:
        if series == self._series and self.making is not None:
            self.bar.setValue(round(fraction * 1000))
            if self._makes is self.binder:
                self._put(text)

    def _on_made(self, series: int, result: object) -> None:
        if series != self._series or self.making is None:
            return
        b, twin, pairs = self._makes, self.making.binder, self._pairs
        self._makes = self.making = None
        here = b is self.binder
        if isinstance(result, Path):
            b.made, b.output = twin.made, twin.output
            for mine, theirs in pairs:
                mine.stamp = theirs.stamp
                self.states[id(mine)] = "same"
            if b in self.binders:
                self._write(b)
            self.main_window.resident.auto_binder.apply()
            if here:
                self._refresh_options()
            source = Path(b.items[0].path) if b.items else result
            self.config.add_history(source, result, "binder", "pdf", True, save=False)
            self.main_window.save_config()
            self.main_window.refresh_history()
            if here:
                missing = f" Without {', '.join(self._skipped[:3])}{f' and {len(self._skipped) - 3} more' if len(self._skipped) > 3 else ''}." if self._skipped else ""
                self._say(f"Done: {result.name}, {result.stat().st_size / 1e6:.1f} MB.{missing}", "good")
        elif here and isinstance(result, engine.Troubles):
            by_id = {id(theirs): mine for mine, theirs in pairs}
            self._reasons = {id(by_id[id(item)]): reason for item, reason in result.which}
            self._troubled = (b, self._target)
            lines = [reason for _item, reason in result.which]
            more = f"\nAnd {len(lines) - 4} more." if len(lines) > 4 else ""
            self._say("The PDF wasn't made, so that nothing is missing from it without you knowing:\n" + "\n".join(lines[:4]) + more, "error")
        elif here:
            self._say("Canceled." if isinstance(result, Cancelled) else str(result), "secondary" if isinstance(result, Cancelled) else "error")
        self._refresh_state()
        self.check()

    def made_by_itself(self, done: Binder, changed: list[str]) -> bool:
        mine = next((b for b in self.binders if b.id == done.id), None)
        if mine is None or self._makes is mine:
            return mine is not None
        engine.take_in(mine, done)
        self._write(mine)
        if mine is self.binder:
            self._say("")
            self.check()
            self._refresh_state()
        return True

    def stop_it(self) -> bool:
        self._save()
        return self.making is None

    def _open(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.binder.output))

    def _review(self) -> None:
        self.main_window.resident.open_editor("review", [Path(self.binder.output)])

    def _show(self) -> None:
        from .convert_page import show_in_folder

        show_in_folder(Path(self.binder.output))

    def _wheel(self) -> None:
        self.main_window.resident.open_wheel([Path(self.binder.output)])
