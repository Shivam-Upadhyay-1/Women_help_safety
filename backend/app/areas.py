"""The areas Haven covers (config/map_settings.json -> areas). Each has a bounding box, a map centre, the OSM
extract it comes from, and a `detail_bbox` whose map tiles are cached in full street detail.

`city` in the settings stays the default area (and holds the shared projection and time zone).
"""
from __future__ import annotations

from .settings import SETTINGS


def areas(s: dict = SETTINGS) -> list[dict]:
    return s.get("areas") or [{"key": "city", **s["city"], "detail_bbox": s["city"]["bbox"]}]


def default_area(s: dict = SETTINGS) -> dict:
    return areas(s)[0]


def area_for(lon: float, lat: float, s: dict = SETTINGS, margin: float = 0.0) -> dict | None:
    for a in areas(s):
        w, so, e, n = a["bbox"]
        if w - margin <= lon <= e + margin and so - margin <= lat <= n + margin:
            return a
    return None


def area_or_default(p: tuple[float, float] | None, s: dict = SETTINGS) -> dict:
    return (area_for(p[0], p[1], s) if p else None) or default_area(s)


def public(s: dict = SETTINGS) -> list[dict]:
    """What the app needs: key, name, bbox, centre."""
    return [{k: a[k] for k in ("key", "name", "bbox", "center")} for a in areas(s)]
