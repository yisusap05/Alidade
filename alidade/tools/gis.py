from __future__ import annotations

import contextlib
import datetime
import re
import sqlite3
import struct
from pathlib import Path

from ..processes import ConversionError
from .coordinates import DEGREES, System, by_epsg, by_wkt, points_of, prj_text, move_by

_LAYERS = {"Point": "points", "LineString": "lines", "Polygon": "areas"}


def _element(kind: str, coordinates: object, properties: dict) -> dict:
    return {"type": "Feature", "properties": {k: v for k, v in properties.items() if v not in (None, "")}, "geometry": {"type": kind, "coordinates": coordinates}}


def _area(ring: list) -> float:
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1])) / 2


def _inside(p: list, ring: list) -> bool:
    x, y, inside = p[0], p[1], False
    for a, b in zip(ring, ring[1:] + ring[:1]):
        if (a[1] > y) != (b[1] > y) and x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0]:
            inside = not inside
    return inside


def group_items(rings: list[list]) -> list[list[list]]:
    rings = [a for a in rings if len(a) >= 3]
    outside = [[a] for a in rings if _area(a) <= 0]
    for gap in (a for a in rings if _area(a) > 0):
        house = [f for f in outside if _inside(gap[0], f[0])]
        if house:
            min(house, key=lambda f: abs(_area(f[0]))).append(gap)
        else:
            outside.append([gap])
    return outside


def _sibling(shp: Path, ext: str) -> Path | None:
    return next((p for p in shp.parent.iterdir() if p.suffix.lower() == ext and p.stem.lower() == shp.stem.lower()), None)


def _read_dbf(path: Path, cpg: Path | None) -> list[dict | None]:
    data = path.read_bytes()
    total, start, length = struct.unpack("<IHH", data[4:12])
    code = cpg.read_text("ascii", "ignore").strip().lower() if cpg else ""
    code = {"": "", "65001": "utf-8", "utf8": "utf-8", "1252": "cp1252", "ansi 1252": "cp1252"}.get(code, code)
    code = {"88591": "latin-1", "8859-1": "latin-1"}.get(code, code) or {0x03: "cp1252", 0x57: "cp1252", 0x01: "cp437", 0x02: "cp850"}.get(data[29], "")

    def text(b: bytes) -> str:
        b = b.split(b"\0")[0].rstrip()
        for c in (code, "utf-8", "cp1252"):
            with contextlib.suppress(UnicodeDecodeError, LookupError):
                if c:
                    return b.decode(c)
        return b.decode("latin-1")

    fields, i = [], 32
    while i + 32 <= start and data[i] != 0x0D:
        fields.append((text(data[i : i + 11]), chr(data[i + 11]), data[i + 16]))
        i += 32
    rows: list[dict | None] = []
    for n in range(total):
        row = data[start + n * length : start + (n + 1) * length]
        if len(row) < length:
            break
        if row[:1] == b"*":
            rows.append(None)
            continue
        values, j = {}, 1
        for name, kind, width in fields:
            raw_data = text(row[j : j + width]).strip()
            j += width
            value: object = raw_data
            if kind in "NF" and raw_data:
                try:
                    value = int(raw_data) if re.fullmatch(r"[+-]?\d+", raw_data) else float(raw_data)
                except ValueError:
                    value = None
            elif kind == "D" and re.fullmatch(r"\d{8}", raw_data):
                value = f"{raw_data[:4]}-{raw_data[4:6]}-{raw_data[6:]}"
            elif kind == "L":
                value = {"Y": True, "T": True, "N": False, "F": False}.get(raw_data.upper())
            elif kind in "MBGP":
                value = None
            values[name] = value
        rows.append(values)
    return rows


def _figure(body: bytes) -> list[tuple[str, list]]:
    kind = struct.unpack_from("<i", body)[0]
    base, z = kind % 10, 10 <= kind < 20
    if kind == 0:
        return []
    if kind == 31 or base not in (1, 3, 5, 8):
        raise ConversionError("The Shapefile has 3D surfaces, which aren't supported.")
    if base == 1:
        values = struct.unpack_from("<3d" if z else "<2d", body, 4)
        return [("Point", list(values))]
    parts = [0]
    if base == 8:
        n = struct.unpack_from("<i", body, 36)[0]
        i = 40
    else:
        how_many, n = struct.unpack_from("<2i", body, 36)
        parts = list(struct.unpack_from(f"<{how_many}i", body, 44))
        i = 44 + 4 * how_many
    xy = struct.unpack_from(f"<{2 * n}d", body, i)
    heights = struct.unpack_from(f"<{n}d", body, i + 16 * n + 16) if z else ()
    points = [[xy[2 * k], xy[2 * k + 1], *([heights[k]] if z else [])] for k in range(n)]
    if base == 8:
        return [("Point", p) for p in points]
    chunks = [points[a:b] for a, b in zip(parts, parts[1:] + [n])]
    return [("LineString", t) for t in chunks if len(t) > 1] if base == 3 else [("Polygon", p) for p in group_items(chunks)]


