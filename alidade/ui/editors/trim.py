from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap, QPolygonF
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QWidget

from ...tools import media
from ...kinds import VIDEO_FORMATS, format_of
from ..controls import Button, Choice
from .. import themes
from .base import Editor, label


def in_time(seconds: float) -> str:
    tenths = round(seconds * 10)
    hours, remainder = divmod(tenths, 36_000)
    minutes, remainder = divmod(remainder, 600)
    text = f"{minutes:02}:{remainder // 10:02}.{remainder % 10}"
    return f"{hours}:{text}" if hours else text


def from_time(text: str) -> float | None:
    parts = text.strip().replace(",", ".").split(":")
    try:
        numbers = [float(p) for p in parts]
    except ValueError:
        return None
    if not 1 <= len(numbers) <= 3 or any(n < 0 or n != n or n == float("inf") for n in numbers):
        return None
    return sum(n * 60**i for i, n in enumerate(reversed(numbers)))


class _Line(QWidget):
    moved = Signal(str, float)

    def __init__(self) -> None:
        super().__init__()
        self.duration, self.start, self.end, self.pos = 0.0, 0.0, 0.0, 0.0
        self.strip_view: QPixmap | None = None
        self._which = ""
        self.setFixedHeight(84)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Timeline")

    def _x(self, t: float) -> float:
        return 12 + (self.width() - 24) * (t / self.duration if self.duration else 0)

    def _t(self, x: float) -> float:
        return min(max((x - 12) / max(1, self.width() - 24), 0), 1) * self.duration

    def _near(self, x: float) -> str:
        a, b = abs(x - self._x(self.start)), abs(x - self._x(self.end))
        if min(a, b) > 12:
            return "pos"
        return "start" if (a < b or (a == b and x < self._x(self.start))) else "end"

    def mousePressEvent(self, event) -> None:
        if self.duration:
            self._which = self._near(event.position().x())
            self.mouseMoveEvent(event)

    def mouseMoveEvent(self, event) -> None:
        x = event.position().x()
        if self._which:
            self.moved.emit(self._which, self._t(x))
        else:
            self.setCursor(Qt.CursorShape.PointingHandCursor if self._near(x) == "pos" else Qt.CursorShape.SizeHorCursor)

    def mouseReleaseEvent(self, _event) -> None:
        self._which = ""

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        area_rect = QRectF(12, 10, self.width() - 24, 64)
        p.fillRect(area_rect, QColor(themes.current().height))
        if self.strip_view is not None:
            p.drawPixmap(area_rect, self.strip_view, QRectF(self.strip_view.rect()))
        if not self.duration:
            return
        a, b = self._x(self.start), self._x(self.end)
        p.fillRect(QRectF(area_rect.left(), area_rect.top(), a - area_rect.left(), area_rect.height()), QColor(0, 0, 0, 165))
        p.fillRect(QRectF(b, area_rect.top(), area_rect.right() - b, area_rect.height()), QColor(0, 0, 0, 165))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(themes.current().accent))
        p.drawRect(QRectF(a, area_rect.top() - 3, b - a, 3))
        p.drawRect(QRectF(a, area_rect.bottom(), b - a, 3))
        for x, side in ((a, -1), (b, 1)):
            p.drawRoundedRect(QRectF(x - 9 if side < 0 else x, area_rect.top() - 3, 9, area_rect.height() + 6), 3, 3)
        x = self._x(self.pos)
        p.setBrush(QColor("#ffffff"))
        p.drawRect(QRectF(x - 1, area_rect.top(), 2, area_rect.height()))
        p.drawPolygon(QPolygonF([QPointF(x - 5, 2), QPointF(x + 5, 2), QPointF(x, 9)]))


