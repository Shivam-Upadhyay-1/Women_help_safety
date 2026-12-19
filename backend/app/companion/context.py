"""Live status for the companion: what is true right now, read from Haven's own data (never guessed).

SOS state and who has been told, the user's position, the crowd level there, nearby places to wait,
the trip in progress, live sharing and the trusted circle.
"""
from __future__ import annotations

from datetime import datetime

from ..geo import CITY_TZ, crowd_cell, is_night, now_local
from ..services import alerts, places, sharing
from ..settings import SETTINGS


def _position(conn, user: dict, lon: float | None, lat: float | None, accuracy: float | None) -> dict | None:
    if lon is not None and lat is not None:
        return {"lon": lon, "lat": lat, "accuracy_m": accuracy, "source": "phone now"}
    r = conn.execute("""SELECT ST_X(ST_Transform(geom, 4326)) AS lon, ST_Y(ST_Transform(geom, 4326)) AS lat,
                               accuracy_m, extract(epoch FROM now() - updated_at)::int AS age_s
                        FROM live_positions WHERE user_id = %s""", (user["id"],)).fetchone()
    if r:
        return {"lon": r["lon"], "lat": r["lat"], "accuracy_m": r["accuracy_m"], "source": f"last shared {r['age_s']} s ago"}
    return None


