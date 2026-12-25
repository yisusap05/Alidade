from __future__ import annotations

import ctypes
import importlib
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from pathlib import Path

from .catalog import categories_of_format
from .config import Config
from .models import UPSCALE
from .converters import convert, office_program, resolve_it
from .processes import Cancelled, ConversionError, NoChanges, Task, sweep_leftovers, sweep_unfinished, explain
from .kinds import (
    TARGETS_BY_SOURCE,
    FORMATS_3D,
    AUDIO_FORMATS,
    DATA_SOURCE_FORMATS,
    FONT_FORMATS,
    IMAGE_FORMATS,
    BOOK_FORMATS,
    MAP_FORMATS,
    DRAWING_FORMATS,
    MAIL_FORMATS,
    SUBTITLE_FORMATS,
    VIDEO_FORMATS,
    Format,
    Request,
    format_of,
)

FOLDER = "/"
SAME = ""
PER_PAGE = 8


@dataclass(frozen=True)
class Variant:
    label: str
    options: dict = field(default_factory=dict)
    ext: str | None = None


@dataclass(frozen=True)
class Action:
    id: str
    label: str
    detail: str
    group: str
    ext: str
    function: Callable[..., object] | None = None
    engine: str = "internal"
    icon: str = ""
    suffix: str = ""
    merges: bool = False
    minimum: int = 1
    maximum: int = 0
    editor: str = ""
    variants: tuple[Variant, ...] = ()
    engine_missing: bool = False
    steps: tuple[dict, ...] = ()


_NAMES = {"docx": "Word", "xlsx": "Excel", "pptx": "PowerPoint", "txt": "Text", "md": "Markdown", "ods": "Calc", "odt": "Writer"}


def name(action: Action) -> str:
    return _NAMES.get(action.id, action.label) if action.group == "fmt" else action.label


def _h(module: str, function: str) -> Callable[..., object]:
    def call_it(*args: object, **options: object) -> object:
        return getattr(importlib.import_module(f"alidade.tools.{module}"), function)(*args, **options)

    return call_it


def _v(label: str, ext: str | None = None, **options: object) -> Variant:
    return Variant(label, options, ext)


def family(path: Path) -> str:
    if path.is_dir():
        return "folder"
    f = format_of(path)
    extension = path.suffix.lower().lstrip(".")
    if f == Format.PDF:
        return "pdf"
    for name, group in (
        ("image", IMAGE_FORMATS), ("video", VIDEO_FORMATS), ("audio", AUDIO_FORMATS),
        ("subtitles", SUBTITLE_FORMATS), ("3d", FORMATS_3D), ("map", MAP_FORMATS),
        ("font", FONT_FORMATS), ("drawing", DRAWING_FORMATS), ("book", BOOK_FORMATS), ("mail", MAIL_FORMATS),
        ("data", DATA_SOURCE_FORMATS - {Format.XLSX}),
    ):
        if f in group:
            return name
    if f is not None:
        return "document"
    from .tools.files import EXTENSIONS
    from .tools.text import CODE_EXTENSIONS

    if extension in EXTENSIONS:
        return "file"
    return "code" if extension in CODE_EXTENSIONS else "other"


def common_family(paths: list[Path]) -> str:
    families = {family(r) for r in paths}
    return families.pop() if len(families) == 1 else "mixed"


_SIDES = (_v("2560 px", max_side=2560), _v("1920 px", max_side=1920), _v("1280 px", max_side=1280), _v("800 px", max_side=800))
_WEIGHTS = (_v("2 MB", max_bytes=2_000_000), _v("1 MB", max_bytes=1_000_000), _v("500 KB", max_bytes=500_000), _v("200 KB", max_bytes=200_000))
_3D = (_v("STL", "stl"), _v("3MF", "3mf"), _v("GLB", "glb"))
_TEXT = (_v("TXT", "txt"), _v("Word", "docx"))
_VOICE = (_v("Subtitles", "srt"), _v("TXT", "txt"), _v("Word", "docx"), _v("In English", translate_it=True))

