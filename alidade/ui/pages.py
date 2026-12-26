from __future__ import annotations

import copy
import threading
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidgetItem, QRadioButton, QVBoxLayout, QWidget,
)

from .. import SLOGAN, REPOSITORY, __version__
from ..catalog import CATEGORIES
from ..config import APP_DIR
from ..engines import PAGES, NO_COPY, Engine, delete_download, is_downloaded, detect_engines, download_size
from ..processes import ConversionError
from ..kinds import ALIAS, TARGETS_BY_SOURCE, Format, Request, Result, format_of
from .controls import Button, Choice, List, Scroll, Sign
from .logo import picture
from .queue import ConversionQueue, EngineDownload
from . import dialogs, motion, themes
from .widgets import Switch, initial_folder, choose_files, label


def _breakable(path: object) -> str:
    return str(path).replace("\\", "\\\u200b")


def _fill_formats(listing: Choice, formats, chosen_one: Format) -> None:
    listing.clear()
    for value in sorted({f.value for f in formats}):
        listing.addItem(value.upper(), value)
    listing.setCurrentIndex(max(0, listing.findData(chosen_one.value)))


_JPG = {Format.JPG, Format.JPEG}
_TARGETS = {d for targets in TARGETS_BY_SOURCE.values() for d in targets}


