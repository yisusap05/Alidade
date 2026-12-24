from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from ..processes import ConversionError
from ..kinds import Format, format_of


@dataclass
class Settings:
    exposure: float = 0.0
    temperature: float = 0.0
    tint: float = 0.0
    lights: float = 0.0
    shadows: float = 0.0
    contrast: float = 0.0
    saturation: float = 0.0
    sharpness: float = 0.0

    def as_dict(self) -> dict:
        return asdict(self)


def read(path: Path, fast: bool = False) -> np.ndarray:
    if format_of(path) == Format.RAW:
        import rawpy

        try:
            with path.open("rb") as file, rawpy.imread(file) as raw_data:
                pixels = raw_data.postprocess(use_camera_wb=True, output_bps=16, gamma=(1, 1), no_auto_bright=True, half_size=fast,
                                            highlight_mode=rawpy.HighlightMode.Blend)
        except rawpy.LibRawError as e:
            raise ConversionError(f"Couldn't develop {path.name}: it may come from an unsupported camera.") from e
        linear = pixels.astype(np.float32) / 65535
        light = float(np.percentile(linear[::4, ::4], 99))
        return linear * min(6.0, 0.9 / light) if 0 < light < 0.9 else linear
    from .image import _rgb, open_item

    s = np.asarray(_rgb(open_item(path)), dtype=np.float32) / 255
    return np.where(s <= 0.04045, s / 12.92, ((s + 0.055) / 1.055) ** 2.4).astype(np.float32)


def apply(linear: np.ndarray, a: Settings) -> np.ndarray:
    import cv2

    photo = linear * (2.0**a.exposure)
    if a.temperature or a.tint:
        t, v = a.temperature / 100, a.tint / 100
        photo = photo * np.array([1 + 0.35 * t + 0.08 * v, 1 - 0.2 * v, 1 - 0.35 * t + 0.08 * v], np.float32)
    if a.exposure > 0:
        photo = np.where(photo > 0.8, 0.8 + 0.2 * (1 - np.exp(-(photo - 0.8) / 0.2)), photo)
    photo = np.clip(photo, 0, 1)
    photo = np.where(photo <= 0.0031308, photo * 12.92, 1.055 * np.power(photo, 1 / 2.4) - 0.055).astype(np.float32)
    if a.lights or a.shadows:
        glow = cv2.GaussianBlur(photo @ np.array([0.2126, 0.7152, 0.0722], np.float32), (0, 0), max(photo.shape[:2]) / 60)[..., None]
        photo = photo + 0.35 * (a.shadows / 100) * (1 - glow) ** 3 * np.sqrt(np.clip(photo, 0, 1)) + 0.35 * (a.lights / 100) * glow**3 * photo
    if a.contrast:
        c = a.contrast / 100
        x = np.clip(photo, 0, 1)
        curve = x * x * (3 - 2 * x)
        photo = x + c * (curve - x) if c > 0 else x + -c * 0.6 * (0.5 - x)
    if a.saturation:
        gray = (photo @ np.array([0.2126, 0.7152, 0.0722], np.float32))[..., None]
        photo = gray + (photo - gray) * (1 + a.saturation / 100)
    if a.sharpness:
        radius = max(0.8, max(photo.shape[:2]) / 2500)
        photo = photo + (a.sharpness / 100) * 1.2 * (photo - cv2.GaussianBlur(photo, (0, 0), radius))
    return (np.clip(photo, 0, 1) * 255 + 0.5).astype(np.uint8)


def automatic(linear: np.ndarray) -> Settings:
    sample = np.clip(linear[::4, ::4], 0, 1).reshape(-1, 3)
    light_level = sample @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    middle = float(np.exp(np.log(light_level + 1e-3).mean()))
    exposure = round(float(np.clip(0.6 * np.log2(0.17 / middle), -1.2, 1.5)), 1)
    seen = np.power(np.clip(light_level * 2**exposure, 0, 1), 1 / 2.2)
    dark, light = (float(v) for v in np.percentile(seen, (3, 97)))
    grays = sample[(sample.max(1) - sample.min(1)) < 0.25 * (sample.max(1) + 1e-3)]
    temperature = 0.0
    if len(grays) > 0.05 * len(sample):
        r, _g, b = grays.mean(0)
        temperature = round(float(np.clip((b - r) / (b + r + 1e-6) * 110, -30, 30)))
    return Settings(exposure=exposure, temperature=temperature, contrast=round(float(np.clip((0.78 - (light - dark)) * 90, 0, 45))),
                   shadows=round(float(np.clip((0.09 - dark) * 350, 0, 30))), lights=round(float(np.clip((0.93 - light) * 200, -25, 0))), saturation=8)