TOOLS: dict[str, tuple[Action, ...]] = {
    "image": (
        Action("img-adjust", "Edit photo", "Crop (also in a circle), straighten, light, arrows, text and marks in one window; develops RAW files", "tool", "", icon="\ue70f", maximum=1, editor="studio"),
        Action("img-size", "Smaller file", "The best quality that fits the size you choose", "tool", SAME,
               _h("image", "convert"), icon="\ue73f", suffix=" (smaller)", variants=_WEIGHTS),
        Action("img-side", "Resize", "Fewer pixels, same proportions", "tool", SAME,
               _h("image", "convert"), icon="\ue740", suffix=" (resized)", variants=_SIDES),
        Action("img-pdf", "Single PDF", "All the images in one PDF, in order", "tool", "pdf",
               _h("image", "merge_into_pdf"), icon="\uea90", merges=True, minimum=2),
        Action("img-ocr", "Read text", "Recognizes the text in the image (OCR)", "tool", "txt",
               _h("text", "ocr"), icon="\ue8d2", variants=_TEXT),
        Action("img-scan", "Clean scan", "A photo of a paper, straight and without shadows, in a PDF you can search", "tool", "pdf",
               _h("sheet", "scan_result"), icon="\uee6f", suffix=" (scan)", merges=True,
               variants=(_v("Color"), _v("Black and white", black=True), _v("As JPG", "jpg"))),
        Action("img-clean", "No traces", "Removes GPS location, camera and other metadata", "tool", SAME,
               _h("image", "remove_metadata"), icon="\ue72e", suffix=" (no metadata)"),
        Action("img-dates", "Fix dates", "For a camera with the wrong time: moves the date of all the photos together", "tool", "", icon="\ue787", editor="dates"),
        Action("img-qr", "Read QR", "Gets the link or text out of QR codes", "tool", "txt",
               _h("image", "qr_to_text"), icon="\ued14", suffix=" (QR)"),
        Action("img-background", "No background", "Cuts out the person or object, with AI on your PC", "tool", "png",
               _h("ai", "remove_background"), "background", "\ue7c5", " (no background)",
               variants=(_v("Transparent"), _v("White background", "jpg", background="white"), _v("Blurred", "jpg", background="blur_background"))),
        Action("img-upscale", "Upscale", "Bigger and sharper, with AI on your PC", "tool", SAME,
               _h("ai", "upscale"), icon="\ue8a3", suffix=" (upscaled)", variants=(_v("×2", factor=2), _v("×4", factor=4))),
        Action("img-redact", "Redact", "Hides faces, phone numbers, cards or anything you mark", "tool", "", icon="\ued1a", maximum=1, editor="redact"),
        Action("img-uncover", "Unredact", "Gets the original back with the password you set", "tool", "", icon="\ue7b3", maximum=1, editor="uncover"),
        Action("img-duplicates", "Duplicates", "Finds identical or near-identical ones and you choose which to delete", "tool", "", icon="\ue8c8",
               minimum=2, editor="duplicates"),
        Action("img-invoices", "Receipts", "Date, store, taxes and total of each photo in an Excel file", "tool", "xlsx",
               _h("invoices", "to_excel"), icon="\ue9f9", suffix=" (receipts)", merges=True),
        Action("img-gray", "Grayscale", "Black and white", "tool", SAME,
               _h("image", "grayscale"), icon="\ue793", suffix=" (grayscale)"),
        Action("img-favicon", "Favicon", "ZIP with every icon a website needs, plus the HTML", "tool", "zip",
               _h("image", "favicon_package"), icon="\ue774", suffix=" (favicon)"),
        Action("img-lithophane", "Lithophane", "3D-printable plate that shows the photo when backlit", "creative", "stl",
               _h("models3d", "lithophane"), icon="\ue706", suffix=" (lithophane)", variants=_3D),
        Action("img-relief", "3D relief", "Light areas stand out: medals, terrain and logos", "creative", "stl",
               _h("models3d", "relief"), icon="\uf158", suffix=" (relief)", variants=_3D),
        Action("img-palette", "Palette", "The main colors in HEX, next to the photo", "creative", "png",
               _h("image", "palette"), icon="\ue790", suffix=" (palette)"),
        Action("img-ascii", "ASCII", "The image drawn with letters, in color or as text", "creative", "html",
               _h("image", "ascii_html"), icon="\ue8d2", suffix=" (ASCII)"),
        Action("img-sticker", "Sticker", "For WhatsApp: 512 px, transparent and light", "creative", "webp",
               _h("image", "sticker"), icon="\ue76e", suffix=" (sticker)"),
        Action("img-excel", "Excel pixels", "Paints the image with Excel cells", "creative", "xlsx",
               _h("image", "excel_pixelart"), icon="\uf0e2", suffix=" (pixels)"),
        Action("img-colorblind", "Color blindness", "How people with each type of color blindness see it", "creative", "png",
               _h("image", "color_blindness"), icon="\ue7b3", suffix=" (color blindness)"),
        Action("img-collage", "Collage", "All the photos in a mosaic, uncropped", "creative", "jpg",
               _h("image", "collage"), icon="\uf0e2", suffix=" (collage)", merges=True, minimum=2),
        Action("img-gif", "Animated GIF", "One photo after another", "creative", "gif",
               _h("image", "animated_gif"), icon="\ue768", suffix=" (animated)", merges=True, minimum=2,
               variants=(_v("Fast", seconds=0.25), _v("Normal", seconds=0.6), _v("Slow", seconds=1.5))),
        Action("img-contactsheet", "Contact sheet", "Numbered thumbnails with their names", "creative", "jpg",
               _h("image", "contact_sheet"), icon="\ue8fd", suffix=" (sheet)", merges=True, minimum=2),
    ),
    "pdf": (
        Action("pdf-organize", "Organize pages", "See, reorder, rotate, delete, split and mix pages and photos", "tool", "", icon="\ue80a", editor="organize"),
        Action("pdf-merge", "Merge", "All the PDFs in one, with bookmarks", "tool", "pdf",
               _h("pdf", "merge"), icon="\ue8c8", suffix=" (merged)", merges=True, minimum=2),
        Action("pdf-compress", "Compress", "Shrinks the images and cleans up the file", "tool", "pdf",
               _h("pdf", "compress"), icon="\ue73f", suffix=" (compressed)",
               variants=(_v("Good", dpi=200, quality=80), _v("Medium", dpi=130, quality=65), _v("Minimum", dpi=90, quality=45),
                          _v("5 MB", max_bytes=5_000_000), _v("2 MB", max_bytes=2_000_000))),
        Action("pdf-split", "Split", "One PDF per page, in a folder", "tool", FOLDER,
               _h("pdf", "split_up"), icon="\ue8c6", suffix=" (pages)"),
        Action("pdf-ocr", "Read text", "Recognizes the text in a scanned PDF (OCR)", "tool", "txt",
               _h("text", "ocr"), icon="\ue8d2", suffix=" (OCR)", variants=_TEXT),
        Action("pdf-searchable", "Searchable", "Adds invisible text to a scan, so you can search it and copy from it", "tool", "pdf",
               _h("text", "searchable_pdf"), icon="\ue721", suffix=" (searchable)"),
        Action("pdf-rotate", "Rotate", "Rotates every page", "tool", "pdf",
               _h("pdf", "rotate"), icon="\ue7ad", suffix=" (rotated)",
               variants=(_v("Left", degrees=270), _v("180°", degrees=180), _v("Right", degrees=90))),
        Action("pdf-images", "Extract photos", "Pulls out the images in their original quality", "tool", FOLDER,
               _h("pdf", "extract_images"), icon="\ueb9f", suffix=" (images)"),
        Action("pdf-long", "Long image", "Every page in a row, in one PNG", "tool", "png",
               _h("pdf", "long_image"), icon="\ue8a1", suffix=" (full)"),
        Action("pdf-sign", "Sign", "Draw, type or scan your signature and place it", "tool", "", icon="\uee56", maximum=1, editor="sign"),
        Action("pdf-redact", "Redact", "Truly deletes emails, accounts, ID numbers or anything you mark", "tool", "", icon="\ued1a", maximum=1, editor="redact"),
        Action("pdf-review", "Review", "Before handing it in: blank, repeated or sideways pages, blurry photos, hidden data…", "tool", "", icon="\ue9d5", maximum=1,
               editor="review"),
        Action("pdf-clean", "No traces", "Removes author, hidden notes, attachments and scripts; the pages look the same", "tool", "pdf",
               _h("pdf", "clean"), icon="\ue72e", suffix=" (no metadata)"),
        Action("pdf-flat", "As pictures", "Each page becomes one picture: its text can't be copied or edited", "tool", "pdf",
               _h("pdf", "as_pictures"), icon="\ue91b", suffix=" (as pictures)",
               variants=(_v("Normal", dpi=150), _v("Sharp", dpi=250), _v("Light", dpi=100))),
        Action("pdf-uncover", "Unredact", "Gets the original back with the password you set", "tool", "", icon="\ue7b3", maximum=1, editor="uncover"),
        Action("pdf-compare", "Compare", "Marks what changed between two versions", "tool", "pdf",
               _h("compare", "pdfs"), icon="\ue8ab", suffix=" (changes)", merges=True, minimum=2, maximum=2),
        Action("pdf-invoices", "Invoices", "Date, supplier, taxes and total of each one in an Excel file", "tool", "xlsx",
               _h("invoices", "to_excel"), icon="\ue9f9", suffix=" (invoices)", merges=True),
        Action("pdf-dark", "Dark mode", "Black background for reading at night; text can still be copied", "creative", "pdf",
               _h("pdf", "dark_mode"), icon="\ue708", suffix=" (dark)"),
    ),
    "video": (
        Action("vid-size", "Fit into…", "Adjusts the quality to stay under the limit", "tool", "mp4",
               _h("media", "video_size"), "ffmpeg", "\ue73f", " (smaller)",
               variants=(_v("Discord 20 MB", megabytes=20), _v("WhatsApp 16 MB", megabytes=16), _v("Email 25 MB", megabytes=25), _v("100 MB", megabytes=100))),
        Action("vid-height", "Resolution", "Smaller MP4 that plays everywhere", "tool", "mp4",
               _h("media", "video_height"), "ffmpeg", "\ue740", " (resized)",
               variants=(_v("1080p", elevation=1080), _v("720p", elevation=720), _v("480p", elevation=480))),
        Action("vid-trim", "Trim", "Keep just one part, while watching it", "tool", "", engine="ffmpeg", icon="\ue8c6", maximum=1, editor="trim"),
        Action("vid-transcribe", "To text", "Writes down what is said, with AI on your PC", "tool", "srt",
               _h("ai", "transcribe"), "whisper", "\ue8c1", " (text)", variants=_VOICE),
        Action("vid-mute", "No sound", "Removes the audio without touching the picture", "tool", SAME,
               _h("media", "mute_it"), "ffmpeg", "\ue74f", " (muted)"),
        Action("vid-stabilize", "Stabilize", "Smooths out shaky hands", "tool", "mp4",
               _h("media", "stabilize"), "ffmpeg", "\ue714", " (stable)"),
        Action("vid-speed", "Speed", "Faster or slow motion, with the pitch intact", "tool", "mp4",
               _h("media", "velocity"), "ffmpeg", "\uec4a", " (speed)",
               variants=(_v("×0,5", factor=0.5), _v("×1,5", factor=1.5), _v("×2", factor=2.0))),
        Action("vid-script", "Video to PDF", "One page per scene change: classes into notes", "creative", "pdf",
               _h("media", "pdf_script"), "ffmpeg", "\uea90", " (scenes)"),
        Action("vid-contactsheet", "Frames", "20 moments of the video in one image", "creative", "png",
               _h("media", "contact_sheet"), "ffmpeg", "\ue8fd", " (frames)"),
        Action("vid-vertical", "Vertical 9:16", "For Reels and TikTok, with a blurred background", "creative", "mp4",
               _h("media", "vertical"), "ffmpeg", "\ue8ea", " (vertical)"),
        Action("vid-boomerang", "Boomerang", "The first 3 seconds forward and backward", "creative", "mp4",
               _h("media", "boomerang"), "ffmpeg", "\ue895", " (boomerang)"),
    ),
    "audio": (
        Action("aud-silences", "No silences", "Cuts pauses longer than half a second", "tool", SAME,
               _h("media", "remove_silences"), "ffmpeg", "\ue8c6", " (no silences)"),
        Action("aud-trim", "Trim", "Keep just one part, while listening to it", "tool", "", engine="ffmpeg", icon="\ue8c6", maximum=1, editor="trim"),
        Action("aud-transcribe", "To text", "Writes down what is said, with AI on your PC", "tool", "txt",
               _h("ai", "transcribe"), "whisper", "\ue8c1", " (text)", variants=(_VOICE[1], _VOICE[2], _VOICE[0], _VOICE[3])),
        Action("aud-normalize", "Volume", "Levels it to the podcast standard (−16 LUFS)", "tool", SAME,
               _h("media", "normalize"), "ffmpeg", "\ue767", " (leveled)"),
        Action("aud-merge", "Merge", "One audio after another", "tool", "mp3",
               _h("media", "merge_audio"), "ffmpeg", "\ue8c8", " (merged)", merges=True, minimum=2),
        Action("aud-ringtone", "iPhone ringtone", "First 30 s with a fade, as M4R", "tool", "m4r",
               _h("media", "iphone_tone"), "ffmpeg", "\uea8f"),
        Action("aud-speed", "Speed", "Changes the pace without changing the pitch", "tool", SAME,
               _h("media", "velocity"), "ffmpeg", "\uec4a", " (speed)",
               variants=(_v("×0,75", factor=0.75), _v("×1,25", factor=1.25), _v("×1,5", factor=1.5), _v("×2", factor=2.0))),
        Action("aud-audiogram", "Audiogram", "Video with an animated waveform, for social media", "creative", "mp4",
               _h("media", "audiogram"), "ffmpeg", "\ue9d9", " (audiogram)"),
        Action("aud-spectrum", "Spectrogram", "One image of all the frequencies", "creative", "png",
               _h("media", "spectrogram"), "ffmpeg", "\ue9d2", " (spectrum)"),
        Action("aud-slowed", "Slowed", "Slow, with reverb", "creative", "mp3",
               _h("media", "slowed_reverb"), "ffmpeg", "\ue708", " (slowed)"),
        Action("aud-nightcore", "Nightcore", "Fast and high-pitched", "creative", "mp3",
               _h("media", "nightcore"), "ffmpeg", "\ue945", " (nightcore)"),
    ),
    "drawing": (
        Action("pln-map", "On the map", "Puts a drawing in UTM on Google Earth, or makes a Shapefile", "tool", "", icon="\ue707", maximum=1, editor="map_view"),
        Action("pln-measure", "Measurements", "Excel file with meters, areas and blocks for each layer", "tool", "xlsx",
               _h("measurements", "measure_it"), icon="\ue9d9", suffix=" (measurements)",
               variants=(_v("Automatic", unit="auto"), _v("In mm", unit="mm"), _v("In cm", unit="cm"), _v("In m", unit="m"))),
        Action("pln-compare", "Compare", "Removed parts in red and new ones in green", "tool", "pdf",
               _h("compare", "plans"), icon="\ue8ab", suffix=" (changes)", merges=True, minimum=2, maximum=2),
    ),
    "code": (
        Action("cod-screenshot", "Screenshot", "Highlighted code in a window, ready to share", "creative", "png",
               _h("text", "code_shot"), icon="\ue943"),
        Action("cod-html", "Web code", "HTML page with syntax highlighting", "creative", "html",
               _h("text", "html_code"), icon="\ue774", suffix=" (code)"),
    ),
    "font": (
        Action("fnt-web", "Web kit", "WOFF2, CSS and a test page in a ZIP", "tool", "zip",
               _h("fonts", "web_package"), icon="\ue774", suffix=" (web)"),
    ),
    "folder": (
        Action("dir-duplicates", "Duplicate photos", "Searches the whole folder and you choose which to delete", "tool", "", icon="\ue8c8", editor="duplicates"),
    ),
    "mail": (
        Action("mail-attachments", "Attachments", "Everything attached to the email, in a new folder", "tool", FOLDER,
               _h("mail", "attachments"), icon="\ue723", suffix=" (attachments)"),
    ),
    "file": (
        Action("zip-extract", "Extract", "Into a new folder", "tool", FOLDER,
               _h("files", "extract"), icon="\ue8b7"),
    ),
}

