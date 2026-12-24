from __future__ import annotations

import io
import os
import re
import struct
import zipfile
import zlib
from datetime import datetime, timedelta
from pathlib import Path

from ..processes import ConversionError, run_action
from ..kinds import AUDIO_FORMATS, IMAGE_FORMATS, VIDEO_FORMATS, Format, format_of

NAMES = {"title": "Title", "author": "Author", "album": "Album", "text": "Description", "keys": "Keywords", "copyright": "Copyright",
           "date_text": "Date", "place_name": "Location"}
_LOSSLESS = {Format.JPG, Format.JPEG, Format.PNG, Format.WEBP}
_OFFICE = {Format.DOCX, Format.XLSX, Format.PPTX}
_IMAGES = IMAGE_FORMATS | {Format.HEIC, Format.AVIF, Format.RAW, Format.TIFF}
_EXIF, _GPS = 0x8769, 0x8825
_DATES = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y:%m:%d %H:%M:%S", "%Y:%m:%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M")


def fields_of(path: Path) -> tuple[str, ...]:
    f = format_of(path)
    if f in _IMAGES:
        return "title", "author", "text", "keys", "copyright", "date_text", "place_name"
    if f == Format.PDF:
        return "title", "author", "text", "keys", "date_text"
    if f in _OFFICE:
        return "title", "author", "text", "keys", "date_text"
    if f in AUDIO_FORMATS | VIDEO_FORMATS:
        return "title", "author", "album", "text", "copyright", "date_text"
    return ()


def editable(path: Path) -> bool:
    f = format_of(path)
    return f in _LOSSLESS if f in _IMAGES else bool(fields_of(path))


def read_date(text: str) -> datetime:
    cleaned = re.sub(r"(?:\.\d+)?(?:Z|[+-]\d\d:?\d\d)?$", "", text.strip()) if "T" in text else text.strip()
    for shape in _DATES:
        try:
            return datetime.strptime(cleaned, shape)
        except ValueError:
            continue
    raise ConversionError("Write the date like this: 2026-12-23 14:30")


def read_place(text: str) -> tuple[float, float]:
    numbers = re.fullmatch(r"\s*([+-]?\d{1,2}(?:\.\d+)?)\s*°?\s*([NSns]?)\s*[,;\s]\s*([+-]?\d{1,3}(?:\.\d+)?)\s*°?\s*([EWOewo]?)\s*", text)
    if numbers:
        lat = float(numbers[1]) * (-1 if numbers[2].upper() == "S" else 1)
        lon = float(numbers[3]) * (-1 if numbers[4].upper() in ("W", "O") else 1)
        if abs(lat) <= 90 and abs(lon) <= 180:
            return lat, lon
    raise ConversionError("Write the location as latitude, longitude. For example: 18.4861, -69.9312")


def _review(changes: dict[str, str]) -> None:
    if changes.get("date_text") and not re.fullmatch(r"\d{4}", changes["date_text"]):
        read_date(changes["date_text"])
    if changes.get("place_name"):
        read_place(changes["place_name"])


class _Jpeg:
    _XMP = b"http://ns.adobe.com/xap/1.0/\0"

    def __init__(self, data: bytes) -> None:
        self.parts: list[tuple[int, bytes]] = []
        i = 2
        while i + 4 <= len(data):
            if data[i] != 0xFF:
                raise ConversionError("The JPG file is damaged.")
            if data[i + 1] == 0xFF:
                i += 1
                continue
            mark, length = data[i + 1], int.from_bytes(data[i + 2 : i + 4], "big")
            if mark == 0xDA:
                break
            self.parts.append((mark, data[i + 4 : i + 2 + length]))
            i += 2 + length
        self.remainder = data[i:]

    def _is_it(self, what: str, mark: int, body: bytes) -> bool:
        return mark == 0xE1 and body.startswith(b"Exif\0" if what == "exif" else self._XMP)

    def datum_value(self, what: str) -> bytes:
        body = next((c for m, c in self.parts if self._is_it(what, m, c)), b"")
        return body[6 if what == "exif" else len(self._XMP) :]

    def put(self, what: str, datum_value: bytes) -> None:
        self.parts = [(m, c) for m, c in self.parts if not self._is_it(what, m, c)]
        if datum_value:
            body = (b"Exif\0\0" if what == "exif" else self._XMP) + datum_value
            if len(body) > 65533:
                raise ConversionError("That's too much text for a JPG.")
            after_that = 1 if self.parts and self.parts[0][0] == 0xE0 else 0
            self.parts.insert(after_that + (what == "xmp" and bool(self.datum_value("exif"))), (0xE1, body))

    def remove_iptc(self) -> None:
        self.parts = [(m, c) for m, c in self.parts if m != 0xED]

    def empty_out(self) -> None:
        self.parts = [(m, c) for m, c in self.parts
                       if m not in (0xFE, *range(0xE1, 0xF0)) or m == 0xEE and c.startswith(b"Adobe") or m == 0xE2 and c.startswith(b"ICC_PROFILE")]
        i = 0
        while (i := self.remainder.find(b"\xff", i)) >= 0 and i + 1 < len(self.remainder):
            mark = self.remainder[i + 1]
            if mark == 0xD9:
                self.remainder = self.remainder[: i + 2]
                return
            i += 2 + int.from_bytes(self.remainder[i + 2 : i + 4], "big") if mark not in (0, 0xFF, *range(0xD0, 0xD8)) else 1 if mark == 0xFF else 2

    def texts(self) -> dict[str, str]:
        return {}

    def put_texts(self, _texts: dict[str, str]) -> None:
        pass

    def bytes(self) -> bytes:
        return b"\xff\xd8" + b"".join(b"\xff" + bytes([m]) + (len(c) + 2).to_bytes(2, "big") + c for m, c in self.parts) + self.remainder


