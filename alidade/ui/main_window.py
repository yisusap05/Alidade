from __future__ import annotations

import errno
import importlib
import threading
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QButtonGroup, QFrame, QHBoxLayout, QLabel, QMainWindow, QStackedWidget, QVBoxLayout, QWidget

from ..config import APP_DIR, Config
from ..converters import clean_libreoffice_profile
from .controls import Button
from . import dialogs, motion, themes
from .styles import sheet
from .convert_page import ConvertPage
from .widgets import Background

_PAGES = {
    "Recipes": ("recipes_page", "RecipesPage"), "Watch folders": ("pages", "WatchFoldersPage"),
    "One-click": ("pages", "ShortcutsPage"), "Presets": ("pages", "PresetsPage"),
    "Themes": ("themes_page", "ThemesPage"), "Wheel": ("wheel_page", "WheelPage"), "General": ("pages", "GeneralPage"),
    "Engines": ("pages", "EnginesPage"), "File types": ("pages", "FieldsPage"), "About": ("pages", "AboutPage"),
}
_SECTIONS = {
    "Convert": (), "Binder": (), "Search": (), "Automate": ("Recipes", "Watch folders", "One-click", "Presets"), "History": (),
    "Settings": ("Themes", "Wheel", "General", "Engines", "File types", "About"), "Help": (),
}


def _warm_up(config: Config) -> None:
    jobs = [lambda m=m: importlib.import_module(f"{__package__}.{m}") for m in ("binder_page", "search_page", "pages", "help_page", "recipes_page", "history_page")]
    jobs += [lambda: importlib.import_module("alidade.tools.image"), lambda: importlib.import_module("pymupdf"),
             lambda: importlib.import_module("alidade.actions").available_engines(config),
             lambda: importlib.import_module("alidade.feedback").details([], [])]
    for job in jobs:
        try:
            job()
        except Exception:
            pass
        time.sleep(0.03)


class Section(QWidget):
    def __init__(self, main_window: MainWindow, names: tuple[str, ...]) -> None:
        super().__init__()
        self.setObjectName("seeThrough")
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        side = QFrame()
        side.setObjectName("left")
        side.setFixedWidth(236)
        listing = QVBoxLayout(side)
        listing.setContentsMargins(16, 26, 16, 20)
        listing.setSpacing(4)
        self.buttons: dict[str, Button] = {}
        group = QButtonGroup(self)
        for name in names:
            button = Button(name)
            button.setObjectName("nav")
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _=False, n=name: main_window.go_to(n))
            group.addButton(button)
            self.buttons[name] = button
            listing.addWidget(button)
        listing.addStretch(1)
        self.row.addWidget(side)
        canvas_area = QFrame()
        canvas_area.setObjectName("canvas")
        box = QVBoxLayout(canvas_area)
        box.setContentsMargins(0, 0, 0, 0)
        self.pages = QStackedWidget()
        box.addWidget(self.pages)
        self.row.addWidget(canvas_area, 1)
        self.open_one = names[0]