def _title(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("pageTitle")
    return label


class FieldsPage(QWidget):
    fields_changed = Signal()

    def __init__(self, main_window) -> None:
        super().__init__()
        self.main_window = main_window
        self._build()
        self.refresh()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(38, 28, 38, 28)
        layout.setSpacing(12)
        layout.addWidget(_title("File types"))
        description = QLabel(
            "Turn on the kinds of files you work with. A format that only "
            "belongs to a kind that's off won't be offered. Kinds that "
            "need an engine you don't have become available once it's installed."
        )
        description.setWordWrap(True)
        description.setObjectName("secondary")
        layout.addWidget(description)
        self.scroll = Scroll()
        self.scroll.setWidgetResizable(True)
        self.container = QWidget()
        self.listing_layout = QVBoxLayout(self.container)
        self.listing_layout.setContentsMargins(0, 8, 8, 8)
        self.listing_layout.setSpacing(10)
        self.listing_layout.addStretch(1)
        self.scroll.setWidget(self.container)
        layout.addWidget(self.scroll, 1)

    @motion.softly(ms=motion.QUICK)
    def refresh(self) -> None:
        while self.listing_layout.count() > 0:
            item = self.listing_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        engine_list = {engine.id: engine for engine in detect_engines(self.main_window.config)}
        assets = set(self.main_window.config.active_fields)
        for category in CATEGORIES:
            card = QFrame()
            card.setObjectName("card")
            layout = QHBoxLayout(card)
            layout.setContentsMargins(16, 12, 16, 12)
            texts = QVBoxLayout()
            name = QLabel(category.name)
            name.setStyleSheet("font-weight: 600; font-size: 15px;")
            texts.addWidget(name)
            formats = QLabel(
                "Formats: " + ", ".join(f.upper() for f in category.formats)
            )
            formats.setWordWrap(True)
            formats.setObjectName("secondary")
            texts.addWidget(formats)
            engine = engine_list.get(category.engine)
            available = engine is not None and engine.available
            if not available:
                state = QLabel(
                    f"Needs an engine: {engine.name if engine else category.engine}"
                )
                state.setObjectName("secondary")
                texts.addWidget(state)
            layout.addLayout(texts, 1)
            switch = Switch(active=category.id in assets and available)
            switch.setAccessibleName(category.name)
            switch.setEnabled(available)
            switch.toggled.connect(
                lambda active, cid=category.id: self._change_field(cid, active)
            )
            layout.addWidget(switch)
            self.listing_layout.addWidget(card)
        self.listing_layout.addStretch(1)

    def _change_field(self, field_id: str, active: bool) -> None:
        assets = set(self.main_window.config.active_fields)
        if active:
            assets.add(field_id)
        else:
            assets.discard(field_id)
        self.main_window.config.active_fields = sorted(assets)
        self.main_window.save_config()
        self.fields_changed.emit()


class EnginesPage(QWidget):
    engines_changed = Signal()

    def __init__(self, main_window) -> None:
        super().__init__()
        self.main_window = main_window
        self.download: EngineDownload | None = None
        self.download_engine_id: str | None = None
        self.download_progress = 0
        self.download_button: Button | None = None
        self._build()
        self.refresh()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(38, 28, 38, 28)
        layout.setSpacing(12)
        layout.addWidget(_title("Engines"))
        description = QLabel(
            "The programs that do the converting. Install the ones you're missing, "
            "or use another copy to point to one you already have."
        )
        description.setWordWrap(True)
        description.setObjectName("secondary")
        layout.addWidget(description)
        self.scroll = Scroll()
        self.scroll.setWidgetResizable(True)
        self.container = QWidget()
        self.listing_layout = QVBoxLayout(self.container)
        self.listing_layout.setContentsMargins(0, 8, 8, 8)
        self.listing_layout.setSpacing(10)
        self.listing_layout.addStretch(1)
        self.scroll.setWidget(self.container)
        layout.addWidget(self.scroll, 1)

    @motion.softly(ms=motion.QUICK)
    def refresh(self) -> None:
        self.download_button = None
        while self.listing_layout.count() > 0:
            item = self.listing_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        for engine in detect_engines(self.main_window.config):
            self.listing_layout.addWidget(self._card(engine))
        self.listing_layout.addStretch(1)

    def _card(self, engine: Engine) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        box = QVBoxLayout(card)
        box.setContentsMargins(16, 12, 16, 12)
        box.setSpacing(2)
        title_row = QHBoxLayout()
        title_row.setSpacing(12)
        box.addLayout(title_row)
        layout = QHBoxLayout()
        layout.setContentsMargins(24, 0, 0, 0)
        layout.setSpacing(12)
        box.addLayout(layout)

        point = QLabel("●")
        if engine.available:
            point.setStyleSheet(f"color: {themes.current().good}; font-size: 16px;")
        elif engine.offline:
            point.setStyleSheet(f"color: {themes.current().accent}; font-size: 16px;")
        else:
            point.setStyleSheet(f"color: {themes.current().soft}; font-size: 16px;")
        point.setFixedWidth(12)
        title_row.addWidget(point)

        texts = QVBoxLayout()
        texts.setSpacing(2)
        name = QLabel(engine.name)
        name.setStyleSheet("font-weight: 600; font-size: 15px;")
        title_row.addWidget(name)
        if engine.version:
            version = QLabel(f"v{engine.version}")
            version.setObjectName("secondary")
            title_row.addWidget(version)
        title_row.addStretch(1)
        description = QLabel(engine.description)
        description.setWordWrap(True)
        description.setObjectName("secondary")
        texts.addWidget(description)
        if engine.path:
            path = QLabel(_breakable(engine.path))
            path.setWordWrap(True)
            path.setObjectName("secondary")
            path.setToolTip(engine.path)
            texts.addWidget(path)
        layout.addLayout(texts, 1)

        status_text = QLabel("Ready" if engine.available else "Off" if engine.offline else "Not installed")
        status_text.setObjectName("good" if engine.available else "secondary")
        title_row.addWidget(status_text)

        buttons = QHBoxLayout()
        embedded = {"pillow", "pymupdf", "pdf2docx", "internal"}
        if engine.id not in embedded:
            if engine.downloadable and not engine.path:
                download_it = Button(f"Install {download_size(engine.id)}".strip())
                download_it.setObjectName("primary")
                if self.download_engine_id == engine.id:
                    download_it.setText(self._progress_text(self.download_progress))
                    download_it.setEnabled(False)
                    self.download_button = download_it
                else:
                    download_it.setEnabled(self.download is None)
                    download_it.clicked.connect(
                        lambda checked=False, m=engine: self._download_it(m)
                    )
                buttons.addWidget(download_it)
            elif not engine.path and engine.id in PAGES:
                web = Button("Get it…")
                web.setObjectName("primary")
                web.setToolTip(PAGES[engine.id])
                web.clicked.connect(lambda checked=False, m=engine: QDesktopServices.openUrl(QUrl(PAGES[m.id])))
                buttons.addWidget(web)
            if engine.id not in NO_COPY:
                use = Button("Use another copy...")
                use.clicked.connect(
                    lambda checked=False, m=engine: self._use_other_copy(m)
                )
                buttons.addWidget(use)
            if is_downloaded(engine):
                delete_item = Button("Uninstall")
                delete_item.setToolTip("Frees up the space. You can install it again whenever you want.")
                delete_item.clicked.connect(lambda checked=False, m=engine: self._delete_item(m))
                buttons.addWidget(delete_item)
            offline = Button("Turn on" if engine.offline else "Turn off")
            offline.clicked.connect(
                lambda checked=False, m=engine: self._toggle_offline(m)
            )
            buttons.addWidget(offline)
        if engine.custom:
            remove = Button("Forget this copy")
            remove.setToolTip("Goes back to finding it automatically. Nothing is deleted.")
            remove.clicked.connect(lambda checked=False, m=engine: self._remove(m))
            buttons.addWidget(remove)
        layout.addLayout(buttons)
        return card

    def _delete_item(self, engine: Engine) -> None:
        if not dialogs.ask(self, "Engines", f"Uninstall {engine.name}?", "You can install it again from here.", "Uninstall", danger=True):
            return
        try:
            delete_download(engine.id)
        except OSError as e:
            dialogs.tell(self, "Engines", "Couldn't uninstall it", f"Is it being used right now?\n{e}", bad=True)
        self.refresh()
        self.engines_changed.emit()

    def _download_it(self, engine: Engine) -> None:
        if self.download is not None and self.download.isRunning():
            return
        self.download_engine_id = engine.id
        self.download_progress = 0
        self.download = EngineDownload(engine.id, self)
        self.download.progress.connect(self._download_progress)
        self.download.completed.connect(self._download_finished)
        self.download.finished.connect(self._download_ended)
        self.download.start()
        self.refresh()

    def _download_progress(self, value: int) -> None:
        self.download_progress = value
        if self.download_button is not None:
            self.download_button.setText(self._progress_text(value))

    @staticmethod
    def _progress_text(value: int) -> str:
        return "Installing, a few minutes…" if value >= 99 else f"Downloading… {value}%"

    def _download_finished(self, ok: bool, detail: str) -> None:
        if ok:
            dialogs.tell(self, "Engines", "It's installed", f"In {detail}")
        else:
            dialogs.tell(self, "Engines", "Couldn't install it", detail, bad=True)
        self.engines_changed.emit()
        self.refresh()

    def _download_ended(self) -> None:
        if self.download is not None:
            self.download.deleteLater()
        self.download = None
        self.download_engine_id = None
        self.download_progress = 0
        self.refresh()

    def stop_download(self) -> bool:
        if self.download is not None and self.download.isRunning():
            return self.download.wait(3000)
        return True

    def _use_other_copy(self, engine: Engine) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            f"Select the program file for {engine.name}",
            "",
            "Programs (*.exe *.com);;All files (*.*)",
        )
        if not path:
            return
        self.main_window.config.engine_paths[engine.id] = path
        if engine.id in self.main_window.config.offline_engines:
            self.main_window.config.offline_engines.remove(engine.id)
        self.main_window.save_config()
        self.engines_changed.emit()
        self.refresh()

    def _toggle_offline(self, engine: Engine) -> None:
        if engine.id in self.main_window.config.offline_engines:
            self.main_window.config.offline_engines.remove(engine.id)
        else:
            self.main_window.config.offline_engines.append(engine.id)
        self.main_window.save_config()
        self.engines_changed.emit()
        self.refresh()

    def _remove(self, engine: Engine) -> None:
        self.main_window.config.engine_paths.pop(engine.id, None)
        if engine.id in self.main_window.config.offline_engines:
            self.main_window.config.offline_engines.remove(engine.id)
        self.main_window.save_config()
        self.engines_changed.emit()
        self.refresh()


