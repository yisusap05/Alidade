from __future__ import annotations

import re
from io import BytesIO
from pathlib import Path

import pymupdf

from ..processes import ConversionError, current_task
from .pdf import _open_pdf

_MAXIMUM = 4000
_LETTERS = (("arial", "Arial"), ("helvetica", "Arial"), ("times", "Times New Roman"), ("courier", "Courier New"), ("calibri", "Calibri"),
           ("cambria", "Cambria"), ("georgia", "Georgia"), ("verdana", "Verdana"), ("tahoma", "Tahoma"), ("segoe", "Segoe UI"), ("aptos", "Aptos"))


def _letter(name: str, marks: int) -> str:
    cleaned = re.sub(r"^[A-Z]{6}\+", "", name)
    short = re.split(r"[-,]", cleaned)[0]
    known = next((v for k, v in _LETTERS if k in short.lower().replace(" ", "")), None)
    if known:
        return known
    if re.fullmatch(r"(?:CID)?[A-Z]?\d+|CIDFont.*|T\d_?\d*|", short):
        return "Times New Roman" if marks & 4 else "Arial"
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", re.sub(r"(MT|PS|PSMT)$", "", short))


def _light(text: str) -> str:
    return "".join(c for c in text if c >= " " or c == "\t").replace("\xa0", " ")


