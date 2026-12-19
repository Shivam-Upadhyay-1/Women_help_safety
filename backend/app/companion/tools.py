"""Tools the companion can use. The model never performs a risky action itself.

- Direct (no tap): check_in, suggest_places, navigate_to_place, open_page, remember_note, forget_note.
- Tap to confirm (shown as a button; nothing happens until the user taps): start_sos, call_trusted_circle,
  end_sos, share_location.
"""
from __future__ import annotations

import json

from . import store
from .context import place_by_ref

CONFIRM = {"start_sos", "call_trusted_circle", "end_sos", "share_location"}
CHECK_IN_OPTIONS = ["I'm okay", "Not okay", "I can't talk"]


def _fn(name: str, description: str, props: dict | None = None, required: list[str] | None = None) -> dict:
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": props or {}, "required": required or []}}}


TOOLS = [
    _fn("check_in", "Ask the user a quick yes/no style question with tap-able answers (e.g. 'Are you safe right now?').",
        {"question": {"type": "string"}}, ["question"]),
    _fn("suggest_places", "Show the nearest places to wait (staffed or busy places) as cards the user can pick from."),
    _fn("navigate_to_place", "Open Safe Map with walking routes to a place the user picked; the safer route is preselected.",
        {"place": {"type": "string", "description": "Place ref from LIVE STATUS, e.g. P1"}}, ["place"]),
    _fn("open_page", "Open a page of the app for the user.",
        {"page": {"type": "string", "enum": ["map", "circle", "live", "emergency", "settings"]}}, ["page"]),
    _fn("remember_note", "Save something the user explicitly asked you to remember about them.",
        {"text": {"type": "string"}}, ["text"]),
    _fn("forget_note", "Delete what the user asked you to forget.", {"about": {"type": "string"}}, ["about"]),
    _fn("start_sos", "Offer the SOS button: after the user taps it and a 5-second countdown, the trusted circle is told.",
        {"reason": {"type": "string"}}),
    _fn("call_trusted_circle", "Offer a button to call the trusted circle again from the Haven SOS phone (only during an SOS)."),
    _fn("end_sos", "Offer the 'I'm safe, end alert' button (only during an SOS, when the user says they are safe)."),
    _fn("share_location", "Offer a button to share live location with everyone in the trusted circle.",
        {"minutes": {"type": "integer", "description": "How long, 15 to 1440. Default 60."}}),
]


def _button(action: dict) -> tuple[dict, dict]:
    return ({"shown_as_button": True, "button_label": action["label"],
             "note": f'Nothing happens until the user taps it. Call it "{action["label"]}".'}, action)


def run(conn, user: dict, name: str, args_json: str, state: dict, get_places) -> tuple[dict, dict | None]:
    """Runs one tool call. Returns (result for the model, action for the app or None)."""
    try:
        args = json.loads(args_json or "{}") or {}
    except ValueError:
        args = {}
    sos = state.get("sos")
    if name == "check_in":
        q = str(args.get("question") or "Are you safe right now?")[:160]
        return {"shown": True}, {"type": "check_in", "question": q, "options": CHECK_IN_OPTIONS}
    if name == "suggest_places":
        places = get_places()
        if not places:
            return {"error": "Location unknown, so no places can be suggested. Ask the user to turn on location."}, None
        return ({"places": [{k: p[k] for k in ("ref", "name", "kind", "distance_m", "label")} for p in places]},
                {"type": "places", "places": places})
    if name == "navigate_to_place":
        get_places()
        p = place_by_ref(state, str(args.get("place") or ""))
        if not p:
            return {"error": "Unknown place. Use a ref from LIVE STATUS (P1, P2, P3) or call suggest_places first."}, None
        return ({"opened": f"Safe Map with routes to {p['name']}"},
                {"type": "navigate", "name": p["name"], "lon": p["lon"], "lat": p["lat"], "kind": p["kind"]})
    if name == "open_page":
        page = args.get("page") if args.get("page") in ("map", "circle", "live", "emergency", "settings") else "map"
        return {"opened": page}, {"type": "open", "page": page}
    if name == "remember_note":
        try:
            r = store.add_note(conn, user["id"], str(args.get("text") or ""))
        except ValueError as e:
            return {"error": str(e)}, None
        return {"saved": r["text"], "already_known": r["already_known"]}, {"type": "remembered", "text": r["text"]}
    if name == "forget_note":
        gone = store.forget_notes(conn, user["id"], str(args.get("about") or ""))
        return ({"forgotten": len(gone)} if gone else {"forgotten": 0, "note": "Nothing matching was saved."}), \
            ({"type": "forgotten", "count": len(gone)} if gone else None)
    if name == "start_sos":
        if sos:
            return {"error": "An SOS alert is already active."}, None
        return _button({"type": "start_sos", "confirm": True, "label": "Start SOS"})
    if name == "call_trusted_circle":
        if not sos:
            return {"error": "No SOS is active. Offer start_sos instead."}, None
        if not state["circle"]["with_phone"]:
            return {"error": "Nobody in the trusted circle has a phone number saved."}, None
        return _button({"type": "call_circle", "confirm": True, "sos_id": sos["id"], "label": "Call my trusted circle"})
    if name == "end_sos":
        if not sos:
            return {"error": "No SOS is active."}, None
        return _button({"type": "end_sos", "confirm": True, "sos_id": sos["id"], "label": "I'm safe, end alert"})
    if name == "share_location":
        if state.get("sharing"):
            return {"error": "Location is already being shared."}, None
        minutes = max(15, min(1440, int(args.get("minutes") or 60)))
        return _button({"type": "share_location", "confirm": True, "minutes": minutes, "label": f"Share my location ({minutes} min)"})
    return {"error": f"Unknown tool {name}"}, None
