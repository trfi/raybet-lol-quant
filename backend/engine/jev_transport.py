"""Gemini Decisions API HTTP transport, strict host allowlist, and async TPM/RPM rate limiter."""
from __future__ import annotations

import asyncio
from collections import deque
import json
import time
from typing import Any
from urllib.parse import urlsplit

import httpx

ALLOWED_DECISION_HOST = "generativelanguage.googleapis.com"
DEFAULT_DECISION_BASE_URL = f"https://{ALLOWED_DECISION_HOST}"
DECISIONS_PATH = "/v1beta/decisions"


def validate_decision_base_url(base_url: str, *, allow_custom_host: bool = False) -> str:
    cleaned = (base_url or DEFAULT_DECISION_BASE_URL).strip().rstrip("/")
    parsed = urlsplit(cleaned)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if allow_custom_host:
        if scheme not in {"http", "https"} or not host:
            raise ValueError("Invalid Gemini Decision base URL")
        return cleaned
    if scheme != "https" or host != ALLOWED_DECISION_HOST:
        raise ValueError(
            f"Refusing to send GEMINI_API_KEY to non-Google host '{host or cleaned}'. "
            f"Only https://{ALLOWED_DECISION_HOST} is allowed."
        )
    return cleaned


def estimate_payload_tokens(input_text: str, questions: dict[str, Any]) -> int:
    q_text = json.dumps(questions, ensure_ascii=False, separators=(",", ":"))
    return max(16, int((len(input_text) + len(q_text)) / 3.5))


class _AsyncDecisionRateLimiter:
    """Process-wide sliding-window limiter guarding Google AI Studio RPM/TPM quotas."""

    def __init__(self, max_rpm: int = 180, max_tpm: int = 45_000, window_sec: float = 60.0) -> None:
        self.max_rpm = max(1, int(max_rpm))
        self.max_tpm = max(1_000, int(max_tpm))
        self.window_sec = float(window_sec)
        self._events: deque[tuple[float, int]] = deque()
        self._lock: asyncio.Lock | None = None
        self._lock_loop: asyncio.AbstractEventLoop | None = None

    def _get_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock = asyncio.Lock()
            self._lock_loop = loop
        return self._lock

    def _prune(self, now: float) -> None:
        cutoff = now - self.window_sec
        while self._events and self._events[0][0] <= cutoff:
            self._events.popleft()

    async def acquire(self, est_tokens: int) -> None:
        tokens = max(1, min(self.max_tpm, int(est_tokens)))
        lock = self._get_lock()
        while True:
            wait_sec = 0.0
            async with lock:
                now = time.monotonic()
                self._prune(now)
                cur_req = len(self._events)
                cur_tok = sum(t for _, t in self._events)
                if cur_req < self.max_rpm and (cur_tok + tokens) <= self.max_tpm:
                    self._events.append((now, tokens))
                    return
                if self._events:
                    oldest_ts = self._events[0][0]
                    wait_sec = max(0.05, min(3.0, (oldest_ts + self.window_sec) - now + 0.02))
                else:
                    self._events.append((now, tokens))
                    return
            await asyncio.sleep(wait_sec)

    def reset(self) -> None:
        self._events.clear()


_RATE_LIMITER = _AsyncDecisionRateLimiter()
_SHARED_CLIENT: httpx.AsyncClient | None = None
_SHARED_CLIENT_LOOP: asyncio.AbstractEventLoop | None = None


def _get_shared_client() -> httpx.AsyncClient:
    global _SHARED_CLIENT, _SHARED_CLIENT_LOOP
    loop = asyncio.get_running_loop()
    if _SHARED_CLIENT is None or _SHARED_CLIENT.is_closed or _SHARED_CLIENT_LOOP is not loop:
        _SHARED_CLIENT = httpx.AsyncClient(limits=httpx.Limits(max_connections=16, max_keepalive_connections=8))
        _SHARED_CLIENT_LOOP = loop
    return _SHARED_CLIENT


def reset_rate_limiter() -> None:
    global _SHARED_CLIENT, _SHARED_CLIENT_LOOP
    _RATE_LIMITER.reset()
    _SHARED_CLIENT = None
    _SHARED_CLIENT_LOOP = None


def _parse_retry_after(headers: Any) -> float:
    raw = headers.get("retry-after") if headers is not None else None
    if raw is not None:
        try:
            return max(0.2, min(3.0, float(raw)))
        except (TypeError, ValueError):
            pass
    return 1.5


async def post_decisions(
    *,
    base_url: str,
    api_key: str,
    model: str,
    input_text: str,
    questions: dict[str, Any],
    timeout_sec: float = 20.0,
    allow_custom_host: bool = False,
    max_retries_on_429: int = 1,
) -> tuple[httpx.Response, int]:
    safe_base = validate_decision_base_url(base_url, allow_custom_host=allow_custom_host)
    url = f"{safe_base}{DECISIONS_PATH}"
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    payload = {"model": model, "input": input_text, "questions": questions}
    est_tokens = estimate_payload_tokens(input_text, questions)

    t0 = time.perf_counter()
    resp: httpx.Response | None = None
    client = _get_shared_client()
    for attempt in range(max(0, int(max_retries_on_429)) + 1):
        await _RATE_LIMITER.acquire(est_tokens)
        resp = await client.post(url, headers=headers, json=payload, timeout=timeout_sec)
        if resp.status_code != 429 or attempt >= max_retries_on_429:
            break
        await asyncio.sleep(_parse_retry_after(resp.headers))

    assert resp is not None
    ms = int((time.perf_counter() - t0) * 1000)
    return resp, ms


__all__ = [
    "ALLOWED_DECISION_HOST",
    "DECISIONS_PATH",
    "DEFAULT_DECISION_BASE_URL",
    "estimate_payload_tokens",
    "post_decisions",
    "reset_rate_limiter",
    "validate_decision_base_url",
]
