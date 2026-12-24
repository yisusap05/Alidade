from __future__ import annotations

import html
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from ..processes import SYSTEM, ConversionError, NoChanges, run_action, current_task


def extract(source: Path) -> str:
    ext = source.suffix.lower()
    if ext == ".docx":
        from docx import Document

        text = "\n".join(p.text for p in Document(str(source)).paragraphs)
    elif ext in (".pdf", ".epub", ".mobi", ".fb2", ".xps"):
        import pymupdf

        with pymupdf.open(str(source)) as document:
            if document.needs_pass:
                raise ConversionError(f"{source.name} is password-protected.")
            pages = [p.get_text("text", sort=True) for p in document]
        text = re.sub(r"(\w)-\n(\w)", r"\1\2", "\n\n".join(pages))
        text = re.sub(r"(?<![.:!?\n])\n(?=\S)", " ", text)
    else:
        from .data import _text

        text = _text(source)
        if ext in (".html", ".htm"):
            text = re.sub(r"(?is)<(script|style|head).*?</\1>", " ", text)
            text = html.unescape(re.sub(r"<[^>]+>", " ", text))
        elif ext == ".md":
            text = re.sub(r"```.*?```", " ", text, flags=re.S)
            text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)
            text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
            text = re.sub(r"(?m)^\s*(#+|[-*+]|>|\d+\.)\s+|[*_`~|]", " ", text)
    text = re.sub(r"[ \t]+", " ", re.sub(r"\n{3,}", "\n\n", text)).strip()
    if not text:
        raise ConversionError("It has no text. If it's scanned, use “Read text (OCR)”.")
    return text


_COMMON_ONES = {
    "es": "de la que el en los se del las por con una para como más pero sus este porque".split(),
    "en": "the of and to in is that for it was on are with as his they be at this have".split(),
    "fr": "le les des est dans pour que une sur pas avec plus par sont cette nous vous mais".split(),
    "pt": "de que não uma para com os no se na por mais as dos como mas foi ao ele das".split(),
    "de": "der die und das den von zu mit sich des auf für ist im dem nicht ein eine als".split(),
    "it": "di che il per una sono con non del si da come più anche della le nel gli questo".split(),
}
_LANGUAGES = {"es": "Spanish", "en": "English", "fr": "French", "pt": "Portuguese", "de": "German", "it": "italiano"}
_LCID = {"es": 0x0A, "en": 0x09, "fr": 0x0C, "pt": 0x16, "de": 0x07, "it": 0x10}


def language(text: str) -> str:
    words = re.findall(r"[^\W\d_]+", text[:20000].lower())
    points = {i: sum(words.count(p) for p in set(listing)) for i, listing in _COMMON_ONES.items()}
    return max(points, key=points.__getitem__) if any(points.values()) else "es"


