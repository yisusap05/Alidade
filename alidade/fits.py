from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from .actions import Action, ActionResult, Work, _free, actions_for, available_engines, downloads
from .config import Config
from .kinds import TARGETS_BY_SOURCE, Format, format_of
from .processes import Cancelled, ConversionError

SIZES = (0, 25, 10, 5, 2, 1)
USUAL = (Format.PDF, Format.JPG, Format.PNG, Format.DOCX, Format.XLSX, Format.MP4, Format.MP3)
NAMES = {Format.DOCX: "Word", Format.XLSX: "Excel", Format.PPTX: "PowerPoint"}
_FIRST = (Format.JPG, Format.PNG, Format.WEBP, Format.PDF)
_HEAVY = {Format.PNG, Format.BMP, Format.TIFF}
_REACHABLE = {t for targets in TARGETS_BY_SOURCE.values() for t in targets}
_PICTURES = {Format.JPG, Format.PNG, Format.WEBP, Format.HEIC, Format.AVIF, Format.BMP, Format.TIFF, Format.GIF, Format.RAW, Format.PSD, Format.SVG}


def _format(path: Path | str) -> Format | None:
    fmt = format_of(path)
    return Format.JPG if fmt == Format.JPEG else fmt


def name(fmt: Format) -> str:
    return NAMES.get(fmt, fmt.value.upper())


def formats(takes: tuple[str, ...]) -> list[Format]:
    known = list(dict.fromkeys(f for e in takes if (f := _format(f".{e}")) in _REACHABLE))
    return sorted(known, key=lambda f: USUAL.index(f) if f in USUAL else len(USUAL))


def _is_one(path: Path, takes: tuple[str, ...], want: Format | None) -> bool:
    fmt = _format(path)
    if want is not None:
        return fmt == want
    return not takes or path.suffix[1:].lower() in takes or fmt is not None and fmt in formats(takes)


def can(path: Path, takes: tuple[str, ...], want: Format | None) -> bool:
    if _is_one(path, takes, want):
        return format_of(path) is not None
    fmt = format_of(path)
    return fmt is not None and any(t in TARGETS_BY_SOURCE.get(fmt, []) for t in ([want] if want else formats(takes)))


def target_of(path: Path, takes: tuple[str, ...], want: Format | None) -> Format | None:
    if _is_one(path, takes, want) or not can(path, takes, want):
        return None
    fmt = format_of(path)
    order = _FIRST if fmt in _PICTURES else (Format.PDF,)
    options = [t for t in ([want] if want else formats(takes)) if t in TARGETS_BY_SOURCE[fmt]]
    return min(options, key=lambda t: order.index(t) if t in order else len(order))


def _shortcuts() -> list[Path]:
    import pythoncom
    from win32com.shell import shell

    folder = Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Recent"
    try:
        links = sorted(folder.glob("*.lnk"), key=lambda p: -p.stat().st_mtime)[:120]
    except OSError:
        return []
    output = []
    pythoncom.CoInitialize()
    try:
        for link in links:
            try:
                read = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
                read.QueryInterface(pythoncom.IID_IPersistFile).Load(str(link))
                output.append(Path(read.GetPath(0)[0]))
            except (pythoncom.com_error, OSError):
                continue
    finally:
        read = None
        pythoncom.CoUninitialize()
    return output


def recent(folder: str = "", most: int = 150) -> list[Path]:
    found: dict[str, tuple[float, Path]] = {}

    def see(path: Path) -> None:
        try:
            info = path.stat()
        except (OSError, ValueError):
            return
        if path.is_file() and not path.name.startswith(("~$", ".")) and format_of(path) is not None:
            found.setdefault(os.path.normcase(path), (info.st_mtime, path))

    for path in _shortcuts():
        if path.name:
            see(path)
    for place in {Path(folder)} if folder else set():
        _look_in(place, see)
    for place in (downloads(), Path.home() / "Desktop", Path.home() / "Documents"):
        _look_in(place, see)
    return [p for _when, p in sorted(found.values(), key=lambda pair: -pair[0])[:most]]


