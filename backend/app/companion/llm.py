"""Groq (OpenAI-compatible) chat client with tool calling, for the companion.

Keys come from GROQ_API_KEYS / GROQ_API_KEY in .env and are used in turn (keys.py). When there is no key,
every key is at its limit, or the network is down, CompanionLLMError is raised and the companion falls back
to its built-in script.
"""
from __future__ import annotations

import logging
import time
from typing import Protocol

import httpx

from .. import settings as S
from .keys import KeyRouter, router as default_router, tag

log = logging.getLogger("haven")


class CompanionLLMError(RuntimeError):
    pass


class ChatLLM(Protocol):
    def chat(self, messages: list[dict], tools: list[dict] | None = None, max_tokens: int = 700) -> dict:
        """Returns the assistant message: {"content": str | None, "tool_calls": [...] | None}."""


class GroqClient:
    def __init__(self, cfg: dict | None = None, router: KeyRouter | None = None):
        self.cfg = cfg or S.SETTINGS["companion"]
        self.router = router or default_router
        self._http: httpx.Client | None = None
        self.sleep = time.sleep

    def _client(self) -> httpx.Client:
        if self._http is None:
            self._http = httpx.Client(base_url=self.cfg["base_url"].rstrip("/"), timeout=self.cfg["timeout_s"],
                                      trust_env=False)
        return self._http

    def chat(self, messages: list[dict], tools: list[dict] | None = None, max_tokens: int = 700) -> dict:
        """One call through the key router. If every key is resting but one is free again within
        `wait_for_key_s` (per-minute limits clear quickly), wait for it once rather than fall back."""
        try:
            return self._chat_once(messages, tools, max_tokens)
        except CompanionLLMError as e:
            wait = self.router.next_free_in()
            if "limit" not in str(e) or wait is None or wait > self.cfg.get("wait_for_key_s", 6):
                raise
            log.info("companion: every key resting; waiting %.1f s for the first to free up", wait)
            self.sleep(wait + 0.2)
            return self._chat_once(messages, tools, max_tokens)

    def _chat_once(self, messages: list[dict], tools: list[dict] | None, max_tokens: int) -> dict:
        keys = self.router.order()
        if not keys:
            if not self.router.keys:
                raise CompanionLLMError("no API key (set GROQ_API_KEYS or GROQ_API_KEY in .env)")
            raise CompanionLLMError("every AI key has reached its limit for now")
        body = {"model": self.cfg["model"], "messages": messages, "temperature": self.cfg["temperature"],
                "max_completion_tokens": max_tokens, "reasoning_effort": self.cfg.get("reasoning_effort", "low")}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        last_error = "the AI service could not produce a valid answer"
        for key in keys:
            for attempt in range(2):
                try:
                    r = self._client().post("/chat/completions", json=body, headers={"Authorization": f"Bearer {key}"})
                except httpx.HTTPError as e:
                    raise CompanionLLMError(f"cannot reach the AI service ({e.__class__.__name__})")
                self.router.used(key)
                if r.status_code == 200:
                    msg = r.json()["choices"][0]["message"]
                    return {"content": msg.get("content"), "tool_calls": msg.get("tool_calls") or None}
                text = r.text[:300]
                # gpt-oss on Groq sometimes produces a malformed tool call; one retry usually fixes it.
                if r.status_code == 400 and "tool_use_failed" in text and attempt == 0:
                    continue
                break
            if r.status_code == 429:
                wait = self.router.rate_limited(key, r.headers.get("retry-after"))
                log.info("companion key %s rate-limited; resting %.0f s, trying the next key", tag(key), wait)
                last_error = "every AI key has reached its limit for now"
                continue
            if r.status_code in (401, 403):
                self.router.refused(key)
                log.warning("companion key %s was refused; set aside, trying the next key", tag(key))
                last_error = "the AI keys were refused"
                continue
            if r.status_code >= 500:
                last_error = f"the AI service returned an error ({r.status_code})"
                continue
            raise CompanionLLMError(f"the AI service returned an error ({r.status_code})")
        raise CompanionLLMError(last_error)


_client: GroqClient | None = None


def get_llm() -> ChatLLM:
    global _client
    if _client is None:
        _client = GroqClient()
    return _client
