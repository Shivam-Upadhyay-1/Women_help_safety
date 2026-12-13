"""Live location sharing with a trail, SOS sharing and the owner's 30-day record (Live page)."""
import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import _hits, app
from .helpers import make_user

WALK = [(77.6070, 12.9750), (77.6075, 12.9752), (77.6080, 12.9755), (77.6086, 12.9757), (77.6092, 12.9760)]
ROUTE = [[77.6070, 12.9750], [77.6085, 12.9756], [77.6100, 12.9762]]


@pytest.fixture
def client(conn, db_url):
    db.close_pool()
    db.init_pool(db_url)
    _hits.clear()
    with TestClient(app) as c:
        yield c
    db.close_pool()


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def people(conn, client):
    """Riya shares; Lakshmi has an account; Arjun is an email-only contact; Stranger is nobody to her."""
    _, riya = make_user(conn, "riya@example.test", name="Riya")
    _, lakshmi = make_user(conn, "lakshmi@example.test", name="Lakshmi")
    _, stranger = make_user(conn, "stranger@example.test", name="Stranger")
    ids = []
    for name, email in (("Lakshmi", "lakshmi@example.test"), ("Arjun", "arjun@example.test")):
        ids.append(client.post("/v1/contacts", json={"name": name, "email": email}, headers=auth(riya)).json()["id"])
    return riya, lakshmi, stranger, ids


def walk(client, token, points=WALK, accuracy=8):
    for lon, lat in points:
        assert client.post("/v1/position", json={"lon": lon, "lat": lat, "accuracy": accuracy},
                           headers=auth(token)).status_code == 200


def test_viewer_sees_trail_route_and_position(conn, client):
    riya, lakshmi, stranger, ids = people(conn, client)
    trip = client.post("/v1/trips", json={"mode": "walk", "coords": ROUTE,
                                          "destination": {"name": "Cubbon Park", "lon": 77.61, "lat": 12.9762}},
                       headers=auth(riya)).json()["id"]
    r = client.post("/v1/shares", json={"contact_ids": ids, "minutes": 60, "trip_id": trip}, headers=auth(riya)).json()
    assert r["with_route"] is True and r["in_app_viewers"] == 1
    walk(client, riya)
    client.post("/v1/position", json={"lon": 77.70, "lat": 12.99, "accuracy": 400}, headers=auth(riya))  # bad GPS fix
    live = client.get("/v1/live", headers=auth(lakshmi)).json()["shares"]
    assert len(live) == 1
    s = live[0]
    assert (s["owner"], s["kind"], s["active"], s["dest_name"]) == ("Riya", "share", True, "Cubbon Park")
    assert len(s["route"]) == 3
    assert len(s["trail"]) == len(WALK)                         # the 400 m-accuracy point is not in the trail
    assert s["trail"][0] == pytest.approx(list(WALK[0]), abs=1e-5)
    assert s["position"]["lon"] == pytest.approx(77.70)        # but it is the latest position
    assert client.get("/v1/live", headers=auth(stranger)).json()["shares"] == []


def test_normal_share_end_hides_it_from_viewers_but_owner_keeps_a_record(conn, client):
    riya, lakshmi, _, ids = people(conn, client)
    sid = client.post("/v1/shares", json={"contact_ids": ids, "minutes": 60, "destination": {"name": "Home", "lon": 77.61, "lat": 12.97}},
                      headers=auth(riya)).json()["id"]
    walk(client, riya)
    client.delete(f"/v1/shares/{sid}", headers=auth(riya))
    assert client.get("/v1/live", headers=auth(lakshmi)).json()["shares"] == []
    assert conn.execute("SELECT count(*) AS n FROM share_points").fetchone()["n"] == 0     # raw points gone
    assert conn.execute("SELECT count(*) AS n FROM live_positions").fetchone()["n"] == 0
    hist = client.get("/v1/shares/history", headers=auth(riya)).json()
    assert hist["keep_days"] == 30 and len(hist["shares"]) == 1
    h = hist["shares"][0]
    assert h["dest_name"] == "Home" and h["ended_at"] and len(h["trail"]) >= 2
    assert h["trail"][0] == pytest.approx(list(WALK[0]), abs=1e-5) and h["trail"][-1] == pytest.approx(list(WALK[-1]), abs=1e-5)
    # Only the owner sees the record.
    assert client.get("/v1/shares/history", headers=auth(lakshmi)).json()["shares"] == []


