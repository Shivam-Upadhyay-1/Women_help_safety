"""SOS alerts by SMS and phone call through the gateway phone (see gateway_phone/README.md).

The backend decides everything: who is texted or called, with what text, in which order.
Numbers come only from the alerting user's own saved contacts, never from a request.
"""
import re
import unicodedata
from datetime import datetime

from .. import settings as S
from ..geo import CITY_TZ
from .accounts import send_email
from .sharing import ShareError

PHONE_ERROR = "Enter a 10-digit Indian mobile number."
_PHONE = re.compile(r"(?:\+91|91|0)?([6-9]\d{9})")


def cfg() -> dict:
    return S.SETTINGS["sos_gateway"]


def gateway_enabled() -> bool:
    return bool(S.GATEWAY_TOKEN)


# ---------------- phone numbers (section 3) ----------------

def normalise_phone(text: str) -> str:
    raw = re.sub(r"[\s\-()]", "", text or "")
    m = _PHONE.fullmatch(raw)
    if not m:
        raise ShareError(PHONE_ERROR)
    return "+91" + m.group(1)


def mask_phone(phone: str | None) -> str:
    """For logs only: +91******3210."""
    if not phone:
        return "-"
    return phone[:3] + "*" * max(0, len(phone) - 7) + phone[-4:]


# ---------------- message text (section 8) ----------------

def _ascii(text: str) -> str:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", t).strip()


def display_name(user: dict) -> str:
    name = _ascii(user.get("name") or "") or _ascii((user.get("email") or "").split("@")[0])
    return name or "A Haven user"


def _clock(now: datetime) -> str:
    return now.astimezone(CITY_TZ).strftime("%I:%M %p").lstrip("0")


def sms_text(user: dict, lon: float | None, lat: float | None, now: datetime) -> str:
    c = cfg()
    name = display_name(user)[: c["name_max_chars"]].strip()
    where = (f"Location: https://osm.org/?mlat={lat:.5f}&mlon={lon:.5f}"
             if lon is not None and lat is not None else "Location not available.")
    tail = f"at {_clock(now)}. {where} Call them now. If no answer, call 112."
    # Too long: shorten the name first, then drop "via Haven". Never drop the location or 112.
    for via in (" via Haven", ""):
        for n in range(len(name), 0, -1):
            text = f"SOS from {name[:n].strip()}{via} {tail}"
            if len(text) <= c["sms_max_chars"]:
                return text
    return f"SOS {tail}"[: c["sms_max_chars"]]


def safe_text(user: dict, now: datetime) -> str:
    c = cfg()
    name = display_name(user)[: c["name_max_chars"]].strip()
    return f"{name} ended the Haven SOS alert at {_clock(now)} and says they are safe."[: c["sms_max_chars"]]


# ---------------- queueing on SOS (section 4) ----------------

def active_sos(conn, user_id: int) -> dict | None:
    return conn.execute("SELECT * FROM sos_events WHERE user_id = %s AND status = 'active' ORDER BY id DESC LIMIT 1",
                        (user_id,)).fetchone()


def queue_sos(conn, user: dict, lon: float | None, lat: float | None) -> dict:
    existing = active_sos(conn, user["id"])
    if existing:
        return {"sos_id": existing["id"], "sms_queued": 0, "calls_queued": 0, "no_phone": 0, "already_active": True}
    ev = conn.execute("INSERT INTO sos_events (user_id, lon, lat) VALUES (%s, %s, %s) RETURNING id, started_at",
                      (user["id"], lon, lat)).fetchone()
    contacts = conn.execute("SELECT id, phone FROM contacts WHERE owner_id = %s ORDER BY id", (user["id"],)).fetchall()
    with_phone = [c for c in contacts if c["phone"]]
    out = {"sos_id": ev["id"], "sms_queued": 0, "calls_queued": 0,
           "no_phone": len(contacts) - len(with_phone), "already_active": False}
    if not gateway_enabled() or not with_phone:
        return out
    body = sms_text(user, lon, lat, ev["started_at"])
    rows, seq = [], 0
    for c in with_phone:
        seq += 1
        rows.append((ev["id"], c["id"], "sms", seq, c["phone"], body))
    for _ in range(max(1, int(cfg()["call_rounds"]))):
        for c in with_phone:
            seq += 1
            rows.append((ev["id"], c["id"], "call", seq, c["phone"], None))
    with conn.cursor() as cur:
        cur.executemany("""INSERT INTO sos_jobs (sos_id, contact_id, kind, seq, to_phone, body)
                           VALUES (%s, %s, %s, %s, %s, %s)""", rows)
    out["sms_queued"] = len(with_phone)
    out["calls_queued"] = len(rows) - len(with_phone)
    return out


# ---------------- status (section 11) ----------------

def _own_event(conn, user: dict, sos_id: int) -> dict | None:
    return conn.execute("SELECT * FROM sos_events WHERE id = %s AND user_id = %s", (sos_id, user["id"])).fetchone()


