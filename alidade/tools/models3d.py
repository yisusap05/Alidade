from __future__ import annotations

import json
import struct
import zipfile
from pathlib import Path

import numpy as np

from ..processes import ConversionError

Mesh = tuple[np.ndarray, np.ndarray]
_MAX_BYTES = 400_000_000


def _weld(triangles: np.ndarray) -> Mesh:
    points, indexes = np.unique(triangles.reshape(-1, 3), axis=0, return_inverse=True)
    return points.astype(np.float64), indexes.reshape(-1, 3)


def _read_stl(data: bytes) -> Mesh:
    if len(data) >= 84:
        how_many_files = struct.unpack_from("<I", data, 80)[0]
        if len(data) >= 84 + how_many_files * 50 and how_many_files:
            registry = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
            return _weld(np.frombuffer(data, registry, how_many_files, 84)["v"])
    numbers = [
        [float(n) for n in line.split()[1:4]]
        for line in data.decode("ascii", errors="ignore").splitlines()
        if line.strip().startswith("vertex")
    ]
    return _weld(np.array(numbers).reshape(-1, 3, 3))


def _read_obj(data: bytes) -> Mesh:
    vertices, faces = [], []
    for line in data.decode("utf-8", errors="ignore").splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "v":
            vertices.append([float(n) for n in parts[1:4]])
        elif parts[0] == "f":
            indexes = [int(p.split("/")[0]) for p in parts[1:]]
            indexes = [i - 1 if i > 0 else len(vertices) + i for i in indexes]
            faces += [[indexes[0], indexes[k], indexes[k + 1]] for k in range(1, len(indexes) - 1)]
    return np.array(vertices, dtype=np.float64), np.array(faces, dtype=np.int64)


_PLY_TYPES = {
    "char": "i1", "int8": "i1", "uchar": "u1", "uint8": "u1", "short": "i2", "int16": "i2",
    "ushort": "u2", "uint16": "u2", "int": "i4", "int32": "i4", "uint": "u4", "uint32": "u4",
    "float": "f4", "float32": "f4", "double": "f8", "float64": "f8",
}


def _read_ply(data: bytes) -> Mesh:
    end = data.index(b"end_header")
    start = data.index(b"\n", end) + 1
    fmt, elements = "ascii", []
    for line in data[:end].decode("ascii", errors="ignore").splitlines():
        parts = line.split()
        if parts[:1] == ["format"]:
            fmt = parts[1]
        elif parts[:1] == ["element"]:
            elements.append((parts[1], int(parts[2]), []))
        elif parts[:1] == ["property"]:
            elements[-1][2].append(parts[1:])
    vertices, faces = [], []
    order = "<" if "little" in fmt else ">"
    chips = iter(data[start:].split()) if fmt == "ascii" else None
    position = start

    def read(kind: str) -> float:
        nonlocal position
        if chips is not None:
            return float(next(chips))
        code = np.dtype(order + _PLY_TYPES[kind])
        value = np.frombuffer(data, code, 1, position)[0]
        position += code.itemsize
        return value

    for name, how_many_files, properties in elements:
        if name == "vertex" and chips is None and all(p[0] != "list" for p in properties):
            registry = np.dtype([(p[1], order + _PLY_TYPES[p[0]]) for p in properties])
            table = np.frombuffer(data, registry, how_many_files, position)
            position += registry.itemsize * how_many_files
            vertices = np.column_stack([table["x"], table["y"], table["z"]])
            continue
        for _ in range(how_many_files):
            row = {}
            for p in properties:
                if p[0] == "list":
                    row[p[3]] = [int(read(p[2])) for _ in range(int(read(p[1])))]
                else:
                    row[p[1]] = read(p[0])
            if name == "vertex":
                vertices.append([row["x"], row["y"], row["z"]])
            elif name == "face":
                indexes = row.get("vertex_indices") or row.get("vertex_index") or []
                faces += [[indexes[0], indexes[k], indexes[k + 1]] for k in range(1, len(indexes) - 1)]
    return np.array(vertices, dtype=np.float64), np.array(faces, dtype=np.int64)


