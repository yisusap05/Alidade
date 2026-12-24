from __future__ import annotations

import copy
import hashlib
import json
import locale
import os
import re
import shutil
import threading
import uuid
from collections import defaultdict
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field, fields
from datetime import date
from pathlib import Path

from .config import APP_DIR, Config, write_whole
from .kinds import DRAWING_FORMATS, IMAGE_FORMATS, TARGETS_BY_SOURCE, Format, Request, format_of
from .processes import Cancelled, ConversionError, Task, explain

FOLDER = APP_DIR / "binders"
PAPERS = {"letter": ("Letter", 612, 792), "a4": ("A4", 595, 842), "legal": ("Legal", 612, 1008)}
INKS = {"ink": ("Ink", "#1b1b1d"), "navy": ("Navy", "#1c3557"), "wine": ("Wine", "#6b1f33"), "forest": ("Forest", "#1f4a38"), "bronze": ("Bronze", "#8a6a2f")}
SIZES = (0, 5, 10, 20, 25, 50)
MAXIMUM_FILES = 500

WORDS = {
    "en": {"name": "English", "contents": "Contents", "by": "Prepared by", "for": "Prepared for", "date": "Date", "section": "Section",
           "drawings": "Drawings", "calculations": "Calculations", "documents": "Documents", "photos": "Photos",
           "months": "January February March April May June July August September October November December", "day": "{month} {day}, {year}"},
    "es": {"name": "Español", "contents": "Contenido", "by": "Preparado por", "for": "Preparado para", "date": "Fecha", "section": "Sección",
           "drawings": "Planos", "calculations": "Cálculos", "documents": "Documentos", "photos": "Fotos",
           "months": "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre", "day": "{day} de {month} de {year}"},
    "fr": {"name": "Français", "contents": "Sommaire", "by": "Préparé par", "for": "Préparé pour", "date": "Date", "section": "Section",
           "drawings": "Plans", "calculations": "Calculs", "documents": "Documents", "photos": "Photos",
           "months": "janvier février mars avril mai juin juillet août septembre octobre novembre décembre", "day": "{day} {month} {year}"},
    "pt": {"name": "Português", "contents": "Sumário", "by": "Preparado por", "for": "Preparado para", "date": "Data", "section": "Seção",
           "drawings": "Desenhos", "calculations": "Cálculos", "documents": "Documentos", "photos": "Fotos",
           "months": "janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro", "day": "{day} de {month} de {year}"},
    "de": {"name": "Deutsch", "contents": "Inhalt", "by": "Erstellt von", "for": "Erstellt für", "date": "Datum", "section": "Abschnitt",
           "drawings": "Pläne", "calculations": "Berechnungen", "documents": "Dokumente", "photos": "Fotos",
           "months": "Januar Februar März April Mai Juni Juli August September Oktober November Dezember", "day": "{day}. {month} {year}"},
    "it": {"name": "Italiano", "contents": "Indice", "by": "Preparato da", "for": "Preparato per", "date": "Data", "section": "Sezione",
           "drawings": "Disegni", "calculations": "Calcoli", "documents": "Documenti", "photos": "Foto",
           "months": "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre", "day": "{day} {month} {year}"},
}


def _language() -> str:
    code = (locale.getlocale()[0] or "").lower()
    return next((k for k, name in (("es", "spanish"), ("fr", "french"), ("pt", "portuguese"), ("de", "german"), ("it", "italian"))
                 if code.startswith((f"{k}_", name))), "en")


def _american() -> bool:
    import ctypes

    text = ctypes.create_unicode_buffer(8)
    ctypes.windll.kernel32.GetLocaleInfoEx(None, 0x100A, text, 8)
    return text.value in ("1", "5")


@dataclass
class Item:
    path: str
    title: str = ""
    pages: str = ""
    stamp: list = field(default_factory=list)

    @property
    def shown(self) -> str:
        return self.title.strip() or Path(self.path).stem


@dataclass
class Group:
    name: str
    items: list[Item] = field(default_factory=list)


