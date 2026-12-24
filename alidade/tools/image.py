from __future__ import annotations

import html
import io
import json
import math
import zipfile
from pathlib import Path

import numpy as np
import pillow_heif
from PIL import Image, ImageDraw, ImageFont, ImageOps

from ..processes import ConversionError
from ..kinds import Format, format_of

pillow_heif.register_heif_opener()
Image.MAX_IMAGE_PIXELS = 350_000_000

_PIL_FORMAT = {
    "jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "webp": "WEBP", "bmp": "BMP",
    "gif": "GIF", "tiff": "TIFF", "avif": "AVIF", "ico": "ICO", "icns": "ICNS",
    "jp2": "JPEG2000", "tga": "TGA", "pcx": "PCX", "ppm": "PPM",
    "heic": "HEIF",
}
_WITH_ALPHA = {"PNG", "WEBP", "TIFF", "AVIF", "ICO", "ICNS", "JPEG2000", "TGA", "HEIF"}
_WITH_QUALITY = {"JPEG", "WEBP", "AVIF", "HEIF"}
_WITH_ANIMATION = {"GIF", "WEBP", "PNG", "AVIF"}
_LANCZOS = Image.Resampling.LANCZOS


def open_item(path: Path, max_svg: int = 2048) -> Image.Image:
    if path.suffix.lower() == ".svg":
        import pymupdf

        from . import svg

        with svg.open_item(path) as document:
            page = document[0]
            zoom = max_svg / max(page.rect.width, page.rect.height, 1)
            map_view = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=True)
            return Image.open(io.BytesIO(map_view.tobytes("png"))).convert("RGBA")
    if format_of(path) == Format.RAW:
        return _develop(path)
    try:
        image = Image.open(path)
        image.load()
    except (OSError, SyntaxError, ValueError) as e:
        raise ConversionError(f"Couldn't read the image {path.name}.") from e
    return ImageOps.exif_transpose(image)


def _develop(path: Path) -> Image.Image:
    import rawpy

    try:
        with path.open("rb") as file, rawpy.imread(file) as raw_data:
            return Image.fromarray(raw_data.postprocess(use_camera_wb=True))
    except rawpy.LibRawError as e:
        raise ConversionError(f"Couldn't develop {path.name}: it may come from an unsupported camera.") from e


def _rgb(image: Image.Image, background: tuple[int, int, int] = (255, 255, 255)) -> Image.Image:
    if image.mode in ("I", "I;16", "F"):
        data = np.asarray(image, dtype=np.float64)
        minimum, maximum = float(data.min()), float(data.max())
        scale = 255 / (maximum - minimum) if maximum > minimum else 0
        image = Image.fromarray(((data - minimum) * scale).astype(np.uint8))
    if "A" in image.mode or "transparency" in image.info:
        rgba = image.convert("RGBA")
        base = Image.new("RGB", rgba.size, background)
        base.paste(rgba, mask=rgba.getchannel("A"))
        return base
    return image.convert("RGB")


def _prepare(image: Image.Image, fmt: str) -> Image.Image:
    if fmt in _WITH_ALPHA and ("A" in image.mode or "transparency" in image.info):
        return image.convert("RGBA")
    if fmt in ("PNG", "TIFF") and image.mode in ("1", "L", "I;16", "RGB"):
        return image
    if fmt == "GIF" and ("A" in image.mode or "transparency" in image.info):
        return image.convert("RGBA")
    return image if image.mode == "L" and fmt != "ICNS" else _rgb(image)


def _encode_it(image: Image.Image, fmt: str, quality: int, extra: dict) -> bytes:
    memory = io.BytesIO()
    options = dict(extra)
    if fmt in _WITH_QUALITY:
        options["quality"] = quality
    if fmt == "JPEG":
        options.update(optimize=True, progressive=True)
    elif fmt == "PNG":
        options["optimize"] = True
    elif fmt == "TIFF":
        options["compression"] = "tiff_lzw"
    elif fmt == "ICO":
        side = min(256, max(image.size))
        image = ImageOps.pad(image.convert("RGBA"), (side, side), color=(0, 0, 0, 0))
        options["sizes"] = [(t, t) for t in (16, 24, 32, 48, 64, 128, 256) if t <= side]
    elif fmt == "ICNS":
        image = ImageOps.pad(image.convert("RGBA"), (1024, 1024), color=(0, 0, 0, 0))
    image.save(memory, format=fmt, **options)
    return memory.getvalue()


