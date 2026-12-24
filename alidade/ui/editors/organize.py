from __future__ import annotations

import queue
import threading
from collections import OrderedDict
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import QCheckBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QSlider, QWidget

from ...tools import pages as engine
from ...processes import ConversionError
from ...kinds import IMAGE_FORMATS, Format, format_of
from ..controls import Button, Scroll
from .. import motion, themes
from .bar import Bar
from .base import Editor, label

_CACHE = 220


@dataclass(frozen=True)
class Sheet:
    path: str | None
    page: int = 0
    turn: int = 0
    cut: bool = False


def works(path: Path) -> bool:
    fmt = format_of(path)
    return fmt == Format.PDF or fmt in IMAGE_FORMATS


class Grid(QWidget):
    moved_ones = Signal(int)
    selection_changes = Signal()
    released_ones = Signal(object, int)
    open_item = Signal(int)
    missing = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.sheets: tuple[Sheet, ...] = ()
        self.selected: set[int] = set()
        self.side = 170
        self.minis: OrderedDict[tuple[str, int], QPixmap] = OrderedDict()
        self.anchor = self.focus = 0
        self._tight: QPointF | None = None
        self._eraser: QRectF | None = None
        self._before: set[int] = set()
        self._target = -1
        self._release_only = -1
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Pages")

    @property
    def step(self) -> tuple[int, int]:
        return self.side + 26, round(self.side * 1.28) + 44

    @property
    def columns(self) -> int:
        return max(1, (self.width() - 20) // self.step[0])

    def box(self, n: int) -> QRectF:
        width, height = self.step
        margin = (self.width() - self.columns * width) / 2
        return QRectF(margin + n % self.columns * width, 10 + n // self.columns * height, width, height)

    def _paper(self, n: int) -> QRectF:
        c = self.box(n)
        return QRectF(c.x() + 13, c.y() + 10, self.side, self.side * 1.28)

    def measure_it(self) -> None:
        rows = -(-len(self.sheets) // self.columns)
        self.setMinimumHeight(rows * self.step[1] + 90)
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.measure_it()

    def at(self, p: QPointF) -> int:
        return next((n for n in range(len(self.sheets)) if self.box(n).adjusted(6, 4, -6, -6).contains(p)), -1)

    def gap(self, p: QPointF) -> int:
        width, height = self.step
        row = max(0, int((p.y() - 10) // height))
        column = round((p.x() - (self.width() - self.columns * width) / 2) / width)
        return min(len(self.sheets), row * self.columns + min(max(column, 0), self.columns))

    def choose(self, which_ones: set[int]) -> None:
        self.selected = {n for n in which_ones if 0 <= n < len(self.sheets)}
        self.selection_changes.emit()
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        p, n = event.position(), self.at(event.position())
        ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        self._tight, self._release_only = p, -1
        if n < 0:
            self._eraser, self._before = QRectF(p, p), set(self.selected) if ctrl else set()
            self.choose(self._before)
            return
        self.focus = n
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.choose((self.selected if ctrl else set()) | set(range(min(self.anchor, n), max(self.anchor, n) + 1)))
            return
        self.anchor = n
        if ctrl:
            self.choose(self.selected ^ {n})
        elif n in self.selected:
            self._release_only = n
        else:
            self.choose({n})

    def mouseMoveEvent(self, event) -> None:
        p = event.position()
        if self._eraser is not None:
            self._eraser = QRectF(self._tight, p).normalized()
            self.choose(self._before | {n for n in range(len(self.sheets)) if self._paper(n).intersects(self._eraser)})
        elif self._tight is not None and self.selected and ((p - self._tight).manhattanLength() > 8 or self._target >= 0):
            self._target = self.gap(p)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self._zoom_in(p)
            self.update()

    def _zoom_in(self, p: QPointF) -> None:
        area_rect = self.parent().parent() if self.parent() else None
        if isinstance(area_rect, Scroll):
            area_rect.ensureVisible(round(p.x()), round(p.y()), 0, 60)

    def mouseReleaseEvent(self, _event) -> None:
        target, self._target = self._target, -1
        only, self._release_only = self._release_only, -1
        self._tight = self._eraser = None
        self.unsetCursor()
        if target >= 0:
            self.moved_ones.emit(target)
        elif only >= 0:
            self.choose({only})
        self.update()

    def mouseDoubleClickEvent(self, event) -> None:
        if (n := self.at(event.position())) >= 0:
            self.open_item.emit(n)

    def keyPressEvent(self, event) -> None:
        jumps = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1, Qt.Key.Key_Up: -self.columns, Qt.Key.Key_Down: self.columns,
                  Qt.Key.Key_Home: -len(self.sheets), Qt.Key.Key_End: len(self.sheets)}
        if event.key() in jumps and self.sheets:
            self.focus = min(max(self.focus + jumps[event.key()], 0), len(self.sheets) - 1)
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.choose(set(range(min(self.anchor, self.focus), max(self.anchor, self.focus) + 1)))
            else:
                self.anchor = self.focus
                self.choose({self.focus})
            self._zoom_in(self.box(self.focus).center())
        elif event.key() == Qt.Key.Key_Space and self.sheets:
            self.open_item.emit(self.focus)
        else:
            super().keyPressEvent(event)

    def dragEnterEvent(self, event) -> None:
        if any(u.isLocalFile() and works(Path(u.toLocalFile())) for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        self._target = self.gap(event.position())
        event.acceptProposedAction()
        self.update()

    def dragLeaveEvent(self, _event) -> None:
        self._target = -1
        self.update()

    def dropEvent(self, event) -> None:
        where, self._target = self.gap(event.position()), -1
        event.acceptProposedAction()
        self.released_ones.emit([Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()], where)
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        letter, soft, accent = (QColor(c) for c in (themes.current().text, themes.current().soft, themes.current().accent))
        file = 1
        several_ones = any(h.cut for h in self.sheets[1:])
        fonts = {h.path for h in self.sheets if h.path}
        visible = QRectF(event.rect()).adjusted(0, -20, 0, 20)
        for n, sheet in enumerate(self.sheets):
            file += bool(n and sheet.cut)
            box = self.box(n)
            if not box.intersects(visible):
                continue
            paper = self._paper(n)
            if n in self.selected:
                p.setPen(QPen(accent, 2))
                p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 40))
                p.drawRoundedRect(box.adjusted(4, 2, -4, -4), 10, 10)
            self._sheet(p, sheet, paper, n in self.selected and self._target >= 0)
            if n and sheet.cut:
                p.setPen(QPen(QColor("#ff9f43"), 2, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(box.x(), box.y() + 6), QPointF(box.x(), box.bottom() - 8))
            p.setPen(letter)
            font = QFont(self.font())
            font.setBold(n in self.selected)
            p.setFont(font)
            footer = QRectF(box.x() + 4, paper.bottom() + 4, box.width() - 8, 18)
            detail = [f"file {file}"] if several_ones else []
            if len(fonts) > 1 and sheet.path:
                detail.append(Path(sheet.path).stem)
            measurements_list = p.fontMetrics()
            remainder = measurements_list.elidedText("  ·  " + "  ·  ".join(detail), Qt.TextElideMode.ElideRight, round(footer.width() - 40)) if detail else ""
            width = measurements_list.horizontalAdvance(f"{n + 1}{remainder}")
            x = footer.center().x() - width / 2
            p.drawText(QRectF(x, footer.y(), width + 4, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, str(n + 1))
            p.setPen(QColor("#ff9f43") if n and sheet.cut else soft)
            p.drawText(QRectF(x + measurements_list.horizontalAdvance(str(n + 1)), footer.y(), width + 4, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, remainder)
        if self._target >= 0:
            end_of_row = self._target and self._target % self.columns == 0 and self._target >= len(self.sheets)
            box = self.box(self._target - 1 if end_of_row else self._target)
            x = box.right() if end_of_row else box.x()
            p.setPen(QPen(accent, 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(x, box.y() + 8), QPointF(x, box.bottom() - 26))
        if self._eraser is not None:
            p.setPen(QPen(accent, 1))
            p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 28))
            p.drawRect(self._eraser)

    def _sheet(self, p: QPainter, sheet: Sheet, paper: QRectF, soft: bool) -> None:
        map_view = None
        if sheet.path:
            key = (sheet.path, sheet.page)
            map_view = self.minis.get(key)
            if map_view is None:
                self.missing.emit(key)
            else:
                self.minis.move_to_end(key)
        w, h = (map_view.width(), map_view.height()) if map_view else (100, 128)
        lying = sheet.turn % 180 == 90
        scale = min(paper.width() / (h if lying else w), paper.height() / (w if lying else h))
        p.save()
        p.setOpacity(0.35 if soft else 1)
        p.translate(paper.center())
        p.rotate(sheet.turn)
        inside = QRectF(-w * scale / 2, -h * scale / 2, w * scale, h * scale)
        p.setPen(QPen(QColor(0, 0, 0, 70), 1))
        p.setBrush(QColor("#ffffff") if map_view or not sheet.path else QColor("#d5d9df"))
        p.drawRect(inside)
        if map_view:
            p.drawPixmap(inside, map_view, QRectF(map_view.rect()))
        p.restore()


class Magnifier(QWidget):
    def __init__(self, parent_item: QWidget) -> None:
        super().__init__(parent_item)
        self.map_view: QPixmap | None = None
        self.turn = 0
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.hide()

    def show_it(self, map_view: QPixmap | None, turn: int) -> None:
        self.map_view, self.turn = map_view, turn
        self.setGeometry(self.parentWidget().rect())
        with motion.swap(self.parentWidget(), (0, 12)):
            self.show()
            self.raise_()
        self.setFocus()
        self.update()

    def _put_away(self) -> None:
        with motion.swap(self.parentWidget(), ms=motion.QUICK):
            self.hide()

    def mousePressEvent(self, _event) -> None:
        self._put_away()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Escape, Qt.Key.Key_Space, Qt.Key.Key_Return):
            self._put_away()

    def hideEvent(self, event) -> None:
        (getattr(self.parentWidget(), "grid", None) or self.parentWidget()).setFocus()
        super().hideEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor(10, 12, 15, 225))
        if self.map_view is None:
            p.setPen(QColor("#e8eaed"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Opening…")
            return
        w, h = self.map_view.width(), self.map_view.height()
        lying = self.turn % 180 == 90
        e = min((self.width() - 60) / (h if lying else w), (self.height() - 40) / (w if lying else h))
        p.translate(self.rect().center())
        p.rotate(self.turn)
        p.drawPixmap(QRectF(-w * e / 2, -h * e / 2, w * e, h * e), self.map_view, QRectF(self.map_view.rect()))


class Organize(Editor):
    title = "Organize pages"
    save_text = "Save"

    _drawn = Signal(str, int, int, object)

    def build(self) -> None:
        self._back: list[tuple[Sheet, ...]] = []
        self._forward: list[tuple[Sheet, ...]] = []
        self._queue: queue.LifoQueue = queue.LifoQueue()
        self._requested_ones: set[tuple[str, int, int]] = set()
        self._large: tuple[str, int] | None = None
        self.grid = Grid()
        self.area_rect = Scroll()
        self.area_rect.setWidgetResizable(True)
        self.area_rect.setWidget(self.grid)
        self.center.addWidget(self.area_rect, 1)
        self.magnifier = Magnifier(self)
        self.bar = Bar(self.area_rect)
        for icon, name, do_it, key_name in (
            ("\ue7ad", "Rotate left", lambda: self.rotate(270), "Shift+R"), ("\ue7ad", "Rotate right", lambda: self.rotate(90), "R"),
            ("\ue8c8", "Duplicate", self.duplicate, "Ctrl+D"), ("\ue7c3", "Blank page after", self.is_blank, "B"),
            ("\ue8c6", "Start a new PDF here", self.cut_at, "X"), ("\ue72d", "Save only these pages", self.extract, "Ctrl+E"),
            ("\ue74d", "Delete", self.delete_item, "Delete"),
        ):
            button = self.bar.button(icon, name, do_it, key_name)
            if name == "Rotate left":
                self.bar.mirror(button)
            QShortcut(QKeySequence(key_name), self.grid, do_it, context=Qt.ShortcutContext.WidgetShortcut)
        self.bar.hide()

        self.panel.addWidget(label("Drag pages to reorder them. Drop PDFs or photos anywhere to add them. Double-click to see a page."))
        self.panel.addWidget(label("Select pages", "sectionTitle"))
        self.span = QLineEdit()
        self.span.setPlaceholderText("1-3, 8, odd, even")
        self.span.setAccessibleName("Pages to select")
        self.span.textEdited.connect(self._span)
        self.span.returnPressed.connect(self.grid.setFocus)
        self.panel.addWidget(self.span)
        self.panel.addSpacing(4)
        for text, do_it in (("Add PDFs or photos…", self._search), ("Remove blank pages", self.remove_blanks), ("Reverse the order", self.invert)):
            button = Button(text)
            button.clicked.connect(lambda _=False, h=do_it: h())
            self.panel.addWidget(button)
        row = QHBoxLayout()
        self.undo, self.redo = Button("Undo"), Button("Redo")
        self.undo.clicked.connect(lambda: self._go_back(self._back, self._forward))
        self.redo.clicked.connect(lambda: self._go_back(self._forward, self._back))
        for button in (self.undo, self.redo):
            row.addWidget(button)
        self.panel.addLayout(row)
        self.enumerate_items = QCheckBox("Number the pages (1 / 12)")
        self.panel.addSpacing(4)
        self.panel.addWidget(self.enumerate_items)
        self.panel.addSpacing(8)
        self.panel.addWidget(QLabel("Page size on screen"))
        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(90, 380)
        self.zoom.setValue(self.grid.side)
        self.zoom.setAccessibleName("Page size on screen")
        self.zoom.valueChanged.connect(self._zoom)
        self.panel.addWidget(self.zoom)
        self.panel.addStretch(1)

        QShortcut(QKeySequence.StandardKey.Undo, self, self.undo.click)
        QShortcut(QKeySequence.StandardKey.Redo, self, self.redo.click)
        QShortcut(QKeySequence.StandardKey.SelectAll, self.grid, lambda: self.grid.choose(set(range(len(self.grid.sheets)))),
                  context=Qt.ShortcutContext.WidgetShortcut)
        self.grid.moved_ones.connect(self._move_it)
        self.grid.selection_changes.connect(self._selected)
        self.grid.released_ones.connect(self.append_item)
        self.grid.open_item.connect(self._upscale)
        self.grid.missing.connect(lambda c: self._ask(*c, 420))
        self._drawn.connect(self._mini)
        threading.Thread(target=self._drawer_tool, daemon=True).start()
        self._refresh()
        QTimer.singleShot(0, lambda: self.append_item(self.paths, 0, start=True))

    def _ask(self, path: str, page: int, side: int) -> None:
        if (path, page, side) not in self._requested_ones:
            self._requested_ones.add((path, page, side))
            self._queue.put((path, page, side))

    def _drawer_tool(self) -> None:
        import pymupdf

        open_files: dict[str, object] = {}
        while (requested := self._queue.get()) is not None and not self._is_closed:
            path, page, side = requested
            image = None
            try:
                if path not in open_files:
                    open_files[path] = engine.open_font(Path(path))
                sheet = open_files[path][page]
                zoom = side / max(sheet.rect.width, sheet.rect.height, 1)
                map_view = sheet.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
                image = QImage(map_view.samples, map_view.w, map_view.h, map_view.stride, QImage.Format.Format_RGB888).copy()
            except Exception:
                pass
            try:
                self._drawn.emit(path, page, side, image)
            except RuntimeError:
                break
        for document in open_files.values():
            document.close()

    def _mini(self, path: str, page: int, side: int, image: QImage | None) -> None:
        self._requested_ones.discard((path, page, side))
        map_view = QPixmap.fromImage(image) if image else QPixmap(100, 128)
        if image is None:
            map_view.fill(QColor("#f0c8c8"))
        if side > 420:
            if self._large == (path, page) and self.magnifier.isVisible():
                self.magnifier.show_it(map_view, self.magnifier.turn)
            return
        minis = self.grid.minis
        minis[path, page] = map_view
        while len(minis) > _CACHE:
            minis.popitem(last=False)
        self.grid.update()

    def _upscale(self, n: int) -> None:
        sheet = self.grid.sheets[n]
        if sheet.path:
            self._large = (sheet.path, sheet.page)
            self.magnifier.show_it(self.grid.minis.get(self._large), sheet.turn)
            self._ask(sheet.path, sheet.page, 1600)

    def _put(self, sheets, selected: set[int] = frozenset()) -> None:
        new_ones = tuple(sheets)
        if new_ones != self.grid.sheets:
            self._back.append(self.grid.sheets)
            self._forward.clear()
            self.grid.sheets = new_ones
            self.changes = True
        self.grid.choose(set(selected))
        self._refresh()

    def _go_back(self, origin: list, a: list) -> None:
        if origin:
            a.append(self.grid.sheets)
            self.grid.sheets = origin.pop()
            self.changes = bool(self._back)
            self.grid.choose(set())
            self._refresh()

    def _refresh(self) -> None:
        sheets = self.grid.sheets
        self.grid.measure_it()
        self.undo.setEnabled(bool(self._back))
        self.redo.setEnabled(bool(self._forward))
        self.button.setEnabled(bool(sheets))
        files = 1 + sum(h.cut for h in sheets[1:])
        self.button.setText(f"Save {files} PDFs" if files > 1 else "Save PDF")
        self._selected()

    def _selected(self) -> None:
        n, total = len(self.grid.selected), len(self.grid.sheets)
        self.bar.setVisible(bool(n))
        self.notify(f"{n} of {total} pages selected" if n else f"{total} page{'s' * (total != 1)}")

    def _change(self, how) -> None:
        selected = self.grid.selected
        self._put((how(n, h) if n in selected else h for n, h in enumerate(self.grid.sheets)), selected)

    def rotate(self, degrees: int) -> None:
        self._change(lambda _n, h: replace(h, turn=(h.turn + degrees) % 360))

    def cut_at(self) -> None:
        selected = self.grid.selected - {0}
        put = any(not self.grid.sheets[n].cut for n in selected)
        self._change(lambda n, h: replace(h, cut=put and n > 0))
        if not selected and self.grid.selected:
            self.notify("The first page already starts a PDF: pick another one.")

    def delete_item(self) -> None:
        outside = self.grid.selected
        if outside:
            remaining = len(self.grid.sheets) - len(outside)
            next_one = min(min(outside), remaining - 1)
            self._put((h for n, h in enumerate(self.grid.sheets) if n not in outside), {next_one} if remaining else set())
            self.grid.focus = self.grid.anchor = max(0, next_one)

    def _after_that(self, what) -> None:
        if self.grid.selected:
            where = max(self.grid.selected) + 1
            new_ones = what([self.grid.sheets[n] for n in sorted(self.grid.selected)])
            sheets = self.grid.sheets
            self._put((*sheets[:where], *new_ones, *sheets[where:]), set(range(where, where + len(new_ones))))

    def duplicate(self) -> None:
        self._after_that(lambda selected: [replace(h, cut=False) for h in selected])

    def is_blank(self) -> None:
        self._after_that(lambda _selected: [Sheet(None)])

    def invert(self) -> None:
        self._put(replace(h, cut=False) for h in reversed(self.grid.sheets))

    def _move_it(self, target: int) -> None:
        sheets, selected = self.grid.sheets, sorted(self.grid.selected)
        before = [h for n, h in enumerate(sheets[:target]) if n not in selected]
        after = [h for n, h in enumerate(sheets[target:], target) if n not in selected]
        self._put((*before, *(sheets[n] for n in selected), *after), set(range(len(before), len(before) + len(selected))))

    def _span(self, text: str) -> None:
        try:
            self.grid.choose(engine.choose(text, len(self.grid.sheets)))
        except ConversionError as e:
            self.notify(str(e))

    def _zoom(self, side: int) -> None:
        self.grid.side = side
        self.grid.measure_it()

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom.setValue(self.zoom.value() + (30 if event.angleDelta().y() > 0 else -30))
        else:
            super().wheelEvent(event)

    def _search(self) -> None:
        names, _ = QFileDialog.getOpenFileNames(self, "Add PDFs or photos", str(self.path.parent),
                                                  "PDFs and photos (*.pdf *.jpg *.jpeg *.png *.webp *.heic *.tif *.tiff *.bmp *.avif)")
        if names:
            selected = self.grid.selected
            self.append_item([Path(n) for n in names], max(selected) + 1 if selected else len(self.grid.sheets))

    def append_item(self, paths: list[Path], where: int, start: bool = False) -> None:
        paths = [r for r in paths if works(r)]

        def count_items() -> tuple[list[Sheet], list[str]]:
            new_ones, bad_items = [], []
            for path in paths:
                try:
                    if format_of(path) == Format.PDF:
                        with engine.open_font(path) as d:
                            new_ones += [Sheet(str(path), n) for n in range(d.page_count)]
                    else:
                        new_ones.append(Sheet(str(path)))
                except ConversionError as e:
                    bad_items.append(str(e))
            return new_ones, bad_items

        def put(result: object) -> None:
            new_ones, bad_items = result
            sheets = self.grid.sheets
            if new_ones:
                self._put((*sheets[:where], *new_ones, *sheets[where:]), set() if start else set(range(where, where + len(new_ones))))
            if start:
                self._back.clear()
                self.changes = False
                self._refresh()
                self.grid.setFocus()
            if bad_items:
                self.notify(bad_items[0])

        self.in_background(count_items, put)

    def remove_blanks(self) -> None:
        sheets = self.grid.sheets
        self.notify("Looking for blank pages…")

        def search() -> set[int]:
            import pymupdf

            blank_pages, open_files = set(), {}
            try:
                for n, sheet in enumerate(sheets):
                    if self._is_closed:
                        break
                    if sheet.path and format_of(Path(sheet.path)) == Format.PDF:
                        if sheet.path not in open_files:
                            open_files[sheet.path] = engine.open_font(Path(sheet.path))
                        map_view = open_files[sheet.path][sheet.page].get_pixmap(dpi=40, colorspace=pymupdf.csGRAY, alpha=False)
                        if engine.is_page_blank(map_view.samples):
                            blank_pages.add(n)
                    elif not sheet.path:
                        blank_pages.add(n)
            finally:
                for d in open_files.values():
                    d.close()
            return blank_pages

        def take_away(blank_pages: set[int]) -> None:
            if sheets is self.grid.sheets and blank_pages and len(blank_pages) < len(sheets):
                self._put(h for n, h in enumerate(sheets) if n not in blank_pages)
                self.notify(f"{len(blank_pages)} blank page{'s' * (len(blank_pages) != 1)} removed. Undo brings them back.")
            elif sheets is self.grid.sheets:
                self.notify("There are no blank pages." if not blank_pages else "Every page is blank.")

        self.in_background(search, take_away)

    def extract(self) -> None:
        from ...actions import Action, Variant

        selected = [asdict(self.grid.sheets[n]) | {"cut": False} for n in sorted(self.grid.selected)]
        if selected:
            action = Action("ed-extract", "Extract pages", "", "tool", "pdf", engine.assemble, suffix=" (extract)")
            self.ready.emit(action, Variant("", {"pages": selected, "enumerate_items": self.enumerate_items.isChecked()}), [self.path])

    def save(self) -> None:
        sheets = self.grid.sheets
        several_ones = any(h.cut for h in sheets[1:])
        self.deliver("organize", "Organize", "/" if several_ones else "pdf", engine.assemble, " (parts)" if several_ones else " (organized)",
                      pages=[asdict(h) for h in sheets], enumerate_items=self.enumerate_items.isChecked())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.magnifier.setGeometry(self.rect())

    def closeEvent(self, event) -> None:
        super().closeEvent(event)
        if event.isAccepted():
            self._queue.put(None)
