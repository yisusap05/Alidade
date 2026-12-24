from __future__ import annotations

import copy
import threading
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from .. import binder as engine
from ..binder import Binder
from ..config import Config
from ..processes import Cancelled, explain


class AutoBinder(QObject):
    made = Signal(object, object, list)
    failed = Signal(object, str)
    _looked = Signal(object)
    _ended = Signal(object, object, list)

    EVERY = 15_000
    AGAIN = 120
    QUIET = 25

    def __init__(self, config: Config, binders: Callable[[], list[Binder] | None], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.config, self._binders = config, binders
        self.making: engine.Making | None = None
        self._looking = False
        self._since: dict[str, tuple[object, float]] = {}
        self._settled: dict[str, tuple[object, float]] = {}
        self._told: dict[str, tuple[object, str]] = {}
        self._clock = QTimer(self, interval=self.EVERY)
        self._clock.timeout.connect(self.look)
        self._looked.connect(self._on_looked)
        self._ended.connect(self._on_ended)

    @property
    def is_busy(self) -> bool:
        return self.making is not None

    def apply(self) -> None:
        if any(b.auto for b in self._all()):
            if not self._clock.isActive():
                self._clock.start()
        else:
            self._clock.stop()

    def _all(self) -> list[Binder]:
        open_ones = self._binders()
        return engine.load_all() if open_ones is None else open_ones

    def look(self) -> None:
        if self._looking or self.making is not None:
            return
        ready = [copy.deepcopy(b) for b in self._all() if b.auto and b.made and b.output and b.items]
        if not ready:
            self.apply()
            return
        self._looking = True

        def see() -> None:
            found = None
            try:
                for b in ready:
                    if changed := self._changed(b):
                        found = b, changed
                        break
            except Exception:
                pass
            finally:
                try:
                    self._looked.emit(found)
                except RuntimeError:
                    pass

        threading.Thread(target=see, daemon=True, name="auto-binder").start()

    def _changed(self, b: Binder) -> list[str]:
        now = tuple(_mark(Path(i.path)) for i in b.items)
        if None in now or not Path(b.output).parent.is_dir():
            return []
        before, since = self._since.get(b.id, (None, 0.0))
        if now != before:
            newest = max(when for when, _size in now) / 1e9
            since = time.monotonic() - (max(0.0, time.time() - newest) if before is None else 0.0)
            self._since[b.id] = now, since
        settled, until = self._settled.get(b.id, (None, 0.0))
        if time.monotonic() - since < self.QUIET or settled == now and time.monotonic() < until:
            return []
        if all(i.stamp and (i.stamp[0], i.stamp[1]) == mark for i, mark in zip(b.items, now)):
            return []
        changed = [Path(i.path).name for i in b.items if engine.state_of(i) == "changed"]
        if not changed:
            self._settled[b.id] = now, float("inf")
        return changed

    def _on_looked(self, found: tuple[Binder, list[str]] | None) -> None:
        self._looking = False
        if found is None or self.making is not None:
            return
        b, changed = found
        self.making = making = engine.Making(b, copy.deepcopy(self.config))

        def make() -> None:
            try:
                result: object = making.run_it(Path(b.output))
            except Exception as e:
                result = e if isinstance(e, Cancelled) else str(e) if isinstance(e, engine.ConversionError) else explain(e, Path(b.output))
            try:
                self._ended.emit(b, result, changed)
            except RuntimeError:
                pass

        threading.Thread(target=make, daemon=True, name="auto-binder-make").start()

    def _on_ended(self, b: Binder, result: object, changed: list[str]) -> None:
        self.making = None
        if isinstance(result, Path):
            self._told.pop(b.id, None)
            self.made.emit(b, result, changed)
        elif not isinstance(result, Cancelled):
            now = self._since.get(b.id, (None, 0.0))[0]
            self._settled[b.id] = now, time.monotonic() + self.AGAIN
            if self._told.get(b.id) != (now, str(result)):
                self._told[b.id] = now, str(result)
                self.failed.emit(b, str(result))

    def cancel(self, which: str = "") -> None:
        if self.making is not None and which in ("", self.making.binder.id):
            self.making.cancel()


def _mark(path: Path) -> tuple[int, int] | None:
    try:
        info = path.stat()
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size
