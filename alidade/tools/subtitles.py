from __future__ import annotations

import re
from pathlib import Path

from ..processes import ConversionError

Line = tuple[float, float, str]

_ASS = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,64,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,3,1,2,60,60,50,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _seconds(text: str) -> float:
    parts = text.strip().replace(",", ".").split(":")
    total = 0.0
    for part in parts:
        total = total * 60 + float(part)
    return total


def _mark(seconds: float, separator: str = ",", decimals: int = 3, hours: int = 2) -> str:
    base = 10**decimals
    units = round(seconds * base)
    s, remainder = divmod(units, base)
    return f"{s // 3600:0{hours}}:{s // 60 % 60:02}:{s % 60:02}{separator}{remainder:0{decimals}}"


def read(source: Path) -> list[Line]:
    data = source.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines: list[Line] = []
    ext = source.suffix.lower()
    if ext in (".ass", ".ssa"):
        for event in re.findall(r"^Dialogue:(.*)$", text, re.M):
            fields = event.split(",", 9)
            if len(fields) == 10:
                cleaned = re.sub(r"\{[^}]*\}", "", fields[9]).replace("\\N", "\n").replace("\\n", "\n")
                lines.append((_seconds(fields[1]), _seconds(fields[2]), cleaned.replace("\\h", " ").strip()))
    elif ext == ".lrc":
        times = []
        for text_line in text.splitlines():
            marks = re.findall(r"\[(\d+:\d+(?:[.:]\d+)?)\]", text_line)
            letter = re.sub(r"\[[^\]]*\]", "", text_line).strip()
            times += [(_seconds(m), letter) for m in marks]
        times.sort()
        for i, (start, letter) in enumerate(times):
            end = times[i + 1][0] if i + 1 < len(times) else start + 4
            if letter:
                lines.append((start, end, letter))
    else:
        pattern = r"((?:\d+:)?\d+:\d+[.,]\d+)\s*-->\s*((?:\d+:)?\d+:\d+[.,]\d+)[^\n]*\n((?:(?!\n\s*\n).)*)"
        for start, end, body in re.findall(pattern, text + "\n\n", re.S):
            lines.append((_seconds(start), _seconds(end), body.strip()))
    if not lines:
        raise ConversionError("No subtitles were found in the file.")
    return sorted(lines, key=lambda l: l[0])


def convert(source: Path, target: Path) -> Path:
    lines = read(source)
    ext = target.suffix.lower()

    def plain_words(text: str) -> str:
        return re.sub(r"<[^>]+>", "", text)

    if ext == ".srt":
        output = "\n".join(f"{n}\n{_mark(a)} --> {_mark(b)}\n{t}\n" for n, (a, b, t) in enumerate(lines, 1))
    elif ext == ".vtt":
        output = "WEBVTT\n\n" + "\n".join(f"{_mark(a, '.')} --> {_mark(b, '.')}\n{t}\n" for a, b, t in lines)
    elif ext == ".ass":
        output = _ASS + "".join(
            f"Dialogue: 0,{_mark(a, '.', 2, 1)},{_mark(b, '.', 2, 1)},Default,,0,0,0,,"
            + plain_words(t).replace("\n", "\\N") + "\n"
            for a, b, t in lines
        )
    elif ext == ".lrc":
        output = "".join(f"[{int(a // 60):02}:{a % 60:05.2f}]{plain_words(t).replace(chr(10), ' ')}\n" for a, _, t in lines)
    elif ext == ".txt":
        paragraphs, previous = [[]], None
        for a, b, t in lines:
            if previous is not None and a - previous > 2:
                paragraphs.append([])
            paragraphs[-1].append(plain_words(t).replace("\n", " "))
            previous = b
        output = "\n\n".join(" ".join(p) for p in paragraphs if p) + "\n"
    else:
        raise ConversionError(f"Can't write {target.suffix}.")
    target.write_text(output, encoding="utf-8")
    return target
