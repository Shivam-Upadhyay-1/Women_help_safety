"""Load backend/knowledge/*.md into the companion's vector store (only new or changed sections).

Usage:  python backend/scripts/load_guidance.py [--database-url URL]
The API also does this when it starts, so running it by hand is only needed after editing the files
while the API is running.
"""
import argparse
import sys
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.companion.store import sync_guidance  # noqa: E402
from app.settings import DATABASE_URL  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--database-url", default=DATABASE_URL)
    a = ap.parse_args()
    with psycopg.connect(a.database_url, autocommit=True, row_factory=dict_row) as c:
        print(sync_guidance(c))
