from __future__ import annotations

import threading
from contextlib import nullcontext
from pathlib import Path

from PySide6.QtCore import QEvent, QFileInfo, QMimeData, QPoint, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QCursor, QDesktopServices, QDrag, QGuiApplication, QIcon, QImageReader, QKeySequence, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QFileIconProvider, QHBoxLayout, QListWidgetItem, QStackedLayout, QWidget

from .. import shelf as store
from .. import web
from ..config import Config
from ..kinds import IMAGE_FORMATS, format_of
from . import motion
from .controls import Button, List, Menu
from .card import SHADOW, Card
from .widgets import label

_WIDTH = 236
_PATH = Qt.ItemDataRole.UserRole


class _Pile(List):
    removed = Signal()
    pasted = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("choosable")
        self.setAccessibleName("Files on the shelf")
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setIconSize(QSize(34, 34))
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setDragEnabled(True)
        self.setAcceptDrops(False)

    def chosen(self) -> list[Path]:
        return [row.data(_PATH) for n in range(self.count()) if (row := self.item(n)).isSelected()]

    def startDrag(self, _actions) -> None:
        drag_out(self, self.chosen())

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Delete:
            self.removed.emit()
        elif event.matches(QKeySequence.StandardKey.Paste):
            self.pasted.emit()
        elif event.matches(QKeySequence.StandardKey.Copy):
            QGuiApplication.clipboard().setMimeData(mime(self.chosen()))
        else:
            super().keyPressEvent(event)


def mime(paths: list[Path]) -> QMimeData:
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    return data


def drag_out(source: QWidget, paths: list[Path]) -> None:
    if paths := [p for p in paths if p.exists()]:
        drag = QDrag(source)
        drag.setMimeData(mime(paths))
        drag.setPixmap(picture(paths[0], 48).pixmap(48, 48))
        drag.exec(Qt.DropAction.CopyAction)


def picture(path: Path, side: int) -> QIcon:
    if path.is_file() and format_of(path) in IMAGE_FORMATS:
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        size = reader.size()
        if size.isValid() and size.width() * size.height() < 80_000_000:
            reader.setScaledSize(size.scaled(side * 2, side * 2, Qt.AspectRatioMode.KeepAspectRatio))
            image = reader.read()
            if not image.isNull():
                return QIcon(QPixmap.fromImage(image))
    return QFileIconProvider().icon(QFileInfo(str(path)))


