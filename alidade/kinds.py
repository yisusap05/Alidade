from dataclasses import dataclass
from enum import Enum
from pathlib import Path


class Format(Enum):
    PDF = "pdf"
    DOCX = "docx"
    DOC = "doc"
    ODT = "odt"
    RTF = "rtf"
    TXT = "txt"
    XLSX = "xlsx"
    XLS = "xls"
    ODS = "ods"
    CSV = "csv"
    PPTX = "pptx"
    PPT = "ppt"
    ODP = "odp"
    JPG = "jpg"
    JPEG = "jpeg"
    PNG = "png"
    WEBP = "webp"
    BMP = "bmp"
    GIF = "gif"
    TIFF = "tiff"
    MD = "md"
    HTML = "html"
    TEX = "tex"
    RST = "rst"
    ORG = "org"
    ADOC = "adoc"
    EPUB = "epub"
    MP3 = "mp3"
    WAV = "wav"
    FLAC = "flac"
    AAC = "aac"
    OGG = "ogg"
    OPUS = "opus"
    WMA = "wma"
    M4A = "m4a"
    AIFF = "aiff"
    MP4 = "mp4"
    AVI = "avi"
    MKV = "mkv"
    MOV = "mov"
    WMV = "wmv"
    FLV = "flv"
    WEBM = "webm"
    MPEG = "mpeg"
    TRESGP = "3gp"
    EPS = "eps"
    PS = "ps"
    MOBI = "mobi"
    AZW3 = "azw3"
    FB2 = "fb2"
    AVIF = "avif"
    ICO = "ico"
    ICNS = "icns"
    JP2 = "jp2"
    TGA = "tga"
    PCX = "pcx"
    PPM = "ppm"
    PSD = "psd"
    SVG = "svg"
    XPS = "xps"
    CBZ = "cbz"
    TSV = "tsv"
    JSON = "json"
    JSONL = "jsonl"
    YAML = "yaml"
    TOML = "toml"
    XML = "xml"
    SQLITE = "sqlite"
    SQL = "sql"
    SRT = "srt"
    VTT = "vtt"
    ASS = "ass"
    LRC = "lrc"
    TTF = "ttf"
    OTF = "otf"
    WOFF = "woff"
    STL = "stl"
    OBJ = "obj"
    PLY = "ply"
    GLB = "glb"
    TRESMF = "3mf"
    GEOJSON = "geojson"
    KML = "kml"
    KMZ = "kmz"
    GPX = "gpx"
    SHP = "shp"
    GPKG = "gpkg"
    HEIC = "heic"
    RAW = "raw"
    WOFF2 = "woff2"
    DXF = "dxf"
    DWG = "dwg"
    DWFX = "dwfx"
    MCDX = "mcdx"
    EML = "eml"
    MSG = "msg"
    VCF = "vcf"
    ICS = "ics"
    AI = "ai"
    VSDX = "vsdx"
    ODG = "odg"


CAMERA_RAW = (
    "dng", "cr2", "cr3", "crw", "nef", "nrw", "arw", "sr2", "srf", "raf", "orf", "rw2", "pef", "srw", "3fr", "erf", "kdc", "mrw", "x3f",
)
ALIAS = {
    **dict.fromkeys(CAMERA_RAW, "raw"),
    "heif": "heic",
    "hif": "heic",
    "htm": "html",
    "tif": "tiff",
    "jpe": "jpg",
    "jfif": "jpg",
    "markdown": "md",
    "mpg": "mpeg",
    "m4v": "mp4",
    "aif": "aiff",
    "oga": "ogg",
    "db": "sqlite",
    "sqlite3": "sqlite",
    "ndjson": "jsonl",
    "ssa": "ass",
    "j2k": "jp2",
    "oxps": "xps",
    "vsdm": "vsdx",
}


def format_of(path: "Path | str") -> "Format | None":
    extension = path.suffix[1:] if isinstance(path, Path) else path.rpartition(".")[2]
    extension = extension.lower()
    try:
        return Format(ALIAS.get(extension, extension))
    except ValueError:
        return None


_AUDIO_ORDER = [
    Format.MP3,
    Format.WAV,
    Format.FLAC,
    Format.AAC,
    Format.OGG,
    Format.OPUS,
    Format.WMA,
    Format.M4A,
    Format.AIFF,
]
_VIDEO_ORDER = [
    Format.MP4,
    Format.AVI,
    Format.MKV,
    Format.MOV,
    Format.WMV,
    Format.FLV,
    Format.WEBM,
    Format.MPEG,
    Format.TRESGP,
]
AUDIO_FORMATS = set(_AUDIO_ORDER)
VIDEO_FORMATS = set(_VIDEO_ORDER)