class PresetsPage(QWidget):
    presets_changed = Signal()

    def __init__(self, main_window) -> None:
        super().__init__()
        self.main_window = main_window
        self._build()
        self.refresh()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(38, 28, 38, 28)
        layout.setSpacing(12)
        layout.addWidget(_title("Presets"))
        description = QLabel(
            "Give a format your own name, like “For the client”. They show up when you see all the options."
        )
        description.setWordWrap(True)
        description.setObjectName("secondary")
        layout.addWidget(description)
        row = QHBoxLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Name (e.g. For the client)")
        row.addWidget(self.name_edit, 1)
        self.format_combo = Choice()
        _fill_formats(self.format_combo, _TARGETS, Format.PDF)
        row.addWidget(self.format_combo)
        add_files = Button("Add")
        add_files.setObjectName("primary")
        add_files.clicked.connect(self._add_files)
        row.addWidget(add_files)
        layout.addLayout(row)
        self.listing = List()
        self.listing.setSpacing(6)
        self.listing.setResizeMode(List.ResizeMode.Adjust)
        layout.addWidget(self.listing, 1)

    @motion.softly(ms=motion.QUICK)
    def refresh(self) -> None:
        self.listing.clear()
        for preset in self.main_window.config.presets:
            card = QFrame()
            card.setObjectName("card")
            layout = QHBoxLayout(card)
            layout.setContentsMargins(14, 10, 10, 10)
            name = QLabel(str(preset.get("name", "")))
            name.setStyleSheet("font-weight: 600;")
            layout.addWidget(name, 1)
            fmt = QLabel(str(preset.get("target_format", "")).upper())
            fmt.setObjectName("secondary")
            layout.addWidget(fmt)
            remove_item = Sign("cross", "Remove this preset")
            remove_item.clicked.connect(
                lambda checked=False, p=preset: self._remove_item(p)
            )
            layout.addWidget(remove_item)
            item = QListWidgetItem()
            item.setSizeHint(card.sizeHint())
            self.listing.addItem(item)
            self.listing.setItemWidget(item, card)

    def _add_files(self, checked: bool = False) -> None:
        name = self.name_edit.text().strip()
        if not name:
            return
        if any(p.get("name") == name for p in self.main_window.config.presets):
            dialogs.tell(self, "Presets", "There's already a preset with that name", "Write another one.")
            return
        self.main_window.config.presets.append(
            {
                "name": name,
                "target_format": str(self.format_combo.currentData()),
            }
        )
        self.main_window.save_config()
        self.name_edit.clear()
        self.refresh()
        self.presets_changed.emit()

    def _remove_item(self, preset: dict) -> None:
        self.main_window.config.presets = [
            p for p in self.main_window.config.presets if p is not preset
        ]
        self.main_window.save_config()
        self.refresh()
        self.presets_changed.emit()


