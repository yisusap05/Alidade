from __future__ import annotations

import csv
import html
import json
import re
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from lxml import etree

from ..processes import ConversionError
from .coordinates import DEGREES, System, read_zone, points_of, move_by, utm_for

Element = dict
_LAT = {"lat", "latitude", "latitud"}
_LON = {"lon", "lng", "long", "longitude", "longitud"}
_NORTH = {"y", "n", "north", "northing", "norte", "utm_y", "utm y", "coord_y", "y_utm"}
_EAST = {"x", "e", "east", "easting", "este", "utm_x", "utm x", "coord_x", "x_utm"}
_ELEVATION = {"z", "elev", "elevation", "elevacion", "elevación", "cota", "altura", "height", "ele", "alt", "altitude"}
_AREA_RECT = {"zone", "zona", "huso", "utm zone", "utm_zone", "epsg"}


def _xml(data: bytes) -> etree._Element:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=True)
    root = etree.fromstring(data, parser)
    if root is None:
        raise ConversionError("The file isn't valid XML.")
    return root


def _child(node: etree._Element, name: str) -> str:
    return (node.findtext(f"{{*}}{name}") or "").strip()


def _element(kind: str, coordinates: object, properties: dict) -> Element:
    return {"type": "Feature", "properties": {k: v for k, v in properties.items() if v not in (None, "")},
            "geometry": {"type": kind, "coordinates": coordinates}}


def _read_kml(data: bytes) -> list[Element]:
    def points(node: etree._Element) -> list[list[float]]:
        text = node.findtext(".//{*}coordinates") or ""
        return [[float(n) for n in p.split(",") if n] for p in text.split()]

    output = []
    for place_name in _xml(data).iter("{*}Placemark"):
        properties = {"name": _child(place_name, "name"), "description": _child(place_name, "description")}
        properties |= {d.get("name"): _child(d, "value") for d in place_name.iter("{*}Data") if d.get("name")}
        properties |= {d.get("name"): (d.text or "").strip() for d in place_name.iter("{*}SimpleData") if d.get("name")}
        for node in place_name.iter("{*}Point"):
            output.append(_element("Point", points(node)[0], properties))
        for node in place_name.iter("{*}LineString"):
            output.append(_element("LineString", points(node), properties))
        for node in place_name.iter("{*}Polygon"):
            rings = [points(b) for b in node.iter("{*}outerBoundaryIs", "{*}innerBoundaryIs")]
            output.append(_element("Polygon", rings, properties))
    return output


def _read_gpx(data: bytes) -> list[Element]:
    def point(node: etree._Element) -> list[float]:
        elevation = _child(node, "ele")
        return [float(node.get("lon")), float(node.get("lat")), *([float(elevation)] if elevation else [])]

    root = _xml(data)
    output = [_element("Point", point(p), {"name": _child(p, "name"), "description": _child(p, "desc")})
              for p in root.iter("{*}wpt")]
    for path in root.iter("{*}rte"):
        output.append(_element("LineString", [point(p) for p in path.iter("{*}rtept")], {"name": _child(path, "name")}))
    for track in root.iter("{*}trk"):
        for segment in track.iter("{*}trkseg"):
            nodes = list(segment.iter("{*}trkpt"))
            if len(nodes) > 1:
                hours = [_child(p, "time") for p in nodes]
                properties: dict = {"name": _child(track, "name")}
                if all(hours):
                    properties["coordTimes"] = hours
                output.append(_element("LineString", [point(p) for p in nodes], properties))
    return output


