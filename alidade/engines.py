from __future__ import annotations

import errno
import importlib.metadata
import importlib.util
import hashlib
import os
import shutil
import subprocess
import sys
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from .config import APP_DIR, Config
from .tools import libredwg, mathcad
from .tools.cad import locate_autocad
from .models import BACKGROUND, WHISPER
from .processes import SYSTEM, ConversionError
from .converters import (
    find_calibre,
    find_ghostscript,
    locate_ffmpeg,
    locate_libreoffice,
    locate_pandoc,
)


@dataclass(frozen=True)
class Engine:
    id: str
    name: str
    description: str
    categories: tuple[str, ...]
    available: bool
    offline: bool
    path: str
    version: str
    custom: bool
    downloadable: bool = False


def _configured_path(config: Config, engine_id: str, names: tuple[str, ...]) -> str:
    path = config.engine_paths.get(engine_id, "")
    if not path:
        return ""
    candidate = Path(path)
    if candidate.is_file():
        return str(candidate)
    if candidate.is_dir():
        for name in names:
            child = candidate / name
            if child.is_file():
                return str(child)
    return ""


def _file_version(path: Path) -> str:
    try:
        import win32api

        info = win32api.GetFileVersionInfo(str(path), "\\")
        ms = info["FileVersionMS"]
        ls = info["FileVersionLS"]
        return (
            f"{(ms >> 16) & 0xFFFF}.{ms & 0xFFFF}."
            f"{(ls >> 16) & 0xFFFF}.{ls & 0xFFFF}"
        )
    except Exception:
        return ""


def _libreoffice_version(path: str) -> str:
    if not path:
        return ""
    version_ini = Path(path).parent / "version.ini"
    try:
        content = (
            version_ini.read_text(encoding="utf-8", errors="replace")
            if version_ini.exists()
            else ""
        )
    except OSError:
        content = ""
    for line in content.splitlines():
        if line.startswith("ProductVersion="):
            return line.split("=", 1)[1].strip()
    candidates = [Path(path)]
    exe = Path(path).with_name("soffice.exe")
    if exe.is_file():
        candidates.append(exe)
    for candidate in candidates:
        version = _file_version(candidate)
        if version:
            return version
    return ""


def _module_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return ""


def _engine_version(engine_id: str, path: str) -> str:
    if not path:
        return ""
    version = _file_version(Path(path))
    if version:
        return version
    for directory in (Path(path).parent, Path(path).parent.parent):
        file = directory / "version.txt"
        if file.is_file():
            try:
                content = file.read_text(encoding="utf-8").strip()
            except OSError:
                return ""
            if content:
                return content
    return ""