class _Png:
    _XMP = b"XML:com.adobe.xmp"
    _KEYS = {"title": "Title", "author": "Author", "text": "Description", "copyright": "Copyright", "date_text": "Creation Time"}

    def __init__(self, data: bytes) -> None:
        self.parts: list[tuple[bytes, bytes]] = []
        i = 8
        while i + 8 <= len(data):
            length = int.from_bytes(data[i : i + 4], "big")
            self.parts.append((data[i + 4 : i + 8], data[i + 8 : i + 8 + length]))
            i += 12 + length
            if self.parts[-1][0] == b"IEND":
                break
        self.remainder = data[i:]

    def _is_it(self, what: str, kind: bytes, body: bytes) -> bool:
        return kind == b"eXIf" if what == "exif" else kind == b"iTXt" and body.startswith(self._XMP + b"\0")

    def datum_value(self, what: str) -> bytes:
        body = next((c for t, c in self.parts if self._is_it(what, t, c)), b"")
        if what == "exif" or not body:
            return body
        return self._text(b"iTXt", body)[1].encode()

    def put(self, what: str, datum_value: bytes) -> None:
        self.parts = [(t, c) for t, c in self.parts if not self._is_it(what, t, c)]
        if datum_value:
            self.parts.insert(1, (b"eXIf", datum_value) if what == "exif" else (b"iTXt", self._XMP + b"\0\0\0\0\0" + datum_value))

    def remove_iptc(self) -> None:
        self.parts = [(t, c) for t, c in self.parts if not (t in (b"zTXt", b"tEXt") and c.startswith(b"Raw profile type"))]

    def empty_out(self) -> None:
        self.parts = [(t, c) for t, c in self.parts if t not in (b"tEXt", b"zTXt", b"iTXt", b"eXIf", b"tIME")]
        self.remainder = b""

    @staticmethod
    def _text(kind: bytes, body: bytes) -> tuple[str, str]:
        key, _, value = body.partition(b"\0")
        try:
            if kind == b"tEXt":
                return key.decode("latin-1"), value.decode("latin-1")
            if kind == b"zTXt":
                return key.decode("latin-1"), zlib.decompressobj().decompress(value[1:], 1 << 20).decode("latin-1")
            compressed, remainder = value[0], value[2:].split(b"\0", 2)[2]
            return key.decode("latin-1"), (zlib.decompressobj().decompress(remainder, 1 << 22) if compressed else remainder).decode("utf-8", "replace")
        except (zlib.error, IndexError):
            return key.decode("latin-1"), ""

    def texts(self) -> dict[str, str]:
        there_is = dict(self._text(t, c) for t, c in self.parts if t in (b"tEXt", b"zTXt", b"iTXt"))
        return {k: there_is[v] for k, v in self._KEYS.items() if there_is.get(v)}

    def put_texts(self, texts: dict[str, str]) -> None:
        touching = {self._KEYS[k] for k in texts if k in self._KEYS}
        self.parts = [(t, c) for t, c in self.parts if t not in (b"tEXt", b"zTXt", b"iTXt") or self._text(t, c)[0] not in touching]
        for k, v in texts.items():
            if v and k in self._KEYS:
                self.parts.insert(1, (b"iTXt", self._KEYS[k].encode() + b"\0\0\0\0\0" + v.encode()))

    def bytes(self) -> bytes:
        return b"\x89PNG\r\n\x1a\n" + b"".join(
            len(c).to_bytes(4, "big") + t + c + zlib.crc32(t + c).to_bytes(4, "big") for t, c in self.parts) + self.remainder


