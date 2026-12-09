"""Phase 6 and 7 DONE WHEN, on the test database."""
import time
from datetime import datetime, timezone

import pytest

from app.geo import crowd_cell
from app.services import crowd as crowd_service
from app.services import reports
from app.services.routes import score_many
from .helpers import make_user, offset

MARKET = (77.5763, 12.9625)          # a point in central Bengaluru


def test_one_person_cannot_count_twice(conn):
    a, _ = make_user(conn, "a@example.test")
    reports.crowd_report(conn, a, "cant_move", MARKET, MARKET)
    with pytest.raises(reports.ReportRefused):           # same person, same place, within 10 min
        reports.crowd_report(conn, a, "cant_move", MARKET, MARKET)
    # Even if the same person's reports reach the table three times, they count once.
    for _ in range(2):
        conn.execute("INSERT INTO crowd_reports (cell, level, weight, reporter_id, geom) "
                     "VALUES (%s, 'cant_move', 1, %s, ST_Transform(ST_SetSRID(ST_MakePoint(%s, %s), 4326), 32643))",
                     (crowd_cell(MARKET), a["id"], *MARKET))
    assert crowd_service.recompute_cell(conn, crowd_cell(MARKET))["level"] == "busy"


def test_report_from_1km_away_is_refused(conn):
    a, _ = make_user(conn, "far@example.test")
    with pytest.raises(reports.ReportRefused, match="within 200 m"):
        reports.crowd_report(conn, a, "busy", MARKET, offset(MARKET, north_m=1000))
    with pytest.raises(reports.ReportRefused):
        reports.danger_report(conn, a, MARKET, offset(MARKET, east_m=1000))
    reports.crowd_report(conn, a, "busy", MARKET, offset(MARKET, north_m=150))   # 150 m is fine


def test_third_valid_report_blocks_within_10_seconds(conn):
    users = [make_user(conn, f"u{i}@example.test")[0] for i in range(3)]
    t0 = time.perf_counter()
    levels = [reports.crowd_report(conn, u, "cant_move", offset(MARKET, east_m=30 * i), offset(MARKET, east_m=30 * i))["level"]
              for i, u in enumerate(users)]
    elapsed = time.perf_counter() - t0
    assert levels == ["busy", "busy", "blocked"]
    assert elapsed < 10
    # The block covers about 150 m around the reports, not just one cell.
    blocked = conn.execute("SELECT count(*) AS n FROM crowd_state WHERE level = 'blocked'").fetchone()["n"]
    assert blocked >= 3


def test_new_accounts_count_half(conn):
    users = [make_user(conn, f"o{i}@example.test")[0] for i in range(2)] + [make_user(conn, "new@example.test", old=False)[0]]
    levels = [reports.crowd_report(conn, u, "cant_move", MARKET, MARKET)["level"] for u in users]
    assert levels[-1] == "busy"            # 1 + 1 + 0.5 = 2.5 < 3


def test_expired_reports_mean_unknown_not_clear(conn):
    users = [make_user(conn, f"e{i}@example.test")[0] for i in range(3)]
    for u in users:
        reports.crowd_report(conn, u, "cant_move", MARKET, MARKET)
    assert crowd_service.recompute_cell(conn, crowd_cell(MARKET))["level"] == "blocked"
    conn.execute("UPDATE crowd_reports SET created_at = now() - interval '21 minutes'")
    crowd_service.sweep(conn)
    row = conn.execute("SELECT level FROM crowd_state WHERE cell = %s", (crowd_cell(MARKET),)).fetchone()
    assert row is None                     # no row = Unknown; never "normal"


def test_official_block_stays_until_cleared(conn):
    cells = crowd_service.set_official(conn, MARKET, "blocked", "Police closed the gate")
    crowd_service.sweep(conn)
    assert crowd_service.recompute_cell(conn, cells[0])["level"] == "blocked"
    crowd_service.clear_official(conn, cells)
    assert conn.execute("SELECT count(*) AS n FROM crowd_state WHERE official").fetchone()["n"] == 0


def _route_through(p):
    return {"id": "t-0", "coords": [offset(p, north_m=-400), p, offset(p, north_m=400)], "warnings": []}


def test_three_danger_reports_remove_a_route_one_only_warns(conn):
    when = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
    a, _ = make_user(conn, "d1@example.test")
    reports.danger_report(conn, a, MARKET, MARKET)
    one = score_many(conn, [_route_through(MARKET)], "walk", when, False)[0]
    assert one["removed"] is None
    assert any("unverified" in w for w in one["warnings"])
    for i in (2, 3):
        u, _ = make_user(conn, f"d{i}@example.test")
        reports.danger_report(conn, u, offset(MARKET, east_m=20 * i), offset(MARKET, east_m=20 * i))
    three = score_many(conn, [_route_through(MARKET)], "walk", when, False)[0]
    assert three["removed"] and "3 people" in three["removed"]


def test_route_through_blocked_area_is_removed(conn):
    when = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
    crowd_service.set_official(conn, MARKET, "blocked", None)
    r = score_many(conn, [_route_through(MARKET)], "walk", when, False)[0]
    assert r["removed"] and "cannot move" in r["removed"]
