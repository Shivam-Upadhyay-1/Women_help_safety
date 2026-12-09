"""Normal routes: fetch, then score and label (Phases 3 to 5).

POST /v1/routes returns routes at once; GET /v1/routes/{id}/scores adds
the safety colours. Route sets are held in memory for a short time only.
"""
import threading
import time
import uuid
from dataclasses import asdict
from datetime import datetime

from ..features import build_inputs, crowd_levels
from ..geo import crowd_cell, is_night, line_length, now_local, sample_points
from ..providers.base import LonLat, ProviderError, RouteProvider
from ..scoring.point import LEVEL_WORDS, RED, WHITE, score_point
from ..scoring.route import ConfidenceInput, LabelInput, confidence, label_routes, score_route
from ..settings import SETTINGS
from ..usage import CapReached

SRID = SETTINGS["city"]["metric_srid"]
TTL_S = 15 * 60
_SETS: dict[str, dict] = {}
_LOCK = threading.Lock()


def _gc():
    cutoff = time.time() - TTL_S
    with _LOCK:
        for k in [k for k, v in _SETS.items() if v["created"] < cutoff]:
            _SETS.pop(k, None)


def _route_json(set_id: str, i: int, r, extra: bool = False) -> dict:
    return {"id": f"{set_id}-{i}", "distance_m": round(r.distance_m), "duration_s": round(r.duration_s),
            "coords": r.coords, "warnings": r.warnings, "provider": r.provider, "extra": extra,
            "via": r.via}


def create_route_set(provider: RouteProvider, origin: LonLat, destination: LonLat, mode: str) -> dict:
    _gc()
    routes = provider.get_routes(origin, destination, mode)
    set_id = uuid.uuid4().hex[:12]
    data = {"id": set_id, "origin": origin, "destination": destination, "mode": mode,
            "created": time.time(), "routes": [_route_json(set_id, i, r) for i, r in enumerate(routes)]}
    with _LOCK:
        _SETS[set_id] = data
    return {"id": set_id, "mode": mode, "routes": data["routes"]}


def get_route_set(set_id: str) -> dict | None:
    with _LOCK:
        return _SETS.get(set_id)


def _line_wkt(coords) -> str:
    return "LINESTRING(" + ", ".join(f"{x} {y}" for x, y in coords) + ")"


def route_cells(coords) -> list[str]:
    """Every crowd cell the line passes through (dense sampling, not the 200 m score points)."""
    cells = []
    for p in sample_points(coords, 30):
        c = crowd_cell(p)
        if not cells or cells[-1] != c:
            cells.append(c)
    return cells


def danger_clusters(conn, coords, s: dict = SETTINGS) -> dict:
    """Danger reports near the line: max distinct reporters around any one report."""
    d = s["danger"]
    row = conn.execute(f"""
        WITH line AS (SELECT ST_Transform(ST_GeomFromText(%(wkt)s, 4326), {SRID}) AS g),
        near AS (SELECT r.* FROM danger_reports r, line WHERE NOT r.removed
                 AND r.created_at > now() - make_interval(hours => %(h)s) AND ST_DWithin(r.geom, line.g, %(rad)s))
        SELECT coalesce(max(c), 0) AS worst, count(*) AS reports FROM (
          SELECT (SELECT count(DISTINCT o.reporter_id) FROM danger_reports o WHERE NOT o.removed
                  AND o.created_at > now() - make_interval(hours => %(h)s) AND ST_DWithin(o.geom, n.geom, %(rad)s)) AS c
          FROM near n) x""", {"wkt": _line_wkt(coords), "h": d["hours"], "rad": d["radius_m"]}).fetchone()
    return {"worst": row["worst"], "reports": row["reports"]}