@dataclass
class Binder:
    id: str = ""
    title: str = "New binder"
    subtitle: str = ""
    by: str = ""
    whom: str = ""
    date: str = ""
    logo: str = ""
    signature: str = ""
    cover: bool = True
    contents: bool = True
    dividers: bool = True
    numbers: bool = True
    paper: str = "a4"
    ink: str = "ink"
    language: str = "en"
    limit: int = 0
    output: str = ""
    auto: bool = False
    made: str = ""
    groups: list[Group] = field(default_factory=list)

    @property
    def folder(self) -> Path:
        return FOLDER / self.id

    @property
    def items(self) -> list[Item]:
        return [i for g in self.groups for i in g.items]

    @property
    def words(self) -> dict[str, str]:
        return WORDS.get(self.language, WORDS["en"])


def new_one(title: str = "New binder") -> Binder:
    return Binder(id=uuid.uuid4().hex[:12], title=title, language=_language(), paper="letter" if _american() else "a4")


def save(binder: Binder) -> None:
    write_whole(binder.folder / "binder.json", json.dumps(asdict(binder), ensure_ascii=False, indent=1))


def _read(path: Path) -> Binder:
    data = json.loads(path.read_text(encoding="utf-8"))
    plain = Binder()
    values = {f.name: data[f.name] for f in fields(Binder) if f.name != "groups" and type(data.get(f.name)) is type(getattr(plain, f.name))}
    binder = Binder(**values)
    binder.id = path.parent.name
    binder.paper = binder.paper if binder.paper in PAPERS else "a4"
    binder.ink = binder.ink if binder.ink in INKS else "ink"
    binder.language = binder.language if binder.language in WORDS else "en"
    for g in data.get("groups", []):
        items = [Item(str(i["path"]), str(i.get("title", "")), str(i.get("pages", "")), i["stamp"] if isinstance(i.get("stamp"), list) else [])
                 for i in g.get("items", []) if isinstance(i, dict) and i.get("path")]
        binder.groups.append(Group(str(g.get("name", "")), items))
    return binder


def load_all() -> list[Binder]:
    output = []
    for path in FOLDER.glob("*/binder.json"):
        try:
            output.append((path.stat().st_mtime, _read(path)))
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            continue
    return [b for _when, b in sorted(output, key=lambda pair: -pair[0])]


def delete(binder: Binder) -> None:
    if binder.id and binder.folder.parent == FOLDER:
        shutil.rmtree(binder.folder, ignore_errors=True)


def duplicate(binder: Binder) -> Binder:
    twin = copy.deepcopy(binder)
    twin.id, twin.title, twin.output, twin.made, twin.auto = uuid.uuid4().hex[:12], f"{binder.title} (2)", "", "", False
    for item in twin.items:
        item.stamp = []
    save(twin)
    for name in ("logo", "signature"):
        if (origin := binder.folder / (getattr(binder, name) or "-")).is_file():
            shutil.copyfile(origin, twin.folder / origin.name)
    return twin


def keep_picture(binder: Binder, name: str, source: Path) -> None:
    from .tools import image, signature

    picture = image.open_item(source)
    if name == "signature":
        picture = signature.prepare(picture)
    picture.thumbnail((1600, 1600))
    binder.folder.mkdir(parents=True, exist_ok=True)
    picture.convert("RGBA").save(binder.folder / f"{name}.png")
    setattr(binder, name, f"{name}.png")


def fits(path: Path) -> bool:
    fmt = format_of(path)
    return fmt == Format.PDF or fmt is not None and Format.PDF in TARGETS_BY_SOURCE.get(fmt, [])


def kind_of(path: Path) -> str:
    fmt = format_of(path)
    if fmt in DRAWING_FORMATS or fmt == Format.PDF and _is_big(path):
        return "drawings"
    if fmt in (Format.MCDX, Format.XLSX, Format.XLS, Format.ODS, Format.CSV):
        return "calculations"
    return "photos" if fmt in IMAGE_FORMATS and fmt != Format.SVG else "documents"


def _is_big(path: Path) -> bool:
    import pymupdf

    try:
        with pymupdf.open(path) as document:
            return not document.needs_pass and max(document[0].rect[2:]) > 1100
    except Exception:
        return False


def needs(path: Path, config: Config, available: set[str]) -> str:
    from .converters import office_program, resolve_it

    fmt = format_of(path)
    if fmt is None or fmt == Format.PDF or (route := resolve_it(fmt, Format.PDF)) is None:
        return ""
    engine = route[0]
    return "" if engine in available or engine == "libreoffice" and office_program(fmt, Format.PDF) else engine


