from __future__ import annotations

import re
import threading
from collections.abc import Callable
from datetime import datetime

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QFrame, QHBoxLayout

from .. import __version__
from ..update import Release
from ..config import Config
from ..processes import Cancelled
from .controls import Button, Progress
from .card import Card
from .widgets import label

_POINTS = 5


def points(notes: str) -> list[str]:
    lines = [li.strip() for li in notes.replace("\r", "").split("\n")]
    marked_ones = [m[1] for li in lines if (m := re.match(r"(?:[-*+•]|\d+[.)])\s+(.+)", li))]
    output = []
    for text in marked_ones or [li for li in lines if li and not li.startswith(("#", "```", "---", "|", "<", "!["))]:
        text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
        text = re.sub(r"(\*\*|__|`)(.+?)\1", r"\2", text)
        text = re.sub(r"\s+(?:by @\S+ )?in https?://\S+$", "", text).strip()
        if text and not text.lower().startswith(("full changelog", "**full changelog")):
            output.append(text)
    return output


def megabytes(byte_count: float) -> str:
    size = byte_count / 1e6
    return f"{size:.1f} MB" if size < 10 else f"{size:.0f} MB"


def _day(date_text: str) -> str:
    try:
        d = datetime.fromisoformat(date_text.replace("Z", "+00:00"))
    except ValueError:
        return ""
    return f"{d:%B} {d.day}"


class ReleaseCard(Card):
    skipped = Signal(str)
    see_all = Signal()
    _advance = Signal(int)
    _finished = Signal(object, str)

    def __init__(self, release: Release, config: Config, why_wait: Callable[[], str] = lambda: "",
                 window_open: Callable[[], bool] = lambda: False) -> None:
        super().__init__("Alidade update", "There's a new version", config)
        self.release, self._why_wait, self._window_open = release, why_wait, window_open
        self._stop = threading.Event()
        self._installer = None
        inside = self.inside
        title = label(f"Alidade {release.version}", "pageTitle", False)
        letter = title.font()
        letter.setFeature(QFont.Tag("lnum"), 1)
        title.setFont(letter)
        inside.addWidget(title)
        inside.addSpacing(4)
        self.weight = megabytes(release.byte_count)
        day = _day(release.date_text)
        inside.addWidget(label("  ·  ".join(filter(None, (self.weight, day, f"You have {__version__}")))))

        listing = points(release.notes)
        how_many_files = len(listing) if len(listing) <= _POINTS + 1 else _POINTS
        if listing:
            inside.addSpacing(16)
            rule = QFrame()
            rule.setObjectName("rule")
            inside.addWidget(rule)
            inside.addSpacing(14)
            inside.addWidget(label("What's new", "group"))
            inside.addSpacing(8)
            for text in listing[:how_many_files]:
                row = QHBoxLayout()
                row.setSpacing(10)
                row.addWidget(label("–", "emphasis", False), 0, Qt.AlignmentFlag.AlignTop)
                phrase = label(text if len(text) <= 140 else text[:139].rstrip() + "…", "")
                phrase.setTextFormat(Qt.TextFormat.PlainText)
                row.addWidget(phrase, 1)
                inside.addLayout(row)
                inside.addSpacing(7)
            if len(listing) > how_many_files:
                more = Button(f"And {len(listing) - how_many_files} more   ›")
                more.setObjectName("link")
                more.setCursor(Qt.CursorShape.PointingHandCursor)
                more.clicked.connect(lambda: (self.see_all.emit(), self.close()))
                inside.addWidget(more, 0, Qt.AlignmentFlag.AlignLeft)

        inside.addSpacing(14)
        self.state = label("It only downloads what changed. Your files and settings stay as they are." if release.small
                           else "Your files and settings stay as they are.")
        inside.addWidget(self.state)
        self.bar = Progress()
        self.bar.setTextVisible(False)
        self.bar.hide()
        inside.addSpacing(10)
        inside.addWidget(self.bar)
        inside.addSpacing(8)
        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self.put = Button("Update now")
        self.put.setObjectName("primary")
        self.put.clicked.connect(self._update)
        self.later = Button("Later")
        self.later.clicked.connect(self.close)
        self.skip = Button("Skip this version")
        self.skip.setObjectName("danger")
        self.skip.clicked.connect(lambda: (self.skipped.emit(release.version), self.close()))
        for button in (self.put, self.later):
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(self.skip)
        inside.addLayout(buttons)

        self.put.setFocus()
        self._advance.connect(self._make_progress)
        self._finished.connect(self._finish)
        self._wait_time = QTimer(self, interval=1000)
        self._wait_time.timeout.connect(self._install)

    def closeEvent(self, event) -> None:
        self._stop.set()
        self._wait_time.stop()
        super().closeEvent(event)

    def _update(self) -> None:
        self._stop = stop = threading.Event()
        self.put.hide()
        self.skip.hide()
        self.later.setText("Cancel")
        self.bar.setValue(0)
        self.bar.show()
        self._make_progress(0)

        def move_on(percent: int) -> None:
            if stop.is_set():
                raise Cancelled()
            self._advance.emit(percent)

        def fetch() -> None:
            from ..update import download_it

            installer, error = None, ""
            try:
                installer = download_it(self.release, move_on)
            except Exception as e:
                error = str(e) or "Couldn't download."
            if not stop.is_set():
                self._finished.emit(installer, error)

        threading.Thread(target=fetch, daemon=True).start()

    def _make_progress(self, percent: int) -> None:
        self.bar.setValue(percent)
        self.state.setText(f"Downloading: {megabytes(self.release.byte_count * percent / 100)[:-3]} of {self.weight}")

    def _finish(self, installer, error: str) -> None:
        if error:
            self.bar.hide()
            self.state.setText(error)
            self.put.setText("Try again")
            self.put.show()
            self.later.setText("Later")
            return
        self.bar.setValue(100)
        self._installer = installer
        self._wait_time.start()
        self._install()

    def _install(self) -> None:
        if reason := self._why_wait():
            self.state.setText(reason)
            return
        from ..update import install

        self._wait_time.stop()
        self.later.setEnabled(False)
        self.state.setText("Installing. Alidade will close and open again by itself.")
        try:
            install(self._installer, self._window_open())
        except OSError as e:
            self.later.setEnabled(True)
            self._finish(None, f"Couldn't start the installer: {e}")
