from __future__ import annotations

import math
import re
from dataclasses import dataclass

import numpy as np

from ..processes import ConversionError

_WGS = (6378137.0, 298.257223563)
_GRS = (6378137.0, 298.257222101)
_SECOND = math.pi / 648000
_SAME_ONES = ("wgs84", "wgs1984", "worldgeodeticsystem1984", "nad83", "northamerican1983", "northamericandatum1983", "etrs89", "etrs1989", "europeanterrestrial", "sirgas",
            "gda94", "gda2020", "geocentricdatumofaustralia", "nzgd2000", "newzealandgeodeticdatum2000", "rgf93", "itrf", "csrs", "magna", "rgna", "poSgar".lower(),
            "jgd2000", "jgd2011", "korea2000", "krf", "hartebeesthoek94", "reseaugeodesiquefrancais", "peru96", "regven", "cr05", "mexicoitrf", "cgcs2000", "china2000")


@dataclass(frozen=True)
class System:
    name: str
    kind: str = "degrees"
    ellipsoid: tuple[float, float] = _WGS
    lon0: float = 0.0
    lat0: float = 0.0
    k0: float = 1.0
    east: float = 0.0
    north: float = 0.0
    parallels: tuple[float, float] = (0.0, 0.0)
    unit: float = 1.0
    to_wgs: tuple[float, ...] = ()
    epsg: int = 0

    def from_degrees(self, lon, lat) -> tuple[np.ndarray, np.ndarray]:
        lon, lat = np.asarray(lon, float), np.asarray(lat, float)
        if self.to_wgs:
            lon, lat = _move_it(lon, lat, _WGS, self.ellipsoid, self.to_wgs, -1)
        if self.kind == "degrees":
            return lon / self.unit, lat / self.unit
        x, y = getattr(self, f"_forward_{self.kind}")(np.radians((lon - self.lon0 + 180) % 360 - 180), np.radians(lat))
        return (x + self.east) / self.unit, (y + self.north) / self.unit

    def to_degrees(self, x, y) -> tuple[np.ndarray, np.ndarray]:
        x, y = np.asarray(x, float) * self.unit, np.asarray(y, float) * self.unit
        if self.kind == "degrees":
            lon, lat = x, y
        else:
            dl, fi = getattr(self, f"_inverse_{self.kind}")(x - self.east, y - self.north)
            lon, lat = (np.degrees(dl) + self.lon0 + 180) % 360 - 180, np.degrees(fi)
        return _move_it(lon, lat, self.ellipsoid, _WGS, self.to_wgs, 1) if self.to_wgs else (lon, lat)

    @property
    def _f(self) -> float:
        return 1 / self.ellipsoid[1] if self.ellipsoid[1] else 0.0

    @property
    def _e(self) -> float:
        return math.sqrt(self._f * (2 - self._f))

    def _series(self) -> tuple[float, tuple, tuple]:
        n = self._f / (2 - self._f)
        radius = self.ellipsoid[0] / (1 + n) * (1 + n**2 / 4 + n**4 / 64 + n**6 / 256)
        alpha = (n / 2 - 2 * n**2 / 3 + 5 * n**3 / 16 + 41 * n**4 / 180, 13 * n**2 / 48 - 3 * n**3 / 5 + 557 * n**4 / 1440,
                61 * n**3 / 240 - 103 * n**4 / 140, 49561 * n**4 / 161280)
        beta = (n / 2 - 2 * n**2 / 3 + 37 * n**3 / 96 - n**4 / 360, n**2 / 48 + n**3 / 15 - 437 * n**4 / 1440,
                17 * n**3 / 480 - 37 * n**4 / 840, 4397 * n**4 / 161280)
        return radius, alpha, beta

    def _conformal(self, fi):
        s = np.sin(fi)
        return np.sinh(np.arctanh(s) - self._e * np.arctanh(self._e * s))

    def _from_conformal(self, tau):
        e2 = self._e**2
        t = tau / (1 - e2)
        for _ in range(6):
            sigma = np.sinh(self._e * np.arctanh(self._e * t / np.sqrt(1 + t * t)))
            ti = t * np.sqrt(1 + sigma**2) - sigma * np.sqrt(1 + t * t)
            t = t + (tau - ti) / np.sqrt(1 + ti * ti) * (1 + (1 - e2) * t * t) / ((1 - e2) * np.sqrt(1 + t * t))
        return np.arctan(t)

    def _north0(self) -> float:
        if not self.lat0:
            return 0.0
        radius, alpha, _ = self._series()
        xi = float(np.arctan(self._conformal(np.radians(self.lat0))))
        return self.k0 * radius * (xi + sum(a * math.sin(2 * (j + 1) * xi) for j, a in enumerate(alpha)))

    def _forward_tm(self, dl, fi):
        radius, alpha, _ = self._series()
        t = self._conformal(fi)
        xi, eta = np.arctan2(t, np.cos(dl)), np.arcsinh(np.sin(dl) / np.hypot(t, np.cos(dl)))
        x = eta + sum(a * np.cos(2 * j * xi) * np.sinh(2 * j * eta) for j, a in enumerate(alpha, 1))
        y = xi + sum(a * np.sin(2 * j * xi) * np.cosh(2 * j * eta) for j, a in enumerate(alpha, 1))
        return self.k0 * radius * x, self.k0 * radius * y - self._north0()

    def _inverse_tm(self, x, y):
        radius, _, beta = self._series()
        xi, eta = (y + self._north0()) / (self.k0 * radius), x / (self.k0 * radius)
        xi, eta = (xi - sum(b * np.sin(2 * j * xi) * np.cosh(2 * j * eta) for j, b in enumerate(beta, 1)),
                   eta - sum(b * np.cos(2 * j * xi) * np.sinh(2 * j * eta) for j, b in enumerate(beta, 1)))
        return np.arctan2(np.sinh(eta), np.cos(xi)), self._from_conformal(np.sin(xi) / np.hypot(np.sinh(eta), np.cos(xi)))

    def _cone(self) -> tuple[float, float, float]:
        e, a = self._e, self.ellipsoid[0]
        f1, f2, f0 = (math.radians(v) for v in (*self.parallels, self.lat0))
        m = lambda f: math.cos(f) / math.sqrt(1 - (e * math.sin(f)) ** 2)
        t = lambda f: 1 / (math.sinh(math.atanh(math.sin(f)) - e * math.atanh(e * math.sin(f))) + math.hypot(1, float(self._conformal(f))))
        n = math.sin(f1) if abs(f1 - f2) < 1e-10 else (math.log(m(f1)) - math.log(m(f2))) / (math.log(t(f1)) - math.log(t(f2)))
        g = a * self.k0 * m(f1) / (n * t(f1) ** n)
        return n, g, g * t(f0) ** n

    def _forward_lcc(self, dl, fi):
        n, g, r0 = self._cone()
        tau = self._conformal(fi)
        r = g * np.power(np.hypot(1, tau) - tau, n)
        return r * np.sin(n * dl), r0 - r * np.cos(n * dl)

    def _inverse_lcc(self, x, y):
        n, g, r0 = self._cone()
        s = math.copysign(1, n)
        r = s * np.hypot(x, r0 - y)
        t = np.power(r / g, 1 / n)
        return np.arctan2(s * x, s * (r0 - y)) / n, self._from_conformal((1 / t - t) / 2)

    def _forward_web(self, dl, fi):
        return self.ellipsoid[0] * dl, self.ellipsoid[0] * np.arcsinh(np.tan(np.clip(fi, -1.4844, 1.4844)))

    def _inverse_web(self, x, y):
        return x / self.ellipsoid[0], np.arctan(np.sinh(y / self.ellipsoid[0]))