_AUDIOBOOK = Action("txt-voice", "Audiobook", "A Windows voice reads it aloud, offline", "creative", "mp3",
                     _h("text", "audiobook"), "ffmpeg", "\ue7f6", " (audiobook)",
                     variants=(_v("Slow", velocity=-2), _v("Normal", velocity=0), _v("Fast", velocity=3)))
_READABLE_ONES = {Format.PDF, Format.DOCX, Format.TXT, Format.MD, Format.HTML, Format.EPUB, Format.MOBI, Format.FB2}
_QR = Action("txt-qr", "QR code", "Turns the link or short text into a QR code", "creative", "png",
             _h("image", "text_to_qr"), icon="\ued14", suffix=" (QR)")
_FILE_DETAILS = Action("details", "Details", "Title, author, date, location, camera… See it, change it or erase it", "tool", "", icon="\ue946", editor="details")
_POINTS = Action("dat-map", "Points on the map", "Survey points or addresses with coordinates, to Google Earth, Shapefile or CAD", "tool", "", icon="\ue707", maximum=1,
                 editor="map_view")
_GENERAL_ITEMS = (
    Action("zip", "ZIP file", "Everything in a single file", "tool", "zip",
           _h("files", "compress"), icon="\uf012", merges=True, variants=(_v("ZIP", "zip"), _v("7Z", "7z"))),
    Action("phone", "To phone", "Send it to your phone over Wi-Fi by scanning a code", "tool", "", icon="\ue8ea", editor="phone"),
    Action("shelf", "To the shelf", "Leaves them at one side of the screen while you look for the rest", "tool", "", icon="\ue7b8", editor="shelf"),
    Action("binder", "To a binder", "Puts them in a project that comes out as one PDF, with cover, contents and page numbers", "tool", "", icon="\ue82d", editor="binder"),
    Action("sha256", "Checksum", "SHA-256, to check that it hasn't changed", "tool", "sha256",
           _h("files", "fingerprint"), icon="\ue928", merges=True),
)

