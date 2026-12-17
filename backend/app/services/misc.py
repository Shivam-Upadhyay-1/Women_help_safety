"""Markers, place search, venues for offline use, background jobs."""
import h3
import httpx

from ..areas import area_or_default
from ..geo import cell_center, crowd_cell
from ..settings import GEOCODER_URL, SETTINGS
from ..usage import CapReached, take
from .routes import route_cells

SRID = SETTINGS["city"]["metric_srid"]


def _pt(lon, lat) -> str:
    return f"ST_Transform(ST_SetSRID(ST_MakePoint({float(lon)}, {float(lat)}), 4326), {SRID})"


# ---------------- markers (task 2.3) ----------------

def list_markers(conn, user: dict) -> list[dict]:
    return conn.execute("""SELECT id, name, ST_X(ST_Transform(geom, 4326)) AS lon, ST_Y(ST_Transform(geom, 4326)) AS lat
                           FROM markers WHERE user_id = %s ORDER BY id""", (user["id"],)).fetchall()


def add_marker(conn, user: dict, name: str, lon: float, lat: float) -> dict:
    name = (name or "").strip()[:80] or "Saved place"
    return conn.execute(f"""INSERT INTO markers (user_id, name, geom) VALUES (%s, %s, {_pt(lon, lat)})
                            RETURNING id, name, ST_X(ST_Transform(geom, 4326)) AS lon, ST_Y(ST_Transform(geom, 4326)) AS lat""",
                        (user["id"], name)).fetchone()


def rename_marker(conn, user: dict, marker_id: int, name: str) -> None:
    conn.execute("UPDATE markers SET name = %s WHERE id = %s AND user_id = %s",
                 ((name or "").strip()[:80] or "Saved place", marker_id, user["id"]))


def delete_marker(conn, user: dict, marker_id: int) -> None:
    conn.execute("DELETE FROM markers WHERE id = %s AND user_id = %s", (marker_id, user["id"]))


# ---------------- search (task 2.2, OSM-based) ----------------

_geocoder: httpx.Client | None = None
_geo_cache: dict[tuple, list[dict]] = {}


def _geocoder_client() -> httpx.Client:
    # One reused client: a new connection per search cost about 2 s (DNS + TLS) on this network.
    global _geocoder
    if _geocoder is None:
        _geocoder = httpx.Client(trust_env=False, headers={"User-Agent": "Haven-safety-map/0.1"})
    return _geocoder


def search_local(conn, q: str, near: tuple[float, float]) -> list[dict]:
    """Places and street names of this city, nearest first; a few milliseconds with the trigram indexes."""
    here = _pt(*near)
    places = conn.execute(f"""
        SELECT name, kind, ST_X(ST_Transform(geom, 4326)) AS lon, ST_Y(ST_Transform(geom, 4326)) AS lat
        FROM osm.osm_places WHERE name ILIKE %s
        ORDER BY (lower(name) LIKE lower(%s)) DESC, geom <-> {here} LIMIT 6""",
        (f"%{q}%", f"{q}%")).fetchall()
    streets = conn.execute(f"""
        SELECT name, lon, lat, ST_Distance(geom, {here}) AS d FROM osm.osm_streets WHERE name ILIKE %s
        ORDER BY (lower(name) LIKE lower(%s)) DESC, geom <-> {here} LIMIT 3""",
        (f"%{q}%", f"{q}%")).fetchall()
    out = [{"name": r["name"], "detail": r["kind"].replace("shop:", "").replace("_", " "), "lon": r["lon"],
            "lat": r["lat"], "kind": r["kind"], "source": "osm"} for r in places]
    def away(d):
        return f"{d / 1000:.1f} km away" if d >= 1000 else f"{int(round(d, -1))} m away"
    out += [{"name": r["name"], "detail": f"street · {away(r['d'])}", "lon": r["lon"], "lat": r["lat"],
             "kind": "street", "source": "osm"} for r in streets]
    return out


