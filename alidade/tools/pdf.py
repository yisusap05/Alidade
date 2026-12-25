from __future__ import annotations

import html
import io
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

import pymupdf

from ..processes import ConversionError, NoChanges, run_action, current_task

pymupdf.no_recommend_layout()


def _open_item(path: Path) -> pymupdf.Document:
    if path.suffix.lower() == ".svg":
        from . import svg

        return svg.open_item(path)
    try:
        document = pymupdf.open(str(path))
    except Exception as e:
        raise ConversionError(f"Couldn't open {path.name}: it's damaged or not valid.") from e
    if document.needs_pass:
        document.close()
        raise ConversionError(f"{path.name} is password-protected.")
    return document


def _open_pdf(path: Path) -> pymupdf.Document:
    document = _open_item(path)
    if document.page_count == 0:
        document.close()
        raise ConversionError("The PDF has no pages.")
    return document


def merge(sources: list[Path], target: Path) -> Path:
    if len(sources) < 2:
        raise ConversionError("Merging needs at least 2 PDFs.")
    with pymupdf.open() as final:
        index = []
        for path in sources:
            with _open_pdf(path) as part:
                index.append([1, path.stem, final.page_count + 1])
                final.insert_pdf(part)
        final.set_toc(index)
        final.save(str(target), garbage=3, deflate=True)
    return target


def split_up(source: Path, folder: Path) -> Path:
    with _open_pdf(source) as document:
        folder.mkdir(parents=True)
        digits = len(str(document.page_count))
        for n in range(document.page_count):
            current_task().verify()
            with pymupdf.open() as page:
                page.insert_pdf(document, from_page=n, to_page=n)
                page.save(str(folder / f"{source.stem}_{n + 1:0{digits}}.pdf"), garbage=3, deflate=True)
    return folder


def compress(source: Path, target: Path, dpi: int = 130, quality: int = 65, max_bytes: int | None = None) -> Path:
    if max_bytes is None:
        return _compress(source, target, dpi, quality)
    if source.stat().st_size <= max_bytes:
        raise NoChanges("The PDF is already smaller than that.")
    smallest = source.stat().st_size
    for n, (dpi, quality) in enumerate(((220, 85), (170, 75), (130, 65), (100, 50), (75, 40), (55, 30))):
        current_task().verify()
        current_task().progress(n / 6)
        try:
            _compress(source, target, dpi, quality)
        except NoChanges:
            continue
        smallest = min(smallest, target.stat().st_size)
        if target.stat().st_size <= max_bytes:
            return target
        target.unlink()
    raise ConversionError(f"The smallest it can get is {smallest / 1e6:.1f} MB: split it or remove pages.")


def _compress(source: Path, target: Path, dpi: int, quality: int) -> Path:
    with _open_pdf(source) as document:
        document.rewrite_images(dpi_threshold=dpi + 20, dpi_target=dpi, quality=quality)
        try:
            document.subset_fonts()
        except Exception:
            pass
        document.save(str(target), garbage=4, deflate=True, clean=True, use_objstms=1)
    if target.stat().st_size >= source.stat().st_size:
        target.unlink()
        raise NoChanges("The PDF is already as compressed as it can be.")
    return target


def rotate(source: Path, target: Path, degrees: int = 90) -> Path:
    with _open_pdf(source) as document:
        for page in document:
            page.set_rotation((page.rotation + degrees) % 360)
        document.save(str(target), garbage=3, deflate=True)
    return target


_HIDDEN_NOTES = {pymupdf.PDF_ANNOT_TEXT, pymupdf.PDF_ANNOT_POPUP, pymupdf.PDF_ANNOT_FILE_ATTACHMENT, pymupdf.PDF_ANNOT_SOUND,
                 pymupdf.PDF_ANNOT_MOVIE, pymupdf.PDF_ANNOT_SCREEN, pymupdf.PDF_ANNOT_RICH_MEDIA}
_TRACES = {"JavaScript": "scripts", "EF": "attached files", "Launch": "links that open programs"}