class Trim(Editor):
    title = "Trim"
    save_text = "Save this part"

    def build(self) -> None:
        self.is_video = format_of(self.path) in VIDEO_FORMATS
        self.sound = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.sound)
        if self.is_video:
            self.video_view = QVideoWidget()
            self.video_view.setMinimumHeight(240)
            self.player.setVideoOutput(self.video_view)
            self.center.addWidget(self.video_view, 1)
        else:
            self.center.addStretch(1)
        self.line = _Line()
        self.line.moved.connect(self._moved)
        self.center.addWidget(self.line)
        if not self.is_video:
            self.center.addStretch(1)
        self.play = Button("▶  Listen" if not self.is_video else "▶  Play")
        self.play.clicked.connect(self._toggle)

        self.panel.addWidget(label("Move the handles, or type the times."))
        self.fields = {}
        for key, name in (("start", "Start"), ("end", "End")):
            row = QHBoxLayout()
            row.addWidget(QLabel(name), 1)
            field_name = QLineEdit()
            field_name.setFixedWidth(100)
            field_name.setAccessibleName(f"{name} at")
            field_name.editingFinished.connect(lambda c=key: self._written(c))
            row.addWidget(field_name)
            here = Button("Here")
            here.setToolTip("Uses the playback position")
            here.setAccessibleName(f"{name} at the playback position")
            here.clicked.connect(lambda _c=False, c=key: self._moved(c, self.line.pos))
            row.addWidget(here)
            self.panel.addLayout(row)
            self.fields[key] = field_name
        self.length = label("")
        self.panel.addWidget(self.length)
        self.panel.addWidget(self.play)
        self.panel.addSpacing(8)
        self.mode_name = Choice()
        self.mode_name.setAccessibleName("How to cut")
        self.mode_name.addItem("Exact", True)
        self.mode_name.addItem("Instant, with no quality loss", False)
        self.mode_name.currentIndexChanged.connect(self._explain)
        self.panel.addWidget(self.mode_name)
        self.explanation = label("")
        self.panel.addWidget(self.explanation)
        self.panel.addStretch(1)
        self._explain()

        self.button.setEnabled(False)
        self.player.positionChanged.connect(self._position)
        self.player.playbackStateChanged.connect(self._state)
        self.player.errorOccurred.connect(lambda _e, t: self.notify(f"It can't be played here, but it can be trimmed. ({t})"))
        self.player.setSource(QUrl.fromLocalFile(str(self.path)))
        self.in_background(lambda: media.Info(self.path), self._is_open)
        self._tmp = tempfile.TemporaryDirectory(prefix="alidade-strip-", ignore_cleanup_errors=True)
        self.in_background(lambda: media.strip_view(self.path, Path(self._tmp.name) / "strip.png"), self._strip_view)

    def _is_open(self, info: media.Info) -> None:
        if info.duration <= 0:
            self.notify("The length of this file is unknown: it may be damaged.")
            return
        self.line.duration = self.line.end = info.duration
        self.button.setEnabled(True)
        if self.is_video:
            self.player.pause()
        self._view()

    def _strip_view(self, path: Path) -> None:
        self.line.strip_view = QPixmap(str(path))
        self.line.update()

    def _view(self) -> None:
        line = self.line
        for key, field_name in self.fields.items():
            if not field_name.hasFocus():
                field_name.setText(in_time(getattr(line, key)))
        self.length.setText(f"Length: {in_time(line.end - line.start)}")
        line.update()

    def _moved(self, which: str, t: float) -> None:
        line = self.line
        if which == "start":
            line.start = min(t, max(0, line.end - 0.1))
        elif which == "end":
            line.end = max(t, min(line.duration, line.start + 0.1))
        self.changes = self.changes or which != "pos"
        self.player.setPosition(round((getattr(line, which) if which != "pos" else t) * 1000))
        line.pos = t
        self._view()

    def _written(self, which: str) -> None:
        t = from_time(self.fields[which].text())
        if t is not None and self.line.duration and abs(t - getattr(self.line, which)) > 0.06:
            self._moved(which, min(t, self.line.duration))
        self.fields[which].setText(in_time(getattr(self.line, which)))

    def _toggle(self) -> None:
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
            return
        if not self.line.start <= self.line.pos < self.line.end - 0.05:
            self.player.setPosition(round(self.line.start * 1000))
        self.player.play()

    def _position(self, ms: int) -> None:
        self.line.pos = ms / 1000
        playing = self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        if playing and self.line.end and self.line.pos >= self.line.end:
            self.player.pause()
        self.line.update()

    def _state(self, state) -> None:
        self.play.setText("❚❚  Pause" if state == QMediaPlayer.PlaybackState.PlayingState else "▶  Play" if self.is_video else "▶  Listen")

    def _explain(self) -> None:
        self.explanation.setText(
            "Cuts exactly where you say. Takes a while because it re-encodes." if self.mode_name.currentData() else
            "Copies the part as it is. Videos may start a couple of seconds early.")

    def save(self) -> None:
        exact = self.mode_name.currentData()
        ext = self.path.suffix.lower().lstrip(".")
        if self.is_video and exact:
            ext = "mp4"
        self.player.stop()
        self.deliver("trim", "Trim", ext, media.trim, " (trimmed)", "ffmpeg", start=self.line.start, end=self.line.end, exact=exact)

    def closeEvent(self, event) -> None:
        super().closeEvent(event)
        if event.isAccepted():
            self.player.stop()
            self.player.setSource(QUrl())
            self._tmp.cleanup()
