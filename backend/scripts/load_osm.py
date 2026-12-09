"""Load the launch city's OSM data into PostGIS (Phase 1.2 to 1.4).

Loads into schema osm_new, checks it, then swaps it in place of osm in one
transaction. If anything fails, or a refresh brings 20% fewer places or
paths than the data in use, the old data stays live and the owner is told.

Usage:
    python load_osm.py data/osm/bengaluru.osm.pbf [--database-url URL] [--force]
"""
import argparse
import io
import math
import sys
import time
from pathlib import Path

import osmium
import psycopg

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.scoring.places import RELIEF_SPACE, classify  # noqa: E402
from app.settings import DATABASE_URL, SETTINGS  # noqa: E402

SRID = SETTINGS["city"]["metric_srid"]
NOT_WALKABLE = {"motorway", "motorway_link", "construction", "proposed", "raceway", "bus_guideway",
                "abandoned", "platform", "elevator", "busway", "via_ferrata", "escape"}
NO_FOOT = {"no", "private", "use_sidepath", "discouraged"}
MAX_DROP = 0.20
WAY_ID_OFFSET = 10**12


def walkable(tags) -> bool:
    hw = tags.get("highway")
    if not hw or hw in NOT_WALKABLE:
        return False
    if tags.get("foot") in NO_FOOT or tags.get("access") in ("no", "private") and tags.get("foot") not in ("yes", "designated"):
        return False
    if tags.get("area") == "yes":
        return False
    return True


def haversine(lon1, lat1, lon2, lat2) -> float:
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def esc(v) -> str:
    """COPY text-format escaping."""
    if v is None:
        return r"\N"
    return str(v).replace("\\", "\\\\").replace("\t", " ").replace("\n", " ").replace("\r", " ")


class Collector:
    def __init__(self):
        self.places = io.StringIO()
        self.lights = io.StringIO()
        self.n_places = 0
        self.n_lights = 0

    def place(self, pid, otype, tags, wkt_point, wkt_poly):
        kind, types = classify(tags)
        if not kind:
            return
        oh = tags.get("opening_hours")
        is24 = oh is not None and oh.strip() in ("24/7", "Mo-Su 00:00-24:00", "00:00-24:00")
        if kind == "hospital" and (tags.get("emergency") == "yes" or is24):
            is24 = True
        types_lit = "{" + ",".join(types) + "}"
        self.places.write("\t".join(esc(x) for x in (pid, otype, tags.get("name"), kind, types_lit, oh,
                                                      "t" if is24 else "f", wkt_point, wkt_poly)) + "\n")
        self.n_places += 1

    def light(self, kind, wkt):
        self.lights.write(f"{kind}\t{wkt}\n")
        self.n_lights += 1


