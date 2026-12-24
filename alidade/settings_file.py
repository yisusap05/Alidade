from __future__ import annotations

import copy
import json
import uuid
from dataclasses import fields
from pathlib import Path

from .config import Config
from .processes import ConversionError

VERSION = 1
GROUPS: dict[str, tuple[str, tuple[str, ...]]] = {
    "look": ("Theme and colors", ("theme", "accent", "wheel_theme", "wheel_size", "wheel_transparency")),
    "wheel": ("The wheel: how it opens and what it shows", (
        "drag_enabled", "drag_modifier", "shake_enabled", "hotkey_enabled", "hotkey", "wheel_closes", "wheel_learns", "wheel_pinned", "wheel_order", "wheel_hidden")),
    "recipes": ("Recipes, presets and one-click conversions", ("recipes", "presets", "shortcuts")),
    "general": ("General options and file types", ("active_fields", "fields_version", "confirm_overwrite", "keep_running", "check_updates")),
}


def save(config: Config, target: Path) -> Path:
    settings = {name: getattr(config, name) for _title, names in GROUPS.values() for name in names}
    target.write_text(json.dumps({"alidade_settings": VERSION, "settings": settings}, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def read(source: Path) -> dict:
    try:
        if source.stat().st_size > 5_000_000:
            raise ValueError
        data = json.loads(source.read_text(encoding="utf-8-sig"))
        settings = data["settings"]
        if not isinstance(data["alidade_settings"], int) or not isinstance(settings, dict):
            raise ValueError
    except OSError as e:
        raise ConversionError(f"{source.name} couldn't be opened.") from e
    except (ValueError, KeyError, TypeError, RecursionError) as e:
        raise ConversionError(f"{source.name} isn't a settings file from Alidade.") from e
    known = {name for _title, names in GROUPS.values() for name in names}
    return {k: v for k, v in settings.items() if k in known}


def groups_in(settings: dict) -> list[str]:
    return [key for key, (_title, names) in GROUPS.items() if any(n in settings for n in names)]


def _added(mine: list[dict], theirs: list[dict]) -> list[dict]:
    same = lambda a, b: {**a, "id": ""} == {**b, "id": ""}
    output = copy.deepcopy(mine)
    for item in theirs:
        if any(same(item, one) for one in output):
            continue
        if "id" in item and any(one.get("id") == item["id"] for one in output):
            item = {**item, "id": f"recipe-{uuid.uuid4().hex[:10]}"}
        output.append(copy.deepcopy(item))
    return output


def apply(config: Config, settings: dict, chosen: list[str]) -> dict:
    before = {f.name: copy.deepcopy(getattr(config, f.name)) for f in fields(config)}
    checked = Config.from_dict(settings)
    for key in chosen:
        for name in GROUPS[key][1]:
            if name in settings:
                value = getattr(checked, name)
                setattr(config, name, _added(getattr(config, name), value) if key == "recipes" else copy.deepcopy(value))
    return before


def restore(config: Config, before: dict) -> None:
    for name in (n for _title, names in GROUPS.values() for n in names):
        setattr(config, name, copy.deepcopy(before[name]))