def _look_in(place: Path, see: Callable[[Path], None]) -> None:
    try:
        for n, path in enumerate(place.iterdir()):
            if n > 2000:
                break
            see(path)
    except OSError:
        pass


class Fitting:
    def __init__(self, paths: list[Path], takes: tuple[str, ...], want: Format | None, limit: float, config: Config,
                 on_progress_step: Callable[[float], None] = lambda _f: None) -> None:
        self.paths, self.takes, self.want, self.limit, self.config = paths, takes, want, limit * 1_000_000, config
        self.done: list[tuple[Action, ActionResult]] = []
        self._tell = on_progress_step
        self._work: Work | None = None
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True
        if self._work is not None:
            self._work.cancel()

    def run_it(self) -> list[Path]:
        output: list[Path] = []
        for n, path in enumerate(self.paths):
            output += self._one(path, n)
        return output

    def _one(self, path: Path, n: int) -> list[Path]:
        made = [path]
        heavy = self.limit and path.stat().st_size > self.limit and format_of(path) in _HEAVY and self.want is None and Format.JPG in formats(self.takes)
        if heavy or not _is_one(path, self.takes, self.want):
            result = self._run(self._conversion(path, Format.JPG if heavy else None), path, n, 0.0)
            made = sorted(p for p in result.iterdir() if p.is_file()) if result.is_dir() else [self._as_they_call_it(result)]
        if self.limit:
            made = [self._smaller(p, n, p != path) for p in made]
        return made

    def _run(self, action: Action, path: Path, n: int, start: float) -> Path:
        if self._cancelled:
            raise Cancelled
        self._work = Work(action, None, [path], self.config, lambda f, _d, _t: self._tell((n + start + f / 2) / len(self.paths)))
        if self._cancelled:
            self._work.cancel()
        result = self._work.run_it()
        if result.cancelled:
            raise Cancelled
        self.done.append((action, result))
        if result.errors:
            raise ConversionError(result.errors[0][1])
        return result.outputs[0][1]

    def _conversion(self, path: Path, target: Format | None = None) -> Action:
        target = target or target_of(path, self.takes, self.want)
        if target is None:
            options = [self.want] if self.want else formats(self.takes)[:4]
            raise ConversionError(f"{path.name} can't become {' or '.join(map(name, options)) or 'what this window takes'}.")
        action = next((a for a in actions_for([path], self.config) if a.group == "fmt" and a.ext == target.value), None)
        if action is None:
            raise ConversionError(f"{path.suffix[1:].upper()} to {name(target)} is turned off in Settings.")
        if action.engine_missing:
            raise ConversionError(f"It needs {action.engine.capitalize()}. Install it in Settings → Engines.")
        return action

    def _as_they_call_it(self, path: Path) -> Path:
        if not self.takes or path.suffix[1:].lower() in self.takes:
            return path
        other = next((e for e in self.takes if _format(f".{e}") == _format(path)), None)
        return path.rename(_free(path.with_suffix(f".{other}"), False)) if other else path

    def _smaller(self, path: Path, n: int, is_mine: bool) -> Path:
        if path.stat().st_size <= self.limit:
            return path
        from .phrases import as_action

        text = f"{self.limit / 1_000_000:g} MB"
        action = as_action(f"under {text}", [path], self.config, available_engines(self.config))
        if action is None:
            raise ConversionError(f"{path.name} is {path.stat().st_size / 1e6:.1f} MB, and that kind of file can't be shrunk to {text}.")
        result = self._run(replace(action, suffix=f" (under {text})"), path, n, 0.5)
        if result.stat().st_size > self.limit:
            raise ConversionError(f"{path.name} doesn't get under {text}. The smallest it got is {result.stat().st_size / 1e6:.1f} MB: {result.name}")
        if is_mine:
            path.unlink(missing_ok=True)
        return result