def _without_system(elements: list[dict], missing: str) -> System:
    if all(abs(p[0]) <= 180 and abs(p[1]) <= 90 for e in elements for p in points_of(e["geometry"])):
        return DEGREES
    raise ConversionError(missing)


def read_shp(path: Path) -> list[dict]:
    data = path.read_bytes()
    if len(data) < 100 or struct.unpack(">i", data[:4])[0] != 9994:
        raise ConversionError(f"{path.name} isn't a valid Shapefile.")
    dbf, prj = _sibling(path, ".dbf"), _sibling(path, ".prj")
    rows = _read_dbf(dbf, _sibling(path, ".cpg")) if dbf else []
    elements, i, n = [], 100, 0
    try:
        while i + 12 <= len(data):
            length = struct.unpack(">i", data[i + 4 : i + 8])[0] * 2
            row = rows[n] if n < len(rows) else {}
            if row is not None:
                elements += [_element(t, c, row) for t, c in _figure(data[i + 8 : i + 8 + length])]
            i, n = i + 8 + length, n + 1
    except struct.error as e:
        raise ConversionError(f"{path.name} is incomplete.") from e
    if not elements:
        return []
    system = by_wkt(prj.read_text("utf-8", "replace")) if prj else _without_system(
        elements, f"{path.stem}.prj is missing: without it there's no way to know which coordinates the map uses. Keep it next to the .shp file.")
    return move_by(elements, system.to_degrees)


def _dbf_names(keys: list[str]) -> dict[str, str]:
    places_held: dict[str, str] = {}
    for key in keys:
        base = (re.sub(r"\W+", "_", key).strip("_") or "field").encode()[:10].decode("utf-8", "ignore")
        name, n = base, 1
        while name.lower() in (p.lower() for p in places_held.values()):
            n += 1
            queue = f"_{n}"
            name = base.encode()[: 10 - len(queue)].decode("utf-8", "ignore") + queue
        places_held[key] = name
    return places_held


def _write_dbf(path: Path, elements: list[dict]) -> None:
    keys = list(dict.fromkeys(k for e in elements for k in e["properties"] if k != "coordTimes")) or ["id"]
    columns = []
    for key, name in _dbf_names(keys).items():
        values = [e["properties"].get(key) for e in elements]
        there_is = [v for v in values if v is not None]
        if key == "id" and not there_is:
            there_is = values = list(range(1, len(elements) + 1))
        if there_is and all(isinstance(v, bool) for v in there_is):
            columns.append((name, "L", 1, 0, [b"?" if v is None else b"T" if v else b"F" for v in values]))
            continue
        if there_is and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in there_is):
            integer = all(isinstance(v, int) for v in there_is)
            texts = ["" if v is None else str(v) if integer else f"{v:.15g}" for v in values]
            if not integer:
                decimals = min(12, max((len(t.partition(".")[2]) for t in texts if "e" not in t), default=0) or 1)
                texts = ["" if v is None else f"{v:.{decimals}f}" for v in values]
            if (width := max(map(len, texts))) <= 24:
                columns.append((name, "N", width or 1, 0 if integer else decimals, [t.rjust(width or 1).encode() for t in texts]))
                continue
        raw_files = [b"" if v is None else str(v).replace("\n", " ").encode()[:254].decode("utf-8", "ignore").encode() for v in values]
        width = max(1, *map(len, raw_files))
        columns.append((name, "C", width, 0, [c.ljust(width) for c in raw_files]))
    today = datetime.date.today()
    with path.open("wb") as f:
        f.write(struct.pack("<4B I 2H 20x", 3, today.year - 1900, today.month, today.day, len(elements), 33 + 32 * len(columns), 1 + sum(c[2] for c in columns)))
        for name, kind, width, decimals, _ in columns:
            f.write(name.encode().ljust(11, b"\0") + kind.encode() + bytes(4) + bytes([width, decimals]) + bytes(14))
        f.write(b"\r")
        for n in range(len(elements)):
            f.write(b" " + b"".join(c[4][n] for c in columns))
        f.write(b"\x1a")