def _is_animated(path: Path, fmt: str, max_side: int | None, quality: int) -> bytes | None:
    if fmt not in _WITH_ANIMATION or path.suffix.lower() not in (".gif", ".webp", ".png", ".avif"):
        return None
    with Image.open(path) as original:
        if getattr(original, "n_frames", 1) < 2:
            return None
        frames_list, times = [], []
        for index in range(original.n_frames):
            original.seek(index)
            frame_box = original.convert("RGBA")
            if max_side:
                frame_box.thumbnail((max_side, max_side), _LANCZOS)
            frames_list.append(frame_box)
            times.append(int(original.info.get("duration", 100)) or 100)
        options: dict = {"quality": quality} if fmt in _WITH_QUALITY else {}
        if fmt == "GIF":
            options["disposal"] = 2
        memory = io.BytesIO()
        frames_list[0].save(
            memory, format=fmt, save_all=True, append_images=frames_list[1:],
            duration=times, loop=0, **options,
        )
        return memory.getvalue()


def convert(
    source: Path,
    target: Path,
    quality: int = 90,
    max_side: int | None = None,
    max_bytes: int | None = None,
    metadata: bool = True,
) -> Path:
    fmt = _PIL_FORMAT.get(target.suffix.lower().lstrip("."))
    if fmt is None:
        raise ConversionError(f"Can't write {target.suffix}.")
    target.parent.mkdir(parents=True, exist_ok=True)
    image = open_item(source)
    if max_bytes is None:
        is_animated = _is_animated(source, fmt, max_side, quality)
        if is_animated is not None:
            target.write_bytes(is_animated)
            return target

    extra: dict = {}
    if metadata and fmt in ("JPEG", "PNG", "WEBP", "TIFF", "AVIF", "HEIF"):
        if image.info.get("icc_profile") and image.mode in ("RGB", "RGBA", "L"):
            extra["icc_profile"] = image.info["icc_profile"]
        exif = image.getexif()
        if len(exif):
            from .details import pack

            extra["exif"] = pack(exif)
    image = _prepare(image, fmt)
    if not metadata:
        clean_one = Image.new(image.mode, image.size)
        clean_one.paste(image)
        image = clean_one
    if max_side:
        image.thumbnail((max_side, max_side), _LANCZOS)
    data = _encode_it(image, fmt, quality, extra)

    if max_bytes and len(data) > max_bytes:
        data = _fit_to(image, fmt, max_bytes, extra)
    target.write_bytes(data)
    return target


def _fit_to(image: Image.Image, fmt: str, limit: int, extra: dict) -> bytes:
    current = image
    for _ in range(12):
        if fmt in _WITH_QUALITY:
            low, height, best = 40, 92, None
            while low <= height:
                middle = (low + height) // 2
                data = _encode_it(current, fmt, middle, extra)
                if len(data) <= limit:
                    best, low = data, middle + 1
                else:
                    height = middle - 1
            if best is not None:
                return best
        else:
            data = _encode_it(current, fmt, 90, extra)
            if len(data) <= limit:
                return data
        new_item = (max(1, int(current.width * 0.8)), max(1, int(current.height * 0.8)))
        current = current.resize(new_item, _LANCZOS)
    raise ConversionError("Couldn't shrink the image to that size.")


def remove_metadata(source: Path, target: Path) -> Path:
    if source.suffix.lower() == target.suffix.lower() and source.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
        from .details import write

        return write(source, target, everything=True)
    return convert(source, target, quality=95, metadata=False)


def grayscale(source: Path, target: Path) -> Path:
    image = open_item(source)
    if "A" in image.mode or "transparency" in image.info:
        alpha = image.convert("RGBA").getchannel("A")
        gray = Image.merge("LA", (_rgb(image).convert("L"), alpha)).convert("RGBA")
    else:
        gray = _rgb(image).convert("L")
    fmt = _PIL_FORMAT[target.suffix.lower().lstrip(".")]
    target.write_bytes(_encode_it(_prepare(gray, fmt), fmt, 92, {}))
    return target


