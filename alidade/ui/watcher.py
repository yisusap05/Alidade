from __future__ import annotations

import copy
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal

from ..config import Config
from ..kinds import TARGETS_BY_SOURCE, Format, Request, Result, format_of


class Watcher(QObject):
    notice = Signal(str)
    history_changed = Signal()

    def __init__(self, config: Config, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self.queue = None
        self.seen_files: dict[str, set[str]] = {}
        self._incoming: dict[Path, tuple[int, int]] = {}
        self._watcher = QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(self._look)
        self._clock = QTimer(self, interval=1000)
        self._clock.timeout.connect(self._review)

    @property
    def is_busy(self) -> bool:
        return self.queue is not None or bool(self._incoming)

    def apply(self, seen_files: dict[str, list[str]] | None = None) -> None:
        active_ones = {c for wf in self.config.watch_folders if wf.get("active", True) and (c := wf.get("folder")) and Path(c).is_dir()}
        if extras := [c for c in self.seen_files if c not in active_ones]:
            self._watcher.removePaths(extras)
            for folder in extras:
                del self.seen_files[folder]
        for folder in active_ones - self.seen_files.keys():
            self._watcher.addPath(folder)
            if seen_files and folder in seen_files:
                self.seen_files[folder] = set(seen_files[folder])
                self._look(folder)
            else:
                self.seen_files[folder] = self._files(folder)

    @staticmethod
    def _files(folder: str) -> set[str]:
        try:
            return {p.name for p in Path(folder).iterdir() if p.is_file()}
        except OSError:
            return set()

    def _look(self, folder: str) -> None:
        if folder not in self.seen_files:
            return
        now = self._files(folder)
        new_items, self.seen_files[folder] = now - self.seen_files[folder], now
        for name in new_items:
            self._incoming[Path(folder) / name] = (-1, -1)
        if new_items:
            self._clock.start()

    def _review(self) -> None:
        ready_ones = []
        for path, before in list(self._incoming.items()):
            try:
                data = path.stat()
                now = (data.st_size, data.st_mtime_ns)
                if now != before:
                    self._incoming[path] = now
                    continue
                with path.open("rb"):
                    pass
            except FileNotFoundError:
                del self._incoming[path]
                continue
            except OSError:
                continue
            ready_ones.append(path)
        if ready_ones and self.queue is None:
            for path in ready_ones:
                del self._incoming[path]
            self._convert(ready_ones)
        if not self._incoming:
            self._clock.stop()

    def _convert(self, paths: list[Path]) -> None:
        formats = {str(Path(wf["folder"])): wf.get("target_format") for wf in self.config.watch_folders if wf.get("active", True)}
        output = self.config.output_folder.strip()
        if output:
            try:
                Path(output).mkdir(parents=True, exist_ok=True)
            except (OSError, ValueError):
                pass
        requests: list[Request] = []
        used_ones: set[Path] = set()
        for source in sorted(paths):
            origin = format_of(source)
            a = next((f for f in Format if f.value == formats.get(str(source.parent))), None)
            if origin is None or a is None or a not in TARGETS_BY_SOURCE.get(origin, []):
                continue
            base = Path(output) if output else source.parent
            target = base / f"{source.stem}.{a.value}"
            counter = 2
            while target in used_ones:
                target = base / f"{source.stem}_{counter}.{a.value}"
                counter += 1
            if target.exists() and self.config.confirm_overwrite:
                continue
            used_ones.add(target)
            requests.append(Request(source, target, origin, a))
        if not requests:
            return
        from .queue import ConversionQueue

        self.notice.emit(f"Watch: converting {len(requests)} file(s)...")
        self.queue = ConversionQueue(requests, copy.deepcopy(self.config), self)
        self.queue.file_finished.connect(self._done)
        self.queue.finished.connect(self._completed)
        self.queue.start()

    def _done(self, _index: int, result: Result, request: Request) -> None:
        self.config.add_history(
            request.source, request.target, request.source_format.value, request.target_format.value,
            result.ok, result.error, save=False,
        )
        self.notice.emit(f"Done: {request.target.name}" if result.ok else f"Error in {request.source.name}: {result.error}")

    def _completed(self) -> None:
        self.queue.deleteLater()
        self.queue = None
        try:
            self.config.save()
        except OSError:
            pass
        self.history_changed.emit()

    def wait(self) -> bool:
        return self.queue is None or self.queue.wait(3000)
