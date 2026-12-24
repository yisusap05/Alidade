from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLineEdit

from ...tools import private
from ...kinds import Format, format_of
from ..controls import Button, Choice
from .base import Editor, Canvas, Pager, ZoomBar, Area, to_qimage, label, pdf_page


class Redact(Editor):
    title = "Redact"
    save_text = "Save redacted copy"

    def build(self) -> None:
        self.is_pdf = format_of(self.path) == Format.PDF
        self.areas: dict[int, list[Area]] = {}
        self.page = 0
        self.zoom = 1.0
        self.document = self.image = self._pages = None
        self.canvas = Canvas()
        self.canvas.setAccessibleName("Preview: drag to cover an area")
        self.canvas.paint_area = self._paint
        self.canvas.changed.connect(self._count_of)
        self.canvas.chosen.connect(self._count_of)
        self.center.addWidget(self.canvas, 1)
        self.pager = Pager()
        self.pager.was_changed.connect(self._go)
        row = QHBoxLayout()
        row.addWidget(self.pager, 1)
        row.addWidget(ZoomBar(self.canvas), 0, Qt.AlignmentFlag.AlignRight)
        self.center.addLayout(row)

        self.panel.addWidget(label("Drag over whatever you want to cover. Click an area to move or stretch it."))
        self.mode_name = Choice()
        self.mode_name.setAccessibleName("How to cover it")
        for text, value in (("Black", "black"), ("White", "white")) if self.is_pdf else (("Black", "black"), ("Pixelated", "pixel"), ("Blurred", "blur_background")):
            self.mode_name.addItem(text, value)
        self.mode_name.currentIndexChanged.connect(lambda _i: self.canvas.update())
        self.panel.addWidget(self.mode_name)
        self.panel.addSpacing(6)
        self.panel.addWidget(label("Find private data", "sectionTitle"))
        self.kinds = {}
        for key, name in private.NAMES.items():
            if key == "face" and self.is_pdf:
                continue
            self.kinds[key] = QCheckBox(name)
            self.kinds[key].setChecked(True)
            self.panel.addWidget(self.kinds[key])
        self.search = Button("Find and cover")
        self.search.clicked.connect(self._search)
        self.panel.addWidget(self.search)
        row = QHBoxLayout()
        self.text = QLineEdit()
        self.text.setPlaceholderText("Cover a name or text")
        self.text.setAccessibleName("Text to cover")
        self.text.returnPressed.connect(self._find_text)
        row.addWidget(self.text, 1)
        self.button_text = Button("Cover")
        self.button_text.clicked.connect(self._find_text)
        row.addWidget(self.button_text)
        self.panel.addLayout(row)
        self.panel.addSpacing(6)
        take_away = QHBoxLayout()
        self.take_away = Button("Remove this one")
        self.take_away.setToolTip("Removes the selected area")
        self.take_away.clicked.connect(self.canvas.take_away)
        take_away.addWidget(self.take_away)
        self.empty_out = Button("Remove all")
        self.empty_out.clicked.connect(self._empty_out)
        take_away.addWidget(self.empty_out)
        self.panel.addLayout(take_away)
        self.panel.addSpacing(6)
        self.with_password = QCheckBox("Let me unredact it with a password")
        self.with_password.toggled.connect(self._show_password)
        self.panel.addWidget(self.with_password)
        self.key, self.key2 = QLineEdit(), QLineEdit()
        for field_name, text in ((self.key, f"Password (at least {private.MIN_PASSWORD})"), (self.key2, "Repeat the password")):
            field_name.setEchoMode(QLineEdit.EchoMode.Password)
            field_name.setMaxLength(30)
            field_name.setPlaceholderText(text)
            field_name.setAccessibleName(text)
            self.panel.addWidget(field_name)
        self.panel.addStretch(1)
        self.safety = label("")
        self.panel.addWidget(self.safety)
        self._show_password(False)
        self._count_of()
        self.in_background(self._open_item, self._is_open)

    def _show_password(self, on: bool) -> None:
        self.key.setVisible(on)
        self.key2.setVisible(on)
        if on:
            text = ("The original goes inside, encrypted. If you forget the password there's no way to open it. "
                     "Don't use this to send it to someone who must never see it.")
        elif self.is_pdf:
            text = "Covered text is deleted from the PDF: nobody can copy or recover it."
        else:
            text = "The location and camera data are deleted too. For numbers and names, use Black: it's the safest."
        self.safety.setText(text)
        if on:
            self.key.setFocus()

    def _open_item(self):
        if self.is_pdf:
            from ...tools.pdf import _open_pdf

            return _open_pdf(self.path)
        from ...tools.image import open_item

        image = open_item(self.path)
        return image if image.mode == "RGB" else image.convert("RGBA")

    def _is_open(self, is_open) -> None:
        if self.is_pdf:
            self.document = is_open
            self.pager.put(is_open.page_count)
        else:
            self.image = is_open
        self._go(0)

    def failure(self, text: str) -> None:
        super().failure(text)
        self._is_busy(False)
        if self.canvas.map_view is None:
            self.canvas.put(None, notice=text)

    def _go(self, n: int) -> None:
        self.page = n
        areas = self.areas.setdefault(n, [])
        if self.is_pdf:
            map_view, self.zoom = pdf_page(self.document, n)
        else:
            map_view = QPixmap.fromImage(to_qimage(self.image))
        self.canvas.put(map_view, areas)

    def _paint(self, p: QPainter, area_rect: Area, box: QRectF) -> None:
        mode_name = self.mode_name.currentData()
        if mode_name in ("black", "white"):
            p.setPen(QColor("#9aa0a6") if mode_name == "white" else Qt.PenStyle.NoPen)
            p.setBrush(QColor("white" if mode_name == "white" else "black"))
            p.drawRect(box)
            return
        source = area_rect.box.toAlignedRect().intersected(self.canvas.map_view.rect())
        if source.isEmpty():
            return
        side = max(source.width(), source.height()) / 6
        soft = Qt.TransformationMode.SmoothTransformation
        blocks = self.canvas.map_view.copy(source).scaled(max(1, round(source.width() / side)), max(1, round(source.height() / side)),
                                                       Qt.AspectRatioMode.IgnoreAspectRatio, soft)
        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, mode_name == "blur_background")
        p.drawPixmap(box, blocks, QRectF(blocks.rect()))
        p.restore()

    def _is_busy(self, on: bool) -> None:
        self.search.setEnabled(not on)
        self.button_text.setEnabled(not on)

    def _words(self):
        if self._pages is None:
            self._pages = private.words_of(self.path)
        return self._pages

    def _search(self) -> None:
        kinds = {t for t, c in self.kinds.items() if c.isChecked()}
        if not kinds or (self.image is None and self.document is None):
            return
        self._is_busy(True)
        self.notify("Searching…")

        def do_it():
            located_files = [(n, box) for _t, n, box in private.search(self._words(), kinds)] if kinds - {"face"} else []
            return located_files, private.faces(self.image) if "face" in kinds else []

        self.in_background(do_it, lambda r: self._put(r[0], r[1]))

    def _find_text(self) -> None:
        what = self.text.text().strip()
        if what and (self.image is not None or self.document is not None):
            self._is_busy(True)
            self.notify("Searching…")
            self.in_background(lambda: private.find_text(self._words(), what), lambda r: self._put(r, []))

    def _put(self, located_files, faces) -> None:
        self._is_busy(False)
        new_ones = 0
        for n, (x0, y0, x1, y1), slack in [*((n, c, True) for n, c in located_files), *((0, c, False) for c in faces)]:
            if self.is_pdf:
                zoom = zoom_page(self.document, n)
                box = QRectF(x0 * zoom, y0 * zoom, (x1 - x0) * zoom, (y1 - y0) * zoom)
            else:
                margin = (y1 - y0) * 0.18 if slack else 0
                box = QRectF(x0 - margin, y0 - margin, x1 - x0 + 2 * margin, y1 - y0 + 2 * margin).intersected(
                    QRectF(0, 0, self.image.width, self.image.height))
            areas = self.areas.setdefault(n, [])
            if not any(z.box.adjusted(-2, -2, 2, 2).contains(box) for z in areas):
                areas.append(Area(box))
                new_ones += 1
        self._count_of()
        if new_ones:
            pages = {n for n, _ in located_files}
            self.notify(f"{new_ones} new area{'s' * (new_ones != 1)}" + (f" on {len(pages)} pages" if len(pages) > 1 else "") + ". Check them: some may be missing or unnecessary.")
        else:
            self.notify("Nothing new was found. Check it yourself too before sharing it.")
        self.canvas.update()

    def _empty_out(self) -> None:
        for areas in self.areas.values():
            areas.clear()
        self.canvas.current = -1
        self.canvas.update()
        self._count_of()

    def _count_of(self) -> None:
        total = sum(len(z) for z in self.areas.values())
        self.changes = total > 0
        self.button.setEnabled(total > 0)
        self.empty_out.setEnabled(total > 0)
        self.take_away.setEnabled(self.canvas.current >= 0)

    def save(self) -> None:
        mode_name = self.mode_name.currentData()
        key = self.key.text() if self.with_password.isChecked() else ""
        if self.with_password.isChecked():
            if len(key) < private.MIN_PASSWORD:
                self.notify(f"The password needs at least {private.MIN_PASSWORD} characters.")
                self.key.setFocus()
                return
            if key != self.key2.text():
                self.notify("The two passwords don't match.")
                self.key2.setFocus()
                return
        if self.is_pdf:
            areas = {}
            for n, listing in self.areas.items():
                zoom = zoom_page(self.document, n)
                areas[n] = [tuple(v / zoom for v in z.box.getCoords()) for z in listing]
            areas = {n: z for n, z in areas.items() if z}
            self.deliver("redact", "Redact", "pdf", private.redact_pdf, private.COVERED, areas=areas, mode_name=mode_name, key=key)
        else:
            ext = self.path.suffix.lower().lstrip(".")
            ext = ext if ext in ("jpg", "jpeg", "png", "webp", "avif", "bmp", "tiff", "heic") else "png"
            self.deliver("redact", "Redact", ext, private.redact_image, private.COVERED,
                          areas=[z.box.getCoords() for z in self.areas[0]], mode_name=mode_name, key=key)

    def closeEvent(self, event) -> None:
        super().closeEvent(event)
        if event.isAccepted() and self.document is not None:
            self.document.close()
            self.document = None


def zoom_page(document, n: int, side: int = 1700) -> float:
    r = document[n].rect
    return min(3.0, side / max(r.width, r.height, 1))