def _natural(path: Path) -> list:
    return [(0, int(p), "") if p.isdigit() else (1, 0, p.lower()) for p in re.split(r"(\d+)", path.name) if p]


def _inside(folder: Path) -> Iterator[tuple[Path, list[Path]]]:
    try:
        everything = sorted(folder.iterdir(), key=_natural)
    except OSError:
        return
    if good := [p for p in everything if p.is_file() and not p.name.startswith(("~$", ".")) and fits(p)]:
        yield folder, good
    for p in everything:
        if p.is_dir() and not p.is_symlink() and not p.name.startswith("."):
            yield from _inside(p)


def add(binder: Binder, paths: list[Path], group: Group | None = None) -> tuple[int, list[str]]:
    here = {os.path.normcase(i.path) for i in binder.items}
    count, left_out = 0, []

    def put(name: str, path: Path, where: Group | None = None) -> None:
        nonlocal count
        if os.path.normcase(path) in here or len(here) >= MAXIMUM_FILES:
            return
        if where is None:
            where = next((g for g in binder.groups if g.name.casefold() == name.casefold()), None)
        if where is None:
            where = Group(name)
            binder.groups.append(where)
        here.add(os.path.normcase(path))
        where.items.append(Item(str(path)))
        count += 1

    for path in paths:
        if path.is_dir():
            for folder, files in _inside(path):
                for file in files:
                    put(folder.name, file)
        elif fits(path):
            put(binder.words[kind_of(path)], path, group)
        else:
            left_out.append(path.name)
    return count, left_out


def keep_copy(binder: Binder, path: Path) -> Path:
    folder = binder.folder / "files" / uuid.uuid4().hex[:8]
    folder.mkdir(parents=True)
    return Path(shutil.copy2(path, folder / path.name))


