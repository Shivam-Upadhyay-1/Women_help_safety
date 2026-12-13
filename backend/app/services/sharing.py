"""Contacts, live location sharing and SOS (Phase 9, working doc section 12).

Who may see a position is decided inside the database query itself
(share_viewers), so calling the API directly gives nothing to anyone
who is not approved.
"""
import json

import psycopg

from ..geo import crowd_cell
from ..settings import SETTINGS
from .accounts import AuthError, normalise_email, send_email

SRID = SETTINGS["city"]["metric_srid"]


class ShareError(Exception):
    pass


def _pt(lon, lat) -> str:
    return f"ST_Transform(ST_SetSRID(ST_MakePoint({float(lon)}, {float(lat)}), 4326), {SRID})"


def _coords(geojson: str | None) -> list:
    if not geojson:
        return []
    g = json.loads(geojson)
    return g["coordinates"] if g["type"] == "LineString" else [g["coordinates"]]


def _geo(col: str) -> str:
    return f"ST_AsGeoJSON(ST_Transform({col}, 4326), 6)"


def map_link(lon: float, lat: float) -> str:
    return f"https://www.openstreetmap.org/?mlat={lat:.6f}&mlon={lon:.6f}#map=17/{lat:.6f}/{lon:.6f}"


# ---------------- contacts (trusted circle, email only) ----------------

def list_contacts(conn, user: dict) -> list[dict]:
    rows = conn.execute("""SELECT c.id, c.name, c.email, c.relation, c.phone, (u.id IS NOT NULL) AS has_account
                           FROM contacts c LEFT JOIN users u ON u.email = c.email
                           WHERE c.owner_id = %s ORDER BY c.id""", (user["id"],)).fetchall()
    return rows


def add_contact(conn, user: dict, name: str, email: str, relation: str | None, phone: str | None = None) -> dict:
    from .alerts import normalise_phone   # alerts imports this module
    try:
        email = normalise_email(email)
    except AuthError as e:
        raise ShareError(str(e))
    if email == user["email"]:
        raise ShareError("You cannot add yourself.")
    if not (name or "").strip():
        raise ShareError("Enter a name.")
    phone = normalise_phone(phone) if (phone or "").strip() else None
    try:
        # Same email again updates that contact, including its phone (empty means no phone).
        return conn.execute("""INSERT INTO contacts (owner_id, name, email, relation, phone) VALUES (%s, %s, %s, %s, %s)
                               ON CONFLICT (owner_id, email) DO UPDATE
                               SET name = EXCLUDED.name, relation = EXCLUDED.relation, phone = EXCLUDED.phone
                               RETURNING id, name, email, relation, phone""",
                            (user["id"], name.strip()[:80], email, relation, phone)).fetchone()
    except psycopg.errors.UniqueViolation:
        raise ShareError("This phone number is already saved for someone in your circle.")


def delete_contact(conn, user: dict, contact_id: int) -> list[int]:
    """Removing someone also takes away their view of this person's shares, running or after an SOS.
    Returns the viewer ids that lost access (to tell their open pages)."""
    gone = conn.execute("DELETE FROM contacts WHERE id = %s AND owner_id = %s RETURNING email",
                        (contact_id, user["id"])).fetchone()
    if not gone:
        return []
    return [r["viewer_id"] for r in conn.execute("""
        DELETE FROM share_viewers v USING shares s, users u
        WHERE v.share_id = s.id AND s.owner_id = %s AND v.viewer_id = u.id AND u.email = %s
        RETURNING v.viewer_id""", (user["id"], gone["email"])).fetchall()]


# ---------------- sharing ----------------

def active_share(conn, owner_id: int) -> dict | None:
    return conn.execute("""SELECT * FROM shares WHERE owner_id = %s AND stopped_at IS NULL AND ends_at > now()
                           ORDER BY id DESC LIMIT 1""", (owner_id,)).fetchone()


def _open_trip(conn, user_id: int, trip_id: int | None = None) -> dict | None:
    """The user's trip in progress (the given one, or the latest started in the last 12 hours)."""
    q = "SELECT * FROM trips WHERE user_id = %s AND ended_at IS NULL"
    args: list = [user_id]
    if trip_id is not None:
        q += " AND id = %s"
        args.append(trip_id)
    else:
        q += " AND started_at > now() - interval '12 hours'"
    return conn.execute(q + " ORDER BY id DESC LIMIT 1", args).fetchone()


