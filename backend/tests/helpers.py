"""Shared helpers for database tests (test database only)."""
import secrets

from app.services.accounts import _hash

SRID = 32643


def make_user(conn, email: str, old: bool = True, admin: bool = False, name: str | None = None) -> tuple[dict, str]:
    """A user with a session token. old=True: account older than 24 h (full report weight)."""
    created = "now() - interval '3 days'" if old else "now()"
    user = conn.execute(f"""INSERT INTO users (email, name, is_admin, consent_location, created_at)
                            VALUES (%s, %s, %s, true, {created}) RETURNING *""", (email, name, admin)).fetchone()
    token = secrets.token_urlsafe(16)
    conn.execute("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (%s, %s, now() + interval '1 day')",
                 (_hash(token), user["id"]))
    return user, token


def offset(p, east_m=0.0, north_m=0.0):
    """Move a (lon, lat) point by metres (good enough inside a city)."""
    return (p[0] + east_m / 108_500, p[1] + north_m / 110_574)
