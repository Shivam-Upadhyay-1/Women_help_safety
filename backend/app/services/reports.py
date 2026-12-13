"""Crowd, danger and light reports; trips and ratings (Phase 6, working doc section 11).

Every limit is enforced here on the server, not in the app.
"""
from datetime import datetime, timezone

from ..geo import crowd_cell, haversine, is_night, rating_cell
from ..settings import SETTINGS
from . import crowd as crowd_service

SRID = SETTINGS["city"]["metric_srid"]
CROWD_LEVELS = ("empty", "normal", "busy", "cant_move")


class ReportRefused(Exception):
    pass


def _pt(p) -> str:
    return f"ST_Transform(ST_SetSRID(ST_MakePoint({float(p[0])}, {float(p[1])}), 4326), {SRID})"


def account_weight(user: dict, s: dict = SETTINGS) -> float:
    r = s["reports"]
    age_h = (datetime.now(timezone.utc) - user["created_at"]).total_seconds() / 3600
    return r["new_account_weight"] if age_h < r["new_account_hours"] else 1.0


def check_distance(target, reporter, s: dict = SETTINGS) -> None:
    if reporter is None:
        raise ReportRefused("Your location is needed to send a report.")
    limit = s["reports"]["max_reporter_distance_m"]
    if haversine(tuple(target), tuple(reporter)) > limit:
        raise ReportRefused(f"You can only report places within {limit} m of where you are.")


def crowd_report(conn, user: dict, level: str, target, reporter, s: dict = SETTINGS) -> dict:
    if level not in CROWD_LEVELS:
        raise ReportRefused("Unknown crowd level.")
    check_distance(target, reporter, s)
    cell = crowd_cell(tuple(target), s)
    recent = conn.execute("""SELECT 1 FROM crowd_reports WHERE reporter_id = %s AND cell = %s
                             AND created_at > now() - make_interval(mins => %s)""",
                          (user["id"], cell, s["reports"]["same_place_minutes"])).fetchone()
    if recent:
        raise ReportRefused(f"You already reported this place in the last {s['reports']['same_place_minutes']} minutes.")
    conn.execute(f"INSERT INTO crowd_reports (cell, level, weight, reporter_id, geom) VALUES (%s, %s, %s, %s, {_pt(target)})",
                 (cell, level, account_weight(user, s), user["id"]))
    return crowd_service.on_report(conn, tuple(target), s)


def _simple_report(conn, table: str, user: dict, target, reporter, s: dict = SETTINGS) -> int:
    check_distance(target, reporter, s)
    recent = conn.execute(f"""SELECT 1 FROM {table} WHERE reporter_id = %s AND ST_DWithin(geom, {_pt(target)}, 100)
                              AND created_at > now() - make_interval(mins => %s)""",
                          (user["id"], s["reports"]["same_place_minutes"])).fetchone()
    if recent:
        raise ReportRefused(f"You already reported this place in the last {s['reports']['same_place_minutes']} minutes.")
    row = conn.execute(f"INSERT INTO {table} (reporter_id, geom) VALUES (%s, {_pt(target)}) RETURNING id",
                       (user["id"],)).fetchone()
    return row["id"]


def danger_report(conn, user: dict, target, reporter, s: dict = SETTINGS) -> dict:
    _simple_report(conn, "danger_reports", user, target, reporter, s)
    n = conn.execute(f"""SELECT count(DISTINCT reporter_id) AS n FROM danger_reports WHERE NOT removed
                         AND created_at > now() - make_interval(hours => %s) AND ST_DWithin(geom, {_pt(target)}, %s)""",
                     (s["danger"]["hours"], s["danger"]["radius_m"])).fetchone()["n"]
    return {"people_reporting": n,
            "effect": "Routes through here are removed" if n >= s["danger"]["remove_at"] else "Shown as an unverified warning"}


def light_report(conn, user: dict, target, reporter, s: dict = SETTINGS) -> dict:
    _simple_report(conn, "light_reports", user, target, reporter, s)
    return {"ok": True}


# ---------------- trips and ratings ----------------