class _Webp:
    def __init__(self, data: bytes) -> None:
        self.parts: list[tuple[bytes, bytes]] = []
        i, end = 12, min(len(data), 8 + int.from_bytes(data[4:8], "little"))
        while i + 8 <= end:
            length = int.from_bytes(data[i + 4 : i + 8], "little")
            self.parts.append((data[i : i + 4], data[i + 8 : i + 8 + length]))
            i += 8 + length + length % 2
        self._data, self.remainder = data, data[end:]

    def datum_value(self, what: str) -> bytes:
        datum_value = next((c for t, c in self.parts if t == (b"EXIF" if what == "exif" else b"XMP ")), b"")
        return datum_value.removeprefix(b"Exif\0\0")

    def put(self, what: str, datum_value: bytes) -> None:
        kind = b"EXIF" if what == "exif" else b"XMP "
        self.parts = [(t, c) for t, c in self.parts if t != kind]
        if datum_value:
            self.parts.append((kind, datum_value))

    def remove_iptc(self) -> None:
        pass

    def empty_out(self) -> None:
        self.parts = [(t, c) for t, c in self.parts if t in (b"VP8X", b"ICCP", b"ANIM", b"ANMF", b"ALPH", b"VP8 ", b"VP8L")]
        self.remainder = b""

    def texts(self) -> dict[str, str]:
        return {}

    def put_texts(self, _texts: dict[str, str]) -> None:
        pass

    def bytes(self) -> bytes:
        kinds = {t for t, _ in self.parts}
        marks = (0x08 if b"EXIF" in kinds else 0) | (0x04 if b"XMP " in kinds else 0)
        if self.parts[0][0] == b"VP8X":
            head = self.parts[0][1]
            self.parts[0] = (b"VP8X", bytes([head[0] & ~0x0C | marks]) + head[1:])
        elif marks:
            from PIL import Image

            with Image.open(io.BytesIO(self._data)) as i:
                w, h, alpha = *i.size, "A" in i.mode
            head = bytes([marks | (0x10 if alpha else 0), 0, 0, 0]) + (w - 1).to_bytes(3, "little") + (h - 1).to_bytes(3, "little")
            self.parts.insert(0, (b"VP8X", head))
        body = b"".join(t + len(c).to_bytes(4, "little") + c + b"\0" * (len(c) % 2) for t, c in self.parts)
        return b"RIFF" + (len(body) + 4).to_bytes(4, "little") + b"WEBP" + body + self.remainder


def _open_photo(data: bytes):
    if data[:2] == b"\xff\xd8":
        return _Jpeg(data)
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return _Png(data)
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return _Webp(data)
    return None


_NS = {"dc": "http://purl.org/dc/elements/1.1/", "xmp": "http://ns.adobe.com/xap/1.0/", "photoshop": "http://ns.adobe.com/photoshop/1.0/",
       "exif": "http://ns.adobe.com/exif/1.0/", "tiff": "http://ns.adobe.com/tiff/1.0/", "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#"}
_IN_XMP = {"title": ("dc:title", "photoshop:Headline"), "author": ("dc:creator", "tiff:Artist"), "text": ("dc:description", "tiff:ImageDescription"),
           "keys": ("dc:subject",), "copyright": ("dc:rights", "tiff:Copyright"),
           "date_text": ("exif:DateTimeOriginal", "photoshop:DateCreated", "xmp:CreateDate", "tiff:DateTime"),
           "place_name": ("exif:GPSLatitude", "exif:GPSLongitude", "photoshop:City", "photoshop:State", "photoshop:Country")}


def _name(short: str) -> str:
    prefix, _, name = short.partition(":")
    return f"{{{_NS[prefix]}}}{name}"


def _tree(xmp: bytes):
    from lxml import etree

    try:
        return etree.fromstring(xmp.strip(b"\0 \r\n"), etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False))
    except (etree.XMLSyntaxError, ValueError):
        return None


