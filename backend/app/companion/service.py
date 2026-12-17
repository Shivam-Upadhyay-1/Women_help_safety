"""The companion: picks the attention block, asks the model (with tools), falls back to a built-in script.

Conversation turns are kept 7 days (enough to continue a chat or look back at an SOS), not as an archive.
"""
from __future__ import annotations

import json
import logging
import re

from .. import settings as S
from . import embedder, store
from .attention import NormalAttention, SOSAttention, looks_like_danger
from .context import live_state
from .llm import ChatLLM, CompanionLLMError, get_llm
from .tools import CHECK_IN_OPTIONS, CONFIRM, TOOLS, run

log = logging.getLogger("haven")


def cfg() -> dict:
    return S.SETTINGS["companion"]


def recent_turns(conn, user_id: int, limit: int = 12) -> list[dict]:
    rows = conn.execute("""SELECT role, text FROM companion_messages WHERE user_id = %s
                           AND created_at > now() - interval '6 hours' ORDER BY id DESC LIMIT %s""",
                        (user_id, limit)).fetchall()
    return list(reversed(rows))


def history(conn, user_id: int, limit: int = 50) -> list[dict]:
    rows = conn.execute("""SELECT id, role, mode, text, actions, created_at FROM companion_messages
                           WHERE user_id = %s ORDER BY id DESC LIMIT %s""", (user_id, limit)).fetchall()
    return [{**r, "created_at": r["created_at"].isoformat()} for r in reversed(rows)]


def _save(conn, user_id: int, role: str, mode: str, text: str, actions: list[dict] | None, sos_id: int | None) -> int:
    return conn.execute("""INSERT INTO companion_messages (user_id, role, mode, text, actions, sos_id)
                           VALUES (%s, %s, %s, %s, %s::jsonb, %s) RETURNING id""",
                        (user_id, role, mode, text, json.dumps(actions or []), sos_id)).fetchone()["id"]


def cleanup(conn) -> None:
    conn.execute("DELETE FROM companion_messages WHERE created_at < now() - make_interval(days => %s)",
                 (cfg()["keep_messages_days"],))


def clear(conn, user_id: int) -> int:
    return len(conn.execute("DELETE FROM companion_messages WHERE user_id = %s RETURNING id", (user_id,)).fetchall())


# ---------------------------------------------------------------- the built-in script (no AI service needed)
_OK = re.compile(r"\b(i'?m|i am)\s+(ok|okay|fine|safe)\b|^\s*(ok|okay|fine|safe|yes)\b", re.I)
_MUTE = re.compile(r"can'?t talk|cannot talk|can not talk", re.I)


def _first_sentences(text: str, n: int = 2) -> str:
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return " ".join(parts[:n])


_REMEMBER = re.compile(r"^\s*(?:please\s+)?remember(?:\s+that)?\s+(.{3,})$", re.I)
_FORGET = re.compile(r"^\s*(?:please\s+)?forget(?:\s+(?:that|about))?\s+(.{3,})$", re.I)


def scripted_note(conn, user: dict, text: str) -> tuple[str, list[dict]] | None:
    """Without the AI service, an explicit "remember …" / "forget …" still works."""
    m = _REMEMBER.match(text or "")
    if m:
        r = store.add_note(conn, user["id"], m.group(1).strip().rstrip("."))
        return (f"Already saved: {r['text']}" if r["already_known"] else f"Saved: {r['text']}"), \
            [{"type": "remembered", "text": r["text"]}]
    m = _FORGET.match(text or "")
    if m:
        gone = store.forget_notes(conn, user["id"], m.group(1))
        return ("Forgotten." if gone else "I had nothing saved about that."), \
            ([{"type": "forgotten", "count": len(gone)}] if gone else [])
    return None


def _already_done(actions: list[dict], mode: str) -> tuple[str, list[dict]] | None:
    """The AI service stopped part-way, after a tool had already acted: say what was done, keep its result."""
    lines = []
    for a in actions:
        if a["type"] == "remembered":
            lines.append(f"Saved: {a['text']}")
        elif a["type"] == "forgotten":
            lines.append("Forgotten.")
        elif a["type"] == "navigate":
            lines.append(f"Opened the walking route to {a['name']}.")
    if not lines:
        return None
    if mode == "sos":
        lines.append("If you are in danger right now, call 112.")
    return " ".join(lines), actions


def scripted(mode: str, text: str, state: dict, guidance: list[store.Doc], reason: str) -> tuple[str, list[dict]]:
    sos = state.get("sos")
    places = state.get("places") or []
    actions: list[dict] = []
    if mode == "sos":
        if _OK.search(text or ""):
            reply = "Good. If you are safe now, tap \"I'm safe\" below to end the alert." if sos else \
                "Good. Stay where people are. If anything changes, press SOS."
            if sos:
                actions.append({"type": "end_sos", "confirm": True, "sos_id": sos["id"], "label": "I'm safe, end alert"})
            return reply, actions
        lines = []
        if _MUTE.search(text or ""):
            lines.append("Stay where people can see you." + (" Your trusted circle has been told." if sos else ""))
        elif guidance:
            lines.append(_first_sentences(guidance[0].body))
        else:
            lines.append("Go towards light and people now.")
        if places:
            p = places[0]
            lines.append(f"1. Nearest place to wait: {p['name']}, {p['distance_m']} m. Tap Go to walk there.")
            actions.append({"type": "places", "places": places})
        lines.append(f"{2 if places else 1}. If you are in danger right now, call 112.")
        if sos and state["circle"]["with_phone"]:
            actions.append({"type": "call_circle", "confirm": True, "sos_id": sos["id"], "label": "Call my trusted circle"})
        if not sos:
            actions.append({"type": "start_sos", "confirm": True, "label": "Start SOS"})
        lines.append("Are you somewhere with people now?")
        actions.append({"type": "check_in", "question": "Are you somewhere with people now?", "options": CHECK_IN_OPTIONS})
        return "\n".join(lines), actions
    reply = f"I can't answer fully right now ({reason})."
    if guidance and guidance[0].score >= 0.45:
        reply += f"\n\nFrom Haven's safety guidance, {guidance[0].title}: {guidance[0].body}"
    reply += "\n\nIf you are in danger, press SOS or call 112."
    return reply, actions


