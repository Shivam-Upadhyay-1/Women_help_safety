"""Safe places near me (task 4.6, working doc section 8)."""
import time

from ..features import crowd_levels, ratings_for
from ..geo import haversine, crowd_cell, is_night, now_local, rating_cell
from ..opening_hours import is_open, open_by_default
from ..scoring.places import PlaceInputs, is_shop_like, order_places, score_place
from ..settings import SETTINGS

SRID = SETTINGS["city"]["metric_srid"]


def staffed_state(kind: str, is_24h: bool, opening_hours: str | None, when, s: dict = SETTINGS) -> str:
    if kind == "police" or (kind == "hospital" and is_24h):
        return "police_or_24h_hospital"
    o = is_open(opening_hours, when)
    if o is True:
        return "probably_open"           # listed hours say open; not checked live
    if o is False:
        return "closed"
    if kind in ("hospital", "fire_station"):
        return "probably_open"
    if is_shop_like(kind) or kind in ("bus_station",):
        return "unknown" if open_by_default(when, s["shops"]["default_open_hour"], s["shops"]["default_close_hour"]) else "closed"
    return "unknown"


SAME_PLACE_M = 150


def _one_per_place(items: list[dict]) -> list[dict]:
    """Map data often has one place twice (a point and a building outline): same name and kind within
    150 m count once, keeping the better-scored, then nearer, entry."""
    best: dict[tuple, list[dict]] = {}
    for it in sorted(items, key=lambda x: (-x["score"], x["distance_m"])):
        key = (" ".join(it["name"].lower().split()), it["kind"])
        kept = best.setdefault(key, [])
        if not any(haversine((it["lon"], it["lat"]), (k["lon"], k["lat"])) < SAME_PLACE_M for k in kept):
            kept.append(it)
    return [it for group in best.values() for it in group]


def safe_places(conn, p: tuple[float, float], s: dict = SETTINGS) -> dict:
    t0 = time.perf_counter()
    sp, li, dg = s["safe_place"], s["lighting"], s["danger"]
    when = now_local()
    night = is_night(when)
    rows = conn.execute(f"""
        WITH u AS (SELECT ST_Transform(ST_SetSRID(ST_MakePoint(%(x)s, %(y)s), 4326), {SRID}) AS g)
        SELECT x.id, x.name, x.kind, x.types, x.opening_hours, x.is_24h,
               ST_X(ST_Transform(x.geom, 4326)) AS lon, ST_Y(ST_Transform(x.geom, 4326)) AS lat,
               ST_Distance(x.geom, u.g) AS distance_m,
               EXISTS (SELECT 1 FROM osm.osm_lights l WHERE l.kind = 'lamp' AND ST_DWithin(l.geom, x.geom, %(lamp)s))
                 OR EXISTS (SELECT 1 FROM osm.osm_lights l WHERE l.kind = 'lit_road' AND ST_DWithin(l.geom, x.geom, %(litr)s)) AS lit,
               EXISTS (SELECT 1 FROM osm.osm_lights l WHERE l.kind = 'unlit_road' AND ST_DWithin(l.geom, x.geom, 15)) AS unlit,
               (SELECT count(DISTINCT r.reporter_id) FROM light_reports r WHERE NOT r.removed
                  AND r.created_at > now() - make_interval(days => %(ld)s) AND ST_DWithin(r.geom, x.geom, %(lr)s)) AS broken,
               (SELECT count(DISTINCT d.reporter_id) FROM danger_reports d WHERE NOT d.removed
                  AND d.created_at > now() - make_interval(hours => %(dh)s) AND ST_DWithin(d.geom, x.geom, %(dr)s)) AS danger
        FROM osm.osm_places x, u
        WHERE ST_DWithin(x.geom, u.g, %(r)s)
          AND (x.types && ARRAY['HELP_POINT', 'ACTIVE_PLACE', 'TRANSIT'])
          AND x.name IS NOT NULL
        ORDER BY x.geom <-> u.g LIMIT 300""",
        {"x": p[0], "y": p[1], "r": sp["search_m"], "lamp": li["lamp_within_m"], "litr": li["lit_road_within_m"],
         "ld": li["broken_light_days"], "lr": li["broken_light_radius_m"], "dh": dg["hours"], "dr": dg["radius_m"]}).fetchall()

    c_cells = {r["id"]: crowd_cell((r["lon"], r["lat"]), s) for r in rows}
    r_cells = {r["id"]: rating_cell((r["lon"], r["lat"]), s) for r in rows}
    levels = crowd_levels(conn, list(c_cells.values()))
    ratings = ratings_for(conn, list(r_cells.values()), "night" if night else "day", s)
    items = []
    for r in rows:
        staffed = staffed_state(r["kind"], r["is_24h"], r["opening_hours"], when, s)
        lv = levels.get(c_cells[r["id"]], {}).get("level")
        if (r["broken"] or 0) >= li["broken_light_reports"] or r["unlit"]:
            lighting = "unlit"
        else:
            lighting = "lit" if r["lit"] else None
        rt = ratings.get(r_cells[r["id"]])
        sc = score_place(PlaceInputs(staffed=staffed, crowd=lv if lv in ("empty", "normal", "busy", "blocked") else None,
                                     lighting=lighting, is_night=night, raters=rt["raters"] if rt else 0,
                                     avg_rating=rt["avg"] if rt else None, danger_reports=r["danger"] or 0,
                                     distance_m=r["distance_m"]), s)
        if sc.label is None:
            continue
        reasons = []
        if staffed == "police_or_24h_hospital":
            reasons.append("Staffed day and night")
        elif staffed == "probably_open":
            reasons.append("Probably open (listed hours)")
        else:
            reasons.append("Opening hours not known")
        if lv in ("normal", "busy"):
            reasons.append(f"People around ({lv})")
        if night:
            reasons.append({"lit": "Lit at night", "unlit": "No lighting reported"}.get(lighting, "Lighting not known"))
        if r["danger"]:
            reasons.append(f"{r['danger']} unverified danger report{'s' if r['danger'] > 1 else ''} in 24 h")
        items.append({"id": r["id"], "name": r["name"], "kind": r["kind"], "types": r["types"],
                      "lon": r["lon"], "lat": r["lat"], "distance_m": round(r["distance_m"]),
                      "score": sc.score, "label": sc.label, "reasons": reasons,
                      "crowd": lv or "unknown", "hours": r["opening_hours"]})
    ordered = order_places(_one_per_place(items), s)[: sp["max_results"]]
    return {"night": night, "places": ordered, "elapsed_ms": round((time.perf_counter() - t0) * 1000),
            "note": "Open status is from listed or usual hours, not checked live."}
