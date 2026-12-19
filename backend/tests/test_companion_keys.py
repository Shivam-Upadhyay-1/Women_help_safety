"""The key router: keys used in turn, rate-limited or refused keys skipped at once, keys never exposed."""
import json
import logging

import httpx
import pytest

from app.companion import keys as K
from app.companion.llm import CompanionLLMError, GroqClient

KEYS = [f"gsk_test_key_number_{i}_ABC{i}" for i in range(5)]
CFG = {"model": "m", "base_url": "https://groq.test/openai/v1", "temperature": 0.3, "timeout_s": 5,
       "reasoning_effort": "low"}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def ok(content="hi"):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def make(script, clock=None):
    """script(key) -> httpx.Response. Returns (client, router, list of keys called)."""
    called = []

    def handler(request):
        key = request.headers["Authorization"].split(" ", 1)[1]
        called.append(key)
        return script(key)
    router = K.KeyRouter(KEYS, clock=clock or Clock())
    c = GroqClient(CFG, router)
    c._http = httpx.Client(base_url=CFG["base_url"], transport=httpx.MockTransport(handler))
    return c, router, called


def test_each_message_uses_the_next_key():
    c, router, called = make(lambda k: ok())
    for _ in range(7):
        c.chat([{"role": "user", "content": "x"}])
    assert called == KEYS + KEYS[:2]
    assert sorted(router.uses.values()) == [1, 1, 1, 2, 2]


def test_rate_limited_key_is_skipped_at_once_and_rests():
    clock = Clock()
    c, router, called = make(lambda k: httpx.Response(429, headers={"retry-after": "30"}) if k == KEYS[0] else ok(), clock)
    assert c.chat([])["content"] == "hi"
    assert called == [KEYS[0], KEYS[1]]                       # same message, moved on to the next key
    called.clear()
    for _ in range(4):
        c.chat([])
    assert KEYS[0] not in called                                # resting for 30 s
    clock.t += 31
    called.clear()
    for _ in range(5):
        c.chat([])
    assert KEYS[0] in called                                    # back in turn after the rest


def test_retry_after_is_capped_and_defaults_without_header():
    clock = Clock()
    r = K.KeyRouter(KEYS, clock=clock)
    assert r.rate_limited(KEYS[0], "99999") == K.MAX_RETRY_AFTER_S
    assert r.rate_limited(KEYS[1], None) == K.COOL_DOWN_S
    assert r.rate_limited(KEYS[2], "soon") == K.COOL_DOWN_S
    assert r.available() == 2


def test_refused_key_is_set_aside_for_an_hour():
    clock = Clock()
    c, router, called = make(lambda k: httpx.Response(401) if k == KEYS[2] else ok(), clock)
    for _ in range(10):
        c.chat([])
    assert called.count(KEYS[2]) == 1
    clock.t += K.REFUSED_S + 1
    assert router.available() == 5


def test_all_keys_at_their_limit_gives_a_clear_error_and_fallback():
    c, router, called = make(lambda k: httpx.Response(429, headers={"retry-after": "60"}))
    with pytest.raises(CompanionLLMError, match="every AI key has reached its limit"):
        c.chat([])
    assert called == KEYS                                       # each tried once, no loop
    with pytest.raises(CompanionLLMError, match="every AI key has reached its limit"):
        c.chat([])
    assert len(called) == 5                                     # all resting: no call at all


def test_no_keys_at_all(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEYS", "")
    monkeypatch.setenv("GROQ_API_KEY", "")
    c = GroqClient(CFG, K.KeyRouter())
    with pytest.raises(CompanionLLMError, match="no API key"):
        c.chat([])


def test_keys_are_read_from_both_variables_without_duplicates(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEYS", " a1 , b2,, c3 ")
    monkeypatch.setenv("GROQ_API_KEY", "b2")
    assert K.KeyRouter().keys == ["a1", "b2", "c3"]
    monkeypatch.setenv("GROQ_API_KEY", "d4")
    assert K.KeyRouter().keys == ["a1", "b2", "c3", "d4"]


def test_malformed_tool_call_is_retried_once_on_the_same_key():
    state = {"n": 0}

    def script(k):
        state["n"] += 1
        return httpx.Response(400, text='{"error": {"code": "tool_use_failed"}}') if state["n"] == 1 else ok("fixed")
    c, router, called = make(script)
    assert c.chat([])["content"] == "fixed"
    assert called == [KEYS[0], KEYS[0]]


def test_server_error_moves_to_the_next_key_but_bad_request_does_not():
    c, router, called = make(lambda k: httpx.Response(503) if k == KEYS[0] else ok())
    assert c.chat([])["content"] == "hi" and called == [KEYS[0], KEYS[1]]
    c, router, called = make(lambda k: httpx.Response(400, text="bad"))
    with pytest.raises(CompanionLLMError, match="error \\(400\\)"):
        c.chat([])
    assert len(called) == 1


def test_tool_calls_are_passed_back():
    calls = [{"id": "1", "type": "function", "function": {"name": "check_in", "arguments": "{}"}}]
    c, router, called = make(lambda k: httpx.Response(200, json={"choices": [{"message": {"content": None, "tool_calls": calls}}]}))
    assert c.chat([], tools=[{"type": "function"}])["tool_calls"] == calls


def test_keys_never_appear_in_errors_logs_or_status(caplog):
    caplog.set_level(logging.INFO, logger="haven")
    c, router, called = make(lambda k: httpx.Response(429) if k != KEYS[4] else httpx.Response(401))
    with pytest.raises(CompanionLLMError) as e:
        c.chat([])
    text = str(e.value) + caplog.text + json.dumps(router.status())
    assert not any(k in text for k in KEYS)
    assert "…ABC0" in caplog.text                               # only the last four characters
    assert [s["key"] for s in router.status()] == [f"…ABC{i}" for i in range(5)]


def test_network_failure_is_an_offline_error():
    def boom(request):
        raise httpx.ConnectError("down")
    router = K.KeyRouter(KEYS)
    c = GroqClient(CFG, router)
    c._http = httpx.Client(base_url=CFG["base_url"], transport=httpx.MockTransport(boom))
    with pytest.raises(CompanionLLMError, match="cannot reach"):
        c.chat([])


def test_waits_briefly_for_a_key_when_all_are_resting():
    clock = Clock()
    state = {"n": 0}

    def script(k):
        state["n"] += 1
        return httpx.Response(429, headers={"retry-after": "3"}) if state["n"] <= 5 else ok("after the wait")
    c, router, called = make(script, clock)
    slept = []
    c.sleep = lambda s: (slept.append(s), setattr(clock, "t", clock.t + s))
    assert c.chat([])["content"] == "after the wait"
    assert len(slept) == 1 and 3 <= slept[0] <= 3.5


def test_does_not_wait_long_for_a_key():
    clock = Clock()
    c, router, called = make(lambda k: httpx.Response(429, headers={"retry-after": "40"}), clock)
    c.sleep = lambda s: (_ for _ in ()).throw(AssertionError("should not wait 40 s"))
    with pytest.raises(CompanionLLMError, match="limit"):
        c.chat([])