def checkin(conn, user: dict, lon: float | None = None, lat: float | None = None, accuracy: float | None = None) -> dict:
    """The first message when an SOS starts: built in, instant, needs no AI service."""
    from ..gateway import link
    state = live_state(conn, user, lon, lat, accuracy, places_k=cfg()["sos"]["places_k"], gateway_online=link.online)
    sos = state.get("sos")
    lines = ["Your trusted circle is being told." if sos else "I'm here with you.", "Are you safe right now?"]
    actions = [{"type": "check_in", "question": "Are you safe right now?", "options": CHECK_IN_OPTIONS}]
    if state.get("places"):
        p = state["places"][0]
        lines.insert(1, f"Nearest place to wait: {p['name']}, {p['distance_m']} m.")
        actions.append({"type": "places", "places": state["places"]})
    text = " ".join(lines)
    mid = _save(conn, user["id"], "assistant", "sos", text, actions, sos and sos["id"])
    return {"id": mid, "reply": text, "actions": actions, "mode": "sos", "offline": False}


# ---------------------------------------------------------------- one message
def respond(conn, user: dict, text: str, lon: float | None = None, lat: float | None = None,
            accuracy: float | None = None, mode_hint: str | None = None, llm: ChatLLM | None = None) -> dict:
    from ..gateway import link
    c = cfg()
    text = (text or "").strip()[:1000]
    q = embedder.embed([text])[0]
    turns = recent_turns(conn, user["id"])
    from ..services import alerts
    sos_active = alerts.active_sos(conn, user["id"]) is not None
    # A follow-up ("take me to the first one") stays in SOS mode for a while after an SOS-mode reply.
    recent_sos = conn.execute("""SELECT 1 FROM companion_messages WHERE user_id = %s AND role = 'assistant'
                                 AND mode = 'sos' AND created_at > now() - make_interval(mins => %s)
                                 AND id = (SELECT max(id) FROM companion_messages WHERE user_id = %s AND role = 'assistant')""",
                              (user["id"], c["sos"]["stay_minutes"], user["id"])).fetchone()
    mode = "sos" if (sos_active or mode_hint == "sos" or recent_sos or looks_like_danger(conn, q, text)) else "normal"
    state = live_state(conn, user, lon, lat, accuracy, places_k=c["sos"]["places_k"] if mode == "sos" else 0,
                       gateway_online=link.online)

    def get_places():
        if not state.get("places") and state.get("position"):
            state.update(live_state(conn, user, lon, lat, accuracy, places_k=c["sos"]["places_k"], gateway_online=link.online))
        return state.get("places") or []

    block = SOSAttention(c) if mode == "sos" else NormalAttention(c)
    sel = block.select(conn, user, q, text, state, turns)
    _save(conn, user["id"], "user", mode, text, None, state.get("sos", {}).get("id") if state.get("sos") else None)

    actions: list[dict] = []
    offline, reason = False, None
    try:
        llm = llm or get_llm()
        messages = list(sel.messages)
        reply = None
        for _ in range(c["max_tool_rounds"]):
            msg = llm.chat(messages, TOOLS, sel.max_tokens)
            if not msg.get("tool_calls"):
                reply = (msg.get("content") or "").strip()
                break
            messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": msg["tool_calls"]})
            for call in msg["tool_calls"]:
                fn = call.get("function", {})
                result, action = run(conn, user, fn.get("name", ""), fn.get("arguments", "{}"), state, get_places)
                if action and not any(a["type"] == action["type"] for a in actions):
                    actions.append(action)
                messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": json.dumps(result)})
        if not reply:
            reply = (llm.chat(messages, None, sel.max_tokens).get("content") or "").strip()
        if not reply:
            raise CompanionLLMError("the AI service returned an empty answer")
    except CompanionLLMError as e:
        offline, reason = True, str(e)
        log.info("companion offline: %s", reason)
        if mode == "sos":
            get_places()
        done = _already_done(actions, mode)
        reply, actions = done or scripted_note(conn, user, text) or scripted(mode, text, state, sel.guidance, reason)

    # In SOS mode the useful buttons are always there, even if the model forgot to offer them.
    if mode == "sos" and not offline:
        if state.get("places") and not any(a["type"] in ("places", "navigate") for a in actions):
            actions.append({"type": "places", "places": state["places"]})
        # "I'm okay" during an alert always gets the end button (still only a button: nothing ends until tapped).
        sos = state.get("sos")
        if sos and _OK.search(text) and not any(a["type"] == "end_sos" for a in actions):
            actions.append({"type": "end_sos", "confirm": True, "sos_id": sos["id"], "label": "I'm safe, end alert"})
    actions.sort(key=lambda a: a["type"] in CONFIRM)          # direct actions first, buttons to confirm last
    sos_id = state["sos"]["id"] if state.get("sos") else None
    mid = _save(conn, user["id"], "assistant", mode, reply, actions, sos_id)
    return {"id": mid, "reply": reply, "actions": actions, "mode": mode, "offline": offline, "reason": reason,
            "guidance": [d.title for d in sel.guidance]}
