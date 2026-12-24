from functools import lru_cache
from pathlib import Path

from .themes import Theme, blend, rgba

_RESOURCES = (Path(__file__).resolve().parent.parent / "resources").as_posix()
LETTER = '"Segoe UI Variable Text", "Segoe UI"'
_TITLES = {True: '"Sitka Heading", "Sitka", "Georgia"', False: '"Segoe UI Variable Display", "Segoe UI"'}

_SHEET = """
QMainWindow, QWidget#content { background-color: @background; color: @text; }
QWidget { color: @text; font-family: @letter; font-size: 14px; }
QStackedWidget, QWidget#seeThrough { background: transparent; }

QLabel { background: transparent; }
QLabel#mark { font-family: @titles; font-size: 21px; font-weight: @weight; }
QLabel#pageTitle { font-family: @titles; font-size: 29px; font-weight: @weight; }
QLabel#sectionTitle { font-family: @titles; font-size: 20px; font-weight: @weight; }
QLabel#secondary { color: @soft; }
QLabel#emphasis { color: @accent; }
QLabel#group { color: @accent; font-family: @titles; font-size: 18px; font-weight: @weight; }
QLabel#error { color: @bad; }
QLabel#good { color: @good; }

QFrame#top { background: @veil; border: @border; @side_bottom border-radius: @round_text; }
QFrame#left { background: @veil; border: @border; @side_right border-radius: @round_text; }
QFrame#bottom { background: @veil; border: @border; @side_top border-radius: @round_text; }
QFrame#right { background: @veil; border: @border; @side_left border-radius: @round_text; }
QFrame#canvas { background: @canvas; border: none; border-radius: @round_text; }
QFrame#card { background-color: @card; border: 1px solid @line; border-radius: @radius; }
QFrame#rule { background: @line; border: none; max-height: 1px; min-height: 1px; }
QFrame#notice { background-color: @solid; border: 1px solid @accent; border-radius: @radius; }
QFrame#drawer { background-color: @solid; border: none; border-left: 1px solid @accent; }

QPushButton#section { background: transparent; border: none; border-bottom: 2px solid transparent; border-radius: 0; padding: 8px 2px 6px; font-size: 16px; color: @text; }
QPushButton#section:hover, QPushButton#section:checked { color: @accent; }
QPushButton#section:checked { @underlined }
QPushButton#section:focus { border-bottom: 2px solid @accent; }
QPushButton#nav { text-align: left; padding: 10px 12px; border: none; border-radius: @radius; background: transparent; font-size: 16px; }
QPushButton#nav:hover { background-color: @height; }
QPushButton#nav:checked { color: @accent; }
QPushButton#nav:focus { border: 1px solid @accent; padding: 9px 11px; }

QPushButton { background-color: @height; color: @text; border: 1px solid @line; border-radius: @radius; padding: 8px 14px; }
QPushButton:hover { background-color: @on_top; }
QPushButton:checked { background-color: @accent; border-color: @accent; color: @on_accent; }
QPushButton:focus { border: 1px solid @accent; }
QPushButton:disabled { color: @muted; background-color: transparent; }
QPushButton#primary { background-color: @accent; border: 1px solid @accent; color: @on_accent; font-weight: 600; }
QPushButton#primary:hover { background-color: @vivid; }
QPushButton#primary:focus { border: 2px solid @text; }
QPushButton#primary:disabled { background-color: @height; border-color: @line; color: @soft; }
QPushButton#bigButton { background-color: @accent; border: none; color: @on_accent; font-family: @titles; font-size: 18px; font-weight: @weight; padding: 14px; border-radius: @radius; }
QPushButton#bigButton:hover { background-color: @vivid; }
QPushButton#bigButton:focus { border: 2px solid @text; padding: 12px; }
QPushButton#bigButton:disabled { background-color: @height; color: @soft; }
QPushButton#fmt { text-align: left; font-size: 15px; font-weight: 600; padding: 11px 13px; background: @chip; }
QPushButton#fmt:hover { border-color: @accent; }
QPushButton#fmt:checked, QPushButton#chip:checked { background-color: @accent; border-color: @accent; color: @on_accent; }
QPushButton#chip { font-size: 15px; padding: 9px 15px; background: @chip; }
QPushButton#chip:hover { border-color: @accent; }
QPushButton#link { background: transparent; border: none; color: @accent; font-size: 15px; text-align: left; padding: 8px 0; }
QPushButton#link:hover { text-decoration: underline; }
QPushButton#link:focus { text-decoration: underline; }
QPushButton#danger { background-color: transparent; border: none; color: @soft; padding: 4px 8px; }
QPushButton#danger:hover, QPushButton#danger:focus { color: @bad; }

QLineEdit, QPlainTextEdit, QSpinBox, QComboBox {
    background-color: @field; border: 1px solid @line; border-radius: @radius; padding: 8px 10px; color: @text;
    selection-background-color: @accent; selection-color: @on_accent;
}
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QComboBox:focus { border-color: @accent; }
QLineEdit#search_box { background: transparent; border: none; border-bottom: 1px solid @accent; border-radius: 0; font-size: 17px; padding: 9px 0; }
QComboBox { combobox-popup: 0; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox::down-arrow { image: url("@resources/@arrow.png"); width: 12px; height: 12px; }
QComboBox QAbstractItemView { background-color: @solid; border: 1px solid @line; border-radius: @popup; padding: 4px; outline: none; selection-background-color: @height; selection-color: @text; color: @text; }
QComboBox QAbstractItemView::item { padding: 6px 8px; border-radius: 4px; }
QComboBox QAbstractItemView::item:selected { background: @picked; color: @text; }
QFrame#unfolded { background: transparent; border: none; }
QListWidget { background-color: transparent; border: none; outline: none; }
QListWidget#choosable::item { padding: 9px 10px; border-radius: @radius; }
QListWidget#choosable::item:selected { background: @accent; color: @on_accent; }
QTreeWidget { background: transparent; border: none; outline: none; }
QTreeWidget::item { padding: 4px 6px; border-bottom: 1px solid @line; }
QTreeWidget::item:selected { background: @height; color: @text; }
QTreeWidget QLineEdit { padding: 2px 6px; }
QTableWidget { background: transparent; border: none; outline: none; selection-background-color: @height; selection-color: @text; }
QTableWidget::item { padding: 6px 10px; border-bottom: 1px solid @line; }
QTableWidget::item:disabled { color: @soft; }
QHeaderView { background: transparent; }
QHeaderView::section { background: transparent; color: @soft; border: none; border-bottom: 1px solid @line; padding: 7px 10px; }
QScrollArea { border: none; background: transparent; }
QScrollArea > QWidget > QWidget { background: transparent; }
QScrollBar:vertical { background: transparent; width: 9px; margin: 0; }
QScrollBar:horizontal { background: transparent; height: 9px; margin: 0; }
QScrollBar::handle { background: @line; border-radius: 4px; }
QScrollBar::handle:vertical { min-height: 30px; }
QScrollBar::handle:horizontal { min-width: 30px; }
QScrollBar::handle:hover { background: @soft; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QCheckBox, QRadioButton { spacing: 8px; }
QCheckBox::indicator, QListView::indicator { width: 16px; height: 16px; border: 1px solid @soft; border-radius: 4px; background: transparent; }
QCheckBox::indicator:checked, QListView::indicator:checked { background: @accent; border-color: @accent; image: url("@resources/@mark.png"); }
QRadioButton::indicator { width: 14px; height: 14px; border: 1px solid @soft; border-radius: 8px; background: transparent; }
QRadioButton::indicator:checked { border-color: @accent; background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5, stop:0 @accent, stop:0.55 @accent, stop:0.65 rgba(0,0,0,0), stop:1 rgba(0,0,0,0)); }
QRadioButton::indicator:focus { border-color: @accent; }
QCheckBox::indicator:focus { border: 2px solid @accent; }
QCheckBox::indicator:disabled { border-color: @line; }
QSlider::groove:horizontal { height: 4px; border-radius: 2px; background: @line; }
QSlider::sub-page:horizontal { background: @accent; border-radius: 2px; }
QSlider::handle:horizontal { width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; background: @accent; }
QSlider::handle:horizontal:hover, QSlider::handle:horizontal:focus { background: @vivid; border: 1px solid @text; }
QProgressBar { background: @line; border: none; border-radius: 2px; max-height: 4px; min-height: 4px; }
QProgressBar::chunk { background: @accent; border-radius: 2px; }
QToolTip { background-color: @solid; color: @text; border: 1px solid @line; padding: 5px; font-size: 13px; }
QMenu { background-color: @solid; color: @text; border: 1px solid @line; border-radius: @popup; padding: 6px; }
QMenu::item { padding: 8px 24px 8px 14px; border-radius: 4px; }
QMenu::separator { height: 1px; background: @line; margin: 6px 8px; }
QMenu::item:selected { background-color: @picked; }
"""


