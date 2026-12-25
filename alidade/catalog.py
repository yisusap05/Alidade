from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Category:
    id: str
    name: str
    description: str
    formats: tuple[str, ...]
    engine: str


CATEGORIES: tuple[Category, ...] = (
    Category(
        "documents",
        "Documents",
        "PDF, Word, OpenDocument, RTF and text",
        ("pdf", "docx", "doc", "odt", "rtf", "txt"),
        "libreoffice",
    ),
    Category(
        "sheets",
        "Spreadsheets",
        "Excel, OpenDocument and CSV",
        ("xlsx", "xls", "ods", "csv"),
        "libreoffice",
    ),
    Category(
        "presentations",
        "Presentations",
        "PowerPoint and OpenDocument",
        ("pptx", "ppt", "odp"),
        "libreoffice",
    ),
    Category(
        "diagrams",
        "Diagrams",
        "Visio and OpenDocument drawings",
        ("vsdx", "odg"),
        "libreoffice",
    ),
    Category(
        "images",
        "Images",
        "JPG, PNG, WEBP, iPhone HEIC, camera RAW, AVIF, SVG, PSD and more",
        ("jpg", "jpeg", "png", "webp", "avif", "svg", "gif", "tiff", "bmp", "ico", "icns",
         "jp2", "tga", "pcx", "ppm", "psd", "heic", "raw"),
        "pillow",
    ),
    Category(
        "audio",
        "Audio",
        "MP3, WAV, FLAC, AAC, OGG, OPUS, WMA, M4A and AIFF",
        ("mp3", "wav", "flac", "aac", "ogg", "opus", "wma", "m4a", "aiff"),
        "ffmpeg",
    ),
    Category(
        "video",
        "Video",
        "MP4, AVI, MKV, MOV, WMV, FLV, WEBM, MPEG and 3GP",
        ("mp4", "avi", "mkv", "mov", "wmv", "flv", "webm", "mpeg", "3gp"),
        "ffmpeg",
    ),
    Category(
        "ebooks",
        "E-books",
        "EPUB, MOBI, AZW3, FB2, XPS and CBZ",
        ("epub", "mobi", "azw3", "fb2", "xps", "cbz"),
        "pymupdf",
    ),
    Category(
        "data",
        "Text and markup",
        "Markdown, HTML, LaTeX, reStructuredText, Org and AsciiDoc",
        ("md", "html", "tex", "rst", "org", "adoc"),
        "pandoc",
    ),
    Category(
        "tables",
        "Data",
        "JSON, YAML, TOML, XML, SQLite, SQL and TSV",
        ("json", "jsonl", "yaml", "toml", "xml", "sqlite", "sql", "tsv"),
        "internal",
    ),
    Category(
        "subtitles",
        "Subtitles",
        "SRT, WebVTT, ASS and LRC",
        ("srt", "vtt", "ass", "lrc"),
        "internal",
    ),
    Category(
        "fonts",
        "Fonts",
        "TTF, OTF, WOFF and WOFF2",
        ("ttf", "otf", "woff", "woff2"),
        "internal",
    ),
    Category(
        "cad_3d",
        "3D models",
        "STL, OBJ, 3MF, GLB and PLY",
        ("stl", "obj", "3mf", "glb", "ply"),
        "internal",
    ),
    Category(
        "plans",
        "CAD drawings",
        "DXF, DWG and DWFx",
        ("dxf", "dwg", "dwfx"),
        "internal",
    ),
    Category(
        "calculations",
        "Calculations",
        "Mathcad Prime worksheets",
        ("mcdx",),
        "mathcad",
    ),
    Category(
        "maps",
        "Maps and routes",
        "GeoJSON, KML, KMZ, GPX, Shapefile and GeoPackage",
        ("geojson", "kml", "kmz", "gpx", "shp", "gpkg"),
        "internal",
    ),
    Category(
        "mail",
        "Mail and calendar",
        "Emails, Outlook messages, contacts and calendars",
        ("eml", "msg", "vcf", "ics"),
        "internal",
    ),
    Category(
        "legacy",
        "Print and illustration",
        "Illustrator, EPS and PostScript",
        ("ai", "eps", "ps"),
        "ghostscript",
    ),
)

def categories_of_format(extension: str) -> tuple[Category, ...]:
    normalized_extension = extension.lower().lstrip(".")
    return tuple(
        category
        for category in CATEGORIES
        if normalized_extension in category.formats
    )
