"""Daily usage counter (Phase 0.5).

Every call to an outside service goes through take() first. The counter is
incremented atomically and only while it is below the day's cap, so call
number cap + 1 is refused before anything is sent. Days follow the launch
city's time zone.
"""
from .settings import SETTINGS


class CapReached(Exception):
    def __init__(self, kind: str, cap: int):
        super().__init__(f"Daily limit reached for {kind} ({cap}).")
        self.kind = kind
        self.cap = cap


def cap_for(kind: str, settings: dict = SETTINGS) -> int:
    caps = {**settings.get("daily_caps", {}), **settings.get("external_caps", {})}
    if kind not in caps:
        raise KeyError(f"No daily cap configured for '{kind}'. Add it to map_settings.json.")
    return int(caps[kind])


def take(conn, kind: str, settings: dict = SETTINGS) -> int:
    """Reserve one call of `kind`. Returns the new count or raises CapReached."""
    cap = cap_for(kind, settings)
    if cap <= 0:
        raise CapReached(kind, cap)
    tz = settings["city"]["timezone"]
    row = conn.execute(
        """
        INSERT INTO api_usage (day, kind, count)
        VALUES ((now() AT TIME ZONE %(tz)s)::date, %(kind)s, 1)
        ON CONFLICT (day, kind) DO UPDATE SET count = api_usage.count + 1
            WHERE api_usage.count < %(cap)s
        RETURNING count
        """,
        {"tz": tz, "kind": kind, "cap": cap},
    ).fetchone()
    if row is None:
        raise CapReached(kind, cap)
    return row["count"] if isinstance(row, dict) else row[0]


def today(conn, settings: dict = SETTINGS) -> dict:
    tz = settings["city"]["timezone"]
    rows = conn.execute(
        "SELECT kind, count FROM api_usage WHERE day = (now() AT TIME ZONE %s)::date", (tz,)
    ).fetchall()
    return {r["kind"]: r["count"] for r in rows}