def start_share(conn, user: dict, contact_ids: list[int], minutes: int | None, destination: dict | None,
                s: dict = SETTINGS, trip_id: int | None = None) -> dict:
    sh = s["sharing"]
    if not user["consent_location"]:
        raise ShareError("Please agree to location sharing first.")
    minutes = int(minutes or sh["default_minutes"])
    if not 1 <= minutes <= sh["max_minutes"]:
        raise ShareError(f"Sharing can last at most {sh['max_minutes'] // 60} hours.")
    contacts = conn.execute("SELECT id, name, email FROM contacts WHERE owner_id = %s AND id = ANY (%s)",
                            (user["id"], contact_ids)).fetchall()
    if not contacts:
        raise ShareError("Choose at least one person from your trusted circle.")
    running = active_share(conn, user["id"])
    if running and running["kind"] == "sos":
        raise ShareError("Your SOS alert is already sharing your location with your whole circle. "
                         "It stops when you press \"I'm safe\".")
    trip = _open_trip(conn, user["id"], trip_id) if trip_id is not None else None
    if trip_id is not None and not trip:
        raise ShareError("That trip has ended. Start a new trip, or share your location without a route.")
    stop_share(conn, user)
    if trip:
        share = conn.execute("""INSERT INTO shares (owner_id, ends_at, dest_name, destination, trip_id, route)
                                VALUES (%s, now() + make_interval(mins => %s), %s, %s, %s, %s) RETURNING *""",
                             (user["id"], minutes, trip["dest_name"], trip["destination"], trip["id"], trip["route"])).fetchone()
    else:
        dest_sql = _pt(destination["lon"], destination["lat"]) if destination else "NULL"
        share = conn.execute(f"""INSERT INTO shares (owner_id, ends_at, dest_name, destination)
                                 VALUES (%s, now() + make_interval(mins => %s), %s, {dest_sql}) RETURNING *""",
                             (user["id"], minutes, (destination or {}).get("name"))).fetchone()
    viewers = conn.execute("""INSERT INTO share_viewers (share_id, viewer_id)
                              SELECT %s, u.id FROM users u WHERE u.email = ANY (%s)
                              RETURNING viewer_id""", (share["id"], [c["email"] for c in contacts])).fetchall()
    pos = conn.execute("""SELECT ST_X(ST_Transform(geom, 4326)) AS lon, ST_Y(ST_Transform(geom, 4326)) AS lat
                          FROM live_positions WHERE user_id = %s""", (user["id"],)).fetchone()
    who = user["name"] or user["email"]
    for c in contacts:
        body = (f"{who} is sharing their location with you on Haven until "
                f"{share['ends_at'].astimezone().strftime('%I:%M %p').lstrip('0')}.\n")
        if pos:
            body += f"Last known location: {map_link(pos['lon'], pos['lat'])}\n"
        body += "Sign in to Haven with this email address to follow it live."
        send_email(conn, c["email"], f"{who} is sharing their location with you", body)
    for v in viewers:
        conn.execute("INSERT INTO notifications (user_id, kind, payload) VALUES (%s, 'share_started', %s::jsonb)",
                     (v["viewer_id"], f'{{"from": "{who}", "share_id": {share["id"]}}}'))
    return {"id": share["id"], "ends_at": share["ends_at"].isoformat(), "in_app_viewers": len(viewers),
            "emailed": len(contacts), "with_route": share["route"] is not None}


def stop_share(conn, user: dict, share_id: int | None = None) -> list[int]:
    """Stops sharing at once. Returns viewer ids to notify. Position is deleted."""
    q = "UPDATE shares SET stopped_at = now() WHERE owner_id = %s AND stopped_at IS NULL"
    args = [user["id"]]
    if share_id is not None:
        q += " AND id = %s"
        args.append(share_id)
    stopped = conn.execute(q + " RETURNING id", args).fetchall()
    for r in stopped:
        finalize_share(conn, r["id"])
    viewers = []
    if stopped:
        viewers = [r["viewer_id"] for r in conn.execute("SELECT viewer_id FROM share_viewers WHERE share_id = ANY (%s)",
                                                         ([r["id"] for r in stopped],)).fetchall()]
    if not active_share(conn, user["id"]):
        conn.execute("DELETE FROM live_positions WHERE user_id = %s", (user["id"],))
    return viewers


