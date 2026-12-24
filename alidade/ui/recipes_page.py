from __future__ import annotations

import copy
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidgetItem, QVBoxLayout, QWidget

from .. import phrases, recipes
from ..actions import actions_for, available_engines
from . import dialogs, motion
from .controls import Button, Choice, List, Scroll, Sign
from .widgets import choose_files, empty_out

_SAMPLES = (
    ("a photo", "jpg"), ("a PDF", "pdf"), ("a video", "mp4"), ("an audio file", "mp3"), ("a Word document", "docx"), ("an Excel file", "xlsx"),
    ("a CAD drawing", "dxf"), ("a text file", "txt"), ("a 3D model", "stl"), ("CSV data", "csv"),
)
_GROUPS = {"fmt": "Convert to", "tool": "Tool", "creative": "Creative"}


def _label(text: str, name: str = "secondary") -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(True)
    return label


class _List(Choice):
    def __init__(self) -> None:
        super().__init__()
        self.setSizeAdjustPolicy(Choice.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(6)
        self.setMinimumWidth(68)

    def wheelEvent(self, event) -> None:
        event.ignore()


class RecipesPage(QWidget):
    def __init__(self, main_window) -> None:
        super().__init__()
        self.main_window = main_window
        self.config = main_window.config
        self._loading = False
        self._available_ones: set[str] | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(38, 28, 38, 28)
        outer.setSpacing(12)
        outer.addWidget(_label("Recipes", "pageTitle"))
        outer.addWidget(_label(
            "Several steps in a single click. They show up in the wheel and in the window when they work with your files."))

        body = QHBoxLayout()
        body.setSpacing(16)
        left = QVBoxLayout()
        self.listing = List()
        self.listing.setFixedWidth(180)
        self.listing.setAccessibleName("Your recipes")
        self.listing.setObjectName("choosable")
        self.listing.currentRowChanged.connect(lambda _f: self._display())
        left.addWidget(self.listing, 1)
        new_one = Button("New recipe")
        new_one.setObjectName("primary")
        new_one.clicked.connect(self._new_one)
        left.addWidget(new_one)
        body.addLayout(left)

        self.editor = QFrame()
        self.editor.setObjectName("card")
        box = QVBoxLayout(self.editor)
        box.setContentsMargins(18, 16, 18, 16)
        box.setSpacing(10)
        top = QHBoxLayout()
        self.name = QLineEdit()
        self.name.setMaxLength(40)
        self.name.setAccessibleName("Recipe name")
        self.name.setPlaceholderText("Name")
        self.name.textEdited.connect(self._rename_it)
        top.addWidget(self.name, 1)
        top.addWidget(QLabel("Starts with"))
        self.sample = _List()
        self.sample.setAccessibleName("Type of file it starts with")
        for text, ext in _SAMPLES:
            self.sample.addItem(text, ext)
        self.sample.activated.connect(self._change_sample)
        top.addWidget(self.sample)
        box.addLayout(top)

        row = QHBoxLayout()
        self.phrase = QLineEdit()
        self.phrase.setAccessibleName("Describe the recipe")
        self.phrase.setPlaceholderText("Describe it: “no metadata, 1080 and webp”")
        self.phrase.returnPressed.connect(self._from_phrase)
        row.addWidget(self.phrase, 1)
        create = Button("Create steps")
        create.clicked.connect(self._from_phrase)
        row.addWidget(create)
        box.addLayout(row)
        self.notice = _label("")
        self.notice.hide()
        box.addWidget(self.notice)

        area_rect = Scroll()
        area_rect.setWidgetResizable(True)
        inside = QWidget()
        self.steps = QVBoxLayout(inside)
        self.steps.setContentsMargins(0, 0, 6, 0)
        self.steps.setSpacing(8)
        area_rect.setWidget(inside)
        box.addWidget(area_rect, 1)

        bottom = QHBoxLayout()
        self.try_it = Button("Try it…")
        self.try_it.clicked.connect(self._try_it)
        bottom.addWidget(self.try_it)
        bottom.addStretch(1)
        duplicate = Button("Duplicate")
        duplicate.clicked.connect(self._duplicate)
        bottom.addWidget(duplicate)
        delete_item = Button("Delete")
        delete_item.clicked.connect(self._delete_item)
        bottom.addWidget(delete_item)
        box.addLayout(bottom)
        body.addWidget(self.editor, 1)
        self.empty = _label("You have no recipes yet. Create one here or, in the wheel, chain steps with Continue and press Save recipe.")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body.addWidget(self.empty, 1)
        outer.addLayout(body, 1)
        self.refresh()

    @property
    def recipe(self) -> dict | None:
        row = self.listing.currentRow()
        return self.config.recipes[row] if 0 <= row < len(self.config.recipes) else None

    def refresh(self, choose: int | None = None) -> None:
        self._available_ones = None
        row = self.listing.currentRow() if choose is None else choose
        self.listing.blockSignals(True)
        self.listing.clear()
        for recipe in self.config.recipes:
            self.listing.addItem(QListWidgetItem(recipe["name"]))
        self.listing.setCurrentRow(max(0, min(row, len(self.config.recipes) - 1)))
        self.listing.blockSignals(False)
        self._display()

    def _save(self) -> None:
        self.main_window.save_config()

    def _new_one(self) -> None:
        self.config.recipes.append(recipes.new_one("New recipe", []))
        self._save()
        self.refresh(len(self.config.recipes) - 1)
        self.name.setFocus()
        self.name.selectAll()

    def _duplicate(self) -> None:
        if recipe := self.recipe:
            copy_of = recipes.new_one(f"{recipe['name'][:33]} copy", copy.deepcopy(recipe["steps"]), recipe["sample"])
            self.config.recipes.append(copy_of)
            self._save()
            self.refresh(len(self.config.recipes) - 1)

    def _delete_item(self) -> None:
        recipe = self.recipe
        if recipe is None or not dialogs.ask(self, "Recipes", f"Delete “{recipe['name']}”?", yes="Delete", danger=True):
            return
        self.config.recipes.remove(recipe)
        for pinned in self.config.wheel_pinned.values():
            if recipe["id"] in pinned:
                pinned.remove(recipe["id"])
        self._save()
        self.refresh()

    def _rename_it(self, text: str) -> None:
        if recipe := self.recipe:
            recipe["name"] = text.strip() or "Recipe"
            self.listing.currentItem().setText(recipe["name"])
            self._save()

    @motion.softly(ms=motion.QUICK)
    def _display(self) -> None:
        recipe = self.recipe
        self.editor.setVisible(recipe is not None)
        self.empty.setVisible(recipe is None)
        if recipe is None:
            return
        if self.name.text() != recipe["name"]:
            self.name.setText(recipe["name"])
        i = self.sample.findData(recipe["sample"])
        if i < 0:
            self.sample.addItem(f"a {recipe['sample'].upper()} file", recipe["sample"])
            i = self.sample.count() - 1
        self.sample.setCurrentIndex(i)
        self.notice.hide()
        self._paint_steps()

    def _paint_steps(self) -> None:
        recipe = self.recipe
        empty_out(self.steps)
        if recipe is None:
            return
        if self._available_ones is None:
            self._available_ones = available_engines(self.config)
        files, good = [Path(f"sample.{recipe['sample']}")], True
        for i in range(len(recipe["steps"]) + 1):
            options = actions_for(files, self.config, self._available_ones, no_minimum=True) if good and files else []
            if i == len(recipe["steps"]):
                if options and i < recipes.MAX_STEPS:
                    self.steps.addWidget(self._new_row(options))
                elif good and not files:
                    self.steps.addWidget(_label("It ends here: the result is a folder whose contents depend on the file."))
                break
            actions, files = recipes.simulate(recipe["steps"][: i + 1], [Path(f"sample.{recipe['sample']}")], self.config, self._available_ones)
            fits_in = actions is not None
            self.steps.addWidget(self._row(i, options, good and fits_in))
            good = good and fits_in
        self.steps.addStretch(1)
        self.try_it.setEnabled(good and bool(recipe["steps"]))

    @staticmethod
    def _fill_in(listing: Choice, options: list) -> None:
        for action in options:
            listing.addItem(f"{_GROUPS.get(action.group, '')} · {action.label}", action.id)
            listing.setItemData(listing.count() - 1, action.detail, Qt.ItemDataRole.ToolTipRole)

    def _row(self, i: int, options: list, fits_in: bool) -> QWidget:
        p = self.recipe["steps"][i]
        frame = QFrame()
        row = QHBoxLayout(frame)
        row.setContentsMargins(0, 0, 0, 0)
        number = QLabel(str(i + 1))
        number.setFixedWidth(18)
        row.addWidget(number)
        action = _List()
        action.setAccessibleName(f"Step {i + 1}")
        self._fill_in(action, options)
        current = action.findData(p["action"])
        if current < 0:
            name = p["action"].upper() if "-" not in p["action"] else p["action"]
            action.insertItem(0, name if fits_in else f"{name} (doesn't work here)", p["action"])
            current = 0
        action.setCurrentIndex(current)
        action.activated.connect(lambda _x, i=i, c=action: self._put(i, c.currentData()))
        row.addWidget(action, 3)
        chosen = next((a for a in options if a.id == p["action"]), None)
        if chosen is not None and chosen.variants:
            variant = _List()
            variant.setAccessibleName(f"Setting for step {i + 1}")
            variant.addItem("Default", None)
            for v in chosen.variants:
                variant.addItem(v.label, v)
            matches_it = next((n for n, v in enumerate(chosen.variants, 1) if v.options == p["options"] and v.ext == p["ext"]), 0)
            if not matches_it and (p["options"] or p["ext"]):
                variant.addItem(p["label"] or "Custom", "same")
                matches_it = variant.count() - 1
            variant.setCurrentIndex(matches_it)
            variant.activated.connect(lambda _x, i=i, c=variant: self._adjust(i, c.currentData()))
            row.addWidget(variant, 2)
        for sign, help_text, do_it, active in (
            ("up", "Move up", lambda: self._move_it(i, -1), i > 0),
            ("down", "Move down", lambda: self._move_it(i, 1), i < len(self.recipe["steps"]) - 1),
            ("cross", "Remove", lambda: self._take_away(i), True),
        ):
            button = Sign(sign, f"{help_text} step {i + 1}", 28)
            button.setToolTip(help_text)
            button.setEnabled(active)
            button.clicked.connect(lambda _c=False, h=do_it: h())
            row.addWidget(button)
        return frame

    def _new_row(self, options: list) -> QWidget:
        listing = _List()
        listing.setAccessibleName("Add step")
        listing.addItem("+ Add step…", None)
        self._fill_in(listing, options)
        listing.activated.connect(lambda _x: listing.currentData() and self._put(len(self.recipe["steps"]), listing.currentData()))
        return listing

    def _change_made(self) -> None:
        self._save()
        self._paint_steps()

    def _put(self, i: int, action: str) -> None:
        steps = self.recipe["steps"]
        if i < len(steps) and steps[i]["action"] == action:
            return
        steps[i : i + 1] = [recipes.step(action)]
        self._change_made()

    def _adjust(self, i: int, variant) -> None:
        if variant == "same":
            return
        p = self.recipe["steps"][i]
        self.recipe["steps"][i] = recipes.step(p["action"], variant.label, variant.ext, **variant.options) if variant \
            else recipes.step(p["action"])
        self._change_made()

    def _move_it(self, i: int, how_much: int) -> None:
        steps = self.recipe["steps"]
        steps[i], steps[i + how_much] = steps[i + how_much], steps[i]
        self._change_made()

    def _take_away(self, i: int) -> None:
        del self.recipe["steps"][i]
        self._change_made()

    def _change_sample(self) -> None:
        self.recipe["sample"] = self.sample.currentData()
        self._change_made()

    def _from_phrase(self) -> None:
        text = self.phrase.text().strip()
        if not text or self.recipe is None:
            return
        reading = phrases.read(text, [Path(f"sample.{self.recipe['sample']}")], self.config, self._available_ones)
        if reading is None:
            self.notice.setText("I can't find how to do that with this type of file. Try other words or add the steps by hand.")
        else:
            self.recipe["steps"] = reading.steps
            self.phrase.clear()
            self.notice.setText(f"I didn't understand: {', '.join(reading.is_extra)}. The rest is in the steps." if reading.is_extra else "")
            self._change_made()
        self.notice.setVisible(bool(self.notice.text()))

    def _try_it(self) -> None:
        recipe = self.recipe
        selected = choose_files(self, "Choose one or more files")
        if not selected:
            return
        paths = [Path(r) for r in selected]
        action = recipes.as_action(recipe, paths, self.config, available_engines(self.config))
        if action is None:
            dialogs.tell(self, "Recipes", "It doesn't work with those files", "Try it with the kind of file its first step is for.")
        elif self.main_window.resident.open_wheel(paths):
            self.main_window.resident.wheel.run_action(action)
