"""Loads config/map_settings.json (the single settings file) and .env."""
import json
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
SETTINGS_PATH = Path(os.getenv("MAP_SETTINGS", ROOT / "config" / "map_settings.json"))

load_dotenv(ROOT / ".env")


def load_settings(path: Path = SETTINGS_PATH) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


SETTINGS = load_settings()

# Environment (secrets and machine-specific values only; never weights)
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://haven@localhost:5433/haven")
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "postgresql://haven@localhost:5433/haven_test")
GRAPHHOPPER_URL = os.getenv("GRAPHHOPPER_URL", "http://127.0.0.1:8989")
GEOCODER_URL = os.getenv("GEOCODER_URL", "https://photon.komoot.io/api/")
EMAIL_MODE = os.getenv("EMAIL_MODE", "log")  # "log" (default, nothing is sent) or "smtp"
ADMIN_EMAILS = {e.strip().lower() for e in os.getenv("ADMIN_EMAILS", "").split(",") if e.strip()}
SESSION_SECRET = os.getenv("SESSION_SECRET", "")
