from __future__ import annotations

import json
import os
import shutil
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

APP_DIR = Path(os.getenv("APPDATA") or str(Path.home())) / "Alidade"
CONFIG_FILE = APP_DIR / "config.json"

FIELDS_V2 = ("ebooks", "tables", "subtitles", "fonts", "cad_3d", "maps")
FIELDS_V3 = ("plans",)
FIELDS_V4 = ("calculations",)
MODIFIERS = ("ctrl", "alt", "shift", "ctrl+shift", "ctrl+alt")
SIZES = {"small": 0.85, "normal": 1.0, "large": 1.2, "huge": 1.45}
HOTKEYS = ("Ctrl+Alt+C", "Ctrl+Alt+Space", "Ctrl+Shift+Space", "Alt+Shift+C", "Win+Shift+D")


_writing = threading.Lock()


def write_whole(path: Path, text: str) -> None:
    with _writing:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f"{path.name}.tmp")
        with temporary.open("w", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        for attempt in range(6):
            try:
                os.replace(temporary, path)
                return
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.04)


def _initial_recipes() -> list[dict]:
    def p(action: str, label: str = "", **options: object) -> dict:
        return {"action": action, "label": label, "ext": None, "options": options}

    return [
        {"id": "recipe-web", "name": "For the web", "sample": "jpg",
         "steps": [p("img-clean"), p("webp", "Web 1920", quality=80, max_side=1920)]},
        {"id": "recipe-send", "name": "Send photos", "sample": "jpg",
         "steps": [p("img-side", "1920 px", max_side=1920), p("img-clean"), p("zip")]},
        {"id": "recipe-notes", "name": "Notes to PDF", "sample": "jpg",
         "steps": [p("img-gray"), p("img-pdf"), p("pdf-compress", "Medium", dpi=130, quality=65)]},
    ]


