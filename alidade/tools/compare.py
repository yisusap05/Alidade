from __future__ import annotations

import difflib
import tempfile
from collections import Counter
from datetime import datetime
from pathlib import Path

import pymupdf

from ..processes import ConversionError, current_task
from .pdf import _open_pdf

_RED, _GREEN, _ORANGE = (0.86, 0.15, 0.15), (0.05, 0.6, 0.25), (0.95, 0.55, 0.05)


def _n(how_many_files: int, one_item: str, several_ones: str = "") -> str:
    return f"{how_many_files} {one_item if how_many_files == 1 else several_ones or one_item + 's'}"


def _by_date(sources: list[Path]) -> tuple[Path, Path]:
    if len(sources) != 2:
        raise ConversionError("Select exactly two files.")
    before, after = sorted(sources, key=lambda r: r.stat().st_mtime)
    return before, after


def _when(path: Path) -> str:
    return f"{datetime.fromtimestamp(path.stat().st_mtime):%Y-%m-%d %H:%M}"


def _text_lines(document: pymupdf.Document) -> list[tuple[int, list[tuple[str, pymupdf.Rect]]]]:
    output = []
    for n, page in enumerate(document):
        current, key = [], None
        for x0, y0, x1, y1, word, block, line, _i in page.get_text("words"):
            if (block, line) != key and current:
                output.append((n, current))
                current = []
            key = (block, line)
            current.append((word, pymupdf.Rect(x0, y0, x1, y1)))
        if current:
            output.append((n, current))
    return output


def _changes(a: list, b: list) -> tuple[list[tuple[int, pymupdf.Rect]], list[tuple[int, pymupdf.Rect]], Counter]:
    taken, place_held, common_ones = [], [], Counter()

    def texts(text_lines: list) -> list[str]:
        return [" ".join(p for p, _ in r) for _, r in text_lines]

    def words(text_lines: list) -> list[tuple[str, int, pymupdf.Rect]]:
        return [(p, n, box) for n, r in text_lines for p, box in r]

    for op, i0, i1, j0, j1 in difflib.SequenceMatcher(None, texts(a), texts(b), autojunk=False).get_opcodes():
        current_task().verify()
        if op == "equal":
            common_ones.update((x[0], y[0]) for x, y in zip(a[i0:i1], b[j0:j1]))
            continue
        old_ones, new_ones = words(a[i0:i1]), words(b[j0:j1])
        for op2, k0, k1, m0, m1 in difflib.SequenceMatcher(None, [p[0] for p in old_ones], [p[0] for p in new_ones], autojunk=False).get_opcodes():
            if op2 == "equal":
                common_ones.update((x[1], y[1]) for x, y in zip(old_ones[k0:k1], new_ones[m0:m1]))
            else:
                taken += [(n, box) for _p, n, box in old_ones[k0:k1]]
                place_held += [(n, box) for _p, n, box in new_ones[m0:m1]]
    return taken, place_held, common_ones


def _pair_up(n: int, m: int, common_ones: Counter) -> list[tuple[int | None, int | None]]:
    best = [[0.0] * (m + 1) for _ in range(n + 1)]

    def value(i: int, j: int) -> float:
        return common_ones[(i, j)] + (0.5 if i == j else 0.1 if n - i == m - j else 0.01)

    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            best[i][j] = max(best[i + 1][j], best[i][j + 1], best[i + 1][j + 1] + value(i, j))
    pairs, i, j = [], 0, 0
    while i < n and j < m:
        if best[i][j] == best[i + 1][j + 1] + value(i, j):
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            pairs.append((i, None))
            i += 1
        else:
            pairs.append((None, j))
            j += 1
    return pairs + [(k, None) for k in range(i, n)] + [(None, k) for k in range(j, m)]


