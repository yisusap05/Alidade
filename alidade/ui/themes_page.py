from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QButtonGroup, QHBoxLayout, QSlider, QVBoxLayout, QWidget

from ..config import SIZES
from .controls import Scroll
from . import motion, themes
from .widgets import Flow, Switch, label, font, paint_background


class Sample(QAbstractButton):
    WIDTH, HEIGHT, SCALE = 214, 176, 1.12

    def __init__(self, theme: themes.Theme, wheel_steps: bool) -> None:
        super().__init__()
        self.theme, self.wheel_steps = theme, wheel_steps
        self.setCheckable(True)
        self.setFixedSize(round(self.WIDTH * self.SCALE), round(self.HEIGHT * self.SCALE))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"{theme.name}, {'wheel' if wheel_steps else 'app'}")

    def paintEvent(self, _event) -> None:
        here, t = themes.current(), self.theme
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(self.SCALE, self.SCALE)
        box = QRectF(7, 7, self.WIDTH - 14, 124)
        route = QPainterPath()
        route.addRoundedRect(box, 6, 6)
        p.save()
        p.setClipPath(route)
        paint_background(p, box, t)
        p.translate(box.topLeft())
        (self._wheel_steps if self.wheel_steps else self._main_window)(p, t)
        p.restore()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(here.line), 1))
        p.drawPath(route)
        if self.isChecked() or self.hasFocus() or self.underMouse():
            p.setPen(QPen(QColor(here.accent if self.isChecked() or self.hasFocus() else here.soft), 2 if self.isChecked() else 1.2))
            p.drawRoundedRect(box.adjusted(-5, -5, 5, 5), 9, 9)
        p.setFont(font(14))
        p.setPen(QColor(here.accent if self.isChecked() else here.text))
        footer = QRectF(8, 142, self.WIDTH - 16, 24)
        p.drawText(footer, int(Qt.AlignmentFlag.AlignVCenter), t.name)
        if self.isChecked():
            p.setFont(font(12))
            p.drawText(footer, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight), "In use")

    @staticmethod
    def _main_window(p: QPainter, t: themes.Theme) -> None:
        def frame_box(x: float, y: float, width: float, height: float, fill_brush: QColor, line: str = "") -> None:
            p.setPen(QPen(QColor(line), 0.8) if line else Qt.PenStyle.NoPen)
            p.setBrush(fill_brush)
            radius = min(5, t.radius / 2)
            p.drawRoundedRect(QRectF(x, y, width, height), radius, radius)

        panel = QColor(themes.blend(t.background, "#000000", 0.25) if t.glass else t.panel)
        if t.glass:
            panel.setAlpha(140)
        for measurements_list in ((7, 6, 186, 10), (7, 20, 26, 74), (7, 98, 126, 19), (139, 20, 54, 97)):
            frame_box(*measurements_list, panel, t.line)
        for i in range(4):
            paper = QColor("#ffffff")
            paper.setAlpha(255 if i == 0 else 160)
            frame_box(12, 25 + i * 17, 16, 12, paper)
        frame_box(41, 25, 90, 64, QColor("#fbfaf6"))
        p.setPen(QPen(QColor("#5a5a5a"), 1.2))
        p.drawLine(48, 48, 124, 48)
        for x in (56, 76, 96, 116):
            p.drawLine(x, 48, x, 74)
        accent = QColor(t.accent)
        frame_box(144, 26, 20, 9, accent)
        frame_box(168, 26, 20, 9, QColor(0, 0, 0, 0), t.accent)
        for i in range(4):
            p.setPen(QPen(QColor(t.soft), 1.4))
            p.drawLine(QPointF(144, 48 + i * 11), QPointF(144 + (26, 32, 20, 28)[i], 48 + i * 11))
        frame_box(144, 101, 44, 11, accent)

    @staticmethod
    def _wheel_steps(p: QPainter, t: themes.Theme) -> None:
        from .wheel import piece

        p.translate(100, 104)
        p.scale(0.44, 0.44)
        for i in range(6):
            background = QColor(themes.blend(t.panel, t.height, 0.6))
            if t.glass:
                background.setAlpha(150)
            p.setBrush(QColor(t.accent) if i == 1 else background)
            p.setPen(QPen(QColor(t.line), 2))
            p.drawPath(piece(104, 208, -90 + i * 30, -60 + i * 30))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for i in range(4):
            tone = QColor(t.accent if i == 0 else themes.blend(t.panel, t.soft, 0.42))
            p.setPen(QPen(tone, 15 if i == 0 else 8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(QRectF(-82, -82, 164, 164), round((172 - i * 45) * 16), -30 * 16)


class Color(QAbstractButton):
    def __init__(self, name: str, color: str) -> None:
        super().__init__()
        self.color = color
        self.setCheckable(True)
        self.setFixedSize(34, 34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(name)
        self.setAccessibleName(f"Accent color: {name}")

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self.color))
        p.drawEllipse(QPointF(17, 17), 11, 11)
        if self.isChecked() or self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(themes.current().text), 1.4))
            p.drawEllipse(QPointF(17, 17), 15, 15)


