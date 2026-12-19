"""Three test profiles for quick manual testing, already in each other's trusted circles.

    python backend/scripts/make_test_profiles.py            # create or refresh (live database by default)
    python backend/scripts/make_test_profiles.py --remove   # delete them and everything they created
    add --database-url <url> for another database

- Riya Sharma (riya.test@example.test): admin, location and crowd-counting consent on. Circle: Lakshmi, Arjun.
- Lakshmi Sharma (lakshmi.test@example.test): Riya's mother. Circle: Riya, Arjun.
- Arjun Sharma (arjun.test@example.test): Riya's brother. Circle: Riya, Lakshmi.
No phone numbers are saved, so an SOS can never text or call a real person by accident; add your own number
on the Trusted circle page to test SMS and calls. Sessions last 30 days. Their sign-in keys are written to
data/test_profiles.json (git-ignored) for the local test build of the site (npm run serve:test).
"""
import argparse
import json
import secrets
import sys
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from app.services.accounts import _hash  # noqa: E402
from app.settings import DATABASE_URL  # noqa: E402

PROFILES = [
    {"key": "riya", "name": "Riya Sharma", "email": "riya.test@example.test", "admin": True,
     "circle": [("lakshmi", "Mother"), ("arjun", "Brother")]},
    {"key": "lakshmi", "name": "Lakshmi Sharma", "email": "lakshmi.test@example.test", "admin": False,
     "circle": [("riya", "Daughter"), ("arjun", "Son")]},
    {"key": "arjun", "name": "Arjun Sharma", "email": "arjun.test@example.test", "admin": False,
     "circle": [("riya", "Sister"), ("lakshmi", "Mother")]},
]
OUT = ROOT / "data" / "test_profiles.json"


def main(url: str, remove: bool) -> None:
    emails = [p["email"] for p in PROFILES]
    with psycopg.connect(url, autocommit=True, row_factory=dict_row) as c:
        if remove:
            n = c.execute("DELETE FROM users WHERE email = ANY (%s) RETURNING id", (emails,)).fetchall()
            OUT.unlink(missing_ok=True)
            print(f"removed {len(n)} test profiles and everything they created")
            return
        by_key, out = {}, []
        for p in PROFILES:
            u = c.execute("""INSERT INTO users (email, name, is_admin, consent_location, consent_presence, consent_at)
                             VALUES (%s, %s, %s, true, true, now())
                             ON CONFLICT (email) DO UPDATE SET name = EXCLUDED.name, is_admin = EXCLUDED.is_admin,
                               consent_location = true, consent_presence = true
                             RETURNING id""", (p["email"], p["name"], p["admin"])).fetchone()
            by_key[p["key"]] = {**p, "id": u["id"]}
        for p in by_key.values():
            for other, relation in p["circle"]:
                o = by_key[other]
                c.execute("""INSERT INTO contacts (owner_id, name, email, relation) VALUES (%s, %s, %s, %s)
                             ON CONFLICT (owner_id, email) DO UPDATE SET name = EXCLUDED.name, relation = EXCLUDED.relation""",
                          (p["id"], o["name"].split()[0], o["email"], relation))
            c.execute("DELETE FROM sessions WHERE user_id = %s", (p["id"],))
            token = secrets.token_urlsafe(24)
            c.execute("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (%s, %s, now() + interval '30 days')",
                      (_hash(token), p["id"]))
            out.append({"key": p["key"], "name": p["name"], "email": p["email"], "token": token,
                        "circle": [by_key[k]["name"].split()[0] for k, _ in p["circle"]]})
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({"profiles": out}, indent=2), encoding="utf-8")
    print(f"{len(out)} test profiles ready: " + ", ".join(f"{p['name']} (circle: {', '.join(p['circle'])})" for p in out))
    print(f"sign-in keys written to {OUT.relative_to(ROOT)} (git-ignored)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--database-url", default=DATABASE_URL)
    ap.add_argument("--remove", action="store_true")
    a = ap.parse_args()
    main(a.database_url, a.remove)