def _node_matrix(node: dict) -> np.ndarray:
    if "matrix" in node:
        return np.array(node["matrix"], dtype=np.float64).reshape(4, 4).T
    x, y, z, w = node.get("rotation", [0, 0, 0, 1])
    turn = np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])
    matrix = np.eye(4)
    matrix[:3, :3] = turn * np.array(node.get("scale", [1, 1, 1]))
    matrix[:3, 3] = node.get("translation", [0, 0, 0])
    return matrix


def _read_glb(data: bytes) -> Mesh:
    if data[:4] != b"glTF":
        raise ConversionError("The GLB is damaged.")
    length = struct.unpack_from("<I", data, 12)[0]
    scene = json.loads(data[20 : 20 + length])
    binary = data[28 + length :]
    if "KHR_draco_mesh_compression" in scene.get("extensionsRequired", []):
        raise ConversionError("The GLB uses Draco compression, which can't be read.")
    kinds = {5121: "<u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}

    def accessor(index: int) -> np.ndarray:
        a = scene["accessors"][index]
        view_item = scene["bufferViews"][a["bufferView"]]
        kind = np.dtype(kinds[a["componentType"]])
        width = {"SCALAR": 1, "VEC3": 3}[a["type"]]
        jump = view_item.get("byteStride") or kind.itemsize * width
        base = view_item.get("byteOffset", 0) + a.get("byteOffset", 0)
        return np.ndarray((a["count"], width), kind, binary, base, (jump, kind.itemsize))

    vertices, faces, offset = [], [], 0

    def walk(index: int, parent_item: np.ndarray) -> None:
        nonlocal offset
        node = scene["nodes"][index]
        matrix = parent_item @ _node_matrix(node)
        if "mesh" in node:
            for part in scene["meshes"][node["mesh"]]["primitives"]:
                if part.get("mode", 4) != 4:
                    continue
                v = accessor(part["attributes"]["POSITION"]).astype(np.float64)
                f = accessor(part["indexes"]).reshape(-1, 3) if "indexes" in part else np.arange(len(v)).reshape(-1, 3)
                vertices.append(v @ matrix[:3, :3].T + matrix[:3, 3])
                faces.append(f.astype(np.int64) + offset)
                offset += len(v)
        for child in node.get("children", []):
            walk(child, matrix)

    scenes = scene.get("scenes") or [{"nodes": range(len(scene["nodes"]))}]
    for root in scenes[scene.get("scene", 0)].get("nodes", []):
        walk(root, np.eye(4))
    if not vertices:
        raise ConversionError("The GLB has no geometry.")
    v = np.concatenate(vertices)
    return np.column_stack([v[:, 0], -v[:, 2], v[:, 1]]), np.concatenate(faces)


def _read_3mf(path: Path) -> Mesh:
    from lxml import etree

    vertices, faces, offset = [], [], 0
    with zipfile.ZipFile(path) as package:
        for name in package.namelist():
            if not name.lower().endswith(".model"):
                continue
            if package.getinfo(name).file_size > _MAX_BYTES:
                raise ConversionError("The model is too large.")
            root = etree.fromstring(package.read(name), etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True))
            for mesh in root.iter("{*}mesh"):
                v = [[float(n.get(e)) for e in "xyz"] for n in mesh.iter("{*}vertex")]
                f = [[int(n.get(e)) + offset for e in ("v1", "v2", "v3")] for n in mesh.iter("{*}triangle")]
                vertices += v
                faces += f
                offset += len(v)
    return np.array(vertices, dtype=np.float64), np.array(faces, dtype=np.int64)