def _read_xmp(xmp: bytes) -> dict[str, str]:
    output: dict[str, str] = {}
    root = _tree(xmp) if xmp else None
    if root is None:
        return output
    for field_name, which_ones in _IN_XMP.items():
        if field_name == "place_name":
            continue
        for name in map(_name, which_ones):
            node = next(root.iter(name), None)
            if node is not None:
                parts = [t.strip() for t in ([li.text or "" for li in node.iter(_name("rdf:li"))] or [node.text or ""]) if t.strip()]
                value = ", ".join(parts if field_name in ("keys", "author") else parts[:1])
            else:
                value = next((e.get(name) for e in root.iter(_name("rdf:Description")) if e.get(name)), "")
            if value:
                output[field_name] = value
                break
    return output


def _clean_xmp(xmp: bytes, fields: set[str]) -> bytes:
    from lxml import etree

    root = _tree(xmp)
    if root is None:
        return b""
    for name in (_name(n) for c in fields for n in _IN_XMP.get(c, ())):
        for node in list(root.iter(name)):
            node.getparent().remove(node)
        for node in root.iter(_name("rdf:Description")):
            node.attrib.pop(name, None)
    if "place_name" in fields:
        gps = f"{{{_NS['exif']}}}GPS"
        for node in list(root.iter()):
            if isinstance(node.tag, str) and node.tag.startswith(gps):
                node.getparent().remove(node)
                continue
            for key in [k for k in node.attrib if k.startswith(gps)]:
                del node.attrib[key]
    return etree.tostring(root.getroottree(), encoding="utf-8")


def pack(exif) -> bytes:
    if not len(exif):
        return b""
    for ifd in (exif, *([exif.get_ifd(_EXIF)] if _EXIF in exif or _EXIF in exif._ifds else [])):
        for tag, value in list(ifd.items()):
            if isinstance(value, str) and not value.isascii():
                try:
                    ifd[tag] = value.encode("latin-1")
                except UnicodeEncodeError:
                    ifd[tag] = value.encode()
    return exif.tobytes()


def _letters(value: object) -> str:
    if isinstance(value, bytes):
        value = value.decode("latin-1")
    text = str(value or "")
    try:
        text = text.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        pass
    return text.replace("\0", "").strip()


def _xp(value: object) -> str:
    datum_value = bytes(value) if isinstance(value, (bytes, tuple, list)) else b""
    return datum_value.decode("utf-16-le", "replace").replace("\0", "").strip()


def _degrees(three, ref: str) -> float | None:
    try:
        g, m, s = (float(v) for v in three)
        value = (g + m / 60 + s / 3600) * (-1 if str(ref).upper() in ("S", "W") else 1)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return value if value == value else None


def _read_photo(path: Path) -> tuple[dict[str, str], list[tuple[str, str]]]:
    from PIL import Image

    from .image import open_item

    data = _open_photo(path.read_bytes())
    exif = Image.Exif()
    if data is not None:
        if data.datum_value("exif"):
            exif.load(data.datum_value("exif"))
        with Image.open(path) as i:
            width, height = i.size
            if i.getexif().get(0x0112, 1) in (5, 6, 7, 8):
                width, height = height, width
    else:
        if format_of(path) == Format.RAW:
            with Image.open(path) as i:
                exif = i.getexif()
                width, height = i.size
        else:
            image = open_item(path)
            exif, (width, height) = image.getexif(), image.size
    inside, gps = exif.get_ifd(_EXIF), exif.get_ifd(_GPS)
    fields = {
        "title": _xp(exif.get(0x9C9B)), "author": _letters(exif.get(0x013B)) or _xp(exif.get(0x9C9D)),
        "text": _letters(exif.get(0x010E)) or _xp(exif.get(0x9C9C)), "keys": _xp(exif.get(0x9C9E)).replace(";", ", ").replace(",  ", ", "),
        "copyright": _letters(exif.get(0x8298)), "date_text": _letters(inside.get(0x9003) or inside.get(0x9004) or exif.get(0x0132)),
    }
    lat, lon = _degrees(gps.get(2), gps.get(1, "N")), _degrees(gps.get(4), gps.get(3, "E"))
    if lat is not None and lon is not None and (lat or lon):
        fields["place_name"] = f"{lat:.6f}, {lon:.6f}"
    if data is not None:
        for k, v in (_read_xmp(data.datum_value("xmp")) | data.texts()).items():
            fields[k] = fields.get(k) or v
    other_ones = [("Size", f"{width} × {height} px · {width * height / 1e6:.1f} MP")]
    mark, model = _letters(exif.get(0x010F)), _letters(exif.get(0x0110))
    other_ones.append(("Camera", model if model.lower().startswith(mark.lower().split(" ")[0]) else f"{mark} {model}".strip()))
    other_ones.append(("Lens", _letters(inside.get(0xA434))))
    try:
        t, f, iso, mm = inside.get(0x829A), inside.get(0x829D), inside.get(0x8827), inside.get(0x920A)
        if t:
            other_ones.append(("Exposure", f"1/{round(1 / float(t))} s" if float(t) < 0.5 else f"{float(t):g} s"))
        if f:
            other_ones.append(("Aperture", f"f/{float(f):.2g}"))
        if iso:
            other_ones.append(("ISO", str(iso[0] if isinstance(iso, tuple) else iso)))
        if mm:
            other_ones.append(("Focal length", f"{float(mm):g} mm"))
        if gps.get(6):
            under_the_sea = gps.get(5) in (1, b"\x01")
            other_ones.append(("Altitude", f"{float(gps[6]) * (-1 if under_the_sea else 1):.0f} m"))
    except (TypeError, ValueError, ZeroDivisionError):
        pass
    other_ones += [("Program", _letters(exif.get(0x0131))), ("Camera serial number", _letters(inside.get(0xA431))), ("Camera owner", _letters(inside.get(0xA430)))]
    return fields, other_ones


