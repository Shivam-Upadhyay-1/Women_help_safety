"""Crowd state per map cell (Phase 7).

A cell's level comes from strong signals (reports within 150 m in the last
20 minutes, official instructions) and weak signals (app-user density with
consent, listed events). Reports within 150 m count for every cell, so three
"can't move" reports block about a 150 m area. Expired reports mean
Unknown, never clear.
"""
from datetime import datetime, timezone

from ..geo import cell_center, cells_within, crowd_cell, now_local
from ..scoring.crowd import BLOCKED, UNKNOWN, Report, crowd_level
from ..settings import SETTINGS

SRID = SETTINGS["city"]["metric_srid"]


def _pt_sql(alias="p"):
    return f"ST_Transform(ST_SetSRID(ST_MakePoint(%({alias}x)s, %({alias}y)s), 4326), {SRID})"


def reports_near(conn, p: tuple[float, float], s: dict = SETTINGS) -> list[Report]:
    c = s["crowd"]
    rows = conn.execute(f"""
        SELECT reporter_id, level, created_at, weight FROM crowd_reports
        WHERE NOT removed AND created_at > now() - make_interval(mins => %(mins)s)
          AND ST_DWithin(geom, {_pt_sql()}, %(r)s)""",
        {"px": p[0], "py": p[1], "mins": c["report_minutes"], "r": c["block_radius_m"]}).fetchall()
    return [Report(r["reporter_id"] or -i, r["level"], r["created_at"], r["weight"]) for i, r in enumerate(rows, 1)]


def weak_signals(conn, cell: str, p: tuple[float, float], s: dict = SETTINGS) -> tuple[int, list[str]]:
    w = s["crowd_weak"]
    notes = []
    users = conn.execute("""SELECT count(*) AS n FROM presence WHERE cell = %s
                            AND seen_at > now() - make_interval(mins => %s)""", (cell, w["presence_minutes"])).fetchone()["n"]
    if users >= w["min_app_users"]:
        wh = now_local().weekday() * 24 + now_local().hour
        usual = conn.execute("SELECT mean FROM presence_usual WHERE cell = %s AND week_hour = %s", (cell, wh)).fetchone()
        if usual and usual["mean"] > 0 and users >= w["times_usual"] * usual["mean"]:
            notes.append("Many more app users here than usual")
    event = conn.execute(f"""SELECT name FROM events WHERE now() BETWEEN starts_at AND ends_at
                             AND ST_DWithin(geom, {_pt_sql()}, %(r)s) LIMIT 1""",
                         {"px": p[0], "py": p[1], "r": w["event_radius_m"]}).fetchone()
    if event:
        notes.append(f"Event nearby: {event['name']}")
    return len(notes), notes


def recompute_cell(conn, cell: str, s: dict = SETTINGS) -> dict:
    p = cell_center(cell)
    current = conn.execute("SELECT level, official, note FROM crowd_state WHERE cell = %s", (cell,)).fetchone()
    official = current["level"] if current and current["official"] else None
    n_weak, notes = weak_signals(conn, cell, p, s)
    lv = crowd_level(reports_near(conn, p, s), datetime.now(timezone.utc), official=official,
                     weak_signals=n_weak, s=s)
    if current and current["official"] and lv.level == official:
        return {"cell": cell, "level": official, "reason": "Official instruction", "official": True}
    reason = lv.reason
    if lv.may_be_crowded and notes:
        reason = f"May be crowded: {notes[0]}"
    if lv.level == UNKNOWN and not lv.may_be_crowded:
        conn.execute("DELETE FROM crowd_state WHERE cell = %s AND NOT official", (cell,))
    else:
        conn.execute("""INSERT INTO crowd_state (cell, level, reason, official, updated_at)
                        VALUES (%s, %s, %s, false, now())
                        ON CONFLICT (cell) DO UPDATE SET level = EXCLUDED.level, reason = EXCLUDED.reason,
                          updated_at = now() WHERE NOT crowd_state.official""", (cell, lv.level, reason))
    return {"cell": cell, "level": lv.level, "reason": reason, "official": False}


def cells_around(p: tuple[float, float], s: dict = SETTINGS) -> list[str]:
    res = s["crowd_cells"]["h3_resolution"]
    cells = set(cells_within(p, s["crowd"]["block_radius_m"] + 80, res))
    cells.add(crowd_cell(p, s))
    return sorted(cells)