def test_record_is_deleted_after_30_days_and_owner_can_clear_it(conn, client):
    from app.services import sharing
    riya, _, _, ids = people(conn, client)
    sid = client.post("/v1/shares", json={"contact_ids": ids, "minutes": 60}, headers=auth(riya)).json()["id"]
    walk(client, riya)
    client.delete(f"/v1/shares/{sid}", headers=auth(riya))
    conn.execute("UPDATE shares SET created_at = now() - interval '31 days', stopped_at = now() - interval '31 days'")
    sharing.housekeeping(conn)
    assert conn.execute("SELECT count(*) AS n FROM shares").fetchone()["n"] == 0
    sid = client.post("/v1/shares", json={"contact_ids": ids, "minutes": 60}, headers=auth(riya)).json()["id"]
    client.delete(f"/v1/shares/{sid}", headers=auth(riya))
    assert client.delete("/v1/shares/history", headers=auth(riya)).json()["deleted"] == 1
    assert client.get("/v1/shares/history", headers=auth(riya)).json()["shares"] == []


def test_expired_share_is_summarised_by_the_background_job(conn, client):
    from app.services import sharing
    riya, lakshmi, _, ids = people(conn, client)
    client.post("/v1/shares", json={"contact_ids": ids, "minutes": 60}, headers=auth(riya))
    walk(client, riya)
    conn.execute("UPDATE shares SET ends_at = now() - interval '1 second'")
    sharing.housekeeping(conn)
    row = conn.execute("SELECT finalized, trail IS NOT NULL AS has_trail FROM shares").fetchone()
    assert row["finalized"] and row["has_trail"]
    assert conn.execute("SELECT count(*) AS n FROM share_points").fetchone()["n"] == 0
    assert client.get("/v1/live", headers=auth(lakshmi)).json()["shares"] == []


def test_sos_starts_sharing_with_the_trip_route_and_viewers_keep_it_7_days(conn, client):
    riya, lakshmi, stranger, ids = people(conn, client)
    client.post("/v1/trips", json={"mode": "walk", "coords": ROUTE, "destination": {"name": "Office", "lon": 77.61, "lat": 12.9762}},
                headers=auth(riya))
    r = client.post("/v1/sos", json={"lon": WALK[0][0], "lat": WALK[0][1]}, headers=auth(riya)).json()
    assert r["live_viewers"] == 1                               # Lakshmi has an account; Arjun is email only
    walk(client, riya, WALK[1:])
    s = client.get("/v1/live", headers=auth(lakshmi)).json()["shares"][0]
    assert (s["kind"], s["active"], s["dest_name"]) == ("sos", True, "Office")
    assert len(s["route"]) == 3 and len(s["trail"]) == len(WALK)   # the SOS press position is the first point
    assert client.get("/v1/live", headers=auth(stranger)).json()["shares"] == []
    mine = client.get("/v1/shares/mine", headers=auth(riya)).json()["share"]
    assert mine["kind"] == "sos" and mine["with_route"] is True
    # A second SOS press while active does not start another share.
    again = client.post("/v1/sos", json={}, headers=auth(riya)).json()
    assert again["live_share_id"] == r["live_share_id"]
    # "I'm safe": sharing stops, but contacts can still see what happened for 7 days.
    client.post(f"/v1/sos/{r['sos_id']}/end", headers=auth(riya))
    s = client.get("/v1/live", headers=auth(lakshmi)).json()["shares"][0]
    assert s["active"] is False and s["ended_at"] and s["position"] is None and len(s["trail"]) >= 2
    conn.execute("UPDATE shares SET stopped_at = now() - interval '8 days'")
    assert client.get("/v1/live", headers=auth(lakshmi)).json()["shares"] == []
    assert len(client.get("/v1/shares/history", headers=auth(riya)).json()["shares"]) == 1   # owner: 30 days


