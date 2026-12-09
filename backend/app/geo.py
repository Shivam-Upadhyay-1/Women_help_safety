"""Geometry and time helpers. Coordinates are (lon, lat)."""
import math
from datetime import datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

import h3
from astral import LocationInfo
from astral.sun import sun

from .settings import SETTINGS

EARTH_R = 6371008.8
CITY_TZ = ZoneInfo(SETTINGS["city"]["timezone"])


def haversine(a: tuple[float, float], b: tuple[float, float]) -> float:
    lon1, lat1, lon2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    d = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_R * math.asin(math.sqrt(d))


def line_length(coords: list[tuple[float, float]]) -> float:
    return sum(haversine(a, b) for a, b in zip(coords, coords[1:]))


def flat_distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Equirectangular distance: within a city it differs from haversine by far less than a metre, and is much cheaper."""
    k = math.cos(math.radians((a[1] + b[1]) / 2))
    dx = math.radians(b[0] - a[0]) * k
    dy = math.radians(b[1] - a[1])
    return EARTH_R * math.sqrt(dx * dx + dy * dy)


def sample_points(coords: list[tuple[float, float]], every_m: float) -> list[tuple[float, float]]:
    """A point every `every_m` metres along the line, including both ends."""
    if not coords:
        return []
    out = [coords[0]]
    carry = 0.0
    for a, b in zip(coords, coords[1:]):
        seg = flat_distance(a, b)
        if seg == 0:
            continue
        pos = every_m - carry
        while pos <= seg:
            t = pos / seg
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
            pos += every_m
        carry = seg - (pos - every_m)
    if flat_distance(out[-1], coords[-1]) > every_m * 0.25:
        out.append(coords[-1])
    return out


def offset_point(p: tuple[float, float], bearing_deg: float, dist_m: float) -> tuple[float, float]:
    lat1, lon1 = math.radians(p[1]), math.radians(p[0])
    br, dr = math.radians(bearing_deg), dist_m / EARTH_R
    lat2 = math.asin(math.sin(lat1) * math.cos(dr) + math.cos(lat1) * math.sin(dr) * math.cos(br))
    lon2 = lon1 + math.atan2(math.sin(br) * math.sin(dr) * math.cos(lat1), math.cos(dr) - math.sin(lat1) * math.sin(lat2))
    return (math.degrees(lon2), math.degrees(lat2))


def bearing(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lat2 = math.radians(a[1]), math.radians(b[1])
    dl = math.radians(b[0] - a[0])
    x = math.sin(dl) * math.cos(lat2)
    y = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360) % 360


def crowd_cell(p: tuple[float, float], s: dict = SETTINGS) -> str:
    return h3.latlng_to_cell(p[1], p[0], s["crowd_cells"]["h3_resolution"])


def rating_cell(p: tuple[float, float], s: dict = SETTINGS) -> str:
    return h3.latlng_to_cell(p[1], p[0], s["crowd_cells"]["rating_h3_resolution"])


def cell_center(cell: str) -> tuple[float, float]:
    lat, lon = h3.cell_to_latlng(cell)
    return (lon, lat)


def cell_boundary(cell: str) -> list[tuple[float, float]]:
    return [(lon, lat) for lat, lon in h3.cell_to_boundary(cell)]


def cells_within(p: tuple[float, float], radius_m: float, res: int) -> list[str]:
    """Cells whose centre is within radius_m of p."""
    center = h3.latlng_to_cell(p[1], p[0], res)
    edge = h3.average_hexagon_edge_length(res, unit="m")
    k = max(1, math.ceil(radius_m / (edge * 1.5)) + 1)
    return [c for c in h3.grid_disk(center, k) if haversine(p, cell_center(c)) <= radius_m]


def now_local() -> datetime:
    return datetime.now(CITY_TZ)


@lru_cache(maxsize=64)
def _sun_for(day_iso: str) -> tuple[datetime, datetime]:
    c = SETTINGS["city"]
    loc = LocationInfo(c["name"], "India", c["timezone"], c["center"][1], c["center"][0])
    s = sun(loc.observer, date=datetime.fromisoformat(day_iso).date(), tzinfo=CITY_TZ)
    return s["sunrise"], s["sunset"]


def is_night(when: datetime | None = None) -> bool:
    """Night = before today's real sunrise or after today's real sunset in the launch city."""
    when = (when or now_local()).astimezone(CITY_TZ)
    sunrise, sunset = _sun_for(when.date().isoformat())
    return when < sunrise or when >= sunset


def sun_times(when: datetime | None = None) -> tuple[datetime, datetime]:
    when = (when or now_local()).astimezone(CITY_TZ)
    return _sun_for(when.date().isoformat())


def minutes_ago(t: datetime, now: datetime | None = None) -> float:
    now = now or datetime.now(t.tzinfo)
    return (now - t) / timedelta(minutes=1)