class GeneralPage(QWidget):
    def __init__(self, main_window) -> None:
        super().__init__()
        self.main_window = main_window
        self._build()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(38, 28, 38, 28)
        layout.setSpacing(16)
        layout.addWidget(_title("General"))
        scroll = Scroll()
        scroll.setWidgetResizable(True)
        inside = QWidget()
        scroll.setWidget(inside)
        layout.addWidget(scroll, 1)
        layout = QVBoxLayout(inside)
        layout.setContentsMargins(0, 0, 8, 0)
        layout.setSpacing(16)

        card = QFrame()
        card.setObjectName("card")
        content = QVBoxLayout(card)
        content.setContentsMargins(16, 14, 16, 14)
        content.setSpacing(10)
        output_title = QLabel("Output folder")
        output_title.setStyleSheet("font-weight: 600;")
        content.addWidget(output_title)
        self.original_radio = QRadioButton("Next to the original file")
        self.folder_radio = QRadioButton("A specific folder")
        content.addWidget(self.original_radio)
        row = QHBoxLayout()
        row.addWidget(self.folder_radio)
        self.folder_edit = QLineEdit()
        self.folder_edit.setReadOnly(True)
        row.addWidget(self.folder_edit, 1)
        choose = Button("Choose folder...")
        choose.clicked.connect(self._choose_folder)
        row.addWidget(choose)
        content.addLayout(row)
        layout.addWidget(card)

        card2 = QFrame()
        card2.setObjectName("card")
        content2 = QVBoxLayout(card2)
        content2.setContentsMargins(16, 14, 16, 14)
        self.overwrite_check = QCheckBox("Ask before overwriting")
        content2.addWidget(self.overwrite_check)
        layout.addWidget(card2)

        card3, content3 = self._card(layout, "Missing formats", "")
        self.settled_text = content3.itemAt(1).widget()
        self.offer_again = Button("Offer them again")
        self.offer_again.clicked.connect(self._offer_again)
        content3.addWidget(self.offer_again, 0, Qt.AlignmentFlag.AlignLeft)

        card4, content4 = self._card(layout, "Take your settings with you",
                                     "Saves your theme, wheel, recipes and options in a file, to use them on another PC or keep them safe. "
                                     "Your history, your folders and your files' names stay out of it.")
        row = QHBoxLayout()
        self.take_out, self.bring_in, self.go_back = Button("Save to a file…"), Button("Bring from a file…"), Button("Undo")
        for button, do_it in ((self.take_out, self._take_out), (self.bring_in, self._bring_in), (self.go_back, self._go_back)):
            button.clicked.connect(lambda _=False, h=do_it: h())
            row.addWidget(button)
        row.addStretch(1)
        content4.addLayout(row)
        self.go_back.hide()
        self._before: dict | None = None
        self.settings_state = QLabel()
        self.settings_state.setObjectName("secondary")
        self.settings_state.setWordWrap(True)
        self.settings_state.hide()
        content4.addWidget(self.settings_state)

        config_path = QLabel(f"Settings: {_breakable(APP_DIR / 'config.json')}")
        config_path.setWordWrap(True)
        config_path.setObjectName("secondary")
        layout.addWidget(config_path)
        layout.addStretch(1)

        self._load()
        self.original_radio.toggled.connect(self._save)
        self.folder_radio.toggled.connect(self._save)
        self.overwrite_check.toggled.connect(self._save)

    @staticmethod
    def _card(layout: QVBoxLayout, title: str, text: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("card")
        content = QVBoxLayout(card)
        content.setContentsMargins(16, 14, 16, 14)
        content.setSpacing(10)
        heading = QLabel(title)
        heading.setStyleSheet("font-weight: 600;")
        content.addWidget(heading)
        words = QLabel(text)
        words.setObjectName("secondary")
        words.setWordWrap(True)
        content.addWidget(words)
        layout.addWidget(card)
        return card, content

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._show_settled()

    def _show_settled(self) -> None:
        settled = self.main_window.config.formats_settled
        shown = ", ".join(f".{e}" for e in settled[:12]) + (f" and {len(settled) - 12} more" if len(settled) > 12 else "")
        self.settled_text.setText(f"Alidade no longer offers to ask for these, because you already did or chose “Don't ask again”: {shown}." if settled else
                                  "When you drop a file Alidade can't convert, it offers to ask its author for that format.")
        self.offer_again.setVisible(bool(settled))

    def _offer_again(self) -> None:
        self.main_window.config.formats_settled.clear()
        self.main_window.save_config()
        self.main_window.resident.forget_offers()
        self._show_settled()

    def _tell(self, text: str, can_undo: bool = False) -> None:
        self.settings_state.setText(text)
        self.settings_state.show()
        self.go_back.setVisible(can_undo)

    def _take_out(self) -> None:
        from ..settings_file import save

        path, _ = QFileDialog.getSaveFileName(self, "Save your settings", str(Path(initial_folder()) / "Alidade settings.json"), "Alidade settings (*.json)")
        if path:
            try:
                save(self.main_window.config, Path(path))
            except OSError as e:
                self._tell(f"Couldn't save it: {e.strerror or e}")
            else:
                self._tell(f"Saved as {Path(path).name}. On the other PC, open this page and choose “Bring from a file…”.")

    def _bring_in(self) -> None:
        from .. import settings_file

        if self._wait_for_it():
            return
        chosen = choose_files(self, "Your saved settings", "Alidade settings (*.json)", one_item=True)
        if not chosen:
            return
        try:
            settings = settings_file.read(Path(chosen[0]))
        except ConversionError as e:
            self._tell(str(e))
            return
        there_is = settings_file.groups_in(settings)
        if not there_is:
            self._tell("There are no settings in that file.")
            return
        which = self._which_ones(there_is)
        if not which:
            return
        self._before = settings_file.apply(self.main_window.config, settings, which)
        self._replaced()
        self._tell("Done. Your settings are here." + (" Your recipes were added to the ones you had." if "recipes" in which else ""), can_undo=True)

    def _wait_for_it(self) -> bool:
        if working := self.main_window.working():
            self._tell("Something is still converting or downloading. Try again when it's done.", self._before is not None)
        return working

    def _which_ones(self, there_is: list[str]) -> list[str]:
        from ..settings_file import GROUPS

        return dialogs.tick(self, "Your settings", "What do you want to bring?", {key: GROUPS[key][0] for key in there_is}, yes="Bring them")

    def _go_back(self) -> None:
        from .. import settings_file

        if self._before is not None and not self._wait_for_it():
            settings_file.restore(self.main_window.config, self._before)
            self._before = None
            self._replaced()
            self._tell("Everything is as it was before.")

    def _replaced(self) -> None:
        self.main_window.settings_replaced()
        self._load()

    def _load(self) -> None:
        config = self.main_window.config
        checks = (self.original_radio, self.folder_radio, self.overwrite_check)
        for check in checks:
            check.blockSignals(True)
        if config.output_folder:
            self.folder_radio.setChecked(True)
            self.folder_edit.setText(config.output_folder)
        else:
            self.original_radio.setChecked(True)
        self.overwrite_check.setChecked(config.confirm_overwrite)
        for check in checks:
            check.blockSignals(False)

    def _choose_folder(self, checked: bool = False) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Output folder", self.folder_edit.text() or initial_folder())
        if folder:
            self.folder_edit.setText(folder)
            self.folder_radio.setChecked(True)
            self._save()

    def _save(self, checked: bool = False) -> None:
        config = self.main_window.config
        config.output_folder = (
            self.folder_edit.text().strip() if self.folder_radio.isChecked() else ""
        )
        config.confirm_overwrite = self.overwrite_check.isChecked()
        self.main_window.save_config()


_PROMISES = (
    ("Converted on this PC", "Your files are never uploaded. There is no server of ours to send them to."),
    ("No account, no ads, no tracking", "What you convert is nobody else's business, and nobody is told."),
    ("The internet, only for a reason", "To look for a new version, to download an engine you ask for, and to fetch what you drag from a website or what a page "
                                        "you convert links to."),
    ("What it remembers stays here", "Settings, history and the search index are in its data folder. You can clear them whenever you want."),
    ("Your originals are safe", "Every result is a new file. The original is never changed."),
)
_BUILT_WITH = (
    ("Qt 6 and PySide6", "The window", "LGPL-3.0"),
    ("Pillow", "Images", "HPND"),
    ("PyMuPDF", "PDF", "AGPL-3.0"),
    ("pdf2docx", "PDF to Word", "GPL-3.0"),
    ("python-docx, python-pptx, openpyxl", "Word, PowerPoint and Excel", "MIT"),
    ("Real-ESRGAN", "Upscaling photos", "BSD-3-Clause"),
    ("LibreOffice", "Office files", "MPL-2.0"),
    ("FFmpeg", "Video and audio", "GPL-3.0"),
    ("Pandoc", "Markup and EPUB", "GPL-2.0-or-later"),
    ("LibreDWG", "DWG drawings", "GPL-3.0-or-later"),
    ("whisper.cpp", "Speech to text", "MIT"),
    ("IS-Net", "Removing backgrounds", "Apache-2.0"),
)


class AboutPage(QWidget):
    def __init__(self, main_window) -> None:
        super().__init__()
        outside = QVBoxLayout(self)
        outside.setContentsMargins(0, 0, 0, 0)
        area_rect = Scroll()
        area_rect.setWidgetResizable(True)
        inside = QWidget()
        area_rect.setWidget(inside)
        outside.addWidget(area_rect)
        layout = QVBoxLayout(inside)
        layout.setContentsMargins(38, 28, 38, 28)
        layout.setSpacing(12)
        top = QHBoxLayout()
        top.setSpacing(20)
        self.logo = QLabel()
        self.logo.setPixmap(picture(84, self.devicePixelRatioF()))
        top.addWidget(self.logo, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(5)
        words.addWidget(_title("Alidade"))
        words.addWidget(label(SLOGAN, "emphasis"))
        words.addWidget(label(f"Version {__version__}  ·  Free and open source  ·  GPL-3.0 license"))
        top.addLayout(words, 1)
        layout.addLayout(top)
        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        if REPOSITORY:
            for text, page in (("Source code", ""), ("Privacy in detail", "#privacy-and-security")):
                button = Button(text)
                button.clicked.connect(lambda _=False, p=page: QDesktopServices.openUrl(QUrl(f"https://github.com/{REPOSITORY}{p}")))
                buttons.addWidget(button)
        self.folder = Button("Open its data folder")
        self.folder.setToolTip(str(APP_DIR))
        self.folder.clicked.connect(self._open_folder)
        buttons.addWidget(self.folder)
        buttons.addStretch(1)
        layout.addSpacing(4)
        layout.addLayout(buttons)
        layout.addSpacing(10)

        private = self._card(layout, "Your files are yours")
        for title, text in _PROMISES:
            words = QVBoxLayout()
            words.setSpacing(2)
            heading = label(title, "")
            heading.setStyleSheet("font-weight: 600;")
            words.addWidget(heading)
            words.addWidget(label(text))
            private.addLayout(words)

        self.releases = Updates(main_window)
        layout.addWidget(self.releases)

        built = self._card(layout, "Built with")
        built.addWidget(label("Alidade stands on the work of these projects. Each one keeps its own license."))
        table = QGridLayout()
        table.setHorizontalSpacing(24)
        table.setVerticalSpacing(7)
        table.setColumnStretch(1, 1)
        for row, (name, use, terms) in enumerate(_BUILT_WITH):
            table.addWidget(label(name, "", False), row, 0, Qt.AlignmentFlag.AlignTop)
            table.addWidget(label(use), row, 1, Qt.AlignmentFlag.AlignTop)
            table.addWidget(label(terms, wrap=False), row, 2, Qt.AlignmentFlag.AlignTop)
        built.addLayout(table)
        layout.addStretch(1)

    @staticmethod
    def _card(layout: QVBoxLayout, title: str) -> QVBoxLayout:
        card = QFrame()
        card.setObjectName("card")
        content = QVBoxLayout(card)
        content.setContentsMargins(22, 18, 22, 18)
        content.setSpacing(12)
        content.addWidget(label(title, "sectionTitle"))
        layout.addWidget(card)
        return content

    @staticmethod
    def _open_folder() -> None:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(APP_DIR)))


