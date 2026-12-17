"""Routes companion calls across several Groq API keys.

Keys come from GROQ_API_KEYS (comma-separated) and/or GROQ_API_KEY in .env. Each message goes to the next
key in turn (round robin), so the load is spread evenly. A key that hits its rate limit (429) rests until
the time Groq gives in Retry-After (or a default), and the call moves on to the next key at once; a key that
is refused (401/403) is set aside for an hour. Only when every key is resting does the companion fall back
to its built-in answers. Keys are never logged: only their last four characters.
"""
from __future__ import annotations

import os
import threading
import time

COOL_DOWN_S = 60          # 429 without a Retry-After header
REFUSED_S = 3600          # 401/403: probably a revoked key; try again later in case it was a blip
MAX_RETRY_AFTER_S = 3600  # daily-quota 429s can say "try again in hours"; recheck within an hour


def _keys_from_env() -> list[str]:
    raw = os.getenv("GROQ_API_KEYS", "")
    keys = [k.strip() for k in raw.split(",") if k.strip()]
    single = os.getenv("GROQ_API_KEY", "").strip()
    if single and single not in keys:
        keys.append(single)
    return keys


def tag(key: str) -> str:
    return "…" + key[-4:] if key else "-"


class KeyRouter:
    def __init__(self, keys: list[str] | None = None, clock=time.monotonic):
        self._fixed = keys
        self._clock = clock
        self._lock = threading.Lock()
        self._next = 0
        self._resting: dict[str, float] = {}      # key → time it may be used again
        self.uses: dict[str, int] = {}

    @property
    def keys(self) -> list[str]:
        return list(self._fixed) if self._fixed is not None else _keys_from_env()

    def available(self) -> int:
        now = self._clock()
        return sum(1 for k in self.keys if self._resting.get(k, 0) <= now)

    def order(self) -> list[str]:
        """Keys to try for one call: the next in turn first, then the others; resting keys left out."""
        keys = self.keys
        if not keys:
            return []
        with self._lock:
            start = self._next % len(keys)
            self._next = (start + 1) % len(keys)
            now = self._clock()
            ring = keys[start:] + keys[:start]
            return [k for k in ring if self._resting.get(k, 0) <= now]

    def next_free_in(self) -> float | None:
        """Seconds until the first resting key may be used again (None if there are no keys)."""
        keys = self.keys
        if not keys:
            return None
        now = self._clock()
        return max(0.0, min(self._resting.get(k, 0) - now for k in keys))

    def used(self, key: str) -> None:
        with self._lock:
            self.uses[key] = self.uses.get(key, 0) + 1

    def rate_limited(self, key: str, retry_after: str | None) -> float:
        try:
            wait = float(retry_after) if retry_after else COOL_DOWN_S
        except ValueError:
            wait = COOL_DOWN_S
        wait = max(1.0, min(wait, MAX_RETRY_AFTER_S))
        with self._lock:
            self._resting[key] = self._clock() + wait
        return wait

    def refused(self, key: str) -> None:
        with self._lock:
            self._resting[key] = self._clock() + REFUSED_S

    def status(self) -> list[dict]:
        now = self._clock()
        return [{"key": tag(k), "uses": self.uses.get(k, 0),
                 "resting_s": max(0, int(self._resting.get(k, 0) - now))} for k in self.keys]


router = KeyRouter()