def test_sos_replaces_a_normal_share(conn, client):
    riya, lakshmi, _, ids = people(conn, client)
    client.post("/v1/shares", json={"contact_ids": [ids[1]], "minutes": 60}, headers=auth(riya))   # Arjun only
    assert client.get("/v1/live", headers=auth(lakshmi)).json()["shares"] == []
    client.post("/v1/sos", json={}, headers=auth(riya))
    live = client.get("/v1/live", headers=auth(lakshmi)).json()["shares"]
    assert [s["kind"] for s in live] == ["sos"]
    kinds = conn.execute("SELECT kind, stopped_at IS NULL AS active FROM shares ORDER BY id").fetchall()
    assert [(k["kind"], k["active"]) for k in kinds] == [("share", False), ("sos", True)]


def test_sos_carries_on_the_path_already_shared(conn, client):
    riya, lakshmi, _, ids = people(conn, client)
    client.post("/v1/shares", json={"contact_ids": ids, "minutes": 60}, headers=auth(riya))
    walk(client, riya, WALK[:3])
    client.post("/v1/sos", json={"lon": WALK[3][0], "lat": WALK[3][1]}, headers=auth(riya))
    walk(client, riya, WALK[4:])
    s = client.get("/v1/live", headers=auth(lakshmi)).json()["shares"][0]
    assert s["kind"] == "sos" and len(s["trail"]) == len(WALK)          # 3 before SOS + press + 1 after
    assert s["trail"][0] == pytest.approx(list(WALK[0]), abs=1e-5)
    hist = client.get("/v1/shares/history", headers=auth(riya)).json()["shares"]
    assert sorted(h["kind"] for h in hist) == ["share", "sos"]          # the normal share's record is kept too


def test_ending_the_trip_ends_the_trip_share(conn, client):
    riya, lakshmi, _, ids = people(conn, client)
    trip = client.post("/v1/trips", json={"mode": "walk", "coords": ROUTE}, headers=auth(riya)).json()["id"]
    client.post("/v1/shares", json={"contact_ids": ids, "trip_id": trip}, headers=auth(riya))
    walk(client, riya)
    assert client.post(f"/v1/trips/{trip}/end", headers=auth(riya)).json()["share_ended"] is True
    assert client.get("/v1/live", headers=auth(lakshmi)).json()["shares"] == []
    # Sharing an ended trip is refused clearly.
    r = client.post("/v1/shares", json={"contact_ids": ids, "trip_id": trip}, headers=auth(riya))
    assert r.status_code == 400 and "trip has ended" in r.json()["detail"]


def test_live_needs_sign_in(client):
    assert client.get("/v1/live").status_code == 401
    assert client.get("/v1/shares/history").status_code == 401


# ---------------------------------------------------------------- edge cases
def test_removed_contact_loses_access_at_once_and_after_an_sos(conn, client):
    riya, lakshmi, _, ids = people(conn, client)
    client.post("/v1/shares", json={"contact_ids": ids, "minutes": 60}, headers=auth(riya))
    walk(client, riya, WALK[:2])
    assert len(client.get("/v1/live", headers=auth(lakshmi)).json()["shares"]) == 1
    client.delete(f"/v1/contacts/{ids[0]}", headers=auth(riya))
    assert client.get("/v1/live", headers=auth(lakshmi)).json()["shares"] == []
    # Same for the 7-day view after an SOS.
    lid = client.post("/v1/contacts", json={"name": "Lakshmi", "email": "lakshmi@example.test"}, headers=auth(riya)).json()["id"]
    sos = client.post("/v1/sos", json={"lon": WALK[0][0], "lat": WALK[0][1]}, headers=auth(riya)).json()
    client.post(f"/v1/sos/{sos['sos_id']}/end", headers=auth(riya))
    assert len(client.get("/v1/live", headers=auth(lakshmi)).json()["shares"]) == 1
    client.delete(f"/v1/contacts/{lid}", headers=auth(riya))
    assert client.get("/v1/live", headers=auth(lakshmi)).json()["shares"] == []


