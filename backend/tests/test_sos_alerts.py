"""SOS alerts by SMS and call: worked examples A to G from the feature spec.

No real SMS or call is ever sent: the "phone" here is a fake WebSocket client inside the test.
"""
import hashlib
import hmac
import logging
import time
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import db, gateway
from app import settings as S
from app.geo import CITY_TZ
from app.main import _hits, app
from app.services import alerts
from app.services.sharing import ShareError
from .helpers import make_user

TOKEN = "test-gateway-token-not-real"
P = (77.6412, 12.9716)


@pytest.fixture
def gw(monkeypatch):
    """Gateway on, with short timings so the tests run in seconds."""
    monkeypatch.setattr(S, "GATEWAY_TOKEN", TOKEN)
    for k, v in {"call_gap_seconds": 2, "sms_gap_seconds": 0.05, "reply_timeout_seconds": 1, "call_rounds": 1,
                 "job_expiry_seconds": 600, "ping_seconds": 30, "offline_after_seconds": 30}.items():
        monkeypatch.setitem(S.SETTINGS["sos_gateway"], k, v)
    monkeypatch.setattr(gateway, "TICK_SECONDS", 0.05)
    monkeypatch.setattr(gateway, "_last_call_started", None)
    yield
    gateway.link.ws = None


@pytest.fixture
def client(conn, db_url):
    db.close_pool()
    db.init_pool(db_url)
    _hits.clear()          # the SOS rate limit (5 per 10 minutes) must not carry over between tests
    with TestClient(app) as c:
        yield c
    db.close_pool()


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def three_contacts(client, token):
    for name, email, phone in (("Lakshmi", "lakshmi@example.test", "98765 43210"),
                               ("Priya", "priya@example.test", "+91-91234-56789"),
                               ("Arjun", "arjun@example.test", "")):
        r = client.post("/v1/contacts", json={"name": name, "email": email, "relation": "Family", "phone": phone},
                        headers=auth(token))
        assert r.status_code == 200, r.text


def jobs(conn, sos_id=None):
    q = "SELECT j.*, c.name FROM sos_jobs j LEFT JOIN contacts c ON c.id = j.contact_id"
    args = ()
    if sos_id is not None:
        q += " WHERE j.sos_id = %s"
        args = (sos_id,)
    return conn.execute(q + " ORDER BY j.sos_id, j.seq", args).fetchall()