def search_remote(conn, q: str, near: tuple[float, float], s: dict = SETTINGS) -> list[dict]:
    # Results are kept for the session, keyed on the query and a ~1 km area, so retyping costs nothing.
    key = (q.lower(), round(near[0], 2), round(near[1], 2))
    if key in _geo_cache:
        return _geo_cache[key]
    out = []
    try:
        take(conn, "geocode", s)
        w, so, e, n = area_or_default(near, s)["bbox"]      # addresses in the area the person is in
        r = _geocoder_client().get(GEOCODER_URL, params={"q": q, "limit": 6, "lat": near[1], "lon": near[0],
                                                         "bbox": f"{w},{so},{e},{n}"},
                                   timeout=s["timeouts_ms"]["geocode"] / 1000)
        if r.status_code != 200:
            return []
        for f in r.json().get("features", []):
            p = f.get("properties", {})
            lon, lat = f["geometry"]["coordinates"]
            if not (w <= lon <= e and so <= lat <= n):
                continue
            detail = ", ".join(x for x in (p.get("street"), p.get("district") or p.get("city")) if x)
            out.append({"name": p.get("name") or p.get("street") or q, "detail": detail, "lon": lon, "lat": lat,
                        "kind": p.get("osm_value"), "source": "photon"})
    except (CapReached, httpx.HTTPError, ValueError, KeyError):
        return []
    if len(_geo_cache) > 2000:
        _geo_cache.clear()
    _geo_cache[key] = out
    return out


def merge_results(*lists: list[dict]) -> list[dict]:
    seen, uniq = set(), []
    for o in (x for lst in lists for x in lst):
        k = (o["name"].lower(), round(o["lon"], 4), round(o["lat"], 4))
        if k not in seen:
            seen.add(k)
            uniq.append(o)
    return uniq[:8]


def search(conn, q: str, near: tuple[float, float] | None, s: dict = SETTINGS, part: str = "all") -> list[dict]:
    """part: "local" (this city's places only, fast), "remote" (address search only), or "all"."""
    q = (q or "").strip()
    if len(q) < 2:
        return []
    near = near or tuple(s["city"]["center"])
    local = search_local(conn, q, near) if part in ("all", "local") else []
    remote = search_remote(conn, q, near, s) if part == "remote" or (part == "all" and len(local) < 6) else []
    return merge_results(local, remote)


# ---------------- venues for offline use (task 8.8) ----------------

def venues_near(conn, lon: float, lat: float, s: dict = SETTINGS) -> list[dict]:
    r = s["offline_venue_radius_m"]
    venues = conn.execute(f"""SELECT id, name, kind, reviewed, ST_X(ST_Transform(geom, 4326)) AS lon, ST_Y(ST_Transform(geom, 4326)) AS lat
                              FROM venues WHERE ST_DWithin(geom, {_pt(lon, lat)}, %s + radius_m)""", (r,)).fetchall()
    out = []
    for v in venues:
        exits = conn.execute("""SELECT name, reviewed, ST_X(ST_Transform(geom, 4326)) AS lon, ST_Y(ST_Transform(geom, 4326)) AS lat
                                FROM venue_exits WHERE venue_id = %s""", (v["id"],)).fetchall()
        relief = conn.execute(f"""SELECT name, area_m2, exits, reviewed, ST_X(ST_Transform(geom, 4326)) AS lon, ST_Y(ST_Transform(geom, 4326)) AS lat
                                  FROM relief_places WHERE NOT closed AND (venue_id = %s OR ST_DWithin(geom, {_pt(v['lon'], v['lat'])}, 1500))""",
                              (v["id"],)).fetchall()
        out.append({**v, "exits": exits, "relief_places": relief})
    return out


# ---------------- background jobs ----------------