def recent_activity(conn, coords, s: dict = SETTINGS) -> bool:
    c = s["confidence"]
    row = conn.execute(f"""
        WITH line AS (SELECT ST_Transform(ST_GeomFromText(%(wkt)s, 4326), {SRID}) AS g)
        SELECT EXISTS (SELECT 1 FROM crowd_reports r, line WHERE NOT r.removed AND r.created_at > now() - make_interval(hours => %(h)s) AND ST_DWithin(r.geom, line.g, %(rad)s))
            OR EXISTS (SELECT 1 FROM danger_reports r, line WHERE NOT r.removed AND r.created_at > now() - make_interval(hours => %(h)s) AND ST_DWithin(r.geom, line.g, %(rad)s))
            OR EXISTS (SELECT 1 FROM light_reports r, line WHERE NOT r.removed AND r.created_at > now() - make_interval(hours => %(h)s) AND ST_DWithin(r.geom, line.g, %(rad)s))
            OR EXISTS (SELECT 1 FROM ratings r WHERE NOT r.removed AND r.created_at > now() - make_interval(hours => %(h)s) AND r.cell = ANY (%(cells)s)) AS recent""",
        {"wkt": _line_wkt(coords), "h": c["recent_hours"], "rad": c["recent_radius_m"],
         "cells": _rating_cells(coords)}).fetchone()
    return bool(row["recent"])


def _rating_cells(coords) -> list[str]:
    from ..geo import rating_cell
    return list({rating_cell(p) for p in sample_points(coords, 40)})


def _fmt_time(t: datetime) -> str:
    return t.strftime("%I:%M %p").lstrip("0").lower()


def _ago(t: datetime, now: datetime) -> str:
    mins = (now - t).total_seconds() / 60
    if mins < 60:
        return f"{int(mins)} min ago"
    if mins < 48 * 60:
        return f"{int(mins // 60)} h ago"
    return f"{int(mins // 1440)} days ago"


def activity_near(conn, routes_coords: list, s: dict = SETTINGS) -> dict:
    """One cheap check for the whole route set: are there any recent reports or ratings nearby at all?"""
    xs = [c[0] for coords in routes_coords for c in coords]
    ys = [c[1] for coords in routes_coords for c in coords]
    pad = 0.0015   # about 150 m
    env = f"ST_Transform(ST_MakeEnvelope({min(xs) - pad}, {min(ys) - pad}, {max(xs) + pad}, {max(ys) + pad}, 4326), {SRID})"
    h = s["confidence"]["recent_hours"]
    row = conn.execute(f"""SELECT
        EXISTS (SELECT 1 FROM danger_reports WHERE NOT removed AND created_at > now() - make_interval(hours => {int(s['danger']['hours'])}) AND geom && {env}) AS danger,
        EXISTS (SELECT 1 FROM crowd_reports WHERE NOT removed AND created_at > now() - make_interval(hours => {int(h)}) AND geom && {env})
          OR EXISTS (SELECT 1 FROM danger_reports WHERE NOT removed AND created_at > now() - make_interval(hours => {int(h)}) AND geom && {env})
          OR EXISTS (SELECT 1 FROM light_reports WHERE NOT removed AND created_at > now() - make_interval(hours => {int(h)}) AND geom && {env})
          OR EXISTS (SELECT 1 FROM ratings WHERE NOT removed AND created_at > now() - make_interval(hours => {int(h)})) AS recent
        """).fetchone()
    return row


