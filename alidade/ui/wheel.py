from __future__ import annotations

import math
import os
import subprocess
import threading
import time
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QEvent, QFile, QMimeData, QPoint, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QDesktopServices,
    QDrag,
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QWidget

from .. import web
from .. import format_request, phrases, recipes
from ..actions import (
    PER_PAGE, Action, Page, ActionResult, Work, Variant, downloads, common_family, name, pages_for, all_for,
)
from ..config import SIZES, Config
from ..processes import Cancelled, ConversionError
from ..kinds import format_of
from . import motion, themes
from .activation import click_outside, listen_clicks

SIDE = 640
CENTER = SIDE / 2
R_CENTER, R_RING, R_DISC = 64, 82, 97
R_INNER, R_OUTER = 104, 208
R_VAR_INNER, R_VAR_OUTER = 216, 274
R_LIMIT = 292
R_TOPICS = 74
RING_FRAMES = 26

_MORE = Action("more", "More", "More options in this topic", "fmt", "", icon="\ue712")


def _size_value(path: Path) -> int:
    if path.is_dir():
        return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    return path.stat().st_size


def _readable(byte_count: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if byte_count < 1000 or unit == "GB":
            return f"{byte_count:.0f} {unit}" if byte_count >= 10 or unit == "B" else f"{byte_count:.1f} {unit}"
        byte_count /= 1000
    return ""


def _point(r: float, angle: float) -> QPointF:
    a = math.radians(angle)
    return QPointF(r * math.sin(a), -r * math.cos(a))


def piece(r0: float, r1: float, start_at: float, until: float, gap: float = 6, k: float = 9) -> QPainterPath:
    def side(r: float) -> float:
        return math.degrees(gap / 2 / r)

    def curve(r: float) -> float:
        return math.degrees(k / r)

    a1, b1, a0, b0 = start_at + side(r1), until - side(r1), start_at + side(r0), until - side(r0)
    outside, inside = QRectF(-r1, -r1, r1 * 2, r1 * 2), QRectF(-r0, -r0, r0 * 2, r0 * 2)
    route = QPainterPath(_point(r1, a1 + curve(r1)))
    route.arcTo(outside, 90 - a1 - curve(r1), -(b1 - a1 - 2 * curve(r1)))
    route.quadTo(_point(r1, b1), _point(r1 - k, until - side(r1 - k)))
    route.lineTo(_point(r0 + k, until - side(r0 + k)))
    route.quadTo(_point(r0, b0), _point(r0, b0 - curve(r0)))
    route.arcTo(inside, 90 - b0 + curve(r0), b0 - a0 - 2 * curve(r0))
    route.quadTo(_point(r0, a0), _point(r0 + k, start_at + side(r0 + k)))
    route.lineTo(_point(r1 - k, start_at + side(r1 - k)))
    route.quadTo(_point(r1, a1), _point(r1, a1 + curve(r1)))
    return route


EXAMPLES = {"image": "under 2 MB and as PDF", "pdf": "searchable and under 2 MB", "video": "no sound and under 10 MB", "audio": "as WAV",
            "data": "as Excel", "subtitles": "as TXT", "3d": "as OBJ", "map": "as CSV", "font": "as WOFF2", "folder": "zip", "mixed": "zip", "file": "extract", "other": "zip"}


_INPUT = {getattr(QEvent.Type, name) for name in ("MouseButtonPress", "MouseButtonRelease", "MouseButtonDblClick", "MouseMove", "Wheel", "KeyPress",
                                                  "ContextMenu", "DragEnter", "DragMove", "Drop")}


class WheelWindow(QWidget):
    converted = Signal(object, object)
    config_changed = Signal()
    open_engines = Signal()
    open_window = Signal(object)
    open_editor = Signal(str, object)
    unused = Signal(object)
    _advance = Signal(int, float, int, int)
    _ended = Signal(int, object)
    _engine_ready = Signal(int, bool, str)
    _brought = Signal(int, object, str)

    _fading = False
    _handle = 0

    def __init__(self, config: Config, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self.setWindowTitle("Alidade")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.scale = 1.0
        self._measure_it()
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        families = set(QFontDatabase.families())
        self._icon_font = next((f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if f in families), "")

        self.state = "hidden"
        self.paths: list[Path] = []
        self.pages: list[Page] = []
        self.page = -1
        self.batch_index = 0
        self.topic_highlight = -1
        self.filter_text = ""
        self.highlight = -1
        self.variant = -1
        self.in_center = False
        self.notice = ""
        self.work: Work | None = None
        self.result = ActionResult()
        self._last: tuple[Action, Variant | None] | None = None
        self._chain: list[dict] = []
        self._sample = "jpg"
        self._following = False
        self._all_ones: list[Action] = []
        self._searched: tuple[object, tuple[Action, ...]] = (None, ())
        self._series = 0
        self._dragging = False
        self._left_center = False
        self._pressed: QPointF | None = None
        self._progress = 0.0
        self._progress_seen = 0.0
        self._ready: ActionResult | None = None
        self._closing_ring = (0, 0.0)
        self._count_of = (0, 0)
        self._downloading = ""
        self._first_run = False
        self._acted = False
        self._missing = ""
        self._remotes: list[web.Remote] = []
        self._after_fetch = None
        self._fetching: list[web.Remote] = []
        self._stop = threading.Event()

        self._glows: list[float] = []
        self._topic_glows: list[float] = []
        self._variant_glow = 0.0
        self._variants_slice = -1
        self._entry = 1.0
        self._opening = 1.0
        self._still_point = QPointF()
        self._in_passing = False
        self._point = QPointF(-1000, -1000)
        self._change_made = (0.0, QPointF(-1000, -1000))
        self._phase = 0.0
        self._animate = True
        self._waits = 0

        self._clock = QTimer(self, interval=16)
        self._clock.timeout.connect(self._frame_box)
        self._closing = QTimer(self, singleShot=True)
        self._closing.timeout.connect(self._close_by_itself)
        self._pass_on = QTimer(self, singleShot=True, interval=450)
        self._pass_on.timeout.connect(self.go_back)
        self._paused = QTimer(self, singleShot=True, interval=150)
        self._paused.timeout.connect(self._on_pause)
        self._open_one = 0.0
        self._clear_notice = QTimer(self, singleShot=True, interval=2600)
        self._clear_notice.timeout.connect(lambda: self._notify(""))

        self._advance.connect(self._on_progress)
        self._ended.connect(self._on_finished)
        self._engine_ready.connect(self._on_engine_installed)
        self._brought.connect(self._on_fetched)

    def _measure_it(self) -> None:
        self.scale = SIZES.get(self.config.wheel_size, 1.0)
        self.setFixedSize(round(SIDE * self.scale), round(SIDE * self.scale))

    def _situate(self, point: QPoint) -> None:
        screen = QGuiApplication.screenAt(point) or QGuiApplication.primaryScreen()
        area_rect = screen.availableGeometry()
        margin = (R_OUTER + 14) * self.scale
        x = min(max(point.x(), area_rect.left() + margin), area_rect.right() - margin)
        y = min(max(point.y(), area_rect.top() + margin), area_rect.bottom() - (R_OUTER + 66) * self.scale)
        self.move(int(x - CENTER * self.scale), int(y - CENTER * self.scale))

    def probe(self, point: QPoint) -> None:
        if self.state in ("work", "choose"):
            return
        self._closing.stop()
        self._come_back()
        self.state = "probe"
        self._measure_it()
        self.follow(point)
        self.show()
        self.raise_()
        self._closing.start(1500)

    def follow(self, point: QPoint) -> None:
        if self.state == "probe":
            self.move(int(point.x() - CENTER * self.scale), int(point.y() - CENTER * self.scale))

    def released(self) -> None:
        if self.state == "probe":
            self.close_it()
        elif self.state == "choose" and self._dragging:
            QTimer.singleShot(250, lambda: self._dragging and self.state == "choose" and self.close_it())

    def open_item(self, paths: list[Path], point: QPoint | None = None, with_focus: bool = True,
              remotes: list[web.Remote] | None = None) -> bool:
        if self.state == "work":
            return False
        existing = [Path(r.name) for r in remotes] if remotes else [r for r in dict.fromkeys(paths) if r.exists()]
        if not existing:
            return False
        self._remotes = list(remotes or [])
        self._fetching = []
        self._acted = False
        self._missing = format_request.label(format_request.unknown(existing))
        if not self._following:
            self._chain = []
            self._sample = existing[0].suffix.lstrip(".").lower() or "jpg"
        self._following = False
        self._closing.stop()
        self.paths = existing
        self._measure_it()
        self._sort_out()
        self.filter_text, self.notice = "", ""
        self._to_start()
        self.state = "choose"
        self._dragging = not with_focus
        self._left_center = False
        self._open_one = time.monotonic() if self._dragging else 0.0
        self._clear_highlight()
        self._animate = motion.windows_animates()
        self._entry = 0.0 if self._animate else 1.0
        if point is not None:
            self._situate(point)
        self._come_back()
        self.show()
        self.raise_()
        if with_focus:
            self.activateWindow()
            self.setFocus()
            self._closing.start(45_000)
        self._handle = int(self.winId())
        listen_clicks(self._handle)
        self._clock.start()
        self.update()
        return True

    def _sort_out(self) -> None:
        self._all_ones = all_for(self.paths, self.config)
        self.pages = pages_for(self.paths, self.config, self._all_ones)

    def _to_start(self) -> None:
        self.page, self.batch_index = (-1 if len(self.pages) > 1 else 0), 0
        self._opening = 1.0

    def sample(self, paths: list[Path], scale: float, density: float = 1.0) -> QPixmap:
        self.paths, self.state, self.filter_text, self.notice = paths, "choose", "", " "
        self._sort_out()
        self.page, self.batch_index, self._opening = next((i for i, p in enumerate(self.pages) if p.title == "Convert"), 0), 0, 1.0
        self._clear_highlight()
        side = round((2 * R_OUTER + 24) * scale)
        map_view = QPixmap(round(side * density), round(side * density))
        map_view.setDevicePixelRatio(density)
        map_view.fill(Qt.GlobalColor.transparent)
        p = QPainter(map_view)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(side / 2, side / 2)
        p.scale(scale, scale)
        self._paint_all(p)
        p.end()
        self.state = "hidden"
        return map_view

    def _theme(self) -> dict[str, QColor]:
        t = themes.of_wheel(self.config)
        return {k: QColor(v) for k, v in {
            "background": t.panel, "border": themes.blend(t.line, t.soft, 0.25), "text": t.text, "soft": t.soft, "track": t.height,
            "accent": t.accent, "on_accent": t.on_accent, "good": t.good, "bad": t.bad, "rim": themes.blend(t.panel, t.soft, 0.42),
        }.items()}

    def _fill_brush(self) -> QBrush:
        t = themes.of_wheel(self.config)
        alpha = round(255 * (1 - self.config.wheel_transparency / 100))
        if not t.glass:
            color = QColor(themes.blend(t.panel, t.height, 0.6))
            color.setAlpha(alpha)
            return QBrush(color)
        light_level = QLinearGradient(-R_OUTER * 0.8, -R_OUTER * 0.8, R_OUTER * 0.8, R_OUTER * 0.8)
        for where, (*_, tone) in zip((0.0, 0.5, 1.0), t.lights):
            color = QColor(themes.blend(tone, t.background, 0.42))
            color.setAlpha(round(alpha * 0.95))
            light_level.setColorAt(where, color)
        return QBrush(light_level)

    def _close_by_itself(self) -> None:
        if self._pressed is not None:
            self._closing.start(1500)
            return
        pending_one = self.state == "end" and (self.result.outputs or self.result.errors)
        if pending_one and self._waits < 40 and (self.highlight >= 0 or self.in_center):
            self._waits += 1
            self._closing.start(1500)
            return
        self.close_it()

    def close_it(self) -> None:
        if self.state == "work":
            return
        self._closing.stop()
        self._pass_on.stop()
        self._paused.stop()
        self._clock.stop()
        listen_clicks(None)
        self._dragging = False
        unused = self.state == "choose" and not self._acted and not self._remotes
        seen, self.state = self.state != "probe", "hidden"
        if seen and self.isVisible() and motion.enabled():
            self._fading = True
            self.setUpdatesEnabled(False)
            motion.leave(self, self._vanish)
        elif not self._fading:
            self.hide()
        if unused:
            self.unused.emit(list(self.paths))

    def _vanish(self) -> None:
        self.hide()
        self._come_back()

    def _come_back(self) -> None:
        if self._fading:
            self._fading = False
            motion.stay(self)
            self.setUpdatesEnabled(True)

    @property
    def action_list(self) -> tuple[Action, ...]:
        if self.state == "end":
            return self._final_actions
        if self.state != "choose":
            return ()
        if self.filter_text:
            key = (self.filter_text, id(self.pages))
            if self._searched[0] != key:
                self._searched = (key, self._search(self.filter_text))
            return self._searched[1]
        if not 0 <= self.page < len(self.pages):
            return ()
        all_ones = self.pages[self.page].actions
        if len(all_ones) <= PER_PAGE:
            return all_ones
        fits = PER_PAGE - 1
        return (*all_ones[self.batch_index * fits:(self.batch_index + 1) * fits], _MORE)

    @property
    def seeing_topics(self) -> bool:
        return self.state == "choose" and self.page < 0 and not self.filter_text

    @property
    def _with_ring(self) -> bool:
        return self.state == "choose" and self.page >= 0 and not self.filter_text and len(self.pages) > 1

    def _search(self, filter_text: str) -> tuple[Action, ...]:
        text = filter_text.lower().strip()
        shown = list({a.id: a for p in self.pages for a in p.actions}.values())
        all_ones = shown + [a for a in self._all_ones if a not in shown]
        exact_ones = [a for a in all_ones if a.label.lower().startswith(text) or name(a).lower().startswith(text)]
        phrase = phrases.as_action(filter_text, self.paths, self.config) if len(text) > 2 else None
        if phrase is not None and len(phrase.steps) == 1 and not phrase.steps[0]["label"] and exact_ones:
            phrase = None
        others = [a for a in all_ones if a not in exact_ones and (text in a.label.lower() or text in a.detail.lower())]
        found = tuple(([phrase] if phrase else []) + exact_ones + others)[:8]
        if found or (typing := phrases.unfinished(filter_text, self.paths, self.config)) is None:
            return found
        return (replace(typing, detail=typing.detail or f"For example: “{EXAMPLES.get(common_family(self.paths), 'as PDF')}”"),)

    def _clear_highlight(self) -> None:
        self.highlight = self.variant = self.topic_highlight = -1
        self.in_center = False
        self._variants_slice = -1
        self._variant_glow = 0.0
        self._glows = [0.0] * len(self.action_list)
        self._topic_glows = [0.0] * len(self.pages)

    @property
    def _topic_step(self) -> float:
        return 360 / max(1, len(self.pages))

    def _angles(self, i: int) -> tuple[float, float]:
        n = max(1, len(self.action_list))
        width = max(27.5, min(52.0, 172 / n))
        axis = self.page * self._topic_step if self._with_ring else 0
        if 100 < axis < 330:
            i = n - 1 - i
        start = axis - n * width / 2
        return start + i * width, start + (i + 1) * width

    def _variant_angles(self) -> list[tuple[float, float]]:
        i = self._variants_slice
        actions = self.action_list
        if not 0 <= i < len(actions):
            return []
        n, width = len(actions[i].variants), 25.5
        start = sum(self._angles(i)) / 2 - n * width / 2
        return [(start + k * width, start + (k + 1) * width) for k in range(n)]

    def _point_at(self, point: QPointF) -> None:
        self._point = QPointF(point)
        dx, dy = point.x() / self.scale - CENTER, point.y() / self.scale - CENTER
        r = math.hypot(dx, dy)
        angle = math.degrees(math.atan2(dx, -dy)) % 360
        actions = self.action_list
        before = (self.highlight, self.variant, self.in_center, self.topic_highlight)
        self.in_center = r <= R_CENTER
        slice_index = variant = theme = -1
        if self.seeing_topics:
            if R_CENTER < r <= R_OUTER + 12:
                theme = int((angle / self._topic_step + 0.5) % len(self.pages))
        elif self._with_ring and R_CENTER < r <= R_DISC + 3:
            theme = int((angle / self._topic_step + 0.5) % len(self.pages))
        if r > R_OUTER + 4 and self._variants_slice >= 0:
            for k, (a, b) in enumerate(self._variant_angles()):
                if (angle - a) % 360 < b - a:
                    slice_index, variant = self._variants_slice, k
        if slice_index < 0 and theme < 0 and actions and R_DISC + 3 < r <= R_OUTER + 12:
            slice_index = next((i for i in range(len(actions)) for a, b in (self._angles(i),) if (angle - a) % 360 < b - a), -1)
        if r > R_LIMIT:
            slice_index = variant = -1
        self.highlight, self.variant, self.topic_highlight = slice_index, variant, theme
        if slice_index >= 0:
            self._variants_slice = slice_index if actions[slice_index].variants else -1
        elif theme >= 0:
            self._variants_slice = -1
        can_pause = 0 <= theme != self.page or slice_index >= 0 and actions[slice_index] is _MORE and self._dragging
        if not can_pause:
            self._paused.stop()
        elif before[0] != slice_index or before[3] != theme or (point - self._still_point).manhattanLength() > 4:
            self._still_point = point
            self._paused.start(700 if time.monotonic() - self._open_one < 0.7 else 150)
        if (self.highlight, self.variant, self.in_center, self.topic_highlight) == before:
            return
        if not self.in_center:
            self._left_center = True
            self._pass_on.stop()
        elif self._dragging and self._left_center and self._with_ring:
            self._pass_on.start()
        if self.state == "end" and not self._in_passing:
            self._closing.start(6000 if not self.result.errors else 20_000)
        self._clock.start()
        self.update()

    def _on_pause(self) -> None:
        if self.state != "choose":
            return
        if self.topic_highlight >= 0:
            self.open_topic(self.topic_highlight)
        elif 0 <= self.highlight < len(self.action_list) and self.action_list[self.highlight] is _MORE:
            self._next_batch()

    def open_topic(self, which: int) -> None:
        if self.state != "choose" or not 0 <= which < len(self.pages):
            return
        self.page, self.batch_index, self.filter_text = which, 0, ""
        self._unfold()

    def go_back(self) -> bool:
        if not self._with_ring:
            return False
        self.page = -1
        self._unfold()
        return True

    def _next_batch(self) -> None:
        fits = PER_PAGE - 1
        self.batch_index = (self.batch_index + 1) % -(-len(self.pages[self.page].actions) // fits)
        self._unfold()

    def _accidental(self, point: QPointF) -> bool:
        when, where = self._change_made
        return (self.state == "choose" and time.monotonic() - when < max(0.6, QGuiApplication.styleHints().mouseDoubleClickInterval() / 1000)
                and (point - where).manhattanLength() < 14 * self.scale)

    def _unfold(self) -> None:
        self._change_made = (time.monotonic(), QPointF(self._point))
        self._paused.stop()
        self._opening = 0.0 if self._animate else 1.0
        self._clear_highlight()
        if self.isVisible() and not self._dragging:
            self._point_at(QPointF(self.mapFromGlobal(QCursor.pos())))
            self._paused.stop()
        self._clock.start()
        self.update()

    def turn_page(self, step: int) -> None:
        if self.state == "choose" and not self.filter_text and len(self.pages) > 1:
            self.open_topic((self.page + step) % len(self.pages) if self.page >= 0 else 0 if step > 0 else len(self.pages) - 1)

    def _choose(self, slice_index: int, variant: int = -1) -> None:
        actions = self.action_list
        if not 0 <= slice_index < len(actions):
            return
        action = actions[slice_index]
        if action.id == "typing":
            return
        if self.state == "end":
            self._final_action(action.id)
            return
        if action is _MORE:
            self._next_batch()
            return
        self.run_action(action, action.variants[variant] if variant >= 0 else None)

    def run_action(self, action: Action, variant: Variant | None = None) -> None:
        if self._remotes:
            self._bring(lambda: self._run_fetched(action, variant))
            return
        self._last = (action, variant)
        self._acted = True
        self._dragging = False
        self._pass_on.stop()
        if action.engine_missing:
            self._install_engine(action)
            return
        if action.id != "phrase" and not action.id.startswith("ed-"):
            key = common_family(self.paths)
            self.config.wheel_last[key] = f"{action.id}|{variant.label if variant else ''}"
            uses = self.config.wheel_uses.setdefault(key, {})
            uses[action.id] = uses.get(action.id, 0) + 1
            self.config_changed.emit()
        if action.editor:
            self.state = "choose"
            self.close_it()
            self.open_editor.emit(action.editor, list(self.paths))
            return
        series = self._begin(len(self.paths) if not action.merges else 1)
        work = Work(action, variant, list(self.paths), self.config,
                          lambda f, h, t: self._advance.emit(series, f, h, t))
        self.work = work
        threading.Thread(target=lambda: self._ended.emit(series, work.run_it()), daemon=True).start()
        QTimer.singleShot(4000, self, lambda: self._look_first_run(series))

    def _look_first_run(self, series: int) -> None:
        from ..converters import libreoffice_first_run

        if series == self._series and self.state == "work" and libreoffice_first_run():
            self._first_run = True
            self.update()

    def _begin(self, total: int) -> int:
        self._series += 1
        self._first_run = False
        self._closing.stop()
        self.state = "work"
        self.notice = ""
        self._progress = self._progress_seen = 0.0
        self._ready = None
        self._count_of = (0, total)
        self._clear_highlight()
        self._clock.start()
        self.update()
        return self._series

    def _bring(self, after) -> None:
        remotes, self._remotes = self._remotes, []
        self._fetching = remotes
        self._after_fetch = after
        self._dragging = False
        self._pass_on.stop()
        series = self._begin(len(remotes))
        self._downloading = remotes[0].name if len(remotes) == 1 else f"{len(remotes)} files"
        self._stop = stop = threading.Event()

        def fetch() -> None:
            paths = []
            try:
                folder = web.temp_folder()
                for i, remote in enumerate(remotes):
                    paths.append(web.bring(remote, folder, stop,
                                           lambda f, i=i: self._advance.emit(series, (i + f) / len(remotes), i, len(remotes))))
            except ConversionError as e:
                self._brought.emit(series, paths, str(e))
            except Exception as e:
                self._brought.emit(series, paths, f"Couldn't save: {e}")
            else:
                self._brought.emit(series, paths, "")

        threading.Thread(target=fetch, daemon=True).start()

    def _run_fetched(self, action: Action, variant: Variant | None) -> None:
        if action.group == "fmt" and all(format_of(r) == format_of(action.ext) for r in self.paths):
            self._last = (action, variant)
            folder = Path(self.config.output_folder.strip() or downloads())
            try:
                self._conclude(ActionResult(outputs=[(r, web.save(r, folder)) for r in self.paths]))
            except OSError as e:
                self._conclude(ActionResult(errors=[(self.paths[0], f"Couldn't save: {e}")]))
            return
        self.run_action(action, variant)

    def _on_fetched(self, series: int, paths: list[Path], error: str) -> None:
        if series != self._series:
            return
        self._downloading = ""
        self.state = "choose"
        if error and not paths:
            self._last = None
            self._conclude(ActionResult(errors=[(self.paths[0], error)]))
            return
        self.paths, self._fetching = paths, []
        self._after_fetch()
        if error:
            self._notify(error)

    def _install_engine(self, action: Action) -> None:
        from ..engines import downloadable, download_engine, detect_engines

        name = next((m.name.split(" (")[0] for m in detect_engines(self.config) if m.id == action.engine), action.engine)
        if not downloadable(action.engine):
            self._notify(f"It needs {name}. Install it and set it up in Engines.")
            self.open_engines.emit()
            return
        series = self._begin(1)
        self._downloading = name

        def move_on(percent: int) -> None:
            if series != self._series:
                raise Cancelled()
            self._advance.emit(series, percent / 100, 0, 1)

        def fetch() -> None:
            try:
                download_engine(action.engine, move_on)
            except Exception as e:
                self._engine_ready.emit(series, False, str(e))
            else:
                self._engine_ready.emit(series, True, "")

        threading.Thread(target=fetch, daemon=True).start()

    def _on_engine_installed(self, series: int, good: bool, error: str) -> None:
        if series != self._series or self._last is None:
            return
        name, self._downloading = self._downloading, ""
        action, variant = self._last
        if good:
            self.run_action(Action(**{**action.__dict__, "engine_missing": False}), variant)
            return
        self._conclude(ActionResult(errors=[(self.paths[0], f"Couldn't download {name}: {error}")]))

    def cancel(self) -> None:
        if self.state != "work":
            return
        if self._ready is not None:
            self._conclude(self._ready)
            return
        self._stop.set()
        if self.work is not None:
            self.work.cancel()
        self._series += 1
        self._downloading = ""
        self.work = None
        self.state = "choose"
        self.close_it()

    def _on_progress(self, series: int, fraction: float, done_count: int, total: int) -> None:
        if series == self._series and self.state == "work":
            self._progress, self._count_of = fraction, (done_count, total)

    def _on_finished(self, series: int, result: ActionResult) -> None:
        if series != self._series:
            return
        if self._last is not None:
            action, variant = self._last
            self.converted.emit(action, result)
            if result.outputs:
                self._chain += action.steps or [recipes.step(
                    action.id, variant.label if variant else "", variant.ext if variant else None,
                    **(variant.options if variant and not action.id.startswith("ed-") else {}))]
        self._close_ring(result)

    def _close_ring(self, result: ActionResult) -> None:
        if not self._animate or not self.isVisible() or result.errors or result.cancelled:
            self._conclude(result)
            return
        self.work, self._ready = None, result
        self._closing_ring = (0, self._progress_seen)
        self._count_of = (self._count_of[1], self._count_of[1])
        self._clock.start()

    def _conclude(self, result: ActionResult) -> None:
        self.work = self._ready = None
        self.result = result
        self.state = "end"
        outputs = result.outputs
        listing = []
        if outputs:
            if len(outputs) == 1:
                listing.append(Action("open", "Open", "Opens the result", "fmt", "", icon="\ue8a7"))
            listing += [
                Action("folder", "Folder", "Shows it in File Explorer", "fmt", "", icon="\ue838"),
                Action("copy", "Copy", "To the clipboard, to paste it anywhere", "fmt", "", icon="\ue8c8"),
                Action("continue", "Continue", "Converts the result again", "tool", "", icon="\ue72a"),
            ]
            if self._savable():
                listing.append(Action("recipe", "Save recipe", "Repeats all these steps with a single slice", "recipe", "", icon="\ue74e"))
            listing += [
                Action("undo", "Undo", "Sends the result to the Recycle Bin; the original isn't touched", "creative", "", icon="\ue7a7"),
            ]
        if result.errors:
            listing.append(Action("retry", "Try again", "Retries what failed", "tool", "", icon="\ue72c"))
            listing.append(Action("another", "Another action", "Back to the wheel", "fmt", "", icon="\ue72b"))
        self._in_passing = self.config.wheel_closes and bool(outputs) and not result.errors
        self._final_actions = () if self._in_passing else tuple(listing)
        self._waits = 40 if self._in_passing else 0
        self.notice = f"Saved in {outputs[0][1].parent.name or outputs[0][1].parent}" if self._in_passing else ""
        if result.errors:
            source, reason = result.errors[0]
            remainder = f" (and {len(result.errors) - 1} more)" if len(result.errors) > 1 else ""
            self.notice = f"{source.name}: {reason}{remainder}"
        self._clear_highlight()
        self._point_at(QPointF(self.mapFromGlobal(QCursor.pos())))
        self._entry = 0.6 if self._animate else 1.0
        self._closing.start(20_000 if result.errors else 1600 if self._in_passing else 6000)
        self._clock.start()
        self.update()

    def _savable(self) -> bool:
        known = [r["steps"] for r in self.config.recipes]
        new_one = len(self._chain) > 1 or (self._last is not None and self._last[0].id == "phrase")
        by_hand = any(p["action"].startswith("ed-") for p in self._chain)
        return new_one and not by_hand and len(self._chain) <= recipes.MAX_STEPS and self._chain not in known

    def _save_recipe(self) -> None:
        actions = [p["label"] or p["action"].rpartition("-")[2].upper() for p in self._chain]
        base = " + ".join(actions)[:28].strip(" +") or "Recipe"
        name, n = base, 2
        while any(r["name"] == name for r in self.config.recipes):
            name, n = f"{base} {n}", n + 1
        self.config.recipes.append(recipes.new_one(name, list(self._chain), self._sample))
        self.config_changed.emit()
        self._final_actions = tuple(a for a in self._final_actions if a.id != "recipe")
        self._clear_highlight()
        self._notify(f"Saved as “{name}”. Rename it in Recipes.")
        self._closing.start(6000)

    def _final_action(self, which: str) -> None:
        paths = [s for _, s in self.result.outputs if s.exists()]
        if which in ("retry", "another") and self._fetching:
            after = self._after_fetch
            self.open_item([], remotes=self._fetching)
            if which == "retry":
                self._bring(after)
            return
        if which in ("retry", "another"):
            failed = [o for o, _ in self.result.errors] or self.paths
            last = self._last
            if last and last[0].merges:
                failed = self.paths
            if self.open_item(failed) and which == "retry" and last:
                self.run_action(*last)
            return
        if not paths:
            self._notify("The result is no longer there.")
            return
        if which == "open":
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(paths[0])))
            self.close_it()
        elif which == "folder":
            explorer = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "explorer.exe"
            subprocess.Popen(f'"{explorer}" /select,"{paths[0]}"')
            self.close_it()
        elif which == "copy":
            QGuiApplication.clipboard().setMimeData(self._data(paths))
            self._notify("Copied. Paste it with Ctrl+V.")
        elif which == "continue":
            self._following = True
            self.open_item(paths)
        elif which == "recipe":
            self._save_recipe()
        elif which == "undo":
            remaining = [r for r in paths if not self._to_recycle_bin(r)]
            if remaining:
                self._notify(f"Couldn't delete {remaining[0].name}: it may be open in another program.")
                return
            self.result.outputs.clear()
            self._final_actions = ()
            self._clear_highlight()
            self.update()
            self._closing.start(1200)

    @staticmethod
    def _to_recycle_bin(path: Path) -> bool:
        good = QFile.moveToTrash(str(path))
        return good[0] if isinstance(good, tuple) else good

    @staticmethod
    def _data(paths: list[Path]) -> QMimeData:
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(r)) for r in paths])
        return data

    def _notify(self, text: str) -> None:
        self.notice = text
        if text:
            self._clear_notice.start()
        self.update()

    def _pin(self, slice_index: int) -> None:
        actions = self.action_list
        if self.state != "choose" or not 0 <= slice_index < len(actions) or actions[slice_index] is _MORE:
            return
        action = actions[slice_index]
        if action.id == "typing":
            return
        listing = self.config.wheel_pinned.setdefault(common_family(self.paths), [])
        if action.id in listing:
            listing.remove(action.id)
            text = f"{name(action)} is no longer in Favorites."
        else:
            listing.append(action.id)
            text = f"{name(action)} is now in Favorites."
        self.config_changed.emit()
        title = self.pages[self.page].title if self.page >= 0 else ""
        self._sort_out()
        self.page = next((i for i, p in enumerate(self.pages) if p.title == title), -1 if len(self.pages) > 1 else 0)
        self.batch_index = 0
        self._clear_highlight()
        self._notify(text)

    def _repeatable(self) -> tuple[Action, Variant | None] | None:
        saved_one = self.config.wheel_last.get(common_family(self.paths), "") if self.paths else ""
        identifier, _, label = saved_one.partition("|")
        for page in self.pages:
            for action in page.actions:
                if action.id == identifier:
                    return action, next((v for v in action.variants if v.label == label), None)
        return None

    def dragEnterEvent(self, event) -> None:
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        remotes = [] if paths else web.detect(event.mimeData())
        if event.source() is self or not (paths or remotes) or self.state == "work":
            event.ignore()
            if self.state == "probe":
                self.close_it()
            return
        if self.state != "choose" or not self._dragging:
            point = QCursor.pos() if self.state == "probe" else None
            if not self.open_item(paths, point, with_focus=False, remotes=remotes):
                event.ignore()
                return
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def dragMoveEvent(self, event) -> None:
        self._point_at(event.position())
        if self.highlight >= 0 or self.in_center or self.topic_highlight >= 0:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragLeaveEvent(self, _event) -> None:
        self._pass_on.stop()
        self._paused.stop()
        self.highlight = self.variant = self.topic_highlight = -1
        self.in_center = False
        self._clock.start()
        self.update()

    def dropEvent(self, event) -> None:
        self._point_at(event.position())
        self._dragging = False
        self._pass_on.stop()
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self._paused.stop()
        slice_index, variant, theme = self.highlight, self.variant, self.topic_highlight
        more = slice_index >= 0 and self.page >= 0 and (self.action_list[slice_index] is _MORE or self._accidental(event.position()))
        if self._remotes and (slice_index >= 0 or self.in_center or theme >= 0):
            web.read_contents(event.mimeData(), self._remotes)
        if theme >= 0 or more:
            title = self.pages[theme if theme >= 0 else self.page].title
            QTimer.singleShot(0, lambda: self._stay(title))
        elif slice_index >= 0:
            QTimer.singleShot(0, lambda: self._choose(slice_index, variant))
        elif self.in_center:
            QTimer.singleShot(0, self._stay)
        else:
            QTimer.singleShot(0, self.close_it)

    def _stay(self, title: str = "") -> None:
        if self._remotes:
            self._bring(lambda: self.open_item(self.paths) and title and self._go_to(title))
            return
        if title:
            self._go_to(title)
        self.activateWindow()
        self.setFocus()
        self._closing.start(45_000)
        self.update()

    def _go_to(self, title: str) -> None:
        self.open_topic(next((i for i, p in enumerate(self.pages) if p.title == title), -1))

    def mouseMoveEvent(self, event) -> None:
        point = event.position()
        if self._pressed is not None and self.state == "end" and event.buttons() & Qt.MouseButton.LeftButton:
            if (point - self._pressed).manhattanLength() > 10:
                self._pressed = None
                paths = [s for _, s in self.result.outputs if s.exists()]
                if paths:
                    self._closing.stop()
                    drag = QDrag(self)
                    drag.setMimeData(self._data(paths))
                    if drag.exec(Qt.DropAction.CopyAction) != Qt.DropAction.IgnoreAction:
                        self.close_it()
                    else:
                        self._closing.start(6000)
                return
        self._point_at(point)
        active = self.highlight >= 0 or self.in_center or self.topic_highlight >= 0
        self.setCursor(Qt.CursorShape.PointingHandCursor if active else Qt.CursorShape.ArrowCursor)

    def leaveEvent(self, _event) -> None:
        if not self._dragging:
            self._point_at(QPointF(-1000, -1000))

    def mousePressEvent(self, event) -> None:
        self._point_at(event.position())
        if event.button() == Qt.MouseButton.LeftButton and self.in_center:
            self._pressed = event.position()

    def mouseReleaseEvent(self, event) -> None:
        self._point_at(event.position())
        if event.button() == Qt.MouseButton.RightButton:
            self._pin(self.highlight)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        in_center, self._pressed = self._pressed is not None and self.in_center, None
        if self._accidental(event.position()):
            return
        if in_center:
            if self.state == "work":
                self.cancel()
            elif self.state == "choose":
                if self.filter_text:
                    self._filter_by("")
                elif not self.go_back() and not self._remotes:
                    paths = list(self.paths)
                    self._acted = True
                    self.close_it()
                    self.open_window.emit(paths)
            elif self.state == "end":
                self._final_action("open" if self.result.outputs else "another")
        elif self.topic_highlight >= 0:
            self.open_topic(self.topic_highlight)
        elif self.highlight >= 0:
            self._choose(self.highlight, self.variant)
        elif self.state != "work":
            self.close_it()

    def wheelEvent(self, event) -> None:
        if event.angleDelta().y():
            self.turn_page(-1 if event.angleDelta().y() > 0 else 1)

    def event(self, event) -> bool:
        if self._fading and event.type() in _INPUT:
            event.ignore()
            return True
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self.turn_page(1 if event.key() == Qt.Key.Key_Tab else -1)
            return True
        if event.type() == QEvent.Type.WindowDeactivate and not self._dragging and self.state in ("choose", "end"):
            if not self.result.errors or self.state == "choose":
                QTimer.singleShot(0, self._close_if_unfocused)
        return super().event(event)

    def nativeEvent(self, _kind, message):
        if self._handle and self.state in ("choose", "end") and not self._dragging and click_outside(int(message), self._handle):
            QTimer.singleShot(0, self.close_it)
        return False, 0

    def _close_if_unfocused(self) -> None:
        if not self.isActiveWindow() and not self._dragging and QGuiApplication.mouseButtons() == Qt.MouseButton.NoButton:
            self.close_it()

    def keyPressEvent(self, event) -> None:
        key_name, text = event.key(), event.text()
        n = len(self.action_list)
        if key_name == Qt.Key.Key_Escape:
            if self.filter_text:
                self._filter_by("")
            elif self.state == "work":
                self.cancel()
            elif not self.go_back():
                self.close_it()
        elif self.state == "work":
            return
        elif self.seeing_topics and key_name in (Qt.Key.Key_Right, Qt.Key.Key_Left):
            step = 1 if key_name == Qt.Key.Key_Right else -1
            self.topic_highlight = (self.topic_highlight + step) % len(self.pages) if self.topic_highlight >= 0 else 0
            self._clock.start()
            self.update()
        elif self.seeing_topics and self.topic_highlight >= 0 and key_name in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.open_topic(self.topic_highlight)
            self.highlight = 0
        elif self.seeing_topics and text.isdigit() and 1 <= int(text) <= len(self.pages):
            self.open_topic(int(text) - 1)
        elif not n and not self.seeing_topics and key_name != Qt.Key.Key_Backspace:
            return
        elif n and key_name in (Qt.Key.Key_Right, Qt.Key.Key_Left):
            step = 1 if key_name == Qt.Key.Key_Right else -1
            if self.variant >= 0:
                self.variant = (self.variant + step) % len(self.action_list[self.highlight].variants)
            else:
                self.highlight = (self.highlight + step) % n if self.highlight >= 0 else 0
                self._variants_slice = self.highlight if self.action_list[self.highlight].variants else -1
            self._clock.start()
            self.update()
        elif key_name in (Qt.Key.Key_Up, Qt.Key.Key_Down) and self.highlight >= 0:
            self.variant = 0 if key_name == Qt.Key.Key_Up and self.action_list[self.highlight].variants else -1
            self.update()
        elif key_name in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.highlight >= 0:
                self._choose(self.highlight, self.variant)
            elif self.filter_text or self.state == "end":
                self._choose(0)
            elif repeat := self._repeatable():
                self.run_action(*repeat)
        elif key_name == Qt.Key.Key_Backspace:
            self._filter_by(self.filter_text[:-1])
        elif not self.filter_text and text.isdigit() and 1 <= int(text) <= n:
            self._choose(int(text) - 1)
        elif self.state == "choose" and text and text.isprintable() and (text.strip() or self.filter_text):
            self._closing.start(45_000)
            self._filter_by(self.filter_text + text)

    def _filter_by(self, text: str) -> None:
        lit = self._glows[0] if self.filter_text and self.highlight == 0 and self._glows else 0.0
        self.filter_text = text
        self._clear_highlight()
        if text and self.action_list:
            self.highlight = 0
            self._glows[0] = lit
            self._variants_slice = 0 if self.action_list[0].variants else -1
        self._clock.start()
        self.update()

    def _frame_box(self) -> None:
        def zoom_in(value: float, meta: float, speed: float) -> float:
            if not self._animate:
                return meta
            new_item = value + (meta - value) * speed
            return meta if abs(meta - new_item) < 0.004 else new_item

        before = (self._entry, self._opening, self._variant_glow, tuple(self._glows), tuple(self._topic_glows))
        self._entry = zoom_in(self._entry, 1.0, 0.3)
        self._opening = zoom_in(self._opening, 1.0, 0.3)
        self._topic_glows = [zoom_in(b, float(i == self.topic_highlight), 0.35) for i, b in enumerate(self._topic_glows)]
        self._variant_glow = zoom_in(self._variant_glow, float(self._variants_slice >= 0), 0.35)
        self._glows = [zoom_in(b, float(i == self.highlight), 0.35) for i, b in enumerate(self._glows)]
        if self.state == "work" and self._ready is not None:
            frame, since = self._closing_ring
            self._closing_ring = (frame + 1, since)
            self._progress_seen = since + (1 - since) * min(1.0, frame / RING_FRAMES)
            if frame >= RING_FRAMES + 4:
                self._conclude(self._ready)
        elif self.state == "work":
            self._progress_seen += (self._progress - self._progress_seen) * 0.2
            self._phase = (self._phase + 5) % 360
        elif before == (self._entry, self._opening, self._variant_glow, tuple(self._glows), tuple(self._topic_glows)):
            self._clock.stop()
        self.update()

    def _letter(self, size_value: float, bold_text: bool = False) -> QFont:
        font = QFont()
        font.setFamilies(["Segoe UI Variable Text", "Segoe UI"])
        font.setPixelSize(round(size_value))
        font.setWeight(QFont.Weight.DemiBold if bold_text else QFont.Weight.Normal)
        return font

    def _icon(self, size_value: int) -> QFont:
        font = QFont(self._icon_font)
        font.setPixelSize(size_value)
        return font

    def _write(self, p: QPainter, x: float, y: float, text: str, font: QFont, color: QColor, width: float) -> None:
        font = QFont(font)
        while QFontMetricsF(font).horizontalAdvance(text) > width and font.pixelSize() > 11:
            font.setPixelSize(font.pixelSize() - 1)
        text = QFontMetricsF(font).elidedText(text, Qt.TextElideMode.ElideMiddle, width + 1)
        p.setFont(font)
        p.setPen(color)
        p.drawText(QRectF(x - width / 2 - 10, y - 20, width + 20, 40), Qt.AlignmentFlag.AlignCenter, text)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.scale(self.scale, self.scale)
        p.translate(CENTER, CENTER)
        radius = CENTER if self.state == "probe" else R_VAR_OUTER + 6 if self.state != "work" else R_CENTER
        p.setBrush(QColor(0, 0, 0, 1))
        p.drawEllipse(QPointF(0, 0), radius, radius)
        if self.state in ("probe", "hidden"):
            return
        scale = 0.86 + 0.14 * self._entry
        p.save()
        p.scale(scale, scale)
        p.setOpacity(self._entry)
        self._paint_all(p)
        p.restore()
        self._paint_footer(p, self._theme())

    def _paint_all(self, p: QPainter) -> None:
        theme, fill_brush = self._theme(), self._fill_brush()
        if self.state == "work":
            self._paint_progress(p, theme, fill_brush)
        elif self.seeing_topics:
            self._paint_topics(p, theme, fill_brush)
        else:
            self._paint_options(p, theme, fill_brush)
            self._paint_variants(p, theme, fill_brush)
            self._shadow(p, R_DISC)
            p.setPen(QPen(theme["border"], 1))
            p.setBrush(fill_brush)
            p.drawEllipse(QPointF(0, 0), R_DISC, R_DISC)
            if self._with_ring:
                self._paint_ring(p, theme)
        self._paint_center(p, theme, fill_brush)

    def _shadow(self, p: QPainter, radius: float) -> None:
        p.setBrush(Qt.BrushStyle.NoBrush)
        for i in range(7):
            p.setPen(QPen(QColor(0, 0, 0, 20 - i * 3 if i < 6 else 2), 2))
            p.drawEllipse(QPointF(0, 2), radius + i * 2, radius + i * 2)
        p.setPen(Qt.PenStyle.NoPen)

    def _paint_piece(self, p: QPainter, theme: dict[str, QColor], fill_brush: QBrush, route: QPainterPath, glow: float) -> QColor:
        p.setBrush(Qt.BrushStyle.NoBrush)
        for thickness, alpha in ((9, 10), (5, 18), (3, 26)):
            p.setPen(QPen(QColor(0, 0, 0, alpha), thickness))
            p.drawPath(route)
        p.setPen(QPen(theme["border"], 1))
        p.setBrush(fill_brush)
        p.drawPath(route)
        if glow > 0.01:
            color = QColor(theme["accent"])
            color.setAlphaF(glow)
            p.setPen(QPen(color, 1))
            p.setBrush(color)
            p.drawPath(route)
        return theme["on_accent"] if glow > 0.5 else theme["text"]

    def _paint_topics(self, p: QPainter, theme: dict[str, QColor], fill_brush: QBrush) -> None:
        step = self._topic_step
        for i, page in enumerate(self.pages):
            glow = self._topic_glows[i] if i < len(self._topic_glows) else 0.0
            route = piece(R_TOPICS, R_OUTER - 6 + 6 * glow, (i - 0.5) * step, (i + 0.5) * step)
            color = self._paint_piece(p, theme, fill_brush, route, glow)
            c = _point(145 + 3 * glow, i * step)
            self._write(p, c.x(), c.y() - 7, page.title, self._letter(17, True), color, min(100, 260 * math.sin(math.radians(min(90, step / 2)))))
            self._write(p, c.x(), c.y() + 13, str(len(page.actions)), self._letter(12), color if glow > 0.5 else theme["soft"], 60)

    def _paint_ring(self, p: QPainter, theme: dict[str, QColor]) -> None:
        step = self._topic_step
        box = QRectF(-R_RING, -R_RING, R_RING * 2, R_RING * 2)
        for i in range(len(self.pages)):
            glow = self._topic_glows[i] if i < len(self._topic_glows) else 0.0
            is_open = i == self.page
            thickness = 14 if is_open else 7 + 6 * glow
            margin = math.degrees((thickness / 2 + 4) / R_RING)
            color = theme["accent"] if is_open else theme["rim"] if glow < 0.4 else theme["text"]
            p.setPen(QPen(color, thickness, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(box, round((90 - (i - 0.5) * step - margin) * 16), round(-(step - 2 * margin) * 16))

    def _paint_options(self, p: QPainter, theme: dict[str, QColor], fill_brush: QBrush) -> None:
        actions = self.action_list
        if self.state == "end" and not actions:
            return
        if not actions:
            self._paint_piece(p, theme, fill_brush, piece(R_INNER, R_OUTER - 40, -60, 60), 0)
            self._write(p, 0, -(R_INNER + R_OUTER - 40) / 2, "No results", self._letter(15), theme["soft"], 160)
        pinned = self.config.wheel_pinned.get(common_family(self.paths), []) if self.state == "choose" else []
        base = p.opacity()
        axis = self.page * self._topic_step if self._with_ring else 0
        p.setOpacity(base * self._opening)
        for i, action in enumerate(actions):
            a, b = (axis + (x - axis) * (0.55 + 0.45 * self._opening) for x in self._angles(i))
            glow = self._glows[i] if i < len(self._glows) else 0.0
            inside = R_INNER - 26 * (1 - self._opening)
            color = self._paint_piece(p, theme, fill_brush, piece(inside, inside + R_OUTER - R_INNER + 6 * glow, a, b), glow)
            rt = inside + (R_OUTER - R_INNER) / 2 + 4 + 3 * glow
            c = _point(rt, (a + b) / 2)
            x, y = c.x(), c.y()
            width = min(96.0, 2 * rt * math.sin(math.radians((b - a) / 2)) - 12)
            if action.engine_missing and glow <= 0.5:
                color = theme["soft"]
            icon = "\ue896" if action.engine_missing else action.icon
            if icon and self._icon_font:
                p.setFont(self._icon(20))
                p.setPen(color if glow > 0.5 or action.engine_missing else theme["accent"])
                p.drawText(QRectF(x - 20, y - 31, 40, 30), Qt.AlignmentFlag.AlignCenter, icon)
                self._write_split(p, x, y + 11, name(action), color, width)
            else:
                self._write(p, x, y, name(action), self._letter(16, True), color, width)
            if action.id in pinned:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(color if glow > 0.5 else theme["accent"])
                p.drawEllipse(_point(inside + 13, (a + b) / 2), 3, 3)
        p.setOpacity(base)

    def _write_split(self, p: QPainter, x: float, y: float, text: str, color: QColor, width: float) -> None:
        letter = self._letter(13, True)
        before, _, after = text.partition(" ")
        if not after or QFontMetricsF(letter).horizontalAdvance(text) <= width:
            self._write(p, x, y, text, letter, color, width)
        else:
            self._write(p, x, y - 1, before, letter, color, width)
            self._write(p, x, y + 14, after, letter, color, width)

    def _paint_variants(self, p: QPainter, theme: dict[str, QColor], fill_brush: QBrush) -> None:
        if self._variant_glow <= 0.01 or not 0 <= self._variants_slice < len(self.action_list):
            return
        action = self.action_list[self._variants_slice]
        base = p.opacity()
        p.setOpacity(base * self._variant_glow)
        advance = (1 - self._variant_glow) * -14
        for k, (a, b) in enumerate(self._variant_angles()):
            color = self._paint_piece(p, theme, fill_brush, piece(R_VAR_INNER + advance, R_VAR_OUTER + advance, a, b, 5, 7), float(k == self.variant))
            c = _point((R_VAR_INNER + R_VAR_OUTER) / 2 + advance, (a + b) / 2)
            x, y, text = c.x(), c.y(), action.variants[k].label
            parts = text.rsplit(" ", 1)
            if len(parts) == 1 or len("".join(parts)) <= 7:
                self._write(p, x, y, text, self._letter(12, True), color, 80)
            else:
                if len(parts[0].split()) > 1:
                    parts = text.split(" ", 1)
                self._write(p, x, y - 8, parts[0], self._letter(13, True), color, 82)
                self._write(p, x, y + 8, parts[1], self._letter(12), color, 82)
        p.setOpacity(base)

    def _paint_progress(self, p: QPainter, theme: dict[str, QColor], fill_brush: QBrush) -> None:
        self._shadow(p, R_DISC + 6)
        p.setPen(QPen(theme["border"], 1))
        p.setBrush(fill_brush)
        p.drawEllipse(QPointF(0, 0), R_DISC + 6, R_DISC + 6)
        p.setBrush(Qt.BrushStyle.NoBrush)
        box = QRectF(-R_RING - 3, -R_RING - 3, (R_RING + 3) * 2, (R_RING + 3) * 2)
        p.setPen(QPen(theme["track"], 12))
        p.drawEllipse(box)
        p.setPen(QPen(theme["accent"], 12, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if self._progress_seen > 0.01:
            p.drawArc(box, 90 * 16, round(-self._progress_seen * 360 * 16))
        else:
            p.drawArc(box, round((90 - self._phase) * 16), -70 * 16)

    def _paint_center(self, p: QPainter, theme: dict[str, QColor], fill_brush: QBrush) -> None:
        vivid = self.in_center and not self._dragging
        if self.seeing_topics:
            p.setPen(QPen(theme["border"], 1))
            p.setBrush(fill_brush)
            p.drawEllipse(QPointF(0, 0), R_CENTER, R_CENTER)
        if vivid:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme["track"])
            p.drawEllipse(QPointF(0, 0), R_CENTER - 1, R_CENTER - 1)
        width = R_CENTER * 1.6
        if self.state == "work":
            done_count, total = self._count_of
            top = f"{self._progress_seen:.0%}" if self._progress_seen > 0.01 else "…"
            self._write(p, 0, -12, top, self._letter(28, True), theme["text"], width)
            middle = f"↓ {self._downloading}" if self._downloading else "First time, a minute" if self._first_run else f"{done_count} of {total}" if total > 1 else self._name()
            self._write(p, 0, 13, middle, self._letter(12), theme["soft"], width)
            self._write(p, 0, 34, "Cancel", self._letter(12, True), theme["bad"] if self.in_center else theme["soft"], width)
            return
        if self.state == "end":
            good = bool(self.result.outputs) or not (self.result.errors or self.result.cancelled)
            if self._icon_font:
                p.setFont(self._icon(24))
                p.setPen(theme["good"] if good else theme["bad"])
                p.drawText(QRectF(-20, -48, 40, 34), Qt.AlignmentFlag.AlignCenter, "\ue73e" if good else "\ue711")
            self._write(p, 0, -2, self._result_name(), self._letter(13, True), theme["text"], width)
            self._write(p, 0, 17, self._summary(), self._letter(12), theme["soft"], width)
            if self.result.outputs and not self._in_passing:
                self._write(p, 0, 37, "Drag me", self._letter(11), theme["soft"], width * 0.8)
            return
        if self.filter_text:
            self._write(p, 0, -15, self._name(), self._letter(13), theme["soft"], width)
            parts, line = [], ""
            for word in self.filter_text.split(" "):
                joins = f"{line} {word}" if line else word
                if line and QFontMetricsF(self._letter(13, True)).horizontalAdvance(joins) > width:
                    parts.append(line)
                    joins = word
                line = joins
            parts = [*parts, line][-3:]
            for i, part in enumerate(parts):
                self._write(p, 0, 8 + i * 16, part, self._letter(13, True), theme["accent"], width)
            return
        if self._with_ring:
            other = 0 <= self.topic_highlight != self.page
            if vivid:
                title, below = "Back", "to all topics"
            else:
                title, below = self.pages[self.topic_highlight if other else self.page].title, "Go here" if other else self._name()
            self._write(p, 0, -6, title, self._letter(18, True), theme["text"], width)
            self._write(p, 0, 16, below, self._letter(12), theme["soft"], width)
            return
        self._write(p, 0, -6 if not vivid else -14, self._name(), self._letter(15, True), theme["text"], width)
        if vivid and not self._remotes:
            self._write(p, 0, 8, "Open in", self._letter(12), theme["accent"], width)
            self._write(p, 0, 24, "Alidade", self._letter(12, True), theme["accent"], width)
        else:
            self._write(p, 0, 16, self._weight(), self._letter(12), theme["soft"], width)

    def _weight(self) -> str:
        try:
            return _readable(sum(_size_value(r) for r in self.paths))
        except OSError:
            return ""

    def _name(self) -> str:
        return self.paths[0].name if len(self.paths) == 1 else f"{len(self.paths)} files"

    def _result_name(self) -> str:
        outputs = self.result.outputs
        if not outputs:
            return "Canceled" if self.result.cancelled else "It didn't work" if self.result.errors else "In the Recycle Bin"
        return outputs[0][1].name if len(outputs) == 1 else f"{len(outputs)} files"

    def _summary(self) -> str:
        outputs = [(o, s) for o, s in self.result.outputs if s.exists()]
        if not outputs:
            return ""
        try:
            after = sum(_size_value(s) for _, s in outputs)
            action = self._last[0] if self._last else None
            before = sum(_size_value(o) for o in (self.paths if action and action.merges else [o for o, _ in outputs]))
        except OSError:
            return ""
        text = _readable(after)
        if before and after < before and action and action.group != "creative":
            text += f"  −{1 - after / before:.0%}"
        return text

    def _paint_footer(self, p: QPainter, theme: dict[str, QColor]) -> None:
        text, error = self.notice, bool(self.notice) and self.state == "end" and bool(self.result.errors)
        actions = self.action_list
        if 0 <= self.highlight < len(actions):
            action = actions[self.highlight]
            text = action.detail
            if action.engine_missing:
                from ..engines import download_size

                how_much = download_size(action.engine)
                text = (f"{action.detail}. The first time it downloads {how_much}: click to start" if how_much else
                         f"{action.detail}. It needs an engine you don't have yet: click to add it")
            error = False
        elif 0 <= self.topic_highlight < len(self.pages):
            options = [name(a) for a in self.pages[self.topic_highlight].actions]
            text = ", ".join(options[:5]) + (f" and {len(options) - 5} more" if len(options) > 5 else "")
        elif self.state == "work" and self._downloading:
            installs = self._last is not None and self._last[0].engine_missing
            text = f"Installing {self._downloading}, only this once. Your file is next." if installs else f"Downloading {self._downloading}"
        elif not text and self.state == "choose":
            if self._dragging:
                text = "Drop it in the center to choose at your own pace" if self.in_center else ""
            elif self._with_ring:
                text = "Click the center or press Esc to go back"
            elif self._missing:
                text = f"Alidade can't convert {self._missing} yet, but it can do this"
            elif repeat := self._repeatable():
                variant = f" · {repeat[1].label}" if repeat[1] else ""
                text = f"Enter repeats {name(repeat[0])}{variant}, or type what you want"
            else:
                text = f"Type what you want: “{EXAMPLES.get(common_family(self.paths), 'as PDF')}”"
        if not text:
            return
        font = self._letter(13)
        metric = QFontMetricsF(font)
        box = metric.boundingRect(QRectF(0, 0, 400, 90), int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignCenter), text)
        height = min(78.0, box.height()) + 14
        width = box.width() + 30
        y = R_OUTER + 16
        if self._variants_slice >= 0 and self._variant_glow > 0.05:
            y = R_VAR_OUTER + 10
        frame = QRectF(-width / 2, min(y, CENTER - height - 2), width, height)
        p.setOpacity(self._entry)
        p.setPen(QPen(theme["bad"] if error else theme["border"], 1))
        p.setBrush(theme["background"])
        p.drawRoundedRect(frame, 12, 12)
        p.setFont(font)
        p.setPen(theme["text"])
        p.drawText(frame.adjusted(12, 5, -12, -5), int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignCenter), text)
