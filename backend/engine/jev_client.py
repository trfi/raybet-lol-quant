"""TypeSafe AI System One (Jev jev-latest) calibrated probabilistic evaluation client."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import hashlib
import time
from typing import Any

import httpx

from backend.config import load_jev_credentials
from backend.engine.jev_state import (
    _build_jev_cache_key,
    _build_jev_questions,
    _build_jev_state,
    calibrate_jev_market_probs,
    record_jev_usage,
)
from backend.engine.schemas import EngineMatchInput, MatchQuantitativeContext, ProviderHealthResult

_CACHE: OrderedDict[str, tuple[float, "JevBatchEvaluation"]] = OrderedDict()
_CACHE_TTL_SEC = 600.0
_CACHE_MAXSIZE = 512

_LAST_SUCCESS_AT: float = 0.0
_LAST_SUCCESS_MODEL: str = ""
_LAST_SUCCESS_LATENCY_MS: int = 0
_LAST_SUCCESS_FINGERPRINT: str = ""
_HEALTH_REUSE_TTL_SEC = 1800.0


def _cache_get(key: str) -> "JevBatchEvaluation | None":
    entry = _CACHE.get(key)
    if entry is None:
        return None
    if (time.time() - entry[0]) >= _CACHE_TTL_SEC:
        _CACHE.pop(key, None)
        return None
    _CACHE.move_to_end(key)
    return entry[1]


def _cache_set(key: str, val: "JevBatchEvaluation") -> None:
    now = time.time()
    for k in [k for k, (ts, _) in _CACHE.items() if (now - ts) >= _CACHE_TTL_SEC]:
        _CACHE.pop(k, None)
    _CACHE[key] = (now, val)
    _CACHE.move_to_end(key)
    while len(_CACHE) > _CACHE_MAXSIZE:
        _CACHE.popitem(last=False)


def _mark_jev_success(model: str, latency_ms: int, fingerprint: str) -> None:
    global _LAST_SUCCESS_AT, _LAST_SUCCESS_MODEL, _LAST_SUCCESS_LATENCY_MS, _LAST_SUCCESS_FINGERPRINT
    _LAST_SUCCESS_AT = time.time()
    _LAST_SUCCESS_MODEL = model
    _LAST_SUCCESS_LATENCY_MS = latency_ms
    _LAST_SUCCESS_FINGERPRINT = fingerprint


@dataclass
class JevBatchEvaluation:
    available: bool = False
    model_version: str = ""
    latency_ms: int = 0
    reliability_score: float | None = None
    market_probs: dict[str, list[float]] = field(default_factory=dict)
    error: str = ""


class JevClient:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout_sec: float = 20.0,
    ) -> None:
        creds = load_jev_credentials()
        self.api_key = api_key if api_key is not None else creds.api_key
        self.base_url = (base_url or creds.base_url or "https://api.typesafe.ai").rstrip("/")
        self.model = model or creds.model or "jev-latest"
        self.timeout_sec = timeout_sec

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    def _client_fingerprint(self) -> str:
        return hashlib.sha256(f"{self.base_url}|{self.model}|{self.api_key}".encode("utf-8")).hexdigest()[:16]

    async def check_health(self, force_ping: bool = False) -> ProviderHealthResult:
        if not self.is_configured:
            return ProviderHealthResult(provider="jev", status="unconfigured", latency_ms=0, message="Missing TypeSafe API key")
        fp = self._client_fingerprint()
        if (
            not force_ping
            and _LAST_SUCCESS_AT > 0.0
            and (time.time() - _LAST_SUCCESS_AT) < _HEALTH_REUSE_TTL_SEC
            and (not _LAST_SUCCESS_FINGERPRINT or _LAST_SUCCESS_FINGERPRINT == fp)
        ):
            mdl = _LAST_SUCCESS_MODEL or self.model
            return ProviderHealthResult(provider="jev", status="healthy", latency_ms=_LAST_SUCCESS_LATENCY_MS, model=mdl, message=f"TypeSafe Jev {mdl} ready (cached)")
        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.post(
                    f"{self.base_url}/v1/systemone",
                    headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                    json={"model": self.model, "state": {"ping": "lol_quant_healthcheck", "prior": 0.5}, "questions": {"ok": {"type": "noul", "instructions": "Is the system ready?"}}},
                )
            ms = int((time.perf_counter() - t0) * 1000)
            if resp.status_code == 200:
                body = resp.json()
                resolved = str(body.get("model", self.model))
                _mark_jev_success(resolved, ms, fp)
                await record_jev_usage(body, resp.headers, resolved, "healthcheck", "", 1, ms)
                return ProviderHealthResult(provider="jev", status="healthy", latency_ms=ms, model=resolved, message=f"TypeSafe Jev {resolved} ready")
            return ProviderHealthResult(provider="jev", status="degraded", latency_ms=ms, model=self.model, message=f"Jev HTTP {resp.status_code}")
        except Exception as exc:
            ms = int((time.perf_counter() - t0) * 1000)
            return ProviderHealthResult(provider="jev", status="offline", latency_ms=ms, model=self.model, message=f"Jev error: {type(exc).__name__}")

    async def evaluate_match_markets(
        self,
        match: EngineMatchInput,
        ctx: MatchQuantitativeContext,
        candidate_markets: list[dict[str, Any]],
    ) -> JevBatchEvaluation:
        if not self.is_configured or not candidate_markets:
            return JevBatchEvaluation(available=False, error="unconfigured_or_empty")

        selected = candidate_markets[:20]
        state = _build_jev_state(match, ctx, selected)
        questions = _build_jev_questions(match, selected)
        if not questions:
            return JevBatchEvaluation(available=False)

        cache_key = _build_jev_cache_key(self.model, state, questions)
        if (cached := _cache_get(cache_key)) is not None:
            return cached

        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
                resp = await client.post(
                    f"{self.base_url}/v1/systemone",
                    headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                    json={"model": self.model, "state": state, "questions": questions},
                )
            ms = int((time.perf_counter() - t0) * 1000)
            if resp.status_code != 200:
                return JevBatchEvaluation(available=False, latency_ms=ms, error=f"HTTP {resp.status_code}")

            body = resp.json()
            resolved = str(body.get("model", self.model))
            _mark_jev_success(resolved, ms, self._client_fingerprint())
            await record_jev_usage(body, resp.headers, resolved, "match_eval", match.match_id, len(questions), ms)

            answers = body.get("answers", {})
            rel_ans = answers.get("data_edge_reliability", {})
            rel_score = float(rel_ans["score"]) / 3.0 if "score" in rel_ans else None

            market_probs: dict[str, list[float]] = {}
            default_rel = float(ctx.data_reliability or 0.5)
            for item in selected:
                mid = item["market_id"]
                ans = answers.get(f"m_{mid}")
                if not isinstance(ans, dict):
                    continue
                eff_rel = float(item.get("eff_reliability", default_rel))
                if ans.get("type") == "noul" and "noul" in ans:
                    p0 = min(0.99, max(0.01, float(ans["noul"])))
                    raw_vec = [p0, 1.0 - p0]
                elif ans.get("type") == "choice" and isinstance(ans.get("probabilities"), dict):
                    probs_map = ans["probabilities"]
                    raw_vec = [max(1e-4, float(probs_map.get(lbl, 0.0))) for lbl in item["labels"]]
                else:
                    continue
                market_probs[mid] = calibrate_jev_market_probs(
                    raw_vec, item.get("devig_probs"), item.get("stat_probs"), eff_reliability=eff_rel
                )

            out = JevBatchEvaluation(available=True, model_version=resolved, latency_ms=ms, reliability_score=rel_score, market_probs=market_probs)
            _cache_set(cache_key, out)
            return out
        except Exception as exc:
            return JevBatchEvaluation(available=False, latency_ms=int((time.perf_counter() - t0) * 1000), error=type(exc).__name__)


__all__ = ["JevBatchEvaluation", "JevClient", "_build_jev_cache_key", "_build_jev_questions", "_build_jev_state"]