def _number(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    try:
        return float(str(value).strip().replace(",", "."))
    except ValueError:
        return None


def read_table(source: Path) -> tuple[list[Element], str]:
    from .data import read_tables

    columns, rows = next(iter(read_tables(source).values()))
    names = [str(c).lower().strip() for c in columns]
    spot = lambda which_ones: next((i for i, n in enumerate(names) if n in which_ones), None)
    y, x, at = spot(_LAT), spot(_LON), "degrees"
    if y is None or x is None:
        y, x, at = spot(_NORTH), spot(_EAST), ""
    z, area_rect = spot(_ELEVATION), spot(_AREA_RECT)
    if (y is None or x is None) and len(columns) >= 3 and all(_number(c) is not None for c in columns[1:3]):
        rows = [list(columns), *rows]
        columns = ["name", "northing", "easting", "elevation", "description", *(f"column {n}" for n in range(6, len(columns) + 1))][: len(columns)]
        y, x, z, area_rect = 1, 2, 3 if len(columns) > 3 else None, None
    if y is None or x is None:
        raise ConversionError("The table needs latitude and longitude columns (lat, lon), or easting and northing.")
    elements = []
    for f in rows:
        px, py = _number(f[x]), _number(f[y])
        if px is None or py is None:
            continue
        height = _number(f[z]) if z is not None else None
        elements.append(_element("Point", [px, py, *([height] if height is not None else [])],
                                   {c: v for i, (c, v) in enumerate(zip(columns, f)) if i not in (x, y, z)}))
    if not at and area_rect is not None and rows:
        at = str(rows[0][area_rect]).strip()
    if not at and elements and all(abs(p[0]) <= 180 and abs(p[1]) <= 90 for e in elements for p in points_of(e["geometry"])):
        at = "degrees"
    return elements, at


def _read_csv(source: Path) -> list[Element]:
    elements, at = read_table(source)
    if at == "degrees" or not elements:
        return elements
    system = read_zone(at) if at else None
    if system is None:
        raise ConversionError("The points are in meters and the table doesn't say which UTM zone. Add a “zone” column, for example 19N, or use “On the map”.")
    return move_by(elements, system.to_degrees)


def read(source: Path) -> list[Element]:
    ext = source.suffix.lower()
    if ext == ".kml":
        elements = _read_kml(source.read_bytes())
    elif ext == ".kmz":
        with zipfile.ZipFile(source) as package:
            kml = next((n for n in package.namelist() if n.lower().endswith(".kml")), None)
            if kml is None:
                raise ConversionError("The KMZ has no KML inside.")
            try:
                inside = package.read(kml)
            except OSError as e:
                raise ConversionError(f"Couldn't open {source.name}: it's damaged or not valid.") from e
            elements = _read_kml(inside)
    elif ext == ".gpx":
        elements = _read_gpx(source.read_bytes())
    elif ext in (".csv", ".tsv", ".xlsx"):
        elements = _read_csv(source)
    elif ext in (".shp", ".gpkg"):
        from . import gis

        elements = gis.read_shp(source) if ext == ".shp" else gis.read_gpkg(source)
    else:
        data = json.loads(source.read_text(encoding="utf-8-sig"))
        raw_files = data.get("features") or [data if data.get("type") == "Feature" else
                                           {"type": "Feature", "properties": {}, "geometry": data}]
        elements = [p for e in raw_files for p in _simple_ones(e)]
    if not elements:
        raise ConversionError("No points, routes or areas were found.")
    return elements


def _simple_ones(element: Element) -> list[Element]:
    geometry, properties = element.get("geometry") or {}, element.get("properties") or {}
    kind = geometry.get("type", "")
    if kind == "GeometryCollection":
        return [p for g in geometry["geometries"] for p in _simple_ones({"geometry": g, "properties": properties})]
    if kind.startswith("Multi"):
        return [_element(kind[5:], c, properties) for c in geometry["coordinates"]]
    return [_element(kind, geometry["coordinates"], properties)] if kind else []


def _name(element: Element) -> str:
    properties = element["properties"]
    key = next((k for k in properties if k.lower() in ("name", "nombre", "title", "titulo")), None)
    return escape(str(properties[key])) if key else ""


def convert(source: Path, target: Path, meters: bool = False) -> Path:
    return write(read(source), target, source.stem, utm_for if meters else None)


def write(elements: list[Element], target: Path, title: str = "", system=None) -> Path:
    ext = target.suffix.lower()
    at: System = system(elements) if callable(system) else system or DEGREES
    if ext in (".shp", ".gpkg"):
        from . import gis

        return (gis.write_shp if ext == ".shp" else gis.write_gpkg)(elements, target, at)
    if ext == ".dxf":
        return _write_dxf(elements, target, at if at.kind != "degrees" else utm_for(elements))
    if ext == ".geojson":
        target.write_text(json.dumps({"type": "FeatureCollection", "features": elements}, ensure_ascii=False, indent=1), encoding="utf-8")
        return target
    if ext == ".csv":
        keys = list(dict.fromkeys(k for e in elements for k in e["properties"] if k != "coordTimes"))
        with target.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file)
            at = at if at.kind != "degrees" else utm_for(elements)
            area_rect = at.name.removeprefix("WGS 84 / UTM zone ")
            writer.writerow(["item", "type", "lat", "lon", "elevation", "easting", "northing", "utm zone", *keys])
            for n, (e, m) in enumerate(zip(elements, move_by(elements, at.from_degrees)), start=1):
                kind = e["geometry"]["type"]
                until = len(e["geometry"]["coordinates"][0]) if kind == "Polygon" else None
                for p, q in zip(points_of(e["geometry"])[:until], points_of(m["geometry"])):
                    writer.writerow([n, kind, round(p[1], 9), round(p[0], 9), p[2] if len(p) > 2 else "", round(q[0], 3), round(q[1], 3), area_rect,
                                       *(e["properties"].get(k, "") for k in keys)])
        return target
    if ext in (".kml", ".kmz"):
        def coordinates(points: list) -> str:
            return "<coordinates>" + " ".join(",".join(str(n) for n in p[:3]) for p in points) + "</coordinates>"

        parts = []
        for e in elements:
            kind, c = e["geometry"]["type"], e["geometry"]["coordinates"]
            if kind == "Point":
                shape = f"<Point>{coordinates([c])}</Point>"
            elif kind == "LineString":
                shape = f"<LineString><tessellate>1</tessellate>{coordinates(c)}</LineString>"
            else:
                limits = "".join(
                    f"<{side}BoundaryIs><LinearRing>{coordinates(ring)}</LinearRing></{side}BoundaryIs>"
                    for side, ring in zip(["outer"] + ["inner"] * len(c), c)
                )
                shape = f"<Polygon>{limits}</Polygon>"
            data = "".join(f'<Data name="{escape(str(k), {chr(34): "&quot;"})}"><value>{escape(str(v))}</value></Data>' for k, v in e["properties"].items()
                            if k.lower() not in ("name", "nombre", "title", "titulo", "description", "coordtimes"))
            text = f"<description>{escape(str(e['properties']['description']))}</description>" if e["properties"].get("description") else ""
            parts.append(f"<Placemark><name>{_name(e)}</name>{text}{f'<ExtendedData>{data}</ExtendedData>' if data else ''}{shape}</Placemark>")
        kml = ('<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
               f"<name>{escape(title)}</name>{''.join(parts)}</Document></kml>")
        if ext == ".kml":
            target.write_text(kml, encoding="utf-8")
        else:
            with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as package:
                package.writestr("doc.kml", kml)
        return target
    if ext == ".gpx":
        def node(label: str, p: list, inside: str = "") -> str:
            elevation = f"<ele>{p[2]}</ele>" if len(p) > 2 else ""
            return f'<{label} lat="{p[1]}" lon="{p[0]}">{elevation}{inside}</{label}>'

        points, hints = [], []
        for e in elements:
            kind, c = e["geometry"]["type"], e["geometry"]["coordinates"]
            if kind == "Point":
                points.append(node("wpt", c, f"<name>{_name(e)}</name>"))
                continue
            route = c if kind == "LineString" else c[0]
            hours = e["properties"].get("coordTimes") or [""] * len(route)
            segment = "".join(node("trkpt", p, f"<time>{escape(h)}</time>" if h else "") for p, h in zip(route, hours))
            hints.append(f"<trk><name>{_name(e)}</name><trkseg>{segment}</trkseg></trk>")
        target.write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="Alidade" '
            f'xmlns="http://www.topografix.com/GPX/1/1">{"".join(points + hints)}</gpx>', encoding="utf-8")
        return target
    raise ConversionError(f"Can't write {target.suffix}.")


