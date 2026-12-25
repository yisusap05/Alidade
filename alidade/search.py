from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
import tempfile
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from .config import APP_DIR, write_whole
from .kinds import DRAWING_FORMATS, IMAGE_FORMATS, format_of
from .processes import in_the_cloud
from .tools import reading

INDEX = APP_DIR / "search.db"
CHOICES = APP_DIR / "search.json"
KINDS = {
    "PDF": {"pdf"},
    "Documents": {"docx", "doc", "docm", "odt", "rtf", "txt", "md", "epub", "mobi", "html", "htm", "tex", "mcdx", "eml", "msg"},
    "Sheets": {"xlsx", "xls", "xlsm", "ods", "csv", "tsv"},
    "Slides": {"pptx", "ppt", "pptm", "odp"},
    "Photos": {f.value for f in IMAGE_FORMATS} | {"jpeg", "tif"},
    "Drawings": {f.value for f in DRAWING_FORMATS} | {"dwfx", "dwf"},
}
_VERSION = 1
_ROOM = 100_000
_SKIPPED = {"node_modules", "__pycache__", "venv", "site-packages", "appdata", "$recycle.bin", "system volume information"}
_HIDDEN = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM
_MOST_FILES = 400_000
_TOO_LONG = 120
_TOGETHER = 12
_SMALLEST_PICTURE = 20_000
_SCANNED_PAGES = 80
_ON, _OFF = "\x02", "\x03"
_JOINT = "\u200b"


def choices() -> dict:
    try:
        said = json.loads(CHOICES.read_text(encoding="utf-8"))
        return {"folders": [f for f in said["folders"] if isinstance(f, str)], "photos": said.get("photos") is not False}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {"folders": [], "photos": True}


def choose(folders: list[str], photos: bool) -> None:
    write_whole(CHOICES, json.dumps({"folders": folders, "photos": photos}, ensure_ascii=False))


def forget() -> None:
    for name in (INDEX.name, f"{INDEX.name}-wal", f"{INDEX.name}-shm"):
        INDEX.with_name(name).unlink(missing_ok=True)


def weight() -> int:
    return sum(f.stat().st_size for n in ("", "-wal") if (f := INDEX.with_name(INDEX.name + n)).is_file())


def _open() -> sqlite3.Connection:
    INDEX.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(INDEX, timeout=20, isolation_level=None)
    try:
        if db.execute("PRAGMA user_version").fetchone()[0] != _VERSION:
            db.executescript(f"""
                PRAGMA journal_mode=WAL;
                DROP TABLE IF EXISTS files; DROP TABLE IF EXISTS pages; DROP TABLE IF EXISTS meta;
                CREATE TABLE files(id INTEGER PRIMARY KEY, path TEXT UNIQUE, ext TEXT, size INTEGER, time REAL, state TEXT);
                CREATE TABLE meta(name TEXT PRIMARY KEY, value TEXT);
                CREATE VIRTUAL TABLE pages USING fts5(text, number UNINDEXED, place UNINDEXED, tokenize="unicode61 remove_diacritics 2");
                PRAGMA user_version={_VERSION};""")
        db.execute("PRAGMA synchronous=NORMAL")
        return db
    except BaseException:
        db.close()
        raise


def open_index() -> sqlite3.Connection:
    try:
        return _open()
    except sqlite3.DatabaseError as e:
        if isinstance(e, sqlite3.OperationalError) and "malformed" not in str(e) and "not a database" not in str(e):
            raise
        forget()
        return _open()


def plain(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "").replace(_ON, "").replace(_OFF, "").replace("\0", "")
    return re.sub(r"(?<=\d)(?=[^\W\d_])|(?<=[^\W\d_])(?=\d)", _JOINT, text)