def _put_exif(exif, changes: dict[str, str]) -> None:
    from PIL.TiffImagePlugin import IFDRational

    def put(ifd, tag: int, value) -> None:
        if value:
            ifd[tag] = value
        elif tag in ifd:
            del ifd[tag]

    width = lambda t: t.encode("utf-16-le") + b"\0\0" if t else b""
    inside, gps = exif.get_ifd(_EXIF), exif.get_ifd(_GPS)
    for field_name, text in changes.items():
        if field_name == "title":
            put(exif, 0x9C9B, width(text))
        elif field_name == "author":
            put(exif, 0x013B, text.encode())
            put(exif, 0x9C9D, width(text))
        elif field_name == "text":
            put(exif, 0x010E, text.encode())
            put(exif, 0x9C9C, width(text))
        elif field_name == "keys":
            put(exif, 0x9C9E, width(";".join(c.strip() for c in re.split("[,;]", text) if c.strip())))
        elif field_name == "copyright":
            put(exif, 0x8298, text.encode())
        elif field_name == "date_text":
            when = read_date(text if len(text) > 4 else f"{text}-01-01").strftime("%Y:%m:%d %H:%M:%S") if text else ""
            for ifd, tag in ((inside, 0x9003), (inside, 0x9004), (exif, 0x0132)):
                put(ifd, tag, when)
            for tag in (0x9010, 0x9011, 0x9012, 0x9291, 0x9292):
                inside.pop(tag, None)
        elif field_name == "place_name":
            gps.clear()
            if text:
                gps[0] = b"\x02\x03\x00\x00"
                for (tag, letters), value in zip(((1, "NS"), (3, "EW")), read_place(text)):
                    everything = round(abs(value) * 3600 * 10000)
                    gps[tag] = letters[value < 0]
                    gps[tag + 1] = (IFDRational(everything // 36_000_000), IFDRational(everything // 600_000 % 60), IFDRational(everything % 600_000, 10000))
    for tag, ifd in ((_EXIF, inside), (_GPS, gps)):
        if not ifd:
            exif._ifds.pop(tag, None)
            exif.pop(tag, None) if tag in exif else None


def _photo(source: Path, changes: dict[str, str], everything: bool) -> bytes:
    from PIL import Image

    data = _open_photo(source.read_bytes())
    if data is None:
        raise ConversionError("The details of this kind of photo can only be read. Convert it to JPG to change them.")
    exif = Image.Exif()
    if data.datum_value("exif"):
        exif.load(data.datum_value("exif"))
    if everything:
        turn = exif.get(0x0112, 1)
        data.empty_out()
        exif = Image.Exif()
        if turn != 1:
            exif[0x0112] = turn
    elif changes:
        if xmp := data.datum_value("xmp"):
            data.put("xmp", _clean_xmp(xmp, set(changes)))
        data.remove_iptc()
    _put_exif(exif, changes)
    data.put("exif", pack(exif).removeprefix(b"Exif\0\0"))
    data.put_texts(changes)
    return data.bytes()


_XMP_DATES = ("exif:DateTimeOriginal", "exif:DateTimeDigitized", "photoshop:DateCreated", "xmp:CreateDate", "xmp:ModifyDate", "tiff:DateTime")
_XMP_DATE = re.compile(r"(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d)(?::(\d\d))?")
_IPTC_DAY, _IPTC_HOUR = re.compile(rb"(\x1c\x02[\x37\x3e]\x00\x08)(\d{8})"), re.compile(rb"(\x1c\x02[\x3c\x3f]\x00\x0b)(\d{6})")


def taken(path: Path) -> datetime | None:
    from PIL import Image

    try:
        with Image.open(path) as image:
            exif = image.getexif()
            inside = exif.get_ifd(_EXIF)
            text = _letters(inside.get(0x9003) or inside.get(0x9004) or exif.get(0x0132))
            text = text or _read_xmp(image.info.get("xmp") or b"").get("date_text", "") or str(image.info.get("Creation Time") or "")
        return read_date(text) if len(text) > 4 else None
    except (ConversionError, OSError, SyntaxError, struct.error, ValueError):
        return None


def shift_dates(source: Path, target: Path, seconds: int = 0) -> Path:
    from PIL import Image

    data = _open_photo(source.read_bytes())
    if data is None:
        raise ConversionError("The date of this kind of photo can only be read. Convert it to JPG to change it.")
    before = taken(source)
    if before is None:
        raise ConversionError("This photo doesn't say when it was taken. You can write the date in Details.")
    step = timedelta(seconds=seconds)

    def move(when: datetime) -> datetime:
        try:
            return when + step
        except OverflowError as e:
            raise ConversionError("That date is out of range.") from e

    exif = Image.Exif()
    if raw := data.datum_value("exif"):
        exif.load(raw)
        inside = exif.get_ifd(_EXIF)
        for ifd, tag in ((inside, 0x9003), (inside, 0x9004), (exif, 0x0132)):
            try:
                ifd[tag] = move(read_date(_letters(ifd.get(tag)))).strftime("%Y:%m:%d %H:%M:%S")
            except ConversionError:
                continue
        data.put("exif", pack(exif).removeprefix(b"Exif\0\0"))
    if xmp := data.datum_value("xmp"):
        data.put("xmp", _shift_xmp(xmp, move))
    if isinstance(data, _Jpeg):
        data.parts = [(m, _shift_iptc(c, move) if m == 0xED else c) for m, c in data.parts]
    if data.texts().get("date_text"):
        data.put_texts({"date_text": move(before).strftime("%Y:%m:%d %H:%M:%S")})
    target.write_bytes(data.bytes())
    try:
        moment = move(before).timestamp()
        os.utime(target, (moment, moment))
    except (OSError, OverflowError, ValueError):
        pass
    return target


def _shift_xmp(xmp: bytes, move) -> bytes:
    from lxml import etree

    root = _tree(xmp)
    if root is None:
        return xmp

    def new(text: str) -> str:
        found = _XMP_DATE.search(text)
        if not found:
            return text
        try:
            when = move(datetime(*(int(v or 0) for v in found.groups())))
        except ValueError:
            return text
        return text[: found.start()] + when.strftime("%Y-%m-%dT%H:%M:%S" if found[6] else "%Y-%m-%dT%H:%M") + text[found.end() :]

    for name in map(_name, _XMP_DATES):
        for node in root.iter(name):
            node.text = new(node.text or "")
        for node in root.iter(_name("rdf:Description")):
            if name in node.attrib:
                node.set(name, new(node.get(name)))
    return etree.tostring(root.getroottree(), encoding="utf-8")


def _shift_iptc(body: bytes, move) -> bytes:
    days, hours = list(_IPTC_DAY.finditer(body)), list(_IPTC_HOUR.finditer(body))
    if len(days) != len(hours):
        return body
    output = bytearray(body)
    for day, hour in zip(days, hours):
        try:
            when = move(datetime.strptime((day[2] + hour[2]).decode(), "%Y%m%d%H%M%S"))
        except ValueError:
            continue
        output[day.start(2) : day.end(2)], output[hour.start(2) : hour.end(2)] = when.strftime("%Y%m%d").encode(), when.strftime("%H%M%S").encode()
    return bytes(output)


def _read_pdf(path: Path):
    from .pdf import _open_pdf

    with _open_pdf(path) as d:
        m = d.metadata or {}
        date_text = re.match(r"(?:D:)?(\d{4})(\d\d)?(\d\d)?(\d\d)?(\d\d)?", m.get("creationDate") or "")
        fields = {"title": m.get("title"), "author": m.get("author"), "text": m.get("subject"), "keys": m.get("keywords"),
                  "date_text": "{}-{}-{} {}:{}".format(*(v or p for v, p in zip(date_text.groups(), ("", "01", "01", "00", "00")))) if date_text else ""}
        for k, v in _read_xmp((d.get_xml_metadata() or "").encode()).items():
            fields[k] = fields.get(k) or v
        r = d[0].rect
        return fields, [("Pages", str(d.page_count)), ("Page size", f"{r.width / 72:.2f} × {r.height / 72:.2f} in"), ("Made with", m.get("creator") or ""),
                        ("PDF by", m.get("producer") or ""), ("Attached files", str(d.embfile_count() or ""))]


def _pdf(source: Path, target: Path, changes: dict[str, str], everything: bool) -> None:
    from .pdf import _open_pdf

    with _open_pdf(source) as d:
        if everything:
            d.scrub(attached_files=False, clean_pages=False, embedded_files=False, hidden_text=False, javascript=False, metadata=True, redactions=False,
                    remove_links=False, reset_fields=False, reset_responses=False, thumbnails=True, xml_metadata=True)
        m = {} if everything else dict(d.metadata or {})
        for field_name, key in (("title", "title"), ("author", "author"), ("text", "subject"), ("keys", "keywords")):
            if field_name in changes:
                m[key] = changes[field_name]
        if "date_text" in changes:
            text = changes["date_text"]
            m["creationDate"] = m["modDate"] = read_date(text if len(text) > 4 else f"{text}-01-01").strftime("D:%Y%m%d%H%M%S") if text else ""
        d.set_metadata({k: v for k, v in m.items() if k in ("title", "author", "subject", "keywords", "creator", "producer", "creationDate", "modDate", "trapped")})
        d.del_xml_metadata()
        d.save(str(target), garbage=3 if everything else 1, deflate=True)


_CORE = {"title": "{http://purl.org/dc/elements/1.1/}title", "author": "{http://purl.org/dc/elements/1.1/}creator",
         "text": "{http://purl.org/dc/elements/1.1/}description",
         "keys": "{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}keywords", "date_text": "{http://purl.org/dc/terms/}created"}
_CP = "{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}"
_EMPTY_CORE = (b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/'
               b'core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/"'
               b' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"/>')


def _read_office(path: Path):
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            core = _tree(z.read("docProps/core.xml")) if "docProps/core.xml" in names else None
            app = _tree(z.read("docProps/app.xml")) if "docProps/app.xml" in names else None
    except (zipfile.BadZipFile, OSError) as e:
        raise ConversionError("The document is damaged or has a password.") from e
    read = lambda root, name: ((root.findtext(name) if root is not None else "") or "").strip()
    fields = {k: read(core, v) for k, v in _CORE.items()}
    other_ones = [("Last changed by", read(core, f"{_CP}lastModifiedBy")), ("Last printed", read(core, f"{_CP}lastPrinted").replace("T", " ").rstrip("Z")),
             ("Times saved", read(core, f"{_CP}revision"))]
    for name, key in (("Company", "Company"), ("Manager", "Manager"), ("Minutes of editing", "TotalTime"), ("Pages", "Pages"), ("Words", "Words"),
                          ("Slides", "Slides"), ("Made with", "Application"), ("Template", "Template")):
        other_ones.append((name, read(app, f"{{*}}{key}")))
    return fields, other_ones


def _office(source: Path, target: Path, changes: dict[str, str], everything: bool) -> None:
    from lxml import etree

    with zipfile.ZipFile(source) as z, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as output:
        if "docProps/core.xml" not in z.namelist():
            raise ConversionError("This document doesn't say anything about itself. Open it once in Office and save it.")
        for part in z.infolist():
            data = z.read(part)
            if part.filename == "docProps/core.xml":
                root = _tree(_EMPTY_CORE if everything else data)
                if root is None:
                    raise ConversionError("The document is damaged.")
                for field_name, text in changes.items():
                    if field_name not in _CORE:
                        continue
                    for old in root.findall(_CORE[field_name]):
                        root.remove(old)
                    if text:
                        node = etree.SubElement(root, _CORE[field_name])
                        node.text = text
                        if field_name == "date_text":
                            node.text = read_date(text if len(text) > 4 else f"{text}-01-01").strftime("%Y-%m-%dT%H:%M:%SZ")
                            node.set("{http://www.w3.org/2001/XMLSchema-instance}type", "dcterms:W3CDTF")
                data = etree.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True)
            elif part.filename == "docProps/app.xml" and everything:
                root = _tree(data)
                for node in list(root) if root is not None else ():
                    if etree.QName(node).localname in ("Company", "Manager", "TotalTime", "Template", "HyperlinkBase"):
                        root.remove(node)
                data = etree.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True) if root is not None else data
            output.writestr(part, data)