class Shelf(Card):
    open_wheel = Signal(object)
    open_binder = Signal(object)
    count_changes = Signal(int)
    _brought = Signal(object, str)
    leaving = False
    stacks = False

    def __init__(self, config: Config) -> None:
        super().__init__("Alidade shelf", "Shelf", config)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setFixedWidth(_WIDTH + 2 * SHADOW)
        self.setAcceptDrops(True)
        said = store.load()
        self.paths: list[Path] = said["paths"]
        self.at: list[int] | None = said["at"]
        self._remotes: list[web.Remote] = []
        self._bringing = 0
        self._stop = threading.Event()
        self._grip: QPoint | None = None
        self.inside.setContentsMargins(14, 10, 10, 14)

        holder = QWidget()
        holder.setFixedHeight(230)
        self.layers = QStackedLayout(holder)
        self.empty = label("Drop files here from any folder or website.\n\nThen do something with all of them at once.")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setContentsMargins(12, 0, 12, 0)
        self.layers.addWidget(self.empty)
        self.pile = _Pile()
        self.pile.removed.connect(lambda: self.take_out(self.pile.chosen()))
        self.pile.pasted.connect(self.paste)
        self.pile.itemDoubleClicked.connect(lambda row: QDesktopServices.openUrl(QUrl.fromLocalFile(str(row.data(_PATH)))))
        self.pile.itemSelectionChanged.connect(self._refresh)
        self.pile.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.pile.customContextMenuRequested.connect(self._menu)
        self.layers.addWidget(self.pile)
        self.inside.addWidget(holder)
        self.state = label("", wrap=True)
        self.inside.addWidget(self.state)
        self.inside.addSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.buttons: dict[str, Button] = {}
        for text, help_text, name, do_it in (("Wheel", "Everything that can be done with them", "primary", lambda: self._use(self.open_wheel)),
                                             ("Binder", "Put them in a project that comes out as one PDF", "", lambda: self._use(self.open_binder)),
                                             ("Clear", "Empty the shelf. Your files aren't deleted", "danger", self.clear)):
            button = Button(text)
            button.setObjectName(name)
            button.setToolTip(help_text)
            button.setStyleSheet("padding: 7px 10px;")
            button.clicked.connect(lambda _=False, h=do_it: h())
            self.buttons[text] = button
            row.addWidget(button)
        self.inside.addLayout(row)
        self._brought.connect(self._on_brought)
        self._paint()

    def add(self, paths: list[Path]) -> int:
        from ..actions import _is_temporary

        before, here = len(self.paths), set(self.paths)
        for path in paths:
            if path in here or not path.exists() or len(self.paths) >= store.MAXIMUM:
                continue
            here.add(path)
            if path.is_file() and _is_temporary(path) and not store.is_ours(path):
                try:
                    path = store.keep(path)
                except OSError:
                    pass
            self.paths.append(path)
        self._paint()
        self._remember()
        return len(self.paths) - before

    def take_out(self, paths: list[Path]) -> None:
        for path in paths:
            self.paths.remove(path)
            store.let_go(path)
        self._paint()
        self._remember()

    def clear(self) -> None:
        self._stop.set()
        self._stop = threading.Event()
        self.take_out(list(self.paths))

    def existing(self) -> list[Path]:
        gone = [p for p in self.paths if not p.exists()]
        if gone:
            self.take_out(gone)
        return list(self.paths)

    def _use(self, signal) -> None:
        self.existing()
        if paths := self.pile.chosen() or list(self.paths):
            signal.emit(paths)

    def paste(self) -> None:
        self._receive(QGuiApplication.clipboard().mimeData())

    def _paint(self) -> None:
        chosen = set(self.pile.chosen())
        self.pile.blockSignals(True)
        self.pile.clear()
        for path in self.paths:
            row = QListWidgetItem(picture(path, 34), path.name)
            row.setData(_PATH, path)
            row.setToolTip(str(path) if not store.is_ours(path) else path.name)
            self.pile.addItem(row)
            row.setSelected(path in chosen)
        self.pile.blockSignals(False)
        with motion.swap(self.empty.parentWidget()) if self.layers.currentIndex() != bool(self.paths) else nullcontext():
            self.layers.setCurrentIndex(bool(self.paths))
        self._refresh()
        self.count_changes.emit(len(self.paths))

    def _refresh(self) -> None:
        total, chosen = len(self.paths), len(self.pile.chosen())
        if self._bringing:
            text = "Fetching from the website…"
        elif chosen and chosen < total:
            text = f"{chosen} of {total} chosen"
        else:
            text = f"{total} file{'' if total == 1 else 's'}. Drag them anywhere." if total else ""
        self.state.setText(text)
        for button in self.buttons.values():
            button.setEnabled(bool(total))

    def _menu(self, point: QPoint) -> None:
        paths = self.pile.chosen()
        if not paths:
            return
        from .convert_page import show_in_folder

        menu = Menu(self)
        if len(paths) == 1:
            menu.addAction("Open", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(paths[0]))))
            menu.addAction("Show in folder", lambda: show_in_folder(paths[0]))
        menu.addAction("Take off the shelf", lambda: self.take_out(paths))
        menu.exec(self.pile.viewport().mapToGlobal(point))

    def _receive(self, data: QMimeData) -> bool:
        if paths := [Path(u.toLocalFile()) for u in data.urls() if u.isLocalFile()]:
            self.add(paths)
            return True
        remotes = web.detect(data)
        if remotes:
            web.read_contents(data, remotes)
            self._bring(remotes)
        return bool(remotes)

    def _bring(self, remotes: list[web.Remote]) -> None:
        self._bringing += 1
        self._refresh()
        stop = self._stop

        def fetch() -> None:
            paths, error = [], ""
            for remote in remotes:
                try:
                    paths.append(web.bring(remote, store.new_folder(), stop, lambda _f: None))
                except Exception as e:
                    error = str(e) or type(e).__name__
            if stop.is_set():
                for path in paths:
                    store.let_go(path)
                paths, error = [], ""
            self._brought.emit(paths, error)

        threading.Thread(target=fetch, daemon=True, name="shelf-fetch").start()

    def _on_brought(self, paths: list[Path], error: str) -> None:
        self._bringing -= 1
        self.add(paths)
        if error:
            self.state.setText(error)

    def dragEnterEvent(self, event) -> None:
        data = event.mimeData()
        if event.source() is not self.pile and (any(u.isLocalFile() for u in data.urls()) or web.detect(data)):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            self.empty.setText("Let go here")

    def dragMoveEvent(self, event) -> None:
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def dragLeaveEvent(self, _event) -> None:
        self.empty.setText("Drop files here from any folder or website.\n\nThen do something with all of them at once.")

    def dropEvent(self, event) -> None:
        self.dragLeaveEvent(None)
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self._receive(event.mimeData())

    def appear(self) -> None:
        self.adjustSize()
        spot = QPoint(*self.at) if self.at else None
        screen = spot and QGuiApplication.screenAt(spot + QPoint(self.width() // 2, 40)) or QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        if spot is None:
            spot = QPoint(area.right() - self.width() + SHADOW - 12, area.center().y() - self.height() // 2)
        x = min(max(spot.x(), area.left() - SHADOW), area.right() - self.width() + SHADOW)
        y = min(max(spot.y(), area.top() - SHADOW), area.bottom() - self.height() + SHADOW)
        self.move(x, y)
        self._come_in()
        self.raise_()
        self._remember()

    def _remember(self) -> None:
        store.save(self.paths, self.isVisible(), self.at)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._grip = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event) -> None:
        if self._grip is not None:
            self.move(event.globalPosition().toPoint() - self._grip)

    def mouseReleaseEvent(self, _event) -> None:
        if self._grip is not None:
            self._grip = None
            self.at = [self.x(), self.y()]
            self._remember()

    def closeEvent(self, event) -> None:
        super().closeEvent(event)
        if self.leaving:
            return
        store.save(self.paths, False, self.at)
        self.count_changes.emit(len(self.paths))

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and not self.isActiveWindow() and hasattr(self, "pile"):
            self.pile.clearSelection()