def test_sos_sharing_cannot_be_replaced_or_stopped_except_by_im_safe(conn, client):
    riya, lakshmi, _, ids = people(conn, client)
    trip = client.post("/v1/trips", json={"mode": "walk", "coords": ROUTE}, headers=auth(riya)).json()["id"]
    sos = client.post("/v1/sos", json={"lon": WALK[0][0], "lat": WALK[0][1]}, headers=auth(riya)).json()
    r = client.post("/v1/shares", json={"contact_ids": ids, "minutes": 60}, headers=auth(riya))
    assert r.status_code == 400 and "SOS alert is already sharing" in r.json()["detail"]
    assert client.delete(f"/v1/shares/{sos['live_share_id']}", headers=auth(riya)).status_code == 409
    assert client.post(f"/v1/trips/{trip}/end", headers=auth(riya)).json()["share_ended"] is False
    assert client.get("/v1/live", headers=auth(lakshmi)).json()["shares"][0]["active"] is True
    client.post(f"/v1/sos/{sos['sos_id']}/end", headers=auth(riya))
    # After "I'm safe" a normal share works again.
    assert client.post("/v1/shares", json={"contact_ids": ids, "minutes": 60}, headers=auth(riya)).status_code == 200


def test_impossible_coordinates_are_refused(conn, client):
    riya, _, _, ids = people(conn, client)
    client.post("/v1/shares", json={"contact_ids": ids, "minutes": 60}, headers=auth(riya))
    for body in ({"lon": 77.6, "lat": 500}, {"lon": 999, "lat": 12.9}, {"lon": 77.6, "lat": 12.9, "accuracy": -5}):
        assert client.post("/v1/position", json=body, headers=auth(riya)).status_code == 422
    assert client.post("/v1/sos", json={"lon": 77.6, "lat": 95}, headers=auth(riya)).status_code == 422
    assert conn.execute("SELECT count(*) AS n FROM share_points").fetchone()["n"] == 0


def test_position_while_not_sharing_is_not_stored(conn, client):
    riya, _, _, _ = people(conn, client)
    r = client.post("/v1/position", json={"lon": 77.6, "lat": 12.97, "accuracy": 5}, headers=auth(riya)).json()
    assert r == {"shared": False, "share_id": None}
    assert conn.execute("SELECT count(*) AS n FROM share_points").fetchone()["n"] == 0
    assert conn.execute("SELECT count(*) AS n FROM live_positions").fetchone()["n"] == 0


@pytest.mark.parametrize("points", [0, 1])
def test_share_with_too_few_points_leaves_an_empty_path(conn, client, points):
    riya, _, _, ids = people(conn, client)
    sid = client.post("/v1/shares", json={"contact_ids": ids, "minutes": 60}, headers=auth(riya)).json()["id"]
    walk(client, riya, WALK[:points])
    client.delete(f"/v1/shares/{sid}", headers=auth(riya))
    h = client.get("/v1/shares/history", headers=auth(riya)).json()["shares"][0]
    assert h["trail"] == [] and h["ended_at"]


def test_expired_share_is_hidden_and_ignores_positions_before_cleanup_runs(conn, client):
    riya, lakshmi, _, ids = people(conn, client)
    client.post("/v1/shares", json={"contact_ids": ids, "minutes": 60}, headers=auth(riya))
    walk(client, riya, WALK[:2])
    conn.execute("UPDATE shares SET ends_at = now() - interval '1 second'")
    assert client.get("/v1/live", headers=auth(lakshmi)).json()["shares"] == []
    assert client.post("/v1/position", json={"lon": 77.61, "lat": 12.98}, headers=auth(riya)).json()["shared"] is False
    assert conn.execute("SELECT count(*) AS n FROM share_points").fetchone()["n"] == 2


