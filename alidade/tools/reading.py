from __future__ import annotations

import html
import io
import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

from ..processes import ConversionError

PLAIN = {
    "txt", "md", "markdown", "csv", "tsv", "json", "jsonl", "xml", "yaml", "yml", "toml", "sql", "srt", "vtt", "ass", "lrc", "tex", "bib", "rst", "org", "adoc",
    "kml", "geojson", "gpx", "py", "js", "ts", "css", "java", "c", "h", "cpp", "hpp", "cs", "go", "rs", "sh", "ps1", "bat", "ini", "cfg", "log", "m", "r",
    "ipynb", "vb", "bas", "php", "rb", "lua", "url", "ics", "vcf",
}
WEB = {"html", "htm", "xhtml"}
BY_PAGES = {"pdf", "xps", "oxps", "epub", "mobi", "fb2"}
WORD = {"docx", "docm", "dotx", "dotm"}
EXCEL = {"xlsx", "xlsm", "xltx", "xltm"}
POWERPOINT = {"pptx", "pptm", "potx", "ppsx"}
OPEN_DOCUMENT = {"odt", "ods", "odp", "odg", "ott"}
OTHERS = {"rtf", "eml", "mcdx", "dxf"}
READABLE = PLAIN | WEB | BY_PAGES | WORD | EXCEL | POWERPOINT | OPEN_DOCUMENT | OTHERS

_LARGEST_TEXT = 8_000_000
_LARGEST_PART = 150_000_000
_CHUNK = 6000


@dataclass
class Page:
    text: str
    number: int = 0
    place: str = ""
    scanned: bool = False


def can_read(path: Path) -> bool:
    return path.suffix.lower().lstrip(".") in READABLE


def read(path: Path) -> Iterator[Page]:
    ext = path.suffix.lower().lstrip(".")
    if ext in BY_PAGES:
        yield from _by_pages(path, ext)
    elif ext in POWERPOINT:
        yield from _powerpoint(path)
    elif ext in EXCEL:
        yield from _excel(path)
    elif ext in WORD:
        with zipfile.ZipFile(path) as z:
            names = sorted((n for n in z.namelist() if re.fullmatch(r"word/(document|header\d*|footer\d*|footnotes|endnotes|comments)\.xml", n)),
                           key=lambda n: "document" not in n)
            for name in names:
                yield from _pieces(_xml(z, name))
    elif ext in OPEN_DOCUMENT:
        with zipfile.ZipFile(path) as z:
            yield from _pieces(_open_document(z))
    elif ext == "mcdx":
        yield from _pieces(_mathcad(path))
    elif ext == "dxf":
        yield from _pieces(_dxf(path))
    elif ext == "eml":
        yield from _pieces(_mail(path))
    elif ext in PLAIN | WEB | {"rtf"}:
        text = _plain(path)
        yield from _pieces(_without_tags(text) if ext in WEB else _rtf(text) if ext == "rtf" else text)