_QUALITY = (_v("Maximum", quality=96), _v("Normal", quality=88), _v("Light", quality=72), _v("Web 1920", quality=80, max_side=1920))
_KBPS = (_v("320 kbps", kbps=320), _v("192 kbps", kbps=192), _v("128 kbps", kbps=128), _v("64 voice", kbps=64))
_DETAILS = {
    "jpg": "Works everywhere", "png": "Lossless, with transparency", "webp": "Light, for the web",
    "avif": "The lightest of all", "svg": "Traced into vectors: logos and icons", "ico": "Windows icon",
    "icns": "Mac icon", "pdf": "PDF document", "docx": "Editable Word", "xlsx": "Excel sheet",
    "pptx": "PowerPoint presentation", "txt": "Just the text", "md": "Markdown", "html": "Web page",
    "mp4": "Works everywhere", "webm": "Video for the web", "gif": "Looping animation", "mp3": "Audio that plays everywhere",
    "wav": "Uncompressed audio", "flac": "Lossless audio", "sqlite": "Database ready to query",
    "sql": "Script with CREATE and INSERT", "json": "Structured data", "yaml": "Readable configuration",
    "cbz": "Digital comic", "stl": "For 3D printing", "glb": "3D for the web and Blender", "3mf": "Modern 3D printing",
    "gpx": "Routes for GPS", "kml": "Google Earth", "geojson": "Web maps", "shp": "For ArcGIS, QGIS and Civil 3D", "gpkg": "Every layer in one file, for QGIS and ArcGIS", "epub": "E-book",
    "srt": "Subtitles that work everywhere", "vtt": "Subtitles for the web", "woff": "Font for old websites",
    "woff2": "Web font, the lightest one", "heic": "The iPhone format: light and good quality",
    "dwg": "AutoCAD drawing", "dxf": "Drawing for any CAD program",
}