class Updates(QFrame):
    _result = Signal(str, object)
    _advance = Signal(int)

    def __init__(self, main_window) -> None:
        super().__init__()
        self.main_window = main_window
        self.release = None
        self.setObjectName("card")
        content = QVBoxLayout(self)
        content.setContentsMargins(22, 18, 22, 18)
        content.setSpacing(12)
        title = QLabel("Updates")
        title.setObjectName("sectionTitle")
        content.addWidget(title)
        self.state = QLabel()
        self.state.setObjectName("secondary")
        self.state.setWordWrap(True)
        content.addWidget(self.state)
        self.automatic = QCheckBox("Let me know when there's a new version")
        self.automatic.setChecked(main_window.config.check_updates)
        self.automatic.toggled.connect(self._change)
        content.addWidget(self.automatic)
        self.button = Button("Check now")
        self.button.clicked.connect(self._press)
        content.addWidget(self.button, 0, Qt.AlignmentFlag.AlignLeft)
        self._result.connect(self._receive)
        self._advance.connect(lambda p: self.state.setText(f"Downloading version {self.release.version}: {p}%"))
        published = bool(REPOSITORY)
        self.automatic.setVisible(published)
        self.button.setVisible(published)
        self.state.setText(f"You have version {__version__}." if published else
                            f"You have version {__version__}. Alidade isn't published yet, so there's nowhere to look for new versions.")

    def _change(self, active: bool) -> None:
        self.main_window.config.check_updates = active
        self.main_window.save_config()

    def _press(self) -> None:
        from .. import update

        self.button.setEnabled(False)
        release = self.release
        self.state.setText("Downloading…" if release else "Checking…")

        def do_it() -> None:
            try:
                if release:
                    self._result.emit("downloaded", update.download_it(release, self._advance.emit))
                else:
                    self._result.emit("wanted", update.search())
            except Exception as e:
                self._result.emit("error", str(e))

        threading.Thread(target=do_it, daemon=True).start()

    def _receive(self, what: str, datum_value: object) -> None:
        self.button.setEnabled(True)
        if what == "error":
            self.state.setText(str(datum_value))
        elif what == "downloaded":
            from ..update import install

            self.state.setText("Installing. Alidade will close and reopen by itself.")
            self.button.setEnabled(False)
            install(datum_value, with_window=True)
        elif datum_value is None:
            self.state.setText(f"You have the latest version, {__version__}.")
        else:
            self.show_it(datum_value)

    def show_it(self, release) -> None:
        from .release import megabytes, points

        self.release = release
        new_item = "\n".join(f"–  {p}" for p in points(release.notes))
        self.state.setText(f"There's a new version: {release.version} ({megabytes(release.byte_count)}{', only what changed' if release.small else ''}). You have {__version__}.\n\n{new_item}".strip())
        self.button.setText("Download and install")