class ThemesPage(QWidget):
    wheel_changed = Signal()

    def __init__(self, main_window) -> None:
        super().__init__()
        self.main_window, self.config = main_window, main_window.config
        outside = QVBoxLayout(self)
        outside.setContentsMargins(0, 0, 0, 0)
        area_rect = Scroll()
        area_rect.setWidgetResizable(True)
        area_rect.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inside = QWidget()
        box = QVBoxLayout(inside)
        box.setContentsMargins(38, 28, 30, 28)
        box.setSpacing(12)
        area_rect.setWidget(inside)
        outside.addWidget(area_rect)

        row = QHBoxLayout()
        row.addWidget(label("App", "pageTitle"), 1)
        row.addWidget(label("Accent color", wrap=False))
        self.colors = QButtonGroup(self)
        for key, (name, color) in (("", ("From the theme", themes.THEMES.get(self.config.theme, themes.THEMES["gold"]).accent)), *themes.ACCENTS.items()):
            button = Color(name, color)
            button.setProperty("key", key)
            button.setChecked(key == (self.config.accent if self.config.accent in themes.ACCENTS else ""))
            self.colors.addButton(button)
            row.addWidget(button)
        self.colors.buttonClicked.connect(lambda b: self._app(accent=b.property("key")))
        box.addLayout(row)
        self.of_app = self._samples(box, False)
        self.of_app.buttonClicked.connect(lambda b: self._app(theme=b.theme.id))
        box.addSpacing(18)

        row = QHBoxLayout()
        row.addWidget(label("Wheel", "pageTitle"), 1)
        row.addWidget(label("Same as the app", wrap=False))
        self.same = Switch(self.config.wheel_theme not in themes.THEMES)
        self.same.setAccessibleName("Wheel: same theme as the app")
        self.same.toggled.connect(lambda on: self._wheel_steps("" if on else themes.of_app(self.config).id))
        row.addWidget(self.same)
        box.addLayout(row)
        row = QHBoxLayout()
        row.setSpacing(14)
        self.size_value = self._slider(row, "Size", 0, len(SIZES) - 1, list(SIZES).index(self.config.wheel_size))
        self.size_value.setPageStep(1)
        self.size_value.valueChanged.connect(lambda v: self._save("wheel_size", list(SIZES)[v]))
        row.addSpacing(26)
        self.transparency = self._slider(row, "Transparency", 0, 60, self.config.wheel_transparency)
        self.transparency.valueChanged.connect(lambda v: self._save("wheel_transparency", v))
        row.addStretch(1)
        box.addLayout(row)
        self.of_wheel = self._samples(box, True)
        self.of_wheel.buttonClicked.connect(lambda b: self._wheel_steps(b.theme.id))
        box.addStretch(1)
        self._mark_it()

    def _samples(self, box: QVBoxLayout, wheel_steps: bool) -> QButtonGroup:
        group = QButtonGroup(self)
        gap = QWidget()
        flow = Flow(gap, 16)
        for theme in themes.THEMES.values():
            sample = Sample(theme, wheel_steps)
            group.addButton(sample)
            flow.addWidget(sample)
        box.addWidget(gap)
        return group

    def _slider(self, row: QHBoxLayout, name: str, start_at: int, until: int, value: int) -> QSlider:
        row.addWidget(label(name, wrap=False))
        output = QSlider(Qt.Orientation.Horizontal)
        output.setRange(start_at, until)
        output.setValue(value)
        output.setFixedWidth(190)
        output.setAccessibleName(f"Wheel: {name.lower()}")
        row.addWidget(output)
        return output

    def _save(self, name: str, value: object) -> None:
        setattr(self.config, name, value)
        self.main_window.save_config()

    def _app(self, **changes: str) -> None:
        for name, value in changes.items():
            setattr(self.config, name, value)
        self.main_window.save_config()
        with motion.swap(self.main_window, ms=motion.SLOW):
            self.main_window.apply_theme()
            self._mark_it()

    def _wheel_steps(self, theme: str) -> None:
        self._save("wheel_theme", theme)
        self._mark_it()

    def _mark_it(self) -> None:
        self.same.blockSignals(True)
        self.same.setChecked(self.config.wheel_theme not in themes.THEMES)
        self.same.blockSignals(False)
        for button in self.colors.buttons():
            if not button.property("key"):
                button.color = themes.THEMES.get(self.config.theme, themes.THEMES["gold"]).accent
        for group, used in ((self.of_app, themes.of_app(self.config).id), (self.of_wheel, themes.of_wheel(self.config).id)):
            for button in group.buttons():
                button.setChecked(button.theme.id == used)
        self.update()