def _write_dxf(elements: list[Element], target: Path, system: System) -> Path:
    import ezdxf
    from ezdxf.enums import TextEntityAlignment

    document = ezdxf.new("R2018", setup=True)
    document.header["$INSUNITS"], document.header["$PDMODE"], document.header["$PDSIZE"] = 6, 35, -1.5
    document.header.custom_vars.append("Coordinate system", system.name)
    layers = {"Point": ("POINTS", 1), "LineString": ("LINES", 5), "Polygon": ("AREAS", 3)}
    for name, color in (*layers.values(), ("NAMES", 7)):
        document.layers.add(name, color=color)
    space = document.modelspace()
    meters = move_by(elements, system.from_degrees)
    all_items = [p for e in meters for p in points_of(e["geometry"])]
    side = max(max(p[k] for p in all_items) - min(p[k] for p in all_items) for k in (0, 1))
    letter = max(0.5, round(side / 250, 1))
    for e in meters:
        kind, c = e["geometry"]["type"], e["geometry"]["coordinates"]
        layer = re.sub(r'[<>/\\":;?*|=`,]', "_", str(e["properties"].get("layer") or ""))[:200] or layers[kind][0]
        if layer not in document.layers:
            document.layers.add(layer, color=layers[kind][1])
        for chunk in [[c]] if kind == "Point" else [c] if kind == "LineString" else c:
            if kind == "Point":
                space.add_point([*chunk[0], 0][:3], dxfattribs={"layer": layer})
            elif len({p[2] if len(p) > 2 else 0 for p in chunk}) > 1:
                space.add_polyline3d([[*p, 0][:3] for p in chunk], close=kind == "Polygon", dxfattribs={"layer": layer})
            else:
                route = chunk[:-1] if kind == "Polygon" and chunk[0] == chunk[-1] else chunk
                space.add_lwpolyline([p[:2] for p in route], close=kind == "Polygon",
                                       dxfattribs={"layer": layer, "elevation": route[0][2] if len(route[0]) > 2 else 0})
        if name := html.unescape(_name(e)):
            points = points_of(e["geometry"])
            if kind == "Polygon":
                border = c[0]
                spot, together = (sum(p[0] for p in border) / len(border), sum(p[1] for p in border) / len(border)), TextEntityAlignment.MIDDLE_CENTER
            else:
                p = points[0] if kind == "Point" else points[len(points) // 2]
                spot, together = (p[0] + letter * 0.6, p[1] + letter * 0.6), TextEntityAlignment.LEFT
            space.add_text(name, height=letter, dxfattribs={"layer": "NAMES"}).set_placement(spot, align=together)
    from ezdxf import zoom

    zoom.extents(space)
    document.saveas(target)
    return target


def read_drawing(source: Path) -> list[Element]:
    from ezdxf import path
    from ezdxf.disassemble import recursive_decompose

    from .cad import _read

    output: list[Element] = []
    for entity in recursive_decompose(_read(source).modelspace()):
        kind, layer = entity.dxftype(), {"layer": entity.dxf.get("layer", "0")}
        if kind == "POINT":
            output.append(_element("Point", list(entity.dxf.location), layer))
        elif kind in ("TEXT", "MTEXT"):
            text = entity.plain_text().replace("\n", " ").strip()
            if text:
                output.append(_element("Point", list(entity.dxf.insert), {"name": text, **layer}))
        elif kind in ("LINE", "LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "ELLIPSE", "SPLINE"):
            try:
                route = path.make_path(entity)
                vertices = list(route.control_vertices())
                length = max(1e-9, sum((b - a).magnitude for a, b in zip(vertices, vertices[1:])))
                points = [list(p) for p in route.flattening(length / 2000, 12)]
            except (TypeError, ValueError):
                continue
            if len(points) < 2:
                continue
            closed = len(points) > 3 and route.is_closed
            if closed:
                points[-1] = list(points[0])
            output.append(_element("Polygon" if closed else "LineString", [points] if closed else points, layer))
    for e in output:
        points = points_of(e["geometry"])
        if all(abs(p[2]) < 1e-9 for p in points):
            for p in points:
                del p[2:]
    if not output:
        raise ConversionError("The drawing has no lines, points or text to put on a map.")
    return output


def unit_of(source: Path) -> float:
    from .cad import _read

    return {1: 0.0254, 2: 0.3048, 4: 0.001, 5: 0.01, 6: 1.0, 7: 1000.0, 21: 1200 / 3937}.get(_read(source).header.get("$INSUNITS", 0), 1.0)


def raw_files(source: Path) -> tuple[list[Element], str, float]:
    if source.suffix.lower() in (".dxf", ".dwg"):
        import tempfile

        with tempfile.TemporaryDirectory(prefix="alidade-map-", ignore_cleanup_errors=True) as tmp:
            if source.suffix.lower() == ".dwg":
                from .cad import to_dxf

                source = to_dxf(source, Path(tmp) / "drawing.dxf")
            elements, unit = read_drawing(source), unit_of(source)
        degrees = all(abs(p[0]) <= 180 and abs(p[1]) <= 90 for e in elements for p in points_of(e["geometry"]))
        return elements, "grados?" if degrees else "", unit
    elements, at = read_table(source)
    if not elements:
        raise ConversionError("No points were found in the table.")
    return elements, at, 1.0


def to_map(source: Path, target: Path, system: str = "", unit: float = 1.0, layers: list[str] | None = None) -> Path:
    from .coordinates import by_wkt

    elements, _at, _unit = raw_files(source)
    if layers is not None:
        elements = [e for e in elements if str(e["properties"].get("layer", "")) in layers]
    if system == "degrees":
        return write(elements, target, source.stem)
    at = read_zone(system) or by_wkt(system)
    if unit != 1.0:
        elements = move_by(elements, lambda x, y: (x * unit / at.unit, y * unit / at.unit))
        for p in (p for e in elements for p in points_of(e["geometry"]) if len(p) > 2):
            p[2] *= unit
    return write(move_by(elements, at.to_degrees), target, source.stem, at if at.epsg else None)
