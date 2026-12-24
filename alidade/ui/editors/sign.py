from __future__ import annotations

from datetime import date
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLineEdit, QWidget

from ...config import APP_DIR
from ...tools import signature
from ...processes import ConversionError
from .base import Editor, Canvas, Pager, ZoomBar, Area, to_qimage, label, pdf_page
from .redact import zoom_page
from ..controls import Button, Choice
from ..dialogs import Dialog
from ..widgets import choose_files

_SAVED_ONE = APP_DIR / "signature.png"
_INKS = (("Blue", "#1a2f8f"), ("Black", "#111111"))
_LETTERS = ("Segoe Script", "Ink Free", "Lucida Handwriting", "Bradley Hand ITC", "Brush Script MT")


def _to_png(image: QImage) -> bytes:
    memory = QBuffer()
    memory.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(memory, "PNG")
    return bytes(memory.data().data())


def text_to_image(text: str, letter: str, color: str, size_value: int = 120) -> QImage:
    font = QFont(letter)
    font.setPixelSize(size_value)
    route = QPainterPath()
    route.addText(0, 0, font, text)
    box = route.boundingRect().adjusted(-6, -6, 6, 6)
    width = max(box.width(), QFontMetricsF(font).horizontalAdvance(text) / 4, 8)
    image = QImage(round(width), max(8, round(box.height())), QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.translate(-box.topLeft())
    p.fillPath(route, QColor(color))
    p.end()
    return image


class _Paper(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.strokes: list[list[QPointF]] = []
        self.color = _INKS[0][1]
        self.setFixedSize(520, 200)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAccessibleName("Draw your signature here")

    def mousePressEvent(self, event) -> None:
        self.strokes.append([event.position()])
        self.update()

    def mouseMoveEvent(self, event) -> None:
        if self.strokes and event.buttons() & Qt.MouseButton.LeftButton:
            self.strokes[-1].append(event.position())
            self.update()

    def _draw(self, p: QPainter) -> None:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(self.color), 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        for stroke in self.strokes:
            route = QPainterPath(stroke[0])
            if len(stroke) == 1:
                route.lineTo(stroke[0] + QPointF(0.1, 0))
            for a, b in zip(stroke[1:], stroke[2:]):
                route.quadTo(a, (a + b) / 2)
            if len(stroke) > 1:
                route.lineTo(stroke[-1])
            p.drawPath(route)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("white"))
        p.setPen(QPen(QColor("#c8ccd2"), 1, Qt.PenStyle.DashLine))
        p.drawLine(30, 150, self.width() - 30, 150)
        self._draw(p)

    def image(self) -> QImage | None:
        if not self.strokes:
            return None
        large = QImage(self.width() * 3, self.height() * 3, QImage.Format.Format_ARGB32)
        large.fill(Qt.GlobalColor.transparent)
        p = QPainter(large)
        p.scale(3, 3)
        self._draw(p)
        p.end()
        points = [q for t in self.strokes for q in t]
        x0, x1 = min(q.x() for q in points), max(q.x() for q in points)
        y0, y1 = min(q.y() for q in points), max(q.y() for q in points)
        return large.copy(QRectF((x0 - 5) * 3, (y0 - 5) * 3, (x1 - x0 + 10) * 3, (y1 - y0 + 10) * 3).toAlignedRect().intersected(large.rect()))


class _Draw(Dialog):
    def __init__(self, parent_item: QWidget) -> None:
        super().__init__(parent_item, "Sign", "Draw your signature", width=582)
        self.paper = _Paper()
        self.inside.addWidget(self.paper)
        self.inside.addSpacing(16)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.ink = Choice()
        self.ink.setAccessibleName("Ink color")
        for name, color in _INKS:
            self.ink.addItem(name, color)
        self.ink.currentIndexChanged.connect(self._color)
        row.addWidget(self.ink)
        delete_item = Button("Clear")
        delete_item.clicked.connect(lambda: (self.paper.strokes.clear(), self.paper.update()))
        row.addWidget(delete_item)
        row.addStretch(1)
        cancel = Button("Cancel")
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        use = Button("Use")
        use.setObjectName("primary")
        use.clicked.connect(self.accept)
        row.addWidget(use)
        self.inside.addLayout(row)

    def _color(self) -> None:
        self.paper.color = self.ink.currentData()
        self.paper.update()


class Sign(Editor):
    title = "Sign"
    save_text = "Save signed PDF"

    def build(self) -> None:
        self.document = None
        self.areas: dict[int, list[Area]] = {}
        self.page = 0
        self.signature: QImage | None = None
        self.canvas = Canvas(create_areas=False)
        self.canvas.setAccessibleName("PDF page")
        self.canvas.changed.connect(self._count_of)
        self.canvas.chosen.connect(self._count_of)
        self.center.addWidget(self.canvas, 1)
        self.pager = Pager()
        self.pager.was_changed.connect(self._go)
        row = QHBoxLayout()
        row.addWidget(self.pager, 1)
        row.addWidget(ZoomBar(self.canvas), 0, Qt.AlignmentFlag.AlignRight)
        self.center.addLayout(row)

        self.panel.addWidget(label("Your signature", "sectionTitle"))
        self.sample = label("No signature yet")
        self.sample.setFixedHeight(84)
        self.sample.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sample.setStyleSheet("background: white; color: #6b7178; border-radius: 8px;")
        self.panel.addWidget(self.sample)
        row = QHBoxLayout()
        draw = Button("Draw…")
        draw.clicked.connect(self._draw)
        row.addWidget(draw)
        photo = Button("From photo…")
        photo.clicked.connect(self._photo)
        row.addWidget(photo)
        self.panel.addLayout(row)
        row = QHBoxLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("or type your name")
        self.name.setAccessibleName("Your name, for a typed signature")
        self.name.textEdited.connect(self._write)
        row.addWidget(self.name, 1)
        self.letter = Choice()
        self.letter.setFixedWidth(86)
        self.letter.setAccessibleName("Signature font")
        there_is = set(QFontDatabase.families())
        for n, letter in enumerate(f for f in _LETTERS if f in there_is):
            self.letter.addItem(f"Font {n + 1}", letter)
        if not self.letter.count():
            self.letter.addItem("Font 1", self.font().family())
        self.letter.currentIndexChanged.connect(lambda _i: self._write(self.name.text()))
        row.addWidget(self.letter)
        self.panel.addLayout(row)
        self.remember = QCheckBox("Remember it on this PC")
        self.remember.setChecked(_SAVED_ONE.exists())
        self.remember.toggled.connect(self._remember)
        self.panel.addWidget(self.remember)
        self.place = Button("Place the signature on this page")
        self.place.setObjectName("primary")
        self.place.clicked.connect(self._place)
        self.panel.addWidget(self.place)
        self.panel.addSpacing(8)
        self.panel.addWidget(label("Text and date", "sectionTitle"))
        row = QHBoxLayout()
        self.text = QLineEdit(f"{date.today().day} {date.today():%B %Y}")
        self.text.setAccessibleName("Text to add")
        row.addWidget(self.text, 1)
        put = Button("Add")
        put.clicked.connect(self._put_text)
        row.addWidget(put)
        self.panel.addLayout(row)
        self.panel.addSpacing(8)
        self.all_ones = QCheckBox("Selected item, on every page")
        self.all_ones.toggled.connect(self._in_all)
        self.panel.addWidget(self.all_ones)
        self.take_away = Button("Remove the selected item")
        self.take_away.clicked.connect(self.canvas.take_away)
        self.panel.addWidget(self.take_away)
        self.panel.addStretch(1)
        self.panel.addWidget(label("This is a visible signature, like signing on paper and scanning it. It isn't a digital certificate."))
        if _SAVED_ONE.exists():
            self._use(QImage(str(_SAVED_ONE)))
        self._count_of()
        from ...tools.pdf import _open_pdf

        self.in_background(lambda: _open_pdf(self.path), self._is_open)

    def _is_open(self, document) -> None:
        self.document = document
        self.pager.put(document.page_count)
        self.pager.go(document.page_count - 1)
        if document.page_count == 1:
            self._go(0)
        if document.get_sigflags() > 0:
            self.failure("This PDF already has a digital signature, and changing the file would invalidate it.")
            self.place.setEnabled(False)

    def failure(self, text: str) -> None:
        super().failure(text)
        if self.canvas.map_view is None:
            self.canvas.put(None, notice=text)

    def _go(self, n: int) -> None:
        self.page = n
        map_view, _zoom = pdf_page(self.document, n)
        self.canvas.put(map_view, self.areas.setdefault(n, []))
        self._count_of()

    def _use(self, image: QImage | None) -> None:
        if image is None or image.isNull():
            return
        self.signature = image
        self.sample.setPixmap(QPixmap.fromImage(image).scaled(240, 72, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        if self.remember.isChecked():
            self._remember(True)
        self._count_of()

    def _draw(self) -> None:
        dialog = _Draw(self)
        if dialog.exec():
            self._use(dialog.paper.image())

    def _photo(self) -> None:
        chosen = choose_files(self, "Photo or scan of your signature", "Images (*.jpg *.jpeg *.png *.webp *.heic *.bmp *.tif *.tiff)", one_item=True)
        if chosen:
            path = chosen[0]
            from ...tools.image import open_item

            def read() -> Image.Image:
                image = open_item(Path(path))
                image.thumbnail((2000, 2000))
                return signature.prepare(image)

            self.in_background(read, lambda i: self._use(to_qimage(i)))

    def _write(self, text: str) -> None:
        if text.strip() and self.letter.count():
            self._use(text_to_image(text.strip(), self.letter.currentData(), _INKS[0][1]))

    def _remember(self, on: bool) -> None:
        try:
            if on and self.signature is not None:
                _SAVED_ONE.parent.mkdir(parents=True, exist_ok=True)
                _SAVED_ONE.write_bytes(_to_png(self.signature))
            elif not on:
                _SAVED_ONE.unlink(missing_ok=True)
        except OSError as e:
            self.notify(f"Couldn't save the signature: {e}")

    def _append_item(self, image: QImage, width: float, where: QPointF) -> None:
        map_view = self.canvas.map_view
        if map_view is None:
            return
        height = width * image.height() / image.width()
        box = QRectF(min(where.x(), map_view.width() - width), min(where.y(), map_view.height() - height), width, height)
        self.canvas.areas.append(Area(box, QPixmap.fromImage(image), {"png": _to_png(image), "all": False}))
        self.canvas.current = len(self.canvas.areas) - 1
        self.canvas.setFocus()
        self.canvas.update()
        self._count_of()

    def _where(self, usual: QPointF) -> QPointF:
        canvas = self.canvas
        if canvas.rect().toRectF().contains(canvas.to_screen(QRectF(usual, usual)).topLeft()):
            return usual
        return canvas.to_image(canvas.rect().toRectF().center() - QPointF(canvas.width() * 0.15, 0))

    def _place(self) -> None:
        if self.signature is not None and self.canvas.map_view is not None:
            w, h = self.canvas.map_view.width(), self.canvas.map_view.height()
            self._append_item(self.signature, w * 0.28, self._where(QPointF(w * 0.6, h * 0.78)))

    def _put_text(self) -> None:
        if self.text.text().strip() and self.canvas.map_view is not None:
            image = text_to_image(self.text.text().strip(), "Segoe UI", _INKS[1][1])
            w, h = self.canvas.map_view.width(), self.canvas.map_view.height()
            self._append_item(image, image.width() * 12 * zoom_page(self.document, self.page) / 120, self._where(QPointF(w * 0.6, h * 0.92)))

    def _chosen(self) -> Area | None:
        i = self.canvas.current
        return self.canvas.areas[i] if 0 <= i < len(self.canvas.areas) else None

    def _in_all(self, on: bool) -> None:
        if area_rect := self._chosen():
            area_rect.datum_value["all"] = on

    def _count_of(self) -> None:
        total = sum(len(z) for z in self.areas.values())
        area_rect = self._chosen()
        self.changes = total > 0
        self.button.setEnabled(total > 0)
        self.take_away.setEnabled(area_rect is not None)
        self.all_ones.setEnabled(area_rect is not None)
        self.all_ones.blockSignals(True)
        self.all_ones.setChecked(bool(area_rect and area_rect.datum_value["all"]))
        self.all_ones.blockSignals(False)
        self.place.setEnabled(self.signature is not None and self.document is not None)

    def save(self) -> None:
        if self.document is None:
            raise ConversionError("The PDF isn't open.")
        seals = []
        for n, areas in self.areas.items():
            zoom = zoom_page(self.document, n)
            seals += [{"page": -1 if z.datum_value["all"] else n, "box": tuple(v / zoom for v in z.box.getCoords()), "png": z.datum_value["png"]} for z in areas]
        self.deliver("sign", "Sign", "pdf", signature.sign, " (signed)", seals=seals)

    def closeEvent(self, event) -> None:
        super().closeEvent(event)
        if event.isAccepted() and self.document is not None:
            self.document.close()
            self.document = None