@lru_cache(4)
def sheet(t: Theme) -> str:
    c = t.glass
    rule = f"1px solid {t.line}"
    values = {
        "background": t.background, "text": t.text, "soft": t.soft, "accent": t.accent, "on_accent": t.on_accent, "bad": t.bad, "good": t.good,
        "solid": t.panel, "vivid": blend(t.accent, t.on_accent, 0.16) if not t.light else blend(t.accent, "#ffffff", 0.16),
        "muted": blend(t.panel, t.soft, 0.55), "letter": LETTER, "titles": _TITLES[t.classic], "weight": "400" if t.classic else "600",
        "radius": f"{t.radius}px", "picked": blend(t.panel, t.accent, 0.2), "popup": f"{min(10, max(6, t.radius)) if t.radius else 0}px", "round_text": "18px" if c else "0px", "resources": _RESOURCES,
        "arrow": "arrow", "mark": "mark" if t.on_accent == "#ffffff" else "mark_dark",
        "underlined": f"border-bottom: 2px solid {t.accent};" if c else "",
        "veil": rgba(blend(t.background, "#000000", 0.25), 0.55) if c else t.panel,
        "border": "1px solid rgba(255, 255, 255, 60)" if c else "none",
        "side_bottom": "" if c else f"border-bottom: {rule};", "side_top": "" if c else f"border-top: {rule};",
        "side_right": "" if c else f"border-right: {rule};", "side_left": "" if c else f"border-left: {rule};",
        "canvas": "transparent" if c else t.canvas_area,
        "card": rgba(t.height, 0.55) if c else t.panel,
        "chip": "rgba(255, 255, 255, 30)" if c else "transparent",
        "field": "rgba(0, 0, 0, 55)" if c else t.height if t.light else t.canvas_area,
        "height": "rgba(255, 255, 255, 34)" if c else t.height, "on_top": "rgba(255, 255, 255, 62)" if c else blend(t.height, t.soft, 0.18),
        "line": "rgba(255, 255, 255, 56)" if c else t.line,
    }
    text = _SHEET.replace("selection-background-color: @height", f"selection-background-color: {t.height}")
    for key in sorted(values, key=len, reverse=True):
        text = text.replace(f"@{key}", values[key])
    return text
