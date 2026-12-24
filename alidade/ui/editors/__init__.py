from __future__ import annotations

import importlib

_EDITORS = {"redact": "Redact", "uncover": "Uncover", "sign": "Sign", "trim": "Trim", "studio": "Studio", "duplicates": "Duplicates",
             "phone": "Phone", "organize": "Organize", "details": "Details", "map_view": "MapView", "dates": "Dates", "review": "Review"}


def create(name: str, paths, config):
    return getattr(importlib.import_module(f"{__name__}.{name}"), _EDITORS[name])(paths, config)