def _of_format(sources: set[Format], target: Format, missing: bool) -> Action:
    ext = target.value
    detail = _DETAILS.get(ext, f"Convert to {ext.upper()}")
    engine_list = {resolve_it(o, target)[0] for o in sources}
    function, variants = None, ()
    if target in IMAGE_FORMATS and engine_list == {"pillow"} and ext in ("jpg", "webp", "avif", "heic"):
        function, variants = _h("image", "convert"), _QUALITY
    elif target in {Format.MP3, Format.M4A, Format.OGG, Format.AAC}:
        function, variants = _h("media", "audio"), _KBPS
    elif target in {Format.GIF, Format.WEBP} and sources <= VIDEO_FORMATS:
        function = _h("media", "gif")
        variants = (_v("320 px", width=320, fps=12), _v("480 px", width=480), _v("720 px", width=720, fps=18))
        detail = "Looping animation"
    elif sources == {Format.PDF} and target == Format.PPTX:
        function, variants = _h("slides", "pdf_to_pptx"), (_v("Editable"), _v("As pictures", editable=False))
        detail = "Slides with text, tables and photos you can edit"
    elif sources <= MAP_FORMATS and target in (Format.SHP, Format.GPKG):
        function, variants = _h("geo", "convert"), (_v("Lat, lon"), _v("UTM meters", meters=True))
    elif sources <= MAP_FORMATS and target == Format.DXF:
        detail = "At real scale, in UTM meters"
    if sources & FONT_FORMATS and target == Format.PNG:
        detail = "Sample sheet of the font"
    if sources & DRAWING_FORMATS and target == Format.PDF:
        detail = "Fitted to A3, with each layout on its own page"
    if sources == {Format.DWFX}:
        detail = {"pdf": "Every sheet as it was published, sharp at any size"}.get(ext, "Each sheet as a picture")
    if sources == {Format.MCDX}:
        detail = {"pdf": "The worksheet as Mathcad prints it"}.get(ext, "Each page as a picture") + ". Uses the Mathcad on your PC"
    if sources & FORMATS_3D and target == Format.PNG:
        detail = "Preview of the model"
    return Action(ext, ext.upper(), detail, "fmt", ext, function, sorted(engine_list)[0], variants=variants, engine_missing=missing)


