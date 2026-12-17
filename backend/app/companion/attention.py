"""The companion's two attention blocks: what goes into the model's context, in what order, and how it must answer.

- NormalAttention: everyday questions. The user's notes and relevant guidance, light live status, a longer
  conversation window, a friendly complete answer.
- SOSAttention: someone may be in danger. Live status first and in detail (SOS state, who has been told,
  position, crowd, nearest places), only emergency guidance, a short window, and a short, ordered reply.

Both select from the same single vector store; they differ in budgets, filters, ordering and instructions.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import store
from .context import render_live, render_live_brief

BASE_RULES = """You are Haven's companion, inside a women's personal-safety app used in Bengaluru, India.
Rules:
- Facts about the user's situation come ONLY from LIVE STATUS and THE USER'S NOTES. Never invent a place,
  a distance, a person, a status or anything that "has been done".
- Safety advice comes from SAFETY GUIDANCE. You may add common-sense advice, but never contradict it, and
  never give legal or medical certainty you do not have.
- Do not claim you did something. Actions happen only through the tools: starting an SOS, calling the
  trusted circle, ending an SOS and sharing location appear to the user as a button they must tap.
  Refer to a button only by its exact label: "Start SOS", "Call my trusted circle", "I'm safe, end alert",
  "Share my location". Checking in, suggesting places and opening a route happen directly.
- Never say a place or route is "safe" or "guaranteed", in any language; say "staffed", "busier",
  "safer of these route options".
- Places: name them exactly as listed in LIVE STATUS, with their ref and distance (e.g. "P1, Starbucks, 130 m").
  The app shows them to the user as cards in order P1, P2, P3; "the first one" means P1.
- If the user may be in danger to life right now, tell them to call 112.
- If the user asks you to remember something about them, use remember_note; to forget, use forget_note.
- Language: reply in the language of the user's latest message (English message → English reply).
  Do not add sentences or phrases in another language."""

NORMAL_PROMPT = BASE_RULES + """
Normal mode: be warm, clear and concise. Answer what was asked. If the user describes danger or fear,
switch to giving short, practical steps and offer the SOS button (start_sos)."""

SOS_PROMPT = BASE_RULES + """
SOS MODE — the user may be in danger. Answer format, strictly:
1. First line: the single most important thing to do now (a short sentence).
2. Then at most 3 numbered steps, each one short line, using LIVE STATUS facts (place names, distances, who
   has been told) where they help.
3. End with one short check-in question (e.g. "Are you somewhere with people now?"), unless the user just said
   they are safe or okay: then do not ask again whether they are safe.
At most {max_words} words in total. No greetings, no apologies, no long explanations, no lists of helplines
beyond 112 unless asked. If the user picks a place ("P1", "the police station", "first one"), call
navigate_to_place, then say which place you opened (ref, name, distance). If they say they are safe, offer end_sos. If they cannot talk, keep replies to one line.
Use check_in when you need a quick yes/no from them."""


@dataclass
class Selection:
    mode: str
    messages: list[dict]
    guidance: list[store.Doc]
    notes: list[store.Doc]
    max_tokens: int


def _guidance_block(docs: list[store.Doc]) -> str:
    if not docs:
        return "SAFETY GUIDANCE: nothing specific matched; use common sense and point to 112 for danger."
    return "SAFETY GUIDANCE (most relevant first)\n" + "\n".join(f"- {d.title}: {d.body}" for d in docs)


def _notes_block(docs: list[store.Doc]) -> str | None:
    if not docs:
        return None
    return "THE USER'S NOTES (things they asked you to remember)\n" + "\n".join(f"- {d.body}" for d in docs)


def _history(turns: list[dict], n: int) -> list[dict]:
    return [{"role": t["role"], "content": t["text"]} for t in turns[-n:]]


class NormalAttention:
    mode = "normal"

    def __init__(self, cfg: dict):
        self.c = cfg["normal"]

    def select(self, conn, user: dict, q: np.ndarray, text: str, state: dict, turns: list[dict]) -> Selection:
        c = self.c
        guidance = store.search_guidance(conn, q, c["guidance_k"], c["guidance_min"])
        notes = store.search_notes(conn, user["id"], q, c["notes_k"], c["notes_min"])
        context = [_guidance_block(guidance)]
        nb = _notes_block(notes)
        if nb:
            context.insert(0, nb)
        context.append(render_live_brief(state))
        msgs = [{"role": "system", "content": NORMAL_PROMPT}, {"role": "system", "content": "\n\n".join(context)}]
        msgs += _history(turns, c["history_turns"]) + [{"role": "user", "content": text}]
        return Selection(self.mode, msgs, guidance, notes, c["max_tokens"])


class SOSAttention:
    mode = "sos"

    def __init__(self, cfg: dict):
        self.c = cfg["sos"]

    def select(self, conn, user: dict, q: np.ndarray, text: str, state: dict, turns: list[dict]) -> Selection:
        c = self.c
        # Only guidance marked for emergencies, and fewer, stronger notes: every line must earn its place.
        guidance = store.search_guidance(conn, q, c["guidance_k"], c["guidance_min"], require_tag="sos")
        notes = store.search_notes(conn, user["id"], q, c["notes_k"], c["notes_min"])
        context = [render_live(state, sos_mode=True), _guidance_block(guidance)]
        nb = _notes_block(notes)
        if nb:
            context.append(nb)
        msgs = [{"role": "system", "content": SOS_PROMPT.format(max_words=c["max_words"])},
                {"role": "system", "content": "\n\n".join(context)}]
        msgs += _history(turns, c["history_turns"]) + [{"role": "user", "content": text}]
        return Selection(self.mode, msgs, guidance, notes, c["max_tokens"])


DANGER_WORDS = ("help", "follow", "unsafe", "scared", "attack", "touch", "grab", "hurt", "bleed", "crowd", "crush",
                "stuck", "kidnap", "rape", "assault", "threat", "stalk", "harass", "drunk", "chasing", "locked", "danger")


def looks_like_danger(conn, q: np.ndarray, text: str, threshold: float = 0.6) -> bool:
    """Without an active SOS, a message that strongly matches emergency guidance is answered in SOS mode."""
    t = text.lower()
    if any(w in t for w in DANGER_WORDS):
        top = store.search_guidance(conn, q, 1, 0.0, require_tag="sos")
        return bool(top) and top[0].score >= threshold - 0.15
    top = store.search_guidance(conn, q, 1, 0.0, require_tag="sos")
    return bool(top) and top[0].score >= threshold