def sos_status(conn, user: dict, sos_id: int, gateway_online: bool) -> dict | None:
    ev = _own_event(conn, user, sos_id)
    if not ev:
        return None
    contacts = conn.execute("SELECT id, name, relation, phone FROM contacts WHERE owner_id = %s ORDER BY id",
                            (user["id"],)).fetchall()
    # Latest job of each kind for each contact (the highest seq is the newest).
    jobs = conn.execute("""SELECT DISTINCT ON (contact_id, kind) contact_id, kind, status, error
                           FROM sos_jobs WHERE sos_id = %s AND contact_id IS NOT NULL
                           ORDER BY contact_id, kind, seq DESC""", (sos_id,)).fetchall()
    by = {(j["contact_id"], j["kind"]): j for j in jobs}
    people = []
    for c in contacts:
        people.append({
            "name": c["name"], "relation": c["relation"], "has_phone": bool(c["phone"]),
            "sms": (by.get((c["id"], "sms")) or {}).get("status"),
            "call": (by.get((c["id"], "call")) or {}).get("status"),
            "safe_sms": (by.get((c["id"], "safe_sms")) or {}).get("status"),
        })
    return {"id": ev["id"], "status": ev["status"], "started_at": ev["started_at"].isoformat(),
            "ended_at": ev["ended_at"].isoformat() if ev["ended_at"] else None,
            "email_mode": S.EMAIL_MODE,
            "gateway": {"enabled": gateway_enabled(), "online": gateway_online},
            "contacts": people}


# ---------------- ending the alert (section 7) ----------------

def end_sos(conn, user: dict, sos_id: int) -> dict | None:
    ev = _own_event(conn, user, sos_id)
    if not ev:
        return None
    if ev["status"] == "ended":
        return {"id": sos_id, "status": "ended", "changed": False, "cancelled": 0, "safe_sms_queued": 0, "emailed": 0}
    ended = conn.execute("UPDATE sos_events SET status = 'ended', ended_at = now() WHERE id = %s RETURNING ended_at",
                         (sos_id,)).fetchone()["ended_at"]
    cancelled = conn.execute("""UPDATE sos_jobs SET status = 'cancelled', done_at = now()
                                WHERE sos_id = %s AND status = 'queued' RETURNING id""", (sos_id,)).fetchall()
    text = safe_text(user, ended)
    sent_ok = conn.execute("""SELECT DISTINCT ON (to_phone) contact_id, to_phone FROM sos_jobs
                              WHERE sos_id = %s AND kind = 'sms' AND status = 'ok' ORDER BY to_phone, seq""",
                           (sos_id,)).fetchall()
    queued = 0
    if sent_ok and gateway_enabled():
        seq = conn.execute("SELECT coalesce(max(seq), 0) AS m FROM sos_jobs WHERE sos_id = %s", (sos_id,)).fetchone()["m"]
        with conn.cursor() as cur:
            cur.executemany("""INSERT INTO sos_jobs (sos_id, contact_id, kind, seq, to_phone, body)
                               VALUES (%s, %s, 'safe_sms', %s, %s, %s)""",
                            [(sos_id, r["contact_id"], seq + i + 1, r["to_phone"], text) for i, r in enumerate(sent_ok)])
        queued = len(sent_ok)
    emails = conn.execute("SELECT email FROM contacts WHERE owner_id = %s ORDER BY id", (user["id"],)).fetchall()
    for e in emails:
        send_email(conn, e["email"], f"{display_name(user)} is safe now", text)
    return {"id": sos_id, "status": "ended", "changed": True, "cancelled": len(cancelled),
            "safe_sms_queued": queued, "emailed": len(emails)}


def queue_calls(conn, user: dict, sos_id: int) -> dict:
    """Another round of calls to every contact with a phone, during an active SOS (asked for by the user)."""
    ev = _own_event(conn, user, sos_id)
    if not ev or ev["status"] != "active":
        return {"calls_queued": 0, "error": "No active SOS alert."}
    if not gateway_enabled():
        return {"calls_queued": 0, "error": "Automatic calls are not set up on this server."}
    contacts = conn.execute("SELECT id, phone FROM contacts WHERE owner_id = %s AND phone IS NOT NULL ORDER BY id",
                            (user["id"],)).fetchall()
    if not contacts:
        return {"calls_queued": 0, "error": "Nobody in your trusted circle has a phone number saved."}
    seq = conn.execute("SELECT coalesce(max(seq), 0) AS m FROM sos_jobs WHERE sos_id = %s", (sos_id,)).fetchone()["m"]
    with conn.cursor() as cur:
        cur.executemany("""INSERT INTO sos_jobs (sos_id, contact_id, kind, seq, to_phone) VALUES (%s, %s, 'call', %s, %s)""",
                        [(sos_id, c["id"], seq + i + 1, c["phone"]) for i, c in enumerate(contacts)])
    return {"calls_queued": len(contacts)}
