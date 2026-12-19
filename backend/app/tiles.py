"""Map tiles, fonts and icons served from a local disk cache.

The public OpenFreeMap server can take 10+ seconds per tile from some connections, and the
map waits for its tiles before anything can be drawn. Everything the map needs is fetched
once, kept under data/tile-cache, and served from there afterwards. Only the city area is
served (plus a margin), so this is not an open proxy.
"""
import asyncio
import gzip
import json
import math
import re
import time
from pathlib import Path

import httpx

from .areas import areas
from .settings import SETTINGS

UPSTREAM = "https://tiles.openfreemap.org"
STYLE_URL = f"{UPSTREAM}/styles/dark"
CACHE = Path(__file__).resolve().parents[2] / "data" / "tile-cache"
META_MAX_AGE_S = 7 * 24 * 3600          # style and tile-set version are rechecked weekly
MAX_Z = 14                               # the tile set stops at 14; the map zooms further by itself
MARGIN = 0.2                             # degrees around the city box (the map allows 0.15)

_client: httpx.AsyncClient | None = None
_locks: dict[str, asyncio.Lock] = {}


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(20, connect=5),
                                    headers={"User-Agent": "Haven-safety-map/0.1"},
                                    limits=httpx.Limits(max_connections=8))
    return _client


async def close() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


def _lock(key: str) -> asyncio.Lock:
    return _locks.setdefault(key, asyncio.Lock())


def _fresh(p: Path) -> bool:
    return p.exists() and time.time() - p.stat().st_mtime < META_MAX_AGE_S


async def _cached_json(name: str, url: str) -> dict:
    p = CACHE / name
    async with _lock(name):
        if not _fresh(p):
            try:
                r = await client().get(url)
                r.raise_for_status()
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(r.content)
            except httpx.HTTPError:
                if not p.exists():
                    raise
                # Keep using the old copy when the upstream is down.
        return json.loads(p.read_bytes())


async def tileset() -> tuple[str, str]:
    """(version, upstream tile URL template) of the vector tile set the style uses."""
    style = await _cached_json("style-dark.json", STYLE_URL)
    tj = await _cached_json("tilejson.json", style["sources"]["openmaptiles"]["url"])
    tpl = tj["tiles"][0]
    m = re.search(r"/planet/([^/]+)/", tpl)
    return (m.group(1) if m else "current"), tpl


async def style() -> dict:
    """The dark style, pointed at this server. Paths stay relative; the browser makes them absolute."""
    st = json.loads(json.dumps(await _cached_json("style-dark.json", STYLE_URL)))
    version, _ = await tileset()
    # The shaded-relief layer only matters for whole-country views, so its source goes.
    st["sources"].pop("ne2_shaded", None)
    st["layers"] = [l for l in st["layers"]
                    if l.get("source") != "ne2_shaded" and l.get("source-layer") != "boundary"]
    boxes = [a["bbox"] for a in areas()]
    st["sources"]["openmaptiles"] = {
        "type": "vector", "tiles": [f"/v1/tiles/t/{version}/{{z}}/{{x}}/{{y}}.pbf"],
        "minzoom": 0, "maxzoom": MAX_Z,
        # The map asks only for tiles inside all areas together; the server still checks each area (tile_in_area).
        "bounds": [min(b[0] for b in boxes) - MARGIN, min(b[1] for b in boxes) - MARGIN,
                   max(b[2] for b in boxes) + MARGIN, max(b[3] for b in boxes) + MARGIN],
        # OpenFreeMap and OpenStreetMap are credited by the map's own attribution line.
        "attribution": '<a href="https://www.openmaptiles.org/" target="_blank">&copy; OpenMapTiles</a>',
    }
    st["glyphs"] = "/v1/tiles/fonts/{fontstack}/{range}.pbf"
    st["sprite"] = "/v1/tiles/sprite/ofm"
    return st