def clean(source: Path, target: Path) -> Path:
    with _open_pdf(source) as document:
        if document.get_sigflags() > 0:
            raise ConversionError("This PDF has a digital signature, and changing the file would invalidate it.")
        for page in document:
            current_task().verify()
            for note in list(page.annots() or ()):
                if note.type[0] in _HIDDEN_NOTES or note.flags & pymupdf.PDF_ANNOT_IS_HIDDEN:
                    page.delete_annot(note)
        document.bake(annots=True, widgets=False)
        document.scrub(attached_files=True, clean_pages=False, embedded_files=True, hidden_text=False, javascript=True, metadata=True, redactions=False,
                       remove_links=False, reset_fields=False, reset_responses=False, thumbnails=True, xml_metadata=True)
        for xref in range(1, document.xref_length()):
            _without_traces(document, xref)
        for name in ("Names/EmbeddedFiles", "Names/JavaScript", "AF", "Collection"):
            if document.xref_get_key(document.pdf_catalog(), name)[0] != "null":
                document.xref_set_key(document.pdf_catalog(), name, "null")
        data = document.tobytes(garbage=4, deflate=True)
    with pymupdf.open("pdf", data) as result:
        left = sorted(_left(result))
        if left:
            raise ConversionError(f"This PDF still had {' and '.join(left)} after cleaning, so nothing was saved.")
    target.write_bytes(data)
    return target


def _without_traces(document: pymupdf.Document, xref: int) -> None:
    try:
        keys = document.xref_get_keys(xref)
    except (RuntimeError, ValueError):
        return
    kind = document.xref_get_key(xref, "Type")[1]
    for key in ("AA", "PieceInfo", "LastModified", "Metadata", *(("OpenAction",) if kind == "/Catalog" else ())):
        if key not in keys:
            continue
        if key != "OpenAction" or document.xref_get_key(xref, key)[0] != "array":
            document.xref_set_key(xref, key, "null")
    for path, subtype in (("A", "A/S"), ("", "S")):
        if document.xref_get_key(xref, subtype)[1] in ("/JavaScript", "/Launch"):
            if path:
                document.xref_set_key(xref, path, "null")
            else:
                document.update_object(xref, "<<>>")


def _left(document: pymupdf.Document) -> set[str]:
    found = {"details of its author"} if any((document.metadata or {}).get(k) for k in ("author", "title", "subject", "keywords", "creator", "producer")) else set()
    if document.get_xml_metadata():
        found.add("details of its author")
    for xref in range(1, document.xref_length()):
        text = re.sub(r"\((?:\\.|[^()\\])*\)", "()", document.xref_object(xref, compressed=True))
        found |= {name for word, name in _TRACES.items() if re.search(rf"/{word}(?![A-Za-z])", text)}
    return found


def as_pictures(source: Path, target: Path, dpi: int = 150) -> Path:
    with _open_pdf(source) as document, pymupdf.open() as output:
        for n, page in enumerate(document):
            current_task().verify()
            fits = min(dpi / 72, (60_000_000 / max(1, page.rect.width * page.rect.height)) ** 0.5)
            drawing = page.get_pixmap(matrix=pymupdf.Matrix(fits, fits), alpha=False)
            data = min(drawing.tobytes("png"), drawing.tobytes("jpeg", jpg_quality=88), key=len)
            sheet = output.new_page(width=page.rect.width, height=page.rect.height)
            sheet.insert_image(sheet.rect, stream=data)
            current_task().progress((n + 1) / document.page_count)
        output.save(str(target), garbage=3, deflate=True)
    return target


def dark_mode(source: Path, target: Path) -> Path:
    with _open_pdf(source) as document:
        for page in document:
            page.remove_rotation()
            page.draw_rect(page.rect, color=None, fill=(1, 1, 1), overlay=False)
            layer = page.add_rect_annot(page.rect)
            layer.set_border(width=0)
            layer.set_colors(stroke=(1, 1, 1), fill=(1, 1, 1))
            layer.update(blend_mode=pymupdf.PDF_BM_Difference)
        document.bake(annots=True, widgets=False)
        document.save(str(target), garbage=3, deflate=True)
    return target


