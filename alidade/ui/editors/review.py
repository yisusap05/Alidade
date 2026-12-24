from __future__ import annotations

import queue
import threading

import pymupdf
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from ...processes import Task
from ...tools import review as engine
from ..controls import Button, Scroll
from ..widgets import Switch
from .base import Editor, label
from .organize import Magnifier

_SHOWN = 5


class _Mini(Button):
    def __init__(self, n: int) -> None:
        super().__init__("")
        self.n = n
        self.setObjectName("quiet")
        self.setFixedSize(86, 104)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"See page {n + 1} in large")
        self.setToolTip("Click to see it in large")
        box = QVBoxLayout(self)
        box.setContentsMargins(3, 3, 3, 1)
        box.setSpacing(2)
        self.picture = QLabel()
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        box.addWidget(self.picture, 1)
        number = label(f"{n + 1}")
        number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        box.addWidget(number)
        for w in (self.picture, number):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


class _Card(QFrame):
    def __init__(self, finding: engine.Finding, on_change, see) -> None:
        super().__init__()
        self.finding = finding
        self.setObjectName("card")
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 15, 18, 15)
        box.setSpacing(6)
        box.addWidget(label(finding.title, "sectionTitle"))
        box.addWidget(label(finding.detail))
        self.minis = [_Mini(n) for n in finding.pages[:_SHOWN]]
        if self.minis:
            row = QHBoxLayout()
            row.setSpacing(8)
            for mini in self.minis:
                mini.clicked.connect(lambda _=False, n=mini.n: see(n))
                row.addWidget(mini)
            if len(finding.pages) > _SHOWN:
                row.addWidget(label(f"+{len(finding.pages) - _SHOWN}"))
            row.addStretch(1)
            box.addLayout(row)
        self.switch: Switch | None = None
        if finding.fix:
            row = QHBoxLayout()
            row.setSpacing(10)
            self.switch = Switch(finding.on)
            self.switch.setAccessibleName(finding.fix)
            self.switch.toggled.connect(lambda _on: on_change())
            row.addWidget(self.switch)
            row.addWidget(QLabel(finding.fix), 1)
            box.addLayout(row)

    @property
    def is_on(self) -> bool:
        return self.switch is not None and self.switch.isChecked()


class Review(Editor):
    title = "Review"
    save_text = "Save a corrected copy"
    close_text = "Close"
    _drawn = Signal(int, bool, QImage)

    def build(self) -> None:
        self.cards: list[_Card] = []
        self.found: engine.Review | None = None
        self.task = Task()
        self._large = -1
        area = Scroll()
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inside = QWidget()
        self.listing = QVBoxLayout(inside)
        self.listing.setContentsMargins(0, 0, 8, 0)
        self.listing.setSpacing(12)
        area.setWidget(inside)
        self.center.addWidget(area, 1)
        self.waiting = label("Reading every page…")
        self.waiting.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.waiting.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        self.listing.addWidget(self.waiting)
        self.verdict = label("", "sectionTitle")
        self.panel.addWidget(self.verdict)
        self.state = label(self.path.name)
        self.panel.addWidget(self.state)
        self.panel.addStretch(1)
        self.panel.addWidget(label("It looks at the pages, not at whether what they say is right. Everything is read on this PC, and your PDF stays as it is."))
        self.magnifier = Magnifier(self)
        self.button.setEnabled(False)
        self._step = (0, 0)
        self._clock = QTimer(self, interval=120)
        self._clock.timeout.connect(self._view_progress)
        self._clock.start()
        self._to_draw: queue.Queue[tuple[int, bool] | None] = queue.Queue()
        self._drawn.connect(self._put_picture)

        def read() -> engine.Review:
            with self.task:
                return engine.review(self.path, lambda n, total: setattr(self, "_step", (n, total)))

        self.in_background(read, self._show_found)

    def _view_progress(self) -> None:
        n, total = self._step
        if total:
            self.waiting.setText(f"Reading page {n + 1} of {total}…")

    def failure(self, text: str) -> None:
        self._clock.stop()
        self.waiting.setText(text)

    def _show_found(self, found: engine.Review) -> None:
        self._clock.stop()
        self.found = found
        self.waiting.hide()
        weight = self.path.stat().st_size if self.path.exists() else 0
        size = f"{weight / 1e6:.1f} MB" if weight >= 1e5 else f"{max(1, round(weight / 1e3))} KB"
        self.state.setText(f"{self.path.name}\n{found.pages} page{'s' * (found.pages != 1)} · {size}")
        grave = sum(f.grave for f in found.findings)
        self.verdict.setText(f"{grave} thing{'s' * (grave != 1)} to fix before handing it in" if grave else "Good to go")
        if not grave:
            self.verdict.setObjectName("good")
            self.verdict.style().polish(self.verdict)
        for level, heading in ((True, "Worth fixing"), (False, "Good to know")):
            some = [f for f in found.findings if f.grave == level]
            if some:
                self.listing.addWidget(label(heading))
            for finding in some:
                card = _Card(finding, self._count, self._see)
                self.cards.append(card)
                self.listing.addWidget(card)
        if not found.findings:
            self.waiting.setText("Nothing slipped by: no blank, repeated or sideways pages, and nothing hidden inside.")
            self.waiting.show()
        if found.signed and found.findings:
            self.notify("It has a digital signature, so it can't be corrected here without breaking it.")
        self.listing.addStretch(1)
        self._count()
        for n in dict.fromkeys(mini.n for card in self.cards for mini in card.minis):
            self._to_draw.put((n, False))
        threading.Thread(target=self._draw, daemon=True, name="review-pages").start()

    def _count(self) -> None:
        self.button.setVisible(any(card.switch for card in self.cards))
        self.button.setEnabled(any(card.is_on for card in self.cards))

    def _draw(self) -> None:
        try:
            with pymupdf.open(str(self.path)) as document:
                while (what := self._to_draw.get()) is not None and not self._is_closed:
                    n, large = what
                    page = document[n]
                    zoom = (1500 if large else 190) / max(page.rect.width, page.rect.height, 1)
                    drawn = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
                    self._drawn.emit(n, large, QImage(drawn.samples, drawn.w, drawn.h, drawn.stride, QImage.Format.Format_RGB888).copy())
        except Exception:
            pass

    def _put_picture(self, n: int, large: bool, image: QImage) -> None:
        if large:
            if n == self._large and self.magnifier.isVisible():
                self.magnifier.show_it(QPixmap.fromImage(image), 0)
            return
        ratio = self.devicePixelRatioF()
        picture = QPixmap.fromImage(image.scaled(round(76 * ratio), round(78 * ratio), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        picture.setDevicePixelRatio(ratio)
        for card in self.cards:
            for mini in card.minis:
                if mini.n == n:
                    mini.picture.setPixmap(picture)

    def _see(self, n: int) -> None:
        self._large = n
        self.magnifier.show_it(None, 0)
        self._to_draw.put((n, True))

    def save(self) -> None:
        on = {card.finding.key: card.finding for card in self.cards if card.is_on}
        if not on:
            return
        remove = {n for key in ("blank", "repeated") if key in on for n in on[key].pages}
        turns = on["sideways"].turns if "sideways" in on else {}
        self.deliver("review", "Review", "pdf", engine.correct, " (reviewed)", remove=tuple(sorted(remove)), turns=turns,
                     traces="hidden" in on, searchable="unread" in on, light="heavy" in on)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.magnifier.setGeometry(self.rect())

    def closeEvent(self, event) -> None:
        super().closeEvent(event)
        if event.isAccepted():
            self.task.cancel()
            self._to_draw.put(None)