def _module_available(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


RECENT = 10.0
_seen_files: dict[object, tuple[float, frozenset[str]]] = {}


def available_engines(config: Config) -> set[str]:
    key = (tuple(sorted(config.offline_engines)), tuple(sorted(config.engine_paths.items())))
    when, which_ones = _seen_files.get(key, (0.0, frozenset()))
    if not when or time.monotonic() - when > RECENT:
        which_ones = frozenset(usable_ones(detect_engines(config)))
        _seen_files[key] = time.monotonic(), which_ones
    return set(which_ones)


def detect_engines(config: Config) -> list[Engine]:
    _seen_files.clear()
    offline = set(config.offline_engines)

    def build(
        engine_id: str,
        name: str,
        description: str,
        categories: tuple[str, ...],
        path: str,
        version: str,
        downloadable: bool = False,
    ) -> Engine:
        return Engine(
            id=engine_id,
            name=name,
            description=description,
            categories=categories,
            available=bool(path) and engine_id not in offline,
            offline=engine_id in offline,
            path=path,
            version=version,
            custom=engine_id in config.engine_paths,
            downloadable=downloadable,
        )

    libreoffice_path = _configured_path(
        config, "libreoffice", ("soffice.com", "soffice.exe")
    )
    if not libreoffice_path:
        found = locate_libreoffice()
        libreoffice_path = str(found) if found else ""

    ffmpeg_path = _configured_path(
        config, "ffmpeg", ("ffmpeg.exe", "ffmpeg")
    ) or str(locate_ffmpeg() or "")
    pandoc_path = _configured_path(
        config, "pandoc", ("pandoc.exe", "pandoc")
    ) or str(locate_pandoc() or "")
    active = replace(config, offline_engines=[])
    ghostscript_path = find_ghostscript(active) or ""
    calibre_path = find_calibre(active) or ""

    return [
        build(
            "libreoffice",
            "LibreOffice",
            "Office and older formats: DOC, ODT, ODS, ODP, RTF, CSV and more. "
            "Also converts to PDF with high fidelity.",
            ("documents", "sheets", "presentations"),
            libreoffice_path,
            _libreoffice_version(libreoffice_path),
            downloadable=True,
        ),
        build(
            "pillow",
            "Pillow (images)",
            "Converts JPG, PNG, WEBP, BMP, GIF and TIFF; normalizes color, alpha and EXIF orientation.",
            ("images",),
            "Included" if _module_available("PIL") else "",
            _module_version("pillow"),
        ),
        build(
            "internal",
            "Built-in tools",
            "Data, subtitles, 3D, maps, fonts, Windows OCR and voice, and the "
            "photo effects. Nothing to install.",
            ("data", "fonts", "cad_3d", "maps", "subtitles"),
            "Included",
            "",
        ),
        build(
            "pymupdf",
            "PyMuPDF (PDF)",
            "Extracts text and tables and renders pages for PDF to XLSX, PPTX, JPG and PNG.",
            ("documents", "images"),
            "Included" if _module_available("pymupdf") else "",
            _module_version("pymupdf"),
        ),
        build(
            "pdf2docx",
            "pdf2docx (PDF to DOCX)",
            "Rebuilds PDF as DOCX keeping the layout; if that fails, the basic converter is used.",
            ("documents",),
            "Included" if _module_available("pdf2docx") else "",
            _module_version("pdf2docx"),
        ),
        build(
            "ffmpeg",
            "FFmpeg (video and audio)",
            "Converts audio and video, and extracts audio, GIFs and frames.",
            ("audio", "video"),
            ffmpeg_path,
            _engine_version("ffmpeg", ffmpeg_path),
            downloadable=True,
        ),
        build(
            "pandoc",
            "Pandoc (Markdown, LaTeX, Org and more)",
            "Markdown, HTML, LaTeX, Org, AsciiDoc, reStructuredText, DOCX, ODT and EPUB.",
            ("data", "documents"),
            pandoc_path,
            _engine_version("pandoc", pandoc_path),
            downloadable=True,
        ),
        build(
            "ghostscript",
            "Ghostscript (EPS and PostScript)",
            "EPS, PS and old Illustrator files to PDF and images.",
            ("legacy",),
            ghostscript_path,
            "",
        ),
        build(
            "calibre",
            "Calibre (e-books)",
            "Converts EPUB, MOBI, AZW3, FB2 and other e-book formats.",
            ("ebooks",),
            calibre_path,
            "",
        ),
        build(
            "background",
            "Remove background (AI)",
            "Separates the person or object from the background of a photo. Works offline.",
            ("images",),
            str(BACKGROUND) if BACKGROUND.is_file() else "",
            "",
            downloadable=True,
        ),
        build(
            "whisper",
            "Whisper (speech to text)",
            "Writes down what is said in audio and video, in about 100 languages. Works offline.",
            ("audio", "video"),
            str(WHISPER / "whisper-cli.exe") if all((WHISPER / n).is_file() for n in ("whisper-cli.exe", "ggml-base.bin")) else "",
            "",
            downloadable=True,
        ),
        build(
            "libredwg",
            "LibreDWG (DWG without AutoCAD)",
            "Opens DWG drawings when AutoCAD isn't installed. Check the result: unusual objects may be missing. "
            "It can't save as DWG.",
            ("plans",),
            str(libredwg.locate() or ""),
            "0.14" if libredwg.locate() else "",
            downloadable=True,
        ),
        build(
            "autocad",
            "AutoCAD (DWG)",
            "Reads and writes DWG drawings with the AutoCAD you already have, without opening its window. "
            "It's always used first. DXF files don't need it.",
            ("plans",),
            str(locate_autocad() or ""),
            "",
        ),
        build(
            "mathcad",
            "Mathcad Prime (MCDX)",
            "Saves worksheets as PDF with the Mathcad you already have, without opening its window. "
            "It needs Mathcad Prime 6 or newer.",
            ("calculations",),
            str(mathcad.locate() or ""),
            _engine_version("mathcad", str(mathcad.locate() or "")),
        ),
    ]


def usable_ones(engine_list: list[Engine]) -> set[str]:
    ids = {m.id for m in engine_list if m.available}
    return ids | {"libredwg"} if "autocad" in ids else ids


_ONE_PROGRAM = {"ffmpeg": Path("bin/ffmpeg.exe"), "pandoc": Path("pandoc.exe")}


@dataclass(frozen=True)
class Package:
    url: str
    name: str
    byte_count: int
    sha256: str


_WHISPER = "https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1"
_PINNED_FILES: dict[str, tuple[Package, ...]] = {
    "libreoffice": (Package("https://downloadarchive.documentfoundation.org/libreoffice/old/26.8.4.1/win/x86_64/LibreOffice_26.8.4.1_Win_x86-64.msi",
                            "libreoffice.msi", 376_360_960, "ee44cbdb322e78eb730ccc4f6a3363443f71918b8ac7970dd3297a44da4588db"),),
    "background": (Package("https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx", "isnet-general-use.onnx",
                      178_648_008, "60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a"),),
    "ffmpeg": (Package("https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip", "ffmpeg-9.1-essentials_build.zip",
                       119_467_219, "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"),),
    "pandoc": (Package("https://github.com/jgm/pandoc/releases/download/3.15/pandoc-3.15-windows-x86_64.zip", "pandoc-3.15-windows-x86_64.zip",
                       46_261_717, "e2a4ef90759932b574f4e4afcf624b7f8b9b14cbba8744e86266a9096d351247"),),
    "libredwg": (Package("https://github.com/LibreDWG/libredwg/releases/download/0.14/libredwg-0.14-win64.zip", "libredwg.zip",
                         12_084_779, "1ad7e15344d20b3426c3435b078d82fb84b35062815946b2cca9c5fc9810fea8"),),
    "whisper": (
        Package("https://github.com/ggml-org/whisper.cpp/releases/download/b5454/whisper-bin-x64.zip", "whisper.zip",
                8_928_640, "6ba69e3482d7826214f90a6a9c84ca07782aec1e1d0c6a7c30c994fd5d816ccb"),
        Package(f"{_WHISPER}/ggml-base.bin", "ggml-base.bin",
                147_951_465, "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe"),
    ),
}


NO_COPY = frozenset({"background", "whisper", "libredwg", "autocad", "mathcad"})
_PROGRAMS = {"whisper-cli.exe", "dwg2dxf.exe", "dwgread.exe"}
PAGES = {
    "ghostscript": "https://ghostscript.com/releases/gsdnld.html",
    "calibre": "https://calibre-ebook.com/download_windows",
    "mathcad": "https://www.mathcad.com/",
}


def delete_download(engine_id: str) -> None:
    folder = APP_DIR / "engines" / engine_id
    if downloadable(engine_id) and folder.is_dir():
        if ai := sys.modules.get(f"{__package__}.tools.ai"):
            ai._network.cache_clear()
        _seen_files.clear()
        shutil.rmtree(folder)


def is_downloaded(engine: Engine) -> bool:
    return downloadable(engine.id) and Path(engine.path).is_relative_to(APP_DIR / "engines" / engine.id)


def _extract_msi(msi: Path, folder: Path) -> None:
    new_one = folder / "new"
    shutil.rmtree(new_one, ignore_errors=True)
    try:
        code = subprocess.run(f'"{SYSTEM / "msiexec.exe"}" /a "{msi}" /qn TARGETDIR="{new_one}"', creationflags=subprocess.CREATE_NO_WINDOW, timeout=1800).returncode
        if code == 1618:
            raise RuntimeError("Windows is busy installing something else. Wait for it to finish and try again.")
        if code not in (0, 3010) or not (new_one / "program" / "soffice.com").is_file():
            raise RuntimeError(f"Windows couldn't unpack it (code {code}). Is there enough free space?")
        for part in sorted(new_one.iterdir(), key=lambda p: p.name == "program"):
            if part.suffix.lower() == ".msi" or part.name == "help":
                continue
            target = folder / part.name
            shutil.rmtree(target, ignore_errors=True)
            os.replace(part, target)
    finally:
        shutil.rmtree(new_one, ignore_errors=True)


DOWNLOADABLES = {"ffmpeg": "FFmpeg", "pandoc": "Pandoc", "libreoffice": "LibreOffice", "libredwg": "LibreDWG", "background": "IS-Net", "whisper": "Whisper"}


def downloadable(engine_id: str) -> bool:
    return engine_id in DOWNLOADABLES


def download_size(engine_id: str) -> str:
    total = sum(p.byte_count for p in _PINNED_FILES.get(engine_id, ()))
    return f"{total / 1e6:.0f} MB" if total else ""


def _download(engine_id: str, progress: Callable[[int], None] | None) -> Path:
    if engine_id not in _PINNED_FILES:
        raise ValueError(f"No download available for this engine: {engine_id}")
    packages = _PINNED_FILES[engine_id]
    folder = APP_DIR / "engines" / engine_id
    folder.mkdir(parents=True, exist_ok=True)
    total, before = sum(p.byte_count for p in packages), 0
    ready_ones: list[tuple[Path, Package]] = []
    try:
        for p in packages:
            temporary = folder / f".{os.getpid()}.{p.name}"
            ready_ones.append((temporary, p))
            _download_file(p.url, temporary, progress and (
                lambda v, a=before, o=p.byte_count: progress(min(99, round((a + o * v / 100) * 100 / total)))))
            with temporary.open("rb") as file:
                fingerprint = hashlib.file_digest(file, "sha256").hexdigest()
            if temporary.stat().st_size != p.byte_count or fingerprint != p.sha256:
                raise RuntimeError("The download isn't what was expected, so it wasn't used. Try again.")
            before += p.byte_count
        for temporary, p in ready_ones:
            if p.name.endswith(".msi"):
                _extract_msi(temporary, folder)
                continue
            if engine_id in _ONE_PROGRAM:
                _extract_program(temporary, folder / _ONE_PROGRAM[engine_id])
                (folder / "version.txt").write_text(p.name.split("-")[1], encoding="utf-8")
                continue
            if not p.name.endswith(".zip"):
                os.replace(temporary, folder / p.name)
                continue
            with zipfile.ZipFile(temporary) as package:
                for info in package.infolist():
                    name = Path(info.filename).name
                    if name.lower() in _PROGRAMS or name.lower().endswith(".dll") and "site-packages" not in info.filename:
                        with package.open(info) as source, (folder / name).open("wb") as output:
                            shutil.copyfileobj(source, output)
    finally:
        for temporary, _p in ready_ones:
            temporary.unlink(missing_ok=True)
    if progress is not None:
        progress(100)
    return {"background": BACKGROUND, "whisper": WHISPER / "whisper-cli.exe", "libredwg": libredwg.PROGRAM}.get(engine_id, folder / _ONE_PROGRAM.get(engine_id, "program/soffice.com"))


def _download_file(
    url: str, target: Path, progress: Callable[[int], None] | None
) -> None:
    import urllib.request

    request = urllib.request.Request(url, headers={"User-Agent": "Alidade"})
    with urllib.request.urlopen(request, timeout=120) as response, target.open(
        "wb"
    ) as file:
        total_length = response.headers.get("Content-Length")
        total = int(total_length) if total_length and total_length.isdigit() else 0
        is_downloaded = 0
        while True:
            block = response.read(1024 * 256)
            if not block:
                break
            file.write(block)
            is_downloaded += len(block)
            if progress is not None and total > 0:
                progress(min(99, is_downloaded * 100 // total))
        if total and is_downloaded < total:
            raise ConnectionError("cut off halfway")


def _extract_program(compressed: Path, target: Path) -> None:
    with zipfile.ZipFile(compressed) as package:
        info = next((i for i in package.infolist() if Path(i.filename).name.lower() == target.name), None)
        if info is None:
            raise RuntimeError(f"The downloaded package is missing: {target.name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.tmp")
        try:
            with package.open(info) as source, temporary.open("wb") as output:
                shutil.copyfileobj(source, output)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)


def download_engine(
    engine_id: str, progress: Callable[[int], None] | None = None
) -> Path:
    import urllib.error

    try:
        return _download(engine_id, progress)
    except urllib.error.HTTPError as e:
        raise ConversionError(f"The website it comes from answered with an error ({e.code}). Try again later.") from e
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise ConversionError("The download didn't work. Check your internet connection and try again.") from e
    except OSError as e:
        if e.errno == errno.ENOSPC:
            raise ConversionError("The disk is full.") from e
        raise
    finally:
        _seen_files.clear()