def to_text(source: Path, target: Path) -> Path:
    with _open_item(source) as document:
        text = "\n\n".join(page.get_text("text", sort=True).strip() for page in document)
    if not text.strip():
        raise ConversionError("It has no text: it looks scanned. Use “Read text (OCR)”.")
    target.write_text(text + "\n", encoding="utf-8")
    return target


def to_markdown(source: Path, target: Path) -> Path:
    from collections import Counter

    with _open_item(source) as document:
        sizes: Counter[int] = Counter()
        for page in document:
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", ()):
                    for segment in line["spans"]:
                        sizes[round(segment["size"])] += len(segment["text"].strip())
        if not sizes:
            raise ConversionError("It has no text: it looks scanned. Use “Read text (OCR)”.")
        body = sizes.most_common(1)[0][0]
        titles = sorted((t for t in sizes if t > body + 1), reverse=True)[:4]
        parts: list[str] = []
        for page in document:
            tables = page.find_tables().tables
            elements = [(t.bbox[1], t.to_markdown().strip()) for t in tables]
            for block in page.get_text("dict", sort=True)["blocks"]:
                if "lines" not in block:
                    continue
                center = pymupdf.Point((block["bbox"][0] + block["bbox"][2]) / 2,
                                       (block["bbox"][1] + block["bbox"][3]) / 2)
                if any(center in pymupdf.Rect(t.bbox) for t in tables):
                    continue
                segments = [s for l in block["lines"] for s in l["spans"]]
                text = " ".join(
                    "".join(s["text"] for s in l["spans"]).strip() for l in block["lines"]
                ).strip()
                if not text:
                    continue
                size_value = round(max(s["size"] for s in segments))
                if size_value in titles and len(text) < 200:
                    text = "#" * (titles.index(size_value) + 1) + " " + text
                elif text[0] in "•●▪◦‣":
                    text = "- " + text[1:].strip()
                elif all(s["flags"] & 16 for s in segments if s["text"].strip()):
                    text = f"**{text}**"
                elements.append((block["bbox"][1], text))
            parts.extend(t for _, t in sorted(elements, key=lambda e: e[0]))
    target.write_text("\n\n".join(parts) + "\n", encoding="utf-8")
    return target


def to_html(source: Path, target: Path) -> Path:
    with _open_pdf(source) as document:
        pages = "".join(f"<section>{p.get_text('html')}</section>" for p in document)
    target.write_text(
        f"<!doctype html><meta charset=utf-8><title>{html.escape(source.stem)}</title>"
        "<style>body{background:#e9ebee;margin:24px}section{margin:0 auto 24px;"
        "width:fit-content;background:#fff;position:relative}section>div{position:relative}</style>"
        + pages,
        encoding="utf-8",
    )
    return target


def to_svg(source: Path, target: Path) -> Path:
    with _open_pdf(source) as document:
        for n, page in enumerate(document, start=1):
            path = target if n == 1 else target.with_name(f"{target.stem}_{n}.svg")
            path.write_text(page.get_svg_image(), encoding="utf-8")
    return target


def to_cbz(source: Path, target: Path, dpi: int = 170) -> Path:
    with _open_pdf(source) as document, zipfile.ZipFile(target, "w") as comic:
        for n, page in enumerate(document, start=1):
            current_task().verify()
            map_view = page.get_pixmap(dpi=dpi, alpha=False)
            comic.writestr(f"{n:04}.jpg", map_view.tobytes("jpeg", jpg_quality=88))
            current_task().progress(n / document.page_count)
    return target


