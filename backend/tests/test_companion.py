"""The companion: two attention blocks, tools (risky ones only as buttons), notes, the built-in script.

The model is a scripted stand-in: no real AI calls are made in tests.
"""
import json

import pytest
from fastapi.testclient import TestClient

from app import db
from app import settings as S
from app.companion import service, store
from app.companion.llm import CompanionLLMError
from app.main import _hits, app
from .helpers import make_user

MG_ROAD = (77.6075, 12.9757)


class FakeLLM:
    """Replays scripted replies; records every message list it was given."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def chat(self, messages, tools=None, max_tokens=700):
        self.calls.append({"messages": json.loads(json.dumps(messages)), "tools": tools, "max_tokens": max_tokens})
        r = self.replies.pop(0) if self.replies else {"content": "ok"}
        if isinstance(r, Exception):
            raise r
        return r


def tool_call(name, args=None, i=1):
    return {"content": None, "tool_calls": [{"id": f"c{i}", "type": "function",
                                             "function": {"name": name, "arguments": json.dumps(args or {})}}]}


@pytest.fixture
def client(conn, db_url, monkeypatch):
    db.close_pool()
    db.init_pool(db_url)
    _hits.clear()
    store.sync_guidance(conn)        # the user wipe between tests also clears guidance; reload (cached vectors)
    with TestClient(app) as c:
        yield c
    db.close_pool()


@pytest.fixture
def llm(monkeypatch):
    fake = FakeLLM()
    monkeypatch.setattr(service, "get_llm", lambda: fake)
    return fake


def auth(t):
    return {"Authorization": f"Bearer {t}"}


def say(client, token, text, **kw):
    r = client.post("/v1/companion/message", json={"text": text, **kw}, headers=auth(token))
    assert r.status_code == 200, r.text
    return r.json()


def context_of(call):
    return "\n\n".join(m["content"] for m in call["messages"] if m["role"] == "system")


def with_circle(conn, client, token):
    for name, email, phone in (("Lakshmi", "lakshmi@example.test", "9876543210"), ("Arjun", "arjun@example.test", "")):
        client.post("/v1/contacts", json={"name": name, "email": email, "phone": phone}, headers=auth(token))


# ---------------------------------------------------------------- the two attention blocks
def test_normal_question_uses_the_normal_block_with_guidance(conn, client, llm):
    _, t = make_user(conn, "riya@example.test", name="Riya")
    llm.replies = [{"content": "Check the number plate and share your trip."}]
    r = say(client, t, "what should I check before getting into a cab at night?")
    assert r["mode"] == "normal" and r["reply"].startswith("Check the number plate") and not r["offline"]
    ctx = context_of(llm.calls[0])
    assert "Normal mode" in ctx and "SOS MODE" not in ctx
    assert "Before getting into a cab or auto" in ctx                 # retrieved from the vector store
    assert "LIVE STATUS (from Haven" not in ctx and "LIVE STATUS (brief):" in ctx   # only a light status line
    assert llm.calls[0]["max_tokens"] == S.SETTINGS["companion"]["normal"]["max_tokens"]


def test_danger_message_switches_to_the_sos_block_without_an_alert(conn, client, llm):
    _, t = make_user(conn, "riya@example.test", name="Riya")
    llm.replies = [tool_call("start_sos", {"reason": "followed"}), {"content": "Go into the nearest open shop now."}]
    r = say(client, t, "a man has been following me for ten minutes", lon=MG_ROAD[0], lat=MG_ROAD[1], accuracy=10)
    assert r["mode"] == "sos"
    ctx = context_of(llm.calls[0])
    assert "SOS MODE" in ctx and ctx.index("LIVE STATUS") < ctx.index("SAFETY GUIDANCE")   # live facts first
    assert "Someone is following me on foot" in ctx
    assert "No SOS alert is active" in ctx and "P1:" in ctx            # nearest places with refs
    assert llm.calls[0]["max_tokens"] == S.SETTINGS["companion"]["sos"]["max_tokens"]
    types = [a["type"] for a in r["actions"]]
    assert "start_sos" in types and types[-1] == "start_sos"           # buttons to confirm come last
    assert "places" in types                                           # always offered in SOS mode
    assert conn.execute("SELECT count(*) AS n FROM sos_events").fetchone()["n"] == 0   # only a button


@pytest.mark.parametrize("text,mode", [
    ("can you help me plan dinner with friends?", "normal"),
    ("how do I add someone to my trusted circle?", "normal"),
    ("people are pushing and I can't breathe", "sos"),
    ("the auto driver won't stop and took another road", "sos"),
    ("someone keeps touching me on the bus", "sos"),
])
def test_danger_detection(conn, client, llm, text, mode):
    _, t = make_user(conn, "riya@example.test")
    assert say(client, t, text)["mode"] == mode


def test_active_sos_gives_detailed_live_status(conn, client, llm, monkeypatch):
    monkeypatch.setattr(S, "GATEWAY_TOKEN", "test-token")
    _, t = make_user(conn, "riya@example.test", name="Riya")
    with_circle(conn, client, t)
    client.post("/v1/sos", json={"lon": MG_ROAD[0], "lat": MG_ROAD[1]}, headers=auth(t))
    llm.replies = [{"content": "Walk to P1 now."}]
    r = say(client, t, "what do I do", lon=MG_ROAD[0], lat=MG_ROAD[1])
    ctx = context_of(llm.calls[0])
    assert r["mode"] == "sos" and "SOS ACTIVE since" in ctx
    assert "Lakshmi (SMS waiting, call waiting)" in ctx and "Arjun (email only)" in ctx
    assert "emails written to the test log only" in ctx and "SMS/call phone: offline" in ctx
    assert "Live location: shared with 0 in the app" in ctx
    assert "Position: 12.97570, 77.60750" in ctx


# ---------------------------------------------------------------- tools
def test_risky_actions_are_only_buttons(conn, client, llm, monkeypatch):
    monkeypatch.setattr(S, "GATEWAY_TOKEN", "test-token")
    _, t = make_user(conn, "riya@example.test", name="Riya")
    with_circle(conn, client, t)
    sos_id = client.post("/v1/sos", json={}, headers=auth(t)).json()["sos_id"]
    jobs_before = conn.execute("SELECT count(*) AS n FROM sos_jobs").fetchone()["n"]
    llm.replies = [{"content": None, "tool_calls": [
        {"id": "a", "type": "function", "function": {"name": "end_sos", "arguments": "{}"}},
        {"id": "b", "type": "function", "function": {"name": "call_trusted_circle", "arguments": "{}"}}]},
        {"content": "Tap the buttons below."}]
    r = say(client, t, "I'm okay now, also call my mum")
    by = {a["type"]: a for a in r["actions"]}
    assert by["end_sos"]["confirm"] and by["end_sos"]["sos_id"] == sos_id
    assert by["call_circle"]["confirm"]
    assert conn.execute("SELECT status FROM sos_events WHERE id = %s", (sos_id,)).fetchone()["status"] == "active"
    assert conn.execute("SELECT count(*) AS n FROM sos_jobs").fetchone()["n"] == jobs_before
    tool_msgs = [m for m in llm.calls[1]["messages"] if m["role"] == "tool"]
    assert all("Nothing happens until the user taps it" in m["content"] for m in tool_msgs)


def test_picking_a_place_opens_navigation_to_it(conn, client, llm):
    _, t = make_user(conn, "riya@example.test")
    llm.replies = [tool_call("suggest_places"), tool_call("navigate_to_place", {"place": "P1"}, 2),
                   {"content": "Opening the route to it."}]
    r = say(client, t, "I'm scared, where can I go? take me to the first one", lon=MG_ROAD[0], lat=MG_ROAD[1])
    nav = next(a for a in r["actions"] if a["type"] == "navigate")
    places = next(a for a in r["actions"] if a["type"] == "places")["places"]
    assert nav["name"] == places[0]["name"] and (nav["lon"], nav["lat"]) == (places[0]["lon"], places[0]["lat"])
    assert "confirm" not in nav                                        # opening a route needs no tap


def test_unknown_place_ref_is_an_error_not_an_action(conn, client, llm):
    _, t = make_user(conn, "riya@example.test")
    llm.replies = [tool_call("navigate_to_place", {"place": "P9"}), {"content": "Which place?"}]
    r = say(client, t, "take me to P9", lon=MG_ROAD[0], lat=MG_ROAD[1])
    assert not any(a["type"] == "navigate" for a in r["actions"])
    assert "Unknown place" in [m for m in llm.calls[1]["messages"] if m["role"] == "tool"][0]["content"]


def test_tools_refuse_actions_that_do_not_apply(conn, client, llm):
    _, t = make_user(conn, "riya@example.test")
    llm.replies = [{"content": None, "tool_calls": [
        {"id": "a", "type": "function", "function": {"name": "end_sos", "arguments": "{}"}},
        {"id": "b", "type": "function", "function": {"name": "call_trusted_circle", "arguments": "{}"}}]},
        {"content": "There is no alert running."}]
    r = say(client, t, "end the alert")
    assert r["actions"] == []
    results = " ".join(m["content"] for m in llm.calls[1]["messages"] if m["role"] == "tool")
    assert "No SOS is active" in results


def test_remember_and_forget_notes_are_private(conn, client, llm):
    _, riya = make_user(conn, "riya@example.test")
    _, other = make_user(conn, "other@example.test")
    llm.replies = [tool_call("remember_note", {"text": "I take the 9 pm bus from Silk Board"}), {"content": "Saved."}]
    say(client, riya, "remember that I take the 9 pm bus from Silk Board")
    assert [n["text"] for n in client.get("/v1/companion/notes", headers=auth(riya)).json()["notes"]] == \
        ["I take the 9 pm bus from Silk Board"]
    assert client.get("/v1/companion/notes", headers=auth(other)).json()["notes"] == []
    llm.replies = [{"content": "You take the 9 pm bus."}]
    say(client, riya, "which bus do I usually take home?")
    assert "I take the 9 pm bus from Silk Board" in context_of(llm.calls[-1])
    llm.replies = [{"content": "Nothing about you."}]
    say(client, other, "which bus do I usually take home?")
    assert "Silk Board" not in context_of(llm.calls[-1])
    llm.replies = [tool_call("forget_note", {"about": "the bus I take"}), {"content": "Forgotten."}]
    say(client, riya, "forget the bus thing")
    assert client.get("/v1/companion/notes", headers=auth(riya)).json()["notes"] == []


# ---------------------------------------------------------------- without the AI service
def test_sos_falls_back_to_the_built_in_script(conn, client, llm, monkeypatch):
    monkeypatch.setattr(S, "GATEWAY_TOKEN", "test-token")
    _, t = make_user(conn, "riya@example.test", name="Riya")
    with_circle(conn, client, t)
    client.post("/v1/sos", json={}, headers=auth(t))
    llm.replies = [CompanionLLMError("the AI service limit is reached for now")]
    r = say(client, t, "someone is following me", lon=MG_ROAD[0], lat=MG_ROAD[1])
    assert r["offline"] and r["mode"] == "sos"
    assert r["reply"].startswith("Do not go home")                     # first lines of the matching guidance
    assert "Nearest place to wait:" in r["reply"] and "112" in r["reply"]
    assert {"places", "check_in", "call_circle"} <= {a["type"] for a in r["actions"]}
    llm.replies = [CompanionLLMError("offline")]
    r = say(client, t, "I'm okay now")
    assert [a["type"] for a in r["actions"]] == ["end_sos"]


def test_normal_mode_without_the_ai_service_still_gives_guidance(conn, client, llm):
    _, t = make_user(conn, "riya@example.test")
    llm.replies = [CompanionLLMError("no API key (GROQ_API_KEY is not set)")]
    r = say(client, t, "what should I check before getting into a cab at night?")
    assert r["offline"] and "can't answer fully right now (no API key" in r["reply"]
    assert "Before getting into a cab or auto" in r["reply"] and "112" in r["reply"]


def test_no_key_means_offline_not_an_error(conn, client, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "")
    monkeypatch.setenv("GROQ_API_KEYS", "")
    _, t = make_user(conn, "riya@example.test")
    r = say(client, t, "hello")
    assert r["offline"] and "GROQ_API_KEY" in r["reason"]


# ---------------------------------------------------------------- SOS helpers
def test_checkin_is_instant_and_offers_answers_and_places(conn, client, llm):
    _, t = make_user(conn, "riya@example.test")
    client.post("/v1/sos", json={}, headers=auth(t))
    r = client.post("/v1/companion/checkin", json={"lon": MG_ROAD[0], "lat": MG_ROAD[1]}, headers=auth(t)).json()
    assert r["reply"].endswith("Are you safe right now?") and "Nearest place to wait" in r["reply"]
    assert r["actions"][0]["options"] == ["I'm okay", "Not okay", "I can't talk"]
    assert llm.calls == []                                             # no AI service needed


def test_call_circle_again_queues_one_call_per_phone(conn, client, monkeypatch):
    monkeypatch.setattr(S, "GATEWAY_TOKEN", "test-token")
    _, t = make_user(conn, "riya@example.test")
    _, other = make_user(conn, "other@example.test")
    with_circle(conn, client, t)
    sos_id = client.post("/v1/sos", json={}, headers=auth(t)).json()["sos_id"]
    assert client.post(f"/v1/sos/{sos_id}/calls", headers=auth(t)).json()["calls_queued"] == 1
    assert client.post(f"/v1/sos/{sos_id}/calls", headers=auth(other)).status_code == 404
    calls = conn.execute("SELECT count(*) AS n FROM sos_jobs WHERE kind = 'call'").fetchone()["n"]
    assert calls == 2                                                  # the SOS's own call + one more round
    client.post(f"/v1/sos/{sos_id}/end", headers=auth(t))
    assert client.post(f"/v1/sos/{sos_id}/calls", headers=auth(t)).status_code == 404


def test_starting_a_trip_during_sos_shares_its_route(conn, client):
    _, t = make_user(conn, "riya@example.test")
    _, lak = make_user(conn, "lakshmi@example.test", name="Lakshmi")
    client.post("/v1/contacts", json={"name": "Lakshmi", "email": "lakshmi@example.test"}, headers=auth(t))
    client.post("/v1/sos", json={"lon": MG_ROAD[0], "lat": MG_ROAD[1]}, headers=auth(t))
    assert client.get("/v1/live", headers=auth(lak)).json()["shares"][0]["route"] == []
    client.post("/v1/trips", json={"mode": "walk", "coords": [[77.6075, 12.9757], [77.6085, 12.9760]],
                                   "destination": {"name": "Police station", "lon": 77.6085, "lat": 12.976}}, headers=auth(t))
    s = client.get("/v1/live", headers=auth(lak)).json()["shares"][0]
    assert len(s["route"]) == 2 and s["dest_name"] == "Police station"


# ---------------------------------------------------------------- the conversation record
def test_history_is_kept_7_days_and_can_be_cleared(conn, client, llm):
    _, t = make_user(conn, "riya@example.test")
    llm.replies = [{"content": "Hi!"}]
    say(client, t, "hello")
    h = client.get("/v1/companion/history", headers=auth(t)).json()
    assert [m["role"] for m in h["messages"]] == ["user", "assistant"] and h["keep_days"] == 7
    conn.execute("UPDATE companion_messages SET created_at = now() - interval '8 days'")
    service.cleanup(conn)
    assert client.get("/v1/companion/history", headers=auth(t)).json()["messages"] == []
    llm.replies = [{"content": "Hi again"}]
    say(client, t, "hello")
    assert client.delete("/v1/companion/history", headers=auth(t)).json()["deleted"] == 2


def test_earlier_turns_are_in_context_but_capped(conn, client, llm):
    _, t = make_user(conn, "riya@example.test")
    for i in range(12):
        llm.replies = [{"content": f"answer {i}"}]
        say(client, t, f"question number {i}")
    convo = [m for m in llm.calls[-1]["messages"] if m["role"] in ("user", "assistant")]
    assert convo[-1]["content"] == "question number 11"
    assert len(convo) <= S.SETTINGS["companion"]["normal"]["history_turns"] + 1


def test_companion_needs_sign_in_and_rejects_bad_input(client):
    assert client.post("/v1/companion/message", json={"text": "hi"}).status_code == 401


def test_companion_rejects_empty_or_huge_messages(conn, client):
    _, t = make_user(conn, "riya@example.test")
    assert client.post("/v1/companion/message", json={"text": ""}, headers=auth(t)).status_code == 422
    assert client.post("/v1/companion/message", json={"text": "x" * 1001}, headers=auth(t)).status_code == 422
    assert client.post("/v1/companion/message", json={"text": "hi", "lat": 200}, headers=auth(t)).status_code == 422


def test_follow_up_after_an_sos_reply_stays_in_sos_mode(conn, client, llm):
    _, t = make_user(conn, "riya@example.test")
    llm.replies = [{"content": "Go to P1 now."}, {"content": "Opening it."}]
    assert say(client, t, "a man is following me", lon=MG_ROAD[0], lat=MG_ROAD[1])["mode"] == "sos"
    assert say(client, t, "take me to the first one", lon=MG_ROAD[0], lat=MG_ROAD[1])["mode"] == "sos"
    conn.execute("UPDATE companion_messages SET created_at = now() - interval '20 minutes'")
    llm.replies = [{"content": "Sure."}]
    assert say(client, t, "what time is it?")["mode"] == "normal"


def test_rules_ask_for_the_users_language_and_exact_place_names(conn, client, llm):
    _, t = make_user(conn, "riya@example.test")
    llm.replies = [{"content": "ok"}]
    say(client, t, "a man is following me", lon=MG_ROAD[0], lat=MG_ROAD[1])
    rules = llm.calls[0]["messages"][0]["content"]
    assert "English message → English reply" in rules and "in any language" in rules
    assert '"the first one" means P1' in rules


def test_remember_works_without_the_ai_service(conn, client, llm):
    _, t = make_user(conn, "riya@example.test")
    llm.replies = [CompanionLLMError("every AI key has reached its limit for now")]
    r = say(client, t, "please remember that I take the 9 pm bus from Silk Board")
    assert r["offline"] and r["reply"] == "Saved: I take the 9 pm bus from Silk Board"
    llm.replies = [CompanionLLMError("limit")]
    assert say(client, t, "forget the 9 pm bus")["reply"] == "Forgotten."
    assert client.get("/v1/companion/notes", headers=auth(t)).json()["notes"] == []


def test_if_the_ai_stops_after_saving_the_reply_says_it_was_saved(conn, client, llm):
    _, t = make_user(conn, "riya@example.test")
    llm.replies = [tool_call("remember_note", {"text": "I take the 9 pm bus"}), CompanionLLMError("limit")]
    r = say(client, t, "remember that I take the 9 pm bus")
    assert r["offline"] and r["reply"] == "Saved: I take the 9 pm bus"
    assert [a["type"] for a in r["actions"]] == ["remembered"]


def test_if_the_ai_stops_after_opening_a_route_the_reply_says_so(conn, client, llm):
    _, t = make_user(conn, "riya@example.test")
    llm.replies = [tool_call("navigate_to_place", {"place": "P1"}), CompanionLLMError("limit")]
    r = say(client, t, "a man is following me, take me to the first place", lon=MG_ROAD[0], lat=MG_ROAD[1])
    nav = next(a for a in r["actions"] if a["type"] == "navigate")
    assert r["reply"].startswith(f"Opened the walking route to {nav['name']}.") and "112" in r["reply"]


def test_im_okay_during_an_alert_always_gets_the_end_button(conn, client, llm):
    _, t = make_user(conn, "riya@example.test")
    sos_id = client.post("/v1/sos", json={}, headers=auth(t)).json()["sos_id"]
    llm.replies = [{"content": "Tap End SOS below."}]                 # the model forgot to offer it
    r = say(client, t, "I'm okay now, I'm inside a shop with people")
    end = [a for a in r["actions"] if a["type"] == "end_sos"]
    assert end and end[0]["confirm"] and end[0]["sos_id"] == sos_id
    assert conn.execute("SELECT status FROM sos_events WHERE id = %s", (sos_id,)).fetchone()["status"] == "active"