def test_viewer_cannot_stop_the_share_or_see_the_owners_record(conn, client):
    riya, lakshmi, _, ids = people(conn, client)
    sid = client.post("/v1/shares", json={"contact_ids": ids, "minutes": 60}, headers=auth(riya)).json()["id"]
    client.delete(f"/v1/shares/{sid}", headers=auth(lakshmi))
    assert client.get("/v1/live", headers=auth(lakshmi)).json()["shares"][0]["active"] is True
    assert client.get("/v1/shares/history", headers=auth(lakshmi)).json()["shares"] == []
    assert client.delete("/v1/shares/history", headers=auth(lakshmi)).json()["deleted"] == 0
    assert client.get("/v1/live", headers=auth(lakshmi)).json()["shares"] != []


def test_clearing_history_keeps_a_running_share_but_removes_a_past_sos_view(conn, client):
    riya, lakshmi, _, ids = people(conn, client)
    sos = client.post("/v1/sos", json={"lon": WALK[0][0], "lat": WALK[0][1]}, headers=auth(riya)).json()
    client.post(f"/v1/sos/{sos['sos_id']}/end", headers=auth(riya))
    client.post("/v1/shares", json={"contact_ids": ids, "minutes": 60}, headers=auth(riya))
    assert client.delete("/v1/shares/history", headers=auth(riya)).json()["deleted"] == 1
    live = client.get("/v1/live", headers=auth(lakshmi)).json()["shares"]
    assert [(s["kind"], s["active"]) for s in live] == [("share", True)]


def test_mutual_sharing_each_sees_only_the_other(conn, client):
    riya, lakshmi, stranger, ids = people(conn, client)
    rid = client.post("/v1/contacts", json={"name": "Riya", "email": "riya@example.test"}, headers=auth(lakshmi)).json()["id"]
    client.post("/v1/shares", json={"contact_ids": ids, "minutes": 60}, headers=auth(riya))
    client.post("/v1/shares", json={"contact_ids": [rid], "minutes": 60}, headers=auth(lakshmi))
    assert [s["owner"] for s in client.get("/v1/live", headers=auth(riya)).json()["shares"]] == ["Lakshmi"]
    assert [s["owner"] for s in client.get("/v1/live", headers=auth(lakshmi)).json()["shares"]] == ["Riya"]
    assert client.get("/v1/live", headers=auth(stranger)).json()["shares"] == []


def test_someone_elses_trip_cannot_be_shared(conn, client):
    riya, lakshmi, _, ids = people(conn, client)
    trip = client.post("/v1/trips", json={"mode": "walk", "coords": ROUTE}, headers=auth(lakshmi)).json()["id"]
    r = client.post("/v1/shares", json={"contact_ids": ids, "trip_id": trip}, headers=auth(riya))
    assert r.status_code == 400


def test_position_goes_stale_after_two_minutes(conn, client):
    riya, lakshmi, _, ids = people(conn, client)
    client.post("/v1/shares", json={"contact_ids": ids, "minutes": 60}, headers=auth(riya))
    walk(client, riya, WALK[:1])
    assert client.get("/v1/live", headers=auth(lakshmi)).json()["shares"][0]["position"]["stale"] is False
    conn.execute("UPDATE live_positions SET updated_at = now() - interval '3 minutes'")
    assert client.get("/v1/live", headers=auth(lakshmi)).json()["shares"][0]["position"]["stale"] is True


def test_accuracy_limit_is_inclusive(conn, client):
    riya, lakshmi, _, ids = people(conn, client)
    client.post("/v1/shares", json={"contact_ids": ids, "minutes": 60}, headers=auth(riya))
    walk(client, riya, WALK[:1], accuracy=50)
    walk(client, riya, WALK[1:2], accuracy=50.1)
    assert len(client.get("/v1/live", headers=auth(lakshmi)).json()["shares"][0]["trail"]) == 1


def test_live_updates_are_pushed_only_to_viewers(conn, client, monkeypatch):
    from app import main
    riya, lakshmi, stranger, ids = people(conn, client)
    sent = []
    monkeypatch.setattr(main.hub, "push", lambda uid, msg: sent.append((uid, msg["type"])))
    lak_id = conn.execute("SELECT id FROM users WHERE email = 'lakshmi@example.test'").fetchone()["id"]
    client.post("/v1/shares", json={"contact_ids": ids, "minutes": 60}, headers=auth(riya))
    walk(client, riya, WALK[:2])
    positions = [uid for uid, kind in sent if kind == "position"]
    assert positions == [lak_id, lak_id]


