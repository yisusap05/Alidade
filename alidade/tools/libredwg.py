from __future__ import annotations

import json
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

from ..config import APP_DIR
from ..processes import ConversionError, run_action

FOLDER = APP_DIR / "engines" / "libredwg"
PROGRAM = FOLDER / "dwg2dxf.exe"
READER = FOLDER / "dwgread.exe"

_WITHOUT_IDENTITY = re.compile(rb"(?<=\n)  5\r?\n0\r?\n")
_MISREAD = re.compile(r"ERROR: Invalid (?:object type|class index)")
_CONTROLS_LIST = re.compile(r"BLOCK\w+(?:ACTION|GRIP|PARAMETER|COMPONENT)|ACDBASSOC|ACAD_EVALUATION_GRAPH|ACDB_DYNAMICBLOCK")
_PARAGRAPH = re.compile(r"(?<!\\)\\p([^;]*);")
_NUMBER = re.compile(r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def locate() -> Path | None:
    return PROGRAM if PROGRAM.is_file() and READER.is_file() else None


def to_dxf(source: Path, target: Path) -> Path:
    if locate() is None:
        raise ConversionError("DWG files need AutoCAD or LibreDWG. You can install LibreDWG from the Engines page.")
    with tempfile.TemporaryDirectory(prefix="alidade-cad-", ignore_cleanup_errors=True) as tmp:
        entry, output = Path(tmp) / "input.dwg", Path(tmp) / "output.dxf"
        shutil.copyfile(source, entry)
        complaints = _spawn([PROGRAM, "-v1", "-y", "-o", output.name, entry.name], tmp)
        if not output.is_file() or not output.stat().st_size:
            raise ConversionError(f"LibreDWG couldn't read {source.name}: it may be damaged or use a version it doesn't know.")
        if _MISREAD.search(complaints):
            raise ConversionError(f"LibreDWG can't read {source.name} properly. Open it in AutoCAD and save it as DXF, or as DWG 2018.")
        output.write_bytes(_WITHOUT_IDENTITY.sub(b"", output.read_bytes()))
        _repair_one(entry, output, target)
    return target


def _spawn(order: list, folder: str) -> str:
    try:
        return run_action([str(x) for x in order], timeout=240, cwd=folder).stderr or ""
    except subprocess.TimeoutExpired:
        raise ConversionError("LibreDWG took too long to open the drawing.") from None


def _repair_one(dwg: Path, dxf: Path, target: Path) -> None:
    from .cad import _read

    document = _read(dxf)
    if document.dxfversion < "AC1032":
        _columns(document)
    if _are_missing(document):
        _rescue(dwg, document)
    _complete(document)
    document.saveas(target)


def _complete(document) -> None:
    for object_item in [e for e in document.objects if _CONTROLS_LIST.match(e.dxftype())]:
        document.objects.delete_entity(object_item)
    for entity in document.entitydb.values():
        if entity.is_alive and entity.has_xdata("AcDbBlockRepETag"):
            entity.discard_xdata("AcDbBlockRepETag")
    for index in [e for e in document.entitydb.values() if e.dxftype().startswith("DICTIONARY") and hasattr(e, "items")]:
        for key, value in list(index.items()):
            if isinstance(value, str) or not value.is_alive:
                index.discard(key)
    for collection in (document.materials, document.mline_styles, document.mleader_styles):
        collection.create_required_entries()
    for style_text in [e for e in document.styles if e.dxf.flags & 1 and e.dxf.name]:
        document.styles.entries.pop(document.styles.key(style_text.dxf.name))
        style_text.dxf.name = ""
        document.styles._append(style_text)
    for attribute in document.entitydb.values():
        if attribute.dxftype() in ("ATTRIB", "ATTDEF"):
            attribute._xrecord = None
    for image in [e for e in document.entitydb.values() if e.dxftype() in ("WIPEOUT", "IMAGE")]:
        border = list(image.boundary_path)
        if image.dxf.clipping_boundary_type == 2 and len(border) > 2 and not border[0].isclose(border[-1]):
            image.set_boundary_path([*border, border[0]])


def _columns(document) -> None:
    for text in [e for e in document.entitydb.values() if e.dxftype() == "MTEXT"]:
        if not text.has_columns:
            continue
        parts, place_name = [text, *text.columns.linked_columns], text.get_layout()
        for part in parts:
            height = part.dxf.char_height
            if height > 0:
                part.text = _PARAGRAPH.sub(lambda m: f"\\p{_rescale(m[1], 1 / height)};", part.text)
        text._columns = None
        text.discard_xdata("ACAD")
        for part in parts[1:] if place_name is not None else ():
            data = {k: v for k, v in part.dxfattribs().items() if k not in ("handle", "owner", "paperspace")}
            place_name.add_mtext(part.text, dxfattribs=data)


def _rescale(settings: str, scale: float) -> str:
    output, tabs_list = [], False
    for chunk in settings.split(","):
        key = re.match(r"[a-zA-Z]*", chunk.lstrip("x"))[0][:1]
        if key:
            tabs_list = key == "t" or (tabs_list and key in "cr" and chunk[:1] in "cr")
        if tabs_list or key in ("i", "l", "r", "b", "a"):
            chunk = _NUMBER.sub(lambda n: f"{float(n[0]) * scale:.6g}", chunk)
        output.append(chunk)
    return ",".join(output)


def _are_missing(document) -> bool:
    there_is = {e.dxftype() for e in document.entitydb.values()}
    return any(c.dxf.get("is_an_entity") and c.dxf.get("instance_count", 0) and c.dxf.name not in there_is for c in document.classes)


def _rescue(dwg: Path, document) -> int:
    from ezdxf.proxygraphic import ProxyGraphic

    raw_data = dwg.with_suffix(".json")
    _spawn([READER, "-v0", "-O", "JSON", "-o", raw_data.name, dwg.name], str(dwg.parent))
    try:
        objects = json.loads(raw_data.read_text(encoding="utf-8", errors="replace"), strict=False)["OBJECTS"]
    except (OSError, ValueError, KeyError):
        return 0
    lost = {o["handle"][-1]: o for o in objects if o.get("entity") == "UNKNOWN_ENT" and o.get("preview")}
    if not lost:
        return 0
    own_items = {h[-1]: b["handle"][-1] for b in objects if b.get("object") == "BLOCK_HEADER" for h in b.get("inserts") or ()}
    layers = {int(c.dxf.handle, 16): c.dxf.name for c in document.layers}
    done_count = 0
    for block in objects:
        if block.get("object") != "BLOCK_HEADER":
            continue
        registry = document.entitydb.get(f"{block['handle'][-1]:X}")
        place_name = document.blocks.get(registry.dxf.name) if registry is not None and registry.dxftype() == "BLOCK_RECORD" else None
        if place_name is None:
            continue
        for reference in block.get("entities") or ():
            object_item = lost.pop(reference[-1], None)
            if object_item is None:
                continue
            attributes = {"layer": layers.get((object_item.get("layer") or [0])[-1], "0")}
            drawing = bytes.fromhex(object_item["preview"])
            theirs = document.entitydb.get(f"{own_items.get(reference[-1], 0):X}")
            if theirs is not None and theirs.dxftype() == "BLOCK_RECORD" and (spot := _matrix(drawing)):
                insertion = place_name.add_blockref(theirs.dxf.name, (0, 0, 0), dxfattribs=attributes)
                insertion.transform(spot)
                done_count += 1
                continue
            try:
                pieces = list(ProxyGraphic(drawing, document).virtual_entities())
            except Exception:
                continue
            if pieces:
                new_item = document.blocks.new_anonymous_block()
                for piece in pieces:
                    new_item.add_entity(piece)
                place_name.add_blockref(new_item.name, (0, 0, 0), dxfattribs=attributes)
                done_count += 1
    return done_count


def _matrix(drawing: bytes):
    from ezdxf.math import Matrix44

    if len(drawing) < 144 or struct.unpack_from("<LL", drawing, 8) != (136, 29):
        return None
    m = Matrix44(struct.unpack_from("<16d", drawing, 16))
    m.transpose()
    return m