def available_engines(config: Config) -> set[str]:
    from . import engines

    return engines.available_engines(config)


def output_extension(action: Action, variant: Variant | None, source: Path) -> str:
    ext = (variant.ext if variant else None) or action.ext
    if ext == SAME:
        ext = source.suffix.lstrip(".").lower() or "bin"
        if action.id.startswith("img-") and ext not in ("jpg", "jpeg", "png", "webp", "avif", "bmp", "gif", "tiff"):
            ext = "png" if action.id in ("img-side", "img-gray", "img-upscale") else "jpg"
    return ext


def actions_for(paths: list[Path], config: Config, available_ones: set[str] | None = None, no_minimum: bool = False) -> list[Action]:
    if available_ones is None:
        available_ones = available_engines(config)
    turned_off = set(config.offline_engines) - available_ones
    folders = any(r.is_dir() for r in paths)
    formats = {format_of(r) for r in paths}
    actions: list[Action] = []

    if not folders and formats and None not in formats:
        sources: set[Format] = formats
        first = format_of(paths[0])
        assets = set(config.active_fields)
        for target in TARGETS_BY_SOURCE.get(first, []):
            if any(target not in TARGETS_BY_SOURCE.get(o, []) for o in sources):
                continue
            categories = categories_of_format(target.value)
            if categories and not any(c.id in assets for c in categories):
                continue
            engine_list = {resolve_it(o, target)[0] for o in sources}
            if engine_list & turned_off:
                continue
            missing = any(
                m not in available_ones and not (m == "libreoffice" and office_program(o, target))
                for o in sources for m in (resolve_it(o, target)[0],)
            )
            actions.append(_of_format(sources, target, missing))
        actions.sort(key=lambda a: a.engine_missing)

    common = common_family(paths)
    own_ones = list(TOOLS.get(common, ()))
    if not folders and formats <= _READABLE_ONES:
        own_ones.append(_AUDIOBOOK)
    if len(paths) == 1 and paths[0].suffix.lower() in (".csv", ".tsv", ".xlsx"):
        own_ones.append(_POINTS)
    if len(paths) == 1 and paths[0].suffix.lower() in (".txt", ".url"):
        own_ones.append(_QR)
    if common in ("data", "document") and all(r.suffix.lower().lstrip(".") in ("json", "xml", "yaml", "toml", "html") for r in paths):
        own_ones += TOOLS["code"]
    if common == "mixed" and {family(r) for r in paths} == {"pdf", "image"}:
        own_ones.append(TOOLS["pdf"][0])
    if any(r.suffix.lower() == ".dwg" for r in paths):
        own_ones = [replace(a, engine="libredwg") for a in own_ones]
    if not folders and paths and all(map(_fields_of, paths)):
        own_ones.append(replace(_FILE_DETAILS, engine="ffmpeg") if common in ("video", "audio") else _FILE_DETAILS)
    own_ones += _GENERAL_ITEMS
    n = len(paths)
    if n == 1 and _was_covered(paths[0]):
        own_ones.sort(key=lambda a: a.editor != "uncover")
    else:
        own_ones = [a for a in own_ones if a.editor != "uncover"]
    for action in own_ones:
        if (action.minimum > n and not no_minimum) or action.engine in turned_off:
            continue
        if no_minimum and (action.maximum or action.editor) or 0 < action.maximum < n:
            continue
        if action.id == "binder" and not any(r.is_dir() or _has_pages(r) for r in paths):
            continue
        if action.id == "img-upscale" and (not UPSCALE.is_file() or any(r.suffix.lower() == ".svg" for r in paths)):
            continue
        missing = action.engine not in available_ones
        actions.append(Action(**{**action.__dict__, "engine_missing": missing}) if missing else action)
    if "autocad" not in available_ones:
        actions = [replace(a, detail=f"{a.detail}. Read without AutoCAD: check the result") if a.engine == "libredwg" else a for a in actions]
    if n > 1:
        actions.sort(key=lambda a: (a.group != "fmt", not a.merges) if a.group != "fmt" else (False, False))
    return actions


def _has_pages(path: Path) -> bool:
    from .binder import fits

    return fits(path)


def _fields_of(path: Path) -> tuple[str, ...]:
    from .tools.details import fields_of

    return fields_of(path)


def _was_covered(path: Path) -> bool:
    from .tools import private

    return private.COVERED in path.stem or private.seal(path) is not None


@dataclass(frozen=True)
class Page:
    title: str
    actions: tuple[Action, ...]


def all_for(paths: list[Path], config: Config) -> list[Action]:
    from . import recipes

    available_ones = available_engines(config)
    return actions_for(paths, config, available_ones) + recipes.for_what(paths, config, available_ones)