def read_osm(path: str):
    col = Collector()
    node_uses: dict[int, int] = {}

    # Pass 1: places from nodes, lamps, and how many walkable ways use each node.
    for o in osmium.FileProcessor(path, osmium.osm.NODE | osmium.osm.WAY):
        if o.is_node():
            tags = o.tags
            if len(tags) == 0 or not o.location.valid():
                continue
            pt = f"POINT({o.location.lon} {o.location.lat})"
            if tags.get("highway") == "street_lamp":
                col.light("lamp", pt)
            col.place(o.id, "n", tags, pt, None)
        elif o.is_way() and walkable(o.tags):
            refs = [n.ref for n in o.nodes]
            for i, ref in enumerate(refs):
                # endpoints always count as junctions
                node_uses[ref] = node_uses.get(ref, 0) + (2 if i in (0, len(refs) - 1) else 1)

    edges = io.StringIO()
    node_xy: dict[int, tuple[float, float]] = {}
    n_edges = 0
    # Pass 2: split walkable ways at junctions; places and lights from ways.
    for w in osmium.FileProcessor(path, osmium.osm.NODE | osmium.osm.WAY).with_locations():
        if not w.is_way():
            continue
        tags = w.tags
        pts = [(n.ref, n.location.lon, n.location.lat) for n in w.nodes if n.location.valid()]
        if len(pts) < 2:
            continue
        closed = w.is_closed() and len(pts) >= 4
        kind, _ = classify(tags)
        if kind:
            if closed:
                ring = ", ".join(f"{x} {y}" for _, x, y in pts)
                cx = sum(x for _, x, _ in pts[:-1]) / (len(pts) - 1)
                cy = sum(y for _, _, y in pts[:-1]) / (len(pts) - 1)
                col.place(WAY_ID_OFFSET + w.id, "w", tags, f"POINT({cx} {cy})", f"POLYGON(({ring}))")
            else:
                _, x, y = pts[len(pts) // 2]
                col.place(WAY_ID_OFFSET + w.id, "w", tags, f"POINT({x} {y})", None)
        hw = tags.get("highway")
        if hw and tags.get("lit") in ("yes", "no", "24/7", "automatic"):
            line = ", ".join(f"{x} {y}" for _, x, y in pts)
            col.light("lit_road" if tags.get("lit") != "no" else "unlit_road", f"LINESTRING({line})")
        if not walkable(tags):
            continue
        lit = tags.get("lit")
        lit = "yes" if lit in ("yes", "24/7", "automatic") else "no" if lit == "no" else None
        name = tags.get("name")
        seg = [pts[0]]
        for p in pts[1:]:
            seg.append(p)
            if node_uses.get(p[0], 0) >= 2 or p is pts[-1]:
                if len(seg) >= 2 and seg[0][0] != seg[-1][0]:
                    length = sum(haversine(a[1], a[2], b[1], b[2]) for a, b in zip(seg, seg[1:]))
                    line = ", ".join(f"{x} {y}" for _, x, y in seg)
                    edges.write("\t".join(esc(v) for v in (seg[0][0], seg[-1][0], w.id, hw, lit, name,
                                                            round(length, 2), f"LINESTRING({line})")) + "\n")
                    node_xy[seg[0][0]] = (seg[0][1], seg[0][2])
                    node_xy[seg[-1][0]] = (seg[-1][1], seg[-1][2])
                    n_edges += 1
                seg = [p]
    nodes = io.StringIO()
    for nid, (x, y) in node_xy.items():
        nodes.write(f"{nid}\tPOINT({x} {y})\n")
    return col, edges, nodes, n_edges, len(node_xy)


def copy_into(conn, table: str, columns: str, buf: io.StringIO):
    buf.seek(0)
    with conn.cursor().copy(f"COPY {table} ({columns}) FROM STDIN") as cp:
        while chunk := buf.read(1 << 20):
            cp.write(chunk)


def load(path: str, url: str, force: bool = False) -> None:
    t0 = time.time()
    col, edges, nodes, n_edges, n_nodes = read_osm(path)
    print(f"read: {col.n_places:,} places, {col.n_lights:,} lights, {n_edges:,} path segments, "
          f"{n_nodes:,} junctions ({time.time() - t0:.0f}s)")

    ddl = (ROOT / "sql" / "osm_tables.sql").read_text(encoding="utf-8").replace("{schema}", "osm_new")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS osm_new CASCADE")
        conn.execute(ddl)
        conn.execute("""CREATE TEMP TABLE t_places (id bigint, osm_type char(1), name text, kind text, types text[],
                        opening_hours text, is_24h boolean, pt text, poly text);
                        CREATE TEMP TABLE t_lights (kind text, wkt text);
                        CREATE TEMP TABLE t_edges (source bigint, target bigint, osm_way_id bigint, highway text,
                        lit text, name text, length_m real, wkt text);
                        CREATE TEMP TABLE t_nodes (id bigint, wkt text);""")
        copy_into(conn, "t_places", "id, osm_type, name, kind, types, opening_hours, is_24h, pt, poly", col.places)
        copy_into(conn, "t_lights", "kind, wkt", col.lights)
        copy_into(conn, "t_edges", "source, target, osm_way_id, highway, lit, name, length_m, wkt", edges)
        copy_into(conn, "t_nodes", "id, wkt", nodes)
        print(f"copied ({time.time() - t0:.0f}s)")

        # Polygons: repair, keep the largest polygon part (MakeValid can return a collection).
        conn.execute(f"""
            INSERT INTO osm_new.osm_places (id, osm_type, name, kind, types, opening_hours, is_24h, geom, poly)
            SELECT DISTINCT ON (id) id, osm_type, name, kind, types, opening_hours, is_24h,
                   ST_Transform(ST_GeomFromText(pt, 4326), {SRID}),
                   CASE WHEN poly IS NULL THEN NULL ELSE (
                     SELECT d.g FROM (
                       SELECT (ST_Dump(ST_Transform(ST_MakeValid(ST_GeomFromText(poly, 4326)), {SRID}))).geom AS g
                     ) d
                     WHERE GeometryType(d.g) = 'POLYGON'
                     ORDER BY ST_Area(d.g) DESC LIMIT 1)
                   END
            FROM t_places
            ON CONFLICT DO NOTHING""")
        conn.execute("UPDATE osm_new.osm_places SET area_m2 = ST_Area(poly) WHERE poly IS NOT NULL")
        conn.execute(f"INSERT INTO osm_new.osm_lights (kind, geom) SELECT kind, ST_Transform(ST_GeomFromText(wkt, 4326), {SRID}) FROM t_lights")
        conn.execute(f"INSERT INTO osm_new.walk_nodes (id, geom) SELECT DISTINCT ON (id) id, ST_Transform(ST_GeomFromText(wkt, 4326), {SRID}) FROM t_nodes")
        conn.execute(f"""INSERT INTO osm_new.walk_edges (source, target, osm_way_id, highway, lit, name, length_m, geom)
                         SELECT source, target, osm_way_id, highway, lit, name, length_m,
                                ST_Transform(ST_GeomFromText(wkt, 4326), {SRID}) FROM t_edges""")
        conn.execute("ANALYZE osm_new.osm_places; ANALYZE osm_new.walk_edges; ANALYZE osm_new.osm_lights; ANALYZE osm_new.walk_nodes;")
        print(f"inserted ({time.time() - t0:.0f}s)")

        # Raw nearby facts per path segment (not scores).
        conn.execute("""
            UPDATE osm_new.walk_edges e SET
              shops_100m = (SELECT count(*) FROM osm_new.osm_places p
                            WHERE 'ACTIVE_PLACE' = ANY(p.types)
                              AND ST_DWithin(p.geom, ST_LineInterpolatePoint(e.geom, 0.5), 100)),
              shop_300m = EXISTS (SELECT 1 FROM osm_new.osm_places p
                            WHERE 'ACTIVE_PLACE' = ANY(p.types)
                              AND ST_DWithin(p.geom, ST_LineInterpolatePoint(e.geom, 0.5), 300)),
              help_m = (SELECT ST_Distance(p.geom, ST_LineInterpolatePoint(e.geom, 0.5)) FROM osm_new.osm_places p
                        WHERE p.kind IN ('police', 'hospital')
                        ORDER BY p.geom <-> ST_LineInterpolatePoint(e.geom, 0.5) LIMIT 1),
              lamp_30m = EXISTS (SELECT 1 FROM osm_new.osm_lights l WHERE l.kind = 'lamp'
                                 AND ST_DWithin(l.geom, e.geom, 30))""")
        print(f"segment facts ({time.time() - t0:.0f}s)")
        fill_geometry_facts(conn, "osm_new")
        fill_streets(conn, "osm_new")
        # Ways out of each relief space: paths crossing its boundary.
        conn.execute("""
            UPDATE osm_new.osm_places p SET entrances = LEAST(32767, (
                SELECT count(*) FROM osm_new.walk_edges e
                WHERE ST_Intersects(e.geom, ST_Boundary(p.poly))))
            WHERE p.poly IS NOT NULL AND %s = ANY(p.types)""", (RELIEF_SPACE,))
        counts = conn.execute("SELECT (SELECT count(*) FROM osm_new.osm_places) places, "
                              "(SELECT count(*) FROM osm_new.walk_edges) edges, "
                              "(SELECT count(*) FROM osm_new.osm_lights) lights").fetchone()
        places, n_e, lights = counts
        conn.execute("INSERT INTO osm_new.load_info (source_file, places, edges, lights) VALUES (%s, %s, %s, %s)",
                     (str(path), places, n_e, lights))

        old = conn.execute("""SELECT places, edges FROM osm.load_info ORDER BY loaded_at DESC LIMIT 1""").fetchone() \
            if conn.execute("SELECT to_regclass('osm.load_info')").fetchone()[0] else None
        if old and not force:
            for label, new, before in (("places", places, old[0]), ("path segments", n_e, old[1])):
                if before and new < before * (1 - MAX_DROP):
                    msg = (f"OSM refresh stopped: {label} fell from {before:,} to {new:,} "
                           f"(more than {int(MAX_DROP * 100)}%). Old data kept live.")
                    alert_owner(conn, msg)
                    sys.exit(msg)
        with conn.transaction():
            conn.execute("DROP SCHEMA IF EXISTS osm_old CASCADE")
            if conn.execute("SELECT to_regnamespace('osm')").fetchone()[0]:
                conn.execute("ALTER SCHEMA osm RENAME TO osm_old")
            conn.execute("ALTER SCHEMA osm_new RENAME TO osm")
            conn.execute("GRANT USAGE ON SCHEMA osm TO PUBLIC")
        conn.execute("DROP SCHEMA IF EXISTS osm_old CASCADE")
        print(f"live: {places:,} places, {n_e:,} path segments, {lights:,} lights ({time.time() - t0:.0f}s)")


def fill_streets(conn, schema: str) -> None:
    """Street names for search: one point per name per ~1 km grid square, on the segment nearest its centre."""
    conn.execute(f"TRUNCATE {schema}.osm_streets")
    conn.execute(f"""
        INSERT INTO {schema}.osm_streets (name, lon, lat, geom)
        SELECT DISTINCT ON (lower(name), gx, gy) name, mid_lon, mid_lat,
               ST_Transform(ST_SetSRID(ST_MakePoint(mid_lon, mid_lat), 4326), {SRID})
        FROM (SELECT name, mid_lon, mid_lat, floor(ST_X(ST_Centroid(geom)) / 1000) AS gx,
                     floor(ST_Y(ST_Centroid(geom)) / 1000) AS gy, length_m
              FROM {schema}.walk_edges WHERE name IS NOT NULL AND mid_lon IS NOT NULL) e
        ORDER BY lower(name), gx, gy, length_m DESC""")
    conn.execute(f"ANALYZE {schema}.osm_streets")


def fill_geometry_facts(conn, schema: str) -> None:
    """Midpoint / end points in lon-lat and the H3 cells of each segment, so routing needs no per-request geometry work."""
    from app.settings import SETTINGS as S
    r10, r11 = S["crowd_cells"]["h3_resolution"], S["crowd_cells"]["rating_h3_resolution"]
    conn.execute("SET client_min_messages = error")
    conn.execute(f"""
        UPDATE {schema}.walk_edges e SET
          mid_lon = ST_X(m), mid_lat = ST_Y(m),
          s_lon = ST_X(ST_Transform(ST_StartPoint(e.geom), 4326)), s_lat = ST_Y(ST_Transform(ST_StartPoint(e.geom), 4326)),
          t_lon = ST_X(ST_Transform(ST_EndPoint(e.geom), 4326)), t_lat = ST_Y(ST_Transform(ST_EndPoint(e.geom), 4326)),
          cell10 = h3_lat_lng_to_cell(point(ST_X(m), ST_Y(m)), {r10})::text,
          cell11 = h3_lat_lng_to_cell(point(ST_X(m), ST_Y(m)), {r11})::text
        FROM (SELECT id, ST_Transform(ST_LineInterpolatePoint(geom, 0.5), 4326) AS m FROM {schema}.walk_edges) x
        WHERE x.id = e.id""")


def alert_owner(conn, msg: str) -> None:
    print("ALERT:", msg, file=sys.stderr)
    try:
        conn.execute("""INSERT INTO notifications (user_id, kind, payload)
                        SELECT id, 'admin_alert', jsonb_build_object('message', %s::text) FROM users WHERE is_admin""", (msg,))
    except Exception:
        pass


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("pbf")
    ap.add_argument("--database-url", default=DATABASE_URL)
    ap.add_argument("--force", action="store_true", help="skip the 20%% drop check")
    a = ap.parse_args()
    load(a.pbf, a.database_url, a.force)
