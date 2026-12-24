from __future__ import annotations

import hashlib
import re
import shutil
import tempfile
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from ..processes import ConversionError, NoChanges, current_task
from .pdf import _HIDDEN_NOTES, _left, _open_pdf, clean, compress

HEAVY = 25_000_000
_BLURRY = 100
_NUMBER = re.compile(r"(?i)\b(?:page|página|pagina|pág\.?|p\.)?\s*\d+\s*(?:/|of|de|von|di|sur)\s*\d+\b")
_LEFTOVERS = re.compile(
    r"Error! (?:Reference source not found|Bookmark not defined|No text of specified style)[^.]*\.?|¡Error! [^.]{4,60}\.?|Erreur ?! [^.]{4,60}\.?|Fehler! [^.]{4,60}\.?"
    r"|Erro! [^.]{4,60}\.?|Errore\. L['’]origine riferimento[^.]*\.?|#(?:REF|DIV/0|VALUE|NUM|NULL)!|#NAME\?|#¡(?:REF|DIV/0|VALOR|NUM)!|#¿NOMBRE\?|#{6,}"
    r"|lorem ipsum(?: dolor)?|\bTODO:|\bX{4,}\b|\[(?:insert|insertar|your|tu) [^\]]{2,30}\]|<<\w[^<>]{0,28}\w>>", re.I)
_BASE = ("courier", "helvetica", "times", "symbol", "zapfdingbats", "arial")
_PAPERS = {(612, 792): "Letter", (612, 1008): "Legal", (595, 842): "A4", (842, 1191): "A3", (792, 1224): "Tabloid"}


@dataclass
class Finding:
    key: str
    title: str
    detail: str
    pages: list[int] = field(default_factory=list)
    fix: str = ""
    on: bool = False
    grave: bool = False
    turns: dict[int, int] = field(default_factory=dict)


@dataclass
class Review:
    findings: list[Finding]
    pages: int
    signed: bool


def listed(pages: list[int]) -> str:
    runs: list[list[int]] = []
    for n in sorted(pages):
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    texts = [f"{a + 1}" if a == b else f"{a + 1}-{b + 1}" for a, b in runs]
    if len(texts) > 6:
        texts = [*texts[:6], f"{sum(b - a + 1 for a, b in runs[6:])} more"]
    text = texts[0] if len(texts) == 1 else f"{', '.join(texts[:-1])} and {texts[-1]}"
    return f"page{'s' if len(pages) > 1 else ''} {text}"


def _many(count: int, one: str, several: str) -> str:
    return f"{count} {one if count == 1 else several}"


def _turn_needed(page: pymupdf.Page) -> int:
    ways: Counter[tuple[int, int]] = Counter()
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines", ()):
            way = pymupdf.Point(line["dir"]) * pymupdf.Matrix(page.rotation)
            ways[round(way.x), round(way.y)] += sum(len(s["text"].strip()) for s in line["spans"])
    total = sum(ways.values())
    if total < 40:
        return 0
    way, letters = ways.most_common(1)[0]
    return {(0, -1): 90, (0, 1): 270, (-1, 0): 180}.get(way, 0) if letters > 0.85 * total else 0