def _write_layer(path: Path, kind: str, elements: list[dict], system: System) -> None:
    with_z = any(len(p) > 2 for e in elements for p in points_of(e["geometry"]))
    number = {"Point": 1, "LineString": 3, "Polygon": 5}[kind] + (10 if with_z else 0)
    height = lambda p: float(p[2]) if len(p) > 2 else 0.0
    bodies, all_items = [], []
    for e in elements:
        c = e["geometry"]["coordinates"]
        if kind == "Point":
            all_items.append(c)
            bodies.append(struct.pack("<i2d", number, c[0], c[1]) + (struct.pack("<2d", height(c), 0.0) if with_z else b""))
            continue
        chunks = [c] if kind == "LineString" else []
        for k, ring in enumerate(c if kind == "Polygon" else ()):
            ring = ring if ring[0][:2] == ring[-1][:2] else [*ring, ring[0]]
            chunks.append(ring[::-1] if (_area(ring) > 0) == (k == 0) else ring)
        points = [p for t in chunks for p in t]
        all_items += points
        xs, ys, zs = [p[0] for p in points], [p[1] for p in points], [height(p) for p in points]
        beginnings = [sum(map(len, chunks[:k])) for k in range(len(chunks))]
        body = struct.pack("<i4d2i", number, min(xs), min(ys), max(xs), max(ys), len(chunks), len(points)) + struct.pack(f"<{len(beginnings)}i", *beginnings)
        body += struct.pack(f"<{2 * len(points)}d", *(v for p in points for v in p[:2]))
        if with_z:
            body += struct.pack(f"<2d{len(zs)}d", min(zs), max(zs), *zs)
        bodies.append(body)
    zs = [height(p) for p in all_items]
    box = struct.pack("<8d", min(p[0] for p in all_items), min(p[1] for p in all_items), max(p[0] for p in all_items), max(p[1] for p in all_items), min(zs), max(zs), 0, 0)

    def header(words: int) -> bytes:
        return struct.pack(">i20xi", 9994, words) + struct.pack("<2i", 1000, number) + box

    spot = 50
    index, figures = b"", b""
    indexes, pieces = [], []
    for n, body in enumerate(bodies, 1):
        indexes.append(struct.pack(">2i", spot, len(body) // 2))
        pieces.append(struct.pack(">2i", n, len(body) // 2) + body)
        spot += 4 + len(body) // 2
    index, figures = b"".join(indexes), b"".join(pieces)
    path.write_bytes(header(spot) + figures)
    path.with_suffix(".shx").write_bytes(header(50 + 4 * len(bodies)) + index)
    _write_dbf(path.with_suffix(".dbf"), elements)
    path.with_suffix(".prj").write_text(prj_text(system), encoding="ascii")
    path.with_suffix(".cpg").write_text("UTF-8", encoding="ascii")


def write_shp(elements: list[dict], target: Path, system: System = DEGREES) -> Path:
    if system.kind != "degrees":
        elements = move_by(elements, system.from_degrees)
    groups = {t: [e for e in elements if e["geometry"]["type"] == t] for t in _LAYERS}
    groups = {t: g for t, g in groups.items() if g}
    paths = {t: target if len(groups) == 1 else target.with_stem(f"{target.stem} {_LAYERS[t]}") for t in groups}
    for path in paths.values():
        for ext in (".shp", ".shx", ".dbf", ".prj", ".cpg"):
            if (other := path.with_suffix(ext)).exists() and not (path == target and target.exists()):
                raise ConversionError(f"There's already a file called {other.name} there. Move it or choose another folder.")
    for kind, group in groups.items():
        _write_layer(paths[kind], kind, group, system)
    return next(iter(paths.values()))


def _read_wkb(b: bytes, i: int = 0) -> tuple[list[tuple[str, list]], int]:
    order = "<" if b[i] else ">"
    raw_data = struct.unpack_from(order + "I", b, i + 1)[0]
    i += 5
    dim = 2
    if raw_data & 0xE0000000:
        dim += bool(raw_data & 0x80000000) + bool(raw_data & 0x40000000)
        with_z = bool(raw_data & 0x80000000)
        i += 4 if raw_data & 0x20000000 else 0
        kind = raw_data & 0xFF
    else:
        kind, class_name = raw_data % 1000, raw_data // 1000
        with_z = class_name in (1, 3)
        dim += {0: 0, 1: 1, 2: 1, 3: 2}.get(class_name, 0)

    def points(n: int) -> list:
        nonlocal i
        v = struct.unpack_from(f"{order}{n * dim}d", b, i)
        i += 8 * n * dim
        return [list(v[k * dim : k * dim + (3 if with_z else 2)]) for k in range(n)]

    def how_many_files() -> int:
        nonlocal i
        i += 4
        return struct.unpack_from(order + "I", b, i - 4)[0]

    if kind == 1:
        p = points(1)[0]
        return ([("Point", p)] if p[0] == p[0] else []), i
    if kind == 2:
        line = points(how_many_files())
        return ([("LineString", line)] if len(line) > 1 else []), i
    if kind == 3:
        rings = [points(how_many_files()) for _ in range(how_many_files())]
        return ([("Polygon", rings)] if rings else []), i
    if kind in (4, 5, 6, 7):
        output = []
        for _ in range(how_many_files()):
            chunk, i = _read_wkb(b, i)
            output += chunk
        return output, i
    raise ConversionError("The GeoPackage has curves or surfaces that aren't supported.")


def _wkb(geometry: dict) -> bytes:
    c, kind = geometry["coordinates"], geometry["type"]
    with_z = all(len(p) > 2 for p in points_of(geometry))
    head = struct.pack("<BI", 1, {"Point": 1, "LineString": 2, "Polygon": 3}[kind] + (1000 if with_z else 0))
    row = lambda ps: b"".join(struct.pack("<3d" if with_z else "<2d", *p[: 3 if with_z else 2]) for p in ps)
    if kind == "Point":
        return head + row([c])
    if kind == "LineString":
        return head + struct.pack("<I", len(c)) + row(c)
    return head + struct.pack("<I", len(c)) + b"".join(struct.pack("<I", len(a)) + row(a) for a in c)


def _quotes(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def read_gpkg(path: Path) -> list[dict]:
    try:
        with contextlib.closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as base:
            layers = base.execute("SELECT g.table_name, g.column_name, g.srs_id, s.organization, s.organization_coordsys_id, s.definition FROM gpkg_geometry_columns g "
                                 "LEFT JOIN gpkg_spatial_ref_sys s ON s.srs_id = g.srs_id").fetchall()
            output: list[dict] = []
            for table, column, srs, who, code, text in layers:
                cursor = base.execute(f"SELECT * FROM {_quotes(table)}")
                names = [d[0] for d in cursor.description]
                key = {f[1] for f in base.execute(f"PRAGMA table_info({_quotes(table)})") if f[5]}
                spot = next(k for k, n in enumerate(names) if n.lower() == column.lower())
                elements = []
                for row in cursor:
                    b = row[spot]
                    if not isinstance(b, bytes) or b[:2] != b"GP" or b[3] & 0x10:
                        continue
                    properties = {n: v for k, (n, v) in enumerate(zip(names, row)) if k != spot and n not in key and not isinstance(v, bytes)}
                    if len(layers) > 1:
                        properties["layer"] = table
                    on_accent = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}[b[3] >> 1 & 7]
                    elements += [_element(t, c, properties) for t, c in _read_wkb(b, 8 + on_accent)[0]]
                if not elements:
                    continue
                if srs in (0, -1):
                    system = _without_system(elements, f"The layer “{table}” doesn't say which coordinates it uses.")
                else:
                    system = (by_epsg(int(code)) if str(who).upper() == "EPSG" else None) or by_wkt(text or "")
                output += move_by(elements, system.to_degrees)
            return output
    except (sqlite3.Error, struct.error, StopIteration, KeyError, IndexError) as e:
        raise ConversionError(f"{path.name} isn't a valid GeoPackage with maps inside.") from e


def write_gpkg(elements: list[dict], target: Path, system: System = DEGREES) -> Path:
    if system.kind != "degrees":
        elements = move_by(elements, system.from_degrees)
    target.unlink(missing_ok=True)
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    with contextlib.closing(sqlite3.connect(target)) as base:
        base.executescript("""
            PRAGMA application_id = 1196444487; PRAGMA user_version = 10300;
            CREATE TABLE gpkg_spatial_ref_sys (srs_name TEXT NOT NULL, srs_id INTEGER NOT NULL PRIMARY KEY, organization TEXT NOT NULL,
                organization_coordsys_id INTEGER NOT NULL, definition TEXT NOT NULL, description TEXT);
            CREATE TABLE gpkg_contents (table_name TEXT NOT NULL PRIMARY KEY, data_type TEXT NOT NULL, identifier TEXT UNIQUE, description TEXT DEFAULT '',
                last_change DATETIME NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), min_x DOUBLE, min_y DOUBLE, max_x DOUBLE, max_y DOUBLE, srs_id INTEGER,
                CONSTRAINT fk_gc_r_srs_id FOREIGN KEY (srs_id) REFERENCES gpkg_spatial_ref_sys(srs_id));
            CREATE TABLE gpkg_geometry_columns (table_name TEXT NOT NULL, column_name TEXT NOT NULL, geometry_type_name TEXT NOT NULL, srs_id INTEGER NOT NULL,
                z TINYINT NOT NULL, m TINYINT NOT NULL, CONSTRAINT pk_geom_cols PRIMARY KEY (table_name, column_name), CONSTRAINT uk_gc_table_name UNIQUE (table_name),
                CONSTRAINT fk_gc_tn FOREIGN KEY (table_name) REFERENCES gpkg_contents(table_name),
                CONSTRAINT fk_gc_srs FOREIGN KEY (srs_id) REFERENCES gpkg_spatial_ref_sys (srs_id));
        """)
        systems = [("Undefined Cartesian", -1, "NONE", -1, "undefined", ""), ("Undefined geographic", 0, "NONE", 0, "undefined", ""),
                    ("WGS 84", 4326, "EPSG", 4326, prj_text(DEGREES), "")]
        if system.kind != "degrees":
            systems.append((system.name, system.epsg, "EPSG", system.epsg, prj_text(system), ""))
        base.executemany("INSERT INTO gpkg_spatial_ref_sys VALUES (?,?,?,?,?,?)", systems)
        for kind, layer in _LAYERS.items():
            group = [e for e in elements if e["geometry"]["type"] == kind]
            if not group:
                continue
            columns: dict[str, str] = {}
            for e in group:
                for k, v in e["properties"].items():
                    if k == "coordTimes":
                        continue
                    class_name = "BOOLEAN" if isinstance(v, bool) else "INTEGER" if isinstance(v, int) and abs(v) < 2**63 else "REAL" if isinstance(v, float) else "TEXT"
                    before = columns.get(k, class_name)
                    columns[k] = class_name if before == class_name else "REAL" if {before, class_name} == {"INTEGER", "REAL"} else "TEXT"
            used_ones, names = {"fid", "geom"}, {}
            for k in columns:
                name, n = k, 1
                while name.lower() in used_ones:
                    n += 1
                    name = f"{k}_{n}"
                used_ones.add(name.lower())
                names[k] = name
            definition = "".join(f", {_quotes(names[k])} {t}" for k, t in columns.items())
            base.execute(f"CREATE TABLE {layer} (fid INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL, geom {kind.upper()}{definition})")
            points = [p for e in group for p in points_of(e["geometry"])]
            xs, ys = [p[0] for p in points], [p[1] for p in points]
            srs = system.epsg if system.kind != "degrees" else 4326
            base.execute("INSERT INTO gpkg_contents VALUES (?,?,?,?,?,?,?,?,?,?)", (layer, "features", layer, "", now, min(xs), min(ys), max(xs), max(ys), srs))
            base.execute("INSERT INTO gpkg_geometry_columns VALUES (?,?,?,?,?,?)", (layer, "geom", kind.upper(), srs, 2 if any(len(p) > 2 for p in points) else 0, 0))
            rows = []
            for e in group:
                values = [e["properties"].get(k) for k in columns]
                values = [v if v is None or isinstance(v, (int, float)) and t != "TEXT" else str(v) for v, t in zip(values, columns.values())]
                rows.append((b"GP\0\x01" + struct.pack("<i", srs) + _wkb(e["geometry"]), *values))
            base.executemany(f"INSERT INTO {layer} (geom{''.join(', ' + _quotes(names[k]) for k in columns)}) VALUES ({','.join('?' * (len(columns) + 1))})", rows)
        base.commit()
    return target