def wait_for(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError("condition not met in time")


def phone_jobs(ws, n, reply="ok"):
    """Act as the phone: take n job messages, reply to each, return (time, message) pairs."""
    got = []
    while len(got) < n:
        m = ws.receive_json()
        if m.get("type") != "job":
            continue
        got.append((time.monotonic(), m))
        if reply:
            ws.send_json({"type": "result", "job": m["job"], "result": reply})
    return got


# ---------------------------------------------------------------- Test A: phone numbers
@pytest.mark.parametrize("raw,expected", [
    ("9876543210", "+919876543210"), ("+91 98765-43210", "+919876543210"), ("09876543210", "+919876543210"),
    ("919876543210", "+919876543210"), ("+91 98765 43210", "+919876543210"), ("(+91) 98765 43210", "+919876543210"),
])
def test_a_phone_numbers_accepted(raw, expected):
    assert alerts.normalise_phone(raw) == expected


@pytest.mark.parametrize("raw", ["5876543210", "98765", "+14155550100", "98765432101", "abcdefghij", ""])
def test_a_phone_numbers_refused(raw):
    with pytest.raises(ShareError, match="Enter a 10-digit Indian mobile number."):
        alerts.normalise_phone(raw)


def test_mask_phone_keeps_last_four_only():
    assert alerts.mask_phone("+919876543210") == "+91******3210"


def test_contacts_phone_is_optional_and_unique_per_user(conn, client):
    _, token = make_user(conn, "owner@example.test")
    three_contacts(client, token)
    listed = client.get("/v1/contacts", headers=auth(token)).json()["contacts"]
    assert [c["phone"] for c in listed] == ["+919876543210", "+919123456789", None]
    r = client.post("/v1/contacts", json={"name": "Dup", "email": "dup@example.test", "phone": "9876543210"},
                    headers=auth(token))
    assert r.status_code == 400 and "already saved" in r.json()["detail"]
    r = client.post("/v1/contacts", json={"name": "Bad", "email": "bad@example.test", "phone": "12345"}, headers=auth(token))
    assert r.status_code == 400 and r.json()["detail"] == "Enter a 10-digit Indian mobile number."
    assert conn.execute("SELECT count(*) AS n FROM contacts WHERE email = 'bad@example.test'").fetchone()["n"] == 0
    # Another user may save the same number.
    _, t2 = make_user(conn, "other@example.test")
    assert client.post("/v1/contacts", json={"name": "L", "email": "l2@example.test", "phone": "9876543210"},
                       headers=auth(t2)).status_code == 200


# ---------------------------------------------------------------- Test B: queueing
def test_b_queueing_order_and_counts(conn, client, gw):
    _, token = make_user(conn, "riya@example.test", name="Riya")
    three_contacts(client, token)
    r = client.post("/v1/sos", json={"lon": P[0], "lat": P[1]}, headers=auth(token)).json()
    assert (r["emailed"], r["sms_queued"], r["calls_queued"], r["no_phone"]) == (3, 2, 2, 1)
    assert r["gateway_online"] is False and r["email_mode"] == "log"
    order = [(j["kind"], j["name"]) for j in jobs(conn, r["sos_id"])]
    assert order == [("sms", "Lakshmi"), ("sms", "Priya"), ("call", "Lakshmi"), ("call", "Priya")]


def test_b_second_sos_while_active_queues_nothing(conn, client, gw):
    _, token = make_user(conn, "riya@example.test", name="Riya")
    three_contacts(client, token)
    first = client.post("/v1/sos", json={}, headers=auth(token)).json()
    second = client.post("/v1/sos", json={}, headers=auth(token)).json()
    assert second["sos_id"] == first["sos_id"]
    assert (second["sms_queued"], second["calls_queued"]) == (0, 0)
    assert len(jobs(conn)) == 4
    assert client.get("/v1/sos/active", headers=auth(token)).json()["sos_id"] == first["sos_id"]


def test_numbers_never_come_from_the_request(conn, client, gw):
    _, token = make_user(conn, "riya@example.test", name="Riya")
    three_contacts(client, token)
    r = client.post("/v1/sos", json={"lon": P[0], "lat": P[1], "to": "+919999999999", "phone": "9999999999"},
                    headers=auth(token))
    assert r.status_code == 200
    assert {j["to_phone"] for j in jobs(conn)} == {"+919876543210", "+919123456789"}


def test_no_token_means_no_jobs_but_email_still_goes(conn, client, monkeypatch):
    monkeypatch.setattr(S, "GATEWAY_TOKEN", "")
    _, token = make_user(conn, "riya@example.test", name="Riya")
    three_contacts(client, token)
    r = client.post("/v1/sos", json={}, headers=auth(token)).json()
    assert (r["sms_queued"], r["calls_queued"], r["gateway_online"], r["emailed"]) == (0, 0, False, 3)
    assert jobs(conn) == []


# ---------------------------------------------------------------- Test G: SMS text and length
def test_g_sms_text_format_and_length():
    at = datetime(2026, 12, 13, 21, 42, tzinfo=CITY_TZ)
    text = alerts.sms_text({"name": "Riya"}, 77.6412, 12.9716, at)
    assert text == ("SOS from Riya via Haven at 9:42 PM. Location: https://osm.org/?mlat=12.97160&mlon=77.64120 "
                    "Call them now. If no answer, call 112.")
    assert alerts.sms_text({"name": "Riya"}, None, None, at) == (
        "SOS from Riya via Haven at 9:42 PM. Location not available. Call them now. If no answer, call 112.")
    long = alerts.sms_text({"name": "A" * 40}, 77.6412, 12.9716, at)
    assert len(long) <= 160 and "https://osm.org/?mlat=12.97160&mlon=77.64120" in long and "112" in long
    assert alerts.safe_text({"name": "Riya"}, datetime(2026, 12, 13, 21, 58, tzinfo=CITY_TZ)) == \
        "Riya ended the Haven SOS alert at 9:58 PM and says they are safe."
    # Plain ASCII only: a name in another script falls back to the email name.
    assert alerts.sms_text({"name": "रिया", "email": "riya@example.test"}, None, None, at).startswith("SOS from riya ")


def test_g_short_limit_drops_name_then_via_but_never_location_or_112(monkeypatch):
    monkeypatch.setitem(S.SETTINGS["sos_gateway"], "sms_max_chars", 120)
    text = alerts.sms_text({"name": "Riya Sharma"}, 77.6412, 12.9716, datetime(2026, 12, 13, 21, 42, tzinfo=CITY_TZ))
    assert len(text) <= 120 and "via Haven" not in text
    assert "https://osm.org/?mlat=12.97160&mlon=77.64120" in text and "112" in text


# ---------------------------------------------------------------- Test C: timing with a fake phone
def test_c_sms_first_then_calls_with_a_gap(conn, client, gw):
    _, token = make_user(conn, "riya@example.test", name="Riya")
    three_contacts(client, token)
    with client.websocket_connect(f"/v1/gateway/ws?token={TOKEN}") as ws:
        ws.send_json({"type": "hello", "device": "fake-phone", "version": 1})
        status = wait_for(lambda: client.get("/v1/gateway/status", headers=auth(token)).json()["online"] or None)
        assert status
        t0 = time.monotonic()
        r = client.post("/v1/sos", json={"lon": P[0], "lat": P[1]}, headers=auth(token)).json()
        assert r["gateway_online"] is True
        got = phone_jobs(ws, 4)
    kinds = [(m["action"], m["to"]) for _, m in got]
    assert kinds == [("sms", "+919876543210"), ("sms", "+919123456789"),
                     ("call", "+919876543210"), ("call", "+919123456789")]
    assert got[1][0] - t0 < 5                                   # both SMS within 5 s
    assert "text" in got[0][1] and "text" not in got[2][1]      # calls carry no text
    assert got[3][0] - got[2][0] >= 2 - 0.1                     # second call waits call_gap_seconds
    wait_for(lambda: all(j["status"] == "ok" for j in jobs(conn)))
    s = client.get(f"/v1/sos/{r['sos_id']}", headers=auth(token)).json()
    assert [(c["name"], c["sms"], c["call"]) for c in s["contacts"]] == [
        ("Lakshmi", "ok", "ok"), ("Priya", "ok", "ok"), ("Arjun", None, None)]
    assert "phone" not in str(s).replace("has_phone", "")       # no numbers in the status


# ---------------------------------------------------------------- Test D: ending the alert
def test_d_end_alert_cancels_calls_and_sends_safe_now(conn, client, gw, monkeypatch):
    monkeypatch.setitem(S.SETTINGS["sos_gateway"], "call_gap_seconds", 60)   # call Priya stays queued
    _, token = make_user(conn, "riya@example.test", name="Riya")
    three_contacts(client, token)
    with client.websocket_connect(f"/v1/gateway/ws?token={TOKEN}") as ws:
        ws.send_json({"type": "hello", "device": "fake-phone", "version": 1})
        wait_for(lambda: gateway.link.online)
        r = client.post("/v1/sos", json={"lon": P[0], "lat": P[1]}, headers=auth(token)).json()
        phone_jobs(ws, 3)                                         # 2 SMS + call Lakshmi
        wait_for(lambda: sum(j["status"] == "ok" for j in jobs(conn)) == 3)
        end = client.post(f"/v1/sos/{r['sos_id']}/end", headers=auth(token)).json()
        assert (end["cancelled"], end["safe_sms_queued"], end["emailed"]) == (1, 2, 3)
        safe = phone_jobs(ws, 2)
    assert [m["action"] for _, m in safe] == ["sms", "sms"]
    assert all("says they are safe" in m["text"] for _, m in safe)
    by = {(j["kind"], j["name"]): j["status"] for j in jobs(conn)}
    assert by[("call", "Priya")] == "cancelled"
    wait_for(lambda: all(j["status"] == "ok" for j in jobs(conn) if j["kind"] == "safe_sms"))
    again = client.post(f"/v1/sos/{r['sos_id']}/end", headers=auth(token))
    assert again.status_code == 200 and again.json()["changed"] is False
    assert client.get("/v1/sos/active", headers=auth(token)).json()["sos_id"] is None


# ---------------------------------------------------------------- Test E: phone offline
def test_e_phone_offline_jobs_expire_email_still_sent(conn, client, gw, monkeypatch):
    monkeypatch.setitem(S.SETTINGS["sos_gateway"], "job_expiry_seconds", 1)
    _, token = make_user(conn, "riya@example.test", name="Riya")
    three_contacts(client, token)
    r = client.post("/v1/sos", json={}, headers=auth(token)).json()
    assert r["gateway_online"] is False and r["emailed"] == 3
    assert [j["status"] for j in jobs(conn)] == ["queued"] * 4
    wait_for(lambda: all(j["status"] == "expired" for j in jobs(conn)), timeout=8)
    assert conn.execute("SELECT count(*) AS n FROM email_log").fetchone()["n"] == 3


def test_phone_silent_during_a_job_gives_error_and_no_retry(conn, client, gw):
    _, token = make_user(conn, "riya@example.test", name="Riya")
    client.post("/v1/contacts", json={"name": "L", "email": "l@example.test", "phone": "9876543210"}, headers=auth(token))
    with client.websocket_connect(f"/v1/gateway/ws?token={TOKEN}") as ws:
        ws.send_json({"type": "hello", "device": "fake-phone", "version": 1})
        wait_for(lambda: gateway.link.online)
        client.post("/v1/sos", json={}, headers=auth(token))
        first = phone_jobs(ws, 1, reply=None)[0][1]              # take the SMS, never answer
    wait_for(lambda: next(j for j in jobs(conn) if j["id"] == first["job"])["status"] == "error", timeout=8)
    j = next(j for j in jobs(conn) if j["id"] == first["job"])
    assert j["error"] == "error: no reply"
    time.sleep(0.5)
    assert next(j for j in jobs(conn) if j["id"] == first["job"])["status"] == "error"   # not retried


def test_restart_marks_sending_jobs_as_errors(conn, client, gw):
    _, token = make_user(conn, "riya@example.test", name="Riya")
    three_contacts(client, token)
    r = client.post("/v1/sos", json={}, headers=auth(token)).json()
    conn.execute("UPDATE sos_jobs SET status = 'sending' WHERE sos_id = %s AND seq = 1", (r["sos_id"],))
    gateway.recover_after_restart()
    j = jobs(conn, r["sos_id"])
    assert (j[0]["status"], j[0]["error"]) == ("error", "error: backend restarted")
    assert {x["status"] for x in j[1:]} == {"queued"}


# ---------------------------------------------------------------- Test F: security
def test_f_wrong_or_empty_token_is_refused(client, gw, monkeypatch):
    with pytest.raises(WebSocketDisconnect) as e:
        with client.websocket_connect("/v1/gateway/ws?token=wrong") as ws:
            ws.receive_text()
    assert e.value.code == 4401
    monkeypatch.setattr(S, "GATEWAY_TOKEN", "")
    for t in ("", "anything"):
        with pytest.raises(WebSocketDisconnect) as e:
            with client.websocket_connect(f"/v1/gateway/ws?token={t}") as ws:
                ws.receive_text()
        assert e.value.code == 4401


def test_f_other_users_get_404(conn, client, gw):
    _, token = make_user(conn, "riya@example.test", name="Riya")
    _, other = make_user(conn, "stranger@example.test")
    three_contacts(client, token)
    sos_id = client.post("/v1/sos", json={}, headers=auth(token)).json()["sos_id"]
    assert client.get(f"/v1/sos/{sos_id}", headers=auth(other)).status_code == 404
    assert client.post(f"/v1/sos/{sos_id}/end", headers=auth(other)).status_code == 404
    assert client.get(f"/v1/sos/{sos_id}").status_code == 401
    assert client.get("/v1/gateway/status").status_code == 401


def test_gateway_status_and_hello_never_reveal_the_token(conn, client, gw):
    _, token = make_user(conn, "riya@example.test")
    status = client.get("/v1/gateway/status", headers=auth(token)).json()
    assert set(status) == {"enabled", "online", "last_seen", "queued"} and TOKEN not in str(status)
    nonce = "ab" * 16
    h = client.get("/v1/gateway/hello", params={"nonce": nonce}).json()
    expected = hmac.new(TOKEN.encode(), f"hello:{nonce}:{h['host']}:{h['port']}".encode(), hashlib.sha256).hexdigest()
    assert h["sig"] == expected and TOKEN not in str(h)
    assert client.get("/v1/gateway/hello", params={"nonce": "not-hex"}).status_code == 422


def test_logs_show_masked_numbers_only(conn, client, gw, caplog):
    caplog.set_level(logging.INFO, logger="haven")
    _, token = make_user(conn, "riya@example.test", name="Riya")
    three_contacts(client, token)
    with client.websocket_connect(f"/v1/gateway/ws?token={TOKEN}") as ws:
        ws.send_json({"type": "hello", "device": "fake-phone", "version": 1})
        wait_for(lambda: gateway.link.online)
        client.post("/v1/sos", json={}, headers=auth(token))
        phone_jobs(ws, 2)
        wait_for(lambda: sum(j["status"] == "ok" for j in jobs(conn)) == 2)
    text = caplog.text
    assert "+91******3210" in text
    assert "9876543210" not in text and "9123456789" not in text and TOKEN not in text


def test_deleting_the_user_deletes_alerts_and_jobs(conn, client, gw):
    user, token = make_user(conn, "riya@example.test", name="Riya")
    three_contacts(client, token)
    client.post("/v1/sos", json={}, headers=auth(token))
    conn.execute("DELETE FROM users WHERE id = %s", (user["id"],))
    assert conn.execute("SELECT count(*) AS n FROM sos_events").fetchone()["n"] == 0
    assert conn.execute("SELECT count(*) AS n FROM sos_jobs").fetchone()["n"] == 0
