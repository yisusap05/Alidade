from __future__ import annotations

import copy
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QFileInfo, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QAbstractItemView, QButtonGroup, QFileIconProvider, QHBoxLayout, QListWidgetItem, QVBoxLayout, QWidget

from .. import fits, pickers
from ..config import Config
from ..kinds import Format, format_of
from ..pickers import Picker
from ..processes import Cancelled, explain
from .card import SHADOW, Card
from .controls import Button, Choice, Field, List, Menu, Progress
from .widgets import Flow, choose_files, label

_WIDTH = 320
_PATH = Qt.ItemDataRole.UserRole
_RARE = {Format.JSON, Format.YAML, Format.TOML, Format.XML, Format.HTML, Format.MD}


class _Files(List):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("choosable")
        self.setAccessibleName("Recent files")
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setIconSize(QSize(24, 24))
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet("QListWidget::item { padding: 5px 8px; }")
        self.setFixedHeight(232)


class FitsCard(Card):
    recorded = Signal(object, object)
    config_changed = Signal()
    _files_ready = Signal(object)
    _read = Signal(object)
    _step = Signal(float)
    _ended = Signal(object)
    stacks = False

    def __init__(self, picker: Picker, config: Config) -> None:
        super().__init__("Alidade fits here", "Fits here", config)
        self.picker, self.config = picker, config
        self.setFixedWidth(_WIDTH + 2 * SHADOW)
        self.setAcceptDrops(True)
        self.takes = picker.takes
        self.want: Format | None = None
        self.limit = 0
        self.files: list[Path] | None = None
        self.fitting: fits.Fitting | None = None
        self._moved_by_hand: QPoint | None = None
        self._grip: QPoint | None = None
        self._gone_for_now = False
        self._by_hand = False
        self.inside.setContentsMargins(20, 12, 16, 18)
        self.said = label()
        self.said.setTextFormat(Qt.TextFormat.PlainText)
        self.inside.addWidget(self.said)
        self.inside.addSpacing(12)
        self.bar = Progress()
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 1000)
        self.bar.hide()
        self.inside.addWidget(self.bar)
        self.more = self._build_more()
        self.more.hide()
        self.inside.addWidget(self.more)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.main_button = Button("Pick a file")
        self.main_button.setObjectName("primary")
        self.main_button.clicked.connect(self._main)
        row.addWidget(self.main_button)
        row.addStretch(1)
        self.menu_button = Button("Not here")
        self.menu_button.setObjectName("danger")
        self.menu_button.clicked.connect(self._where_not)
        row.addWidget(self.menu_button)
        self.inside.addLayout(row)
        self._files_ready.connect(self._on_files)
        self._read.connect(self._on_read)
        self._step.connect(lambda f: self.bar.setValue(round(f * 1000)))
        self._ended.connect(self._on_ended)
        self._say_what()
        self._where: tuple[int, ...] = ()
        self._follow = QTimer(self, interval=150)
        self._follow.timeout.connect(self._keep_up)

    def _build_more(self) -> QWidget:
        more = QWidget()
        box = QVBoxLayout(more)
        box.setContentsMargins(0, 0, 0, 14)
        box.setSpacing(10)
        self.chips = QWidget()
        self._flow = Flow(self.chips, 6)
        self.group = QButtonGroup(self)
        self.group.buttonClicked.connect(self._choose_format)
        box.addWidget(self.chips)
        line = QHBoxLayout()
        line.addWidget(label("Largest size", "", False), 1)
        self.size_list = Choice()
        self.size_list.setAccessibleName("Largest size")
        for size in fits.SIZES:
            self.size_list.addItem(f"{size} MB" if size else "No limit", size)
        self.size_list.currentIndexChanged.connect(self._choose_size)
        line.addWidget(self.size_list)
        box.addLayout(line)
        self.search = Field()
        self.search.setPlaceholderText("Find one of your latest files")
        self.search.textChanged.connect(lambda _t: self._fill())
        self.search.returnPressed.connect(lambda: self.listing.count() and self.listing.item(0).data(_PATH) and self.go([self.listing.item(0).data(_PATH)]))
        box.addWidget(self.search)
        self.listing = _Files()
        self.listing.itemClicked.connect(lambda row: row.data(_PATH) and self.go([row.data(_PATH)]))
        box.addWidget(self.listing)
        return more

    @property
    def options(self) -> list[Format]:
        return fits.formats(self.takes)[:7] if self.takes else list(fits.USUAL)

    def _say_what(self) -> None:
        if self.takes:
            names = [fits.name(f) for f in self.options]
            text = f"This window takes {', '.join(names[:4])}{' and more' if len(names) > 4 else ''}. Drop any file here, or pick one, and it goes in as that."
        else:
            text = "Is your file the wrong kind, or too big? Drop it here, or pick it, and it goes in as you need it."
        self._say(text)

    def _say(self, text: str, name: str = "secondary") -> None:
        if self.said.objectName() != name:
            self.said.setObjectName(name)
            self.said.style().unpolish(self.said)
            self.said.style().polish(self.said)
        self.said.setText(text)

    def _paint_chips(self) -> None:
        for button in self.group.buttons():
            self.group.removeButton(button)
            self._flow.removeWidget(button)
            button.deleteLater()
        options = self.options
        if self.takes:
            if self.want not in options:
                self.want = None
        elif self.want not in options:
            last = self.config.fits_last.get(self.picker.program, "")
            self.want = next((f for f in options if f.value == last), Format.PDF)
        for fmt in ([None] if self.takes and len(options) > 1 else []) + options:
            chip = Button("Best" if fmt is None else fits.name(fmt))
            chip.setObjectName("chip")
            chip.setCheckable(True)
            chip.setStyleSheet("padding: 6px 11px; font-size: 13px;")
            chip.setToolTip("The one that suits each file" if fmt is None else "")
            chip.setChecked(fmt == self.want or fmt is not None and len(options) == 1)
            chip.setProperty("format", fmt.value if fmt else "")
            self.group.addButton(chip)
            self._flow.addWidget(chip)
            chip.show()
        self.chips.setFixedHeight(self._flow.heightForWidth(_WIDTH - 38))

    def _choose_format(self, chip) -> None:
        self._by_hand = True
        value = chip.property("format")
        self.want = Format(value) if value else None
        if not self.takes and value:
            self.config.fits_last[self.picker.program] = value
            self.config_changed.emit()
        self._fill()

    def _choose_size(self) -> None:
        self.limit = self.size_list.currentData()
        self._fill()

    def open_up(self) -> None:
        if self.more.isVisible():
            return
        self._paint_chips()
        self.more.show()
        self.main_button.setText("Another file…")
        self._say("What should it go in as?" if not self.takes else "Click the file you want. The original stays as it is.")
        self._fill()
        self._resize()
        folder = self.picker.folder

        def look() -> None:
            try:
                found = fits.recent(folder)
            except Exception:
                found = []
            self._send(self._files_ready, found)

        threading.Thread(target=look, daemon=True, name="recent").start()
        if self.picker.replaced and not self.takes:
            self._read_strip()

    def _send(self, signal, value: object) -> None:
        try:
            signal.emit(value)
        except RuntimeError:
            pass

    def _on_files(self, files: list[Path]) -> None:
        self.files = files
        self._fill()

    def _fill(self) -> None:
        if not self.more.isVisibleTo(self):
            return
        self.listing.clear()
        if self.files is None:
            self._row("Looking at your latest files…")
            return
        words = self.search.text().casefold().split()
        icons = QFileIconProvider()
        for path in self.files:
            if not words and format_of(path) in _RARE or not fits.can(path, self.takes, self.want) or not all(w in path.name.casefold() for w in words):
                continue
            target = fits.target_of(path, self.takes, self.want)
            row = QListWidgetItem(icons.icon(QFileInfo(str(path))), path.name)
            row.setData(_PATH, path)
            row.setToolTip(f"{path}\n{'Goes in as ' + fits.name(target) if target else 'Goes in as it is'}")
            self.listing.addItem(row)
            if self.listing.count() >= 40:
                break
        if not self.listing.count():
            self._row("None of your latest files. Drop it here, or press Another file…")

    def _row(self, text: str) -> None:
        row = QListWidgetItem(text)
        row.setFlags(Qt.ItemFlag.NoItemFlags)
        self.listing.addItem(row)

    def _read_strip(self) -> None:
        left, top, right, bottom = self.picker.strip
        screen = _screen_at((left + right) // 2, (top + bottom) // 2)
        ratio, start = screen.devicePixelRatio(), screen.geometry().topLeft()
        picture = screen.grabWindow(0, round((left - start.x()) / ratio), round((top - start.y()) / ratio), round((right - left) / ratio), round((bottom - top) / ratio)).toImage()
        if picture.isNull() or self.picker.is_covered:
            return
        picture = picture.scaledToWidth(picture.width() * 3, Qt.TransformationMode.SmoothTransformation)

        def read() -> None:
            from ..tools.text import recognize

            text = ""
            try:
                with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
                    path = Path(folder) / "strip.png"
                    picture.save(str(path))
                    text = " ".join(word[0] for page in recognize(path) for line in page for word in line)
            except Exception:
                pass
            self._send(self._read, text)

        threading.Thread(target=read, daemon=True, name="strip").start()

    def _on_read(self, text: str) -> None:
        takes = pickers.extensions(text) if "*" in text else pickers.named(text)
        if fits.formats(takes) and self.fitting is None:
            self.takes = takes
            if not self._by_hand:
                self.want = None
            self._say("Click the file you want. The original stays as it is.")
            self._paint_chips()
            self._fill()
            self._resize()

    def _main(self) -> None:
        if self.fitting is not None:
            self.main_button.setEnabled(False)
            self.fitting.cancel()
        elif not self.more.isVisible():
            self.open_up()
        elif chosen := choose_files(self, "Choose the file to put in"):
            self.go([Path(p) for p in chosen])

    def go(self, paths: list[Path]) -> None:
        if self.fitting is not None or not paths:
            return
        if not self.takes and self.want is None:
            last = self.config.fits_last.get(self.picker.program, "")
            self.want = next((f for f in fits.USUAL if f.value == last), Format.PDF)
        fitting = self.fitting = fits.Fitting(paths, self.takes, self.want, self.limit, copy.deepcopy(self.config), lambda f: self._send(self._step, f))
        self._say(f"Getting {paths[0].name if len(paths) == 1 else f'{len(paths)} files'} ready…")
        self.more.hide()
        self.bar.setValue(0)
        self.bar.show()
        self.main_button.setText("Cancel")
        self.menu_button.hide()
        self._resize()

        def work() -> None:
            try:
                result: object = fitting.run_it()
            except Cancelled as e:
                result = e
            except Exception as e:
                result = explain(e, paths[0])
            self._send(self._ended, result)

        threading.Thread(target=work, daemon=True, name="fits").start()

    def _on_ended(self, result: object) -> None:
        done, self.fitting = self.fitting.done, None
        self.bar.hide()
        self.main_button.setEnabled(True)
        for action, outcome in done:
            self.recorded.emit(action, outcome)
        if isinstance(result, list):
            names = result[0].name if len(result) == 1 else f"{len(result)} files"
            if pickers.put(self.picker, result):
                self._say(f"{names} {'is' if len(result) == 1 else 'are'} in place. Now press Open.", "good")
                pickers.to_front(self.picker)
            else:
                QGuiApplication.clipboard().setText(pickers.written(result))
                self._say(f"{names} {'is' if len(result) == 1 else 'are'} ready, but this window can't be written in. Paste it where the file name goes (Ctrl+V).")
        else:
            self._say("Canceled." if isinstance(result, Cancelled) else str(result), "secondary" if isinstance(result, Cancelled) else "error")
        self.main_button.setText("Pick another")
        self._resize()

    def _where_not(self) -> None:
        menu = Menu(self)
        program = self.picker.program.removesuffix(".exe")
        if program:
            menu.addAction(f"Not in {program}", lambda: self._quiet(self.picker.program))
        menu.addAction("Not in any program", lambda: self._quiet(""))
        menu.exec(self.menu_button.mapToGlobal(QPoint(0, self.menu_button.height() + 4)))

    def _quiet(self, program: str) -> None:
        if program:
            self.config.fits_quiet = list(dict.fromkeys([*self.config.fits_quiet, program]))
        else:
            self.config.fits_enabled = False
        self.config_changed.emit()
        self.close()

    def dragEnterEvent(self, event) -> None:
        if self.fitting is None and any(u.isLocalFile() for u in event.mimeData().urls()):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            self._before = (self.said.text(), self.said.objectName())
            self._say("Let go here")

    def dragLeaveEvent(self, _event) -> None:
        self._say(*self._before)

    def dropEvent(self, event) -> None:
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        paths = [p for u in event.mimeData().urls() if u.isLocalFile() and (p := Path(u.toLocalFile())).is_file()]
        self.dragLeaveEvent(None)
        self.go(paths)

    def appear(self) -> None:
        self.adjustSize()
        self._where = self.picker.place
        self.move(spot(self._where, self.width(), self.height()))
        self._come_in()
        self._follow.start()

    def _resize(self) -> None:
        self.layout().activate()
        self.adjustSize()
        if self._moved_by_hand is None:
            self.move(spot(self.picker.place, self.width(), self.height()))

    def _keep_up(self) -> None:
        if not self.picker.is_there:
            self._follow.stop()
            if self.fitting is not None:
                self.fitting.cancel()
            self.close()
            return
        away = self.picker.is_minimized or self.picker.is_covered and not self.isActiveWindow() and not self.underMouse()
        if away != self._gone_for_now:
            self._gone_for_now = away
            self.setVisible(not away)
        now = self.picker.place
        if now != self._where and not away:
            self._where, self._moved_by_hand = now, None
            self.move(spot(now, self.width(), self.height()))

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._grip = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event) -> None:
        if self._grip is not None:
            self._moved_by_hand = event.globalPosition().toPoint() - self._grip
            self.move(self._moved_by_hand)

    def mouseReleaseEvent(self, _event) -> None:
        self._grip = None