def _move_it(lon, lat, origin: tuple, a: tuple, seven: tuple[float, ...], direction: int):
    dx, dy, dz, rx, ry, rz, esc = (*seven, 0, 0, 0, 0)[:7]
    fi, la = np.radians(lat), np.radians(lon)
    e2 = (2 - 1 / origin[1]) / origin[1]
    v = origin[0] / np.sqrt(1 - e2 * np.sin(fi) ** 2)
    p = np.array([v * np.cos(fi) * np.cos(la), v * np.cos(fi) * np.sin(la), v * (1 - e2) * np.sin(fi)])
    rx, ry, rz = rx * _SECOND, ry * _SECOND, rz * _SECOND
    turn = np.array([(1, -rz, ry), (rz, 1, -rx), (-ry, rx, 1)]) * (1 + esc * 1e-6)
    d = np.array([dx, dy, dz]).reshape((3,) + (1,) * (p.ndim - 1))
    p = np.tensordot(turn, p, 1) + d if direction > 0 else np.tensordot(np.linalg.inv(turn), p - d, 1)
    e2 = (2 - 1 / a[1]) / a[1]
    r = np.hypot(p[0], p[1])
    fi = np.arctan2(p[2], r * (1 - e2))
    for _ in range(5):
        fi = np.arctan2(p[2] + e2 * a[0] / np.sqrt(1 - e2 * np.sin(fi) ** 2) * np.sin(fi), r)
    return np.degrees(np.arctan2(p[1], p[0])), np.degrees(fi)


DEGREES = System("WGS 84", epsg=4326)