_MEDIA = {"title": "title", "author": "artist", "album": "album", "text": "comment", "copyright": "copyright", "date_text": "date"}


def _read_media(path: Path):
    from .media import Info, _ffmpeg

    text = run_action([_ffmpeg(), "-hide_banner", "-loglevel", "error", "-i", str(path), "-f", "ffmetadata", "-"], timeout=60).stdout or ""
    text = re.sub(r"\\\n", "\x01", text)
    there_is = {}
    for line in text.splitlines():
        if line.startswith("["):
            break
        key, _, value = line.partition("=")
        there_is[key.lower()] = re.sub(r"\\(.)", r"\1", value.replace("\x01", "\n"))
    info = Info(path)
    fields = {k: there_is.get(v, "") for k, v in _MEDIA.items()}
    if there_is.get("creation_time") and there_is["creation_time"].startswith(fields["date_text"]):
        fields["date_text"] = there_is["creation_time"]
    s = round(info.duration)
    other_ones = [("Length", f"{s // 3600}:{s // 60 % 60:02}:{s % 60:02}" if s >= 3600 else f"{s // 60}:{s % 60:02}"),
             ("Size", f"{info.width} × {info.height} px" if info.width and format_of(path) in VIDEO_FORMATS else "")]
    other_ones += [(n, there_is.get(c, "")) for n, c in (("Track", "track"), ("Genre", "genre"), ("Album artist", "album_artist"), ("Location", "location"),
                                              ("Phone", "com.android.version"), ("Camera", "com.apple.quicktime.model"), ("Made with", "encoder"))]
    return fields, other_ones