def _screen_at(x: int, y: int):
    for screen in QGuiApplication.screens():
        area, ratio = screen.geometry(), screen.devicePixelRatio()
        if QRect(area.topLeft(), QSize(round(area.width() * ratio), round(area.height() * ratio))).contains(x, y):
            return screen
    return QGuiApplication.primaryScreen()


def spot(window: tuple[int, int, int, int], width: int, height: int) -> QPoint:
    screen = _screen_at((window[0] + window[2]) // 2, (window[1] + window[3]) // 2)
    ratio, start, area = screen.devicePixelRatio(), screen.geometry().topLeft(), screen.availableGeometry()
    left, top, right, _bottom = (round((v - (start.x() if n % 2 == 0 else start.y())) / ratio) + (start.x() if n % 2 == 0 else start.y()) for n, v in enumerate(window))
    wide, tall = width - 2 * SHADOW, height - 2 * SHADOW
    y = min(max(top, area.top() + 8), area.bottom() - tall - 8)
    if right + 10 + wide <= area.right():
        x = right + 10
    elif left - 10 - wide >= area.left():
        x = left - 10 - wide
    else:
        x, y = min(right, area.right()) - wide - 24, min(max(top + 56, area.top() + 8), area.bottom() - tall - 8)
    return QPoint(x - SHADOW, y - SHADOW)