def _pieces(text: str) -> Iterator[Page]:
    start = 0
    while start < len(text):
        end = start + _CHUNK
        if end < len(text):
            end = max(text.rfind("\n", start + _CHUNK // 2, end), text.rfind(" ", start + _CHUNK // 2, end), start + _CHUNK // 2) + 1
        if piece := text[start:end].strip():
            yield Page(piece)
        start = end


def _by_pages(path: Path, ext: str) -> Iterator[Page]:
    import pymupdf

    with pymupdf.open(str(path)) as document:
        if document.needs_pass:
            raise ConversionError("It's password-protected.")
        real = ext in ("pdf", "xps", "oxps")
        for n, page in enumerate(document, 1):
            text = re.sub(r"(\w)[-\u00ad]\n(\w)", r"\1\2", page.get_text("text"))
            scanned = ext == "pdf" and len(text.split()) < 4 and bool(page.get_images() or page.get_drawings()[:1])
            yield Page(text, n if real else 0, f"page {n}" if real else "", scanned)


def _part(z: zipfile.ZipFile, name: str) -> bytes:
    if z.getinfo(name).file_size > _LARGEST_PART:
        raise ConversionError("It's too large to look inside.")
    return z.read(name)


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _xml(z: zipfile.ZipFile, name: str) -> str:
    if name not in z.namelist():
        return ""
    out: list[str] = []
    for event, e in ElementTree.iterparse(io.BytesIO(_part(z, name)), ("start", "end")):
        kind = _local(e.tag)
        if event == "start":
            if kind in ("tab", "br", "tc"):
                out.append(" ")
        elif kind == "t":
            out.append(e.text or "")
        elif kind == "p":
            out.append("\n")
            e.clear()
    return "".join(out)


def _open_document(z: zipfile.ZipFile) -> str:
    def words(e) -> str:
        inside = " " if _local(e.tag) in ("tab", "line-break", "s") else e.text or ""
        return inside + "".join(words(child) + (child.tail or "") for child in e)

    out: list[str] = []
    for _event, e in ElementTree.iterparse(io.BytesIO(_part(z, "content.xml"))):
        kind = _local(e.tag)
        if kind in ("p", "h"):
            out.append(words(e) + "\n")
            e.clear()
        elif kind == "table-cell" and out:
            out[-1] = out[-1].rstrip("\n") + "  "
        elif kind == "table-row":
            out.append("\n")
    return "".join(out)


def _powerpoint(path: Path) -> Iterator[Page]:
    with zipfile.ZipFile(path) as z:
        slides = {int(m[1]): m[0] for n in z.namelist() if (m := re.fullmatch(r"ppt/slides/slide(\d+)\.xml", n))}
        for number in sorted(slides):
            text = _xml(z, slides[number]) + _xml(z, f"ppt/notesSlides/notesSlide{number}.xml")
            yield Page(text, number, f"slide {number}")


def _excel(path: Path) -> Iterator[Page]:
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            for _event, e in ElementTree.iterparse(io.BytesIO(_part(z, "xl/sharedStrings.xml"))):
                if _local(e.tag) == "si":
                    shared.append("".join(t.text or "" for t in e.iter() if _local(t.tag) == "t"))
                    e.clear()
        links = {}
        if "xl/_rels/workbook.xml.rels" in names:
            links = {r.get("Id"): r.get("Target", "").lstrip("/").removeprefix("xl/") for r in ElementTree.fromstring(_part(z, "xl/_rels/workbook.xml.rels"))}
        book = ElementTree.fromstring(_part(z, "xl/workbook.xml"))
        for number, sheet in enumerate((e for e in book.iter() if _local(e.tag) == "sheet"), 1):
            target = links.get(next((v for k, v in sheet.attrib.items() if _local(k) == "id"), ""), "")
            if f"xl/{target}" not in names:
                continue
            for page in _pieces(_cells(io.BytesIO(_part(z, f"xl/{target}")), shared)):
                yield Page(page.text, number, sheet.get("name", ""))


def _cells(source, shared: list[str]) -> str:
    out: list[str] = []
    for _event, e in ElementTree.iterparse(source):
        kind = _local(e.tag)
        if kind == "c":
            value = "".join(t.text or "" for t in e.iter() if _local(t.tag) in ("v", "t"))
            if e.get("t") == "s":
                value = shared[int(value)] if value.isdigit() and int(value) < len(shared) else ""
            elif e.get("t") in (None, "n") and "." in value:
                try:
                    value = f"{float(value):.10g}"
                except ValueError:
                    pass
            if value:
                out.append(value + "  ")
            e.clear()
        elif kind == "row":
            out.append("\n")
            e.clear()
    return "".join(out)


def _mathcad(path: Path) -> str:
    out: list[str] = []
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if name.endswith("worksheet.xml"):
                for _event, e in ElementTree.iterparse(io.BytesIO(_part(z, name))):
                    kind = _local(e.tag)
                    if kind in ("id", "real", "str", "unit") and e.text and e.text.strip():
                        out.append(e.text.strip() + " ")
                    elif kind == "region":
                        out.append("\n")
                        e.clear()
            elif name.lower().endswith(".xamlpackage"):
                try:
                    with zipfile.ZipFile(io.BytesIO(_part(z, name))) as inner:
                        for part in inner.namelist():
                            if part.lower().endswith(".xaml"):
                                out.append(_xaml(_part(inner, part)) + "\n")
                except zipfile.BadZipFile:
                    continue
    return "".join(out)


def _xaml(data: bytes) -> str:
    out = []
    for _event, e in ElementTree.iterparse(io.BytesIO(data)):
        if _local(e.tag) == "Run":
            out.append(e.get("Text") or e.text or "")
        elif _local(e.tag) == "Paragraph":
            out.append("\n")
    return "".join(out)


def _dxf(path: Path) -> str:
    with open(path, "rb") as f:
        start = f.read(3_000_000)
        if start.startswith(b"AutoCAD Binary DXF"):
            return ""
        if path.stat().st_size > 400_000_000:
            raise ConversionError("It's too large to look inside.")
        data = start + f.read()
    modern = (m := re.search(rb"\$ACADVER\s+1\s+AC(\d+)", start)) is None or int(m[1]) >= 1021
    lines = data.decode("utf-8" if modern else "cp1252", errors="replace").splitlines()
    del data
    out, inside, text = [], False, ""
    for code, value in zip(lines[::2], lines[1::2]):
        code = code.strip()
        if code == "0":
            if text:
                out.append(text)
            inside, text = value.strip() in ("TEXT", "MTEXT", "ATTRIB", "ATTDEF", "MULTILEADER", "DIMENSION"), ""
        elif inside and code in ("1", "3", "304"):
            text += value
    out.append(text)
    plain = "\n".join(t for t in out if t and t != "<>")
    plain = re.sub(r"\\U\+([0-9A-Fa-f]{4})", lambda m: chr(int(m[1], 16)), plain)
    plain = re.sub(r"\\[Pp~]|\\[ACcfFHhLlOoQTWKk][^;\\{}]*;|\\[LlOoKk]|[{}]", " ", plain)
    return re.sub(r"(?i)%%c", "Ø", re.sub(r"(?i)%%d", "°", re.sub(r"(?i)%%p", "±", re.sub(r"(?i)%%[uo]", "", plain))))


def _mail(path: Path) -> str:
    from email import policy
    from email.parser import BytesParser

    with open(path, "rb") as f:
        message = BytesParser(policy=policy.default).parse(f)
    out = [f"{h}: {message[h]}" for h in ("Subject", "From", "To", "Date") if message[h]]
    body = message.get_body(("plain", "html"))
    if body is not None:
        text = body.get_content()
        out.append(_without_tags(text) if body.get_content_subtype() == "html" else text)
    out += [a.get_filename() or "" for a in message.iter_attachments()]
    return "\n".join(out)


def _plain(path: Path) -> str:
    with open(path, "rb") as f:
        data = f.read(_LARGEST_TEXT)
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8-sig", "strict" if len(data) < _LARGEST_TEXT else "ignore")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


def _without_tags(text: str) -> str:
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>|<!--.*?-->", " ", text)
    text = re.sub(r"(?i)<(br|/p|/div|/tr|/li|/h\d)\b[^>]*>", "\n", text)
    return re.sub(r"[ \t]+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text)))


def _rtf(text: str) -> str:
    text = re.sub(r"(?s)\{\\\*?\\?(?:fonttbl|colortbl|stylesheet|info|pict|themedata|listtable|listoverridetable|generator|datastore)\b(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}", "", text)
    text = re.sub(r"\\u(-?\d+) ?(?:\\'[0-9a-f]{2}|\?)?", lambda m: chr(int(m[1]) % 65536), text)
    text = re.sub(r"\\'([0-9a-fA-F]{2})", lambda m: bytes.fromhex(m[1]).decode("cp1252", "replace"), text)
    text = re.sub(r"\\(par|line|row|page)\b ?", "\n", text)
    return re.sub(r"\\[a-zA-Z]+-?\d* ?|\\[^a-zA-Z]|[{}]", "", text)