def _fingerprint(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha1").hexdigest()


def _stamp(path: Path) -> list:
    info = path.stat()
    return [info.st_mtime_ns, info.st_size, _fingerprint(path)]


def state_of(item: Item) -> str:
    path = Path(item.path)
    try:
        info = path.stat()
    except OSError:
        return "missing"
    if len(item.stamp) != 3:
        return "new"
    if info.st_size != item.stamp[1]:
        return "changed"
    if info.st_mtime_ns == item.stamp[0]:
        return "same"
    try:
        if _fingerprint(path) != item.stamp[2]:
            return "changed"
        item.stamp[0] = info.st_mtime_ns
        return "same"
    except OSError:
        return "changed"


def _recipe_of(binder: Binder) -> str:
    data = asdict(binder)
    for name in ("output", "made", "id", "auto"):
        del data[name]
    for g in data["groups"]:
        for i in g["items"]:
            del i["stamp"]
    for name in ("logo", "signature"):
        picture = binder.folder / (data[name] or "-")
        data[name] = _fingerprint(picture) if picture.is_file() else ""
    return hashlib.sha1(json.dumps(data, sort_keys=True).encode()).hexdigest()


def take_in(binder: Binder, done: Binder) -> None:
    binder.made, binder.output = done.made, done.output
    stamps = {(os.path.normcase(i.path), i.pages): i.stamp for i in done.items}
    for item in binder.items:
        item.stamp = stamps.get((os.path.normcase(item.path), item.pages), item.stamp)


def outdated(binder: Binder, states: list[str]) -> bool:
    return not binder.made or binder.made != _recipe_of(binder) or any(s != "same" for s in states) or not Path(binder.output).is_file()


def which_pages(text: str, total: int) -> list[int]:
    if not text.strip():
        return list(range(total))
    output: list[int] = []
    for part in re.split(r"[,;\s]+", re.sub(r"\s*[-–]\s*", "-", text.strip())):
        found = re.fullmatch(r"(\d*)-(\d*)|(\d+)", part)
        if not found or part == "-":
            raise ValueError(text)
        first = int(found[3] or found[1] or 1)
        last = int(found[3] or found[2] or total)
        if first < 1 or last < first:
            raise ValueError(text)
        output += [n - 1 for n in range(first, min(last, total) + 1)]
    if not output:
        raise ValueError(text)
    return output


class Troubles(ConversionError):
    def __init__(self, which: list[tuple[Item, str]]) -> None:
        super().__init__("\n".join(reason for _item, reason in which))
        self.which = which


class Making:
    def __init__(self, binder: Binder, config: Config, on_progress_step: Callable[[float, str], None] | None = None) -> None:
        self.binder = binder
        self.config = config
        self._on_progress_step = on_progress_step
        self._tasks = [Task() for _ in binder.items]
        self._main = Task()
        self._turns: defaultdict[Path, threading.Lock] = defaultdict(threading.Lock)
        self._lock = threading.Lock()

    def cancel(self) -> None:
        for task in (self._main, *self._tasks):
            task.cancel()

    def _tell(self, fraction: float, text: str) -> None:
        self._main.verify()
        if self._on_progress_step is not None:
            self._on_progress_step(fraction, text)

    def run_it(self, target: Path) -> Path:
        binder = self.binder
        items = binder.items
        if not items:
            raise ConversionError("Add some files first.")
        if any(os.path.normcase(i.path) == os.path.normcase(target) for i in items):
            raise ConversionError(f"{target.name} is one of the files in this binder. Choose another name for the PDF.")
        recipe = _recipe_of(binder)
        ready = binder.folder / "ready"
        ready.mkdir(parents=True, exist_ok=True)
        done: dict[int, Path] = {}
        stamps: dict[int, list] = {}
        reasons: dict[int, str] = {}
        count = 0

        def one(n: int) -> None:
            path = Path(items[n].path)
            with self._tasks[n] as task:
                task.verify()
                stamps[n] = _stamp(path)
                done[n] = self._as_pdf(path, stamps[n][2], ready)

        self._tell(0, "Reading the files")
        with ThreadPoolExecutor(8, thread_name_prefix="binder") as group:
            left = {group.submit(one, n): n for n in range(len(items))}
            for future in as_completed(list(left)):
                n = left.pop(future)
                try:
                    future.result()
                except Cancelled:
                    self.cancel()
                except Exception as e:
                    reasons[n] = explain(e, Path(items[n].path))
                count += 1
                if not self._main.was_cancelled:
                    slow = Path(items[min(left.values())].path).name if left else ""
                    self._tell(0.8 * count / len(items), f"{count} of {len(items)} files ready" + (f". Waiting for {slow}" if slow else ""))
        troubles = [(items[n], reasons[n]) for n in sorted(reasons)]
        self._main.verify()
        if troubles:
            raise Troubles(troubles)
        with self._main:
            self._tell(0.82, "Putting the pages together")
            draft = target.with_name(f".alidade-{uuid.uuid4().hex[:8]}.pdf")
            try:
                compose(binder, [done[n] for n in range(len(items))], draft, self._tell)
                self._fit(draft)
                self._main.verify()
                try:
                    os.replace(draft, target)
                except PermissionError as e:
                    raise ConversionError(f"{target.name} is open in another program. Close it there and try again.") from e
            finally:
                draft.unlink(missing_ok=True)
        for n, item in enumerate(items):
            item.stamp = stamps[n]
        binder.made, binder.output = recipe, str(target)
        used = {p.name for p in done.values()}
        for old in ready.iterdir():
            if old.name not in used:
                old.unlink(missing_ok=True)
        return target

    def _as_pdf(self, path: Path, fingerprint: str, ready: Path) -> Path:
        fmt = format_of(path)
        if fmt is None or not fits(path):
            raise ConversionError(f"{path.name} can't be turned into pages.")
        output = ready / f"{fingerprint}-{fmt.value}.pdf"
        with self._lock:
            turn = self._turns[output]
        with turn:
            if not output.is_file():
                self._convert(path, fmt, output)
        return output

    def _convert(self, path: Path, fmt: Format, output: Path) -> None:
        from .converters import convert

        partial = output.parent / f"{uuid.uuid4().hex}.pdf"
        try:
            if fmt == Format.PDF:
                shutil.copyfile(path, partial)
            else:
                result = convert(Request(path, partial, fmt, Format.PDF), self.config)
                if not result.ok:
                    raise ConversionError(result.error or f"{path.name} couldn't be converted.")
            os.replace(partial, output)
        finally:
            partial.unlink(missing_ok=True)

    def _fit(self, draft: Path) -> None:
        limit = self.binder.limit * 1_000_000
        if not limit or draft.stat().st_size <= limit:
            return
        from .tools.pdf import compress

        self._tell(0.93, f"Making it fit in {self.binder.limit} MB")
        smaller = draft.with_name(f"{draft.stem}-s.pdf")
        try:
            compress(draft, smaller, max_bytes=limit)
            os.replace(smaller, draft)
        except ConversionError as e:
            raise ConversionError(f"It doesn't fit in {self.binder.limit} MB. {e}") from e
        finally:
            smaller.unlink(missing_ok=True)


def written_date(binder: Binder) -> str:
    if binder.date.strip():
        return binder.date.strip()
    today, w = date.today(), binder.words
    return w["day"].format(day=today.day, month=w["months"].split()[today.month - 1], year=today.year)


class _Pen:
    def __init__(self, ink: str) -> None:
        import pymupdf

        self.mu = pymupdf
        folder = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Fonts"
        self.fonts = {}
        for key, name, spare in (("title", "georgia.ttf", "tiro"), ("text", "segoeui.ttf", "helv"), ("strong", "segoeuib.ttf", "hebo")):
            self.fonts[key] = pymupdf.Font(fontfile=str(folder / name)) if (folder / name).is_file() else pymupdf.Font(spare)
        self.ink = tuple(int(ink[i : i + 2], 16) / 255 for i in (1, 3, 5))
        self.gray = (0.42, 0.42, 0.44)

    def width(self, text: str, size: float, font: str = "text") -> float:
        return self.fonts[font].text_length(text, size)

    def cut(self, text: str, size: float, room: float, font: str = "text") -> str:
        text = " ".join(text.split())
        if self.width(text, size, font) <= room:
            return text
        fits, too_many = 0, len(text)
        while too_many - fits > 1:
            half = (fits + too_many) // 2
            if self.width(f"{text[:half]}…", size, font) <= room:
                fits = half
            else:
                too_many = half
        return f"{text[:fits].rstrip()}…"

    def lines(self, text: str, size: float, room: float, font: str, most: int) -> list[str]:
        output, current = [], ""
        for word in text.split():
            attempt = f"{current} {word}".strip()
            if self.width(attempt, size, font) <= room:
                current = attempt
                continue
            if current:
                output.append(current)
            current = self.cut(word, size, room, font)
        output += [current] if current else []
        if len(output) > most:
            output = [*output[: most - 1], self.cut(" ".join(output[most - 1 :]), size, room, font)]
        return output

    def write(self, page, x: float, y: float, text: str, size: float, font: str = "text", color=None, right: bool = False) -> None:
        if not text:
            return
        writer = self.mu.TextWriter(page.rect)
        writer.append((x - self.width(text, size, font) if right else x, y), text, font=self.fonts[font], fontsize=size)
        writer.write_text(page, color=color or (0.1, 0.1, 0.11))

    def rule(self, page, x: float, y: float, width: float, thick: float = 0.7, color=None) -> None:
        page.draw_line((x, y), (x + width, y), color=color or (0.78, 0.78, 0.79), width=thick)


_MARGIN = 64


def _cover(document, binder: Binder, pen: _Pen, w: float, h: float) -> None:
    page = document.new_page(width=w, height=h)
    page.draw_rect((0, 0, 14, h), color=None, fill=pen.ink)
    left, room = _MARGIN + 10, w - 2 * _MARGIN - 10
    logo = binder.folder / (binder.logo or "-")
    if logo.is_file():
        import pymupdf

        shape = pymupdf.Pixmap(str(logo))
        scale = min(210 / shape.width, 84 / shape.height)
        page.insert_image((left, 62, left + shape.width * scale, 62 + shape.height * scale), filename=str(logo))
    y = h * 0.36
    size = next((s for s in (42, 36, 31) if len(pen.lines(binder.title, s, room, "title", 9)) <= 3), 27)
    for line in pen.lines(binder.title, size, room, "title", 5):
        pen.write(page, left, y, line, size, "title", pen.ink)
        y += size * 1.2
    y += 4
    page.draw_rect((left, y - size * 0.55, left + 62, y - size * 0.55 + 2.4), color=None, fill=pen.ink)
    y += 14
    for line in pen.lines(binder.subtitle, 16, room, "text", 4):
        pen.write(page, left, y, line, 16, color=pen.gray)
        y += 23
    blocks = [(binder.words[k], v) for k, v in (("by", binder.by), ("for", binder.whom), ("date", written_date(binder))) if v.strip()]
    base, column = h - 118, room / 3
    signature = binder.folder / (binder.signature or "-")
    if signature.is_file():
        import pymupdf

        shape = pymupdf.Pixmap(str(signature))
        scale = min((column - 14) / shape.width, 62 / shape.height)
        page.insert_image((left, base - 22 - shape.height * scale, left + shape.width * scale, base - 22), filename=str(signature))
    pen.rule(page, left, base - 16, room)
    for n, (name, value) in enumerate(blocks):
        x = left + n * column
        pen.write(page, x, base, name.upper(), 7.5, "strong", pen.gray)
        for i, line in enumerate(pen.lines(value, 11, column - 12, "text", 3)):
            pen.write(page, x, base + 17 + i * 14.5, line, 11)


def _contents_pages(binder: Binder, h: float) -> list[list[tuple[int, int]]]:
    pages, current, y = [], [], 150.0
    for g, group in enumerate(binder.groups):
        if not group.items:
            continue
        for i in range(-1, len(group.items)):
            tall = 40 if i < 0 else 21
            if y + tall + (21 if i < 0 else 0) > h - 74:
                pages.append(current)
                current, y = [], 92.0
            current.append((g, i))
            y += tall
    return [*pages, current]


def _contents(document, binder: Binder, pen: _Pen, layout, where: dict[tuple[int, int], int], first: int, w: float, h: float) -> None:
    left, right = _MARGIN, w - _MARGIN
    for n, entries in enumerate(layout):
        page = document[first + n]
        y = 92.0
        if n == 0:
            pen.write(page, left, 100, binder.words["contents"], 28, "title", pen.ink)
            y = 150.0
        for g, i in entries:
            section = i < 0
            tall = 40 if section else 21
            group = binder.groups[g]
            target = where[g, i]
            number = str(target + 1)
            size, font, x = (12.5, "strong", left) if section else (10.5, "text", left + 16)
            line = y + (26 if section else 14)
            text = pen.cut(group.name if section else group.items[i].shown, size, right - x - 46, font)
            pen.write(page, x, line, text, size, font, pen.ink if section else None)
            pen.write(page, right, line, number, size, font, pen.ink if section else None, right=True)
            start, stop = x + pen.width(text, size, font) + 6, right - pen.width(number, size, font) - 6
            if stop > start and not section:
                page.draw_line((start, line - 2), (stop, line - 2), color=(0.7, 0.7, 0.72), width=0.6, dashes="[0.6 3] 0")
            if section:
                pen.rule(page, left, line + 6, right - left)
            page.insert_link({"kind": pen.mu.LINK_GOTO, "from": pen.mu.Rect(x, y + (8 if section else 1), right, y + tall), "page": target, "to": pen.mu.Point(0, 0)})
            y += tall


def _divider(document, binder: Binder, pen: _Pen, position: int, group: Group, w: float, h: float) -> None:
    page = document.new_page(width=w, height=h)
    page.draw_rect((0, 0, 14, h), color=None, fill=pen.ink)
    left, room = _MARGIN + 10, w - 2 * _MARGIN - 10
    y = h * 0.36
    pen.write(page, left, y - 44, f"{binder.words['section']} {position}".upper(), 9, "strong", pen.gray)
    for line in pen.lines(group.name, 34, room, "title", 4):
        pen.write(page, left, y, line, 34, "title", pen.ink)
        y += 41
    pen.rule(page, left, y - 14, room)
    y += 14
    shown = int((h - 90 - y) // 20)
    for item in group.items[: shown if len(group.items) <= shown else shown - 1]:
        pen.write(page, left, y, pen.cut(item.shown, 11, room), 11, color=pen.gray)
        y += 20
    if len(group.items) > shown:
        pen.write(page, left, y, f"+ {len(group.items) - shown + 1}", 11, color=pen.gray)


def _place_pictures(document, source, pages: list[int], w: float, h: float) -> None:
    for n in pages:
        box = source[n].rect
        wide = box.width > box.height
        pw, ph = (h, w) if wide else (w, h)
        page = document.new_page(width=pw, height=ph)
        room = page.rect + (36, 36, -36, -44)
        page.show_pdf_page(room, source, n)


def compose(binder: Binder, parts: list[Path], target: Path, tell: Callable[[float, str], None] = lambda _f, _t: None) -> Path:
    import pymupdf

    from .tools.pdf import _open_pdf

    _name, w, h = PAPERS[binder.paper]
    pen = _Pen(INKS[binder.ink][1])
    where: dict[tuple[int, int], int] = {}
    index: list[list] = []
    with pymupdf.open() as document:
        if binder.cover:
            _cover(document, binder, pen, w, h)
            index.append([1, " ".join(binder.title.split()) or "—", 1])
        layout = _contents_pages(binder, h) if binder.contents else []
        first = document.page_count
        for _ in layout:
            document.new_page(width=w, height=h)
        if layout:
            index.append([1, binder.words["contents"], first + 1])
        n = position = 0
        for g, group in enumerate(binder.groups):
            if not group.items:
                continue
            position += 1
            where[g, -1] = document.page_count
            if binder.dividers:
                _divider(document, binder, pen, position, group, w, h)
            index.append([1, group.name or "—", where[g, -1] + 1])
            for i, item in enumerate(group.items):
                where[g, i] = document.page_count
                index.append([2, item.shown, document.page_count + 1])
                try:
                    part = _open_pdf(parts[n])
                except ConversionError as e:
                    raise ConversionError(str(e).replace(parts[n].name, Path(item.path).name)) from e
                with part:
                    try:
                        pages = which_pages(item.pages, part.page_count)
                    except ValueError as e:
                        raise ConversionError(f"{Path(item.path).name} has {part.page_count} pages, and “{item.pages}” isn't among them.") from e
                    fmt = format_of(item.path)
                    if fmt in IMAGE_FORMATS and fmt != Format.SVG:
                        _place_pictures(document, part, pages, w, h)
                    else:
                        part.bake(annots=False, widgets=True)
                        if pages == list(range(part.page_count)):
                            document.insert_pdf(part)
                        else:
                            for p in pages:
                                document.insert_pdf(part, from_page=p, to_page=p)
                n += 1
                tell(0.82 + 0.08 * n / len(parts), "Putting the pages together")
        if layout:
            _contents(document, binder, pen, layout, where, first, w, h)
        if binder.numbers:
            _numbers(document, pen, 1 if binder.cover else 0)
        document.set_toc(index)
        document.set_metadata({"title": binder.title, "author": binder.by, "subject": binder.subtitle, "producer": "Alidade", "creator": "Alidade"})
        tell(0.91, "Saving")
        try:
            document.subset_fonts()
        except Exception:
            pass
        document.save(str(target), garbage=3, deflate=True)
    return target


def _numbers(document, pen: _Pen, skip: int) -> None:
    total = document.page_count
    for n in range(skip, total):
        page = document[n]
        if page.rotation:
            page.remove_rotation()
        page.wrap_contents()
        box = page.rect
        scale = max(1.0, min(4.0, min(box.width, box.height) / 612))
        text, size = f"{n + 1} / {total}", 8.5 * scale
        point = (box.x1 - 24 * scale - pen.width(text, size), box.y1 - 17 * scale)
        halo = pen.mu.TextWriter(box)
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (-0.7, -0.7), (0.7, 0.7), (-0.7, 0.7), (0.7, -0.7)):
            halo.append((point[0] + dx * scale, point[1] + dy * scale), text, font=pen.fonts["text"], fontsize=size)
        halo.write_text(page, color=(1, 1, 1))
        pen.write(page, *point, text, size, color=(0.3, 0.3, 0.32))


def cover_picture(binder: Binder, width: int):
    import pymupdf

    _name, w, h = PAPERS[binder.paper]
    with pymupdf.open() as document:
        _cover(document, binder, _Pen(INKS[binder.ink][1]), w, h)
        return document[0].get_pixmap(matrix=pymupdf.Matrix(width / w, width / w), alpha=False)
