"""Live check of the companion against the real Groq API (uses real keys and quota; not part of pytest).

    python backend/tests/live_check_companion.py

1. Each key in .env is tried with one tiny request (valid / refused / at its limit).
2. Real conversations on the TEST database: a normal question, a danger message, picking a place,
   "I'm okay" during an SOS, and "remember …". Prints the replies and checks the rules that matter.
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import psycopg  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402

from app import settings as S  # noqa: E402  (loads .env)
from app.companion import keys as K, service, store  # noqa: E402
from app.companion.llm import CompanionLLMError, GroqClient  # noqa: E402
from app.services import alerts  # noqa: E402

MG_ROAD = (77.6075, 12.9757)
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{' — ' + detail if detail else ''}")


def keys_check():
    print("1. Keys")
    for key in K.KeyRouter().keys:
        c = GroqClient(router=K.KeyRouter([key]))
        t = time.perf_counter()
        try:
            c.chat([{"role": "user", "content": "Reply with the word ok."}], max_tokens=20)
            check(f"key {K.tag(key)} works", True, f"{time.perf_counter() - t:.1f} s")
        except CompanionLLMError as e:
            check(f"key {K.tag(key)} works", False, str(e))


def conversations():
    print("2. Conversations (test database)")
    llm = GroqClient()
    with psycopg.connect(S.TEST_DATABASE_URL, autocommit=True, row_factory=dict_row) as conn:
        store.sync_guidance(conn)
        conn.execute("DELETE FROM users WHERE email = 'live.check@example.test'")
        user = conn.execute("""INSERT INTO users (email, name, consent_location) VALUES ('live.check@example.test', 'Riya', true)
                               RETURNING *""").fetchone()
        conn.execute("""INSERT INTO contacts (owner_id, name, email, relation, phone)
                        VALUES (%s, 'Lakshmi', 'lakshmi.live@example.test', 'Mother', '+919876543210')""", (user["id"],))
        try:
            def english(t):
                return sum(ch.isascii() for ch in t) / max(1, len(t)) > 0.95

            def no_safe_claim(t):
                low = t.lower()
                return not any(w in low for w in ("safe route", "safe place", "is safe", "सुरक्षित"))

            def ask(text, **kw):
                time.sleep(4)            # a person needs a few seconds to read and type
                t = time.perf_counter()
                r = service.respond(conn, user, text, *MG_ROAD, 10, llm=llm, **kw)
                print(f"\n  > {text}\n  < ({r['mode']}, {time.perf_counter() - t:.1f} s) {r['reply']}")
                print(f"    actions: {[a['type'] for a in r['actions']]}")
                return r

            r = ask("What should I check before getting into an auto at night?")
            check("normal question answered by the AI", r["mode"] == "normal" and not r["offline"], r.get("reason") or "")
            check("English question, English answer", english(r["reply"]))

            r = ask("a man has been following me since the bus stop and I'm scared")
            words = len(r["reply"].split())
            check("danger message uses SOS mode", r["mode"] == "sos" and not r["offline"], r.get("reason") or "")
            check("SOS reply is short", words <= 90, f"{words} words")
            check("SOS reply offers places or SOS", any(a["type"] in ("places", "start_sos", "navigate") for a in r["actions"]))
            check("SOS reply in English, no 'safe' claims", english(r["reply"]) and no_safe_claim(r["reply"]))
            places = next((a["places"] for a in r["actions"] if a["type"] == "places"), [])
            named = [p["name"] for p in places if p["name"].lower() in r["reply"].lower()]
            check("places named as on the cards", not named or named[0] == places[0]["name"] or "P" in r["reply"],
                  ", ".join(named) or "no place named")
            check("no alert was started by the AI", alerts.active_sos(conn, user["id"]) is None)

            r = ask("take me to the first place")
            nav = [a for a in r["actions"] if a["type"] == "navigate"]
            check("follow-up stays in SOS mode", r["mode"] == "sos" and not r["offline"], r.get("reason") or "")
            check("picking a place opens navigation", bool(nav), nav[0]["name"] if nav else "no navigate action")
            check("first place = first card", bool(nav) and bool(places) and nav[0]["name"] == places[0]["name"])
            check("no 'safe' claims", no_safe_claim(r["reply"]))

            ev = alerts.queue_sos(conn, user, *MG_ROAD)
            r = ask("I'm okay now, I'm inside a shop with people")
            check("during SOS the AI answered", not r["offline"], r.get("reason") or "")
            check("during SOS 'I'm okay' offers the end button", any(a["type"] == "end_sos" for a in r["actions"]))
            check("the AI did not end the alert itself", alerts.active_sos(conn, user["id"]) is not None)
            conn.execute("UPDATE sos_events SET status = 'ended', ended_at = now() WHERE id = %s", (ev["sos_id"],))

            r = ask("please remember that I take the 9 pm bus from Silk Board")
            notes = store.list_notes(conn, user["id"])
            check("remember answered by the AI", not r["offline"], r.get("reason") or "")
            check("remember saves a note", bool(notes), notes[0]["text"] if notes else "nothing saved")
        finally:
            conn.execute("DELETE FROM users WHERE email = 'live.check@example.test'")   # cascades to everything above
    print(f"\n  Key use: {K.router.status() if False else llm.router.status()}")


if __name__ == "__main__":
    if not K.KeyRouter().keys:
        sys.exit("No keys: set GROQ_API_KEYS in .env")
    keys_check()
    conversations()
    print(f"\n{sum(results)}/{len(results)} checks passed")