def _files_in(folder: Path) -> Iterator[tuple[str, os.stat_result]]:
    waiting = [str(folder)]
    while waiting:
        try:
            with os.scandir(waiting.pop()) as entries:
                for e in entries:
                    if e.name.startswith((".", "$", "~$")) or e.is_symlink() or e.is_junction():
                        continue
                    try:
                        said = e.stat(follow_symlinks=False)
                        if said.st_file_attributes & _HIDDEN:
                            continue
                        if e.is_dir(follow_symlinks=False):
                            if e.name.lower() not in _SKIPPED:
                                waiting.append(e.path)
                        elif not e.name.lower().endswith((".tmp", ".lnk", ".partial", ".crdownload")):
                            yield e.path, said
                    except OSError:
                        continue
        except OSError:
            continue


def _has_picture(path: str) -> bool:
    fmt = format_of(Path(path))
    return fmt in IMAGE_FORMATS and Path(path).suffix.lower() not in (".svg", ".gif", ".ico", ".eps", ".ai")


class Indexing:
    def __init__(self, tell: Callable[[dict], None] | None = None) -> None:
        self._tell = tell or (lambda _said: None)
        self._told = 0.0
        self.stop = threading.Event()
        self.since: float | None = None

    def _say(self, phase: str, done: int, total: int, name: str = "", always: bool = False) -> None:
        if always or time.monotonic() - self._told > 0.2:
            self._told = time.monotonic()
            self._tell({"phase": phase, "done": done, "total": total, "name": name})

    def run_it(self) -> None:
        self.db = open_index()
        try:
            self._after_a_crash()
            chosen = choices()
            self._look(chosen["folders"])
            self._read()
            if chosen["photos"]:
                self._read_pictures()
            if not self.stop.is_set():
                self._meta("checked", str(time.time()))
                self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            self.db.close()

    def _meta(self, name: str, value: str | None = None) -> str:
        if value is not None:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES(?, ?)", (name, value))
            return value
        row = self.db.execute("SELECT value FROM meta WHERE name=?", (name,)).fetchone()
        return row[0] if row else ""

    def _after_a_crash(self) -> None:
        said = json.loads(self._meta("reading") or "{}")
        self._falls = {}
        for path, times in said.items():
            if times >= 2:
                self.db.execute("UPDATE files SET state='bad' WHERE path=?", (path,))
            else:
                self._falls[path] = times
        self._meta("reading", "{}")

    def _begin(self, paths: list[str]) -> None:
        self.since = time.monotonic()
        self._meta("reading", json.dumps({p: self._falls.get(p, 0) + 1 for p in paths}))

    def _end(self) -> None:
        self.since = None
        self._meta("reading", "{}")

    def _look(self, folders: list[str]) -> None:
        db = self.db
        known = {path: (number, size, when) for number, path, size, when in db.execute("SELECT id, path, size, time FROM files")}
        seen: set[str] = set()
        away = []
        db.execute("BEGIN")
        for folder in folders:
            if not Path(folder).is_dir():
                away.append(str(Path(folder)).rstrip("\\") + "\\")
                continue
            for path, said in _files_in(Path(folder)):
                if self.stop.is_set() or len(seen) >= _MOST_FILES:
                    break
                if path in seen:
                    continue
                seen.add(path)
                self._say("look", len(seen), 0, Path(path).name)
                before = known.get(path)
                if before and before[1:] == (said.st_size, said.st_mtime):
                    continue
                number = before[0] if before else None
                if number is not None:
                    self._erase(number)
                number = db.execute("INSERT OR REPLACE INTO files VALUES(?, ?, ?, ?, ?, 'new')",
                                    (number, path, Path(path).suffix.lower().lstrip("."), said.st_size, said.st_mtime)).lastrowid
                self._write(number, 0, f"{Path(path).stem} · {Path(path).parent.name} · {Path(path).suffix.lstrip('.')}")
        if not self.stop.is_set():
            for path, (number, *_rest) in known.items():
                if path not in seen and not path.startswith(tuple(away)):
                    self._erase(number)
                    db.execute("DELETE FROM files WHERE id=?", (number,))
        db.execute("COMMIT")

    def _erase(self, number: int) -> None:
        self.db.execute("DELETE FROM pages WHERE rowid BETWEEN ? AND ?", (number * _ROOM, (number + 1) * _ROOM - 1))

    def _write(self, number: int, row: int, text: str, page: int = 0, place: str = "") -> None:
        self.db.execute("INSERT INTO pages(rowid, text, number, place) VALUES(?, ?, ?, ?)", (number * _ROOM + row, plain(text).strip(), page, place))

    def _pending(self, state: str) -> list[tuple[int, str, int]]:
        return self.db.execute("SELECT id, path, size FROM files WHERE state=? ORDER BY time DESC", (state,)).fetchall()

    def _read(self) -> None:
        pending = self._pending("new")
        for done, (number, path, size) in enumerate(pending):
            if self.stop.is_set():
                return
            self._say("read", done, len(pending), Path(path).name)
            file = Path(path)
            state = "done"
            if in_the_cloud(file):
                state = "online"
            elif _has_picture(path):
                state = "picture" if size >= _SMALLEST_PICTURE else "done"
            elif reading.can_read(file):
                self._begin([path])
                self.db.execute("BEGIN")
                scanned = []
                try:
                    for row, page in enumerate(reading.read(file), 1):
                        if row >= _ROOM - 1 or self.stop.is_set():
                            break
                        if page.scanned:
                            scanned.append(page.number)
                        if page.text.strip():
                            self._write(number, row, page.text, page.number, page.place)
                    state = "scan:" + ",".join(map(str, scanned[:_SCANNED_PAGES])) if scanned else "done"
                except sqlite3.Error:
                    self.db.execute("ROLLBACK")
                    raise
                except Exception:
                    state = "bad"
                if self.stop.is_set():
                    self.db.execute("ROLLBACK")
                    self._end()
                    return
                self.db.execute("UPDATE files SET state=? WHERE id=?", (state, number))
                self.db.execute("COMMIT")
                self._end()
                continue
            self.db.execute("UPDATE files SET state=? WHERE id=?", (state, number))
        self._say("read", len(pending), len(pending), always=True)

    def _read_pictures(self) -> None:
        scans = self.db.execute("SELECT id, path, state FROM files WHERE state LIKE 'scan:%' ORDER BY time DESC").fetchall()
        photos = self._pending("picture")
        work: list[list[tuple[int, str, list[int]]]] = [[(n, p, [int(x) for x in s[5:].split(",")])] for n, p, s in scans]
        work += [[(n, p, []) for n, p, _size in photos[i:i + _TOGETHER]] for i in range(0, len(photos), _TOGETHER)]
        total, done = len(scans) + len(photos), 0
        for group in work:
            if self.stop.is_set():
                return
            self._say("pictures", done, total, Path(group[0][1]).name, always=True)
            self._begin([p for _n, p, _pages in group])
            texts = _seen_in(group)
            if self.stop.is_set():
                self._end()
                return
            self.db.execute("BEGIN")
            for number, path, _pages in group:
                for page, text in texts.get(number, {}).items():
                    self._write(number, _ROOM // 2 + page, text, page, f"page {page}" if page else "")
                self.db.execute("UPDATE files SET state='done' WHERE id=?", (number,))
            self.db.execute("COMMIT")
            self._end()
            done += len(group)
        self._say("pictures", total, total, always=True)


def _seen_in(group: list[tuple[int, str, list[int]]]) -> dict[int, dict[int, str]]:
    from .processes import ConversionError
    from .tools.text import read_pictures

    drawn: list[tuple[int, int, Path]] = []
    out: dict[int, dict[int, str]] = {}
    with tempfile.TemporaryDirectory(prefix="alidade-look-", ignore_cleanup_errors=True) as tmp:
        for number, path, pages in group:
            try:
                for page, image in _pictures(Path(path), pages):
                    target = Path(tmp) / f"{len(drawn):04}.png"
                    image.save(target, compress_level=1)
                    drawn.append((number, page, target))
            except Exception:
                continue
        if not drawn:
            return out
        try:
            found = read_pictures([d[2] for d in drawn])
        except ConversionError:
            if len(drawn) == 1:
                return out
            found = []
            for _number, _page, target in drawn:
                try:
                    found += read_pictures([target])
                except ConversionError:
                    found.append([])
    for (number, page, _target), lines in zip(drawn, found):
        text = "\n".join(" ".join(word[0] for word in line) for line in lines if line)
        if text:
            out.setdefault(number, {})[page] = text
    return out


def _pictures(path: Path, pages: list[int]):
    from PIL import Image

    if pages:
        import pymupdf

        with pymupdf.open(str(path)) as document:
            for n in pages:
                box = document[n - 1].rect
                pixels = document[n - 1].get_pixmap(dpi=min(170, int(4000 * 72 / max(box.width, box.height, 1))), colorspace=pymupdf.csGRAY, alpha=False)
                yield n, Image.frombytes("L", (pixels.width, pixels.height), pixels.samples)
        return
    from .tools.image import _rgb, open_item

    image = _rgb(open_item(path))
    if min(image.size) < 60:
        return
    image.thumbnail((2600, 2600))
    if max(image.size) < 1400:
        image = image.resize((image.width * 2, image.height * 2))
    yield 0, image.convert("L")


def serve() -> None:
    import _winapi

    lock = threading.Lock()

    def tell(said: dict) -> None:
        with lock:
            try:
                print(json.dumps(said), flush=True)
            except OSError:
                work.stop.set()

    work = Indexing(tell)

    def listen() -> None:
        try:
            handle = _winapi.GetStdHandle(_winapi.STD_INPUT_HANDLE)
            while not _winapi.PeekNamedPipe(handle, 0)[0]:
                time.sleep(0.4)
        except OSError:
            pass
        work.stop.set()

    def watch() -> None:
        while True:
            time.sleep(1)
            begun = work.since
            if begun is not None and time.monotonic() - begun > _TOO_LONG:
                _winapi.TerminateProcess(_winapi.GetCurrentProcess(), 9)

    for job in (listen, watch):
        threading.Thread(target=job, daemon=True).start()
    try:
        work.run_it()
        code = 0
    except (OSError, sqlite3.Error) as e:
        tell({"phase": "error", "text": "The disk is full." if "full" in str(e) or getattr(e, "errno", 0) == 28 else str(e)})
        code = 2
    os._exit(code)


@dataclass
class Found:
    path: Path
    size: int
    time: float
    row: int = 0
    number: int = 0
    place: str = ""
    snippet: str = ""
    rows: list[int] = field(default_factory=list)


def _terms(query: str) -> list[str]:
    out = []
    parts = re.findall(r'"([^"]+)"|(\S+)', query.replace("“", '"').replace("”", '"').replace("„", '"'))
    for phrase, word in parts:
        text = plain(phrase or word).replace('"', " ")
        pieces = re.findall(r"\w+", text)
        if not pieces:
            continue
        longer = not phrase and pieces[-1].isalpha() and (len(pieces[-1]) > 2 or len(parts) == 1 < len(pieces[-1]))
        out.append(f'"{" ".join(pieces)}"' + (" *" if longer else ""))
    return out


def words(query: str) -> list[str]:
    return [phrase or word for phrase, word in re.findall(r'"([^"]+)"|(\S+)', query) if re.search(r"\w", phrase or word)]


def search(db: sqlite3.Connection, query: str, kind: str = "", limit: int = 200) -> tuple[list[Found], int]:
    terms = _terms(query)
    if not terms:
        return [], 0
    allowed = None
    if kind:
        ends = sorted(KINDS[kind])
        allowed = {n for n, in db.execute(f"SELECT id FROM files WHERE ext IN ({','.join('?' * len(ends))})", ends)}
    everything = " AND ".join(terms)
    order: list[int] = []
    best: dict[int, int] = {}
    said: dict[int, list[int]] = {}

    def add(rows) -> None:
        for row in rows:
            number = row // _ROOM
            if allowed is not None and number not in allowed:
                continue
            if number not in best:
                best[number] = row
                order.append(number)
            elif best[number] % _ROOM == 0 and row % _ROOM:
                best[number] = row

    ranked = lambda what: [r for r, in db.execute("SELECT rowid FROM pages WHERE pages MATCH ? ORDER BY rank LIMIT 4000", (what,))]
    if len(terms) > 1:
        add(ranked(f"NEAR({' '.join(terms)}, 6)"))
    else:
        names = [r for r in ranked(everything) if r % _ROOM == 0]
        add(names[:20])
    pages = ranked(everything)
    add(pages)
    for row in sorted(pages):
        said.setdefault(row // _ROOM, []).append(row)
    if len(terms) > 1:
        sets = [{r // _ROOM for r, in db.execute("SELECT rowid FROM pages WHERE pages MATCH ?", (t,))} for t in terms]
        rest = set.intersection(*sets) - set(best)
        if allowed is not None:
            rest &= allowed
        for number in sorted(rest, reverse=True)[:limit]:
            rows = [r for r, in db.execute("SELECT rowid FROM pages WHERE pages MATCH ? AND rowid BETWEEN ? AND ? ORDER BY rank LIMIT 200",
                                           (" OR ".join(terms), number * _ROOM, (number + 1) * _ROOM - 1))]
            order.append(number)
            best[number] = next((r for r in rows if r % _ROOM), rows[0])
            said[number] = sorted(rows)
    out = []
    either = " OR ".join(terms)
    for number in order[:limit]:
        row = best[number]
        file = db.execute("SELECT path, size, time FROM files WHERE id=?", (number,)).fetchone()
        shown = db.execute("SELECT snippet(pages, 0, ?, ?, '…', 22), number, place FROM pages WHERE pages MATCH ? AND rowid=?", (_ON, _OFF, either, row)).fetchone()
        if file is None or shown is None:
            continue
        text = "" if row % _ROOM == 0 else re.sub(r"\s+", " ", shown[0].replace(_JOINT, "")).strip()
        rows = [r for r in said.get(number, [row]) if r % _ROOM] or [row]
        out.append(Found(Path(file[0]), file[1], file[2], row, shown[1], shown[2], text, rows))
    return out, len(order)


def page_text(db: sqlite3.Connection, query: str, row: int) -> tuple[str, int, str]:
    said = db.execute("SELECT highlight(pages, 0, ?, ?), number, place FROM pages WHERE pages MATCH ? AND rowid=?",
                      (_ON, _OFF, " OR ".join(_terms(query)) or '"x"', row)).fetchone()
    return (said[0].replace(_JOINT, ""), said[1], said[2]) if said else ("", 0, "")


def totals(db: sqlite3.Connection) -> dict:
    states = dict(db.execute("SELECT CASE WHEN state LIKE 'scan:%' THEN 'picture' ELSE state END s, count(*) FROM files GROUP BY s"))
    row = db.execute("SELECT value FROM meta WHERE name='checked'").fetchone()
    return {"files": sum(states.values()), "waiting": states.get("new", 0), "pictures": states.get("picture", 0), "bad": states.get("bad", 0),
            "online": states.get("online", 0), "checked": float(row[0]) if row else 0.0}


def _simple(text: str) -> list[str]:
    text = "".join(c for c in unicodedata.normalize("NFD", plain(text).lower()) if not unicodedata.combining(c))
    return re.findall(r"\w+", text)


def spots(said: list[tuple], query: str) -> list[tuple[float, float, float, float]]:
    tokens = [(piece, box[:4]) for box in said for piece in _simple(box[4])]
    out = []
    for term in _terms(query):
        pieces, start = _simple(term), term.endswith("*")
        for n in range(len(tokens) - len(pieces) + 1):
            here = [t[0] for t in tokens[n:n + len(pieces)]]
            if here[:-1] == pieces[:-1] and (here[-1].startswith(pieces[-1]) if start else here[-1] == pieces[-1]):
                out += [t[1] for t in tokens[n:n + len(pieces)]]
    return list(dict.fromkeys(out))
