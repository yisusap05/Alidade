from __future__ import annotations

import html
import io
import zipfile
from pathlib import Path

from fontTools.ttLib import TTFont

from ..processes import ConversionError


def _open_item(source: Path) -> TTFont:
    try:
        return TTFont(source, fontNumber=0)
    except Exception as e:
        raise ConversionError(f"Couldn't read the font {source.name}.") from e


def _to_truetype(font: TTFont) -> None:
    from fontTools.pens.cu2quPen import Cu2QuPen
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib import newTable

    if "CFF2" in font:
        raise ConversionError("Variable OTF fonts can't be converted to TTF.")
    order = font.getGlyphOrder()
    glyph_list = font.getGlyphSet()
    error = font["head"].unitsPerEm / 1000
    strokes = {}
    for name in order:
        pen = TTGlyphPen(glyph_list)
        glyph_list[name].draw(Cu2QuPen(pen, error, reverse_direction=True))
        strokes[name] = pen.glyph()
    table = newTable("glyf")
    table.glyphOrder, table.glyphs = order, strokes
    font["loca"], font["glyf"] = newTable("loca"), table
    maximum_one = font["maxp"]
    maximum_one.tableVersion = 0x00010000
    for field_name in ("maxZones", "maxTwilightPoints", "maxStorage", "maxFunctionDefs", "maxInstructionDefs",
                  "maxStackElements", "maxSizeOfInstructions", "maxComponentElements"):
        setattr(maximum_one, field_name, 1 if field_name == "maxZones" else 0)
    font["post"].formatType = 2.0
    font["post"].extraNames, font["post"].mapping = [], {}
    del font["CFF "]
    font.sfntVersion = "\0\1\0\0"


def convert(source: Path, target: Path) -> Path:
    with _open_item(source) as font:
        ext = target.suffix.lower()
        cubic = "glyf" not in font
        if ext == ".ttf" and cubic:
            _to_truetype(font)
        elif ext == ".otf" and not cubic:
            raise ConversionError("The font has TrueType outlines: convert it to TTF instead of OTF.")
        font.flavor = ext[1:] if ext in (".woff", ".woff2") else None
        font.save(target)
    return target


def _name(font: TTFont, backup: str) -> str:
    return font["name"].getBestFullName() or backup


def _as_sfnt(source: Path) -> tuple[bytes, str]:
    with _open_item(source) as font:
        name = _name(font, source.stem)
        font.flavor = None
        memory = io.BytesIO()
        font.save(memory)
    return memory.getvalue(), name


def sample(source: Path, target: Path) -> Path:
    from PIL import Image, ImageDraw, ImageFont

    data, name = _as_sfnt(source)

    def f(size_value: int):
        return ImageFont.truetype(io.BytesIO(data), size_value)

    canvas = Image.new("RGB", (1600, 1130), (252, 252, 250))
    d = ImageDraw.Draw(canvas)
    black, gray = (22, 24, 28), (120, 126, 136)
    title = 96
    while title > 30 and d.textlength(name, font=f(title)) > 1440:
        title -= 6
    d.text((80, 60), name, font=f(title), fill=black)
    y = 230
    for text_line in ("ABCDEFGHIJKLMNÑOPQRSTUVWXYZ", "abcdefghijklmnñopqrstuvwxyz", "0123456789  áéíóúü  ¿?¡!  &@%€$"):
        size_value = 64
        while size_value > 20 and d.textlength(text_line, font=f(size_value)) > 1440:
            size_value -= 2
        d.text((80, y), text_line, font=f(size_value), fill=black)
        y += 98
    y += 30
    phrase = "The quick brown fox jumps over the lazy dog"
    for size_value in (72, 48, 34, 24, 18):
        text_line = phrase
        while d.textlength(text_line, font=f(size_value)) > 1400 and " " in text_line:
            text_line = text_line.rpartition(" ")[0]
        d.text((80, y + size_value * 0.5), str(size_value), font=ImageFont.load_default(16), fill=gray)
        d.text((140, y), text_line, font=f(size_value), fill=black)
        y += int(size_value * 1.55)
    canvas.save(target)
    return target


def web_package(source: Path, target: Path) -> Path:
    with _open_item(source) as font:
        name = _name(font, source.stem)
        family = (font["name"].getBestFamilyName() or name).replace('"', "")
        weight = getattr(font.get("OS/2"), "usWeightClass", 400)
        italic_text = "italic" if font["head"].macStyle & 2 else "normal"
        font.flavor = "woff2"
        memory = io.BytesIO()
        font.save(memory)
    css = (f'@font-face {{\n  font-family: "{family}";\n  src: url("{source.stem}.woff2") format("woff2");\n'
           f"  font-weight: {weight};\n  font-style: {italic_text};\n  font-display: swap;\n}}\n")
    demo = (f'<!doctype html><html lang=en><meta charset=utf-8><title>{html.escape(name)}</title>'
            f'<link rel=stylesheet href=font.css><body style=\'font-family:"{html.escape(family)}";margin:48px\'>'
            f"<h1>{html.escape(name)}</h1><p contenteditable style=font-size:32px>Type here to try it.</p></html>")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr(f"{source.stem}.woff2", memory.getvalue())
        package.writestr("font.css", css)
        package.writestr("demo.html", demo)
    return target