def review(source: Path, on_progress_step: Callable[[int, int], None] = lambda _n, _t: None) -> Review:
    blank, sideways, unread, blurry, open_boxes = [], {}, [], [], []
    leftovers: dict[int, str] = {}
    same: defaultdict[tuple, list[int]] = defaultdict(list)
    sizes: defaultdict[tuple[int, int], list[int]] = defaultdict(list)
    notes: list[int] = []
    local_links: list[int] = []
    fonts: dict[str, int] = {}
    with _open_pdf(source) as document:
        total = document.page_count
        for n, page in enumerate(document):
            current_task().verify()
            on_progress_step(n, total)
            text = " ".join(page.get_text().split())
            plain = " ".join(_NUMBER.sub(" ", text).split())
            pictures = [i for i in page.get_image_info() if pymupdf.Rect(i["bbox"]).is_valid]
            area = max(1.0, abs(page.rect))
            scale = min(1.0, 700 / max(page.rect.width, page.rect.height, 1))
            seen = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY, alpha=False)
            paper = seen.samples.count(b"\xff") / max(1, len(seen.samples))
            number_only = bool(text) and not re.sub(r"[\W\d_]", "", plain) and len(plain) < 6 and not pictures and not page.get_drawings()
            if paper > 0.99998 or number_only:
                blank.append(n)
                continue
            sizes[tuple(sorted((round(page.rect.width / 6), round(page.rect.height / 6))))].append(n)
            if turn := _turn_needed(page):
                sideways[n] = turn
            row, cut = seen.stride, round(seen.height * 0.07)
            same[plain, hashlib.sha1(seen.samples[cut * row : (seen.height - cut) * row]).digest()].append(n)
            covered = max((abs(pymupdf.Rect(i["bbox"]) & page.rect) / area for i in pictures), default=0.0)
            if covered > 0.6 and len(text) < 20:
                unread.append(n)
            for i in pictures:
                box = pymupdf.Rect(i["bbox"])
                if abs(box & page.rect) > 0.06 * area and max(box.width, box.height) > 100:
                    dots = max(i["width"], i["height"]) / max(box.width, box.height) * 72
                    if dots < _BLURRY and i["width"] * i["height"] > 4000 and i.get("size", 0) > 3000:
                        blurry.append(n)
                        break
            if found := _LEFTOVERS.search(text):
                leftovers[n] = found[0][:60]
            if any(w.field_type == pymupdf.PDF_WIDGET_TYPE_TEXT and not (w.field_value or "").strip() for w in page.widgets() or ()):
                open_boxes.append(n)
            if any(a.type[0] in _HIDDEN_NOTES or (a.info or {}).get("content") for a in page.annots() or ()):
                notes.append(n)
            if any(k.get("kind") in (pymupdf.LINK_LAUNCH, pymupdf.LINK_GOTOR) or str(k.get("uri", "")).lower().startswith("file:") for k in page.get_links()):
                local_links.append(n)
            for _xref, ext, _kind, name, *_rest in page.get_fonts():
                if ext == "n/a" and name and not name.split("+")[-1].lower().startswith(_BASE):
                    fonts.setdefault(name.split("+")[-1], n)
        details = document.metadata or {}
        traces = sorted(_left(document) - {"details of its author"})
        signed = document.get_sigflags() > 0
        forms = document.is_form_pdf
    out: list[Finding] = []
    if leftovers:
        first = next(iter(leftovers.values()))
        out.append(Finding("leftovers", "Something was left unfinished in the text", f"“{first}” on {listed([next(iter(leftovers))])}"
                           + (f", and similar things on {listed(list(leftovers)[1:])}" if len(leftovers) > 1 else "") + ". Put it right in the original document.",
                           list(leftovers), grave=True))
    if blank:
        out.append(Finding("blank", _many(len(blank), "blank page", "blank pages"), f"There's nothing on {listed(blank)}.", blank, "Take them out" if len(blank) > 1 else "Take it out",
                           on=True, grave=True))
    repeated = [pages for pages in same.values() if len(pages) > 1]
    if repeated:
        extra = sorted(n for pages in repeated for n in pages[1:])
        first = min(repeated)
        out.append(Finding("repeated", _many(len(extra), "repeated page", "repeated pages"), f"{listed(first).capitalize()} are the same"
                           + (f", and {_many(len(repeated) - 1, 'other page is', 'other pages are')} there more than once too" if len(repeated) > 1 else "")
                           + ". Only the first one of each would stay.", extra, "Leave one of each", grave=True))
    if sideways:
        out.append(Finding("sideways", _many(len(sideways), "page is on its side", "pages are on their side") if set(sideways.values()) != {180} else
                           _many(len(sideways), "page is upside down", "pages are upside down"),
                           f"You have to turn your head to read {listed(list(sideways))}.", list(sideways), "Turn them" if len(sideways) > 1 else "Turn it", on=True, grave=True, turns=sideways))
    if open_boxes and forms:
        out.append(Finding("boxes", "There are boxes to fill in", f"Some answers are empty on {listed(open_boxes)}.", open_boxes, grave=True))
    if blurry:
        out.append(Finding("blurry", _many(len(blurry), "page has a blurry picture", "pages have blurry pictures"),
                           f"They have too few dots for their size on {listed(blurry)}, and it shows when printed. Put in the original photo if you have it.", blurry))
    if unread:
        out.append(Finding("unread", _many(len(unread), "page is only a picture", "pages are only pictures"),
                           f"Nobody can search or copy the text of {listed(unread)}.", unread, "Make it searchable"))
    if notes or traces:
        what = [*([f"notes on {listed(notes)}"] if notes else []), *traces]
        out.append(Finding("hidden", "It carries things that aren't seen at first", f"{', '.join(what).capitalize()}.", notes, "Remove them, and the author's name too"))
    elif author := (details.get("author") or "").strip():
        out.append(Finding("hidden", "It says who made it", f"Whoever opens it can see the name “{author[:60]}” in its properties. That's fine if it's yours.", [], "Remove the name"))
    if local_links:
        out.append(Finding("links", "Some links only work on your PC", f"They open files of yours, on {listed(local_links)}.", local_links))
    if fonts:
        names = list(fonts)
        out.append(Finding("fonts", "Some letters may look different on another PC", f"The PDF doesn't carry {', '.join(names[:3])}{' and more' if len(names) > 3 else ''}. "
                           "Save it again from the original program with its fonts included.", sorted(set(fonts.values()))))
    if len(sizes) > 1:
        out.append(_mixed(sizes))
    if (weight := source.stat().st_size) > HEAVY:
        out.append(Finding("heavy", f"It weighs {weight / 1e6:.0f} MB", "Most mail services take up to 25 MB.", [], "Shrink it to fit in 20 MB"))
    if signed:
        for finding in out:
            finding.fix, finding.on = "", False
    out.sort(key=lambda f: not f.grave)
    return Review(out, total, signed)