def finalize_share(conn, share_id: int, s: dict = SETTINGS) -> None:
    """When a share ends: the raw points become one simplified line (the record kept), then are deleted."""
    conn.execute("""UPDATE shares SET finalized = true, trail = coalesce((
                        SELECT CASE WHEN count(*) >= 2
                                    THEN ST_SimplifyPreserveTopology(ST_MakeLine(geom ORDER BY at, id), %s) END
                        FROM share_points WHERE share_id = %s), trail)
                    WHERE id = %s""", (s["sharing"]["trail_simplify_m"], share_id, share_id))
    conn.execute("DELETE FROM share_points WHERE share_id = %s", (share_id,))


def start_sos_share(conn, user: dict, sos_id: int, s: dict = SETTINGS) -> dict:
    """SOS: share live with every contact who has an account, with the trip's route if one is running.
    Started by the user's own SOS press, so it does not wait for the sharing consent prompt."""
    existing = conn.execute("""SELECT id FROM shares WHERE owner_id = %s AND sos_id = %s AND stopped_at IS NULL""",
                            (user["id"], sos_id)).fetchone()
    if existing:
        return {"id": existing["id"], "viewers": []}
    running = active_share(conn, user["id"])
    trip = _open_trip(conn, user["id"])
    share = conn.execute("""INSERT INTO shares (owner_id, kind, sos_id, ends_at, dest_name, destination, trip_id, route)
                            VALUES (%s, 'sos', %s, now() + make_interval(mins => %s), %s, %s, %s, %s) RETURNING id""",
                         (user["id"], sos_id, s["sharing"]["max_minutes"], trip and trip["dest_name"],
                          trip and trip["destination"], trip and trip["id"], trip and trip["route"])).fetchone()
    if running:
        # Carry on the path already being shared, so contacts see where she walked before pressing SOS.
        conn.execute("""INSERT INTO share_points (share_id, at, accuracy_m, geom)
                        SELECT %s, at, accuracy_m, geom FROM share_points WHERE share_id = %s""", (share["id"], running["id"]))
        stop_share(conn, user, running["id"])
    viewers = conn.execute("""INSERT INTO share_viewers (share_id, viewer_id)
                              SELECT %s, u.id FROM contacts c JOIN users u ON u.email = c.email
                              WHERE c.owner_id = %s ON CONFLICT DO NOTHING RETURNING viewer_id""",
                           (share["id"], user["id"])).fetchall()
    return {"id": share["id"], "viewers": [v["viewer_id"] for v in viewers], "with_route": bool(trip and trip["route"])}


def end_sos_share(conn, user: dict, sos_id: int) -> list[int]:
    row = conn.execute("SELECT id FROM shares WHERE owner_id = %s AND sos_id = %s AND stopped_at IS NULL",
                       (user["id"], sos_id)).fetchone()
    return stop_share(conn, user, row["id"]) if row else []


def update_position(conn, user: dict, lon: float, lat: float, accuracy: float | None, s: dict = SETTINGS) -> dict:
    stored = False
    share = active_share(conn, user["id"])
    if share:
        # Trail: only points accurate enough to draw a clean line.
        if accuracy is None or accuracy <= s["sharing"]["trail_max_accuracy_m"]:
            conn.execute(f"INSERT INTO share_points (share_id, accuracy_m, geom) VALUES (%s, %s, {_pt(lon, lat)})",
                         (share["id"], accuracy))
        conn.execute(f"""INSERT INTO live_positions (user_id, accuracy_m, updated_at, geom)
                         VALUES (%s, %s, now(), {_pt(lon, lat)})
                         ON CONFLICT (user_id) DO UPDATE SET accuracy_m = EXCLUDED.accuracy_m,
                           updated_at = now(), geom = EXCLUDED.geom""", (user["id"], accuracy))
        stored = True
    if user["consent_presence"]:
        conn.execute("""INSERT INTO presence (user_id, cell, seen_at) VALUES (%s, %s, now())
                        ON CONFLICT (user_id) DO UPDATE SET cell = EXCLUDED.cell, seen_at = now()""",
                     (user["id"], crowd_cell((lon, lat), s)))
    return {"shared": stored, "share_id": share["id"] if share else None}