def start_trip(conn, user: dict, mode: str, coords, destination: dict | None = None) -> int:
    wkt = "LINESTRING(" + ", ".join(f"{float(x)} {float(y)}" for x, y in coords) + ")" if coords and len(coords) >= 2 else None
    dest = destination or {}
    has_dest = dest.get("lon") is not None and dest.get("lat") is not None
    row = conn.execute(f"""INSERT INTO trips (user_id, mode, route, dest_name, destination) VALUES (%s, %s,
                           {'ST_Transform(ST_GeomFromText(%s, 4326), ' + str(SRID) + ')' if wkt else 'NULL'}, %s,
                           {'ST_Transform(ST_SetSRID(ST_MakePoint(%s, %s), 4326), ' + str(SRID) + ')' if has_dest else 'NULL'})
                           RETURNING id""",
                       [user["id"], mode] + ([wkt] if wkt else []) + [(dest.get("name") or "")[:120] or None]
                       + ([float(dest["lon"]), float(dest["lat"])] if has_dest else [])).fetchone()
    return row["id"]


def add_track(conn, user: dict, trip_id: int, points: list[dict], s: dict = SETTINGS) -> int:
    trip = conn.execute("SELECT id, cells FROM trips WHERE id = %s AND user_id = %s AND ended_at IS NULL",
                        (trip_id, user["id"])).fetchone()
    if not trip:
        raise ReportRefused("Trip not found or already ended.")
    cells = list(trip["cells"])
    for p in points:
        if p.get("accuracy", 999) <= 50:
            c = rating_cell((p["lon"], p["lat"]), s)
            if c not in cells:
                cells.append(c)
    conn.execute("UPDATE trips SET cells = %s WHERE id = %s", (cells, trip_id))
    return len(cells)


def end_trip(conn, user: dict, trip_id: int) -> None:
    conn.execute("UPDATE trips SET ended_at = now() WHERE id = %s AND user_id = %s AND ended_at IS NULL",
                 (trip_id, user["id"]))


def rate_trip(conn, user: dict, trip_id: int, score: int) -> dict:
    """'Did you feel safe?' 1-5. Only the stretches the GPS track shows were used get the rating."""
    if not 1 <= int(score) <= 5:
        raise ReportRefused("Rating must be 1 to 5.")
    trip = conn.execute("SELECT * FROM trips WHERE id = %s AND user_id = %s", (trip_id, user["id"])).fetchone()
    if not trip:
        raise ReportRefused("Trip not found.")
    if trip["rated"]:
        raise ReportRefused("You already rated this trip.")
    if not trip["cells"]:
        raise ReportRefused("No GPS track was recorded for this trip, so it cannot be rated.")
    period = "night" if is_night(trip["started_at"]) else "day"
    with conn.transaction():
        for c in trip["cells"]:
            conn.execute("""INSERT INTO ratings (cell, period, score, rater_id, trip_id) VALUES (%s, %s, %s, %s, %s)""",
                         (c, period, int(score), user["id"], trip_id))
        conn.execute("UPDATE trips SET rated = true, ended_at = coalesce(ended_at, now()) WHERE id = %s", (trip_id,))
    return {"cells_rated": len(trip["cells"]), "period": period}


# ---------------- admin review ----------------

def list_reports(conn, kind: str, hours: int = 48) -> list[dict]:
    table = {"crowd": "crowd_reports", "danger": "danger_reports", "light": "light_reports", "rating": "ratings"}[kind]
    if kind == "rating":
        rows = conn.execute(f"""SELECT id, cell, period, score, removed, created_at FROM ratings
                                WHERE created_at > now() - make_interval(hours => %s) ORDER BY created_at DESC LIMIT 500""",
                            (hours,)).fetchall()
    else:
        extra = ", level" if kind == "crowd" else ""
        rows = conn.execute(f"""SELECT id, removed, created_at{extra},
                                  ST_X(ST_Transform(geom, 4326)) AS lon, ST_Y(ST_Transform(geom, 4326)) AS lat
                                FROM {table} WHERE created_at > now() - make_interval(hours => %s)
                                ORDER BY created_at DESC LIMIT 500""", (hours,)).fetchall()
    return [{**r, "created_at": r["created_at"].isoformat()} for r in rows]   # reporter never shown


def remove_report(conn, kind: str, report_id: int) -> None:
    table = {"crowd": "crowd_reports", "danger": "danger_reports", "light": "light_reports", "rating": "ratings"}[kind]
    row = conn.execute(f"UPDATE {table} SET removed = true WHERE id = %s RETURNING "
                       + ("ST_X(ST_Transform(geom, 4326)) AS lon, ST_Y(ST_Transform(geom, 4326)) AS lat" if kind == "crowd" else "id"),
                       (report_id,)).fetchone()
    if kind == "crowd" and row:
        crowd_service.on_report(conn, (row["lon"], row["lat"]))
