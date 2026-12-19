"""Engine 2: less crowded places through less crowded paths (Phase 8, working doc section 10).

Runs only on our own OSM walking network with pgRouting. Never uses Google.
"""
import io
import math
import time
from functools import lru_cache

import h3

from ..features import crowd_levels, ratings_for
from ..geo import cell_center, crowd_cell, haversine, is_night as night_now, now_local, rating_cell
from ..opening_hours import open_by_default
from ..scoring.crowd import BLOCKED, BUSY, UNKNOWN, comfort, crowd_risk
from ..scoring.crowd_route import (ReliefInputs, choice_score, edge_cost, path_score_from, pick_place,
                                   place_capacity_users, relief_rejected, relief_score, should_switch)
from ..scoring.point import WHITE, PointInputs, road_class_for, score_point
from ..settings import SETTINGS
from .crowd import blocked_area

SRID = SETTINGS["city"]["metric_srid"]
LonLat = tuple[float, float]


class NoNetwork(Exception):
    pass


def _pt(p: LonLat) -> str:
    return f"ST_Transform(ST_SetSRID(ST_MakePoint({float(p[0])}, {float(p[1])}), 4326), {SRID})"


def _nearest_node(conn, p: LonLat) -> int | None:
    row = conn.execute(f"SELECT id FROM osm.walk_nodes ORDER BY geom <-> {_pt(p)} LIMIT 1").fetchone()
    return row["id"] if row else None


def _edge_safety(key: tuple, night: bool, s: dict) -> float | None:
    return _edge_safety_cached(key, night, id(s))


_SETTINGS_BY_ID: dict[int, dict] = {}


@lru_cache(maxsize=20000)
def _edge_safety_cached(key: tuple, night: bool, sid: int) -> float | None:
    s = _SETTINGS_BY_ID[sid]
    crowd, shops_known, open_shops, lighting, raters, avg, danger, help_m, road = key
    sc = score_point(PointInputs(is_night=night, crowd=crowd, shops_known=shops_known, open_shops=open_shops,
                                 lighting=lighting, raters=raters, avg_rating=avg, danger_reports=danger,
                                 help_m=help_m, road_class=road), s)
    return None if sc.level == WHITE else sc.score


def load_edges(conn, area_sql: str, centre: LonLat | None, s: dict = SETTINGS) -> list[dict]:
    """Path segments in the area with their raw facts and, if given, distances of each end to a centre.
    area_sql may be a geometry, or 'NEAR:lon,lat,radius' for a fast circle search."""
    d, li = s["danger"], s["lighting"]
    centre_sql = _pt(centre) if centre else "NULL::geometry"
    if area_sql.startswith("NEAR:"):
        lon, lat, r = map(float, area_sql[5:].split(","))
        where = f"ST_DWithin(e.geom, {_pt((lon, lat))}, {r})"
        area_sql = f"ST_Buffer({_pt((lon, lat))}, {r})"
    else:
        where = "ST_Intersects(e.geom, area.g)"
    edges = conn.execute(f"""
        WITH area AS (SELECT {area_sql} AS g), c AS (SELECT {centre_sql} AS g)
        SELECT e.id, e.source, e.target, e.length_m, e.highway, e.lit, e.shops_100m, e.shop_300m, e.help_m, e.lamp_30m,
               e.mid_lon AS lon, e.mid_lat AS lat, e.s_lon AS sx, e.s_lat AS sy, e.t_lon AS tx, e.t_lat AS ty,
               e.cell10, e.cell11, 0 AS danger, 0 AS broken
        FROM osm.walk_edges e, area, c
        WHERE {where}""").fetchall()
    return _add_report_counts(conn, edges, s)