def utm(area_rect: int, south: bool = False, ellipsoid: tuple[float, float] = _WGS, datum: str = "WGS 84", epsg: int = 0) -> System:
    if not 1 <= area_rect <= 60:
        raise ConversionError("UTM zones go from 1 to 60.")
    return System(f"{datum} / UTM zone {area_rect}{'S' if south else 'N'}", "tm", ellipsoid, lon0=area_rect * 6 - 183, k0=0.9996, east=500000,
                   north=10_000_000 if south else 0, epsg=epsg or (32700 if south else 32600) + area_rect)


def area_of(lon: float, lat: float) -> tuple[int, bool]:
    area_rect = min(60, int((lon + 180) % 360 // 6) + 1)
    if 56 <= lat < 64 and 3 <= lon < 12:
        area_rect = 32
    elif 72 <= lat < 84 and 0 <= lon < 42:
        area_rect = 31 if lon < 9 else 33 if lon < 21 else 35 if lon < 33 else 37
    return area_rect, lat < 0


def utm_for(elements: list[dict]) -> System:
    x = [p[0] for e in elements for p in points_of(e["geometry"])]
    y = [p[1] for e in elements for p in points_of(e["geometry"])]
    return utm(*area_of((min(x) + max(x)) / 2, (min(y) + max(y)) / 2))


def read_zone(text: str) -> System | None:
    m = re.fullmatch(r"\s*(?:utm|zone|zona|huso|epsg)?\s*:?\s*(\d{1,2})\s*([A-Za-z]*)\s*", str(text), re.I)
    if m and 1 <= int(m[1]) <= 60:
        letter = m[2].upper()
        return utm(int(m[1]), letter in ("S", "SUR", "SOUTH") or len(letter) == 1 and "C" <= letter < "N")
    m = re.fullmatch(r"\s*(?:epsg)?\s*:?\s*(\d{4,6})\s*", str(text), re.I)
    return by_epsg(int(m[1])) if m else None


def by_epsg(code: int) -> System | None:
    if code in (4326, 4269, 4258, 4674, 4283, 4171, 4167, 4979, 7844, 4686, 5332, 7789):
        return System("Latitude and longitude", epsg=code)
    if code in (3857, 900913, 3785, 102100):
        return System("Web Mercator", "web", epsg=3857)
    for first, last, area_rect, south, datum in ((32601, 32660, 1, False, "WGS 84"), (32701, 32760, 1, True, "WGS 84"), (26901, 26923, 1, False, "NAD83"),
                                              (25828, 25838, 28, False, "ETRS89"), (31965, 31976, 11, False, "SIRGAS 2000"), (31977, 31985, 17, True, "SIRGAS 2000")):
        if first <= code <= last:
            return utm(code - first + area_rect, south, _WGS if datum == "WGS 84" else _GRS, datum, code)
    return None


def _tree(text: str) -> list:
    chips = re.findall(r'"((?:[^"]|"")*)"|([A-Za-z_][\w]*)|([-+]?\d+\.?\d*(?:[eE][-+]?\d+)?|[-+]?\.\d+)|([\[\](),])', text)
    stack: list[list] = [[]]
    for quotes, word, number, sign_mark in chips:
        if sign_mark in ("[", "("):
            name = stack[-1].pop() if stack[-1] else ""
            new_item = [str(name).upper()]
            stack[-1].append(new_item)
            stack.append(new_item)
        elif sign_mark in ("]", ")"):
            if len(stack) > 1:
                stack.pop()
        elif sign_mark == ",":
            continue
        else:
            stack[-1].append(float(number) if number else word or quotes)
    return stack[0][0] if stack[0] and isinstance(stack[0][0], list) else []


def _inside(node: list, name: str) -> list | None:
    for child in node[1:]:
        if isinstance(child, list):
            if child[0] == name:
                return child
            if (located := _inside(child, name)) is not None:
                return located
    return None


def _plain_words(text: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def by_wkt(text: str) -> System:
    root = _tree(text)
    if root and root[0] in ("COMPD_CS", "BOUNDCRS"):
        root = next((h for h in root[1:] if isinstance(h, list) and h[0] in ("PROJCS", "GEOGCS", "PROJCRS", "GEOGCRS")), root)
    if not root or root[0] not in ("PROJCS", "GEOGCS"):
        code = re.search(r'(?:AUTHORITY|ID)\s*\[\s*"EPSG"\s*,\s*"?(\d+)"?\s*\]\s*\]\s*$', text)
        if code and (located := by_epsg(int(code[1]))):
            return located
        raise ConversionError("The coordinate system of the map isn't one Alidade knows.")
    name = str(root[1])
    datum, ellipse, shift = _inside(root, "DATUM"), _inside(root, "SPHEROID"), _inside(root, "TOWGS84")
    if datum is None or ellipse is None:
        raise ConversionError("The coordinate system of the map is incomplete.")
    plain_words = _plain_words(datum[1]).removeprefix("d")
    seven = tuple(float(v) for v in shift[1:8]) if shift else ()
    if not any(seven):
        seven = ()
        if not any(key in plain_words for key in _SAME_ONES):
            raise ConversionError(f"The map uses an older datum ({str(datum[1]).replace('_', ' ').removeprefix('D ')}). Without its exact shift everything would land "
                                  "dozens of meters away, so convert it to WGS 84 first in your GIS program.")
    common = {"ellipsoid": (float(ellipse[2]), float(ellipse[3])), "to_wgs": seven}
    if root[0] == "GEOGCS":
        unit = next((h for h in root if isinstance(h, list) and h[0] == "UNIT"), None)
        return System(name, unit=round(math.degrees(float(unit[2])), 12) if unit else 1.0, **common)
    projection = _plain_words((_inside(root, "PROJECTION") or ["", ""])[1])
    unit = float((next((h for h in root if isinstance(h, list) and h[0] == "UNIT"), None) or ["", "", 1.0])[2])
    p = {_plain_words(h[1]): float(h[2]) for h in root if isinstance(h, list) and h[0] == "PARAMETER"}
    common |= {"unit": unit, "east": p.get("falseeasting", 0) * unit, "north": p.get("falsenorthing", 0) * unit,
              "lon0": p.get("centralmeridian", p.get("longitudeofcenter", p.get("longitudeoforigin", 0))),
              "lat0": p.get("latitudeoforigin", p.get("latitudeofcenter", 0)), "k0": p.get("scalefactor", 1)}
    code = next((h for h in root if isinstance(h, list) and h[0] == "AUTHORITY"), None)
    common["epsg"] = int(code[2]) if code and str(code[2]).isdigit() else 0
    if projection in ("transversemercator", "gausskruger"):
        return System(name, "tm", **common)
    if projection.startswith("lambertconformalconic"):
        p1 = p.get("standardparallel1", common["lat0"])
        return System(name, "lcc", parallels=(p1, p.get("standardparallel2", p1)), **common)
    if "auxiliarysphere" in projection or "pseudomercator" in _plain_words(name) or "popularvisualisation" in projection:
        return System(name, "web", **common)
    raise ConversionError(f"Maps in the “{str((_inside(root, 'PROJECTION') or ['', '?'])[1]).replace('_', ' ')}” projection aren't supported yet.")


_GEOGCS = 'GEOGCS["GCS_WGS_1984",DATUM["D_WGS_1984",SPHEROID["WGS_1984",6378137.0,298.257223563]],PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]]'


def prj_text(system: System) -> str:
    if system.kind == "degrees":
        return _GEOGCS
    area_rect = f"{round((system.lon0 + 183) / 6)}{'S' if system.north else 'N'}"
    return (f'PROJCS["WGS_1984_UTM_Zone_{area_rect}",{_GEOGCS},PROJECTION["Transverse_Mercator"],PARAMETER["False_Easting",500000.0],'
            f'PARAMETER["False_Northing",{system.north:.1f}],PARAMETER["Central_Meridian",{system.lon0:.1f}],PARAMETER["Scale_Factor",0.9996],'
            f'PARAMETER["Latitude_Of_Origin",0.0],UNIT["Meter",1.0]]')


def points_of(geometry: dict) -> list:
    c, kind = geometry["coordinates"], geometry["type"]
    return [c] if kind == "Point" else c if kind == "LineString" else [p for ring in c for p in ring]


def move_by(elements: list[dict], how) -> list[dict]:
    all_items = [p for e in elements for p in points_of(e["geometry"])]
    if not all_items:
        return []
    xs, ys = how(np.array([p[0] for p in all_items], float), np.array([p[1] for p in all_items], float))
    if not (np.isfinite(xs).all() and np.isfinite(ys).all()):
        raise ConversionError("The coordinates don't fit that system. Check the zone.")
    new_items = iter([[x, y, *p[2:3]] for x, y, p in zip(xs.tolist(), ys.tolist(), all_items)])

    def pass_on(e: dict) -> dict:
        g = e["geometry"]
        c = g["coordinates"]
        c = next(new_items) if g["type"] == "Point" else [next(new_items) for _ in c] if g["type"] == "LineString" else [[next(new_items) for _ in a] for a in c]
        return {**e, "geometry": {"type": g["type"], "coordinates": c}}

    return [pass_on(e) for e in elements]
