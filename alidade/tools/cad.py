from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

from ..processes import ConversionError, run_action

_LENGTH, _SHORT, _MARGIN = 420, 297, 8

logging.getLogger("fontTools").setLevel(logging.ERROR)


def locate_autocad() -> Path | None:
    base = Path(r"C:\Program Files\Autodesk")
    consoles = sorted(base.glob("AutoCAD 20*/accoreconsole.exe"), reverse=True)
    return consoles[0] if consoles else None


def _autocad(source: Path, target: Path) -> None:
    console = locate_autocad()
    if console is None:
        raise ConversionError("Saving as DWG needs AutoCAD installed.")
    with tempfile.TemporaryDirectory(prefix="alidade-cad-", ignore_cleanup_errors=True) as tmp:
        entry = Path(tmp) / f"input{source.suffix.lower()}"
        output = Path(tmp) / f"output{target.suffix.lower()}"
        shutil.copyfile(source, entry)
        script = Path(tmp) / "steps.scr"
        order = f'_.DXFOUT\n"{output}"\n16\n' if output.suffix == ".dxf" else f'_.SAVEAS\n2018\n"{output}"\n'
        script.write_text(f"FILEDIA\n0\n{order}_.QUIT\n_Y\n", encoding="mbcs")
        try:
            run_action([str(console), "/i", str(entry), "/s", str(script)], timeout=240, cwd=tmp)
        except subprocess.TimeoutExpired:
            raise ConversionError("AutoCAD took too long to open the drawing.") from None
        if not output.is_file() or not output.stat().st_size:
            raise ConversionError("AutoCAD couldn't convert the drawing: it may be damaged, or AutoCAD may be asking for a license.")
        shutil.move(output, target)


def to_dxf(source: Path, target: Path) -> Path:
    from ..config import Config
    from . import libredwg

    if locate_autocad() is None or "autocad" in Config.load().offline_engines:
        return libredwg.to_dxf(source, target)
    try:
        _autocad(source, target)
    except ConversionError:
        if libredwg.locate() is None:
            raise
        libredwg.to_dxf(source, target)
    return target


def _read(source: Path):
    import ezdxf
    from ezdxf import recover

    try:
        return ezdxf.readfile(source)
    except OSError as e:
        raise ConversionError(f"{source.name} isn't a valid DXF.") from e
    except ezdxf.DXFError:
        try:
            return recover.readfile(source)[0]
        except (OSError, ezdxf.DXFError) as e:
            raise ConversionError(f"{source.name} is damaged and couldn't be read.") from e


def _ensure_letters(document) -> None:
    from ezdxf.fonts import fonts

    used_ones: dict[str, set[str]] = {}
    for entity in document.entitydb.values():
        kind = entity.dxftype()
        if kind in ("TEXT", "ATTRIB", "ATTDEF", "MTEXT"):
            text = entity.plain_text() if kind in ("TEXT", "MTEXT") else entity.dxf.text
            used_ones.setdefault(entity.dxf.get("style", "Standard").lower(), set()).update(c for c in text if ord(c) > 32)
    for style_text in document.styles:
        letters = used_ones.get(style_text.dxf.name.lower())
        if not letters:
            continue
        try:
            table = fonts.font_manager.get_ttf_font(fonts.resolve_font_face(style_text.dxf.font).filename).getBestCmap() or {}
        except Exception:
            table = {}
        if any(ord(c) not in table for c in letters):
            style_text.dxf.font = "arial.ttf"


def _draw(document, space, engine):
    from ezdxf.addons.drawing import Frontend, RenderContext
    from ezdxf.addons.drawing.config import BackgroundPolicy, Configuration

    context = RenderContext(document)
    context.set_current_layout(space)
    Frontend(context, engine, Configuration(background_policy=BackgroundPolicy.WHITE)).draw_layout(space)
    return engine


