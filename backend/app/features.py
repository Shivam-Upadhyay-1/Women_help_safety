"""Raw facts for scoring points, read from PostGIS in one batched query.

Nothing here is a score: it only collects what is known near each point.
"""
from datetime import datetime

from .geo import crowd_cell, rating_cell
from .opening_hours import is_open, open_by_default
from .scoring.point import PointInputs, road_class_for
from .settings import SETTINGS

SRID = SETTINGS["city"]["metric_srid"]

POINT_SQL = f"""
WITH p AS (
  SELECT ord::int AS ord, ST_Transform(ST_SetSRID(ST_MakePoint(lon, lat), 4326), {SRID}) AS g
  FROM unnest(%(lons)s::float8[], %(lats)s::float8[]) WITH ORDINALITY AS t(lon, lat, ord)
)
SELECT p.ord,
  e.highway, e.lit AS edge_lit, e.dist AS edge_m,
  h.kind AS help_kind, h.dist AS help_m, h.name AS help_name,
  sh.shop_known, sh.shops,
  li.lamp, li.lit_road,
  {{reports}}
FROM p
LEFT JOIN LATERAL (
  SELECT w.highway, w.lit, ST_Distance(w.geom, p.g) AS dist FROM osm.walk_edges w
  WHERE ST_DWithin(w.geom, p.g, 40)          -- further than 40 m: road type unknown
  ORDER BY w.geom <-> p.g LIMIT 1) e ON true
LEFT JOIN LATERAL (
  SELECT x.kind, x.name, ST_Distance(x.geom, p.g) AS dist FROM osm.osm_places x
  WHERE x.kind IN ('police', 'hospital') AND ST_DWithin(x.geom, p.g, %(help_m)s)
  ORDER BY x.geom <-> p.g LIMIT 1) h ON true
LEFT JOIN LATERAL (
  SELECT count(*) > 0 AS shop_known,
         coalesce(array_agg(s.id::text || '|' || coalesce(s.opening_hours, ''))
                  FILTER (WHERE ST_DWithin(s.geom, p.g, %(shop_m)s)), '{{}}') AS shops
  FROM osm.osm_places s
  WHERE 'ACTIVE_PLACE' = ANY (s.types) AND ST_DWithin(s.geom, p.g, %(known_m)s)) sh ON true
LEFT JOIN LATERAL (
  SELECT coalesce(bool_or(l.kind = 'lamp' AND ST_DWithin(l.geom, p.g, %(lamp_m)s)), false) AS lamp,
         coalesce(bool_or(l.kind = 'lit_road' AND ST_DWithin(l.geom, p.g, %(lit_m)s)), false) AS lit_road
  FROM osm.osm_lights l
  WHERE l.kind IN ('lamp', 'lit_road') AND ST_DWithin(l.geom, p.g, greatest(%(lamp_m)s, %(lit_m)s))) li ON true
ORDER BY p.ord
"""

REPORT_COLUMNS = """
  (SELECT count(DISTINCT r.reporter_id) FROM light_reports r WHERE NOT r.removed
     AND r.created_at > now() - make_interval(days => %(light_days)s) AND ST_DWithin(r.geom, p.g, %(light_r)s)) AS broken_lights,
  (SELECT count(DISTINCT d.reporter_id) FROM danger_reports d WHERE NOT d.removed
     AND d.created_at > now() - make_interval(hours => %(danger_h)s) AND ST_DWithin(d.geom, p.g, %(danger_r)s)) AS danger,
  (SELECT max(d.created_at) FROM danger_reports d WHERE NOT d.removed AND ST_DWithin(d.geom, p.g, %(danger_r)s)) AS last_danger"""
NO_REPORT_COLUMNS = "0 AS broken_lights, 0 AS danger, NULL::timestamptz AS last_danger"


def any_reports_near(conn, points: list[tuple[float, float]]) -> bool:
    """Cheap check: any danger or light reports at all around these points (any age, for 'last problem')."""
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    pad = 0.0015
    env = (f"ST_Transform(ST_MakeEnvelope({min(xs) - pad}, {min(ys) - pad}, {max(xs) + pad}, {max(ys) + pad}, 4326), {SRID})")
    return conn.execute(f"""SELECT EXISTS (SELECT 1 FROM danger_reports WHERE NOT removed AND geom && {env})
                                OR EXISTS (SELECT 1 FROM light_reports WHERE NOT removed AND geom && {env}) AS any""").fetchone()["any"]


RATINGS_SQL = """
SELECT cell, count(*) AS raters, sum(score * w) / sum(w) AS avg
FROM (
  SELECT DISTINCT ON (cell, rater_id) cell, rater_id, score,
         power(%(decay)s, extract(epoch FROM now() - created_at) / 2592000.0) AS w
  FROM ratings
  WHERE NOT removed AND period = %(period)s AND cell = ANY (%(cells)s) AND rater_id IS NOT NULL
  ORDER BY cell, rater_id, created_at DESC
) x GROUP BY cell
"""


