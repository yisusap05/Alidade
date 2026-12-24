from __future__ import annotations

import os
import re
import struct
import subprocess
import tempfile
from pathlib import Path

from ..processes import SYSTEM, ConversionError, run_action, current_task

Box = tuple[float, float, float, float]
NAMES = {"email": "Emails", "phone_number": "Phone numbers", "document": "ID numbers (Spain and Dominican Republic)", "card": "Bank cards",
           "account": "Accounts (IBAN)", "face": "Faces"}
COVERED = " (redacted)"
MIN_PASSWORD = 8
_DNI_LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"


def _luhn(text: str) -> bool:
    digits = [int(c) for c in re.sub(r"\D", "", text)]
    if not 13 <= len(digits) <= 19:
        return False
    return sum(sum(divmod(c * 2, 10)) if n % 2 else c for n, c in enumerate(reversed(digits))) % 10 == 0


def _iban(text: str) -> bool:
    cleaned = re.sub(r"[\s-]", "", text).upper()
    if not 15 <= len(cleaned) <= 34:
        return False
    return int("".join(str(int(c, 36)) for c in cleaned[4:] + cleaned[:4])) % 97 == 1


def _dni(text: str) -> bool:
    cleaned = re.sub(r"[\s.-]", "", text).upper()
    number = cleaned[:-1].translate(str.maketrans("XYZ", "012"))
    return number.isdigit() and len(number) == 8 and _DNI_LETTERS[int(number) % 23] == cleaned[-1]


_PATTERNS = (
    ("email", re.compile(r"[\w.+-]+ ?@ ?[\w-]+(?:\.[\w-]+)+"), None),
    ("account", re.compile(r"\b[A-Z]{2}\d{2}(?:[ -]?[A-Z0-9]{2,4}){3,8}\b"), _iban),
    ("card", re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)"), _luhn),
    ("document", re.compile(r"(?<!\w)(?:\d{2}[. ]?\d{3}[. ]?\d{3}|[XYZxyz][ -]?\d{7})[ -]?[A-Za-z](?!\w)"), _dni),
    ("document", re.compile(r"(?<!\d)\d{3}-\d{7}-\d(?!\d)|(?<!\d)\d-\d{2}-\d{5}-\d(?!\d)"), None),
    ("phone_number", re.compile(r"(?<![\w.,/-])(?:(?:\+|00)\d{1,3}[ .-]?)?(?:\(\d{2,4}\)[ .-]?)?\d{2,4}(?:[ .-]?\d{2,4}){2,3}(?![\w/]|[.,-]\d)"),
     lambda t: 9 <= len(re.sub(r"\D", "", t)) <= 14 and not re.fullmatch(r"\d{1,2}[-./]\d{1,2}[-./]\d{4}", t.strip())),
)


def words_of(path: Path) -> list[list[list[tuple[str, float, float, float, float]]]]:
    from .text import recognize

    if path.suffix.lower() != ".pdf":
        return recognize(path)
    from .pdf import _open_pdf

    pages = []
    with _open_pdf(path) as document:
        for page in document:
            text_lines: dict[tuple, list] = {}
            for x0, y0, x1, y1, word, block, line, _n in page.get_text("words"):
                box = _rotated(page, (x0, y0, x1, y1))
                text_lines.setdefault((block, line), []).append((word, *box))
            pages.append(list(text_lines.values()))
    if not any(pages):
        return recognize(path)
    return pages


def _rotated(page, box: Box) -> Box:
    import pymupdf

    return tuple(pymupdf.Rect(box) * page.rotation_matrix)


def _join_all(words: list) -> Box:
    return min(p[1] for p in words), min(p[2] for p in words), max(p[3] for p in words), max(p[4] for p in words)


def _on_line_of(text_line: list, start: int, end: int) -> Box:
    touched_ones, pos = [], 0
    for word in text_line:
        if pos < end and pos + len(word[0]) > start:
            touched_ones.append(word)
        pos += len(word[0]) + 1
    return _join_all(touched_ones)


def search(pages: list, kinds: set[str]) -> list[tuple[str, int, Box]]:
    located_files = []
    for n, page in enumerate(pages):
        for text_line in page:
            text = " ".join(p[0] for p in text_line)
            for kind, pattern, valid in _PATTERNS:
                for m in pattern.finditer(text):
                    if valid and not valid(m[0]):
                        continue
                    if kind in kinds:
                        located_files.append((kind, n, _on_line_of(text_line, m.start(), m.end())))
                    text = text[: m.start()] + "\0" * len(m[0]) + text[m.end() :]
    return located_files