def long_image(source: Path, target: Path, width: int = 1200) -> Path:
    from PIL import Image

    with _open_pdf(source) as document:
        sheets, height = [], 0
        for page in document:
            zoom = width / page.rect.width
            map_view = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            sheet = Image.frombytes("RGB", (map_view.width, map_view.height), map_view.samples)
            height += sheet.height
            if height > 60_000:
                raise ConversionError("Too many pages for a single image. Try JPG or CBZ.")
            sheets.append(sheet)
    canvas = Image.new("RGB", (max(h.width for h in sheets), height), (255, 255, 255))
    y = 0
    for sheet in sheets:
        canvas.paste(sheet, (0, y))
        y += sheet.height
    canvas.save(target, optimize=True)
    return target


def extract_images(source: Path, folder: Path) -> Path:
    with _open_pdf(source) as document:
        previews = {i[0] for page in document for i in page.get_images(full=True)}
        if not previews:
            raise ConversionError("The PDF has no embedded images.")
        folder.mkdir(parents=True)
        for n, xref in enumerate(sorted(previews), start=1):
            image = document.extract_image(xref)
            if image:
                (folder / f"image_{n:03}.{image['ext']}").write_bytes(image["image"])
    return folder


def document_to_pdf(source: Path, target: Path) -> Path:
    with _open_item(source) as document:
        if document.is_pdf:
            document.save(str(target), garbage=3, deflate=True)
            return target
        if document.is_reflowable:
            document.layout(width=420, height=595, fontsize=11)
        index = document.get_toc()
        with pymupdf.open("pdf", document.convert_to_pdf()) as pdf:
            if index:
                try:
                    pdf.set_toc(index)
                except ValueError:
                    pass
            while pdf.page_count > 1 and document.is_reflowable and _is_empty(pdf[0]):
                pdf.delete_page(0)
            pdf.save(str(target), garbage=3, deflate=True)
    return target


def from_illustrator(source: Path, target: Path) -> Path:
    data = source.read_bytes()
    if b"%PDF-" not in data[:1024]:
        raise ConversionError("This drawing was saved without its PDF copy. In Illustrator, save it again with “Create PDF Compatible File” on.")
    with tempfile.TemporaryDirectory(prefix="alidade-ai-", ignore_cleanup_errors=True) as tmp:
        step = Path(tmp) / f"{source.stem}.pdf"
        step.write_bytes(data)
        kind = target.suffix.lower()
        if kind == ".pdf":
            return document_to_pdf(step, target)
        if kind == ".svg":
            return to_svg(step, target)
        from ..converters import render_pdf_to_image
        from ..kinds import format_of

        return render_pdf_to_image(step, target, format_of(target)).output_path or target


def _is_empty(page: pymupdf.Page) -> bool:
    return not (page.get_text().strip() or page.get_images() or page.get_drawings())


def _find_edge() -> Path | None:
    for base in (r"C:\Program Files (x86)", r"C:\Program Files"):
        path = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        if path.is_file():
            return path
    found = shutil.which("msedge")
    return Path(found) if found else None


def print_with_edge(source: Path, target: Path) -> bool:
    edge = _find_edge()
    if edge is None:
        return False
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        output = Path(profile) / "output.pdf"
        try:
            run_action(
                [
                    str(edge), "--headless", "--disable-gpu", "--no-first-run",
                    "--disable-extensions", f"--user-data-dir={Path(profile) / 'profile'}",
                    "--no-pdf-header-footer", f"--print-to-pdf={output}",
                    source.resolve().as_uri(),
                ],
                timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
        if not output.is_file() or not output.stat().st_size:
            return False
        shutil.copyfile(output, target)
    return True


def html_to_pdf(source: Path, target: Path) -> Path:
    if print_with_edge(source, target):
        return target
    story = pymupdf.Story(
        source.read_text(encoding="utf-8", errors="replace"), archive=str(source.parent)
    )
    memory = io.BytesIO()
    writer = pymupdf.DocumentWriter(memory)
    sheet = pymupdf.paper_rect("a4")
    remaining = 1
    while remaining:
        device_name = writer.begin_page(sheet)
        remaining, _ = story.place(sheet + (50, 50, -50, -50))
        story.draw(device_name)
        writer.end_page()
    writer.close()
    target.write_bytes(memory.getvalue())
    return target