def merge_into_pdf(sources: list[Path], target: Path) -> Path:
    import pymupdf

    with pymupdf.open() as document:
        for path in sources:
            image = _rgb(open_item(path))
            width, height = image.width * 72 / 150, image.height * 72 / 150
            page = document.new_page(width=width, height=height)
            page.insert_image(page.rect, stream=_encode_it(image, "JPEG", 92, {}))
        document.save(str(target), garbage=3, deflate=True)
    return target


def animated_gif(sources: list[Path], target: Path, seconds: float = 0.6) -> Path:
    if len(sources) < 2:
        raise ConversionError("A GIF needs at least 2 images.")
    first_one = open_item(sources[0])
    first_one.thumbnail((900, 900), _LANCZOS)
    frames_list = [
        ImageOps.pad(_rgb(open_item(r)), first_one.size, _LANCZOS, color=(0, 0, 0)) for r in sources
    ]
    frames_list[0].save(
        target, save_all=True, append_images=frames_list[1:],
        duration=int(seconds * 1000), loop=0,
    )
    return target


def collage(sources: list[Path], target: Path, width: int = 2400, margin: int = 18) -> Path:
    if len(sources) < 2:
        raise ConversionError("A collage needs at least 2 images.")
    photos = [_rgb(open_item(r)) for r in sources]
    for photo in photos:
        photo.thumbnail((1800, 1800), _LANCZOS)
    ratios = [f.width / f.height for f in photos]
    rows = max(1, round(math.sqrt(sum(ratios) / 1.4)))
    goal = sum(ratios) / rows
    groups: list[list[int]] = [[]]
    accumulated = 0.0
    for index, ratio in enumerate(ratios):
        if groups[-1] and accumulated + ratio / 2 > goal and len(groups) < rows:
            groups.append([])
            accumulated = 0.0
        groups[-1].append(index)
        accumulated += ratio
    pieces, y = [], margin
    for group in groups:
        util = width - margin * (len(group) + 1)
        height = min(round(util / sum(ratios[i] for i in group)), 1400)
        x = margin
        if height == 1400:
            x = (width - round(sum(ratios[i] for i in group) * height)) // 2
        for i in group:
            w = max(1, round(ratios[i] * height))
            pieces.append((photos[i].resize((w, max(1, height)), _LANCZOS), (x, y)))
            x += w + margin
        y += height + margin
    canvas = Image.new("RGB", (width, y), (250, 250, 250))
    for piece, position in pieces:
        canvas.paste(piece, position)
    _save_simple(canvas, target)
    return target