class ShortcutsPage(QWidget):
    shortcuts_changed = Signal()

    def __init__(self, main_window) -> None:
        super().__init__()
        self.main_window = main_window
        self.queue: ConversionQueue | None = None
        self._build()
        self.refresh()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(38, 28, 38, 28)
        layout.setSpacing(12)
        layout.addWidget(_title("One-click"))
        description = QLabel(
            "One-click conversions. Save from→to combinations "
            "and run them on any file."
        )
        description.setWordWrap(True)
        description.setObjectName("secondary")
        layout.addWidget(description)

        row = QHBoxLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Name (e.g. JPG to PNG)")
        row.addWidget(self.name_edit, 1)
        self.source_combo = Choice()
        self.target_combo = Choice()
        self._fill_combos()
        row.addWidget(self.source_combo)
        row.addWidget(self.target_combo)
        add_files = Button("Add")
        add_files.setObjectName("primary")
        add_files.clicked.connect(self._add_files)
        row.addWidget(add_files)
        layout.addLayout(row)

        self.listing = List()
        self.listing.setSpacing(6)
        self.listing.setResizeMode(List.ResizeMode.Adjust)
        layout.addWidget(self.listing, 1)

        self.status_label = QLabel("Ready.")
        self.status_label.setObjectName("secondary")
        layout.addWidget(self.status_label)

    def _fill_combos(self) -> None:
        _fill_formats(self.source_combo, [f for f, targets in TARGETS_BY_SOURCE.items() if targets], Format.JPG)
        self.source_combo.currentIndexChanged.connect(lambda _i: self._targets())
        self._targets()

    def _targets(self) -> None:
        _fill_formats(self.target_combo, TARGETS_BY_SOURCE[Format(self.source_combo.currentData())], Format.PNG)

    @motion.softly(ms=motion.QUICK)
    def refresh(self) -> None:
        self.listing.clear()
        for sc in self.main_window.config.shortcuts:
            self._add_card(sc)

    def _add_card(self, sc: dict) -> None:
        card = QFrame()
        card.setObjectName("card")
        lay = QHBoxLayout(card)
        lay.setContentsMargins(14, 10, 10, 10)
        lay.setSpacing(12)
        name = QLabel(str(sc.get("name", "")))
        name.setStyleSheet("font-weight: 600;")
        lay.addWidget(name, 1)
        info = QLabel(
            f"{str(sc.get('source_format', '')).upper()} → "
            f"{str(sc.get('target_format', '')).upper()}"
        )
        info.setObjectName("secondary")
        lay.addWidget(info)
        run_action = Button("Run")
        run_action.clicked.connect(lambda checked=False, s=sc: self._run_action(s))
        lay.addWidget(run_action)
        remove_item = Sign("cross", "Remove this one-click action")
        remove_item.clicked.connect(lambda checked=False, s=sc: self._remove_item(s))
        lay.addWidget(remove_item)
        item = QListWidgetItem()
        item.setSizeHint(card.sizeHint())
        self.listing.addItem(item)
        self.listing.setItemWidget(item, card)

    def _add_files(self, checked: bool = False) -> None:
        name = self.name_edit.text().strip()
        if not name:
            return
        if any(s.get("name") == name for s in self.main_window.config.shortcuts):
            dialogs.tell(self, "One-click", "There's already a shortcut with that name", "Write another one.")
            return
        source = self.source_combo.currentData()
        target = self.target_combo.currentData()
        if source == target:
            dialogs.tell(self, "One-click", "The two formats are the same", "Choose a different one to convert to.")
            return
        self.main_window.config.shortcuts.append(
            {
                "name": name,
                "source_format": str(source),
                "target_format": str(target),
            }
        )
        self.main_window.save_config()
        self.name_edit.clear()
        self.refresh()
        self.shortcuts_changed.emit()

    def _remove_item(self, sc: dict) -> None:
        self.main_window.config.shortcuts = [
            s for s in self.main_window.config.shortcuts if s is not sc
        ]
        self.main_window.save_config()
        self.refresh()
        self.shortcuts_changed.emit()

    def _run_action(self, sc: dict) -> None:
        if self.queue is not None and self.queue.isRunning():
            return
        source_format = next(
            (f for f in Format if f.value == sc.get("source_format", "")), None
        )
        target_format = next(
            (f for f in Format if f.value == sc.get("target_format", "")), None
        )
        if source_format is None or target_format is None:
            return
        extensions = [source_format.value, *(e for e, f in ALIAS.items() if f == source_format.value)]
        if source_format in _JPG:
            extensions = ["jpg", "jpeg", "jpe", "jfif"]
        paths = choose_files(
            self,
            "Select file(s)",
            f"{source_format.value.upper()} ({' '.join(f'*.{e}' for e in extensions)});;All files (*.*)",
        )
        if not paths:
            return
        requests: list[Request] = []
        output_folder = self.main_window.config.output_folder.strip()
        if output_folder:
            try:
                Path(output_folder).mkdir(parents=True, exist_ok=True)
            except (OSError, ValueError) as e:
                dialogs.tell(self, "Output folder", "The folder can't be used", str(e), bad=True)
                return
        used_ones: set[Path] = set()
        for path_str in paths:
            source = Path(path_str)
            fmt = format_of(source)
            if fmt != source_format and not {fmt, source_format} <= _JPG:
                continue
            base = Path(output_folder) if output_folder else source.parent
            target = base / f"{source.stem}.{target_format.value}"
            counter = 2
            while target in used_ones:
                target = base / f"{source.stem}_{counter}.{target_format.value}"
                counter += 1
            if target.exists() and self.main_window.config.confirm_overwrite:
                if not dialogs.ask(self, "One-click", f"Replace “{target.name}”?", "There's already a file with that name.", "Replace", "Skip it", danger=True):
                    continue
            used_ones.add(target)
            requests.append(
                Request(source, target, fmt, target_format)
            )
        if not requests:
            self.status_label.setText(
                "There are no valid files for the chosen format."
            )
            return
        self.status_label.setText(f"Converting {len(requests)} file(s)...")
        self.queue = ConversionQueue(
            requests, copy.deepcopy(self.main_window.config), self
        )
        self.queue.file_finished.connect(self._file_finished)
        self.queue.completed.connect(self._completed)
        self.queue.finished.connect(self.queue.deleteLater)
        self.queue.start()

    def _file_finished(
        self, index: int, result: Result, request: Request
    ) -> None:
        self.main_window.config.add_history(
            request.source,
            request.target,
            request.source_format.value,
            request.target_format.value,
            result.ok,
            result.error,
            save=False,
        )
        if result.ok:
            self.status_label.setText(f"Done: {request.target.name}")
        else:
            self.status_label.setText(
                f"Error in {request.source.name}: {result.error}"
            )

    def _completed(self) -> None:
        self.main_window.save_config()
        self.queue = None
        self.status_label.setText("Conversion finished.")