def score_many(conn, route_list: list[dict], mode: str, when: datetime, night: bool, s: dict = SETTINGS) -> list[dict]:
    """Scores several routes with one batched lookup. Points shared by routes are looked up once."""
    per_route = [sample_points([tuple(c) for c in r["coords"]], s["sample_every_m"]) for r in route_list]
    key = lambda p: (round(p[0], 6), round(p[1], 6))
    unique: dict[tuple, int] = {}
    for pts in per_route:
        for p in pts:
            unique.setdefault(key(p), len(unique))
    upts = list(unique.keys())
    inputs, facts, _ = build_inputs(conn, upts, mode, when, night, s=s, parallel=True)
    scores = [score_point(i, s) for i in inputs]

    all_cells = [route_cells([tuple(c) for c in r["coords"]]) for r in route_list]
    levels = crowd_levels(conn, [c for cells in all_cells for c in cells])
    near = activity_near(conn, [r["coords"] for r in route_list], s)

    out = []
    for r, pts, cells in zip(route_list, per_route, all_cells):
        idx = [unique[key(p)] for p in pts]
        r_inputs = [inputs[i] for i in idx]
        r_facts = [facts[i] for i in idx]
        r_scores = [scores[i] for i in idx]
        rs = score_route(r_scores, s)
        removed, warnings = None, list(r.get("warnings", []))
        if any(levels.get(c, {}).get("level") == "blocked" for c in cells):
            removed = "Passes through an area where people cannot move"
        if near["danger"]:
            dc = danger_clusters(conn, r["coords"], s)
            if dc["worst"] >= s["danger"]["remove_at"]:
                removed = removed or f"{dc['worst']} people reported danger on this route in the last 24 hours"
            elif dc["reports"] > 0:
                warnings.append(f"{dc['reports']} unverified danger report{'s' if dc['reports'] > 1 else ''} on this route in the last 24 hours")
        if any(levels.get(c, {}).get("level") == "busy" for c in cells):
            warnings.append("Busy crowd reported on part of this route")
        rated_share = sum(1 for i in r_inputs if i.raters >= s["min_raters"]) / max(1, len(r_inputs))
        recent = recent_activity(conn, r["coords"], s) if near["recent"] else False
        conf = confidence(ConfidenceInput(rated_share=rated_share, recent_report_or_rating=recent,
                                          shops_checked_live=False), s)
        out.append({
            "id": r["id"], "score": rs.score, "level": rs.level, "word": LEVEL_WORDS[rs.level],
            "average": rs.average, "worst": rs.worst, "white_share": rs.white_share, "capped": rs.capped,
            "confidence": conf.level, "confidence_evidence": conf.evidence,
            "removed": removed, "warnings": warnings,
            "reasons": _reasons(r_facts, r_scores, r_inputs, night, when, rs, conf.level, s),
            "points": [{"lon": p[0], "lat": p[1], "score": sc.score, "level": sc.level} for p, sc in zip(pts, r_scores)],
        })
    return out


def score_one(conn, route: dict, mode: str, when: datetime, night: bool, s: dict = SETTINGS) -> dict:
    return score_many(conn, [route], mode, when, night, s)[0]


def _reasons(facts, scores, inputs, night, when, rs, conf_level, s) -> list[str]:
    out = []
    open_ids = set()
    for f in facts:
        open_ids.update(f.get("open_shop_ids", []))
    if any(i.shops_known for i in inputs):
        out.append(f"{len(open_ids)} shop{'s' if len(open_ids) != 1 else ''} listed open along the way (by listed or usual hours)")
    police = [f["help_m"] for f in facts if f.get("help_kind") == "police" and f.get("help_m") is not None]
    hosp = [f["help_m"] for f in facts if f.get("help_kind") == "hospital" and f.get("help_m") is not None]
    if police:
        out.append(f"Police station {int(round(min(police), -1))} m from the route at its closest")
    elif hosp:
        out.append(f"Hospital {int(round(min(hosp), -1))} m from the route at its closest")
    rated = [i for i in inputs if i.raters >= s["min_raters"]]
    if rated:
        raters = max(i.raters for i in rated)
        avg = sum(i.avg_rating for i in rated) / len(rated)
        out.append(f"{raters} verified walkers: {avg:.1f} out of 5 {'at night' if night else 'by day'}")
    else:
        out.append("Not enough ratings yet on this route")
    if night:
        lit = sum(1 for i in inputs if i.lighting == "lit")
        unknown = sum(1 for i in inputs if i.lighting is None)
        out.append(f"Lighting: {round(100 * lit / max(1, len(inputs)))}% lit, {round(100 * unknown / max(1, len(inputs)))}% unknown")
    last = [f["last_danger"] for f in facts if f.get("last_danger")]
    out.append(f"Last problem reported: {_ago(max(last), when)}" if last else "No recent reports of problems")
    if rs.level == WHITE:
        out.append(f"Not enough data on {round(rs.white_share * 100)}% of this route")
    if rs.capped:
        out.append("One stretch scores Avoid, so this route is shown no higher than Moderate")
    out.append(f"Confidence: {conf_level.title()}")
    return out


