from __future__ import annotations

import re
import shutil
import uuid
from collections.abc import Iterable
from pathlib import Path

from .actions import (
    _GENERAL_ITEMS, FOLDER, TOOLS, Action, Variant, _h, actions_for, output_extension, available_engines,
)
from .config import Config
from .processes import ConversionError
from .kinds import IMAGE_FORMATS, format_of

MAX_STEPS = 12
_INSIDE = {"pdf-split": "pdf", "pdf-images": "png"}
_JOINING_IDS = {a.id for group in (*TOOLS.values(), _GENERAL_ITEMS) for a in group if a.merges}


def step(action: str, label: str = "", ext: str | None = None, **options: object) -> dict:
    return {"action": action, "label": label, "ext": ext, "options": options}


def new_one(name: str, steps: list[dict], sample: str = "jpg") -> dict:
    return {"id": f"recipe-{uuid.uuid4().hex[:10]}", "name": name, "sample": sample, "steps": steps}


def clean(data: object) -> list[dict]:
    clean_ones, seen_files = [], set()
    for recipe in data if isinstance(data, list) else []:
        if not isinstance(recipe, dict) or not isinstance(recipe.get("steps"), list):
            continue
        steps = []
        for p in recipe["steps"][:MAX_STEPS]:
            if isinstance(p, dict) and isinstance(p.get("action"), str):
                options = p.get("options")
                options = {k: v for k, v in options.items() if isinstance(k, str) and isinstance(v, (int, float, str))} \
                    if isinstance(options, dict) else {}
                ext = p.get("ext")
                label = str(p.get("label") or "")
                steps.append({"action": p["action"], "label": label,
                              "ext": ext if isinstance(ext, str) else None, "options": options})
        identifier = recipe.get("id")
        if not isinstance(identifier, str) or not identifier.startswith("recipe-") or identifier in seen_files:
            identifier = f"recipe-{uuid.uuid4().hex[:10]}"
        seen_files.add(identifier)
        name = str(recipe.get("name") or "Recipe")[:40]
        clean_ones.append({"id": identifier, "name": name,
                        "sample": str(recipe.get("sample") or "jpg"), "steps": steps})
    return clean_ones


def joins(steps: Iterable[dict]) -> bool:
    return any(p["action"] in _JOINING_IDS for p in steps)


def _variant(p: dict, action: Action) -> Variant | None:
    supported = {k for v in action.variants for k in v.options}
    options = {k: v for k, v in p["options"].items() if k in supported}
    ext = p["ext"] if p["ext"] in {v.ext for v in action.variants} else None
    return Variant(p["label"], options, ext) if options or ext else None


def _copy_it(source: Path, target: Path) -> Path:
    shutil.copyfile(source, target)
    return target


def search(p: dict, paths: list[Path], config: Config, available_ones: set[str]) -> tuple[Action, Variant | None] | None:
    for action in actions_for(paths, config, available_ones, no_minimum=True):
        if action.id == p["action"]:
            return action, _variant(p, action)
    target = format_of(p["action"])
    if target is not None and all(format_of(r) == target and not r.is_dir() for r in paths):
        if target in IMAGE_FORMATS and p["options"]:
            action = Action(p["action"], p["action"].upper(), "", "fmt", p["action"], _h("image", "convert"))
            options = {k: v for k, v in p["options"].items() if k in ("quality", "max_side", "max_bytes")}
            return action, Variant(p["label"], options)
        return Action(p["action"], p["action"].upper(), "", "fmt", p["action"], _copy_it), None
    return None


def _one_of_each(paths: list[Path]) -> list[Path]:
    previews = {}
    for path in paths:
        previews.setdefault("/" if path.is_dir() else path.suffix.lower(), path)
    return list(previews.values())


def preview_it(steps: list[dict], paths: list[Path], config: Config, available_ones: set[str]) -> list[Action] | None:
    return simulate(steps, paths, config, available_ones)[0]


def simulate(steps: list[dict], paths: list[Path], config: Config, available_ones: set[str]) -> tuple[list[Action] | None, list[Path]]:
    current_ones, done_ones = _one_of_each(paths), []
    for p in steps:
        if current_ones == []:
            return None, []
        batches = [current_ones] if p["action"] in _JOINING_IDS else [[r] for r in current_ones]
        next_ones = []
        for batch in batches:
            found_one = search(p, batch, config, available_ones)
            if found_one is None:
                return None, []
            action, variant = found_one
            ext = output_extension(action, variant, batch[0])
            if ext == FOLDER:
                ext = _INSIDE.get(action.id, "")
            if ext:
                next_ones.append(Path(f"{batch[0].stem}.{ext}"))
        done_ones.append(action)
        current_ones = _one_of_each(next_ones)
    return done_ones or None, current_ones


def describe(steps: list[dict], actions: list[Action]) -> str:
    return " → ".join(f"{a.label} {p['label']}".strip() for p, a in zip(steps, actions))


def _for_file(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip(" .") or "recipe"


def as_action(recipe: dict, paths: list[Path], config: Config, available_ones: set[str]) -> Action | None:
    steps = recipe["steps"]
    actions = preview_it(steps, paths, config, available_ones) if steps else None
    if actions is None or {a.engine for a in actions} & (set(config.offline_engines) - available_ones):
        return None
    are_missing = [a.engine for a in actions if a.engine_missing]
    engine = are_missing[0] if are_missing else "ffmpeg" if any(a.engine == "ffmpeg" for a in actions) else "internal"
    return Action(recipe["id"], recipe["name"], describe(steps, actions), "recipe", "", engine=engine, icon="\ue8fd",
                  suffix=f" ({_for_file(recipe['name'])})",
                  merges=joins(steps), engine_missing=bool(are_missing), steps=tuple(steps))


def for_what(paths: list[Path], config: Config, available_ones: set[str] | None = None) -> list[Action]:
    if not config.recipes:
        return []
    available_ones = available_engines(config) if available_ones is None else available_ones
    return [a for r in config.recipes if (a := as_action(r, paths, config, available_ones))]


def require(p: dict, paths: list[Path], config: Config, available_ones: set[str]) -> tuple[Action, Variant | None]:
    found_one = search(p, paths, config, available_ones)
    if found_one is None:
        raise ConversionError(f"The step “{p['action']}” doesn't work with {paths[0].name}.")
    if found_one[0].engine_missing:
        raise ConversionError(f"The step “{found_one[0].label}” needs {found_one[0].engine}: add it in Engines.")
    return found_one
