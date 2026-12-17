"""Phase 9 (sharing) and Phase 10 (failures) DONE WHEN, through the real API on the test database."""
import time

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from .helpers import make_user

P = (77.6076, 12.9757)


@pytest.fixture
def client(conn, db_url):
    db.close_pool()
    db.init_pool(db_url)
    with TestClient(app) as c:
        yield c
    db.close_pool()


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def setup_share(conn, client):
    owner, t_owner = make_user(conn, "owner@example.test")
    friend, t_friend = make_user(conn, "friend@example.test")
    stranger, t_stranger = make_user(conn, "stranger@example.test")
    c = client.post("/v1/contacts", json={"name": "Friend", "email": "friend@example.test"}, headers=auth(t_owner)).json()
    r = client.post("/v1/shares", json={"contact_ids": [c["id"]], "minutes": 60}, headers=auth(t_owner))
    assert r.status_code == 200, r.text
    client.post("/v1/position", json={"lon": P[0], "lat": P[1], "accuracy": 8}, headers=auth(t_owner))
    return r.json()["id"], t_owner, t_friend, t_stranger


def test_unapproved_person_gets_nothing(conn, client):
    share_id, t_owner, t_friend, t_stranger = setup_share(conn, client)
    seen = client.get("/v1/shares/visible", headers=auth(t_friend)).json()["shares"]
    assert len(seen) == 1 and abs(seen[0]["lon"] - P[0]) < 1e-6
    assert client.get("/v1/shares/visible", headers=auth(t_stranger)).json()["shares"] == []
    assert client.get("/v1/shares/visible").status_code == 401                       # no token
    assert client.get("/v1/shares/visible", headers=auth("made-up-token")).status_code == 401
    # A stranger cannot stop someone else's share or start one for them.
    client.delete(f"/v1/shares/{share_id}", headers=auth(t_stranger))
    assert len(client.get("/v1/shares/visible", headers=auth(t_friend)).json()["shares"]) == 1


def test_access_ends_within_5_seconds_and_position_is_deleted(conn, client):
    share_id, t_owner, t_friend, _ = setup_share(conn, client)
    t0 = time.perf_counter()
    assert client.delete(f"/v1/shares/{share_id}", headers=auth(t_owner)).status_code == 200
    assert client.get("/v1/shares/visible", headers=auth(t_friend)).json()["shares"] == []
    assert time.perf_counter() - t0 < 5
    assert conn.execute("SELECT count(*) AS n FROM live_positions").fetchone()["n"] == 0


def test_sharing_needs_consent_and_has_a_24h_limit(conn, client):
    owner, token = make_user(conn, "noconsent@example.test")
    conn.execute("UPDATE users SET consent_location = false WHERE id = %s", (owner["id"],))
    c = client.post("/v1/contacts", json={"name": "X", "email": "x@example.test"}, headers=auth(token)).json()
    assert client.post("/v1/shares", json={"contact_ids": [c["id"]]}, headers=auth(token)).status_code == 400
    conn.execute("UPDATE users SET consent_location = true WHERE id = %s", (owner["id"],))
    r = client.post("/v1/shares", json={"contact_ids": [c["id"]], "minutes": 25 * 60}, headers=auth(token))
    assert r.status_code == 400 and "24" in r.json()["detail"]


def test_sos_tells_contacts_and_offers_112(conn, client):
    owner, token = make_user(conn, "sos@example.test")
    make_user(conn, "helper@example.test")
    client.post("/v1/contacts", json={"name": "Helper", "email": "helper@example.test"}, headers=auth(token))
    client.post("/v1/contacts", json={"name": "Mum", "email": "mum@example.test"}, headers=auth(token))
    r = client.post("/v1/sos", json={"lon": P[0], "lat": P[1]}, headers=auth(token)).json()
    # SMS/call fields were added by the SOS alerts feature; these three keep the original intent.
    assert {k: r[k] for k in ("emailed", "in_app", "dial")} == {"emailed": 2, "in_app": 1, "dial": "tel:112"}
    assert conn.execute("SELECT count(*) AS n FROM email_log WHERE mode = 'log'").fetchone()["n"] == 2


def test_reports_need_sign_in_and_reporters_are_never_shown(conn, client):
    assert client.post("/v1/reports", json={"type": "danger", "lon": P[0], "lat": P[1],
                                            "reporter_lon": P[0], "reporter_lat": P[1]}).status_code == 401
    admin, t_admin = make_user(conn, "admin@example.test", admin=True)
    user, t_user = make_user(conn, "rep@example.test")
    client.post("/v1/reports", json={"type": "danger", "lon": P[0], "lat": P[1], "reporter_lon": P[0], "reporter_lat": P[1]},
                headers=auth(t_user))
    listed = client.get("/v1/admin/reports?kind=danger", headers=auth(t_admin)).json()["reports"]
    assert listed and all("reporter_id" not in r for r in listed)
    assert client.get("/v1/admin/reports?kind=danger", headers=auth(t_user)).status_code == 403


# ---------------- Phase 10: failures ----------------

def test_route_engine_down_gives_clear_message_and_rest_still_works(conn, client, monkeypatch):
    from app import main
    monkeypatch.setattr(main.provider, "base_url", "http://127.0.0.1:9")
    r = client.post("/v1/routes", json={"origin": P, "destination": [77.62, 12.95], "mode": "walk"})
    assert r.status_code == 503 and "Saved places and the crowd map still work" in r.json()["detail"]
    _, token = make_user(conn, "m@example.test")
    assert client.post("/v1/markers", json={"name": "Home", "lon": P[0], "lat": P[1]}, headers=auth(token)).status_code == 200
    assert client.get("/v1/crowd?bbox=77.5,12.9,77.7,13.0").status_code == 200


def test_database_down_routes_still_shown_as_white(conn, client, monkeypatch):
    from app import main
    from app.services import routes
    if not main.provider.healthy():
        pytest.skip("GraphHopper not running")
    rs = client.post("/v1/routes", json={"origin": P, "destination": [77.6271, 12.9352], "mode": "walk"}).json()
    monkeypatch.setattr(main.db, "connection", lambda: (_ for _ in ()).throw(psycopg.OperationalError("down")))
    out = client.get(f"/v1/routes/{rs['id']}/scores").json()
    assert all(s["level"] == "WHITE" for s in out["scores"]) and "unavailable" in out["note"]


def test_a_new_session_per_tab_is_independent(conn, client):
    _, token = make_user(conn, "tabs@example.test")
    second = client.post("/v1/auth/session", headers=auth(token)).json()["token"]
    assert second != token and client.get("/v1/me", headers=auth(second)).status_code == 200
    client.post("/v1/auth/signout", headers=auth(second))
    assert client.get("/v1/me", headers=auth(second)).status_code == 401
    assert client.get("/v1/me", headers=auth(token)).status_code == 200      # the other tab stays signed in
    assert client.post("/v1/auth/session").status_code == 401                # needs a valid session
