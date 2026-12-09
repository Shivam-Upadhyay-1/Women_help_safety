"""Demo data for showing the crowd and safety features. TEST DATABASE ONLY.

Creates, around Brigade Road / MG Road:
  - a Blocked crowd (3 "can't move" reports from 3 demo accounts)
  - a Busy stretch nearby (1 "can't move" report)
  - 2 unverified danger reports on a side street
  - a venue with an exit and two relief places (not checked by local staff)
  - a demo account  demo@example.test  with one contact, sign in with a code from the API log

Run the API against the test database to see it:
  $env:DATABASE_URL = $env:TEST_DATABASE_URL   (or edit .env)
Usage:  python scripts/seed_demo.py
"""
import sys
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import crowd as crowd_service  # noqa: E402
from app.services import reports  # noqa: E402
from app.settings import TEST_DATABASE_URL  # noqa: E402

BRIGADE = (77.6070, 12.9719)       # Brigade Road, near MG Road
SIDE = (77.6031, 12.9701)          # a side street to the west
SRID = 32643


def pt(p):
    return f"ST_Transform(ST_SetSRID(ST_MakePoint({p[0]}, {p[1]}), 4326), {SRID})"


def off(p, e=0.0, n=0.0):
    return (p[0] + e / 108_500, p[1] + n / 110_574)


def main():
    if "haven_test" not in TEST_DATABASE_URL:
        sys.exit("Demo data goes in the test database only.")
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True, row_factory=dict_row) as c:
        c.execute("TRUNCATE crowd_reports, crowd_state, danger_reports, light_reports, escape_assignments, relief_places, "
                  "venue_exits, venues, events, users RESTART IDENTITY CASCADE")
        people = [c.execute("INSERT INTO users (email, created_at) VALUES (%s, now() - interval '5 days') RETURNING *",
                            (f"reporter{i}@example.test",)).fetchone() for i in range(6)]
        for i, u in enumerate(people[:3]):
            reports.crowd_report(c, u, "cant_move", off(BRIGADE, e=25 * i), off(BRIGADE, e=25 * i))
        reports.crowd_report(c, people[3], "cant_move", off(BRIGADE, n=-450), off(BRIGADE, n=-450))
        for u in people[4:6]:
            reports.danger_report(c, u, off(SIDE, e=10 * u["id"]), off(SIDE, e=10 * u["id"]))
        v = c.execute(f"INSERT INTO venues (name, kind, radius_m, geom) VALUES ('Brigade Road', 'market', 300, {pt(BRIGADE)}) RETURNING id").fetchone()
        c.execute(f"INSERT INTO venue_exits (venue_id, name, geom) VALUES (%s, 'MG Road junction', {pt(off(BRIGADE, n=350))})", (v["id"],))
        for name, p, area in (("Cubbon Park (east lawn)", (77.5980, 12.9760), 40000), ("St. Mark's Square", (77.6006, 12.9740), 3000)):
            c.execute(f"INSERT INTO relief_places (name, venue_id, area_m2, exits, geom) VALUES (%s, %s, %s, 3, {pt(p)})",
                      (name, v["id"], area))
        demo = c.execute("INSERT INTO users (email, name, consent_location, created_at) VALUES "
                         "('demo@example.test', 'Demo', true, now() - interval '5 days') RETURNING *").fetchone()
        c.execute("INSERT INTO contacts (owner_id, name, email, relation) VALUES (%s, 'Reporter friend', 'reporter0@example.test', 'Friend')",
                  (demo["id"],))
        levels = c.execute("SELECT level, count(*) AS n FROM crowd_state GROUP BY level").fetchall()
        print("demo data ready:", {r["level"]: r["n"] for r in levels}, "cells;",
              c.execute("SELECT count(*) AS n FROM danger_reports").fetchone()["n"], "danger reports")


if __name__ == "__main__":
    main()
