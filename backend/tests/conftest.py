"""Test setup. Database tests use TEST_DATABASE_URL (haven_test) only, never the live database."""
import os
os.environ.setdefault("GATEWAY_BEACON", "0")   # no LAN broadcasts from tests
# Tests never call the real AI service (and never spend the keys' quota). Set before app.settings loads
# .env, which does not override variables that already exist. Live checks: tests/live_check_companion.py.
os.environ["GROQ_API_KEYS"] = ""
os.environ["GROQ_API_KEY"] = ""
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row

from app.settings import TEST_DATABASE_URL

SQL = Path(__file__).resolve().parents[1] / "sql"
APP_TABLES = ["companion_messages", "share_points", "sos_jobs", "sos_events", "api_usage", "crowd_reports", "crowd_state", "danger_reports", "light_reports", "ratings", "trips",
              "presence", "presence_usual", "escape_assignments", "markers", "share_viewers", "shares",
              "live_positions", "notifications", "email_log", "contacts", "sessions", "login_codes",
              "venue_exits", "relief_places", "venues", "events", "users", "crowd_watches", "trip_alerts"]


def _apply_schema(conn):
    conn.execute((SQL / "schema.sql").read_text(encoding="utf-8"))
    if not conn.execute("SELECT to_regnamespace('osm')").fetchone()[0]:
        conn.execute((SQL / "osm_tables.sql").read_text(encoding="utf-8").replace("{schema}", "osm"))


@pytest.fixture(scope="session")
def db_url():
    try:
        with psycopg.connect(TEST_DATABASE_URL, autocommit=True, connect_timeout=3) as conn:
            _apply_schema(conn)
    except psycopg.OperationalError as e:
        pytest.skip(f"test database not reachable: {e}")
    return TEST_DATABASE_URL


@pytest.fixture
def conn(db_url):
    with psycopg.connect(db_url, autocommit=True, row_factory=dict_row) as c:
        existing = {r["tablename"] for r in c.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}
        tables = [t for t in APP_TABLES if t in existing]
        if tables:
            c.execute("TRUNCATE " + ", ".join(tables) + " RESTART IDENTITY CASCADE")
        yield c
