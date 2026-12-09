"""Cases A and B, route alerts (7.6) and safe places (4.6) on real Bengaluru OSM data in the test database."""
import pytest

from app.geo import crowd_cell, sample_points
from app.services import crowd as crowd_service
from app.services import escape, misc, places, reports
from .helpers import make_user, offset


@pytest.fixture
def osm_loaded(conn):
    if not conn.execute("SELECT count(*) AS n FROM osm.walk_edges").fetchone()["n"]:
        pytest.skip("OSM data not loaded into the test database")


def _market(conn):
    return conn.execute("""SELECT name, ST_X(ST_Transform(geom, 4326)) AS lon, ST_Y(ST_Transform(geom, 4326)) AS lat
                           FROM osm.osm_places WHERE kind = 'marketplace' AND name IS NOT NULL
                           ORDER BY geom <-> ST_Transform(ST_SetSRID(ST_MakePoint(77.5946, 12.9716), 4326), 32643)
                           LIMIT 1""").fetchone()


def test_case_a_blocked_destination_offers_less_crowded_places_of_same_kind(conn, osm_loaded):
    m = _market(conn)
    dest = (m["lon"], m["lat"])
    crowd_service.set_official(conn, dest, "blocked", "test")
    user = offset(dest, north_m=-900)
    out = escape.alternatives(conn, user, dest, "marketplace", night=False)
    assert out["destination_level"] == "blocked" and out["can_continue"] is False
    assert 1 <= len(out["alternatives"]) <= 3
    assert all(a["kind"] == "marketplace" and a["level"] not in ("busy", "blocked") for a in out["alternatives"])


def test_case_b_walk_around_never_enters_the_blocked_area(conn, osm_loaded):
    m = _market(conn)
    centre = (m["lon"], m["lat"])
    cells = set(crowd_service.set_official(conn, centre, "blocked", "test"))
    origin, dest = offset(centre, east_m=-700), offset(centre, east_m=700)
    out = escape.walk_around(conn, origin, dest, night=False)
    assert out["path"], out
    assert not any(crowd_cell(p) in cells for p in sample_points(out["path"], 10))


def test_route_alert_for_people_heading_into_a_blocked_area(conn, osm_loaded):
    m = _market(conn)
    centre = (m["lon"], m["lat"])
    user, _ = make_user(conn, "trip@example.test")
    trip = reports.start_trip(conn, user, "walk", [offset(centre, north_m=-500), centre, offset(centre, north_m=500)])
    assert misc.trip_alerts(conn) == []                       # nothing yet
    crowd_service.set_official(conn, centre, "blocked", "test")
    alerts = misc.trip_alerts(conn)
    assert len(alerts) == 1 and alerts[0][0] == user["id"] and alerts[0][1]["level"] == "blocked"
    assert misc.trip_alerts(conn) == []                       # sent once only
    assert trip


def test_safe_places_near_me_on_real_data(conn, osm_loaded):
    out = places.safe_places(conn, (77.6076, 12.9757))         # MG Road
    assert out["places"], "expected staffed or open places near MG Road"
    assert all(p["label"] in ("Good place to wait", "Acceptable", "Only if nothing better") for p in out["places"])
    kinds = [p["kind"] for p in out["places"]]
    help_idx = [i for i, p in enumerate(out["places"]) if p["kind"] in ("police", "hospital") and p["distance_m"] <= 1000]
    other_idx = [i for i, p in enumerate(out["places"]) if i not in help_idx]
    assert not help_idx or not other_idx or max(help_idx) < min(other_idx), kinds   # police/hospitals within 1 km first


def test_escape_from_inside_a_blocked_area_within_one_second(conn, osm_loaded):
    m = _market(conn)
    centre = (m["lon"], m["lat"])
    for i, u in enumerate(make_user(conn, f"c{i}@example.test")[0] for i in range(3)):
        reports.crowd_report(conn, u, "cant_move", offset(centre, east_m=20 * i), offset(centre, east_m=20 * i))
    escape.prewarm(conn, centre)                               # what the background job does
    plan = escape.escape(conn, "d:test", offset(centre, east_m=30), night=False)
    assert plan["inside_blocked"] is True
    assert plan["place"] is not None and plan["path"]
    assert plan["elapsed_ms"] < 1000, plan["elapsed_ms"]
    assert "Follow police and staff first" in plan["message"] and plan["emergency_number"] == "112"