def on_report(conn, p: tuple[float, float], s: dict = SETTINGS) -> dict:
    """Recompute the cells a new report affects. Returns the level at the report's own cell."""
    out = {r["cell"]: r for r in (recompute_cell(conn, c, s) for c in cells_around(p, s))}
    return out[crowd_cell(p, s)]


def sweep(conn, s: dict = SETTINGS) -> int:
    """Expire old reports and refresh weak signals. Run every 30 seconds."""
    mins = s["crowd"]["report_minutes"] + 5
    cells = {r["cell"] for r in conn.execute("SELECT cell FROM crowd_state WHERE NOT official").fetchall()}
    for r in conn.execute(f"""SELECT DISTINCT cell FROM crowd_reports
                              WHERE created_at > now() - make_interval(mins => %s)""", (mins,)).fetchall():
        cells.add(r["cell"])
    for r in conn.execute("SELECT DISTINCT cell FROM presence WHERE seen_at > now() - interval '10 minutes'").fetchall():
        cells.add(r["cell"])
    for c in cells:
        recompute_cell(conn, c, s)
    conn.execute("DELETE FROM presence WHERE seen_at < now() - interval '30 minutes'")
    return len(cells)


def set_official(conn, p: tuple[float, float], level: str, note: str | None, radius_m: float | None = None,
                 s: dict = SETTINGS) -> list[str]:
    radius = radius_m or s["crowd"]["block_radius_m"]
    cells = cells_within(p, radius, s["crowd_cells"]["h3_resolution"]) or [crowd_cell(p, s)]
    for c in cells:
        conn.execute("""INSERT INTO crowd_state (cell, level, reason, official, note, updated_at)
                        VALUES (%s, %s, 'Official instruction', true, %s, now())
                        ON CONFLICT (cell) DO UPDATE SET level = EXCLUDED.level, reason = EXCLUDED.reason,
                          official = true, note = EXCLUDED.note, updated_at = now()""", (c, level, note))
    return cells


def clear_official(conn, cells: list[str], s: dict = SETTINGS) -> None:
    conn.execute("UPDATE crowd_state SET official = false WHERE cell = ANY (%s)", (cells,))
    for c in cells:
        recompute_cell(conn, c, s)


def levels_in_bbox(conn, bbox: tuple[float, float, float, float]) -> list[dict]:
    from ..geo import cell_boundary
    import h3
    west, south, east, north = bbox
    rows = conn.execute("SELECT cell, level, reason, official, updated_at FROM crowd_state").fetchall()
    out = []
    for r in rows:
        lat, lon = h3.cell_to_latlng(r["cell"])
        if west <= lon <= east and south <= lat <= north:
            out.append({"cell": r["cell"], "level": r["level"], "reason": r["reason"], "official": r["official"],
                        "updated_at": r["updated_at"].isoformat(), "boundary": cell_boundary(r["cell"])})
    return out


def blocked_area(conn, p: tuple[float, float], s: dict = SETTINGS) -> dict | None:
    """The connected Blocked area at or next to p: its cells and one shared centre (mean of cell centres)."""
    import h3
    res = s["crowd_cells"]["h3_resolution"]
    blocked = {r["cell"] for r in conn.execute("SELECT cell FROM crowd_state WHERE level = %s", (BLOCKED,)).fetchall()}
    if not blocked:
        return None
    near = [c for c in blocked if haversine_m(p, cell_center(c)) <= 600]
    if not near:
        return None
    start = min(near, key=lambda c: haversine_m(p, cell_center(c)))
    area, todo = {start}, [start]
    while todo:
        for nb in h3.grid_disk(todo.pop(), 1):
            if nb in blocked and nb not in area:
                area.add(nb)
                todo.append(nb)
    pts = [cell_center(c) for c in area]
    return {"cells": area, "centre": (sum(x for x, _ in pts) / len(pts), sum(y for _, y in pts) / len(pts))}


def blocked_centre(conn, p: tuple[float, float], s: dict = SETTINGS) -> tuple[float, float] | None:
    a = blocked_area(conn, p, s)
    return a["centre"] if a else None


def haversine_m(a, b) -> float:
    from ..geo import haversine
    return haversine(a, b)