def _areas(a: pymupdf.Page, b: pymupdf.Page) -> list[pymupdf.Rect]:
    import cv2
    import numpy as np

    if abs(a.rect.width - b.rect.width) > 2 or abs(a.rect.height - b.rect.height) > 2:
        return [b.rect + (4, 4, -4, -4)]
    previews = []
    for page in (a, b):
        map_view = page.get_pixmap(dpi=100, colorspace=pymupdf.csGRAY, alpha=False)
        previews.append(cv2.GaussianBlur(np.frombuffer(map_view.samples, np.uint8).reshape(map_view.h, map_view.stride)[:, : map_view.w], (5, 5), 0))
    height, width = min(v.shape[0] for v in previews), min(v.shape[1] for v in previews)
    different = (cv2.absdiff(previews[0][:height, :width], previews[1][:height, :width]) > 45).astype(np.uint8)
    different = cv2.dilate(different, np.ones((15, 15), np.uint8))
    outlines, _ = cv2.findContours(different, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    f = 72 / 100
    boxes = [cv2.boundingRect(c) for c in outlines]
    return [pymupdf.Rect(x * f, y * f, (x + w) * f, (y + h) * f) for x, y, w, h in boxes]


def pdfs(sources: list[Path], target: Path) -> Path:
    before, after = _by_date(sources)
    with _open_pdf(before) as a, _open_pdf(after) as b, pymupdf.open() as output:
        for document in (a, b):
            for page in document:
                page.remove_rotation()
        taken, place_held, common_ones = _changes(_text_lines(a), _text_lines(b))
        current_task().progress(0.4)
        pairs = _pair_up(a.page_count, b.page_count, common_ones)
        rows = []
        for n, (i, j) in enumerate(pairs):
            current_task().verify()
            current_task().progress(0.4 + 0.55 * n / len(pairs))
            red_ones = [c for p, c in taken if p == i]
            greens = [c for p, c in place_held if p == j]
            oranges = _areas(a[i], b[j]) if i is not None and j is not None and not red_ones and not greens else []
            if i is not None and j is not None and not (red_ones or greens or oranges):
                continue
            sheet = _side_by_side(output, a, b, i, j, red_ones, greens, oranges)
            what = ("New page" if i is None else "Removed page" if j is None else
                   "Drawings or images change" if oranges else f"{_n(len(red_ones), 'word removed', 'words removed')}, {_n(len(greens), 'new', 'new')}")
            rows.append((i, j, what, sheet))
        _cover(output, before, after, a.page_count, b.page_count, rows, len(taken), len(place_held))
        output.save(str(target), garbage=3, deflate=True)
    return target


def _side_by_side(output, a, b, i, j, red_ones, greens, oranges) -> int:
    ra = a[i].rect if i is not None else b[j].rect
    rb = b[j].rect if j is not None else ra
    head, gap = 26, 14
    sheet = output.new_page(width=ra.width + rb.width + gap, height=max(ra.height, rb.height) + head)
    sheet.draw_rect(sheet.rect, color=None, fill=(0.93, 0.93, 0.94))
    for document, n, area_rect, marks, color, title in (
        (a, i, ra, red_ones, _RED, "Before"), (b, j, rb, greens, _GREEN, "After"),
    ):
        x = 0 if document is a else ra.width + gap
        frame = pymupdf.Rect(x, head, x + area_rect.width, head + area_rect.height)
        sheet.insert_text((x + 8, 18), f"{title} · page {n + 1}" if n is not None else f"{title} · missing", fontsize=12,
                         fontname="hebo", color=color)
        if n is None:
            continue
        sheet.draw_rect(frame, color=None, fill=(1, 1, 1))
        sheet.show_pdf_page(frame, document, n)
        move_it = (x, head, x, head)
        for box in marks:
            sheet.draw_rect(box + move_it, color=None, fill=color, fill_opacity=0.28)
        for box in oranges:
            sheet.draw_rect(box + move_it, color=_ORANGE, width=1.6)
    return output.page_count - 1


def _cover(output, before: Path, after: Path, na: int, nb: int, rows: list, taken_ones: int, put_ones: int) -> None:
    lines = [f"Before: {before.name}  ({_when(before)}, {_n(na, 'page')})", f"After: {after.name}  ({_when(after)}, {_n(nb, 'page')})", ""]
    if not rows:
        lines.append("There are no differences, in the text or on the page.")
    else:
        lines.append(f"{_n(len(rows), 'page')} with changes · {_n(taken_ones, 'word removed', 'words removed')} · {_n(put_ones, 'new word')}")
        lines.append("Removed parts in red, new ones in green, and changes in drawings or photos in orange.")
    by_sheet = 44
    chunks = [rows[k : k + by_sheet] for k in range(0, len(rows), by_sheet)] or [[]]
    for n, chunk in enumerate(chunks):
        sheet = output.new_page(pno=n, width=595, height=842)
        y = 60
        if n == 0:
            sheet.insert_text((50, y), "What changed", fontsize=20, fontname="hebo")
            for line in lines:
                y += 18
                sheet.insert_textbox((50, y, 560, y + 18), line, fontsize=10, fontname="helv")
            y += 30
        for i, j, what, target in chunk:
            name = f"Page {(j if j is not None else i) + 1}"
            sheet.insert_text((50, y), f"{name}   {what}", fontsize=10, fontname="helv", color=(0.1, 0.3, 0.7))
            sheet.insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(50, y - 10, 545, y + 3), "page": target + len(chunks),
                              "to": pymupdf.Point(0, 0)})
            y += 15