def _add_report_counts(conn, edges: list[dict], s: dict = SETTINGS) -> list[dict]:
    """Danger and broken-light reports are few: start from them and find the segments they touch."""
    d, li = s["danger"], s["lighting"]
    if not edges:
        return edges
    xs = [e["lon"] for e in edges]
    ys = [e["lat"] for e in edges]
    area_sql = f"ST_Transform(ST_MakeEnvelope({min(xs)}, {min(ys)}, {max(xs)}, {max(ys)}, 4326), {SRID})"
    by_id = {e["id"]: e for e in edges}
    for e in edges:
        e["danger"] = e["broken"] = 0
    for table, col, interval, radius in (
            ("danger_reports", "danger", f"make_interval(hours => {int(d['hours'])})", float(d["radius_m"])),
            ("light_reports", "broken", f"make_interval(days => {int(li['broken_light_days'])})",
             float(li["broken_light_radius_m"]))):
        rows = conn.execute(f"""
            WITH area AS (SELECT {area_sql} AS g)
            SELECT e.id, count(DISTINCT r.reporter_id) AS n
            FROM {table} r JOIN osm.walk_edges e ON ST_DWithin(r.geom, e.geom, {radius}), area
            WHERE NOT r.removed AND r.created_at > now() - {interval} AND ST_DWithin(r.geom, area.g, {radius})
            GROUP BY e.id""").fetchall()
        for r in rows:
            if r["id"] in by_id:
                by_id[r["id"]][col] = r["n"]
    return edges


WORST_FIRST = (BLOCKED, BUSY, UNKNOWN, "normal", "empty")


def _xy(c: LonLat, p: LonLat) -> tuple[float, float]:
    k = math.cos(math.radians(c[1]))
    return ((p[0] - c[0]) * 111_320 * k, (p[1] - c[1]) * 110_574)


