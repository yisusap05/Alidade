from __future__ import annotations

import atexit
import base64
import functools
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import winreg
import zipfile
import importlib
from collections.abc import Callable
from dataclasses import replace
from io import BytesIO
from pathlib import Path

from .config import APP_DIR, Config
from .processes import Cancelled, run_action, explain, current_task
from .kinds import (
    FORMATS_3D,
    LEGACY_FORMATS,
    DIAGRAM_FORMATS,
    MAIL_FORMATS,
    AUDIO_FORMATS,
    DATA_TARGET_FORMATS,
    DATA_SOURCE_FORMATS,
    EBOOK_FORMATS,
    FONT_FORMATS,
    IMAGE_FORMATS,
    BOOK_FORMATS,
    MAP_FORMATS,
    MARKUP_FORMATS,
    OFFICE_FORMATS,
    PANDOC_FORMATS,
    DRAWING_FORMATS,
    SUBTITLE_FORMATS,
    VIDEO_FORMATS,
    Format,
    Request,
    Result,
)


def _in_development() -> list[Path]:
    folder = Path(sys.executable).resolve().parent.parent
    if folder.name != "dist" or not (folder.parent / "Alidade.spec").is_file():
        return []
    return [folder.parent / "libreoffice" / "program"]


def locate_libreoffice() -> Path | None:
    directories: list[Path] = []
    on_path = shutil.which("soffice")
    if on_path:
        directories.append(Path(on_path).parent)
    directories.extend(
        [
            APP_DIR / "engines" / "libreoffice" / "program",
            Path(r"C:\Program Files\LibreOffice\program"),
            Path(r"C:\Program Files (x86)\LibreOffice\program"),
            Path(sys.executable).resolve().parent / "libreoffice" / "program",
            *_in_development(),
            Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
            / "libreoffice"
            / "program",
        ]
    )
    for directory in directories:
        for name in ("soffice.com", "soffice.exe"):
            candidate = directory / name
            if candidate.exists():
                return candidate
    return None