def _media(source: Path, target: Path, changes: dict[str, str], everything: bool) -> None:
    from .media import run_it

    order = ["-i", str(source), "-map", "0", "-ignore_unknown", "-c", "copy"]
    if everything:
        order += ["-map_metadata", "-1", "-map_metadata:s:v", "-1", "-map_metadata:s:a", "-1", "-map_chapters", "0", "-fflags", "+bitexact"]
    for field_name, text in changes.items():
        if field_name in _MEDIA:
            order += ["-metadata", f"{_MEDIA[field_name]}={text}"]
            if field_name == "date_text":
                order += ["-metadata", "creation_time=" + (read_date(text).strftime("%Y-%m-%dT%H:%M:%SZ") if len(text) > 4 else "")]
    if source.suffix.lower() == ".mp3":
        order += ["-id3v2_version", "3"]
    run_it(order, target)


def read(path: Path) -> tuple[dict[str, str], list[tuple[str, str]]]:
    f = format_of(path)
    if f in _IMAGES:
        try:
            fields, other_ones = _read_photo(path)
        except (OSError, SyntaxError, struct.error) as e:
            raise ConversionError("The photo can't be read.") from e
    elif f == Format.PDF:
        fields, other_ones = _read_pdf(path)
    elif f in _OFFICE:
        fields, other_ones = _read_office(path)
    elif f in AUDIO_FORMATS | VIDEO_FORMATS:
        fields, other_ones = _read_media(path)
    else:
        raise ConversionError("This kind of file has no details to show.")
    cleaned = {c: (fields.get(c) or "").strip() for c in fields_of(path)}
    if cleaned.get("date_text"):
        try:
            cleaned["date_text"] = read_date(cleaned["date_text"]).strftime("%Y-%m-%d %H:%M" if ":" in cleaned["date_text"] else "%Y-%m-%d")
        except ConversionError:
            cleaned["date_text"] = cleaned["date_text"] if re.fullmatch(r"\d{4}", cleaned["date_text"]) else ""
    return cleaned, [(n, v) for n, v in other_ones if v]


def write(source: Path, target: Path, changes: dict[str, str] | None = None, everything: bool = False) -> Path:
    changes = {k: v.strip() for k, v in (changes or {}).items() if k in fields_of(source)}
    _review(changes)
    f = format_of(source)
    if f in _IMAGES:
        target.write_bytes(_photo(source, changes, everything))
    elif f == Format.PDF:
        _pdf(source, target, changes, everything)
    elif f in _OFFICE:
        _office(source, target, changes, everything)
    elif f in AUDIO_FORMATS | VIDEO_FORMATS:
        _media(source, target, changes, everything)
    else:
        raise ConversionError("This kind of file has no details to change.")
    return target