def _voice(text: str):
    import win32com.client

    code = language(text)
    for category in (r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices",
                      r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices"):
        try:
            group = win32com.client.Dispatch("SAPI.SpObjectTokenCategory")
            group.SetId(category, False)
            for voice in group.EnumerateTokens():
                number = int(voice.GetAttribute("Language").split(";")[0], 16)
                if number & 0x3FF == _LCID[code]:
                    return voice
        except Exception:
            continue
    group = voice = None
    raise ConversionError(
        f"Windows has no {_LANGUAGES[code]} voice. Add one in Settings → "
        "Time & language → Speech → Add voices."
    )


def audiobook(source: Path, target: Path, velocity: int = 0) -> Path:
    import pythoncom
    import win32com.client

    text = extract(source)
    pythoncom.CoInitialize()
    try:
        voice = win32com.client.Dispatch("SAPI.SpVoice")
        voice.Voice = _voice(text)
        voice.Rate = velocity
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            wave = Path(temporary) / "voice.wav"
            file = win32com.client.Dispatch("SAPI.SpFileStream")
            file.Format.Type = 22
            file.Open(str(wave), 3)
            try:
                voice.AudioOutputStream = file
                chunks = re.findall(r"(?s).{1,1500}(?:[.!?\n]|$)|.{1,1500}", text)
                for n, chunk in enumerate(chunks, start=1):
                    current_task().verify()
                    voice.Speak(chunk, 16)
                    current_task().progress(n / len(chunks) * 0.9)
            finally:
                file.Close()
            if target.suffix.lower() == ".wav":
                target.write_bytes(wave.read_bytes())
            else:
                from .media import audio

                audio(wave, target, 96)
    finally:
        voice = file = None
        pythoncom.CoUninitialize()
    return target


_OCR = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$tasks=[System.WindowsRuntimeSystemExtensions].GetMethods()|?{$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'}
function Await($op,$kind){$t=$tasks[0].MakeGenericMethod($kind).Invoke($null,@($op));$t.Wait()|Out-Null;$t.Result}
[void][Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
[void][Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics,ContentType=WindowsRuntime]
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if($null -eq $engine){exit 3}
$output=@()
foreach($path in (Get-Content -LiteralPath $listing -Encoding UTF8)){
$f=Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
$s=Await ($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$d=Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($s)) ([Windows.Graphics.Imaging.BitmapDecoder])
$b=Await ($d.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$r=Await ($engine.RecognizeAsync($b)) ([Windows.Media.Ocr.OcrResult])
$output+=,@($r.Lines|%{,@($_.Words|%{,@($_.Text,$_.BoundingRect.X,$_.BoundingRect.Y,$_.BoundingRect.Width,$_.BoundingRect.Height)})});$s.Dispose()}
ConvertTo-Json -InputObject $output -Compress -Depth 6
"""


Word = tuple[str, float, float, float, float]


def read_pictures(paths: list[Path]) -> list[list]:
    listing = paths[0].with_name("list.txt")
    listing.write_text("\n".join(str(r) for r in paths), encoding="utf-8")
    ready_path = str(listing).replace("'", "''")
    powershell = SYSTEM / "WindowsPowerShell/v1.0/powershell.exe"
    try:
        process = run_action([str(powershell), "-NoProfile", "-NonInteractive", "-Command",
                              f"$listing='{ready_path}'\n{_OCR}"], timeout=60 + 10 * len(paths))
    except subprocess.TimeoutExpired as e:
        raise ConversionError("Text recognition took too long.") from e
    if process.returncode == 3:
        raise ConversionError("Windows has no OCR for your language. Add the language in Settings → Time & language.")
    if process.returncode != 0:
        raise ConversionError("Windows OCR couldn't read the file.")
    return json.loads(process.stdout or "[]")


def recognize(source: Path, only: set[int] | None = None) -> list[list[list[Word]]]:
    from .image import _rgb, open_item

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        folder = Path(temporary)
        paths, scales, total, read_ones = [], [], 1, [0]
        if source.suffix.lower() == ".pdf":
            import pymupdf

            with pymupdf.open(str(source)) as document:
                total = document.page_count
                read_ones = [n for n in range(total) if only is None or n in only]
                for n in read_ones:
                    current_task().verify()
                    box = document[n].rect
                    dpi = min(200, int(9000 * 72 / max(box.width, box.height, 1)))
                    scales.append(72 / dpi)
                    paths.append(folder / f"{n:04}.png")
                    document[n].get_pixmap(dpi=dpi, alpha=False).save(str(paths[-1]))
        else:
            image = _rgb(open_item(source))
            width = image.width
            if max(image.size) < 1400:
                image = image.resize((image.width * 2, image.height * 2))
            image.thumbnail((6000, 6000))
            scales.append(width / image.width)
            paths.append(folder / "0.png")
            image.save(paths[-1])
        found = read_pictures(paths)
    pages: list[list[list[Word]]] = [[] for _ in range(total)]
    for n, e, page in zip(read_ones, scales, found):
        pages[n] = [[(t, x * e, y * e, (x + w) * e, (y + h) * e) for t, x, y, w, h in text_line] for text_line in page if text_line]
    return pages


def ocr(source: Path, target: Path) -> Path:
    pages = ["\n".join(" ".join(p[0] for p in text_line) for text_line in page) for page in recognize(source)]
    text = "\n\n".join(p for p in pages if p).strip()
    if not text:
        raise ConversionError("No text was found in the image.")
    if target.suffix.lower() == ".docx":
        from docx import Document

        document = Document()
        for line in text.splitlines():
            document.add_paragraph(line)
        document.save(str(target))
    else:
        target.write_text(text + "\n", encoding="utf-8")
    return target


def _letter_for(text: str) -> tuple[str, bytes | None]:
    import pymupdf

    if all(ord(c) < 256 for c in text):
        return "helv", None
    letters = {ord(c) for c in text if not c.isspace()}
    for path in (Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Fonts/arial.ttf",):
        if path.is_file() and letters <= set(pymupdf.Font(fontfile=str(path)).valid_codepoints()):
            return "ocr", path.read_bytes()
    return "ocr", pymupdf.Font("cjk").buffer


def searchable_pdf(sources: list[Path] | Path, target: Path) -> Path:
    import pymupdf

    sources = [sources] if isinstance(sources, Path) else sources
    if sources[0].suffix.lower() != ".pdf":
        from .image import merge_into_pdf

        merge_into_pdf(sources, target)
        source = target
    else:
        source = sources[0]
    with pymupdf.open(str(source)) as document:
        if document.needs_pass:
            raise ConversionError(f"{source.name} is password-protected.")
        are_missing = {n for n, p in enumerate(document) if len(p.get_text().split()) < 3 and (p.get_images() or p.get_drawings())}
        if not are_missing:
            raise NoChanges("The text can already be searched and copied.")
        current_task().progress(0.1)
        pages = recognize(source, are_missing)
        letter, file = _letter_for("".join(p[0] for page in pages for text_line in page for p in text_line))
        font = pymupdf.Font(fontbuffer=file) if file else pymupdf.Font("helv")
        if not any(pages):
            raise ConversionError("No text was found in the pages.")
        for n, text_lines in enumerate(pages):
            if not text_lines:
                continue
            page = document[n]
            if file:
                page.insert_font(fontname=letter, fontbuffer=file)
            page.wrap_contents()
            drawing = page.new_shape()
            for text_line in text_lines:
                height = max(p[4] - p[2] for p in text_line)
                for i, (text, x0, _y0, x1, y1) in enumerate(text_line):
                    if i + 1 < len(text_line):
                        text, x1 = text + " ", max(x1, text_line[i + 1][1])
                    length = font.text_length(text, fontsize=height) or 1
                    point = pymupdf.Point(x0, y1 - height * 0.12) * page.derotation_matrix
                    stretch = pymupdf.Matrix((x1 - x0) / length, 1) if page.rotation % 180 == 0 else pymupdf.Matrix(1, (x1 - x0) / length)
                    drawing.insert_text(point, text, fontsize=height, fontname=letter, render_mode=3, rotate=page.rotation, morph=(point, stretch))
            drawing.commit()
        if file:
            document.subset_fonts()
        raw_data = document.tobytes(garbage=3, deflate=True)
    target.write_bytes(raw_data)
    return target


CODE_EXTENSIONS = {
    "py", "js", "ts", "jsx", "tsx", "java", "c", "h", "cpp", "hpp", "cs", "go", "rs", "rb", "php", "swift", "kt",
    "sh", "ps1", "bat", "sql", "css", "scss", "html", "xml", "json", "yaml", "yml", "toml", "ini", "lua", "r", "dart",
}
_KEYS = set(
    "and as assert async await break case catch class const continue def default del delete do elif else enum except "
    "export extends extern false finally fn for foreach from func function global if impl implements import in include "
    "interface is lambda let loop match mod module mut namespace new nil none not null or override package pass private "
    "protected public raise readonly return self static struct super switch template this throw throws trait true try "
    "type typeof union unless until use using var virtual void volatile when where while with yield select insert "
    "update create table values into join on group order by int float double bool char string str long".split()
)
_CHUNKS = re.compile(
    r"(?P<comment>//[^\n]*|/\*.*?\*/|<!--.*?-->|(?:(?<=\s)|(?<![^\n]))(?:\#(?![0-9a-fA-F]{3,8}\b)|--\s|REM\s)[^\n]*)"
    r"|(?P<string>\"\"\".*?\"\"\"|'''.*?'''|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`)"
    r"|(?P<number>\b(?:0x[0-9a-fA-F]+|\d+(?:\.\d+)?)\b)"
    r"|(?P<word>[^\W\d]\w*)|(?P<remainder>\s+|.)",
    re.S,
)
_COLORS = {
    "comment": "#7f8796", "string": "#9ece8a", "number": "#f0a870", "key": "#c39bf5",
    "call": "#7fb4ff", "kind": "#f2cc6b", "normal": "#e4e7ee", "sign": "#a9b2c3",
}


def _colorize(code: str) -> list[tuple[str, str]]:
    output = []
    for chunk in _CHUNKS.finditer(code):
        class_name, text = chunk.lastgroup, chunk.group()
        if class_name == "word":
            if text.lower() in _KEYS:
                class_name = "key"
            elif code[chunk.end() : chunk.end() + 1] == "(":
                class_name = "call"
            else:
                class_name = "kind" if text[0].isupper() else "normal"
        elif class_name == "remainder":
            class_name = "sign"
        output.append((class_name or "normal", text))
    return output


def _code(source: Path) -> str:
    from .data import _text

    code = _text(source).replace("\r\n", "\n").expandtabs(4).rstrip()
    if not code:
        raise ConversionError("The file is empty.")
    return code


def code_shot(source: Path, target: Path) -> Path:
    from PIL import Image, ImageDraw, ImageFilter

    from .image import _font

    code = _code(source)
    lines = code.split("\n")
    if len(lines) > 200:
        raise ConversionError("It has more than 200 lines: use HTML so it can be read.")
    font = _font("consola.ttf", 28)
    step, height = font.getlength("M"), 40
    margin = round(step * (len(str(len(lines))) + 2))
    width = min(3000, max(760, round(max(len(l) for l in lines) * step) + margin + 80))
    total_height = len(lines) * height + 120
    frame = 72
    gradient = Image.linear_gradient("L").resize((width + frame * 2, total_height + frame * 2))
    canvas = Image.composite(Image.new("RGB", gradient.size, "#31456f"), Image.new("RGB", gradient.size, "#5b7be0"), gradient)
    box = (frame, frame, frame + width, frame + total_height)
    shadow = Image.new("L", canvas.size, 0)
    ImageDraw.Draw(shadow).rounded_rectangle((box[0], box[1] + 14, box[2], box[3] + 14), 18, fill=130)
    canvas.paste((10, 14, 28), mask=shadow.filter(ImageFilter.GaussianBlur(24)))
    d = ImageDraw.Draw(canvas)
    d.rounded_rectangle(box, 18, fill="#1b1e26")
    for i, color in enumerate(("#ff5f57", "#febc2e", "#28c840")):
        d.ellipse((frame + 28 + i * 32, frame + 26, frame + 46 + i * 32, frame + 44), fill=color)
    d.text((frame + width / 2, frame + 35), source.name, font=_font("segoeui.ttf", 22), fill="#8b93a3", anchor="mm")
    x0, y = frame + 28 + margin, frame + 80
    for n in range(len(lines)):
        d.text((x0 - step * 1.5, y + n * height), str(n + 1), font=font, fill="#4b5263", anchor="ra")
    column = row = 0
    for class_name, text in _colorize(code):
        for i, part in enumerate(text.split("\n")):
            if i:
                row, column = row + 1, 0
            if part.strip():
                d.text((x0 + column * step, y + row * height), part, font=font, fill=_COLORS[class_name])
            column += len(part)
    canvas.save(target)
    return target


def html_code(source: Path, target: Path) -> Path:
    body = "".join(
        html.escape(t) if c in ("normal", "sign") else f"<i class={c[:3]}>{html.escape(t)}</i>"
        for c, t in _colorize(_code(source))
    )
    rules = "".join(f".{c[:3]}{{color:{v}}}" for c, v in _COLORS.items())
    target.write_text(
        f"<!doctype html><meta charset=utf-8><title>{html.escape(source.name)}</title><style>body{{background:#1b1e26;"
        f"color:#e4e7ee;margin:32px;font:15px/1.55 Consolas,monospace}}i{{font-style:normal}}{rules}</style><pre>{body}</pre>",
        encoding="utf-8")
    return target