def visible_to(conn, viewer: dict, s: dict = SETTINGS) -> list[dict]:
    """Active shares this person is approved to see. The permission check is in the query."""
    rows = conn.execute("""
        SELECT sh.id, sh.ends_at, sh.dest_name, coalesce(u.name, u.email) AS owner,
               ST_X(ST_Transform(sh.destination, 4326)) AS dest_lon, ST_Y(ST_Transform(sh.destination, 4326)) AS dest_lat,
               ST_X(ST_Transform(lp.geom, 4326)) AS lon, ST_Y(ST_Transform(lp.geom, 4326)) AS lat,
               lp.accuracy_m, lp.updated_at
        FROM shares sh
        JOIN share_viewers v ON v.share_id = sh.id AND v.viewer_id = %s
        JOIN users u ON u.id = sh.owner_id
        LEFT JOIN live_positions lp ON lp.user_id = sh.owner_id
        WHERE sh.stopped_at IS NULL AND sh.ends_at > now()""", (viewer["id"],)).fetchall()
    out = []
    for r in rows:
        stale = r["updated_at"] is None or (conn.execute("SELECT now() - %s::timestamptz > make_interval(secs => %s) AS st",
                                                         (r["updated_at"], s["sharing"]["stale_after_seconds"])).fetchone()["st"])
        out.append({**r, "ends_at": r["ends_at"].isoformat(),
                    "updated_at": r["updated_at"].isoformat() if r["updated_at"] else None, "stale": stale})
    return out


LIVE_TRAIL_FULL_POINTS = 500   # above this, viewers get a simplified line (a 24 h share is ~17,000 points)


def _live_trail(conn, share_id: int, s: dict = SETTINGS) -> list:
    n = conn.execute("SELECT count(*) AS n FROM share_points WHERE share_id = %s", (share_id,)).fetchone()["n"]
    if n <= LIVE_TRAIL_FULL_POINTS:
        return [_coords(p["g"])[0] for p in conn.execute(
            f"SELECT {_geo('geom')} AS g FROM share_points WHERE share_id = %s ORDER BY at, id", (share_id,)).fetchall()]
    line = conn.execute(f"""SELECT {_geo('ST_SimplifyPreserveTopology(ST_MakeLine(geom ORDER BY at, id), %s)')} AS g
                            FROM share_points WHERE share_id = %s""", (s["sharing"]["trail_simplify_m"], share_id)).fetchone()["g"]
    return _coords(line)


def live_for(conn, viewer: dict, s: dict = SETTINGS) -> list[dict]:
    """The Live page: shares this person may watch, with position, trail and planned route.
    Normal shares only while running; after an SOS, also for sos_viewers_days. Checked in the query."""
    sh = s["sharing"]
    rows = conn.execute(f"""
        SELECT sh.id, sh.kind, sh.sos_id, sh.created_at, sh.ends_at, sh.stopped_at, sh.dest_name,
               coalesce(u.name, u.email) AS owner, u.id AS owner_id,
               (sh.stopped_at IS NULL AND sh.ends_at > now()) AS active,
               {_geo('sh.destination')} AS dest, {_geo('sh.route')} AS route, {_geo('sh.trail')} AS trail,
               {_geo('lp.geom')} AS pos, lp.accuracy_m, lp.updated_at,
               (lp.updated_at IS NULL OR now() - lp.updated_at > make_interval(secs => %(stale)s)) AS stale
        FROM shares sh
        JOIN share_viewers v ON v.share_id = sh.id AND v.viewer_id = %(viewer)s
        JOIN users u ON u.id = sh.owner_id
        LEFT JOIN live_positions lp ON lp.user_id = sh.owner_id AND sh.stopped_at IS NULL AND sh.ends_at > now()
        WHERE (sh.stopped_at IS NULL AND sh.ends_at > now())
           OR (sh.kind = 'sos' AND coalesce(sh.stopped_at, sh.ends_at) > now() - make_interval(days => %(sos_days)s))
        ORDER BY (sh.kind = 'sos') DESC, (sh.stopped_at IS NULL AND sh.ends_at > now()) DESC, sh.created_at DESC""",
        {"viewer": viewer["id"], "stale": sh["stale_after_seconds"], "sos_days": sh["sos_viewers_days"]}).fetchall()
    out = []
    for r in rows:
        if r["active"]:
            trail = _live_trail(conn, r["id"], s)
        else:
            trail = _coords(r["trail"])
        pos = _coords(r["pos"])
        dest = _coords(r["dest"])
        out.append({
            "id": r["id"], "kind": r["kind"], "owner": r["owner"], "owner_id": r["owner_id"], "active": r["active"],
            "started_at": r["created_at"].isoformat(), "ends_at": r["ends_at"].isoformat(),
            "ended_at": r["stopped_at"].isoformat() if r["stopped_at"] else None,
            "dest_name": r["dest_name"], "destination": dest[0] if dest else None,
            "route": _coords(r["route"]), "trail": trail,
            "position": {"lon": pos[0][0], "lat": pos[0][1], "accuracy_m": r["accuracy_m"],
                         "updated_at": r["updated_at"].isoformat(), "stale": r["stale"]} if pos else None,
        })
    return out


