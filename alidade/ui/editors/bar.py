from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QToolButton, QWidget

from .. import themes

ICON_FONT = "Segoe Fluent Icons, Segoe MDL2 Assets"


class Bar(QFrame):
    def __init__(self, parent_item: QWidget) -> None:
        super().__init__(parent_item)
        self.setObjectName("bar")
        t = themes.current()
        background, border, letter, on_top, marked = t.panel, t.line, t.text, t.height, themes.blend(t.panel, t.accent, 0.35)
        self.setStyleSheet(
            f"QFrame#bar {{ background: {background}; border: 1px solid {border}; border-radius: 21px; }}"
            f"QToolButton {{ border: none; border-radius: 15px; min-width: 32px; min-height: 30px; color: {letter}; background: transparent; }}"
            f"QToolButton:hover, QToolButton:focus {{ background: {on_top}; }} QToolButton:checked {{ background: {marked}; }}"
            f"QToolButton:disabled {{ color: {themes.blend(t.panel, t.soft, 0.5)}; }}")
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(8, 5, 8, 5)
        self.row.setSpacing(2)
        self._letter = letter
        parent_item.installEventFilter(self)

    def button(self, icon: str, name: str, do_it: Callable[[], object] | None = None, key_name: str = "", choosable: bool = False) -> QToolButton:
        b = QToolButton()
        font = QFont()
        font.setFamilies(ICON_FONT.split(", "))
        font.setPixelSize(16)
        b.setFont(font)
        b.setText(icon)
        b.setAccessibleName(name)
        b.setToolTip(f"{name} ({key_name})" if key_name else name)
        b.setCheckable(choosable)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setStyleSheet(f'QToolButton {{ font-family: "Segoe Fluent Icons", "Segoe MDL2 Assets"; font-size: 16px; }}'
                        'QToolTip { font-family: "Segoe UI"; font-size: 12px; }')
        if do_it is not None:
            b.clicked.connect(lambda _=False: do_it())
        self.row.addWidget(b)
        return b

    def mirror(self, b: QToolButton) -> None:
        map_view = QPixmap(64, 64)
        map_view.fill(Qt.GlobalColor.transparent)
        p = QPainter(map_view)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont()
        font.setFamilies(ICON_FONT.split(", "))
        font.setPixelSize(52)
        p.setFont(font)
        p.setPen(QColor(self._letter))
        p.translate(64, 0)
        p.scale(-1, 1)
        p.drawText(map_view.rect(), Qt.AlignmentFlag.AlignCenter, b.text())
        p.end()
        b.setText("")
        b.setIcon(QIcon(map_view))

    def gap(self) -> None:
        self.row.addSpacing(8)

    def place(self) -> None:
        self.adjustSize()
        parent_item = self.parentWidget()
        self.move(max(4, (parent_item.width() - self.width()) // 2), max(4, parent_item.height() - self.height() - 14))
        self.raise_()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.place()

    def eventFilter(self, _who, event) -> bool:
        if event.type() == QEvent.Type.Resize and self.isVisible():
            self.place()
        return False