def trip_alerts(conn) -> list[tuple[int, dict]]:
    """Task 7.6: tell people with an active trip when their route now crosses a Busy or Blocked area."""
    trips = conn.execute("""SELECT id, user_id, ST_AsText(ST_Transform(route, 4326)) AS wkt FROM trips
                            WHERE ended_at IS NULL AND route IS NOT NULL AND started_at > now() - interval '6 hours'""").fetchall()
    if not trips:
        return []
    bad = {r["cell"]: r["level"] for r in conn.execute(
        "SELECT cell, level FROM crowd_state WHERE level IN ('busy', 'blocked')").fetchall()}
    if not bad:
        return []
    out = []
    for t in trips:
        coords = [tuple(map(float, xy.split())) for xy in t["wkt"][len("LINESTRING("):-1].split(",")]
        for c in route_cells(coords):
            if c in bad:
                ins = conn.execute("""INSERT INTO trip_alerts (trip_id, cell, level) VALUES (%s, %s, %s)
                                      ON CONFLICT DO NOTHING RETURNING trip_id""", (t["id"], c, bad[c])).fetchone()
                if ins:
                    lon, lat = cell_center(c)
                    msg = {"type": "route_alert", "level": bad[c], "lon": lon, "lat": lat,
                           "text": ("People cannot move in an area on your route. It has been removed from your options; "
                                    "choose a new route." if bad[c] == "blocked" else
                                    "Busy crowd reported ahead on your route.")}
                    conn.execute("INSERT INTO notifications (user_id, kind, payload) VALUES (%s, 'route_alert', %s::jsonb)",
                                 (t["user_id"], __import__("json").dumps(msg)))
                    out.append((t["user_id"], msg))
                break
    return out


def watch_clear(conn, user: dict, lon: float, lat: float, name: str | None) -> None:
    conn.execute("""INSERT INTO crowd_watches (user_id, cell, place_name) VALUES (%s, %s, %s)
                    ON CONFLICT (user_id, cell) DO UPDATE SET notified_at = NULL, created_at = now()""",
                 (user["id"], crowd_cell((lon, lat)), name))


def watches_cleared(conn) -> list[tuple[int, dict]]:
    rows = conn.execute("""SELECT w.id, w.user_id, w.cell, w.place_name FROM crowd_watches w
                           LEFT JOIN crowd_state c ON c.cell = w.cell
                           WHERE w.notified_at IS NULL AND w.created_at > now() - interval '12 hours'
                             AND (c.level IS NULL OR c.level NOT IN ('blocked', 'busy'))""").fetchall()
    out = []
    for r in rows:
        conn.execute("UPDATE crowd_watches SET notified_at = now() WHERE id = %s", (r["id"],))
        msg = {"type": "watch", "text": f"No recent reports of crowding at {r['place_name'] or 'the place you were watching'}. "
                                        "Check the map before you go.", "cell": r["cell"]}
        conn.execute("INSERT INTO notifications (user_id, kind, payload) VALUES (%s, 'watch', %s::jsonb)",
                     (r["user_id"], __import__("json").dumps(msg)))
        out.append((r["user_id"], msg))
    return out


def presence_usual_update(conn, s: dict = SETTINGS) -> None:
    """Keep a running average of app users per cell and hour of week (baseline for the weak signal)."""
    conn.execute("""
        INSERT INTO presence_usual (cell, week_hour, mean, samples)
        SELECT cell, (extract(isodow FROM now() AT TIME ZONE %s)::int - 1) * 24 + extract(hour FROM now() AT TIME ZONE %s)::int,
               count(*), 1
        FROM presence WHERE seen_at > now() - interval '5 minutes' GROUP BY cell
        ON CONFLICT (cell, week_hour) DO UPDATE SET
          mean = (presence_usual.mean * least(presence_usual.samples, 200) + EXCLUDED.mean) / (least(presence_usual.samples, 200) + 1),
          samples = presence_usual.samples + 1""", (s["city"]["timezone"], s["city"]["timezone"]))