def history(conn, user: dict, s: dict = SETTINGS) -> list[dict]:
    """The owner's own record: route taken, place went to, date and time, for history_days."""
    rows = conn.execute(f"""
        SELECT id, kind, created_at, coalesce(stopped_at, CASE WHEN ends_at < now() THEN ends_at END) AS ended_at,
               dest_name, {_geo('destination')} AS dest, {_geo('trail')} AS trail,
               (SELECT count(*) FROM share_viewers v WHERE v.share_id = shares.id) AS viewers
        FROM shares WHERE owner_id = %s AND created_at > now() - make_interval(days => %s)
        ORDER BY created_at DESC""", (user["id"], s["sharing"]["history_days"])).fetchall()
    out = []
    for r in rows:
        dest = _coords(r["dest"])
        out.append({"id": r["id"], "kind": r["kind"], "started_at": r["created_at"].isoformat(),
                    "ended_at": r["ended_at"].isoformat() if r["ended_at"] else None,
                    "dest_name": r["dest_name"], "destination": dest[0] if dest else None,
                    "trail": _coords(r["trail"]), "viewers": r["viewers"]})
    return out


def clear_history(conn, user: dict) -> int:
    """Deletes the owner's finished shares (and with them what contacts could still see)."""
    return len(conn.execute("""DELETE FROM shares WHERE owner_id = %s AND (stopped_at IS NOT NULL OR ends_at <= now())
                               RETURNING id""", (user["id"],)).fetchall())


def housekeeping(conn, s: dict = SETTINGS) -> None:
    """Background: summarise shares that ran out, and delete records older than history_days."""
    for r in conn.execute("""SELECT id FROM shares WHERE NOT finalized AND (stopped_at IS NOT NULL OR ends_at <= now())""").fetchall():
        finalize_share(conn, r["id"], s)
    conn.execute("""DELETE FROM shares WHERE coalesce(stopped_at, ends_at) < now() - make_interval(days => %s)""",
                 (s["sharing"]["history_days"],))


def end_expired(conn) -> list[tuple[int, list[int]]]:
    """Delete positions of people whose sharing ended. Returns (owner, viewers) pairs to notify."""
    rows = conn.execute("""SELECT lp.user_id FROM live_positions lp
                           WHERE NOT EXISTS (SELECT 1 FROM shares s WHERE s.owner_id = lp.user_id
                                             AND s.stopped_at IS NULL AND s.ends_at > now())""").fetchall()
    out = []
    for r in rows:
        viewers = [v["viewer_id"] for v in conn.execute(
            """SELECT DISTINCT v.viewer_id FROM shares s JOIN share_viewers v ON v.share_id = s.id
               WHERE s.owner_id = %s AND s.ends_at > now() - interval '1 hour'""", (r["user_id"],)).fetchall()]
        conn.execute("DELETE FROM live_positions WHERE user_id = %s", (r["user_id"],))
        out.append((r["user_id"], viewers))
    return out


# ---------------- SOS ----------------

def sos(conn, user: dict, lon: float | None, lat: float | None) -> dict:
    contacts = conn.execute("""SELECT c.name, c.email, u.id AS user_id FROM contacts c
                               LEFT JOIN users u ON u.email = c.email WHERE c.owner_id = %s""", (user["id"],)).fetchall()
    who = user["name"] or user["email"]
    where = map_link(lon, lat) if lon is not None and lat is not None else "location not available"
    in_app = []
    for c in contacts:
        send_email(conn, c["email"], f"SOS from {who}",
                   f"{who} pressed SOS on Haven.\nLast known location: {where}\n"
                   "If you cannot reach them, call 112.")
        if c["user_id"]:
            conn.execute("""INSERT INTO notifications (user_id, kind, payload)
                            VALUES (%s, 'sos', jsonb_build_object('from', %s::text, 'lon', %s::float8, 'lat', %s::float8))""",
                         (c["user_id"], who, lon, lat))
            in_app.append(c["user_id"])
    return {"emailed": len(contacts), "in_app": in_app, "dial": "tel:112", "location": where}