class _Plate:
    def __init__(self, plate, scale: float, dx: float, dy: float) -> None:
        self.shapes, self.scale, self.dx, self.dy = plate.shapes, scale, dx, dy

    def box(self, r: pymupdf.Rect) -> tuple[int, int, int, int]:
        from pptx.util import Pt

        e = self.scale
        return Pt(r.x0 * e + self.dx), Pt(r.y0 * e + self.dy), max(1, Pt(r.width * e)), max(1, Pt(r.height * e))

    def image(self, data: bytes, r: pymupdf.Rect) -> None:
        self.shapes.add_picture(BytesIO(data), *self.box(r))

    def _segments(self, paragraph, segments: list[dict]) -> None:
        from pptx.dml.color import RGBColor
        from pptx.util import Pt

        for t in segments:
            if not (text := _light(t["text"])):
                continue
            r = paragraph.add_run()
            r.text = text
            r.font.size = Pt(max(1, round(t["size"] * self.scale, 1)))
            r.font.name = _letter(t["font"], t["flags"])
            r.font.bold = bool(t["flags"] & 16) or "bold" in t["font"].lower()
            r.font.italic = bool(t["flags"] & 2)
            r.font.color.rgb = RGBColor(*t["color"].to_bytes(4, "big")[1:])

    def text(self, text_lines: list[dict]) -> None:
        from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
        from pptx.util import Pt

        boxes = [pymupdf.Rect(l["bbox"]) for l in text_lines]
        total = pymupdf.Rect(boxes[0])
        for c in boxes[1:]:
            total |= c
        dx, dy = text_lines[0]["dir"]
        degrees = 0.0
        if abs(dy) > 0.01:
            import math

            degrees = math.degrees(math.atan2(dy, dx))
            center = (total.tl + total.br) / 2
            height = max(t["size"] for l in text_lines for t in l["spans"]) * 1.25
            length = max(total.width * abs(dx) + total.height * abs(dy), height)
            total = pymupdf.Rect(center.x - length / 2, center.y - height / 2, center.x + length / 2, center.y + height / 2)
        frame_box = PP_ALIGN.LEFT
        if len(boxes) > 1:
            drops = lambda v: max(v) - min(v)
            left_one, der, measure = (drops([f(c) for c in boxes]) for f in (lambda c: c.x0, lambda c: c.x1, lambda c: (c.x0 + c.x1) / 2))
            if min(left_one, der, measure) != left_one and left_one > 2:
                frame_box = PP_ALIGN.CENTER if measure <= der else PP_ALIGN.RIGHT
        air = 4 + 0.08 * total.width
        if degrees or frame_box == PP_ALIGN.CENTER:
            total += (-air / 2, 0, air / 2, 0)
            frame_box = PP_ALIGN.CENTER
        else:
            total += (-air, 0, 0, 0) if frame_box == PP_ALIGN.RIGHT else (0, 0, air, 0)
        shape = self.shapes.add_textbox(*self.box(total))
        shape.rotation = degrees
        frame = shape.text_frame
        frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
        frame.word_wrap = False
        frame.vertical_anchor = MSO_ANCHOR.TOP
        paragraph = frame.paragraphs[0]
        paragraph.alignment = frame_box
        if len(boxes) > 1:
            steps = [b.y1 - a.y1 for a, b in zip(boxes, boxes[1:]) if b.y1 - a.y1 > 1]
            if steps and not degrees:
                paragraph.line_spacing = Pt(round(sorted(steps)[len(steps) // 2] * self.scale, 1))
        for n, text_line in enumerate(text_lines):
            if n:
                paragraph.add_line_break()
            self._segments(paragraph, text_line["spans"])

    def table(self, table, blocks: list[dict]) -> None:
        from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
        from pptx.util import Pt

        rows = [f.cells for f in table.rows]
        width = max(len(f) for f in rows)
        frame = self.shapes.add_table(len(rows), width, *self.box(pymupdf.Rect(table.bbox)))
        done_one = frame.table
        properties = done_one._tbl.tblPr
        properties.find("{*}tableStyleId").text = "{5940675A-B579-460E-94D1-54222C63F5DA}"
        done_one.first_row = done_one.horz_banding = False
        for j in range(width):
            box = next((pymupdf.Rect(f[j]) for f in rows if j < len(f) and f[j]), None)
            if box:
                done_one.columns[j].width = max(1, Pt(box.width * self.scale))
        for i, row in enumerate(rows):
            done_one.rows[i].height = max(1, Pt(pymupdf.Rect(table.rows[i].bbox).height * self.scale))
            for j, spot in enumerate(row):
                cell = done_one.cell(i, j)
                cell.margin_left = cell.margin_right = Pt(3)
                cell.margin_top = cell.margin_bottom = 0
                if not spot:
                    continue
                area_rect = pymupdf.Rect(spot)
                inside = [l for b in blocks for l in b["lines"] if (pymupdf.Rect(l["bbox"]).tl + pymupdf.Rect(l["bbox"]).br) / 2 in area_rect]
                cell_frame = cell.text_frame
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                side = None
                if inside:
                    left_one, der = min(l["bbox"][0] for l in inside) - area_rect.x0, area_rect.x1 - max(l["bbox"][2] for l in inside)
                    side = PP_ALIGN.CENTER if abs(left_one - der) < 4 and left_one > 6 else PP_ALIGN.RIGHT if der < 8 and left_one > der + 6 else None
                for n, text_line in enumerate(inside):
                    paragraph = cell_frame.paragraphs[0] if n == 0 else cell_frame.add_paragraph()
                    paragraph.alignment = side
                    self._segments(paragraph, text_line["spans"])
                if not inside:
                    cell_frame.paragraphs[0].font.size = Pt(max(1, round(8 * self.scale)))
        for i, row in enumerate(rows):
            for j, spot in enumerate(row):
                if spot:
                    until = j
                    while until + 1 < len(row) and row[until + 1] is None and pymupdf.Rect(spot).x1 > pymupdf.Rect(self._column(rows, until + 1) or spot).x0 + 2:
                        until += 1
                    if until > j:
                        done_one.cell(i, j).merge(done_one.cell(i, until))

    @staticmethod
    def _column(rows: list, j: int):
        return next((f[j] for f in rows if j < len(f) and f[j]), None)


def _photos(document: pymupdf.Document, page: pymupdf.Page) -> list[tuple[bytes, pymupdf.Rect, int]]:
    output = []
    masks = {i[0]: i[1] for i in page.get_images(full=True)}
    for info in page.get_image_info(xrefs=True):
        a, b, c, d, *_ = info["transform"]
        xref, box = info["xref"], pymupdf.Rect(info["bbox"])
        if not xref or abs(b) > 0.01 or abs(c) > 0.01 or a < 0 or d < 0 or box.is_empty or min(box.width, box.height) < 4:
            continue
        if not page.rect.contains(box) and (box & page.rect).get_area() < 0.98 * box.get_area():
            continue
        try:
            if masks.get(xref):
                map_view = pymupdf.Pixmap(pymupdf.Pixmap(document, xref), pymupdf.Pixmap(document, masks[xref]))
                data = map_view.tobytes("png")
            else:
                raw_one = document.extract_image(xref)
                data = raw_one["image"]
                if raw_one["ext"] not in ("png", "jpeg", "jpg") or raw_one.get("colorspace") == 4:
                    data = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.Pixmap(document, xref)).tobytes("png")
        except Exception:
            continue
        output.append((data, box, xref))
    return output


def _page(document: pymupdf.Document, page: pymupdf.Page, plate: _Plate) -> None:
    page.remove_rotation()
    blocks = [b for b in page.get_text("dict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_PRESERVE_LIGATURES)["blocks"] if b.get("lines")]
    shown = {tuple(round(v) for v in t["bbox"]) for t in page.get_texttrace() if t["type"] != 3 and t["opacity"] > 0}
    scanned = bool(blocks) and not shown
    tables = [] if scanned else [t for t in page.find_tables().tables if t.row_count > 1 and t.col_count > 1]
    photos = [] if scanned else _photos(document, page)
    if blocks and not scanned:
        page.add_redact_annot(page.rect, fill=False)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE, text=pymupdf.PDF_REDACT_TEXT_REMOVE)
    for t in tables:
        page.add_redact_annot(pymupdf.Rect(t.bbox) + (-2, -2, 2, 2), fill=False)
    if tables:
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED, text=pymupdf.PDF_REDACT_TEXT_NONE)
    for xref in {x for *_, x in photos}:
        page.delete_image(xref)
    background = page.get_pixmap(dpi=200 if max(page.rect.width, page.rect.height) < 1300 else 130, alpha=False)
    if background.samples.count(b"\xff") < len(background.samples):
        plate.image(background.tobytes("png"), page.rect)
    for data, box, _x in photos:
        try:
            plate.image(data, box)
        except Exception as e:
            raise ConversionError("One of the pictures in the PDF can't go into PowerPoint.") from e
    if scanned:
        return
    areas = [pymupdf.Rect(t.bbox) for t in tables]
    for table in tables:
        plate.table(table, blocks)
    for block in blocks:
        group: list[dict] = []
        for text_line in block["lines"]:
            box = pymupdf.Rect(text_line["bbox"])
            if not "".join(t["text"] for t in text_line["spans"]).strip() or any((box.tl + box.br) / 2 in z for z in areas):
                continue
            if group:
                before = pymupdf.Rect(group[-1]["bbox"])
                if box.y0 < before.y1 - 0.5 * before.height or text_line["dir"] != group[-1]["dir"] or abs(text_line["dir"][1]) > 0.01:
                    plate.text(group)
                    group = []
            group.append(text_line)
        if group:
            plate.text(group)


def pdf_to_pptx(source: Path, target: Path, editable: bool = True) -> Path:
    from pptx import Presentation
    from pptx.util import Pt

    with _open_pdf(source) as document:
        presentation = Presentation()
        width, height = document[0].rect.width, document[0].rect.height
        base = min(1.0, _MAXIMUM / max(width, height)) * max(1.0, 80 / min(width, height))
        presentation.slide_width, presentation.slide_height = Pt(width * base), Pt(height * base)
        for n, page in enumerate(document):
            current_task().verify()
            w, h = page.rect.width, page.rect.height
            scale = min(width * base / w, height * base / h)
            plate = _Plate(presentation.slides.add_slide(presentation.slide_layouts[6]), scale,
                             (width * base - w * scale) / 2, (height * base - h * scale) / 2)
            if editable:
                _page(document, page, plate)
            else:
                plate.image(page.get_pixmap(dpi=150, alpha=False).tobytes("png"), page.rect)
            current_task().progress((n + 1) / document.page_count)
        presentation.save(str(target))
    return target