def _fingerprint(entity, step: float) -> tuple | None:
    kind, d = entity.dxftype(), entity.dxf

    def r(v) -> tuple:
        return tuple(round(c / step) for c in (v.x, v.y))

    layer = d.get("layer", "0")
    if kind == "LINE":
        return kind, layer, *sorted((r(d.start), r(d.end)))
    if kind == "LWPOLYLINE":
        return kind, layer, bool(entity.is_closed), tuple((round(x / step), round(y / step), round(b, 4)) for x, y, b in entity.get_points("xyb"))
    if kind == "CIRCLE":
        return kind, layer, r(d.center), round(d.radius / step)
    if kind == "ARC":
        return kind, layer, r(d.center), round(d.radius / step), round(d.start_angle, 2), round(d.end_angle, 2)
    if kind in ("TEXT", "MTEXT"):
        return kind, layer, r(d.insert), entity.plain_text()
    if kind == "INSERT":
        attributes = tuple((x.dxf.tag, x.dxf.text) for x in entity.attribs)
        name = "*" if d.name.startswith("*") else d.name
        return kind, layer, name, r(d.insert), round(d.get("rotation", 0), 2), round(d.get("xscale", 1), 4), attributes
    if kind == "DIMENSION":
        return kind, layer, r(d.defpoint), d.get("text", ""), round(d.get("actual_measurement", 0) / step)
    try:
        from ezdxf import path

        points = [r(p) for c in ([path.make_path(entity)] if kind != "HATCH" else path.from_hatch(entity)) for p in c.control_vertices()]
        return kind, layer, tuple(points)
    except (TypeError, ValueError, ArithmeticError):
        return kind, layer, tuple(sorted((k, str(v)) for k, v in entity.dxfattribs().items() if k not in ("handle", "owner")))


def plans(sources: list[Path], target: Path) -> Path:
    from ezdxf import bbox, xref
    from ezdxf.addons.drawing.layout import Settings
    from ezdxf.addons.drawing.pymupdf import PyMuPdfBackend

    from .cad import _ensure_letters, _draw, _read, _page, to_dxf

    before, after = _by_date(sources)
    documents = []
    with tempfile.TemporaryDirectory(prefix="alidade-cad-", ignore_cleanup_errors=True) as tmp:
        for n, path in enumerate((before, after)):
            if path.suffix.lower() == ".dwg":
                step = Path(tmp) / f"{n}.dxf"
                to_dxf(path, step)
                path = step
            documents.append(_read(path))
            current_task().progress(0.25 * (n + 1))
    a, b = documents
    if not len(a.modelspace()) and not len(b.modelspace()):
        raise ConversionError("Both drawings are empty.")
    box = bbox.extents(b.modelspace() if len(b.modelspace()) else a.modelspace(), fast=True)
    precision = max(box.size.x, box.size.y, 1e-6) * 1e-6 if box.has_data else 0.001
    listings = []
    for document in (a, b):
        listing: dict[tuple | None, list] = {}
        for entity in document.modelspace():
            listing.setdefault(_fingerprint(entity, precision), []).append(entity)
        listings.append(listing)
    taken_ones = [e for h, is_it in listings[0].items() for e in is_it[len(listings[1].get(h, [])):]]
    new_ones = [e for h, is_it in listings[1].items() for e in is_it[len(listings[0].get(h, [])):]]
    summary = {name: Counter(e.dxf.get("layer", "0") for e in is_it) for name, is_it in (("taken", taken_ones), ("new_item", new_ones))}

    marked_ones = {id(e) for e in new_ones}
    _paint(b, lambda e: 0x0B9A3C if id(e) in marked_ones else 0xB4B4B4)
    if taken_ones:
        _paint(a, lambda e: 0xDC2626)
        loader = xref.Loader(a, b, conflict_policy=xref.ConflictPolicy.XREF_PREFIX)
        extras = {id(e) for e in taken_ones}
        loader.load_modelspace(filter_fn=lambda e: id(e) in extras)
        loader.execute()
    current_task().progress(0.6)
    _ensure_letters(b)
    model = b.modelspace()
    data = _draw(b, model, PyMuPdfBackend()).get_pdf_bytes(_page(model), settings=Settings())
    with pymupdf.open(stream=data, filetype="pdf") as drawing, pymupdf.open() as output:
        output.insert_pdf(drawing)
        sheet = output.new_page(width=595, height=842)
        sheet.insert_text((50, 60), "What changed", fontsize=20, fontname="hebo")
        lines = [(f"Before: {before.name}  ({_when(before)})", (0, 0, 0)), (f"After: {after.name}  ({_when(after)})", (0, 0, 0)), ("", (0, 0, 0))]
        if not taken_ones and not new_ones:
            lines.append(("Both drawings are identical.", (0, 0, 0)))
        else:
            lines.append((f"Red: {_n(len(taken_ones), 'object')} removed or moved. Green: {len(new_ones)} new. Gray: unchanged.", (0, 0, 0)))
            for layer in sorted(set(summary["taken"]) | set(summary["new_item"]), key=str.lower)[:42]:
                lines.append((f"{layer}:  −{summary['taken'][layer]}  +{summary['new_item'][layer]}", (0.3, 0.3, 0.3)))
        y = 86
        for line, color in lines:
            sheet.insert_text((50, y), line[:110], fontsize=9.5, fontname="helv", color=color)
            y += 15
        output.save(str(target), garbage=3, deflate=True)
    return target


def _paint(document, color_of) -> None:
    from ezdxf.colors import int2rgb

    for block in document.blocks:
        if not block.is_any_layout:
            for entity in block:
                entity.dxf.discard("true_color")
                entity.dxf.color = 0
    for entity in document.modelspace():
        entity.rgb = int2rgb(color_of(entity))
        entity.dxf.discard("transparency")
        for attribute in getattr(entity, "attribs", ()):
            attribute.rgb = entity.rgb
    for layer in document.layers:
        layer.on()
        layer.thaw()