def crowd_levels(conn, cells: list[str]) -> dict[str, dict]:
    if not cells:
        return {}
    rows = conn.execute("SELECT cell, level, reason, official FROM crowd_state WHERE cell = ANY (%s)",
                        (list(set(cells)),)).fetchall()
    return {r["cell"]: r for r in rows}


def ratings_for(conn, cells: list[str], period: str, s: dict = SETTINGS) -> dict[str, dict]:
    if not cells:
        return {}
    rows = conn.execute(RATINGS_SQL, {"decay": s["rating_monthly_decay"], "period": period,
                                      "cells": list(set(cells))}).fetchall()
    return {r["cell"]: {"raters": r["raters"], "avg": float(r["avg"])} for r in rows}


def point_facts(conn, points: list[tuple[float, float]], s: dict = SETTINGS) -> list[dict]:
    if not points:
        return []
    sh, li, dg = s["shops"], s["lighting"], s["danger"]
    cols = REPORT_COLUMNS if any_reports_near(conn, points) else NO_REPORT_COLUMNS
    return conn.execute(POINT_SQL.replace("{reports}", cols), {
        "lons": [p[0] for p in points], "lats": [p[1] for p in points],
        "known_m": sh["known_if_osm_shop_within_m"], "shop_m": sh["radius_m"],
        "lamp_m": li["lamp_within_m"], "lit_m": li["lit_road_within_m"],
        "light_days": li["broken_light_days"], "light_r": li["broken_light_radius_m"],
        "danger_h": dg["hours"], "danger_r": dg["radius_m"], "help_m": s["help"]["mid_m"] * 2,
    }).fetchall()


def shops_open(shops: list[str], when: datetime, s: dict = SETTINGS) -> list[str]:
    """IDs of shops open at `when` by listed hours, else by the usual 10 am to 9 pm."""
    out = []
    default = open_by_default(when, s["shops"]["default_open_hour"], s["shops"]["default_close_hour"])
    for item in shops:
        sid, _, oh = item.partition("|")
        o = is_open(oh or None, when)
        if o is True or (o is None and default):
            out.append(sid)
    return out


def lighting_state(fact: dict, s: dict = SETTINGS) -> str | None:
    if (fact.get("broken_lights") or 0) >= s["lighting"]["broken_light_reports"]:
        return "unlit"
    if fact.get("edge_lit") == "yes" or fact.get("lamp") or fact.get("lit_road"):
        return "lit"
    if fact.get("edge_lit") == "no":
        return "unlit"
    return None


def point_facts_parallel(conn, points: list[tuple[float, float]], s: dict = SETTINGS, parts: int = 2) -> list[dict]:
    """Task 10.2: split large lookups across pooled connections and run them at the same time."""
    from concurrent.futures import ThreadPoolExecutor
    from . import db
    if len(points) < 60 or db._pool is None:
        return point_facts(conn, points, s)
    size = -(-len(points) // parts)
    chunks = [points[i:i + size] for i in range(0, len(points), size)]

    def run(chunk):
        with db.connection() as c:
            return point_facts(c, chunk, s)
    with ThreadPoolExecutor(max_workers=len(chunks)) as ex:
        results = list(ex.map(run, chunks))
    return [row for part in results for row in part]


def build_inputs(conn, points: list[tuple[float, float]], mode: str, when: datetime, night: bool,
                 live_shops: dict[int, int] | None = None, s: dict = SETTINGS, parallel: bool = False):
    """Returns (inputs, facts, cells) for every point."""
    facts = point_facts_parallel(conn, points, s) if parallel else point_facts(conn, points, s)
    c_cells = [crowd_cell(p, s) for p in points]
    r_cells = [rating_cell(p, s) for p in points]
    crowd = crowd_levels(conn, c_cells)
    ratings = ratings_for(conn, r_cells, "night" if night else "day", s)
    inputs = []
    for i, f in enumerate(facts):
        open_ids = shops_open(f["shops"] or [], when, s)
        f["open_shop_ids"] = open_ids
        level = crowd.get(c_cells[i], {}).get("level")
        r = ratings.get(r_cells[i])
        on_road = f["edge_m"] is not None and f["edge_m"] <= 40
        live = (live_shops or {}).get(i)
        inputs.append(PointInputs(
            is_night=night,
            crowd=level if level in ("empty", "normal", "busy", "blocked") else None,
            shops_known=bool(f["shop_known"]) or live is not None,
            open_shops=live if live is not None else len(open_ids),
            lighting=lighting_state(f, s),
            raters=r["raters"] if r else 0,
            avg_rating=r["avg"] if r else None,
            danger_reports=f["danger"] or 0,
            help_m=f["help_m"],
            road_class=road_class_for(f["highway"], mode, s) if on_road else None,
        ))
        f["crowd_level"] = level or "unknown"
        f["crowd_reason"] = crowd.get(c_cells[i], {}).get("reason")
        f["raters"] = r["raters"] if r else 0
        f["avg_rating"] = r["avg"] if r else None
    return inputs, facts, c_cells