def _page(space):
    from ezdxf import bbox
    from ezdxf.addons.drawing.layout import Margins, Page

    box = bbox.extents(space, fast=True)
    vertical = box.has_data and box.size.y > box.size.x
    width, height = (_SHORT, _LENGTH) if vertical else (_LENGTH, _SHORT)
    return Page(width, height, margins=Margins.all(_MARGIN))


def _pdf(document, target: Path) -> None:
    import pymupdf
    from ezdxf.addons.drawing.layout import Page, Settings
    from ezdxf.addons.drawing.pymupdf import PyMuPdfBackend

    with pymupdf.open() as output:
        model = document.modelspace()
        spaces = [(model, _page(model), Settings())] if len(model) else []
        for name in document.layout_names_in_taborder():
            space = document.layout(name)
            windows = [v for v in space.query("VIEWPORT") if v.dxf.get("id", 1) != 1]
            if name != "Model" and (windows or len(space.query("*!VIEWPORT"))):
                spaces.append((space, Page.from_dxf_layout(space), Settings()))
        for space, page, settings in spaces:
            drawing = _draw(document, space, PyMuPdfBackend())
            try:
                data = drawing.get_pdf_bytes(page, settings=settings)
            except ValueError as e:
                if "empty bounding box" not in str(e):
                    raise
                continue
            with pymupdf.open(stream=data, filetype="pdf") as sheet:
                output.insert_pdf(sheet)
        if not output.page_count:
            raise ConversionError("The drawing is empty.")
        output.save(str(target), garbage=3, deflate=True)


def _export(source: Path, target: Path) -> None:
    document = _read(source)
    _ensure_letters(document)
    ext = target.suffix.lower()
    if ext == ".pdf":
        _pdf(document, target)
        return
    model = document.modelspace()
    if not len(model):
        raise ConversionError("The drawing's model space is empty: try converting it to PDF.")
    if ext == ".svg":
        from ezdxf.addons.drawing.svg import SVGBackend

        from . import svg

        drawing = _draw(document, model, SVGBackend()).get_string(_page(model))
        target.write_bytes(svg.without_sheets(drawing.encode("utf-8")))
    else:
        from ezdxf.addons.drawing.pymupdf import PyMuPdfBackend

        data = _draw(document, model, PyMuPdfBackend()).get_pixmap_bytes(_page(model), fmt="png", dpi=250)
        target.write_bytes(data)


def from_dwfx(source: Path, target: Path) -> Path:
    import pymupdf

    try:
        with pymupdf.open(str(source), filetype="xps") as sheets:
            data = sheets.convert_to_pdf() if sheets.page_count else b""
    except (RuntimeError, ValueError) as e:
        raise ConversionError(f"Couldn't open {source.name}: it's damaged, locked with a password or not a DWFx.") from e
    if not data:
        raise ConversionError("This DWFx has no 2D sheets. 3D models inside a DWFx can't be converted.")
    if target.suffix.lower() == ".pdf":
        with pymupdf.open("pdf", data) as pdf:
            pdf.save(str(target), garbage=3, deflate=True)
        return target
    from ..converters import render_pdf_to_image
    from ..kinds import format_of

    with tempfile.TemporaryDirectory(prefix="alidade-cad-", ignore_cleanup_errors=True) as tmp:
        pdf_file = Path(tmp) / "sheets.pdf"
        pdf_file.write_bytes(data)
        return render_pdf_to_image(pdf_file, target, format_of(target)).output_path or target


def convert(source: Path, target: Path) -> Path:
    enters, comes_out = source.suffix.lower(), target.suffix.lower()
    if comes_out == ".dwg":
        _autocad(source, target)
    elif enters == ".dwg" and comes_out == ".dxf":
        to_dxf(source, target)
    elif enters == ".dwg":
        with tempfile.TemporaryDirectory(prefix="alidade-cad-", ignore_cleanup_errors=True) as tmp:
            step = Path(tmp) / "drawing.dxf"
            to_dxf(source, step)
            _export(step, target)
    else:
        _export(source, target)
    return target