_THEME_OF = {
    "Text": ("ocr", "searchable", "invoices", "qr", "transcribe", "script", "voice"),
    "Protect": ("sign", "redact", "uncover", "clean", "flat", "details", "sha256"),
    "Share": ("review", "size", "compress", "zip", "phone", "favicon", "binder", "shelf"),
}
_THEME_BY_TAIL = {queue: theme for theme, queues in _THEME_OF.items() for queue in queues}
_EDIT = {"pdf": "Pages", "drawing": "Drawing", "map": "Drawing", "code": "Edit", "mail": "Files", "file": "Files", "folder": "Files"}
THEMES = ("Favorites", "Convert", "Pages", "Edit", "Drawing", "Files", "Text", "Protect", "Share", "Create", "Recipes")


def theme_of(action: Action, class_name: str = "") -> str:
    if action.group == "fmt":
        return "Convert"
    if action.group == "recipe":
        return "Recipes"
    if theme := _THEME_BY_TAIL.get(action.id.rpartition("-")[2]):
        return theme
    if action.id == "pdf-dark":
        return "Pages"
    return "Create" if action.group == "creative" else _EDIT.get(class_name, "Edit")


def sorted_ones(all_ones: list[Action], key: str, config: Config) -> list[Action]:
    hidden = set(config.wheel_hidden.get(key, []))
    all_ones = [a for a in all_ones if a.id not in hidden] or all_ones
    if order := config.wheel_order.get(key):
        place_held = {i: n for n, i in enumerate(order)}
        return sorted(all_ones, key=lambda a: place_held.get(a.id, len(place_held)))
    if config.wheel_learns:
        uses = config.wheel_uses.get(key, {})
        return sorted(all_ones, key=lambda a: -uses.get(a.id, 0) if uses.get(a.id, 0) >= 3 else 0)
    return all_ones


def pages_for(paths: list[Path], config: Config, all_ones: list[Action] | None = None) -> list[Page]:
    if all_ones is None:
        all_ones = all_for(paths, config)
    key = common_family(paths)
    all_ones = sorted_ones(all_ones, key, config)
    by_id = {a.id: a for a in all_ones}
    groups: dict[str, list[Action]] = {t: [] for t in THEMES}
    groups["Favorites"] = [by_id[i] for i in config.wheel_pinned.get(key, []) if i in by_id]
    for action in all_ones:
        groups[theme_of(action, key)].append(action)
    if len(all_ones) <= PER_PAGE:
        favorites = groups["Favorites"]
        return [Page("Everything", tuple(favorites + [a for a in all_ones if a not in favorites]))] if all_ones else []
    return [Page(t, tuple(g)) for t, g in groups.items() if g]


@dataclass
class ActionResult:
    outputs: list[tuple[Path, Path]] = field(default_factory=list)
    errors: list[tuple[Path, str]] = field(default_factory=list)
    cancelled: bool = False


def _free(path: Path, is_folder: bool) -> Path:
    name, ext = (path.name, "") if is_folder else (path.stem, path.suffix)
    candidate_one, n = path, 2
    while os.path.lexists(candidate_one):
        candidate_one = path.with_name(f"{name} ({n}){ext}")
        n += 1
    return candidate_one


def _open_to_its_folder(path: Path) -> None:
    empty = (ctypes.c_byte * 8)()
    security = ctypes.WinDLL("advapi32")
    security.InitializeAcl(empty, 8, 2)
    security.SetNamedSecurityInfoW(ctypes.c_wchar_p(str(path)), 1, 0x4 | 0x20000000, None, None, empty, None)


def put(done: Path, wanted: Path, is_folder: bool = False) -> Path:
    refused = 0
    while True:
        final = _free(wanted, is_folder)
        try:
            os.rename(done, final)
            break
        except FileExistsError:
            continue
        except PermissionError:
            refused += 1
            if refused == 10:
                raise
            time.sleep(0.1)
    _open_to_its_folder(final)
    return final


IN_PASSING = Path(tempfile.gettempdir()) / "Alidade-web"
TEMPORARY = Path(tempfile.gettempdir()).resolve()


def downloads() -> Path:
    from PySide6.QtCore import QStandardPaths

    return Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation) or Path.home() / "Downloads")


def _is_temporary(path: Path) -> bool:
    return IN_PASSING in path.parents or TEMPORARY in path.resolve().parents


def _output_folder(source: Path, config: Config) -> Path:
    chosen = config.output_folder.strip()
    base = Path(chosen) if chosen else downloads() if _is_temporary(source) else source.parent
    try:
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=base):
            return base
    except OSError:
        backup = downloads()
        backup.mkdir(parents=True, exist_ok=True)
        return backup


def _name(action: Action, variant: Variant | None, source: Path, suffix: bool = True) -> str:
    ext = output_extension(action, variant, source)
    return (source.name if source.is_dir() else source.stem) + (action.suffix if suffix else "") + ("" if ext == FOLDER else f".{ext}")


