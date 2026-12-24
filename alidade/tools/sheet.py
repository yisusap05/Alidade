from __future__ import annotations

import io
from pathlib import Path

import numpy as np

from ..processes import ConversionError, current_task

Corners = list[tuple[float, float]]


def _sort_out(points: np.ndarray) -> np.ndarray:
    total_sum, rest_of = points.sum(1), points[:, 0] - points[:, 1]
    return np.array([points[total_sum.argmin()], points[rest_of.argmax()], points[total_sum.argmax()], points[rest_of.argmin()]], np.float32)


def corners(photo: np.ndarray) -> Corners | None:
    import cv2

    height, width = photo.shape[:2]
    e = 700 / max(height, width)
    small_one = cv2.resize(photo, None, fx=e, fy=e, interpolation=cv2.INTER_AREA)
    h, w = small_one.shape[:2]
    best, points = 0.0, None
    light_level = cv2.cvtColor(small_one, cv2.COLOR_RGB2LAB)
    layers = [light_level[..., 0], 255 - cv2.cvtColor(small_one, cv2.COLOR_RGB2HSV)[..., 1]]
    masks = []
    for layer in layers:
        soft = cv2.medianBlur(layer, 9)
        masks.append(cv2.threshold(soft, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1])
    soft = cv2.bilateralFilter(light_level[..., 0], 9, 40, 9)
    for low in (30, 12):
        masks.append(cv2.dilate(cv2.Canny(soft, low, low * 3), np.ones((3, 3), np.uint8)))
    jump = cv2.dilate(cv2.morphologyEx(cv2.medianBlur(small_one, 5), cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8)).max(2), np.ones((5, 5), np.uint8))

    def steadiness(q: np.ndarray) -> float:
        t = np.linspace(0.04, 0.96, 60)[:, None]
        sides = []
        for i in range(4):
            line = (q[i] * (1 - t) + q[(i + 1) % 4] * t).round().astype(int)
            sides.append(float(np.percentile(jump[line[:, 1].clip(0, h - 1), line[:, 0].clip(0, w - 1)], 25)))
        return min(sides)

    for mask_image in masks:
        closed = cv2.morphologyEx(mask_image, cv2.MORPH_CLOSE, np.ones((13, 13), np.uint8))
        for outline in cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
            hull = cv2.convexHull(outline)
            area = cv2.contourArea(hull)
            if area < 0.15 * w * h:
                continue
            for tolerance in (0.015, 0.025, 0.04, 0.06):
                four = cv2.approxPolyDP(hull, tolerance * cv2.arcLength(hull, True), True)
                if len(four) <= 4:
                    break
            if len(four) != 4:
                continue
            q = _sort_out(four.reshape(4, 2).astype(np.float32))
            full = area / max(1.0, cv2.contourArea(q))
            touches = sum(min(x, w - 1 - x) < 0.02 * w and min(y, h - 1 - y) < 0.02 * h for x, y in q)
            if len(np.unique(q, axis=0)) < 4 or touches == 4 or not 0.9 < full < 1.1:
                continue
            note = steadiness(q)
            if note >= 8 and note * area > best:
                best, points = note * area, q
    return None if points is None else [(float(x / w), float(y / h)) for x, y in points]


def measurements_list(four: Corners, width: int, height: int) -> tuple[int, int]:
    q = np.array(four, float) * (width, height)
    side = lambda a, b: float(np.hypot(*(q[a] - q[b])))
    w, h = max(side(0, 1), side(3, 2)), max(side(0, 3), side(1, 2))
    m = np.c_[(q - (width / 2, height / 2)) / max(width, height), np.ones(4)]
    ai, ad, bd, bi = m
    k2 = np.dot(np.cross(ai, bd), bi) / np.dot(np.cross(ad, bd), bi)
    k3 = np.dot(np.cross(ai, bd), ad) / np.dot(np.cross(bi, bd), ad)
    n2, n3 = k2 * ad - ai, k3 * bi - ai
    if abs(n2[2] * n3[2]) > 1e-4:
        focus2 = -(n2[0] * n3[0] + n2[1] * n3[1]) / (n2[2] * n3[2])
        if 0.2 < focus2 < 25:
            real = float(np.sqrt((n2[0] ** 2 + n2[1] ** 2) / focus2 + n2[2] ** 2) / np.sqrt((n3[0] ** 2 + n3[1] ** 2) / focus2 + n3[2] ** 2))
            if 0.6 < real / (w / h) < 1.67:
                w, h = (w, w / real) if w / real >= h else (h * real, h)
    return max(8, round(w)), max(8, round(h))