def contact_sheet(sources: list[Path], target: Path, columns: int = 5) -> Path:
    columns = min(columns, len(sources))
    side, footer, margin = 320, 44, 20
    rows = math.ceil(len(sources) / columns)
    canvas = Image.new(
        "RGB",
        (columns * (side + margin) + margin, rows * (side + footer + margin) + margin),
        (24, 26, 30),
    )
    drawing = ImageDraw.Draw(canvas)
    font = _font("segoeui.ttf", 17)
    for index, path in enumerate(sources):
        x = margin + (index % columns) * (side + margin)
        y = margin + (index // columns) * (side + footer + margin)
        photo = _rgb(open_item(path), (24, 26, 30))
        photo.thumbnail((side, side), _LANCZOS)
        canvas.paste(photo, (x + (side - photo.width) // 2, y + (side - photo.height) // 2))
        name = f"{index + 1}. {path.name}"
        while drawing.textlength(name, font=font) > side and len(name) > 8:
            name = name[:-2].rstrip("…") + "…"
        drawing.text((x + side / 2, y + side + 12), name, font=font, fill=(205, 210, 220), anchor="ma")
    _save_simple(canvas, target)
    return target


def favicon_package(source: Path, target: Path) -> Path:
    image = open_item(source).convert("RGBA")
    square_one = ImageOps.pad(image, (max(image.size),) * 2, color=(0, 0, 0, 0))

    def png(side: int, background: bool = False) -> bytes:
        icon = square_one.resize((side, side), _LANCZOS)
        return _encode_it(_rgb(icon) if background else icon, "PNG", 90, {})

    manifest = {
        "name": source.stem,
        "icons": [
            {"src": f"/android-chrome-{t}x{t}.png", "sizes": f"{t}x{t}", "type": "image/png"}
            for t in (192, 512)
        ],
        "display": "standalone",
    }
    links = (
        '<link rel="icon" href="/favicon.ico" sizes="48x48">\n'
        '<link rel="icon" type="image/png" sizes="32x32" href="/favicon-32x32.png">\n'
        '<link rel="icon" type="image/png" sizes="16x16" href="/favicon-16x16.png">\n'
        '<link rel="apple-touch-icon" href="/apple-touch-icon.png">\n'
        '<link rel="manifest" href="/site.webmanifest">\n'
    )
    ico = io.BytesIO()
    square_one.resize((48, 48), _LANCZOS).save(ico, "ICO", sizes=[(16, 16), (32, 32), (48, 48)])
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("favicon.ico", ico.getvalue())
        package.writestr("favicon-16x16.png", png(16))
        package.writestr("favicon-32x32.png", png(32))
        package.writestr("apple-touch-icon.png", png(180, background=True))
        package.writestr("android-chrome-192x192.png", png(192))
        package.writestr("android-chrome-512x512.png", png(512))
        package.writestr("site.webmanifest", json.dumps(manifest, ensure_ascii=False, indent=2))
        package.writestr("paste-this-in-head.html", links)
    return target


def sticker(source: Path, target: Path) -> Path:
    image = open_item(source).convert("RGBA")
    box = image.getchannel("A").getbbox()
    if box:
        image = image.crop(box)
    canvas = ImageOps.pad(image, (496, 496), _LANCZOS, color=(0, 0, 0, 0))
    canvas = ImageOps.expand(canvas, 8, fill=(0, 0, 0, 0))
    for quality in range(90, 4, -10):
        data = _encode_it(canvas, "WEBP", quality, {})
        if len(data) <= 100_000:
            target.write_bytes(data)
            return target
    raise ConversionError("The image has too much detail for a 100 KB sticker.")


_RAMP = " .'`^\",:;Il!i><~+_-?][}{1)(|/tfjrxnuvczXYUJCLQ0OZmwqpdbkhao*#MW&8%B@$"


def ascii_text(source: Path, target: Path, columns: int = 140) -> Path:
    image = ImageOps.autocontrast(_rgb(open_item(source)).convert("L"))
    rows = max(1, round(columns * image.height / image.width * 0.5))
    data = np.asarray(image.resize((columns, rows), _LANCZOS))
    indexes = ((255 - data.astype(int)) * (len(_RAMP) - 1) // 255)
    target.write_text(
        "\n".join("".join(_RAMP[i] for i in row).rstrip() for row in indexes) + "\n",
        encoding="utf-8",
    )
    return target


def ascii_html(source: Path, target: Path, columns: int = 180) -> Path:
    image = _rgb(open_item(source))
    rows = max(1, round(columns * image.height / image.width * 0.5))
    small_image = image.resize((columns, rows), _LANCZOS)
    colors = np.asarray(small_image) // 8 * 8
    grays = np.asarray(ImageOps.autocontrast(small_image.convert("L"))).astype(int)
    indexes = grays * (len(_RAMP) - 1) // 255
    lines = []
    for row in range(rows):
        chunks, previous, text = [], None, ""
        for column in range(columns):
            color = "#%02x%02x%02x" % tuple(int(c) for c in colors[row, column])
            if color != previous and text:
                chunks.append(f'<b style="color:{previous}">{html.escape(text)}</b>')
                text = ""
            previous = color
            text += _RAMP[indexes[row, column]]
        chunks.append(f'<b style="color:{previous}">{html.escape(text)}</b>')
        lines.append("".join(chunks))
    target.write_text(
        "<!doctype html><meta charset=utf-8>"
        f"<title>{html.escape(source.stem)}</title>"
        "<style>body{background:#0b0c0e;margin:24px}pre{font:8px/8px Consolas,monospace}"
        "b{font-weight:700}</style><pre>" + "\n".join(lines) + "</pre>",
        encoding="utf-8",
    )
    return target


def _main_colors(image: Image.Image, how_many_files: int) -> list[tuple[tuple[int, int, int], float]]:
    import cv2

    sample = _rgb(image)
    sample.thumbnail((220, 220))
    pixels = np.asarray(sample).reshape(-1, 3).astype(np.float32)
    if len(pixels) == 1:
        return [(tuple(int(c) for c in pixels[0]), 1.0)]
    how_many_files = min(how_many_files, len(np.unique(pixels, axis=0)))
    criterion = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 40, 0.5)
    cv2.setRNGSeed(7)
    _, labels, centers = cv2.kmeans(pixels, how_many_files, None, criterion, 4, cv2.KMEANS_PP_CENTERS)
    weights = np.bincount(labels.ravel(), minlength=how_many_files) / len(pixels)
    order = np.argsort(-weights)
    return [(tuple(int(round(float(c))) for c in centers[i]), float(weights[i])) for i in order]


def palette(source: Path, target: Path, how_many_files: int = 6) -> Path:
    image = open_item(source)
    colors = _main_colors(image, how_many_files)
    photo = ImageOps.contain(_rgb(image), (1200, 900), _LANCZOS)
    width = max(photo.width, 900)
    canvas = Image.new("RGB", (width, photo.height + 230), (255, 255, 255))
    canvas.paste(photo, ((width - photo.width) // 2, 0))
    drawing = ImageDraw.Draw(canvas)
    font, smallest = _font("segoeuib.ttf", 22), _font("segoeui.ttf", 17)
    step = width / len(colors)
    for i, (color, weight) in enumerate(colors):
        x = step * i
        drawing.rectangle((x, photo.height, x + step, photo.height + 150), fill=color)
        center = x + step / 2
        drawing.text((center, photo.height + 164), "#%02X%02X%02X" % color, font=font, fill=(20, 22, 26), anchor="ma")
        drawing.text((center, photo.height + 194), f"{weight:.0%}", font=smallest, fill=(110, 116, 126), anchor="ma")
    _save_simple(canvas, target)
    return target


def excel_pixelart(source: Path, target: Path, columns: int = 110) -> Path:
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import PatternFill
    from openpyxl.utils import get_column_letter

    image = _rgb(open_item(source))
    image.thumbnail((columns, columns), _LANCZOS)
    image = image.quantize(200).convert("RGB")
    book = Workbook(write_only=True)
    sheet = book.create_sheet("Pixel art")
    sheet.sheet_view.showGridLines = False
    sheet.sheet_view.zoomScale = 60
    sheet.sheet_format.defaultRowHeight = 12
    sheet.sheet_format.customHeight = True
    for c in range(1, image.width + 1):
        sheet.column_dimensions[get_column_letter(c)].width = 2
    fills: dict[str, PatternFill] = {}
    data = np.asarray(image)
    for row in data:
        cells = []
        for r, g, b in row:
            color = f"{r:02X}{g:02X}{b:02X}"
            cell = WriteOnlyCell(sheet)
            cell.fill = fills.setdefault(color, PatternFill("solid", fgColor=color))
            cells.append(cell)
        sheet.append(cells)
    book.save(str(target))
    return target


_COLOR_BLINDNESS = {
    "Protanopia (no red)": [[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216], [-0.003882, -0.048116, 1.051998]],
    "Deuteranopia (no green)": [[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413], [-0.011820, 0.042940, 0.968881]],
    "Tritanopia (no blue)": [[1.255528, -0.076749, -0.178779], [-0.078411, 0.930809, 0.147602], [0.004733, 0.691367, 0.303900]],
}


def color_blindness(source: Path, target: Path) -> Path:
    image = _rgb(open_item(source))
    image.thumbnail((1000, 1000), _LANCZOS)
    srgb = np.asarray(image).astype(np.float64) / 255
    linear = np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)
    previews = [("Original", image)]
    for name, matrix in _COLOR_BLINDNESS.items():
        simulated = np.clip(linear @ np.array(matrix).T, 0, 1)
        inverse = np.where(simulated <= 0.0031308, simulated * 12.92, 1.055 * simulated ** (1 / 2.4) - 0.055)
        previews.append((name, Image.fromarray((inverse * 255).round().astype(np.uint8))))
    w, h, footer = image.width, image.height, 46
    canvas = Image.new("RGB", (w * 2 + 12, (h + footer) * 2), (255, 255, 255))
    drawing, font = ImageDraw.Draw(canvas), _font("segoeui.ttf", 22)
    for i, (name, view_item) in enumerate(previews):
        x, y = (i % 2) * (w + 12), (i // 2) * (h + footer)
        canvas.paste(view_item, (x, y))
        drawing.text((x + w / 2, y + h + 8), name, font=font, fill=(30, 33, 38), anchor="ma")
    _save_simple(canvas, target)
    return target


def vectorize(source: Path, target: Path, colors: int = 10) -> Path:
    import cv2

    image = open_item(source).convert("RGBA")
    image.thumbnail((1000, 1000), _LANCZOS)
    alpha = np.asarray(image.getchannel("A")) > 127
    if not alpha.any():
        raise ConversionError("The image is completely transparent.")
    rgb = np.asarray(_rgb(image))
    soft = cv2.medianBlur(cv2.bilateralFilter(rgb, 7, 40, 40), 3)
    centers = np.array([c for c, _ in _main_colors(Image.fromarray(soft), colors)])
    distances = ((soft[:, :, None, :].astype(np.int32) - centers[None, None]) ** 2).sum(axis=3)
    labels = distances.argmin(axis=2)
    height, width = labels.shape
    strokes = []
    for index, color in enumerate(centers):
        mask_image = ((labels == index) & alpha).astype(np.uint8)
        if not mask_image.any():
            continue
        mask_image = cv2.dilate(mask_image, np.ones((2, 2), np.uint8))
        outlines, _ = cv2.findContours(mask_image, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
        parts = []
        for outline in outlines:
            if cv2.contourArea(outline) < 6:
                continue
            points = cv2.approxPolyDP(outline, 0.8, True).reshape(-1, 2)
            if len(points) >= 3:
                parts.append("M" + "L".join(f"{x} {y}" for x, y in points) + "Z")
        if parts:
            fill_brush = "#%02x%02x%02x" % tuple(int(c) for c in color)
            strokes.append(f'<path fill="{fill_brush}" fill-rule="evenodd" d="{"".join(parts)}"/>')
    target.write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}">' + "".join(strokes) + "</svg>",
        encoding="utf-8",
    )
    return target


def read_qr(source: Path) -> list[str]:
    import cv2

    matrix = cv2.cvtColor(np.asarray(_rgb(open_item(source))), cv2.COLOR_RGB2BGR)
    reader = cv2.QRCodeDetector()
    for scale in (1, 0.5, 1.5):
        view_item = matrix if scale == 1 else cv2.resize(matrix, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
        correct, texts, _, _ = reader.detectAndDecodeMulti(view_item)
        if correct and (read_items := [t for t in texts if t]):
            return read_items
        try:
            if one_item := reader.detectAndDecode(view_item)[0]:
                return [one_item]
        except (cv2.error, UnicodeDecodeError):
            pass
    return []


def qr_to_text(source: Path, target: Path) -> Path:
    texts = read_qr(source)
    if not texts:
        raise ConversionError("No QR code was found in the image.")
    target.write_text("\n".join(texts) + "\n", encoding="utf-8")
    return target


def text_to_qr(source: Path, target: Path) -> Path:
    text = source.read_text(encoding="utf-8-sig", errors="replace").strip()
    if source.suffix.lower() == ".url":
        text = next((l[4:].strip() for l in text.splitlines() if l.upper().startswith("URL=")), "")
    if not text:
        raise ConversionError("The file is empty.")
    if len(text.encode("utf-8")) > 1200:
        raise ConversionError("Too much text for a readable QR code (1200 bytes at most).")
    qr_code(text, 1000).save(target)
    return target


def qr_code(text: str, side: int) -> Image.Image:
    import cv2

    params = cv2.QRCodeEncoder.Params()
    params.mode = cv2.QRCodeEncoder_MODE_BYTE
    params.correction_level = cv2.QRCodeEncoder_CORRECT_LEVEL_M
    code = Image.fromarray(cv2.QRCodeEncoder.create(params).encode(text)).convert("L")
    code = ImageOps.expand(code, 3, fill=255)
    scale = max(4, side // code.width)
    return code.resize((code.width * scale,) * 2, Image.Resampling.NEAREST)


def _font(name: str, size_value: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        return ImageFont.truetype(name, size_value)
    except OSError:
        return ImageFont.load_default(size_value)


def _save_simple(image: Image.Image, target: Path) -> None:
    fmt = _PIL_FORMAT[target.suffix.lower().lstrip(".")]
    target.write_bytes(_encode_it(_prepare(image, fmt), fmt, 92, {}))