def _safer_points(conn, set_data, s: dict = SETTINGS) -> list[LonLat]:
    o, d = set_data["origin"], set_data["destination"]
    mid = ((o[0] + d[0]) / 2, (o[1] + d[1]) / 2)
    radius = s["no_good_route"]["safer_point_search_m"]
    mains = s["road_points"]["classes"]["main"]
    rows = conn.execute(f"""
        WITH m AS (SELECT ST_Transform(ST_SetSRID(ST_MakePoint(%(x)s, %(y)s), 4326), {SRID}) AS g)
        (SELECT ST_X(ST_Transform(ST_LineInterpolatePoint(e.geom, 0.5), 4326)) AS lon,
                ST_Y(ST_Transform(ST_LineInterpolatePoint(e.geom, 0.5), 4326)) AS lat
         FROM osm.walk_edges e, m WHERE e.highway = ANY (%(mains)s) AND ST_DWithin(e.geom, m.g, %(r)s)
         ORDER BY coalesce(e.shops_100m, 0) DESC, (e.lit = 'yes') DESC NULLS LAST, e.geom <-> m.g LIMIT 1)
        UNION ALL
        (SELECT ST_X(ST_Transform(p.geom, 4326)), ST_Y(ST_Transform(p.geom, 4326))
         FROM osm.osm_places p, m WHERE p.kind = 'police' AND ST_DWithin(p.geom, m.g, %(r)s)
         ORDER BY p.geom <-> m.g LIMIT 1)""",
        {"x": mid[0], "y": mid[1], "mains": mains, "r": radius}).fetchall()
    return [(r["lon"], r["lat"]) for r in rows][: s["no_good_route"]["max_extra_routes"]]


def score_route_set(conn, provider: RouteProvider | None, set_id: str, s: dict = SETTINGS) -> dict:
    data = get_route_set(set_id)
    if data is None:
        raise KeyError(set_id)
    t0 = time.perf_counter()
    when = now_local()
    night = is_night(when)
    mode = data["mode"]
    scored = score_many(conn, data["routes"], mode, when, night, s)

    ng = s["no_good_route"]
    note = None
    usable = [x for x in scored if not x["removed"]]
    if provider and not data.get("extra_done") and (not usable or all(x["score"] < ng["retry_below"] for x in usable)):
        data["extra_done"] = True
        for via in _safer_points(conn, data, s):
            try:
                extra = provider.get_routes(tuple(data["origin"]), tuple(data["destination"]), mode, [via])
            except (ProviderError, CapReached):
                break
            if extra:
                rj = _route_json(set_id, len(data["routes"]), extra[0], extra=True)
                data["routes"].append(rj)
                scored.append(score_one(conn, rj, mode, when, night, s))
        usable = [x for x in scored if not x["removed"]]

    routes_by_id = {r["id"]: r for r in data["routes"]}
    labels = label_routes([LabelInput(x["id"], routes_by_id[x["id"]]["distance_m"], routes_by_id[x["id"]]["duration_s"],
                                      x["score"], x["level"]) for x in usable], s)
    for x in scored:
        x["labels"] = labels.get(x["id"], [])
        if "SAFEST" in x["labels"]:
            x["reasons"].insert(0, f"Better choice at {_fmt_time(when)}")
    if not usable or all(x["score"] < ng["nothing_below"] for x in usable):
        note = "No recommended route"
    elif all(x["level"] in (WHITE, RED) for x in usable):
        note = "None of these routes has enough data or a good score"
    return {"id": set_id, "night": night, "time": when.isoformat(), "note": note, "scores": scored,
            "routes": data["routes"], "elapsed_ms": round((time.perf_counter() - t0) * 1000)}