class Work:
    def __init__(self, action: Action, variant: Variant | None, paths: list[Path], config: Config,
                 on_progress_step: Callable[[float, int, int], None] | None = None) -> None:
        self.action = action
        self.variant = variant
        self.config = config
        self.batches = [paths] if action.merges else [[r] for r in paths]
        self._on_progress_step = on_progress_step
        self._advances = [0.0] * len(self.batches)
        self._done_count = 0
        self._made: list[Path] = []
        self._lock = threading.Lock()
        self._tasks = [Task(lambda f, i=i: self._move_on(i, f)) for i in range(len(self.batches))]

    def cancel(self) -> None:
        for task in self._tasks:
            task.cancel()

    def _move_on(self, index: int, fraction: float, done: bool = False) -> None:
        with self._lock:
            self._advances[index] = max(self._advances[index], fraction)
            self._done_count += done
            total = sum(self._advances) / len(self._advances)
            done_count = self._done_count
        if self._on_progress_step:
            self._on_progress_step(total, done_count, len(self.batches))

    def run_it(self) -> ActionResult:
        result = ActionResult()
        threads = {"ffmpeg": 2, "libreoffice": 12}.get(self.action.engine, min(4, os.cpu_count() or 2))
        with ThreadPoolExecutor(threads) as group:
            futures = {group.submit(self._one_item, i): i for i in range(len(self.batches))}
            for future in as_completed(futures):
                i = futures[future]
                source = self.batches[i][0]
                try:
                    result.outputs.append((source, future.result()))
                    self._made.append(result.outputs[-1][1])
                except Cancelled:
                    result.cancelled = True
                except Exception as e:
                    result.errors.append((source, explain(e, source)))
                self._move_on(i, 1.0, done=True)
        place_held = {batch[0]: i for i, batch in enumerate(self.batches)}
        for listing in (result.outputs, result.errors):
            listing.sort(key=lambda pair: place_held[pair[0]])
        threading.Thread(target=self._sweep, daemon=True).start()
        return result

    def _sweep(self) -> None:
        sweep_leftovers()
        for folder in {p.parent for p in self._made}:
            sweep_unfinished(folder)

    def _one_item(self, index: int) -> Path:
        batch = self.batches[index]
        source, action = batch[0], self.action
        ext = output_extension(action, self.variant, source)
        base = _output_folder(source, self.config)
        task = self._tasks[index]
        workshop = Path(tempfile.mkdtemp(prefix=".alidade-", dir=base))
        try:
            with task:
                task.verify()
                if action.steps:
                    self._recipe(batch, workshop, task)
                else:
                    self._call_it(action, self.variant, batch, workshop / _name(action, self.variant, source))
                task.verify()
            done_count = sorted(workshop.iterdir())
            if not done_count:
                raise ConversionError("The conversion produced no file.")
            if len(done_count) == 1:
                return put(done_count[0], base / done_count[0].name, done_count[0].is_dir())
            together = Path(tempfile.mkdtemp(prefix=".alidade-", dir=base))
            try:
                for done in done_count:
                    put(done, together / done.name, done.is_dir())
                return put(together, base / (source.stem + (action.suffix if action.steps else f" ({ext.upper()})")), True)
            finally:
                shutil.rmtree(together, ignore_errors=True)
        finally:
            shutil.rmtree(workshop, ignore_errors=True)

    def _recipe(self, batch: list[Path], workshop: Path, task: Task) -> None:
        from . import recipes

        steps, current_ones = self.action.steps, batch
        available_ones = available_engines(self.config)
        with tempfile.TemporaryDirectory(prefix="alidade-recipe-", ignore_cleanup_errors=True) as tmp:
            for i, step in enumerate(steps):
                last = i == len(steps) - 1
                groups = [current_ones] if recipes.joins([step]) else [[r] for r in current_ones]
                done_count: list[Path] = []
                for j, group in enumerate(groups):
                    task.verify()
                    action, variant = recipes.require(step, group, self.config, available_ones)
                    place_name = Path(tmp) / f"{i}-{j}"
                    place_name.mkdir()
                    with task.segment((i + j / len(groups)) / len(steps), 1 / len(steps) / len(groups)):
                        try:
                            self._call_it(action, variant, group, place_name / _name(action, variant, group[0], suffix=False))
                        except NoChanges:
                            shutil.copyfile(group[0], place_name / group[0].name)
                    new_items = sorted(place_name.iterdir())
                    if not new_items:
                        raise ConversionError(f"The step “{action.label}” produced nothing.")
                    if not last and len(new_items) == 1 and new_items[0].is_dir():
                        new_items = sorted(p for p in new_items[0].rglob("*") if p.is_file())
                    done_count += new_items
                current_ones = done_count
            for done in current_ones:
                name = done.name
                if len(current_ones) == 1:
                    ext = "" if done.is_dir() else done.suffix
                    same = not ext or ext.lower() == batch[0].suffix.lower()
                    name = batch[0].stem + (self.action.suffix if same else "") + ext
                shutil.move(done, _free(workshop / name, done.is_dir()))

    def _call_it(self, action: Action, variant: Variant | None, batch: list[Path], target: Path) -> None:
        options = variant.options if variant else {}
        if action.function is not None:
            action.function(batch if action.merges else batch[0], target, **options)
            return
        source = batch[0]
        origin, a = format_of(source), format_of(target)
        assert origin is not None and a is not None
        result = convert(Request(source, target, origin, a), self.config)
        if not result.ok:
            raise ConversionError(result.error or "Unknown error.")