def _seg_dist(a, b) -> float:
    """Distance from the origin to segment a-b (local metres)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0.0, min(1.0, -(a[0] * dx + a[1] * dy) / (dx * dx + dy * dy or 1)))
    return math.hypot(a[0] + t * dx, a[1] + t * dy)


def centre_distances(e: dict, centre: LonLat) -> None:
    """d_source, d_target and the closest approach d_min of a segment to the centre (start-middle-end polyline)."""
    s0, m0, t0 = _xy(centre, (e["sx"], e["sy"])), _xy(centre, (e["lon"], e["lat"])), _xy(centre, (e["tx"], e["ty"]))
    e["d_source"], e["d_target"] = math.hypot(*s0), math.hypot(*t0)
    e["d_min"] = min(_seg_dist(s0, m0), _seg_dist(m0, t0))


def touched_levels(conn, edge_ids: list[int]) -> dict[int, str]:
    """For segments touching any cell with a known crowd level: the most dangerous level they touch.
    Uses the (few) cells with a level, so it stays cheap."""
    from ..geo import cell_boundary
    rows = conn.execute("SELECT cell, level FROM crowd_state").fetchall()
    if not rows or not edge_ids:
        return {}
    cells = [r["cell"] for r in rows]
    wkts = ["POLYGON((" + ", ".join(f"{x} {y}" for x, y in cell_boundary(c) + [cell_boundary(c)[0]]) + "))" for c in cells]
    hits = conn.execute(f"""
        WITH c AS (SELECT cell, ST_Transform(ST_GeomFromText(wkt, 4326), {SRID}) AS g
                   FROM unnest(%s::text[], %s::text[]) AS t(cell, wkt))
        SELECT e.id, c.cell FROM c JOIN osm.walk_edges e ON ST_Intersects(e.geom, c.g)
        WHERE e.id = ANY (%s)""", (cells, wkts, edge_ids)).fetchall()
    level_of = {r["cell"]: r["level"] for r in rows}
    out: dict[int, str] = {}
    for h in hits:
        lv = level_of[h["cell"]]
        cur = out.get(h["id"])
        if cur is None or WORST_FIRST.index(lv) < WORST_FIRST.index(cur):
            out[h["id"]] = lv
    return out


def price_edges(conn, edges: list[dict], night: bool, inside_centre: LonLat | None, s: dict = SETTINGS,
                area_cells: set | None = None):
    """Adds cost / reverse_cost and crowd level to every edge (working doc section 10, PATH COST).

    Inside rule: for a person inside a Blocked area, a segment touching it may be used only
    from an inside end, and only away from the centre or out of the area. Never back in.
    """
    _SETTINGS_BY_ID[id(s)] = s
    c_cells = [e.get("cell10") or crowd_cell((e["lon"], e["lat"]), s) for e in edges]
    r_cells = [e.get("cell11") or rating_cell((e["lon"], e["lat"]), s) for e in edges]
    levels = crowd_levels(conn, list(set(c_cells)))
    touched = touched_levels(conn, [e["id"] for e in edges if e["id"] < 10_000_000])
    ratings = ratings_for(conn, list(set(r_cells)), "night" if night else "day", s)
    when = now_local()
    default_open = open_by_default(when, s["shops"]["default_open_hour"], s["shops"]["default_close_hour"])
    for e, cc, rc in zip(edges, c_cells, r_cells):
        level = levels.get(cc, {}).get("level", UNKNOWN)
        worst = touched.get(e["id"])
        if worst and WORST_FIRST.index(worst) < WORST_FIRST.index(level):
            level = worst                  # the more dangerous signal wins
        e["cell"], e["level"] = cc, level
        if (e["broken"] or 0) >= s["lighting"]["broken_light_reports"]:
            lighting = "unlit"
        elif e["lit"] == "yes" or e["lamp_30m"]:
            lighting = "lit"
        elif e["lit"] == "no":
            lighting = "unlit"
        else:
            lighting = None
        r = ratings.get(rc)
        key = (level if level in ("empty", "normal", "busy") else None, bool(e["shop_300m"]),
               (e["shops_100m"] or 0) if default_open else 0, lighting,
               r["raters"] if r else 0, round(r["avg"], 1) if r else None, e["danger"] or 0,
               None if e["help_m"] is None else (0 if e["help_m"] <= 300 else 500 if e["help_m"] <= 800 else 5000),
               road_class_for(e["highway"], "walk", s))
        safety = _edge_safety(key, night, s)
        e["safety"] = safety
        if level == BLOCKED:
            if inside_centre is not None:
                centre_distances(e, inside_centre)
            if inside_centre is None or not area_cells:
                e["cost"] = e["reverse_cost"] = -1.0
            else:
                c = edge_cost(e["length_m"], crowd_risk(BLOCKED, s), safety, night, s)
                src_in = crowd_cell((e["sx"], e["sy"]), s) in area_cells
                dst_in = crowd_cell((e["tx"], e["ty"]), s) in area_cells
                ds, dt, dm = e["d_source"] or 0, e["d_target"] or 0, e.get("d_min") or 0
                # "Away" also means no point of the segment comes closer to the centre than where it starts
                # (a straight segment can pass right through the centre with both ends far from it).
                forward = src_in and dm >= ds - 10 and (not dst_in or dt > ds)
                backward = dst_in and dm >= dt - 10 and (not src_in or ds > dt)
                e["cost"] = c if forward else -1.0
                e["reverse_cost"] = c if backward else -1.0
        else:
            c = edge_cost(e["length_m"], crowd_risk(level, s), safety, night, s)
            e["cost"] = e["reverse_cost"] = c
    return edges


def _nearest_nodes(conn, p: LonLat, k: int = 4, within: float = 60) -> list[int]:
    rows = conn.execute(f"""SELECT id FROM osm.walk_nodes WHERE ST_DWithin(geom, {_pt(p)}, {float(within)})
                            ORDER BY geom <-> {_pt(p)} LIMIT {int(k)}""").fetchall()
    return [r["id"] for r in rows] or [n for n in [_nearest_node(conn, p)] if n is not None]


def shortest_paths(conn, edges: list[dict], start, targets: list[int]) -> dict[int, list[tuple[int, int]]]:
    """pgRouting many-to-many. start: one node or a list of candidate start nodes (the cheapest is used).
    Returns {target_node: [(node, edge), ...]} for reachable targets."""
    starts = list(start) if isinstance(start, (list, tuple)) else [start]
    if not targets or not starts:
        return {}
    buf = io.StringIO()
    for e in edges:
        buf.write(f"{e['id']}\t{e['source']}\t{e['target']}\t{e['cost']}\t{e['reverse_cost']}\n")
    buf.seek(0)
    out: dict[int, list[tuple[int, int]]] = {}
    with conn.transaction():
        conn.execute("CREATE TEMP TABLE IF NOT EXISTS e2_edges (id bigint, source bigint, target bigint, "
                     "cost float8, reverse_cost float8) ON COMMIT DELETE ROWS")
        with conn.cursor().copy("COPY e2_edges (id, source, target, cost, reverse_cost) FROM STDIN") as cp:
            cp.write(buf.read())
        rows = conn.execute("""SELECT start_vid, end_vid, path_seq, node, edge, agg_cost FROM pgr_dijkstra(
                                 'SELECT id, source, target, cost, reverse_cost FROM e2_edges',
                                 %s::bigint[], %s::bigint[], true) ORDER BY start_vid, end_vid, path_seq""",
                            (starts, list(set(targets)))).fetchall()
    paths: dict[tuple[int, int], list] = {}
    cost: dict[tuple[int, int], float] = {}
    for r in rows:
        k = (r["start_vid"], r["end_vid"])
        paths.setdefault(k, []).append((r["node"], r["edge"]))
        cost[k] = r["agg_cost"]
    for (s0, t0), path in paths.items():
        best = min((k for k in paths if k[1] == t0), key=lambda k: cost[k])
        if (s0, t0) == best:
            out[t0] = path
    for t in targets:
        if t in starts:
            out[t] = [(t, -1)]
    return out


def path_summary(path: list[tuple[int, int]], by_id: dict[int, dict], inside: bool, s: dict = SETTINGS) -> dict:
    used = [by_id[e] for _, e in path if e != -1 and e in by_id]
    length = sum(e["length_m"] for e in used)
    if not used:
        return {"length_m": 0.0, "score": 100.0, "levels": [], "enters_blocked": False, "edges": []}
    comforts = [comfort(e["level"], s) for e in used]
    avg = sum(c * e["length_m"] for c, e in zip(comforts, used)) / max(1e-9, length)
    enters_blocked = any(e["level"] == BLOCKED for e in used) and not inside
    return {"length_m": length, "score": path_score_from(avg, min(comforts), s),
            "levels": [e["level"] for e in used], "enters_blocked": enters_blocked,
            "edges": [e["id"] for e in used]}


def path_coords(conn, path: list[tuple[int, int]]) -> list[LonLat]:
    """Ordered (lon, lat) coordinates of a pgRouting path."""
    steps = [(n, e) for n, e in path if e != -1]
    if not steps:
        return []
    rows = conn.execute("""SELECT id, source, ST_AsText(ST_Transform(geom, 4326)) AS wkt
                           FROM osm.walk_edges WHERE id = ANY (%s)""", ([e for _, e in steps],)).fetchall()
    geo = {r["id"]: r for r in rows}
    coords: list[LonLat] = []
    for node, edge in steps:
        g = geo[edge]
        pts = [tuple(map(float, xy.split())) for xy in g["wkt"][len("LINESTRING("):-1].split(",")]
        if g["source"] != node:
            pts.reverse()
        coords.extend(pts if not coords else pts[1:])
    return coords


def _summary_words(score: float) -> str:
    if score >= 75:
        return "mostly clear"
    if score >= 55:
        return "some crowding"
    return "crowded in places"


# ------------------------------------------------------------------
# CASE C: the user is inside or beside a crowd
# ------------------------------------------------------------------

def relief_candidates(conn, p: LonLat, s: dict = SETTINGS, osm: bool = True) -> list[dict]:
    r = s["crowd_route"]["relief_search_m"]
    rows = conn.execute(f"""
        WITH u AS (SELECT {_pt(p)} AS g), cand AS (
        SELECT 'admin:' || rp.id AS key, rp.name, 'relief place' AS kind, rp.area_m2, rp.exits, rp.closed, rp.reviewed,
               ST_X(ST_Transform(rp.geom, 4326)) AS lon, ST_Y(ST_Transform(rp.geom, 4326)) AS lat,
               (SELECT ST_Distance(h.geom, rp.geom) FROM osm.osm_places h WHERE h.kind IN ('police', 'hospital')
                ORDER BY h.geom <-> rp.geom LIMIT 1) AS help_m,
               ST_X(ST_Transform(rp.geom, 4326)) AS ax, ST_Y(ST_Transform(rp.geom, 4326)) AS ay,
               rp.geom AS anchor, 0 AS rank
        FROM relief_places rp, u WHERE ST_DWithin(rp.geom, u.g, %(r)s)
        UNION ALL
        SELECT 'osm:' || p.id, coalesce(p.name, initcap(replace(p.kind, '_', ' '))), p.kind, p.area_m2,
               coalesce(p.entrances, 0), false, false,
               ST_X(ST_Transform(p.geom, 4326)), ST_Y(ST_Transform(p.geom, 4326)),
               (SELECT ST_Distance(h.geom, p.geom) FROM osm.osm_places h WHERE h.kind IN ('police', 'hospital')
                ORDER BY h.geom <-> p.geom LIMIT 1),
               ST_X(ST_Transform(ST_ClosestPoint(p.poly, u.g), 4326)), ST_Y(ST_Transform(ST_ClosestPoint(p.poly, u.g), 4326)),
               ST_ClosestPoint(p.poly, u.g), 1
        FROM osm.osm_places p, u
        WHERE %(osm)s AND 'RELIEF_SPACE' = ANY (p.types) AND p.area_m2 >= 300 AND ST_DWithin(p.geom, u.g, %(r)s))
        SELECT c.*, n.id AS node FROM (
            SELECT cand.*, row_number() OVER (ORDER BY rank, ST_Distance(anchor, (SELECT g FROM u))) AS rn FROM cand
        ) c
        LEFT JOIN LATERAL (SELECT w.id FROM osm.walk_nodes w ORDER BY w.geom <-> c.anchor LIMIT 1) n ON true
        WHERE c.rn <= %(max)s
        """, {"r": r, "osm": osm, "max": 20}).fetchall()
    return rows


def assigned_counts(conn, crowd_key: str) -> dict[str, int]:
    rows = conn.execute("""SELECT place_key, count(*) AS n FROM escape_assignments
                           WHERE crowd_key = %s AND created_at > now() - interval '60 minutes'
                           GROUP BY place_key""", (crowd_key,)).fetchall()
    return {r["place_key"]: r["n"] for r in rows}


_NETWORK_CACHE: dict = {}


def crowd_version(conn) -> tuple:
    """Changes whenever crowd levels or danger/light reports change; priced networks are reused until then."""
    r = conn.execute("""SELECT (SELECT max(updated_at) FROM crowd_state) AS a, (SELECT count(*) FROM crowd_state) AS b,
                               (SELECT max(id) FROM danger_reports) AS c, (SELECT max(id) FROM light_reports) AS d,
                               (SELECT count(*) FROM danger_reports WHERE removed) AS e""").fetchone()
    return (r["a"], r["b"], r["c"], r["d"], r["e"])


def priced_network(conn, p: LonLat, radius: float, centre: LonLat | None, night: bool, s: dict,
                   cache: dict | None, area_cells: set | None = None) -> list[dict]:
    cache = _NETWORK_CACHE if cache is None else cache
    key = (round(p[0], 2), round(p[1], 2), round(radius), centre and (round(centre[0], 5), round(centre[1], 5)),
           night, crowd_version(conn))
    hit = cache.get(key)
    if hit and time.time() - hit[0] < 120:
        return hit[1]
    if len(cache) > 200:
        for k in sorted(cache, key=lambda k: cache[k][0])[:100]:
            cache.pop(k, None)
    # Area: a circle around the user big enough for every relief place (1.5 km) plus a margin
    # for paths that bend around a crowd. Centred on a ~1 km grid point so nearby people share it.
    gx, gy = round(p[0], 2), round(p[1], 2)
    raw_key = ("raw", gx, gy, round(radius))
    raw = cache.get(raw_key)
    if not raw or time.time() - raw[0] > 3600:
        edges_raw = load_edges(conn, f"NEAR:{gx},{gy},{float(radius) + 800.0}", centre, s)
        if not edges_raw:
            raise NoNetwork("No walking paths loaded near this point")
        raw = (time.time(), edges_raw)
        cache[raw_key] = raw
    edges = [dict(x) for x in raw[1]]
    _add_report_counts(conn, edges, s)
    price_edges(conn, edges, night, centre, s, area_cells)
    cache[key] = (time.time(), edges)
    return edges


def prewarm(conn, p: LonLat, s: dict = SETTINGS) -> int:
    """Load the walking network around a crowd before anyone asks (run by the background job)."""
    radius = s["crowd_route"]["relief_search_m"]
    loaded = 0
    for dx in (-0.004, 0.0, 0.004):
        for dy in (-0.004, 0.0, 0.004):
            gx, gy = round(p[0] + dx, 2), round(p[1] + dy, 2)
            key = ("raw", gx, gy, round(radius))
            hit = _NETWORK_CACHE.get(key)
            if hit and time.time() - hit[0] < 3000:
                continue
            edges = load_edges(conn, f"NEAR:{gx},{gy},{float(radius) + 800.0}", None, s)
            _NETWORK_CACHE[key] = (time.time(), edges)
            loaded += 1
    # Price it for people outside and inside the crowd, so a request only runs the path search.
    area = blocked_area(conn, p, s)
    night = night_now()
    priced_network(conn, p, radius, None, night, s, None)
    if area:
        priced_network(conn, p, radius, area["centre"], night, s, None, area["cells"])
    return loaded


def escape(conn, who: str | None, p: LonLat, current: dict | None = None, night: bool | None = None,
           s: dict = SETTINGS, osm_relief: bool = True, edges_cache: dict | None = None) -> dict:
    """osm_relief=False uses only admin-approved relief places."""
    t0 = time.perf_counter()
    night = night_now() if night is None else night
    area = blocked_area(conn, p, s)
    centre = area["centre"] if area else None
    my_cell = crowd_cell(p, s)
    my_level = crowd_levels(conn, [my_cell]).get(my_cell, {}).get("level", UNKNOWN)
    start = _nearest_node(conn, p)
    start_cell = None
    if start is not None:
        row = conn.execute("SELECT ST_X(ST_Transform(geom, 4326)) AS lon, ST_Y(ST_Transform(geom, 4326)) AS lat "
                           "FROM osm.walk_nodes WHERE id = %s", (start,)).fetchone()
        start_cell = crowd_cell((row["lon"], row["lat"]), s)
    # Inside: the person, or the path network where they stand, is in the Blocked area.
    inside = my_level == BLOCKED or (area is not None and (my_cell in area["cells"] or start_cell in area["cells"]))
    # Is any crowding actually reported around here? (One indexed lookup.) Without it the plan must not say
    # "crowd ahead": it only offers the nearest open space in case it feels crowded.
    from .crowd import cells_around
    crowd_reported = (inside or area is not None or my_level in (BUSY, BLOCKED) or bool(conn.execute(
        "SELECT 1 FROM crowd_state WHERE cell = ANY (%s) AND level IN ('busy', 'blocked') LIMIT 1",
        (cells_around(p, s),)).fetchone()))
    crowd_key = h3.latlng_to_cell(centre[1], centre[0], s["crowd_cells"]["h3_resolution"]) if centre else my_cell

    edges = priced_network(conn, p, s["crowd_route"]["relief_search_m"], centre if inside else None, night, s, edges_cache,
                           area["cells"] if (inside and area) else None)
    by_id = {e["id"]: e for e in edges}

    places = relief_candidates(conn, p, s, osm=osm_relief)
    place_cells = {pl["key"]: crowd_cell((pl["lon"], pl["lat"]), s) for pl in places}
    place_levels = crowd_levels(conn, list(place_cells.values()))
    target_of = {pl["key"]: pl["node"] for pl in places}
    paths = shortest_paths(conn, edges, _nearest_nodes(conn, p), [t for t in target_of.values() if t])
    assigned = assigned_counts(conn, crowd_key)

    options, rejected = [], []
    for pl in places:
        level = place_levels.get(place_cells[pl["key"]], {}).get("level", UNKNOWN)
        path = paths.get(target_of[pl["key"]])
        summary = path_summary(path, by_id, inside, s) if path else None
        reachable = summary is not None and not summary["enters_blocked"]
        cap_users = place_capacity_users(pl["area_m2"] or 0, s)
        room_people = (pl["area_m2"] or 0) * s["split"]["people_per_m2"]
        fill = (assigned.get(pl["key"], 0) * s["split"]["people_per_app_user"]) / room_people if room_people else 1.0
        why = relief_rejected(level, pl["closed"], fill, reachable, s)
        if why:
            rejected.append({"key": pl["key"], "name": pl["name"], "reason": why})
            continue
        rscore = relief_score(ReliefInputs(crowd=level, area_m2=pl["area_m2"] or 0, exits=pl["exits"] or 0,
                                           help_m=pl["help_m"], walk_m=summary["length_m"]), s)
        options.append({"key": pl["key"], "name": pl["name"], "kind": pl["kind"], "lon": pl["lon"], "lat": pl["lat"],
                        "reviewed": pl["reviewed"], "level": level, "relief_score": rscore,
                        "path_score": summary["score"], "choice": choice_score(rscore, summary["score"], s),
                        "walk_m": round(summary["length_m"]), "capacity_users": cap_users,
                        "_path": path})
    options.sort(key=lambda o: (-o["choice"], o["walk_m"]))
    ranked = options[:5]

    plan = None
    if ranked:
        caps = {o["key"]: o["capacity_users"] for o in ranked}
        keep = None
        if current and current.get("place_key"):
            cur = next((o for o in options if o["key"] == current["place_key"]), None)
            status = BUSY if cur is None else cur["level"]
            if cur is not None and not should_switch(cur["choice"], status, ranked[0]["choice"], s):
                keep = cur
        if keep is None:
            key = pick_place([o["key"] for o in ranked], assigned, caps, s)
            keep = next((o for o in ranked if o["key"] == key), None)
        if keep is not None and who:
            conn.execute("""INSERT INTO escape_assignments (crowd_key, place_key, who) VALUES (%s, %s, %s)
                            ON CONFLICT (crowd_key, who) DO UPDATE SET place_key = EXCLUDED.place_key,
                            created_at = now()""", (crowd_key, keep["key"], who))
        plan = keep

    result = {"crowd_level_here": my_level, "inside_blocked": inside, "crowd_reported": crowd_reported,
              "crowd_key": crowd_key, "night": night,
              "blocked_centre": centre, "options": len(ranked),
              "follow_staff": "Follow police and staff first.", "emergency_number": "112",
              "recheck_seconds": s["crowd_route"]["recheck_seconds"], "rejected": rejected}
    if plan:
        coords = path_coords(conn, plan["_path"])
        mins = max(1, round(plan["walk_m"] / 75))
        result.update({
            "place": {k: v for k, v in plan.items() if not k.startswith("_")},
            "path": coords,
            "message": _plan_message(plan, mins, crowd_reported),
            "not_checked": not plan["reviewed"],
            "alternatives": [{k: v for k, v in o.items() if not k.startswith("_")} for o in ranked if o is not plan][:3],
        })
    else:
        result.update({"place": None, "path": [],
                       "message": "No less crowded place could be found nearby. Move to the edge of the crowd "
                                  "if you can, follow police and staff, and call 112 if you need help.",
                       "edge_of_crowd": nearest_clear_point(conn, p, s)})
    result["elapsed_ms"] = round((time.perf_counter() - t0) * 1000)
    return result


ALREADY_THERE_M = 40


def _plan_message(plan: dict, mins: int, crowd_reported: bool) -> str:
    path = _summary_words(plan["path_score"])
    if crowd_reported:
        return f"Crowd ahead. Less crowded place: {plan['name']}, {mins} min walk. Path: {path}. Follow police and staff first."
    if plan["walk_m"] <= ALREADY_THERE_M:
        return (f"No crowding has been reported near you, and you are already at an open space ({plan['name']}). "
                "If it starts to feel crowded, move towards its edges and follow police and staff.")
    return (f"No crowding has been reported near you. If it feels crowded, the nearest open space is {plan['name']}, "
            f"{mins} min walk. Path: {path}. Follow police and staff first.")


def nearest_clear_point(conn, p: LonLat, s: dict = SETTINGS) -> LonLat | None:
    res = s["crowd_cells"]["h3_resolution"]
    home = h3.latlng_to_cell(p[1], p[0], res)
    for k in range(1, 8):
        ring = list(h3.grid_ring(home, k))
        levels = crowd_levels(conn, ring)
        clear = [c for c in ring if levels.get(c, {}).get("level") not in (BUSY, BLOCKED)]
        if clear:
            best = min(clear, key=lambda c: haversine(p, cell_center(c)))
            return cell_center(best)
    return None


# ------------------------------------------------------------------
# CASE B: walking path around a crowd
# ------------------------------------------------------------------

def walk_around(conn, origin: LonLat, destination: LonLat, night: bool | None = None, s: dict = SETTINGS) -> dict:
    t0 = time.perf_counter()
    night = night_now() if night is None else night
    area = blocked_area(conn, origin, s)
    centre = area["centre"] if area else None
    my_cell = crowd_cell(origin, s)
    inside = area is not None and my_cell in area["cells"]
    line = (f"ST_Buffer(ST_MakeLine({_pt(origin)}, {_pt(destination)}), "
            f"{float(max(800, 0.4 * haversine(origin, destination)))})")
    edges = load_edges(conn, line, centre if inside else None, s)
    if not edges:
        raise NoNetwork("No walking paths loaded here")
    price_edges(conn, edges, night, centre if inside else None, s, area["cells"] if (inside and area) else None)
    by_id = {e["id"]: e for e in edges}
    start, goal = _nearest_node(conn, origin), _nearest_node(conn, destination)
    path = shortest_paths(conn, edges, start, [goal]).get(goal)
    if not path:
        return {"path": None, "message": "No path found that avoids the blocked area. Wait, or choose another place.",
                "elapsed_ms": round((time.perf_counter() - t0) * 1000)}
    summary = path_summary(path, by_id, inside, s)
    return {"path": path_coords(conn, path), "walk_m": round(summary["length_m"]), "path_score": summary["score"],
            "summary": _summary_words(summary["score"]), "follow_staff": "Follow police and staff first.",
            "elapsed_ms": round((time.perf_counter() - t0) * 1000)}


# ------------------------------------------------------------------
# CASE A: the destination is crowded
# ------------------------------------------------------------------

def alternatives(conn, user: LonLat, destination: LonLat, kind: str | None, night: bool | None = None,
                 s: dict = SETTINGS) -> dict:
    t0 = time.perf_counter()
    night = night_now() if night is None else night
    dcell = crowd_cell(destination, s)
    level = crowd_levels(conn, [dcell]).get(dcell, {}).get("level", UNKNOWN)
    if level not in (BUSY, BLOCKED):
        return {"destination_level": level, "alternatives": [], "message": None}
    if not kind:
        row = conn.execute(f"SELECT kind FROM osm.osm_places ORDER BY geom <-> {_pt(destination)} LIMIT 1").fetchone()
        kind = row["kind"] if row else None
    rad = s["crowd_route"]["alternative_search_m"]
    rows = conn.execute(f"""SELECT 'osm:' || id AS key, coalesce(name, initcap(replace(kind, '_', ' '))) AS name, kind,
                                   ST_X(ST_Transform(geom, 4326)) AS lon, ST_Y(ST_Transform(geom, 4326)) AS lat
                            FROM osm.osm_places WHERE kind = %s AND ST_DWithin(geom, {_pt(destination)}, %s)
                              AND NOT ST_DWithin(geom, {_pt(destination)}, 60)
                            ORDER BY geom <-> {_pt(destination)} LIMIT 40""", (kind, rad)).fetchall() if kind else []
    cells = {r["key"]: crowd_cell((r["lon"], r["lat"]), s) for r in rows}
    levels = crowd_levels(conn, list(cells.values()))
    cands = [dict(r, level=levels.get(cells[r["key"]], {}).get("level", UNKNOWN)) for r in rows]
    cands = [c for c in cands if c["level"] not in (BUSY, BLOCKED)]
    out = []
    if cands:
        span = max(haversine(user, (c["lon"], c["lat"])) for c in cands)
        if span <= rad * 1.5:
            area = f"ST_Buffer(ST_Collect(ARRAY[{_pt(user)}, " + ", ".join(_pt((c['lon'], c['lat'])) for c in cands) + "]), 600)"
            edges = load_edges(conn, f"ST_ConvexHull({area})", None, s)
            price_edges(conn, edges, night, None, s)
            by_id = {e["id"]: e for e in edges}
            start = _nearest_node(conn, user)
            targets = {c["key"]: _nearest_node(conn, (c["lon"], c["lat"])) for c in cands}
            paths = shortest_paths(conn, edges, start, list(targets.values()))
            for c in cands:
                path = paths.get(targets[c["key"]])
                if not path:
                    continue
                summ = path_summary(path, by_id, False, s)
                if summ["enters_blocked"]:
                    continue
                out.append({**c, "path_score": summ["score"], "walk_m": round(summ["length_m"]),
                            "choice": choice_score(comfort(c["level"], s), summ["score"], s)})
        else:
            for c in cands:
                d = haversine(user, (c["lon"], c["lat"]))
                out.append({**c, "path_score": None, "walk_m": None, "distance_m": round(d),
                            "choice": choice_score(comfort(c["level"], s), comfort(UNKNOWN, s), s)})
    out.sort(key=lambda o: (-o["choice"], o.get("walk_m") or o.get("distance_m") or 0))
    msg = ("This place is reported as blocked: people cannot move there. Here are less crowded places of the same kind."
           if level == BLOCKED else "This place is reported as busy. You can still go, or try a less crowded place.")
    return {"destination_level": level, "kind": kind, "alternatives": out[:3], "message": msg,
            "can_continue": level != BLOCKED, "elapsed_ms": round((time.perf_counter() - t0) * 1000)}
