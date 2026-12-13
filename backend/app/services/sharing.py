"""Contacts, live location sharing and SOS (Phase 9, working doc section 12).

Who may see a position is decided inside the database query itself
(share_viewers), so calling the API directly gives nothing to anyone
who is not approved.
"""
import psycopg

from ..geo import crowd_cell
from ..settings import SETTINGS
from .accounts import AuthError, normalise_email, send_email

SRID = SETTINGS["city"]["metric_srid"]


class ShareError(Exception):
    pass


def _pt(lon, lat) -> str:
    return f"ST_Transform(ST_SetSRID(ST_MakePoint({float(lon)}, {float(lat)}), 4326), {SRID})"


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


def delete_contact(conn, user: dict, contact_id: int) -> None:
    conn.execute("DELETE FROM contacts WHERE id = %s AND owner_id = %s", (contact_id, user["id"]))


# ---------------- sharing ----------------

def active_share(conn, owner_id: int) -> dict | None:
    return conn.execute("""SELECT * FROM shares WHERE owner_id = %s AND stopped_at IS NULL AND ends_at > now()
                           ORDER BY id DESC LIMIT 1""", (owner_id,)).fetchone()


def start_share(conn, user: dict, contact_ids: list[int], minutes: int | None, destination: dict | None,
                s: dict = SETTINGS) -> dict:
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
    stop_share(conn, user)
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
            "emailed": len(contacts)}


def stop_share(conn, user: dict, share_id: int | None = None) -> list[int]:
    """Stops sharing at once. Returns viewer ids to notify. Position is deleted."""
    q = "UPDATE shares SET stopped_at = now() WHERE owner_id = %s AND stopped_at IS NULL"
    args = [user["id"]]
    if share_id is not None:
        q += " AND id = %s"
        args.append(share_id)
    stopped = conn.execute(q + " RETURNING id", args).fetchall()
    viewers = []
    if stopped:
        viewers = [r["viewer_id"] for r in conn.execute("SELECT viewer_id FROM share_viewers WHERE share_id = ANY (%s)",
                                                         ([r["id"] for r in stopped],)).fetchall()]
    if not active_share(conn, user["id"]):
        conn.execute("DELETE FROM live_positions WHERE user_id = %s", (user["id"],))
    return viewers


def update_position(conn, user: dict, lon: float, lat: float, accuracy: float | None, s: dict = SETTINGS) -> dict:
    stored = False
    if active_share(conn, user["id"]):
        conn.execute(f"""INSERT INTO live_positions (user_id, accuracy_m, updated_at, geom)
                         VALUES (%s, %s, now(), {_pt(lon, lat)})
                         ON CONFLICT (user_id) DO UPDATE SET accuracy_m = EXCLUDED.accuracy_m,
                           updated_at = now(), geom = EXCLUDED.geom""", (user["id"], accuracy))
        stored = True
    if user["consent_presence"]:
        conn.execute("""INSERT INTO presence (user_id, cell, seen_at) VALUES (%s, %s, now())
                        ON CONFLICT (user_id) DO UPDATE SET cell = EXCLUDED.cell, seen_at = now()""",
                     (user["id"], crowd_cell((lon, lat), s)))
    return {"shared": stored}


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