def test_a_long_share_is_simplified_for_viewers_but_keeps_the_latest_point(conn, client):
    import time
    riya, lakshmi, _, ids = people(conn, client)
    sid = client.post("/v1/shares", json={"contact_ids": ids, "minutes": 1440}, headers=auth(riya)).json()["id"]
    # 17,280 points = 24 hours at one point every 5 s, walking a long zig-zag.
    conn.execute("""INSERT INTO share_points (share_id, at, accuracy_m, geom)
                    SELECT %s, now() - make_interval(secs => (17280 - i) * 5), 8,
                           ST_Transform(ST_SetSRID(ST_MakePoint(77.55 + i * 0.000005, 12.95 + (i %% 200) * 0.00002), 4326), 32643)
                    FROM generate_series(1, 17280) i""", (sid,))
    last = conn.execute("""SELECT ST_X(ST_Transform(geom, 4326)) AS lon, ST_Y(ST_Transform(geom, 4326)) AS lat
                           FROM share_points WHERE share_id = %s ORDER BY at DESC, id DESC LIMIT 1""", (sid,)).fetchone()
    t = time.perf_counter()
    trail = client.get("/v1/live", headers=auth(lakshmi)).json()["shares"][0]["trail"]
    took = time.perf_counter() - t
    assert len(trail) < 17280 and trail[-1] == pytest.approx([last["lon"], last["lat"]], abs=1e-5)
    assert took < 2.0, f"/v1/live took {took:.2f} s"


def test_contact_who_signs_up_later_does_not_join_a_running_share(conn, client):
    riya, _, _, ids = people(conn, client)
    client.post("/v1/shares", json={"contact_ids": ids, "minutes": 60}, headers=auth(riya))
    _, arjun = make_user(conn, "arjun@example.test", name="Arjun")     # Arjun was email-only when it started
    assert client.get("/v1/live", headers=auth(arjun)).json()["shares"] == []


def test_withdrawing_location_consent_stops_sharing(conn, client):
    riya, lakshmi, _, ids = people(conn, client)
    client.post("/v1/shares", json={"contact_ids": ids, "minutes": 60}, headers=auth(riya))
    walk(client, riya, WALK[:3])
    client.post("/v1/me/consent", json={"location": False}, headers=auth(riya))
    assert client.get("/v1/live", headers=auth(lakshmi)).json()["shares"] == []
    assert conn.execute("SELECT count(*) AS n FROM share_points").fetchone()["n"] == 0
    assert conn.execute("SELECT count(*) AS n FROM live_positions").fetchone()["n"] == 0


def test_deleting_the_account_removes_shares_paths_and_views(conn, client):
    riya, lakshmi, _, ids = people(conn, client)
    client.post("/v1/sos", json={"lon": WALK[0][0], "lat": WALK[0][1]}, headers=auth(riya))
    walk(client, riya, WALK[1:])
    client.delete("/v1/me", headers=auth(riya))
    assert client.get("/v1/live", headers=auth(lakshmi)).json()["shares"] == []
    for t in ("shares", "share_points", "live_positions"):
        assert conn.execute(f"SELECT count(*) AS n FROM {t}").fetchone()["n"] == 0


def test_sos_without_location_or_contacts_still_works(conn, client):
    _, alone = make_user(conn, "alone@example.test", name="Alone")
    r = client.post("/v1/sos", json={}, headers=auth(alone)).json()
    assert r["live_viewers"] == 0 and r["live_share_id"]
    riya, lakshmi, _, _ = people(conn, client)
    client.post("/v1/sos", json={}, headers=auth(riya))
    s = client.get("/v1/live", headers=auth(lakshmi)).json()["shares"][0]
    assert s["kind"] == "sos" and s["position"] is None and s["trail"] == []