def read(source: Path) -> Mesh:
    if source.stat().st_size > _MAX_BYTES:
        raise ConversionError("The model is too large (over 400 MB).")
    ext = source.suffix.lower()
    readers = {".stl": _read_stl, ".obj": _read_obj, ".ply": _read_ply, ".glb": _read_glb}
    try:
        mesh = _read_3mf(source) if ext == ".3mf" else readers[ext](source.read_bytes())
    except ConversionError:
        raise
    except Exception as e:
        raise ConversionError(f"Couldn't read {source.name}: the model is damaged.") from e
    if not len(mesh[0]) or not len(mesh[1]):
        raise ConversionError("The model has no triangles.")
    if mesh[1].min() < 0 or mesh[1].max() >= len(mesh[0]):
        raise ConversionError("The model has faces that point to vertices that don't exist.")
    return mesh


def _normals(v: np.ndarray, f: np.ndarray) -> np.ndarray:
    t = v[f]
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    length = np.linalg.norm(n, axis=1, keepdims=True)
    return n / np.where(length == 0, 1, length)


def write(mesh: Mesh, target: Path) -> Path:
    v, f = mesh
    ext = target.suffix.lower()
    if ext == ".stl":
        registry = np.zeros(len(f), np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
        registry["n"], registry["v"] = _normals(v, f), v[f]
        target.write_bytes(b"Alidade".ljust(80, b"\0") + struct.pack("<I", len(f)) + registry.tobytes())
    elif ext == ".obj":
        with target.open("w", encoding="ascii", newline="\n") as file:
            np.savetxt(file, v, fmt="v %.6g %.6g %.6g")
            np.savetxt(file, f + 1, fmt="f %d %d %d")
    elif ext == ".ply":
        header = (f"ply\nformat binary_little_endian 1.0\nelement vertex {len(v)}\nproperty float x\n"
                    f"property float y\nproperty float z\nelement face {len(f)}\n"
                    "property list uchar int vertex_indices\nend_header\n")
        faces = np.zeros(len(f), np.dtype([("n", "u1"), ("i", "<i4", 3)]))
        faces["n"], faces["i"] = 3, f
        target.write_bytes(header.encode() + v.astype("<f4").tobytes() + faces.tobytes())
    elif ext == ".glb":
        t = v[f].reshape(-1, 3)
        points = np.column_stack([t[:, 0], t[:, 2], -t[:, 1]]).astype("<f4")
        n = np.repeat(_normals(v, f), 3, axis=0)
        normals = np.column_stack([n[:, 0], n[:, 2], -n[:, 1]]).astype("<f4")
        binary = points.tobytes() + normals.tobytes()
        scene = {
            "asset": {"version": "2.0", "generator": "Alidade"}, "scene": 0,
            "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
            "materials": [{"pbrMetallicRoughness": {"baseColorFactor": [0.8, 0.8, 0.82, 1], "metallicFactor": 0, "roughnessFactor": 0.7}, "doubleSided": True}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1}, "material": 0}]}],
            "buffers": [{"byteLength": len(binary)}],
            "bufferViews": [{"buffer": 0, "byteOffset": i * points.nbytes, "byteLength": points.nbytes, "target": 34962} for i in (0, 1)],
            "accessors": [
                {"bufferView": 0, "componentType": 5126, "count": len(points), "type": "VEC3",
                 "min": points.min(axis=0).tolist(), "max": points.max(axis=0).tolist()},
                {"bufferView": 1, "componentType": 5126, "count": len(points), "type": "VEC3"}],
        }
        text = json.dumps(scene).encode()
        text += b" " * (-len(text) % 4)
        target.write_bytes(
            struct.pack("<4sII", b"glTF", 2, 28 + len(text) + len(binary))
            + struct.pack("<I4s", len(text), b"JSON") + text
            + struct.pack("<I4s", len(binary), b"BIN\0") + binary)
    elif ext == ".3mf":
        vertices = "".join(f'<vertex x="{x:.6g}" y="{y:.6g}" z="{z:.6g}"/>' for x, y, z in v)
        faces = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in f)
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as package:
            package.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
            package.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
            package.writestr("3D/3dmodel.model", '<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources><object id="1" type="model"><mesh><vertices>' + vertices + "</vertices><triangles>" + faces + '</triangles></mesh></object></resources><build><item objectid="1"/></build></model>')
    elif ext == ".png":
        _draw(mesh).save(target)
    else:
        raise ConversionError(f"Can't write {target.suffix}.")
    return target