def locate_ffmpeg() -> Path | None:
    candidates = [
        APP_DIR / "engines" / "ffmpeg" / "bin" / "ffmpeg.exe",
        Path(sys.executable).resolve().parent
        / "engines"
        / "ffmpeg"
        / "bin"
        / "ffmpeg.exe",
        Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
        / "engines"
        / "ffmpeg"
        / "bin"
        / "ffmpeg.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    found = shutil.which("ffmpeg")
    return Path(found) if found else None


def locate_pandoc() -> Path | None:
    candidates = [
        APP_DIR / "engines" / "pandoc" / "pandoc.exe",
        Path(sys.executable).resolve().parent / "engines" / "pandoc" / "pandoc.exe",
        Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
        / "engines"
        / "pandoc"
        / "pandoc.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    found = shutil.which("pandoc")
    return Path(found) if found else None


def _find_engine(
    config: Config | None,
    engine_id: str,
    names: tuple[str, ...],
    locate: Callable[[], Path | None],
) -> Path | None:
    current_config = config or Config.load()
    if engine_id in current_config.offline_engines:
        return None
    path = current_config.engine_paths.get(engine_id, "")
    if path:
        candidate = Path(path)
        if candidate.is_file():
            return candidate
        if candidate.is_dir():
            for name in names:
                child = candidate / name
                if child.is_file():
                    return child
    return locate()


def find_libreoffice(config: Config | None = None) -> Path | None:
    return _find_engine(
        config,
        "libreoffice",
        ("soffice.com", "soffice.exe"),
        locate_libreoffice,
    )


def find_ffmpeg(config: Config | None = None) -> Path | None:
    return _find_engine(
        config,
        "ffmpeg",
        ("ffmpeg.exe", "ffmpeg"),
        locate_ffmpeg,
    )


def find_pandoc(config: Config | None = None) -> Path | None:
    return _find_engine(
        config,
        "pandoc",
        ("pandoc.exe", "pandoc"),
        locate_pandoc,
    )


_LIBREOFFICE_LOCK = threading.Lock()
_SAVED_PROFILE = APP_DIR / "libreoffice-profile"


def _libreoffice_profile() -> Path:
    return Path(tempfile.gettempdir()) / f"alidade_lo_profile_{os.getpid()}"


def clean_libreoffice_profile() -> None:
    profile = _libreoffice_profile()
    if profile.exists():
        shutil.rmtree(profile, ignore_errors=True)


def _mark(soffice: Path) -> str:
    return f"{soffice}\n{soffice.stat().st_mtime_ns}"


def _prepare_profile(soffice: Path) -> Path:
    profile = _libreoffice_profile()
    if not profile.exists():
        atexit.register(clean_libreoffice_profile)
        try:
            if (_SAVED_PROFILE / "mark.txt").read_text("utf-8") == _mark(soffice):
                shutil.copytree(_SAVED_PROFILE, profile)
        except OSError:
            shutil.rmtree(profile, ignore_errors=True)
    return profile


def libreoffice_first_run() -> bool:
    profile = _libreoffice_profile()
    return profile.exists() and not (profile / "mark.txt").exists()


def _save_profile(soffice: Path) -> None:
    profile, new_item = _libreoffice_profile(), _SAVED_PROFILE.with_name(f"{_SAVED_PROFILE.name}-{os.getpid()}")
    if (profile / "mark.txt").exists():
        return
    try:
        (profile / "mark.txt").write_text(_mark(soffice), "utf-8")
        shutil.copytree(profile, new_item, ignore=shutil.ignore_patterns(".lock", "cache", "crash"))
        shutil.rmtree(_SAVED_PROFILE, ignore_errors=True)
        os.replace(new_item, _SAVED_PROFILE)
    except OSError:
        shutil.rmtree(new_item, ignore_errors=True)


class _Job:
    def __init__(self, soffice: Path, source: Path, ext: str, output: Path) -> None:
        self.soffice, self.source, self.ext, self.output = soffice, source, ext, output
        self.done = False
        self.detail = ""

    @property
    def generated(self) -> Path:
        return self.output / f"{self.source.stem}.{self.ext}"


_JOBS: list[_Job] = []
_JOBS_LOCK = threading.Lock()


def _assign_job(mine: _Job) -> None:
    with _JOBS_LOCK:
        _JOBS.append(mine)
    try:
        with _LIBREOFFICE_LOCK:
            if mine.done:
                return
            current_task().verify()
            time.sleep(0.05)
            batch, names = [mine], {mine.source.stem.lower()}
            with _JOBS_LOCK:
                for other in _JOBS:
                    if (other.soffice, other.ext) == (mine.soffice, mine.ext) and other.source.stem.lower() not in names and len(batch) < 20:
                        batch.append(other)
                        names.add(other.source.stem.lower())
            if len(batch) > 1:
                try:
                    _launch_libreoffice(batch)
                except subprocess.TimeoutExpired:
                    pass
            if not mine.done:
                _launch_libreoffice([mine])
                mine.done = True
    finally:
        with _JOBS_LOCK:
            _JOBS.remove(mine)


def _launch_libreoffice(batch: list[_Job]) -> None:
    soffice, ext = batch[0].soffice, batch[0].ext
    profile = _prepare_profile(soffice)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        process = run_action(
            [str(soffice), f"-env:UserInstallation={profile.as_uri()}", "--headless", "--norestore", "--convert-to", ext,
             "--outdir", tmp, *(str(e.source) for e in batch)], timeout=180 + 20 * (len(batch) - 1))
        for job in batch:
            done = Path(tmp) / job.generated.name
            job.detail = process.stderr.strip() or process.stdout.strip() or "no details"
            if done.exists() and job.output.is_dir():
                shutil.move(done, job.generated)
                job.done = True
    if batch[0].done:
        _save_profile(soffice)


def _png_image(source: Path) -> tuple[BytesIO, tuple[int, int]]:
    from .tools import image

    open_one = image.open_item(source)
    if open_one.mode not in ("RGB", "RGBA", "L"):
        open_one = image._rgb(open_one)
    buffer = BytesIO()
    open_one.save(buffer, format="PNG")
    buffer.seek(0)
    return buffer, open_one.size


def convert_pdf_to_docx_with_pdf2docx(request: Request) -> Result:
    from pdf2docx import Converter

    request.target.parent.mkdir(parents=True, exist_ok=True)
    try:
        converter = Converter(str(request.source))
        try:
            converter.convert(str(request.target))
        finally:
            converter.close()
    except Exception as e:
        return Result(False, error=f"Error converting PDF to DOCX: {e}")
    return Result(True, output_path=request.target)


def convert_pdf_to_docx_basic(request: Request) -> Result:
    import pymupdf
    from docx import Document

    document = Document()
    with pymupdf.open(str(request.source)) as pdf:
        for page in pdf:
            for block in page.get_text("blocks"):
                text = str(block[4]).strip()
                if text:
                    document.add_paragraph(text)
    request.target.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(request.target))
    return Result(True, output_path=request.target)


def pdf_pages(source: Path) -> int:
    import pymupdf

    with pymupdf.open(str(source)) as pdf:
        return pdf.page_count


def convert_pdf_to_docx(request: Request) -> Result:
    request.target.parent.mkdir(parents=True, exist_ok=True)
    pages = pdf_pages(request.source)
    timeout = min(600, max(60, pages * 8))
    if getattr(sys, "frozen", False):
        base = [sys.executable]
    else:
        base = [sys.executable, str(Path(__file__).resolve().parent.parent / "main.py")]
    command = base + ["--pdf-to-docx", str(request.source), str(request.target)]
    try:
        process = run_action(
            command,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return convert_pdf_to_docx_basic(request)
    if process.returncode == 0 and request.target.exists():
        return Result(True, output_path=request.target)
    return convert_pdf_to_docx_basic(request)


def convert_pdf_to_xlsx(request: Request) -> Result:
    import pymupdf
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    book = Workbook()
    sheet = book.active
    sheet.title = "Data"

    def write(row: int, column: int, value: object) -> None:
        cell = sheet.cell(row=row, column=column)
        if isinstance(value, str):
            cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)
            cell.data_type = "s"
        else:
            cell.value = value

    current_row = 1
    with pymupdf.open(str(request.source)) as document:
        for page in document:
            tables = page.find_tables()
            if tables.tables:
                for table in tables.tables:
                    for row in table.extract():
                        for column, value in enumerate(row, start=1):
                            write(current_row, column, value)
                        current_row += 1
                    current_row += 1
            else:
                text = page.get_text("text").strip()
                if text:
                    for line in text.splitlines():
                        write(current_row, 1, line)
                        current_row += 1
                    current_row += 1
    request.target.parent.mkdir(parents=True, exist_ok=True)
    book.save(str(request.target))
    return Result(True, output_path=request.target)


def convert_pdf_to_pptx(request: Request) -> Result:
    from .tools.slides import pdf_to_pptx

    request.target.parent.mkdir(parents=True, exist_ok=True)
    return Result(True, output_path=pdf_to_pptx(request.source, request.target))


def read_text_file(path: Path) -> str:
    data = path.read_bytes()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def convert_with_libreoffice(
    request: Request, config: Config | None = None
) -> Result:
    current_config = config or Config.load()
    if request.source_format != Format.TXT:
        return _with_libreoffice(request, current_config)
    with tempfile.TemporaryDirectory(prefix="alidade-txt-", ignore_cleanup_errors=True) as tmp:
        copy_of = Path(tmp) / request.source.name
        copy_of.write_text(read_text_file(request.source), encoding="utf-8-sig", newline="")
        return _with_libreoffice(replace(request, source=copy_of), current_config)


def _with_libreoffice(request: Request, current_config: Config) -> Result:
    soffice = find_libreoffice(current_config)
    if soffice is None:
        if "libreoffice" in current_config.offline_engines:
            return Result(
                False,
                error="LibreOffice is turned off. Turn it on in Engines.",
            )
        return convert_with_office(request)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        job = _Job(Path(soffice), request.source, request.target_format.value, Path(tmp))
        try:
            _assign_job(job)
        except subprocess.TimeoutExpired:
            return Result(
                False, error="LibreOffice took too long to convert the file."
            )
        generated = job.generated
        if not generated.exists():
            detail = job.detail
            if "could not be loaded" in detail or "no export filter" in detail:
                return Result(False, error=f"LibreOffice can't open {request.source.name}. It may be damaged or locked with a password.")
            return Result(False, error=f"LibreOffice didn't produce the file: {detail}")
        request.target.parent.mkdir(parents=True, exist_ok=True)
        temporary = request.target.with_name(f".{request.target.name}.tmp")
        try:
            shutil.copyfile(str(generated), str(temporary))
            os.replace(str(temporary), str(request.target))
        finally:
            if temporary.exists():
                temporary.unlink()
    return Result(True, output_path=request.target)


def render_pdf_to_image(
    pdf: Path, target: Path, fmt: Format, dpi: int = 150
) -> Result:
    import pymupdf

    with pymupdf.open(str(pdf)) as document:
        pages = list(document)
        if not pages:
            return Result(False, error="The PDF has no pages.")
        target.parent.mkdir(parents=True, exist_ok=True)
        first_one: Path | None = None
        for index, page in enumerate(pages, start=1):
            map_view = page.get_pixmap(dpi=dpi, alpha=False)
            if index == 1:
                path = target
                first_one = path
            else:
                path = target.with_name(f"{target.stem}_{index}{target.suffix}")
            if fmt == Format.JPG:
                map_view.save(str(path), jpg_quality=90)
            else:
                map_view.save(str(path))
        return Result(True, output_path=first_one)


def convert_image_to_office(request: Request) -> Result:
    request.target.parent.mkdir(parents=True, exist_ok=True)
    target = str(request.target)
    if request.target_format == Format.PDF:
        from .tools.image import merge_into_pdf

        merge_into_pdf([request.source], request.target)
    elif request.target_format == Format.DOCX:
        from docx import Document
        from docx.shared import Inches

        buffer, _ = _png_image(request.source)
        document = Document()
        document.add_picture(buffer, width=Inches(6))
        document.save(target)
    elif request.target_format == Format.XLSX:
        from openpyxl import Workbook
        from openpyxl.drawing.image import Image as SheetImage

        buffer, _ = _png_image(request.source)
        book = Workbook()
        book.active.add_image(SheetImage(buffer), "A1")
        book.save(target)
    elif request.target_format == Format.PPTX:
        from pptx import Presentation
        from pptx.util import Emu

        buffer, (image_width, image_height) = _png_image(request.source)
        presentation = Presentation()
        slide_width_px = int(presentation.slide_width)
        slide_height_px = int(presentation.slide_height)
        scale = min(slide_width_px / image_width, slide_height_px / image_height)
        width, height = int(image_width * scale), int(image_height * scale)
        presentation.slides.add_slide(presentation.slide_layouts[6]).shapes.add_picture(
            buffer,
            Emu((slide_width_px - width) // 2),
            Emu((slide_height_px - height) // 2),
            Emu(width),
            Emu(height),
        )
        presentation.save(target)
    else:
        return Result(False, error="This conversion isn't supported.")
    return Result(True, output_path=request.target)


def _is_pandoc_conversion(source: Format, target: Format) -> bool:
    if source == target:
        return False
    if source not in PANDOC_FORMATS or target not in PANDOC_FORMATS:
        return False
    return (
        source in MARKUP_FORMATS
        or target in MARKUP_FORMATS
        or source == Format.EPUB
        or target == Format.EPUB
    )


_PANDOC_FORMAT_IDS: dict[Format, tuple[str, str, bool]] = {
    Format.MD: ("markdown", "markdown", False),
    Format.HTML: ("html", "html", True),
    Format.TEX: ("latex", "latex", True),
    Format.RST: ("rst", "rst", True),
    Format.ORG: ("org", "org", True),
    Format.ADOC: ("asciidoc", "asciidoc", True),
    Format.DOCX: ("docx", "docx", False),
    Format.ODT: ("odt", "odt", False),
    Format.TXT: ("markdown", "plain", False),
    Format.RTF: ("rtf", "rtf", True),
    Format.EPUB: ("epub", "epub", False),
}


_IN_TEXT = {Format.TXT, Format.MD, Format.TEX, Format.RST, Format.ORG, Format.ADOC}


def _is_utf8(path: Path) -> bool:
    try:
        path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def convert_with_pandoc(
    request: Request, config: Config | None = None
) -> Result:
    current_config = config or Config.load()
    pandoc = find_pandoc(current_config)
    if pandoc is None:
        if "pandoc" in current_config.offline_engines:
            return Result(
                False,
                error="Pandoc is turned off. Turn it on in Engines.",
            )
        return Result(
            False,
            error="Pandoc isn't installed. Get it from Engines.",
        )
    source_format_id = _PANDOC_FORMAT_IDS.get(request.source_format)
    target_format_id = _PANDOC_FORMAT_IDS.get(request.target_format)
    if source_format_id is None or target_format_id is None:
        return Result(False, error="Pandoc doesn't support this conversion.")
    request.target.parent.mkdir(parents=True, exist_ok=True)
    temporary = request.target.with_name(
        f".{request.target.stem}.tmp{request.target.suffix}"
    )
    command = [
        str(pandoc),
        "-f",
        source_format_id[0],
        "-t",
        target_format_id[1],
        "-o",
        str(temporary),
    ]
    if target_format_id[2]:
        command.append("--standalone")
    title = temporary.with_suffix(".json")
    copy_of = temporary.with_suffix(".text")
    try:
        entry = request.source
        if request.source_format in _IN_TEXT and not _is_utf8(entry):
            copy_of.write_text(read_text_file(entry), encoding="utf-8", newline="")
            command += ["--resource-path", str(entry.parent)]
            entry = copy_of
        command.append(str(entry))
        if request.target_format == Format.EPUB:
            title.write_text(json.dumps({"title": request.source.stem}), encoding="utf-8")
            command += ["--metadata-file", str(title)]
        try:
            process = run_action(
                command,
                timeout=180,
            )
        except subprocess.TimeoutExpired:
            return Result(
                False, error="Pandoc took too long to convert the file."
            )
        if (
            process.returncode != 0
            or not temporary.exists()
            or temporary.stat().st_size == 0
        ):
            detail = process.stderr.strip() or ("it's empty." if process.returncode == 0 else "no details")
            if "Couldn't extract" in detail:
                return Result(False, error=f"Couldn't open {request.source.name}: it's damaged or not valid.")
            detail = " ".join(re.sub(r'Error at "[^"]*"', "error at", detail).split())[:300]
            return Result(
                False, error=f"Pandoc couldn't convert the file: {detail}"
            )
        os.replace(temporary, request.target)
    finally:
        temporary.unlink(missing_ok=True)
        title.unlink(missing_ok=True)
        copy_of.unlink(missing_ok=True)
    return Result(True, output_path=request.target)


_FFMPEG_VIDEO_ARGS: dict[Format, list[str]] = {
    Format.MP4: [
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
    ],
    Format.MKV: [
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
    ],
    Format.MOV: [
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
    ],
    Format.AVI: ["-c:v", "mpeg4", "-q:v", "5", "-c:a", "libmp3lame", "-b:a", "192k"],
    Format.WMV: ["-c:v", "wmv2", "-b:v", "2M", "-c:a", "wmav2", "-b:a", "192k"],
    Format.FLV: [
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
    ],
    Format.WEBM: ["-c:v", "libvpx", "-b:v", "2M", "-c:a", "libvorbis", "-q:a", "4"],
    Format.MPEG: [
        "-c:v",
        "mpeg1video",
        "-r",
        "25",
        "-b:v",
        "2M",
        "-c:a",
        "mp2",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-b:a",
        "192k",
    ],
    Format.TRESGP: [
        "-c:v",
        "libx264",
        "-profile:v",
        "baseline",
        "-level",
        "3.0",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-b:a",
        "128k",
    ],
}


def convert_with_ffmpeg(
    request: Request, config: Config | None = None
) -> Result:
    current_config = config or Config.load()
    ffmpeg = find_ffmpeg(current_config)
    if ffmpeg is None:
        if "ffmpeg" in current_config.offline_engines:
            return Result(
                False,
                error="FFmpeg is turned off. Turn it on in Engines.",
            )
        return Result(
            False,
            error="FFmpeg isn't installed. Get it from Engines.",
        )
    request.target.parent.mkdir(parents=True, exist_ok=True)
    temporary = request.target.with_name(
        f".{request.target.stem}.tmp{request.target.suffix}"
    )
    from .tools import media

    info = media.Info(request.source)
    arguments = ["-i", str(request.source)]
    if request.target_format in AUDIO_FORMATS:
        media.require_audio(info)
        arguments.append("-vn")
    else:
        multiple = 8 if request.target_format == Format.MPEG else 2
        arguments += [
            "-vf",
            f"scale=trunc(iw/{multiple})*{multiple}:trunc(ih/{multiple})*{multiple},"
            "format=yuv420p",
            *_FFMPEG_VIDEO_ARGS[request.target_format],
        ]
    try:
        media.run_it([*arguments, *media.channels(request.target)], temporary, info.duration)
        os.replace(temporary, request.target)
    finally:
        temporary.unlink(missing_ok=True)
    return Result(True, output_path=request.target)


def convert_office_to_image(
    request: Request, config: Config | None = None
) -> Result:
    with tempfile.TemporaryDirectory() as tmp:
        temp_pdf = Path(tmp) / f"{request.source.stem}.pdf"
        pdf_request = Request(
            request.source, temp_pdf, request.source_format, Format.PDF
        )
        result = convert_with_libreoffice(pdf_request, config)
        if not result.ok:
            return result
        return render_pdf_to_image(
            temp_pdf, request.target, request.target_format
        )


def _find_executable(
    config: Config, engine_id: str, names: tuple[str, ...], extra_paths: tuple[str, ...]
) -> str | None:
    if engine_id in config.offline_engines:
        return None
    path = config.engine_paths.get(engine_id, "")
    if path:
        candidate = Path(path)
        if candidate.is_file():
            return str(candidate)
        if candidate.is_dir():
            for name in names:
                child = candidate / name
                if child.is_file():
                    return str(child)
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    for extra in (r for pattern in extra_paths for r in sorted(glob.glob(pattern), reverse=True)):
        candidate = Path(extra)
        if candidate.is_file():
            return str(candidate)
        if candidate.is_dir():
            for name in names:
                child = candidate / name
                if child.is_file():
                    return str(child)
    return None


def find_ghostscript(config: Config | None = None) -> str | None:
    current_config = config or Config.load()
    return _find_executable(
        current_config,
        "ghostscript",
        ("gswin64c.exe", "gswin32c.exe", "gs"),
        (
            r"C:\Program Files\gs\gs*\bin\gswin64c.exe",
            r"C:\Program Files (x86)\gs\gs*\bin\gswin32c.exe",
        ),
    )


def find_calibre(config: Config | None = None) -> str | None:
    current_config = config or Config.load()
    return _find_executable(
        current_config,
        "calibre",
        ("ebook-convert.exe", "ebook-convert"),
        (
            r"C:\Program Files\Calibre2\ebook-convert.exe",
            r"C:\Program Files (x86)\Calibre2\ebook-convert.exe",
            r"C:\Program Files\Calibre\ebook-convert.exe",
            r"C:\Program Files (x86)\Calibre\ebook-convert.exe",
        ),
    )


def convert_with_ghostscript(
    request: Request, config: Config | None = None
) -> Result:
    current_config = config or Config.load()
    gs = find_ghostscript(current_config)
    if gs is None:
        if "ghostscript" in current_config.offline_engines:
            return Result(
                False,
                error="Ghostscript is turned off. Turn it on in Engines.",
            )
        return Result(
            False,
            error="Ghostscript isn't installed. Get it from Engines.",
        )
    request.target.parent.mkdir(parents=True, exist_ok=True)
    device_name = {
        Format.PDF: "pdfwrite",
        Format.JPG: "jpeg",
        Format.PNG: "png16m",
    }.get(request.target_format, "pdfwrite")
    density = {
        Format.JPG: "-r150",
        Format.PNG: "-r150",
    }.get(request.target_format, "")
    plain_name = request.target.with_name(f".gs{request.target.suffix}")
    command = [
        gs,
        "-q",
        "-dNOPAUSE",
        "-dBATCH",
        "-dSAFER",
        f"-sDEVICE={device_name}",
    ]
    if density:
        command.append(density)
    command.extend(
        [
            f"-sOutputFile={plain_name}",
            str(request.source),
        ]
    )
    try:
        try:
            process = run_action(
                command,
                timeout=300,
            )
        except subprocess.TimeoutExpired:
            return Result(
                False, error="Ghostscript took too long to process the file."
            )
        if process.returncode != 0 or not plain_name.exists() or plain_name.stat().st_size == 0:
            detail = process.stderr.strip() or process.stdout.strip() or "no details"
            if "Unrecoverable error" in detail:
                return Result(False, error=f"Couldn't open {request.source.name}: it's damaged or not valid.")
            return Result(
                False, error=f"Ghostscript couldn't process the file: {detail}"
            )
        os.replace(plain_name, request.target)
    finally:
        plain_name.unlink(missing_ok=True)
    return Result(True, output_path=request.target)


def convert_with_calibre(
    request: Request, config: Config | None = None
) -> Result:
    current_config = config or Config.load()
    calibre = find_calibre(current_config)
    if calibre is None:
        if "calibre" in current_config.offline_engines:
            return Result(
                False,
                error="Calibre is turned off. Turn it on in Engines.",
            )
        return Result(
            False,
            error="Calibre isn't installed. Get it from Engines.",
        )
    request.target.parent.mkdir(parents=True, exist_ok=True)
    command = [calibre, str(request.source), str(request.target)]
    try:
        try:
            process = run_action(
                command,
                timeout=300,
            )
        except subprocess.TimeoutExpired:
            return Result(
                False, error="Calibre took too long to convert the file."
            )
        if (
            process.returncode != 0
            or not request.target.exists()
            or request.target.stat().st_size == 0
        ):
            detail = process.stderr.strip() or "no details"
            return Result(
                False, error=f"Calibre couldn't convert the file: {detail}"
            )
    finally:
        pass
    return Result(True, output_path=request.target)


_OFFICE: dict[str, tuple[frozenset[Format], dict[Format, int]]] = {
    "Word": (
        frozenset({Format.DOCX, Format.DOC, Format.ODT, Format.RTF, Format.TXT}),
        {Format.PDF: 17, Format.DOCX: 19, Format.RTF: 6, Format.ODT: 23, Format.TXT: 2},
    ),
    "Excel": (
        frozenset({Format.XLSX, Format.XLS, Format.ODS, Format.CSV}),
        {Format.PDF: 0, Format.XLS: 56, Format.ODS: 60, Format.CSV: 62},
    ),
    "PowerPoint": (
        frozenset({Format.PPTX, Format.PPT, Format.ODP}),
        {Format.PDF: 32, Format.PPTX: 24, Format.PPT: 1, Format.ODP: 35},
    ),
}
_OFFICE_LOCK = threading.Lock()


@functools.cache
def _has_program(program: str) -> bool:
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{program}.Application\CLSID"))
    except OSError:
        return False
    return True


def office_program(source: Format, target: Format) -> str:
    if target in (Format.JPG, Format.PNG):
        target = Format.PDF
    for program, (sources, targets) in _OFFICE.items():
        if source in sources and target in targets and _has_program(program):
            return program
    return ""


def convert_with_office(request: Request) -> Result:
    program = office_program(request.source_format, request.target_format)
    if not program:
        return Result(False, error="This conversion needs LibreOffice. Install it from Engines.")
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        return Result(False, error="pywin32 is missing, and Microsoft Office can't be used without it.")
    source = str(request.source.resolve())
    target = str(request.target.resolve())
    code = _OFFICE[program][1][request.target_format]
    request.target.parent.mkdir(parents=True, exist_ok=True)
    pythoncom.CoInitialize()
    try:
        with _OFFICE_LOCK:
            is_open = program == "PowerPoint" and _is_file_open("PowerPoint")
            app = win32com.client.DispatchEx(f"{program}.Application")
            try:
                macros, app.AutomationSecurity = app.AutomationSecurity, 3
                try:
                    _with_office(app, program, request, source, target, code)
                finally:
                    app.AutomationSecurity = macros
            finally:
                if not is_open:
                    app.Quit()
                app = None
    except Exception as e:
        return Result(False, error=f"Microsoft Office error: {e}")
    finally:
        pythoncom.CoUninitialize()
    if not request.target.is_file() or request.target.stat().st_size == 0:
        return Result(False, error="Microsoft Office didn't produce the file.")
    return Result(True, output_path=request.target)


def _is_file_open(program: str) -> bool:
    import pythoncom
    import win32com.client

    try:
        win32com.client.GetActiveObject(f"{program}.Application")
    except pythoncom.com_error:
        return False
    return True


def _with_office(app, program: str, request: Request, source: str, target: str, code: int) -> None:
    to_pdf = request.target_format == Format.PDF
    if program == "Word":
        app.Visible = False
        app.DisplayAlerts = 0
        options = {"Format": 5, "Encoding": 65001} if request.source_format == Format.TXT else {}
        document = app.Documents.Open(source, ConfirmConversions=False, ReadOnly=True, AddToRecentFiles=False, **options)
        try:
            if to_pdf:
                document.ExportAsFixedFormat(target, code)
            elif request.target_format == Format.TXT:
                text = document.Content.Text.replace("\r\x07", "\t").translate({13: "\n", 11: "\n", 12: "\n", 7: "\t"})
                Path(target).write_text(text, encoding="utf-8")
            else:
                in_xml = request.target_format == Format.DOCX
                output = str(Path(target).with_suffix(".xml")) if in_xml else target
                document.SaveAs2(output, FileFormat=code, AddToRecentFiles=False)
                if in_xml:
                    document.Close(False)
                    document = None
                    _docx_from_xml(Path(output), Path(target))
        finally:
            if document is not None:
                document.Close(False)
    elif program == "Excel":
        app.Visible = False
        app.DisplayAlerts = False
        if request.source_format == Format.CSV:
            from .tools import data

            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                book = Path(tmp) / f"{request.source.stem}.xlsx"
                data.convert(request.source, book)
                _save_workbook(app, str(book), target, code, to_pdf)
        else:
            _save_workbook(app, source, target, code, to_pdf)
    else:
        presentation = app.Presentations.Open(source, ReadOnly=True, WithWindow=False)
        try:
            presentation.SaveAs(target, code)
        finally:
            presentation.Close()


def _docx_from_xml(xml: Path, target: Path) -> None:
    from lxml import etree

    ns = "{http://schemas.microsoft.com/office/2006/xmlPackage}"
    kinds = etree.Element("Types", nsmap={None: "http://schemas.openxmlformats.org/package/2006/content-types"})
    try:
        parts = etree.parse(str(xml), etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)).getroot()
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as package:
            for part in parts.iter(f"{ns}part"):
                name = part.get(f"{ns}name")
                etree.SubElement(kinds, "Override", PartName=name, ContentType=part.get(f"{ns}contentType"))
                text = part.find(f"{ns}xmlData")
                datum_value = base64.b64decode(part.findtext(f"{ns}binaryData")) if text is None else etree.tostring(
                    text[0], xml_declaration=True, encoding="UTF-8", standalone=True)
                package.writestr(name.lstrip("/"), datum_value)
            package.writestr("[Content_Types].xml", etree.tostring(kinds, xml_declaration=True, encoding="UTF-8", standalone=True))
    finally:
        xml.unlink(missing_ok=True)


def _save_workbook(app, source: str, target: str, code: int, to_pdf: bool) -> None:
    book = app.Workbooks.Open(source, UpdateLinks=0, ReadOnly=True, AddToMru=False)
    try:
        if to_pdf:
            book.ExportAsFixedFormat(code, target)
        else:
            book.SaveAs(target, FileFormat=code)
    finally:
        book.Close(False)


def _pdf_via_html(request: Request, config: Config) -> Result:
    from .tools import pdf

    with tempfile.TemporaryDirectory() as tmp:
        intermediate = Path(tmp) / f"{request.source.stem}.html"
        step = convert_with_pandoc(
            Request(request.source, intermediate, request.source_format, Format.HTML),
            config,
        )
        if not step.ok:
            return step
        content = intermediate.read_text(encoding="utf-8")
        base = request.source.parent.resolve().as_uri() + "/"
        intermediate.write_text(
            content.replace("<head>", f'<head>\n<base href="{base}">', 1), encoding="utf-8"
        )
        pdf.html_to_pdf(intermediate, request.target)
    return Result(True, output_path=request.target)


Route = tuple[str, Callable[[Request, Config], Result]]


def _own_one(module: str, function: str = "convert", engine: str = "internal") -> Route:
    def call_it(request: Request, _config: Config) -> Result:
        tool = getattr(
            importlib.import_module(f"alidade.tools.{module}"), function
        )
        request.target.parent.mkdir(parents=True, exist_ok=True)
        output = tool(request.source, request.target)
        return Result(True, output_path=output if isinstance(output, Path) and output.exists() else request.target)

    return engine, call_it


def resolve_it(source: Format, target: Format) -> Route | None:
    f = Format
    if source == target:
        return None
    if source in AUDIO_FORMATS | VIDEO_FORMATS:
        if target in AUDIO_FORMATS or (source in VIDEO_FORMATS and target in VIDEO_FORMATS):
            return "ffmpeg", convert_with_ffmpeg
        if source in VIDEO_FORMATS and target in {f.GIF, f.WEBP}:
            return _own_one("media", "gif", "ffmpeg")
        return None
    if source == f.GIF and target in {f.MP4, f.WEBM, f.MOV}:
        return "ffmpeg", convert_with_ffmpeg
    if source == f.PDF:
        if target == f.DOCX:
            return "pdf2docx", lambda p, _c: convert_pdf_to_docx(p)
        if target == f.XLSX:
            return "pymupdf", lambda p, _c: convert_pdf_to_xlsx(p)
        if target == f.PPTX:
            return "pymupdf", lambda p, _c: convert_pdf_to_pptx(p)
        if target in {f.JPG, f.PNG}:
            return "pymupdf", lambda p, _c: render_pdf_to_image(
                p.source, p.target, p.target_format
            )
        own_ones = {f.TXT: "to_text", f.MD: "to_markdown", f.HTML: "to_html", f.SVG: "to_svg", f.CBZ: "to_cbz"}
        return _own_one("pdf", own_ones[target], "pymupdf") if target in own_ones else None
    if source in IMAGE_FORMATS:
        if target == f.SVG:
            return _own_one("image", "vectorize")
        if source == f.SVG and target == f.PDF:
            return _own_one("pdf", "document_to_pdf", "pymupdf")
        if target in {f.PDF, f.DOCX, f.XLSX, f.PPTX}:
            return "pillow", lambda p, _c: convert_image_to_office(p)
        if target in IMAGE_FORMATS and target not in {f.PSD, f.RAW}:
            return _own_one("image", engine="pillow")
        return None
    if source in DRAWING_FORMATS:
        if target in DRAWING_FORMATS | {f.PDF, f.PNG, f.SVG}:
            return _own_one("cad", engine="autocad" if target == f.DWG else "libredwg" if source == f.DWG else "internal")
        return None
    if source == f.DWFX:
        return _own_one("cad", "from_dwfx", "pymupdf") if target in {f.PDF, f.PNG, f.JPG} else None
    if source == f.MCDX:
        return _own_one("mathcad", engine="mathcad") if target in {f.PDF, f.PNG, f.JPG} else None
    if source == f.AI:
        return _own_one("pdf", "from_illustrator", "pymupdf") if target in {f.PDF, f.SVG, f.PNG, f.JPG} else None
    if source in MAIL_FORMATS:
        return _own_one("mail") if target in {f.PDF, f.HTML, f.TXT} else None
    if source in LEGACY_FORMATS:
        return ("ghostscript", convert_with_ghostscript) if target in {f.PDF, f.JPG, f.PNG} else None
    if source in BOOK_FORMATS and target == f.PDF:
        return _own_one("pdf", "document_to_pdf", "pymupdf")
    if source in {f.XPS, f.MOBI, f.FB2} and target == f.TXT:
        return _own_one("pdf", "to_text", "pymupdf")
    if source in DATA_SOURCE_FORMATS and target in DATA_TARGET_FORMATS:
        return _own_one("data")
    if source in SUBTITLE_FORMATS and target in SUBTITLE_FORMATS | {f.TXT}:
        return _own_one("subtitles")
    if source in FORMATS_3D and target in FORMATS_3D | {f.PNG}:
        return _own_one("models3d")
    if source in MAP_FORMATS and target in MAP_FORMATS | {f.CSV, f.DXF}:
        return _own_one("geo")
    if source in FONT_FORMATS:
        if target == f.PNG:
            return _own_one("fonts", "sample")
        return _own_one("fonts") if target in FONT_FORMATS else None
    if source in MARKUP_FORMATS and target == f.PDF:
        if source == f.HTML:
            return _own_one("pdf", "html_to_pdf")
        return "pandoc", _pdf_via_html
    if _is_pandoc_conversion(source, target):
        return "pandoc", convert_with_pandoc
    if source in EBOOK_FORMATS and target in {f.PDF, f.DOCX, f.TXT} | EBOOK_FORMATS:
        return "calibre", convert_with_calibre
    if source in OFFICE_FORMATS | DIAGRAM_FORMATS:
        if target in {f.JPG, f.PNG}:
            return "libreoffice", convert_office_to_image
        if target in OFFICE_FORMATS:
            return "libreoffice", convert_with_libreoffice
    return None


def required_engine(source_format: Format, target_format: Format) -> str | None:
    path = resolve_it(source_format, target_format)
    return path[0] if path else None


def convert(request: Request, config: Config | None = None) -> Result:
    if not request.source.exists():
        return Result(False, error="The source file doesn't exist.")
    path = resolve_it(request.source_format, request.target_format)
    if path is None:
        return Result(False, error="This conversion isn't supported.")
    try:
        return path[1](request, config or Config.load())
    except Cancelled:
        raise
    except Exception as e:
        return Result(False, error=explain(e, request.source))