LEGACY_FORMATS = {
    Format.EPS,
    Format.PS,
}

EBOOK_FORMATS = {
    Format.MOBI,
    Format.AZW3,
    Format.FB2,
    Format.EPUB,
}

MARKUP_FORMATS = {
    Format.MD,
    Format.HTML,
    Format.TEX,
    Format.RST,
    Format.ORG,
    Format.ADOC,
}

PANDOC_FORMATS = MARKUP_FORMATS | {
    Format.DOCX,
    Format.ODT,
    Format.TXT,
    Format.RTF,
    Format.EPUB,
}


IMAGE_FORMATS = {
    Format.JPG,
    Format.JPEG,
    Format.PNG,
    Format.WEBP,
    Format.BMP,
    Format.GIF,
    Format.TIFF,
}

OFFICE_FORMATS = {
    Format.PDF,
    Format.DOCX,
    Format.DOC,
    Format.ODT,
    Format.RTF,
    Format.TXT,
    Format.XLSX,
    Format.XLS,
    Format.ODS,
    Format.CSV,
    Format.PPTX,
    Format.PPT,
    Format.ODP,
}

TARGETS_BY_SOURCE: dict[Format, list[Format]] = {
    Format.PDF: [Format.DOCX, Format.XLSX, Format.PPTX, Format.JPG, Format.PNG],
    Format.DOCX: [Format.PDF, Format.TXT, Format.ODT, Format.RTF, Format.JPG, Format.PNG],
    Format.DOC: [Format.PDF, Format.DOCX, Format.TXT, Format.ODT, Format.JPG, Format.PNG],
    Format.ODT: [Format.PDF, Format.DOCX, Format.TXT, Format.RTF, Format.JPG, Format.PNG],
    Format.RTF: [Format.PDF, Format.DOCX, Format.TXT, Format.ODT, Format.JPG, Format.PNG],
    Format.TXT: [Format.PDF, Format.DOCX, Format.ODT, Format.JPG, Format.PNG],
    Format.XLSX: [Format.PDF, Format.CSV, Format.ODS, Format.XLS, Format.JPG, Format.PNG],
    Format.XLS: [Format.PDF, Format.XLSX, Format.CSV, Format.ODS, Format.JPG, Format.PNG],
    Format.ODS: [Format.PDF, Format.XLSX, Format.CSV, Format.JPG, Format.PNG],
    Format.CSV: [Format.PDF, Format.XLSX, Format.ODS, Format.JPG, Format.PNG],
    Format.PPTX: [Format.PDF, Format.ODP, Format.PPT, Format.JPG, Format.PNG],
    Format.PPT: [Format.PDF, Format.PPTX, Format.ODP, Format.JPG, Format.PNG],
    Format.ODP: [Format.PDF, Format.PPTX, Format.PPT, Format.JPG, Format.PNG],
    Format.JPG: [
        Format.PNG,
        Format.WEBP,
        Format.BMP,
        Format.GIF,
        Format.TIFF,
        Format.PDF,
        Format.DOCX,
        Format.XLSX,
        Format.PPTX,
    ],
    Format.JPEG: [
        Format.PNG,
        Format.WEBP,
        Format.BMP,
        Format.GIF,
        Format.TIFF,
        Format.PDF,
        Format.DOCX,
        Format.XLSX,
        Format.PPTX,
    ],
    Format.PNG: [
        Format.JPG,
        Format.WEBP,
        Format.BMP,
        Format.GIF,
        Format.TIFF,
        Format.PDF,
        Format.DOCX,
        Format.XLSX,
        Format.PPTX,
    ],
    Format.WEBP: [
        Format.JPG,
        Format.PNG,
        Format.BMP,
        Format.GIF,
        Format.TIFF,
        Format.PDF,
        Format.DOCX,
        Format.XLSX,
        Format.PPTX,
    ],
    Format.BMP: [
        Format.JPG,
        Format.PNG,
        Format.WEBP,
        Format.GIF,
        Format.TIFF,
        Format.PDF,
        Format.DOCX,
        Format.XLSX,
        Format.PPTX,
    ],
    Format.GIF: [
        Format.JPG,
        Format.PNG,
        Format.WEBP,
        Format.BMP,
        Format.TIFF,
        Format.PDF,
        Format.DOCX,
        Format.XLSX,
        Format.PPTX,
    ],
    Format.TIFF: [
        Format.JPG,
        Format.PNG,
        Format.WEBP,
        Format.BMP,
        Format.GIF,
        Format.PDF,
        Format.DOCX,
        Format.XLSX,
        Format.PPTX,
    ],
}

