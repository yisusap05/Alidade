from __future__ import annotations

import os
import re
import subprocess
import tempfile
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

from ..models import UPSCALE, BACKGROUND, WHISPER
from ..processes import ConversionError, run_action, current_task

MAX_UPSCALED = 80_000_000
_LOCK = threading.Lock()
_TURN_LOCK = threading.Lock()
_IDLE = 15
_release_it: threading.Timer | None = None


@lru_cache(maxsize=2)
def _network(path: Path):
    import cv2

    try:
        return cv2.dnn.readNetFromONNX(np.fromfile(path, np.uint8))
    except OSError as e:
        raise ConversionError("The AI model is missing. Get it from Engines.") from e
    except cv2.error as e:
        raise ConversionError("The AI model is damaged: uninstall it and download it again from Engines.") from e


def _empty_out() -> None:
    with _LOCK:
        _network.cache_clear()


def _pass_on(path: Path, entry: np.ndarray) -> np.ndarray:
    global _release_it
    with _LOCK:
        if _release_it is not None:
            _release_it.cancel()
        try:
            network = _network(path)
            network.setInput(entry)
            return network.forward().copy()
        finally:
            _release_it = threading.Timer(_IDLE, _empty_out)
            _release_it.daemon = True
            _release_it.start()


def _guided(guide: np.ndarray, mask_image: np.ndarray, radius: int, eps: float = 1e-4) -> np.ndarray:
    import cv2

    def media(x: np.ndarray) -> np.ndarray:
        return cv2.boxFilter(x, -1, (2 * radius + 1, 2 * radius + 1))

    mg, mm = media(guide), media(mask_image)
    a = (media(guide * mask_image) - mg * mm) / (media(guide * guide) - mg * mg + eps)
    return media(a) * guide + media(mm - a * mg)


def _without_halo(rgb: np.ndarray, alpha: np.ndarray, radius: int) -> np.ndarray:
    import cv2

    a = alpha[..., None]
    size_px = (2 * radius + 1, 2 * radius + 1)
    weight = cv2.blur(alpha, size_px)[..., None]
    subject = cv2.blur(rgb * a, size_px) / (weight + 1e-4)
    background = cv2.blur(rgb * (1 - a), size_px) / (1 - weight + 1e-4)
    cleaned = np.clip(subject + a * (rgb - a * subject - (1 - a) * background), 0, 1)
    border = ((alpha > 0.02) & (alpha < 0.98))[..., None]
    return np.where(border, cleaned, rgb)


def _mask_image(rgb: np.ndarray) -> np.ndarray:
    import cv2

    small_one = cv2.resize(rgb, (1024, 1024), interpolation=cv2.INTER_AREA).astype(np.float32) / 255 - 0.5
    output = _pass_on(BACKGROUND, small_one.transpose(2, 0, 1)[None]).reshape(1024, 1024)
    minimum, maximum = float(output.min()), float(output.max())
    if maximum - minimum < 0.05 or maximum < 0.3:
        raise ConversionError("Nothing stands out in the foreground.")
    return ((output - minimum) / (maximum - minimum)).astype(np.float32)


def _trim(rgb: np.ndarray, mask_image: np.ndarray) -> np.ndarray:
    import cv2

    height, width = rgb.shape[:2]
    side = max(height, width)
    thin, halo = max(2, round(side / 500)), max(2, round(side / 400))
    margin, step = 2 * thin + halo + 2, 512
    large = cv2.resize((mask_image * 65535).astype(np.uint16), (width, height), interpolation=cv2.INTER_LINEAR)
    output = np.empty((height, width, 4), np.uint8)
    for y in range(0, height, step):
        current_task().verify()
        a, b = max(0, y - margin), min(height, y + step + margin)
        chunk = rgb[a:b].astype(np.float32) / 255
        bold_text = large[a:b].astype(np.float32) / 65535
        alpha = np.clip(_guided(cv2.cvtColor(chunk, cv2.COLOR_RGB2GRAY), bold_text, thin), 0, 1)
        alpha = np.where(bold_text > 0.97, 1, np.where(bold_text < 0.03, 0, alpha))
        alpha = np.clip((alpha - 0.05) / 0.9, 0, 1).astype(np.float32)
        done = np.dstack([_without_halo(chunk, alpha, halo), alpha])
        end = min(height, y + step)
        output[y:end] = (done[y - a : end - a] * 255 + 0.5).astype(np.uint8)
    return output