def tile_in_area(z: int, x: int, y: int) -> bool:
    """Only tiles touching one of Haven's areas (plus a margin) are served: not an open map proxy."""
    if not (0 <= z <= MAX_Z and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        return False
    k = 2 ** z
    lon0, lon1 = x / k * 360 - 180, (x + 1) / k * 360 - 180
    lat1 = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / k))))
    lat0 = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / k))))
    for a in areas():
        w, s, e, n = a["bbox"]
        if lon1 >= w - MARGIN and lon0 <= e + MARGIN and lat1 >= s - MARGIN and lat0 <= n + MARGIN:
            return True
    return False


async def tile(version: str, z: int, x: int, y: int) -> bytes | None:
    """Gzip-compressed tile bytes, b'' for an empty tile, None if outside the area."""
    if not tile_in_area(z, x, y) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", version):
        return None
    p = CACHE / "tiles" / version / str(z) / str(x) / f"{y}.pbf.gz"
    if p.exists():
        return p.read_bytes()
    async with _lock(str(p)):
        if p.exists():
            return p.read_bytes()
        current, tpl = await tileset()
        if version != current:
            return None
        r = await client().get(tpl.format(z=z, x=x, y=y))
        if r.status_code in (204, 404):
            data = b""
        else:
            r.raise_for_status()
            data = gzip.compress(r.content, 6) if r.content else b""
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return data


_FONT = re.compile(r"[A-Za-z0-9 ,_-]{1,120}")
_RANGE = re.compile(r"\d{1,5}-\d{1,5}")
_SPRITE = re.compile(r"ofm(@2x)?\.(json|png)")


async def _cached_file(rel: str, url: str) -> bytes:
    p = CACHE / rel
    if p.exists():
        return p.read_bytes()
    async with _lock(rel):
        if not p.exists():
            r = await client().get(url)
            r.raise_for_status()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(r.content)
    return p.read_bytes()


async def font(fontstack: str, rng: str) -> bytes | None:
    if not _FONT.fullmatch(fontstack) or not _RANGE.fullmatch(rng):
        return None
    return await _cached_file(f"fonts/{fontstack}/{rng}.pbf", f"{UPSTREAM}/fonts/{fontstack}/{rng}.pbf")


async def sprite(name: str) -> bytes | None:
    if not _SPRITE.fullmatch(name):
        return None
    st = await _cached_json("style-dark.json", STYLE_URL)
    base = st["sprite"] if isinstance(st["sprite"], str) else st["sprite"][0]["url"]
    tag = re.sub(r"[^A-Za-z0-9_]", "_", base.rsplit("/", 2)[-2])
    return await _cached_file(f"sprites/{tag}/{name}", f"{base.rsplit('/', 1)[0]}/{name}")


DETAIL_FROM_Z = 13     # below this, whole areas are cached; from here only each area's detail box


def tiles_for_areas():
    """Tiles to pre-load: every area at zoom 0-12, and each area's detail box (a city) at zoom 13-14.
    Parts of a large area outside its detail box are fetched and kept on first view."""
    seen = set()
    for a in areas():
        for t in _tiles_in(a["bbox"], range(0, DETAIL_FROM_Z)):
            if t not in seen:
                seen.add(t)
                yield t
        for t in _tiles_in(a.get("detail_bbox") or a["bbox"], range(DETAIL_FROM_Z, MAX_Z + 1)):
            if t not in seen:
                seen.add(t)
                yield t


def tiles_for_city(zooms=range(0, MAX_Z + 1)):
    """Every tile of the default area (kept for the tests and older scripts)."""
    return _tiles_in(SETTINGS["city"]["bbox"], zooms)


def _tiles_in(bbox, zooms):
    w, s, e, n = bbox
    w, s, e, n = w - MARGIN, s - MARGIN, e + MARGIN, n + MARGIN
    for z in zooms:
        k = 2 ** z
        def tx(lon): return min(k - 1, max(0, int((lon + 180) / 360 * k)))
        def ty(lat):
            r = math.radians(lat)
            return min(k - 1, max(0, int((1 - math.asinh(math.tan(r)) / math.pi) / 2 * k)))
        for x in range(tx(w), tx(e) + 1):
            for y in range(ty(n), ty(s) + 1):
                yield z, x, y