def _mixed(sizes: dict[tuple[int, int], list[int]]) -> Finding:
    def called(size: tuple[int, int]) -> str:
        w, h = size[0] * 6, size[1] * 6
        return next((name for (a, b), name in _PAPERS.items() if abs(a - w) < 9 and abs(b - h) < 9), f"{w / 72:.1f} × {h / 72:.1f} in")

    by_count = sorted(sizes.items(), key=lambda pair: -len(pair[1]))
    main, *others = by_count
    text = "; ".join(f"{listed(pages).capitalize()}: {called(size)}" for size, pages in others[:3])
    return Finding("sizes", "Not every page is the same size", f"Most are {called(main[0])}. {text}. With drawings that's normal.", sorted(n for _size, pages in others for n in pages))


def correct(source: Path, target: Path, remove: tuple[int, ...] = (), turns: dict[int, int] | None = None, traces: bool = False, searchable: bool = False,
            light: bool = False) -> Path:
    from .text import searchable_pdf

    with tempfile.TemporaryDirectory(prefix="alidade-review-", ignore_cleanup_errors=True) as folder:
        now = Path(folder) / "0.pdf"
        with _open_pdf(source) as document:
            if document.get_sigflags() > 0:
                raise ConversionError("This PDF has a digital signature, and changing the file would invalidate it.")
            if len(set(remove)) >= document.page_count:
                raise ConversionError("No page would be left.")
            for n, degrees in (turns or {}).items():
                document[n].set_rotation((document[n].rotation + degrees) % 360)
            if remove:
                document.delete_pages(sorted(set(remove)))
            document.save(str(now), garbage=3, deflate=True)
        steps = [s for s, wanted in ((searchable_pdf, searchable), (clean, traces), (lambda a, b: compress(a, b, max_bytes=20_000_000), light)) if wanted]
        for n, step in enumerate(steps, 1):
            current_task().verify()
            after = Path(folder) / f"{n}.pdf"
            try:
                with current_task().segment(n / (len(steps) + 1), 1 / (len(steps) + 1)):
                    step(now, after)
            except NoChanges:
                continue
            now = after
        shutil.copyfile(now, target)
    return target