class MainWindow(QMainWindow):
    def __init__(self, config: Config, resident) -> None:
        super().__init__()
        self.config = config
        self.resident = resident
        self._full_close = self._warm = False
        self.setWindowTitle("Alidade")
        free = self.screen().availableSize()
        self.resize(min(1360, free.width() - 40), min(850, free.height() - 60))
        self.setMinimumSize(900, 520)
        self._done_ones: dict[str, QWidget] = {}
        self._sections: dict[str, QWidget] = {}
        self.apply_theme()
        self._build()
        self._place(themes.current())

    def _build(self) -> None:
        central = Background()
        self.outside = QVBoxLayout(central)
        self.outside.setContentsMargins(0, 0, 0, 0)
        self.outside.setSpacing(0)
        self.top = QFrame()
        self.top.setObjectName("top")
        self.top.setFixedHeight(62)
        row = QHBoxLayout(self.top)
        row.setContentsMargins(28, 0, 28, 0)
        row.setSpacing(32)
        mark = QLabel("Alidade")
        mark.setObjectName("mark")
        row.addWidget(mark)
        row.addStretch(1)
        self.group = QButtonGroup(self)
        self._buttons: dict[str, Button] = {}
        for name in _SECTIONS:
            button = Button(name)
            button.setObjectName("section")
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _=False, n=name: self.go_to(n))
            self.group.addButton(button)
            self._buttons[name] = button
            row.addWidget(button)
        self.ceiling = QHBoxLayout()
        self.ceiling.addWidget(self.top)
        self.outside.addLayout(self.ceiling)
        self.stack = QStackedWidget()
        self.outside.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self.convert_page = self._sections["Convert"] = ConvertPage(self)
        self.stack.addWidget(self.convert_page)
        self.go_to("Convert")
        self.convert_page.paper.setFocus()

    def _section(self, name: str) -> QWidget:
        if name not in self._sections:
            if name == "History":
                from .history_page import HistoryPage

                self._sections[name] = HistoryPage(self)
            elif name == "Binder":
                from .binder_page import BinderPage

                self._sections[name] = BinderPage(self)
            elif name == "Search":
                from .search_page import SearchPage

                self._sections[name] = SearchPage(self)
            elif name == "Help":
                from .help_page import HelpPage

                self._sections[name] = HelpPage(self)
            else:
                self._sections[name] = Section(self, _SECTIONS[name])
            self.stack.addWidget(self._sections[name])
            self._place(themes.current())
        return self._sections[name]

    def page(self, name: str) -> QWidget:
        if name not in self._done_ones:
            module, class_name = _PAGES[name]
            page = self._done_ones[name] = getattr(importlib.import_module(f"{__package__}.{module}"), class_name)(self)
            if name == "File types":
                page.fields_changed.connect(self.convert_page.refresh_targets)
            elif name == "Engines":
                page.engines_changed.connect(self.engines_changed)
            elif name == "Presets":
                page.presets_changed.connect(self.convert_page.refresh_targets)
        return self._done_ones[name]

    def page_of(self, section: str) -> QWidget:
        return self._section(section)

    def built(self, section: str) -> QWidget | None:
        return self._sections.get(section)

    def go_to(self, name: str) -> None:
        section = name if name in _SECTIONS else next(s for s, pages in _SECTIONS.items() if name in pages)
        where = self._section(section)
        if isinstance(where, Section):
            which = where.open_one if name == section else name
            new_one = which not in self._done_ones
            page = self.page(which)
            if where.pages.indexOf(page) < 0:
                where.pages.addWidget(page)
            where.open_one = which
            where.buttons[which].setChecked(True)
            names = list(where.buttons)
            below = names.index(which) > names.index(before) if (before := getattr(where.pages.currentWidget(), "_page_name", "")) else True
            page._page_name = which
            if where.pages.currentWidget() is not page:
                with motion.swap(where.pages, (0, 16 if below else -16)):
                    where.pages.setCurrentWidget(page)
            if not new_one and which == "Recipes":
                page.refresh()
        elif section == "Convert" and self.stack.currentWidget() is not where:
            where.refresh_targets()
        order = list(_SECTIONS)
        now = next((s for s, w in self._sections.items() if w is self.stack.currentWidget()), section)
        self._buttons[section].setChecked(True)
        if self.stack.currentWidget() is not where:
            with motion.swap(self.stack, (20 if order.index(section) > order.index(now) else -20, 0)):
                self.stack.setCurrentWidget(where)
        if section == "History":
            where.search_field.setFocus()
        elif section == "Search":
            where.field.setFocus()
        elif self.isVisible():
            self.stack.setFocus()

    def report_problem(self) -> None:
        self.go_to("Help")
        self.stack.currentWidget().choose("problem")
        self.stack.currentWidget().text.setFocus()

    def settings_replaced(self) -> None:
        for name in [n for n in self._done_ones if n not in ("General", "Engines")]:
            page, section = self._done_ones.pop(name), self._sections[next(s for s, pages in _SECTIONS.items() if name in pages)]
            section.pages.removeWidget(page)
            page.hide()
            page.deleteLater()
        self.save_config()
        self.apply_theme()
        self.resident.apply_config()
        self.convert_page.refresh_targets()

    def open_files_now(self, paths) -> None:
        self.go_to("Convert")
        self.convert_page.add_files(paths)

    def busy(self) -> bool:
        return self.isVisible() or self.convert_page.busy or self.working()

    def working(self) -> bool:
        engines, one_click = self._done_ones.get("Engines"), self._done_ones.get("One-click")
        binder = self._sections.get("Binder")
        return bool(self.convert_page.working or binder and binder.making is not None or engines and engines.download is not None or one_click and one_click.queue is not None)

    def close_completely(self) -> bool:
        self._full_close = True
        closed = self.close()
        self._full_close = False
        return closed

    def apply_theme(self) -> None:
        theme = themes.use(self.config)
        application = QApplication.instance()
        if application is not None:
            application.setStyleSheet(sheet(theme))
        if self.centralWidget() is not None:
            self._place(theme)
        self._frame()
        if self.resident is not None:
            self.resident.theme_changed()

    def _frame(self) -> None:
        if QApplication.platformName() == "windows" and self.testAttribute(Qt.WidgetAttribute.WA_WState_Created):
            themes.windows_title_bar(int(self.winId()), themes.current())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._frame()
        if not self._warm and motion.enabled():
            self._warm = True
            QTimer.singleShot(500, self, lambda: threading.Thread(target=_warm_up, args=(self.config,), daemon=True, name="warm-up").start())

    def _place(self, theme: themes.Theme) -> None:
        gap = 16 if theme.glass else 0
        self.outside.setSpacing(gap)
        self.outside.setContentsMargins(0, gap, 0, 0)
        self.ceiling.setContentsMargins(gap and 20, 0, gap and 20, 0)
        for section in self._sections.values():
            if hasattr(section, "row"):
                section.row.setContentsMargins(gap and 20, 0, gap and 20, gap and 18)
                section.row.setSpacing(gap)
        self.convert_page.apply_theme(theme)
        self.centralWidget().update()

    def save_config(self) -> bool:
        try:
            self.config.save()
        except OSError as e:
            why = "The disk is full." if e.errno == errno.ENOSPC else f"Windows doesn't let Alidade write in {APP_DIR}."
            dialogs.tell(self, "Settings", "Couldn't save the settings", why, bad=True)
            return False
        return True

    def engines_changed(self) -> None:
        if kinds := self._done_ones.get("File types"):
            kinds.refresh()
        self.convert_page.refresh_targets()

    def refresh_history(self) -> None:
        if history := self._sections.get("History"):
            history.refresh()

    def closeEvent(self, event) -> None:
        if searching := self._sections.get("Search"):
            searching.stop_it()
        if self.config.keep_running and not self._full_close:
            self.save_config()
            QTimer.singleShot(0, self.convert_page.release_memory)
            if self.resident is not None:
                self.resident.staying()
            event.accept()
            return
        engines, binder = self._done_ones.get("Engines"), self._sections.get("Binder")
        for free, title, text in (
            (self.convert_page.stop_it(), "A conversion is running", "Wait for it to finish, or cancel it, before closing."),
            (not binder or binder.stop_it(), "A PDF is being made", "Wait for it to finish, or cancel it, before closing."),
            (not engines or engines.stop_download(), "An engine is being installed", "Wait for it to finish before closing."),
        ):
            if not free:
                event.ignore()
                dialogs.tell(self, "Not yet", title, text)
                return
        QApplication.processEvents()
        self.save_config()
        clean_libreoffice_profile()
        super().closeEvent(event)
        if not self._full_close:
            self.resident.quit_app("the window was closed, and staying next to the clock is off")