def _blurred_background(rgb: np.ndarray, alpha: np.ndarray) -> Image.Image:
    import cv2

    height, width = rgb.shape[:2]
    scale = min(1.0, 1000 / max(height, width))
    size_px = (max(1, round(width * scale)), max(1, round(height * scale)))
    small_one = cv2.resize(rgb, size_px, interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    a = cv2.resize(alpha, size_px, interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    radius = max(3, max(size_px) / 60)
    weight = cv2.GaussianBlur(1 - a, (0, 0), radius)[..., None]
    behind = cv2.GaussianBlur(small_one * (1 - a[..., None]), (0, 0), radius) / (weight + 1e-3)
    is_full = cv2.GaussianBlur(np.where(weight > 0.02, behind, small_one), (0, 0), radius / 2)
    return Image.fromarray(cv2.resize((np.clip(is_full, 0, 1) * 255 + 0.5).astype(np.uint8), (width, height), interpolation=cv2.INTER_LINEAR))


def remove_background(source: Path, target: Path, background: str = "") -> Path:
    from .image import _PIL_FORMAT, _encode_it, _prepare, _rgb, open_item

    task = current_task()
    with _TURN_LOCK:
        task.verify()
        image = open_item(source)
        preview = image.convert("RGBA").getchannel("A") if "A" in image.mode or "transparency" in image.info else None
        rgb = np.asarray(_rgb(image))
        del image
        task.progress(0.1)
        mask_image = _mask_image(rgb)
        task.progress(0.75)
        rgba = _trim(rgb, mask_image)
        if preview is not None:
            rgba[..., 3] = np.minimum(rgba[..., 3], np.asarray(preview))
        output = Image.fromarray(rgba)
        if background:
            base = _blurred_background(rgb, rgba[..., 3]) if background == "blur_background" else Image.new("RGB", output.size, background)
            base.paste(output, mask=output.getchannel("A"))
            output = base
        fmt = _PIL_FORMAT[target.suffix.lower().lstrip(".")]
        target.write_bytes(_encode_it(_prepare(output, fmt), fmt, 93, {}))
    return target


_SIDE, _MARGIN = 192, 12


def upscale_rgb(rgb: np.ndarray) -> np.ndarray:
    task = current_task()
    height, width = rgb.shape[:2]
    step = _SIDE - 2 * _MARGIN
    with_border = np.pad(rgb, ((_MARGIN, _SIDE), (_MARGIN, _SIDE), (0, 0)), "reflect" if min(height, width) > _SIDE else "edge")
    output = np.empty((height * 4, width * 4, 3), np.uint8)
    frames_list = [(y, x) for y in range(0, height, step) for x in range(0, width, step)]
    for n, (y, x) in enumerate(frames_list):
        task.verify()
        chunk = with_border[y : y + _SIDE, x : x + _SIDE].astype(np.float32) / 255
        done = _pass_on(UPSCALE, chunk.transpose(2, 0, 1)[None])[0].transpose(1, 2, 0)
        h, w = min(step, height - y) * 4, min(step, width - x) * 4
        util = done[_MARGIN * 4 : _MARGIN * 4 + h, _MARGIN * 4 : _MARGIN * 4 + w]
        output[y * 4 : y * 4 + h, x * 4 : x * 4 + w] = (np.clip(util, 0, 1) * 255 + 0.5).astype(np.uint8)
        task.progress((n + 1) / len(frames_list) * 0.95)
    return output


def upscale(source: Path, target: Path, factor: int = 2) -> Path:
    from .image import _PIL_FORMAT, _encode_it, _prepare, _rgb, open_item

    image = open_item(source)
    width, height = image.width * factor, image.height * factor
    if width * height > MAX_UPSCALED:
        raise ConversionError(f"It's already very large: upscaled it would be {width} × {height} pixels.")
    lanczos = Image.Resampling.LANCZOS
    output = Image.fromarray(upscale_rgb(np.asarray(_rgb(image))))
    if factor != 4:
        output = output.resize((width, height), lanczos)
    if "A" in image.mode or "transparency" in image.info:
        output.putalpha(image.convert("RGBA").getchannel("A").resize((width, height), lanczos))
    fmt = _PIL_FORMAT[target.suffix.lower().lstrip(".")]
    target.write_bytes(_encode_it(_prepare(output, fmt), fmt, 93, {}))
    return target


_LINE = re.compile(r"\[(\d+):(\d+):(\d+)[.,](\d+) --> (\d+):(\d+):(\d+)[.,](\d+)\]\s*(.*)")


def read_lines(output: str) -> list[tuple[float, float, str]]:
    chunks = []
    for line in output.splitlines():
        if m := _LINE.match(line.strip()):
            h1, m1, s1, c1, h2, m2, s2, c2 = map(int, m.groups()[:8])
            text = m[9].strip()
            if text and not re.fullmatch(r"[\[(*♪].*[\])*♪]", text):
                chunks.append((h1 * 3600 + m1 * 60 + s1 + c1 / 1000, h2 * 3600 + m2 * 60 + s2 + c2 / 1000, text))
    return chunks


def to_paragraphs(chunks: list[tuple[float, float, str]]) -> str:
    paragraphs: list[str] = []
    end = -99.0
    for start, until, text in chunks:
        previous_one = paragraphs[-1] if paragraphs else ""
        if not previous_one or start - end > 2 or (len(previous_one) > 450 and previous_one[-1] in ".?!…"):
            paragraphs.append(text)
        else:
            paragraphs[-1] = f"{previous_one} {text}"
        end = until
    return "\n\n".join(paragraphs)


def transcribe(source: Path, target: Path, translate_it: bool = False) -> Path:
    from .media import Info, require_audio, run_it

    program, model = WHISPER / "whisper-cli.exe", WHISPER / "ggml-base.bin"
    if not program.is_file() or not model.is_file():
        raise ConversionError("Whisper is missing. Get it from Engines.")
    task = current_task()
    info = Info(source)
    require_audio(info)
    with tempfile.TemporaryDirectory(prefix="tmp-", dir=WHISPER, ignore_cleanup_errors=True) as temporary:
        voice = Path(temporary) / "voice.wav"
        with task.segment(0, 0.1):
            run_it(["-i", str(source), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le"], voice, info.duration)

        def read(line: str) -> None:
            if info.duration and (done_ones := read_lines(line)):
                task.progress(0.1 + 0.88 * min(1, done_ones[-1][1] / info.duration))

        threads = max(1, min(8, (os.cpu_count() or 4) // 2))
        try:
            process = run_action([str(program), "-m", model.name, "-f", f"{voice.parent.name}/voice.wav", "-l", "auto", "-t", str(threads),
                                *(["-tr"] if translate_it else [])], timeout=max(600, info.duration * 6), on_line=read, cwd=str(WHISPER))
        except subprocess.TimeoutExpired as e:
            raise ConversionError("The transcription took too long.") from e
    if process.returncode != 0:
        lines = process.stderr.strip().splitlines()
        raise ConversionError("Whisper couldn't transcribe it: " + (lines[-1] if lines else "no details"))
    chunks = read_lines(process.stdout)
    if not chunks:
        raise ConversionError("No speech was heard.")
    ext = target.suffix.lower()
    if ext in (".srt", ".vtt"):
        def mark(t: float) -> str:
            ms = round(t * 1000)
            return f"{ms // 3_600_000:02}:{ms // 60_000 % 60:02}:{ms // 1000 % 60:02}{',' if ext == '.srt' else '.'}{ms % 1000:03}"

        blocks = [f"{n}\n{mark(a)} --> {mark(b)}\n{t}\n" for n, (a, b, t) in enumerate(chunks, 1)]
        target.write_text(("WEBVTT\n\n" if ext == ".vtt" else "") + "\n".join(blocks), encoding="utf-8")
    elif ext == ".docx":
        from docx import Document

        document = Document()
        for paragraph in to_paragraphs(chunks).split("\n\n"):
            document.add_paragraph(paragraph)
        document.save(str(target))
    else:
        target.write_text(to_paragraphs(chunks) + "\n", encoding="utf-8")
    return target