def convert(source: Path, target: Path) -> Path:
    return write(read(source), target)


def _draw(mesh: Mesh, side: int = 1200):
    from PIL import Image, ImageDraw

    v, f = mesh
    if len(f) > 400_000:
        f = f[:: len(f) // 400_000 + 1]
    a, b = np.radians(-35), np.radians(-62)
    gz = np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1]])
    gx = np.array([[1, 0, 0], [0, np.cos(b), -np.sin(b)], [0, np.sin(b), np.cos(b)]])
    p = (v - (v.min(axis=0) + v.max(axis=0)) / 2) @ gz.T @ gx.T
    p -= (p.min(axis=0) + p.max(axis=0)) / 2
    span = max(float(np.ptp(p[:, 0])), float(np.ptp(p[:, 1])), 1e-9)
    large = side * 2
    xy = np.column_stack([p[:, 0], -p[:, 1]]) * (large * 0.86 / span) + large / 2
    light_level = np.array([0.35, 0.45, 0.82])
    glow = 0.28 + 0.72 * np.abs(_normals(p, f) @ (light_level / np.linalg.norm(light_level)))
    colors = (glow[:, None] * np.array([150, 176, 255])).astype(int)
    image = Image.new("RGB", (large, large), (24, 26, 31))
    drawing = ImageDraw.Draw(image)
    for i in np.argsort(p[f][:, :, 2].mean(axis=1)):
        drawing.polygon([tuple(q) for q in xy[f[i]]], fill=tuple(colors[i]))
    return image.resize((side, side), Image.Resampling.LANCZOS)


def _sheet_bg(heights: np.ndarray, step: float) -> Mesh:
    rows, columns = heights.shape
    x, y = np.meshgrid(np.arange(columns) * step, np.arange(rows)[::-1] * step)
    top = np.column_stack([x.ravel(), y.ravel(), heights.ravel()])
    bottom = np.column_stack([x.ravel(), y.ravel(), np.zeros(heights.size)])
    n = heights.size
    i = np.arange(n).reshape(rows, columns)
    a, b, c, d = (s.ravel() for s in (i[:-1, :-1], i[:-1, 1:], i[1:, :-1], i[1:, 1:]))
    covers = np.concatenate([np.column_stack([a, c, b]), np.column_stack([b, c, d])])
    border = np.concatenate([i[0, :-1], i[:-1, -1], i[-1, :0:-1], i[:0:-1, 0]])
    next_one = np.roll(border, -1)
    sides = np.concatenate([
        np.column_stack([border, next_one, border + n]),
        np.column_stack([next_one, next_one + n, border + n]),
    ])
    return np.concatenate([top, bottom]), np.concatenate([covers, covers[:, ::-1] + n, sides])


def lithophane(source: Path, target: Path, width_mm: float = 120, points: int = 360) -> Path:
    from PIL import Image, ImageOps

    from .image import _rgb, open_item

    gray = ImageOps.autocontrast(_rgb(open_item(source)).convert("L"), cutoff=0.5)
    height = max(2, round(points * gray.height / gray.width))
    light_level = np.asarray(gray.resize((points, height), Image.Resampling.LANCZOS)).astype(np.float64) / 255
    step = width_mm / (points - 1)
    heights = 0.8 + (1 - light_level) * 2.4
    frame = max(2, round(3 / step))
    heights = np.pad(heights, frame, constant_values=4.0)
    return write(_sheet_bg(heights, step), target)


def relief(source: Path, target: Path, width_mm: float = 100, points: int = 360) -> Path:
    from PIL import Image, ImageFilter, ImageOps

    from .image import _rgb, open_item

    gray = ImageOps.autocontrast(_rgb(open_item(source), (0, 0, 0)).convert("L"))
    height = max(2, round(points * gray.height / gray.width))
    gray = gray.resize((points, height), Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(1))
    heights = 2.0 + np.asarray(gray).astype(np.float64) / 255 * 6
    return write(_sheet_bg(heights, width_mm / (points - 1)), target)