def live_state(conn, user: dict, lon: float | None = None, lat: float | None = None, accuracy: float | None = None,
               places_k: int = 3, gateway_online: bool = False) -> dict:
    when = now_local()
    st: dict = {"time": when.strftime("%I:%M %p").lstrip("0"), "night": is_night(when)}
    contacts = conn.execute("""SELECT c.name, c.relation, c.phone IS NOT NULL AS has_phone, (u.id IS NOT NULL) AS has_account
                               FROM contacts c LEFT JOIN users u ON u.email = c.email
                               WHERE c.owner_id = %s ORDER BY c.id""", (user["id"],)).fetchall()
    st["circle"] = {"total": len(contacts), "with_phone": sum(c["has_phone"] for c in contacts),
                    "with_account": sum(c["has_account"] for c in contacts),
                    "names": [c["name"] + (f" ({c['relation']})" if c["relation"] else "") for c in contacts][:6]}

    ev = alerts.active_sos(conn, user["id"])
    if ev:
        status = alerts.sos_status(conn, user, ev["id"], gateway_online)
        started = ev["started_at"].astimezone(CITY_TZ)
        st["sos"] = {"id": ev["id"], "started": started.strftime("%I:%M %p").lstrip("0"),
                     "minutes": max(0, int((datetime.now(CITY_TZ) - started).total_seconds() // 60)),
                     "email_mode": status["email_mode"], "gateway": status["gateway"],
                     "told": [{"name": p["name"], "sms": p["sms"], "call": p["call"], "has_phone": p["has_phone"]}
                              for p in status["contacts"]]}
    share = sharing.active_share(conn, user["id"])
    if share:
        n = conn.execute("SELECT count(*) AS n FROM share_viewers WHERE share_id = %s", (share["id"],)).fetchone()["n"]
        st["sharing"] = {"kind": share["kind"], "viewers": n, "with_route": share["route"] is not None}
    trip = conn.execute("""SELECT id, dest_name FROM trips WHERE user_id = %s AND ended_at IS NULL
                           AND started_at > now() - interval '12 hours' ORDER BY id DESC LIMIT 1""", (user["id"],)).fetchone()
    if trip:
        st["trip"] = {"id": trip["id"], "destination": trip["dest_name"]}

    pos = _position(conn, user, lon, lat, accuracy)
    st["position"] = pos
    if pos:
        cell = crowd_cell((pos["lon"], pos["lat"]))
        cr = conn.execute("SELECT level, reason FROM crowd_state WHERE cell = %s", (cell,)).fetchone()
        st["crowd_here"] = {"level": cr["level"], "reason": cr["reason"]} if cr else {"level": "unknown", "reason": "no recent reports"}
        if places_k:
            found = places.safe_places(conn, (pos["lon"], pos["lat"]))["places"][:places_k]
            st["places"] = [{"ref": f"P{i + 1}", "id": p["id"], "name": p["name"],
                             "kind": p["kind"].replace("shop:", "").replace("_", " "),
                             "distance_m": int(round(p["distance_m"], -1)), "label": p["label"],
                             "reasons": p["reasons"][:3], "lon": p["lon"], "lat": p["lat"]} for i, p in enumerate(found)]
    return st


def place_by_ref(state: dict, ref: str) -> dict | None:
    ref = (ref or "").strip().upper()
    for p in state.get("places") or []:
        if p["ref"] == ref or str(p["id"]) == ref or p["name"].upper() == ref:
            return p
    return None


def render_live(st: dict, sos_mode: bool) -> str:
    """LIVE STATUS block. In SOS mode it is the first and most detailed part of the context."""
    out = ["LIVE STATUS (from Haven's own data; the only facts you may state about the situation)",
           f"- Time: {st['time']}{' (night)' if st['night'] else ''}"]
    s = st.get("sos")
    if s:
        out.append(f"- SOS ACTIVE since {s['started']} ({s['minutes']} min).")
        email = "emails written to the test log only" if s["email_mode"] == "log" else "emails sent"
        told = []
        for p in s["told"]:
            bits = []
            if p["sms"]:
                bits.append("SMS " + {"ok": "sent", "queued": "waiting", "sending": "sending"}.get(p["sms"], p["sms"]))
            if p["call"]:
                bits.append("call " + {"ok": "started", "queued": "waiting", "sending": "dialling"}.get(p["call"], p["call"]))
            told.append(f"{p['name']} ({', '.join(bits) if bits else 'email only'})")
        out.append(f"- Trusted circle told: {'; '.join(told) if told else 'nobody (no contacts saved)'}; {email}.")
        gw = s["gateway"]
        out.append(f"- SMS/call phone: {'online' if gw['online'] else 'offline' if gw['enabled'] else 'not set up'}.")
    elif sos_mode:
        out.append("- No SOS alert is active.")
    sh = st.get("sharing")
    if sh:
        out.append(f"- Live location: shared with {sh['viewers']} in the app{', with the route' if sh['with_route'] else ''}.")
    elif sos_mode:
        out.append("- Live location: not shared.")
    if st.get("trip"):
        out.append(f"- Trip in progress to {st['trip']['destination'] or 'a destination'}.")
    pos = st.get("position")
    if pos:
        acc = f", accurate to {int(pos['accuracy_m'])} m" if pos.get("accuracy_m") else ""
        out.append(f"- Position: {pos['lat']:.5f}, {pos['lon']:.5f} ({pos['source']}{acc}).")
        cr = st.get("crowd_here")
        if cr:
            out.append(f"- Crowd here: {cr['level']} ({cr['reason']}).")
    else:
        out.append("- Position: unknown (location is off or not shared).")
    if st.get("places"):
        out.append("- Nearest places to wait (use the ref, e.g. P1, with navigate_to_place):")
        for p in st["places"]:
            out.append(f"  {p['ref']}: {p['name']} — {p['kind']}, {p['distance_m']} m, {p['label']}; {', '.join(p['reasons'])}")
    c = st["circle"]
    out.append(f"- Trusted circle: {c['total']} people ({c['with_phone']} with a phone for SMS/calls, "
               f"{c['with_account']} with a Haven account){': ' + ', '.join(c['names']) if c['names'] else ''}.")
    return "\n".join(out)


def render_live_brief(st: dict) -> str:
    """Normal mode: just enough to answer questions about the app and the situation."""
    bits = [f"Time: {st['time']}{' (night)' if st['night'] else ''}"]
    if st.get("sharing"):
        bits.append(f"sharing location with {st['sharing']['viewers']}")
    if st.get("trip"):
        bits.append(f"on a trip to {st['trip']['destination'] or 'a destination'}")
    if st.get("crowd_here") and st["crowd_here"]["level"] not in ("unknown",):
        bits.append(f"crowd here: {st['crowd_here']['level']}")
    c = st["circle"]
    bits.append(f"trusted circle: {c['total']} people")
    return "LIVE STATUS (brief): " + "; ".join(bits) + "."