def clean(photo: np.ndarray, black: bool = False) -> np.ndarray:
    import cv2

    height, width = photo.shape[:2]
    e = min(1.0, 900 / max(height, width))
    small_one = cv2.resize(photo, None, fx=e, fy=e, interpolation=cv2.INTER_AREA)
    side = max(9, round(max(small_one.shape[:2]) / 45)) | 1
    paper = cv2.medianBlur(cv2.dilate(small_one, np.ones((side, side), np.uint8)), min(side * 2 + 1, 255) | 1)
    paper = cv2.resize(cv2.GaussianBlur(paper, (0, 0), side / 2), (width, height), interpolation=cv2.INTER_CUBIC)
    paper = np.maximum(paper.astype(np.float32), 0.45 * float(np.percentile(paper, 90)))
    flat = np.clip(photo.astype(np.float32) / paper, 0, 1)
    if black:
        gray = cv2.GaussianBlur((flat @ np.array([0.299, 0.587, 0.114], np.float32)), (0, 0), max(0.5, max(height, width) / 4500))
        letter = np.clip((gray - 0.55) / 0.27, 0, 1)
        return cv2.cvtColor((letter * 255).astype(np.uint8), cv2.COLOR_GRAY2RGB)
    levels = np.clip((flat - 0.08) / 0.84, 0, 1)
    return (levels**1.15 * 255 + 0.5).astype(np.uint8)


def skewed(photo: np.ndarray) -> float:
    import cv2

    gray = cv2.cvtColor(photo, cv2.COLOR_RGB2GRAY)
    e = 900 / max(gray.shape)
    gray = cv2.resize(gray, None, fx=e, fy=e, interpolation=cv2.INTER_AREA)
    ink = (gray < 140).astype(np.float32)
    if not 0.002 < ink.mean() < 0.4:
        return 0.0
    height, width = ink.shape

    def sharpness(degrees: float) -> float:
        turn = cv2.getRotationMatrix2D((width / 2, height / 2), degrees, 1)
        rows = cv2.warpAffine(ink, turn, (width, height)).sum(1)
        return float(((rows[1:] - rows[:-1]) ** 2).sum())

    best = max(np.arange(-6, 6.1, 0.5), key=sharpness)
    best = max(np.arange(best - 0.4, best + 0.45, 0.1), key=sharpness)
    return float(best) if abs(best) >= 0.2 and sharpness(best) > 1.08 * sharpness(0) else 0.0


def scan(photo: np.ndarray, black: bool = False) -> np.ndarray:
    import cv2

    height, width = photo.shape[:2]
    if four := corners(photo):
        w, h = measurements_list(four, width, height)
        outside = np.array([(0, 0), (w, 0), (w, h), (0, h)], np.float32)
        border = 0.004 * max(w, h)
        outside += np.array([(-border, -border), (border, -border), (border, border), (-border, border)], np.float32)
        q = (np.array(four) * (width, height)).astype(np.float32)
        photo = cv2.warpPerspective(photo, cv2.getPerspectiveTransform(q, outside), (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    clean_one = clean(photo, black)
    if degrees := skewed(clean_one):
        h, w = clean_one.shape[:2]
        clean_one = cv2.warpAffine(clean_one, cv2.getRotationMatrix2D((w / 2, h / 2), degrees, 1), (w, h), flags=cv2.INTER_CUBIC, borderValue=(255, 255, 255))
    return clean_one


def scan_result(sources: list[Path], target: Path, black: bool = False) -> Path:
    import pymupdf
    from PIL import Image

    from .image import _PIL_FORMAT, _encode_it, _rgb, open_item
    from .text import searchable_pdf

    fmt = _PIL_FORMAT.get(target.suffix.lower().lstrip("."))
    document = pymupdf.open()
    for n, path in enumerate(sources):
        current_task().verify()
        clean_one = Image.fromarray(scan(np.asarray(_rgb(open_item(path))), black))
        if fmt:
            output = target if len(sources) == 1 else target.with_name(f"{path.stem} (scan){target.suffix}")
            output.write_bytes(_encode_it(clean_one, fmt, 90, {}))
        else:
            clean_one.thumbnail((3000, 3000))
            short, length = sorted(clean_one.size)
            sheet = min(((595, 842), (612, 792), (612, 1008)), key=lambda t: abs(t[1] / t[0] - length / short))
            if abs(sheet[1] / sheet[0] - length / short) > 0.12:
                sheet = (595, 595 * length / short)
            page = document.new_page(width=sheet[clean_one.width > clean_one.height], height=sheet[clean_one.width <= clean_one.height])
            data = io.BytesIO()
            if black:
                clean_one.convert("L").quantize(16).save(data, "PNG", optimize=True)
            else:
                data.write(_encode_it(clean_one, "JPEG", 82, {}))
            page.insert_image(page.rect, stream=data.getvalue(), keep_proportion=False)
        current_task().progress(0.7 * (n + 1) / len(sources))
    if fmt:
        return target
    document.save(str(target), garbage=3, deflate=True)
    document.close()
    try:
        searchable_pdf(target, target)
    except ConversionError:
        pass
    return target
