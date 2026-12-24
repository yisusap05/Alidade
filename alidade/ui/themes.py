from __future__ import annotations

from dataclasses import dataclass, replace
from functools import lru_cache

from ..config import Config


@dataclass(frozen=True)
class Theme:
    id: str
    name: str
    background: str
    canvas_area: str
    panel: str
    height: str
    line: str
    text: str
    soft: str
    accent: str
    light: bool = False
    classic: bool = False
    radius: int = 4
    lights: tuple[tuple[float, float, float, str], ...] = ()

    @property
    def glass(self) -> bool:
        return bool(self.lights)

    @property
    def on_accent(self) -> str:
        return over(self.accent)

    @property
    def mark(self) -> str:
        return self.accent if 1.9 < contrast(self.accent, "#ffffff") < 12 else "#4f86e8"

    @property
    def good(self) -> str:
        return "#1d7f4e" if self.light else "#6fcf97"

    @property
    def bad(self) -> str:
        return "#b3261e" if self.light else "#ffa198"


def _rgb(color: str) -> tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def _light_level(color: str) -> float:
    channels = [c / 255 / 12.92 if c <= 10 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in _rgb(color)]
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast(a: str, b: str) -> float:
    x, y = sorted((_light_level(a), _light_level(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def over(color: str) -> str:
    return max(("#11130f", "#ffffff"), key=lambda c: contrast(c, color))


def blend(a: str, b: str, how_much: float) -> str:
    return "#" + "".join(f"{round(x + (y - x) * how_much):02x}" for x, y in zip(_rgb(a), _rgb(b)))


def rgba(color: str, alpha: float) -> str:
    return "rgba({}, {}, {}, {})".format(*_rgb(color), round(alpha * 255))


_T = Theme
THEMES: dict[str, Theme] = {t.id: t for t in (
    _T("gold", "Black and gold", "#0b0a09", "#121110", "#0f0e0c", "#1d1a15", "#3a3429", "#efe8da", "#aba393", "#cdb27a", classic=True, radius=3),
    _T("glass", "Glass", "#17223a", "#1b2947", "#1f2e4d", "#2f4265", "#5b6c8e", "#ffffff", "#c9d3e6", "#ffffff", radius=12,
       lights=((0.1, 0.18, 0.62, "#2f6f9e"), (0.9, 0.1, 0.6, "#7a5fa8"), (0.62, 1.05, 0.62, "#2f8f86"))),
    _T("brass", "Green and brass", "#0b1f1a", "#0e2721", "#102b24", "#1a3b32", "#38574a", "#eef3ea", "#b0c2b8", "#e0c07c", classic=True, radius=8),
    _T("wine", "Pearl and wine", "#e9ecef", "#dde2e7", "#f6f8f9", "#ffffff", "#c6ccd3", "#1c1f24", "#565d66", "#7a1f33", light=True, radius=8),
    _T("copper", "Graphite and copper", "#1c1d1f", "#232427", "#242629", "#313338", "#46494f", "#f1efec", "#b0aeaa", "#d98f5f", radius=6),
    _T("petrol", "Petrol and copper", "#0f2a30", "#13333a", "#15383f", "#1f4850", "#3a626a", "#eef4f3", "#aac3c5", "#e39b6b", radius=6),
    _T("silver", "Midnight and silver", "#0c1326", "#111a32", "#131d38", "#1f2b4c", "#3b4a70", "#eef1f8", "#a9b3cc", "#c9d3e6", classic=True, radius=4),
    _T("plum", "Plum and rose", "#250f20", "#2e1428", "#33172c", "#48233f", "#6b3d60", "#faeef4", "#cfaec2", "#ffb59e", classic=True, radius=10),
    _T("dusk", "Glass at dusk", "#2b2036", "#37284a", "#40304f", "#57425f", "#8a7189", "#ffffff", "#e2d3dd", "#ffd9b0", radius=12,
       lights=((0.08, 0.1, 0.6, "#7a4a86"), (0.95, 0.25, 0.6, "#b0603f"), (0.45, 1.08, 0.6, "#8a3f5c"))),
    _T("aurora", "Glass aurora", "#0c2430", "#10303d", "#15394a", "#22506a", "#4a7a86", "#ffffff", "#c4dde0", "#a8f0d0", radius=12,
       lights=((0.15, 0.05, 0.6, "#1f7a6c"), (0.92, 0.3, 0.6, "#2a5f9e"), (0.4, 1.05, 0.6, "#3a4f9a"))),
    _T("flat", "Blueprint", "#123a75", "#164283", "#17458a", "#2458a6", "#5b86c9", "#f4f8ff", "#c3d6f2", "#ffd76a", radius=0),
    _T("carbon", "Black and red", "#101010", "#171717", "#181818", "#262626", "#424242", "#f3f3f3", "#ababab", "#ff6f61", radius=2),
    _T("forest", "Linen and forest", "#ecebe2", "#e0dfd3", "#f7f6f0", "#ffffff", "#c9c7b8", "#1f2a22", "#586156", "#1f5d43", light=True, classic=True, radius=6),
    _T("cobalt", "Snow and cobalt", "#f3f5f9", "#e7ebf3", "#ffffff", "#ffffff", "#ccd4e2", "#15203a", "#54607a", "#1f4fd1", light=True, radius=8),
    _T("lavender", "Mist and violet", "#eeedf4", "#e3e1ee", "#f9f8fc", "#ffffff", "#cfcbdf", "#262236", "#605b75", "#5b3fa8", light=True, radius=12),
    _T("contrast", "High contrast", "#000000", "#000000", "#000000", "#1a1a1a", "#ffffff", "#ffffff", "#ffffff", "#ffe500", radius=2),
)}

ACCENTS: dict[str, tuple[str, str]] = {
    "gold": ("Gold", "#cdb27a"), "copper": ("Copper", "#d98f5f"), "coral": ("Coral", "#ff7a6b"), "rose": ("Rose", "#dd93a8"),
    "violet": ("Violet", "#a994e6"), "blue": ("Blue", "#6f9bff"), "ice": ("Ice", "#8fc3d6"), "green": ("Green", "#7fc094"),
}


def _readable(color: str, background: str) -> str:
    towards = "#ffffff" if _light_level(background) < 0.2 else "#000000"
    for step in range(20):
        if contrast(best := blend(color, towards, step / 20), background) >= 4.5:
            return best
    return towards


@lru_cache(8)
def _with_accent(theme: Theme, accent: str) -> Theme:
    return replace(theme, accent=_readable(ACCENTS[accent][1], theme.panel)) if accent in ACCENTS else theme


def of_app(config: Config) -> Theme:
    return _with_accent(THEMES.get(config.theme, THEMES["gold"]), config.accent)


def of_wheel(config: Config) -> Theme:
    if config.wheel_theme not in THEMES:
        return of_app(config)
    return THEMES[config.wheel_theme]


_current = THEMES["gold"]


def use(config: Config) -> Theme:
    global _current
    _current = of_app(config)
    return _current


def current() -> Theme:
    return _current


def windows_title_bar(main_window: int, theme: Theme) -> None:
    import ctypes

    r, g, b = _rgb(theme.panel if not theme.glass else theme.background)
    tr, tg, tb = _rgb(theme.text)
    for attribute, value in ((20, int(not theme.light)), (35, r | g << 8 | b << 16), (36, tr | tg << 8 | tb << 16)):
        datum_value = ctypes.c_int(value)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(main_window), attribute, ctypes.byref(datum_value), 4)
