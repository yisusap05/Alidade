from __future__ import annotations

import re
from pathlib import Path

import pymupdf

from ..processes import ConversionError, current_task
from ..kinds import IMAGE_FORMATS, format_of
from .pdf import _open_pdf

_A4 = (595.0, 842.0)
_WHITE = 250


def open_font(path: Path, sheet: tuple[float, float] = _A4) -> pymupdf.Document:
    if format_of(path) not in IMAGE_FORMATS:
        return _open_pdf(path)
    from .image import _encode_it, _rgb, open_item

    photo = _rgb(open_item(path))
    short, length = sorted(sheet)
    document = pymupdf.open()
    page = document.new_page(width=short if photo.height >= photo.width else length, height=length if photo.height >= photo.width else short)
    page.insert_image(page.rect, stream=_encode_it(photo, "JPEG", 92, {}))
    return document


def choose(text: str, total: int) -> set[int]:
    selected: set[int] = set()
    for part in re.split(r"[,;\s]+", re.sub(r"\s*-\s*", "-", text.strip().lower())):
        if not part:
            continue
        if part in ("all", "all", "all"):
            selected |= set(range(total))
        elif part in ("odd", "odd"):
            selected |= set(range(0, total, 2))
        elif part in ("even", "even"):
            selected |= set(range(1, total, 2))
        elif part in ("last", "last", "última"):
            selected.add(total - 1)
        elif (m := re.fullmatch(r"(\d*)(-?)(\d*)", part)) and (m[1] or m[3]):
            start_at = int(m[1] or 1)
            until = int(m[3] or total) if m[2] else start_at
            if start_at < 1 or until < 1:
                raise ConversionError("Pages start at 1.")
            selected |= set(range(min(start_at, until) - 1, min(total, max(start_at, until))))
        else:
            raise ConversionError(f"“{part}” isn't a page or a range. Try 1-3, 8, odd or even.")
    return selected


def is_page_blank(pixels: bytes) -> bool:
    import numpy as np

    light_ones = np.frombuffer(pixels, np.uint8) >= _WHITE - 20
    return float(light_ones.mean()) > 0.9985


def _index(document: pymupdf.Document) -> None:
    cleaned: list[list] = []
    for level, title, page, *_ in document.get_toc():
        if page > 0:
            cleaned.append([min(level, cleaned[-1][0] + 1) if cleaned else 1, title, page])
    document.set_toc(cleaned)


def _enumerate_items(document: pymupdf.Document) -> None:
    total = document.page_count
    for n, page in enumerate(document, start=1):
        page.wrap_contents()
        text = f"{n} / {total}"
        box = page.rect
        point = pymupdf.Point(box.width / 2 - pymupdf.get_text_length(text, fontsize=9) / 2, box.height - 18)
        page.insert_text(point * page.derotation_matrix, text, fontsize=9, color=(0.35, 0.35, 0.35), rotate=page.rotation)


def _assemble(pages: list[dict], base: Path, enumerate_items: bool) -> pymupdf.Document:
    own_ones = [Path(p["path"]) for p in pages if p.get("path")]
    main_one = next((r for r in [base, *own_ones] if r in own_ones and format_of(r) not in IMAGE_FORMATS), None)
    document = _open_pdf(main_one) if main_one else pymupdf.open()
    sheet = (document[0].rect.width, document[0].rect.height) if main_one else _A4
    start_at = {main_one: 0} if main_one else {}
    for path in dict.fromkeys(own_ones):
        if path not in start_at:
            current_task().verify()
            with open_font(path, sheet) as other:
                start_at[path] = document.page_count
                document.insert_pdf(other)
    order: list[int] = []
    for n, p in enumerate(pages):
        current_task().verify()
        if p.get("path"):
            index = start_at[Path(p["path"])] + p["page"]
        else:
            neighbor = document[order[-1]].rect if order else pymupdf.Rect(0, 0, *sheet)
            document.new_page(width=neighbor.width, height=neighbor.height)
            index = document.page_count - 1
        if index in order:
            document.fullcopy_page(index, -1)
            index = document.page_count - 1
        if turn := p.get("turn", 0) % 360:
            document[index].set_rotation((document[index].rotation + turn) % 360)
        order.append(index)
        current_task().progress(0.6 * (n + 1) / len(pages))
    document.select(order)
    _index(document)
    if enumerate_items:
        _enumerate_items(document)
    return document


def assemble(source: Path, target: Path, pages: list[dict], enumerate_items: bool = False) -> Path:
    if not pages:
        raise ConversionError("There are no pages left to save.")
    with _assemble(pages, source, enumerate_items) as document:
        cuts = [0, *(n for n, p in enumerate(pages) if n and p.get("cut")), len(pages)]
        if len(cuts) == 2:
            document.save(str(target), garbage=3, deflate=True)
            return target
        raw_data = document.tobytes(garbage=3, deflate=True)
    folder = target.with_suffix("")
    folder.mkdir(parents=True)
    digits = len(str(len(cuts) - 1))
    for n, (a, b) in enumerate(zip(cuts, cuts[1:]), start=1):
        current_task().verify()
        with pymupdf.open("pdf", raw_data) as part:
            part.select(list(range(a, b)))
            _index(part)
            part.save(str(folder / f"{source.stem}_{n:0{digits}}.pdf"), garbage=3, deflate=True)
        current_task().progress(0.6 + 0.4 * n / (len(cuts) - 1))
    return folder