def find_text(pages: list, what: str) -> list[tuple[int, Box]]:
    what = " ".join(what.lower().split())
    if not what:
        return []
    located_files = []
    for n, page in enumerate(pages):
        for text_line in page:
            text = " ".join(p[0] for p in text_line).lower()
            start_at = text.find(what)
            while start_at >= 0:
                located_files.append((n, _on_line_of(text_line, start_at, start_at + len(what))))
                start_at = text.find(what, start_at + len(what))
    return located_files


_FACES = r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$tasks=[System.WindowsRuntimeSystemExtensions].GetMethods()|?{$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'}
function Await($op,$kind){$t=$tasks[0].MakeGenericMethod($kind).Invoke($null,@($op));$t.Wait()|Out-Null;$t.Result}
[void][Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
[void][Windows.Media.FaceAnalysis.FaceDetector,Windows.Media.FaceAnalysis,ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics,ContentType=WindowsRuntime]
if(-not [Windows.Media.FaceAnalysis.FaceDetector]::IsSupported){exit 3}
$engine=Await ([Windows.Media.FaceAnalysis.FaceDetector]::CreateAsync()) ([Windows.Media.FaceAnalysis.FaceDetector])
$f=Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
$s=Await ($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$d=Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($s)) ([Windows.Graphics.Imaging.BitmapDecoder])
$b=Await ($d.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$g=[Windows.Graphics.Imaging.SoftwareBitmap]::Convert($b,[Windows.Graphics.Imaging.BitmapPixelFormat]::Gray8)
$listing=[System.Collections.Generic.IList[Windows.Media.FaceAnalysis.DetectedFace]]
$r=Await ($engine.DetectFacesAsync($g)) $listing
foreach($c in $r){"$($c.FaceBox.X) $($c.FaceBox.Y) $($c.FaceBox.Width) $($c.FaceBox.Height)"}
"""


def faces(image) -> list[Box]:
    width = image.width
    small_one = image.convert("RGB")
    small_one.thumbnail((1600, 1600))
    scale = width / small_one.width
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        path = Path(temporary) / "photo.png"
        small_one.save(path)
        powershell = SYSTEM / "WindowsPowerShell/v1.0/powershell.exe"
        safe = str(path).replace("'", "''")
        try:
            process = run_action([str(powershell), "-NoProfile", "-NonInteractive", "-Command", f"$path='{safe}'\n{_FACES}"], timeout=60)
        except subprocess.TimeoutExpired as e:
            raise ConversionError("The face search took too long.") from e
    if process.returncode != 0:
        raise ConversionError("This Windows can't look for faces: cover them by hand.")
    output = []
    for line in process.stdout.splitlines():
        parts = line.split()
        if len(parts) == 4:
            x, y, w, h = (float(p) * scale for p in parts)
            output.append((max(0, x - w * 0.15), max(0, y - h * 0.3), min(width, x + w * 1.15), min(image.height, y + h * 1.2)))
    return output


def redact_image(source: Path, target: Path, areas: list[Box], mode_name: str = "black", key: str = "") -> Path:
    from PIL import Image, ImageDraw, ImageFilter

    from .image import _PIL_FORMAT, _encode_it, _prepare, open_item

    if not areas:
        raise ConversionError("You haven't marked anything to redact.")
    original = open_item(source)
    image = original.convert("RGBA" if "A" in original.mode or "transparency" in original.info else "RGB")
    for x0, y0, x1, y1 in areas:
        box = (max(0, int(x0)), max(0, int(y0)), min(image.width, round(x1 + 0.5)), min(image.height, round(y1 + 0.5)))
        width, height = box[2] - box[0], box[3] - box[1]
        if width < 1 or height < 1:
            continue
        if mode_name == "black":
            ImageDraw.Draw(image).rectangle((box[0], box[1], box[2] - 1, box[3] - 1), fill=(0, 0, 0))
            continue
        side = max(width, height) / 6
        blocks = image.crop(box).resize((max(1, round(width / side)), max(1, round(height / side))), Image.Resampling.BOX)
        if mode_name == "pixel":
            patch_obj = blocks.resize((width, height), Image.Resampling.NEAREST)
        else:
            patch_obj = blocks.resize((width, height), Image.Resampling.BICUBIC).filter(ImageFilter.GaussianBlur(side / 2))
        image.paste(patch_obj, box[:2])
    fmt = _PIL_FORMAT[target.suffix.lower().lstrip(".")]
    clean_one = Image.new(image.mode, image.size)
    clean_one.paste(image)
    data = _encode_it(_prepare(clean_one, fmt), fmt, 93, {})
    if key:
        closing = _encrypt(source, key)
        closing += _mark(source, len(closing))
        if fmt in ("AVIF", "HEIF"):
            closing = struct.pack(">I4s", len(closing) + 8, b"free") + closing
        data += closing
    target.write_bytes(data)
    return target


def redact_pdf(source: Path, target: Path, areas: dict[int, list[Box]], mode_name: str = "black", key: str = "") -> Path:
    import pymupdf

    from .pdf import _open_pdf

    if not any(areas.values()):
        raise ConversionError("You haven't marked anything to redact.")
    color = (1, 1, 1) if mode_name == "white" else (0, 0, 0)
    with _open_pdf(source) as document:
        for done, (n, boxes) in enumerate(areas.items()):
            current_task().verify()
            page = document[n]
            for box in boxes:
                page.add_redact_annot(pymupdf.Rect(box) * page.derotation_matrix, fill=color)
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS, graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
                                    text=pymupdf.PDF_REDACT_TEXT_REMOVE)
            current_task().progress((done + 1) / len(areas) * 0.8)
        document.scrub(redactions=False, clean_pages=False, remove_links=False, reset_fields=False, reset_responses=False, hidden_text=False)
        document.set_toc([])
        if key:
            closing = _encrypt(source, key)
            document.embfile_add(_ATTACHMENT, closing, filename="encrypted-original.pdf", desc="Encrypted original: open it with Unredact, in Alidade")
        document.save(str(target), garbage=4, deflate=True)
    if key:
        with target.open("ab") as file:
            file.write(_mark(source, len(closing)))
    return target


_ATTACHMENT = "alidade-original"
_MARK = re.compile(rb"\n%ALIDADE-SEAL ([a-z0-9]{2,8}) +(\d{12})\n\Z")


def _mark(source: Path, size_value: int) -> bytes:
    return f"\n%ALIDADE-SEAL {source.suffix.lower().lstrip('.'):<8} {size_value:012d}\n".encode("ascii")


def seal(path: Path) -> tuple[str, int, int] | None:
    from ..kinds import IMAGE_FORMATS, Format, format_of

    try:
        with path.open("rb") as file:
            total = file.seek(0, os.SEEK_END)
            file.seek(max(0, total - 64))
            m = _MARK.search(file.read())
    except OSError:
        return None
    if m is None:
        return None
    ext, size_value = m[1].decode(), int(m[2])
    fmt = format_of(ext)
    if fmt not in (*IMAGE_FORMATS, Format.PDF, Format.RAW) or size_value > total:
        return None
    return ext, total - len(m[0]) - size_value, size_value


def _encrypt(source: Path, key: str) -> bytes:
    import pymupdf

    with pymupdf.open() as on_accent:
        on_accent.new_page()
        on_accent.embfile_add("original", source.read_bytes())
        return on_accent.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw=key, user_pw=key)


def original(path: Path, key: str) -> bytes:
    import pymupdf

    data = seal(path)
    if data is None:
        raise ConversionError("It was redacted without a password: what was removed can't be recovered.")
    _ext, start, size_value = data
    try:
        if path.suffix.lower() == ".pdf":
            with pymupdf.open(str(path)) as document:
                encrypted = document.embfile_get(_ATTACHMENT)
        else:
            with path.open("rb") as file:
                file.seek(start)
                encrypted = file.read(size_value)
        with pymupdf.open(stream=encrypted, filetype="pdf") as on_accent:
            if not on_accent.authenticate(key):
                raise ConversionError("That isn't the password.")
            return on_accent.embfile_get("original")
    except (RuntimeError, ValueError) as e:
        raise ConversionError("The original stored inside is damaged or someone removed it.") from e


def uncover(source: Path, target: Path, key: str) -> Path:
    data = original(source, key)
    final = target.with_name(source.stem.removesuffix(COVERED) + f" (unredacted).{seal(source)[0]}")
    final.write_bytes(data)
    return final