class WatchFoldersPage(QWidget):
    watch_changed = Signal()

    def __init__(self, main_window) -> None:
        super().__init__()
        self.main_window = main_window
        self._build()
        self.refresh()
        main_window.resident.watcher.notice.connect(self.status_label.setText)

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(38, 28, 38, 28)
        layout.setSpacing(12)
        layout.addWidget(_title("Watch folders"))
        description = QLabel(
            "Watches folders. Any new file that appears is converted "
            "automatically to the format you saved."
        )
        description.setWordWrap(True)
        description.setObjectName("secondary")
        layout.addWidget(description)

        row = QHBoxLayout()
        self.folder_edit = QLineEdit()
        self.folder_edit.setReadOnly(True)
        self.folder_edit.setPlaceholderText("Folder to watch")
        row.addWidget(self.folder_edit, 1)
        choose = Button("Choose folder...")
        choose.clicked.connect(self._choose_folder)
        row.addWidget(choose)
        self.format_combo = Choice()
        self._fill_combo()
        row.addWidget(self.format_combo)
        self.active_check = QCheckBox("On")
        self.active_check.setChecked(True)
        row.addWidget(self.active_check)
        add_files = Button("Add")
        add_files.setObjectName("primary")
        add_files.clicked.connect(self._add_files)
        row.addWidget(add_files)
        layout.addLayout(row)

        self.listing = List()
        self.listing.setSpacing(6)
        self.listing.setResizeMode(List.ResizeMode.Adjust)
        layout.addWidget(self.listing, 1)

        self.status_label = QLabel("Ready.")
        self.status_label.setObjectName("secondary")
        layout.addWidget(self.status_label)

    def _fill_combo(self) -> None:
        _fill_formats(self.format_combo, _TARGETS, Format.PDF)

    @motion.softly(ms=motion.QUICK)
    def refresh(self) -> None:
        self.listing.clear()
        for wf in self.main_window.config.watch_folders:
            self._add_card(wf)

    def _add_card(self, wf: dict) -> None:
        folder = str(wf.get("folder", ""))
        fmt = str(wf.get("target_format", ""))
        active = bool(wf.get("active", True))
        card = QFrame()
        card.setObjectName("card")
        lay = QHBoxLayout(card)
        lay.setContentsMargins(14, 10, 10, 10)
        lay.setSpacing(12)
        info = QLabel(f"{Path(folder).name or folder}  →  {fmt.upper()}")
        info.setStyleSheet("font-weight: 600;")
        lay.addWidget(info, 1)
        state = QLabel("On" if active else "Off")
        state.setObjectName("secondary")
        lay.addWidget(state)
        remove_item = Sign("cross", "Stop watching this folder")
        remove_item.clicked.connect(lambda checked=False, c=folder: self._remove_item(c))
        lay.addWidget(remove_item)
        item = QListWidgetItem()
        item.setSizeHint(card.sizeHint())
        self.listing.addItem(item)
        self.listing.setItemWidget(item, card)

    def _choose_folder(self, checked: bool = False) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Folder to watch", self.folder_edit.text() or initial_folder())
        if folder:
            self.folder_edit.setText(folder)

    def _add_files(self, checked: bool = False) -> None:
        folder = self.folder_edit.text().strip()
        if not folder:
            return
        if not Path(folder).is_dir():
            dialogs.tell(self, "Watch folders", "That folder doesn't exist", "Check how it's written, or choose it with the button.")
            return
        if any(wf.get("folder") == folder for wf in self.main_window.config.watch_folders):
            dialogs.tell(self, "Watch folders", "This folder is already being watched")
            return
        fmt = str(self.format_combo.currentData())
        self.main_window.config.watch_folders.append(
            {
                "folder": folder,
                "target_format": fmt,
                "active": self.active_check.isChecked(),
            }
        )
        self.main_window.save_config()
        self.main_window.resident.watcher.apply()
        self.folder_edit.clear()
        self.refresh()
        self.watch_changed.emit()

    def _remove_item(self, folder: str) -> None:
        self.main_window.config.watch_folders = [
            wf for wf in self.main_window.config.watch_folders if wf.get("folder") != folder
        ]
        self.main_window.save_config()
        self.main_window.resident.watcher.apply()
        self.refresh()
        self.watch_changed.emit()