_MARKUP_ORDER = [
    Format.MD,
    Format.HTML,
    Format.TEX,
    Format.RST,
    Format.ORG,
    Format.ADOC,
]
_TEXT_TARGETS = _MARKUP_ORDER + [
    Format.DOCX,
    Format.ODT,
    Format.TXT,
    Format.RTF,
    Format.EPUB,
]

for _fmt in _AUDIO_ORDER:
    TARGETS_BY_SOURCE[_fmt] = [
        _target for _target in _AUDIO_ORDER if _target != _fmt
    ]

for _fmt in _VIDEO_ORDER:
    TARGETS_BY_SOURCE[_fmt] = [
        _target for _target in _VIDEO_ORDER if _target != _fmt
    ] + list(_AUDIO_ORDER)

for _fmt in _MARKUP_ORDER:
    TARGETS_BY_SOURCE[_fmt] = [
        _target for _target in _TEXT_TARGETS if _target != _fmt
    ]

for _fmt in (Format.DOCX, Format.ODT, Format.TXT, Format.RTF):
    for _target in _TEXT_TARGETS:
        if (
            _target != _fmt
            and _target not in TARGETS_BY_SOURCE[_fmt]
        ):
            TARGETS_BY_SOURCE[_fmt].append(_target)

TARGETS_BY_SOURCE[Format.EPUB] = [
    _target for _target in _TEXT_TARGETS if _target != Format.EPUB
]

_LEGACY_ORDER = [Format.EPS, Format.PS]
_LEGACY_TARGETS = [Format.PDF, Format.JPG, Format.PNG]

for _fmt in _LEGACY_ORDER:
    TARGETS_BY_SOURCE[_fmt] = [
        _target for _target in _LEGACY_TARGETS
    ]

_EBOOK_ORDER = [Format.EPUB, Format.MOBI, Format.AZW3, Format.FB2]
_EBOOK_TARGETS = [
    Format.PDF,
    Format.DOCX,
    Format.TXT,
    Format.EPUB,
    Format.MOBI,
    Format.AZW3,
    Format.FB2,
]

for _fmt in _EBOOK_ORDER:
    TARGETS_BY_SOURCE[_fmt] = [
        _target for _target in _EBOOK_TARGETS if _target != _fmt
    ]


_IMAGE_ORDER = [
    Format.JPG, Format.PNG, Format.WEBP, Format.AVIF, Format.PDF, Format.ICO,
    Format.SVG, Format.GIF, Format.TIFF, Format.BMP, Format.JP2, Format.ICNS,
    Format.TGA, Format.PCX, Format.PPM, Format.DOCX, Format.XLSX, Format.PPTX, Format.HEIC,
]
IMAGE_FORMATS |= {
    Format.AVIF, Format.ICO, Format.ICNS, Format.JP2, Format.TGA,
    Format.PCX, Format.PPM, Format.PSD, Format.SVG, Format.HEIC, Format.RAW,
}
for _fmt in IMAGE_FORMATS:
    _same_ones = {_fmt}
    if _fmt in (Format.JPG, Format.JPEG):
        _same_ones = {Format.JPG, Format.JPEG}
    TARGETS_BY_SOURCE[_fmt] = [d for d in _IMAGE_ORDER if d not in _same_ones]
ANIMATABLE_FORMATS = {Format.GIF, Format.WEBP}
TARGETS_BY_SOURCE[Format.GIF] += [Format.MP4, Format.WEBM, Format.MOV]

for _fmt in _VIDEO_ORDER:
    _first_ones = [d for d in (Format.MP4, Format.MP3, Format.GIF, Format.MOV, Format.MKV) if d != _fmt]
    TARGETS_BY_SOURCE[_fmt] = _first_ones + [
        d for d in TARGETS_BY_SOURCE[_fmt] + [Format.WEBP] if d not in _first_ones]

TARGETS_BY_SOURCE[Format.PDF] = [
    Format.DOCX, Format.JPG, Format.PNG, Format.XLSX, Format.PPTX, Format.TXT,
    Format.MD, Format.HTML, Format.SVG, Format.CBZ,
]