@dataclass
class Config:
    theme: str = "gold"
    accent: str = ""
    active_fields: list[str] = field(
        default_factory=lambda: [
            "documents",
            "sheets",
            "presentations",
            "images",
            "audio",
            "video",
            "data",
            *FIELDS_V2,
            *FIELDS_V3,
            *FIELDS_V4,
        ]
    )
    fields_version: int = 4
    engine_paths: dict[str, str] = field(default_factory=dict)
    offline_engines: list[str] = field(default_factory=list)
    output_folder: str = ""
    confirm_overwrite: bool = True
    presets: list[dict[str, str]] = field(default_factory=list)
    shortcuts: list[dict[str, str]] = field(default_factory=list)
    watch_folders: list[dict[str, str]] = field(default_factory=list)
    history: list[dict[str, object]] = field(default_factory=list)
    drag_enabled: bool = True
    drag_modifier: str = "ctrl"
    shake_enabled: bool = True
    hotkey_enabled: bool = True
    hotkey: str = "Ctrl+Alt+C"
    keep_running: bool = True
    tray_notice_shown: bool = False
    wheel_pinned: dict[str, list[str]] = field(default_factory=dict)
    wheel_last: dict[str, str] = field(default_factory=dict)
    wheel_order: dict[str, list[str]] = field(default_factory=dict)
    wheel_hidden: dict[str, list[str]] = field(default_factory=dict)
    wheel_uses: dict[str, dict[str, int]] = field(default_factory=dict)
    wheel_learns: bool = False
    wheel_closes: bool = False
    check_updates: bool = True
    last_check: str = ""
    last_notice: str = ""
    skipped_version: str = ""
    formats_settled: list[str] = field(default_factory=list)
    map_zone: str = ""
    wheel_size: str = "normal"
    wheel_theme: str = ""
    wheel_transparency: int = 0
    fits_enabled: bool = True
    fits_quiet: list[str] = field(default_factory=list)
    fits_last: dict[str, str] = field(default_factory=dict)
    recipes: list[dict] = field(default_factory=_initial_recipes)

    @classmethod
    def load(cls) -> Config:
        for attempt in range(10):
            try:
                data = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
                if isinstance(data, dict):
                    return cls.from_dict(data)
                break
            except FileNotFoundError:
                return cls()
            except OSError:
                time.sleep(0.1)
            except (ValueError, RecursionError):
                break
        try:
            shutil.copyfile(CONFIG_FILE, CONFIG_FILE.with_name("config.damaged.json"))
        except OSError:
            pass
        return cls()

    @classmethod
    def from_dict(cls, data: dict) -> Config:
        config = cls()
        for name in ("theme", "accent", "wheel_theme"):
            if isinstance(data.get(name), str):
                setattr(config, name, data[name])
        if type(data.get("wheel_transparency")) is int:
            config.wheel_transparency = min(60, max(0, data["wheel_transparency"]))
        fields = data.get("active_fields")
        if isinstance(fields, list) and all(isinstance(c, str) for c in fields):
            config.active_fields = list(fields)
            version = data["fields_version"] if type(data.get("fields_version")) is int else 1
            new_items = (FIELDS_V2 if version < 2 else ()) + (FIELDS_V3 if version < 3 else ()) + (FIELDS_V4 if version < 4 else ())
            config.active_fields += [c for c in new_items if c not in fields]
        paths = data.get("engine_paths")
        if isinstance(paths, dict) and all(
            isinstance(k, str) and isinstance(v, str) for k, v in paths.items()
        ):
            config.engine_paths = dict(paths)
        offline = data.get("offline_engines")
        if isinstance(offline, list) and all(isinstance(m, str) for m in offline):
            config.offline_engines = list(offline)
        folder = data.get("output_folder")
        if isinstance(folder, str) and (not folder or Path(folder).is_absolute()):
            config.output_folder = folder
        confirm = data.get("confirm_overwrite")
        if isinstance(confirm, bool):
            config.confirm_overwrite = confirm
        presets = data.get("presets")
        if isinstance(presets, list):
            config.presets = [
                {
                    "name": preset["name"],
                    "target_format": preset["target_format"],
                }
                for preset in presets
                if isinstance(preset, dict)
                and isinstance(preset.get("name"), str)
                and isinstance(preset.get("target_format"), str)
            ]
        shortcuts = data.get("shortcuts")
        if isinstance(shortcuts, list):
            config.shortcuts = [
                {
                    "name": shortcut["name"],
                    "source_format": shortcut["source_format"],
                    "target_format": shortcut["target_format"],
                }
                for shortcut in shortcuts
                if isinstance(shortcut, dict)
                and isinstance(shortcut.get("name"), str)
                and isinstance(shortcut.get("source_format"), str)
                and isinstance(shortcut.get("target_format"), str)
            ]
        watch_folders = data.get("watch_folders")
        if isinstance(watch_folders, list):
            config.watch_folders = [
                {
                    "folder": wf["folder"],
                    "target_format": wf["target_format"],
                    "active": bool(wf.get("active", True)),
                }
                for wf in watch_folders
                if isinstance(wf, dict)
                and isinstance(wf.get("folder"), str)
                and isinstance(wf.get("target_format"), str)
            ]
        history = data.get("history")
        if isinstance(history, list):
            config.history = [
                entry for entry in history if isinstance(entry, dict)
            ]
        for name in (
            "drag_enabled", "shake_enabled", "hotkey_enabled", "keep_running", "tray_notice_shown",
            "wheel_learns", "check_updates", "wheel_closes", "fits_enabled",
        ):
            if isinstance(data.get(name), bool):
                setattr(config, name, data[name])
        for name, known in (("drag_modifier", MODIFIERS), ("hotkey", HOTKEYS), ("wheel_size", tuple(SIZES))):
            if data.get(name) in known:
                setattr(config, name, data[name])
        for name in ("wheel_pinned", "wheel_order", "wheel_hidden"):
            listings = data.get(name)
            if isinstance(listings, dict):
                setattr(config, name, {
                    k: [a for a in v if isinstance(a, str)]
                    for k, v in listings.items()
                    if isinstance(v, list)
                })
        uses = data.get("wheel_uses")
        if isinstance(uses, dict):
            config.wheel_uses = {
                k: {a: n for a, n in v.items() if type(n) is int and n > 0}
                for k, v in uses.items()
                if isinstance(v, dict)
            }
        if isinstance(data.get("recipes"), list):
            from .recipes import clean

            config.recipes = clean(data["recipes"])
        if isinstance(data.get("skipped_version"), str):
            config.skipped_version = data["skipped_version"]
        settled = data.get("formats_settled")
        if isinstance(settled, list):
            config.formats_settled = [e for e in settled if isinstance(e, str)]
        quiet = data.get("fits_quiet")
        if isinstance(quiet, list):
            config.fits_quiet = [p for p in quiet if isinstance(p, str)]
        last_formats = data.get("fits_last")
        if isinstance(last_formats, dict):
            config.fits_last = {k: v for k, v in last_formats.items() if isinstance(v, str)}
        if isinstance(data.get("map_zone"), str):
            config.map_zone = data["map_zone"][:3]
        for name in ("last_check", "last_notice"):
            if isinstance(data.get(name), str):
                setattr(config, name, data[name])
        last_one = data.get("wheel_last")
        if isinstance(last_one, dict):
            config.wheel_last = {k: v for k, v in last_one.items() if isinstance(v, str)}
        return config

    def save(self) -> None:
        write_whole(CONFIG_FILE, json.dumps(asdict(self), ensure_ascii=False, indent=2))

    def add_history(
        self,
        source: Path,
        target: Path,
        source_format: str,
        target_format: str,
        ok: bool,
        error: str | None = None,
        save: bool = True,
    ) -> None:
        self.history.insert(
            0,
            {
                "source": str(source),
                "target": str(target),
                "source_format": source_format,
                "target_format": target_format,
                "date_text": datetime.now().isoformat(timespec="seconds"),
                "ok": ok,
                "error": error,
            },
        )
        del self.history[200:]
        if save:
            self.save()
