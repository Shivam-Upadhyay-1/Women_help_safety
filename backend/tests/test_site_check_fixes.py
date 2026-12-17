"""Fixes from the full site check (14 Dec): escape-plan wording, duplicate places, button labels."""
import json

from app.companion.tools import run
from app.geo import crowd_cell, haversine
from app.services import escape, places

CUBBON = (77.5955, 12.9760)


def test_escape_plan_does_not_claim_a_crowd_when_none_is_reported(conn):
    out = escape.escape(conn, None, CUBBON)
    assert out["crowd_reported"] is False
    assert "Crowd ahead" not in out["message"] and "No crowding has been reported near you" in out["message"]


def test_escape_plan_says_crowd_ahead_when_one_is_reported(conn):
    conn.execute("INSERT INTO crowd_state (cell, level, reason, official, updated_at) VALUES (%s, 'busy', 'test', false, now())",
                 (crowd_cell(CUBBON),))
    out = escape.escape(conn, None, CUBBON)
    assert out["crowd_reported"] is True and out["message"].startswith("Crowd ahead.")


def test_already_at_an_open_space_is_said_plainly():
    plan = {"name": "Pitch", "walk_m": 0, "path_score": 90}
    msg = escape._plan_message(plan, 1, crowd_reported=False)
    assert "already at an open space (Pitch)" in msg and "0 m" not in msg


def test_the_same_place_is_listed_once(conn):
    found = places.safe_places(conn, CUBBON)["places"]
    for i, a in enumerate(found):
        for b in found[i + 1:]:
            same = " ".join(a["name"].lower().split()) == " ".join(b["name"].lower().split()) and a["kind"] == b["kind"]
            assert not (same and haversine((a["lon"], a["lat"]), (b["lon"], b["lat"])) < places.SAME_PLACE_M), a["name"]


def test_duplicate_filter_keeps_far_apart_places_with_the_same_name():
    items = [{"name": "Cafe Coffee Day", "kind": "cafe", "lon": 77.60, "lat": 12.97, "score": 60, "distance_m": 100},
             {"name": "Cafe  coffee day", "kind": "cafe", "lon": 77.6005, "lat": 12.9701, "score": 55, "distance_m": 160},
             {"name": "Cafe Coffee Day", "kind": "cafe", "lon": 77.62, "lat": 12.98, "score": 58, "distance_m": 2000}]
    kept = places._one_per_place(items)
    assert len(kept) == 2 and kept[0]["score"] == 60


def test_buttons_tell_the_ai_their_exact_label():
    state = {"sos": {"id": 7}, "circle": {"with_phone": 1}}
    result, action = run(None, {"id": 1}, "end_sos", "{}", state, lambda: [])
    assert result["button_label"] == "I'm safe, end alert" == action["label"]
    assert "I'm safe, end alert" in result["note"]