BOOK_FORMATS = {
    Format.EPUB, Format.MOBI, Format.FB2, Format.XPS, Format.CBZ,
}
TARGETS_BY_SOURCE[Format.XPS] = [Format.PDF, Format.TXT]
TARGETS_BY_SOURCE[Format.CBZ] = [Format.PDF]

for _fmt in _MARKUP_ORDER:
    TARGETS_BY_SOURCE[_fmt].insert(0, Format.PDF)
TARGETS_BY_SOURCE[Format.EPUB] = [
    Format.PDF, Format.DOCX, Format.TXT, Format.MD, Format.HTML, Format.ODT,
    Format.RTF, Format.MOBI, Format.AZW3, Format.FB2,
]

_DATA_ORDER = [
    Format.XLSX, Format.CSV, Format.JSON, Format.SQLITE, Format.SQL, Format.YAML,
    Format.XML, Format.HTML, Format.MD, Format.TOML, Format.JSONL, Format.TSV,
]
DATA_SOURCE_FORMATS = {
    Format.CSV, Format.TSV, Format.XLSX, Format.JSON, Format.JSONL,
    Format.TOML, Format.SQLITE, Format.VCF, Format.ICS,
}
DATA_TARGET_FORMATS = set(_DATA_ORDER)
for _fmt in DATA_SOURCE_FORMATS:
    _previous_ones = TARGETS_BY_SOURCE.setdefault(_fmt, [])
    _previous_ones += [d for d in _DATA_ORDER if d != _fmt and d not in _previous_ones]

_OWN_GROUPS = [
    [Format.SRT, Format.VTT, Format.ASS, Format.LRC],
    [Format.STL, Format.OBJ, Format.GLB, Format.TRESMF, Format.PLY],
    [Format.GEOJSON, Format.KML, Format.GPX, Format.KMZ, Format.SHP, Format.GPKG],
]
_OWN_EXTRA = [Format.TXT, Format.PNG, Format.CSV]
SUBTITLE_FORMATS, FORMATS_3D, MAP_FORMATS = (set(g) for g in _OWN_GROUPS)
for _group, _extra in zip(_OWN_GROUPS, _OWN_EXTRA):
    for _fmt in _group:
        TARGETS_BY_SOURCE[_fmt] = [d for d in _group if d != _fmt] + [_extra]

for _fmt in MAP_FORMATS:
    TARGETS_BY_SOURCE[_fmt].insert(3, Format.DXF)

FONT_FORMATS = {Format.TTF, Format.OTF, Format.WOFF, Format.WOFF2}
TARGETS_BY_SOURCE[Format.TTF] = [Format.WOFF2, Format.WOFF, Format.PNG]
TARGETS_BY_SOURCE[Format.OTF] = [Format.TTF, Format.WOFF2, Format.WOFF, Format.PNG]
TARGETS_BY_SOURCE[Format.WOFF] = [Format.TTF, Format.WOFF2, Format.PNG]
TARGETS_BY_SOURCE[Format.WOFF2] = [Format.TTF, Format.WOFF, Format.PNG]

DRAWING_FORMATS = {Format.DXF, Format.DWG}
TARGETS_BY_SOURCE[Format.DXF] = [Format.PDF, Format.PNG, Format.SVG, Format.DWG]
TARGETS_BY_SOURCE[Format.DWG] = [Format.PDF, Format.PNG, Format.SVG, Format.DXF]
TARGETS_BY_SOURCE[Format.DWFX] = [Format.PDF, Format.PNG, Format.JPG]

TARGETS_BY_SOURCE[Format.MCDX] = [Format.PDF, Format.PNG, Format.JPG]

TARGETS_BY_SOURCE[Format.AI] = [Format.PDF, Format.SVG, Format.PNG, Format.JPG]
DIAGRAM_FORMATS = {Format.VSDX, Format.ODG}
for _fmt in DIAGRAM_FORMATS:
    TARGETS_BY_SOURCE[_fmt] = [Format.PDF, Format.PNG, Format.JPG]
MAIL_FORMATS = {Format.EML, Format.MSG}
for _fmt in MAIL_FORMATS:
    TARGETS_BY_SOURCE[_fmt] = [Format.PDF, Format.HTML, Format.TXT]


@dataclass(frozen=True)
class Request:
    source: Path
    target: Path
    source_format: Format
    target_format: Format


@dataclass(frozen=True)
class Result:
    ok: bool
    output_path: Path | None = None
    error: str | None = None
