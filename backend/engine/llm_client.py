"""OpenAI-compatible reasoning LLM client with dynamic runtime model selection and usage tracking."""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass, field
import hashlib
import json
import time
from typing import Any

import httpx

from backend.config import get_config_store, get_settings, load_llm_credentials, load_llm_fallback_credentials
from backend.engine.llm_models import (
    DEFAULT_LLM_MODEL,
    PREFERRED_LLM_MODELS,
    list_available_fallback_llm_models,
    list_available_llm_models,
)
from backend.engine.schemas import EngineMatchInput, MatchQuantitativeContext, ProviderHealthResult
from backend.engine.usage_tracker import AiUsageEvent, emit_usage_event, estimate_usage_cost, extract_api_reported_cost
from backend.proxy_pool import get_proxy_pool, is_proxy_error

_LLM_CACHE: OrderedDict[str, tuple[float, "LlmBatchEvaluation"]] = OrderedDict()
_LLM_CACHE_TTL_SEC = 600.0
_LLM_CACHE_MAXSIZE = 512

_DISAMBIG_CACHE: OrderedDict[tuple[str, str, tuple[str, ...]], tuple[float, str | None]] = OrderedDict()
_DISAMBIG_CACHE_TTL_SEC = 86400.0
_DISAMBIG_CACHE_MAXSIZE = 512


def _quantize(val: float, step: float) -> float:
    return round(round(float(val) / step) * step, 4)


def _lru_get(cache: OrderedDict[Any, tuple[float, Any]], key: Any, ttl_sec: float) -> tuple[bool, Any]:
    entry = cache.get(key)
    if entry is None:
        return False, None
    if (time.time() - entry[0]) >= ttl_sec:
        cache.pop(key, None)
        return False, None
    cache.move_to_end(key)
    return True, entry[1]


def _lru_set(cache: OrderedDict[Any, tuple[float, Any]], key: Any, value: Any, maxsize: int, ttl_sec: float) -> None:
    now = time.time()
    expired = [k for k, (ts, _) in cache.items() if (now - ts) >= ttl_sec]
    for k in expired:
        cache.pop(k, None)
    cache[key] = (now, value)
    cache.move_to_end(key)
    while len(cache) > maxsize:
        cache.popitem(last=False)


def _build_llm_cache_key(model: str, payload_summary: dict[str, Any]) -> str:
    q_cands = []
    for c in payload_summary.get("candidates", []):
        qc = dict(c)
        if "odds" in qc and qc["odds"] is not None:
            qc["odds"] = _quantize(float(qc["odds"]), 0.05)
        for prob_key in ("devig_prob", "devig_p", "stat_prob", "stat_p", "pre_ensemble_prob"):
            if prob_key in qc and qc[prob_key] is not None:
                qc[prob_key] = _quantize(float(qc[prob_key]), 0.02)
        q_cands.append(qc)
    q_payload = {
        **payload_summary,
        "data_reliability": _quantize(float(payload_summary.get("data_reliability", 0.0)), 0.02),
        "candidates": q_cands,
    }
    return hashlib.sha256(json.dumps({"model": model, "p": q_payload}, sort_keys=True).encode("utf-8")).hexdigest()


@dataclass
class LlmMarketNote:
    log_odds_delta: float = 0.0
    reasoning_vi: str = ""


@dataclass
class LlmBatchEvaluation:
    available: bool = False
    model_used: str = ""
    latency_ms: int = 0
    is_anomaly: bool = False
    anomaly_warning_vi: str = ""
    market_notes: dict[str, LlmMarketNote] = field(default_factory=dict)
    error: str = ""


def _parse_json_object(content: Any) -> dict[str, Any]:
    if isinstance(content, dict):
        return content
    text = str(content or "").strip()
    if not text:
        raise ValueError("Empty LLM response content")
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end <= start:
            raise
        parsed = json.loads(text[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("Expected JSON object from LLM")
    return parsed


class LlmClient:
    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout_sec: float = 28.0,
        fallback_base_url: str | None = None,
        fallback_api_key: str | None = None,
        fallback_model: str | None = None,
    ) -> None:
        data_dir = get_settings().data_dir
        creds = load_llm_credentials(data_dir=data_dir)
        fb_creds = load_llm_fallback_credentials(data_dir=data_dir)
        self.base_url = (base_url if base_url is not None else creds.base_url).rstrip("/")
        self.api_key = api_key if api_key is not None else creds.api_key
        self._explicit_model = (model or "").strip()
        self._creds_model = (getattr(creds, "model", "") or "").strip()

        self.fallback_base_url = (fallback_base_url if fallback_base_url is not None else fb_creds.base_url).rstrip("/")
        self.fallback_api_key = fallback_api_key if fallback_api_key is not None else fb_creds.api_key
        self._explicit_fallback_model = (fallback_model or "").strip()
        self._creds_fallback_model = (getattr(fb_creds, "model", "") or "").strip()
        self._discovered_fallback_model = ""
        self.timeout_sec = timeout_sec

    @property
    def model(self) -> str:
        if self._explicit_model:
            return self._explicit_model
        configured = (get_settings().llm_model or "").strip()
        return configured or self._creds_model or DEFAULT_LLM_MODEL

    @property
    def fallback_model(self) -> str:
        if self._explicit_fallback_model:
            return self._explicit_fallback_model
        configured = (getattr(get_settings(), "llm_fallback_model", "") or "").strip()
        if configured:
            return configured
        if self._creds_fallback_model:
            return self._creds_fallback_model
        return self._discovered_fallback_model or "gpt-4o-mini"

    @property
    def has_primary(self) -> bool:
        return bool(self.base_url and self.api_key)

    @property
    def has_fallback(self) -> bool:
        return bool(
            getattr(get_settings(), "llm_fallback_enabled", True)
            and self.fallback_base_url
            and self.fallback_api_key
        )

    @property
    def is_configured(self) -> bool:
        return bool(self.has_primary or self.has_fallback)

    def _proxy_candidates(self) -> list[str | None]:
        proxies = get_config_store().effective_proxies()
        return list(proxies) if proxies else [None]

    async def _http_get_with_failover(
        self,
        url: str,
        *,
        headers: dict[str, str],
        timeout: float,
    ) -> httpx.Response:
        pool = get_proxy_pool()
        proxies = self._proxy_candidates()
        last_exc: Exception | None = None
        for current_proxy in proxies:
            client_kwargs: dict[str, Any] = {"timeout": timeout}
            if current_proxy:
                client_kwargs["proxy"] = current_proxy
            try:
                async with httpx.AsyncClient(**client_kwargs) as client:
                    resp = await client.get(url, headers=headers)
                if resp.status_code == 407:
                    raise httpx.ProxyError("HTTP 407 Proxy Authentication Required")
                if current_proxy:
                    pool.report_success(current_proxy)
                return resp
            except Exception as exc:
                last_exc = exc
                if current_proxy and is_proxy_error(exc):
                    pool.report_failure(current_proxy, str(exc))
                    continue
                raise
        if last_exc is not None:
            raise last_exc
        raise httpx.ConnectError("No available proxy for LLM GET request")

    async def _http_post_with_failover(
        self,
        url: str,
        *,
        headers: dict[str, str],
        json_body: dict[str, Any],
        timeout: float,
    ) -> httpx.Response:
        pool = get_proxy_pool()
        proxies = self._proxy_candidates()
        last_exc: Exception | None = None
        for current_proxy in proxies:
            client_kwargs: dict[str, Any] = {"timeout": timeout}
            if current_proxy:
                client_kwargs["proxy"] = current_proxy
            try:
                async with httpx.AsyncClient(**client_kwargs) as client:
                    resp = await client.post(url, headers=headers, json=json_body)
                if resp.status_code == 407:
                    raise httpx.ProxyError("HTTP 407 Proxy Authentication Required")
                if current_proxy:
                    pool.report_success(current_proxy)
                return resp
            except Exception as exc:
                last_exc = exc
                if current_proxy and is_proxy_error(exc):
                    pool.report_failure(current_proxy, str(exc))
                    continue
                raise
        if last_exc is not None:
            raise last_exc
        raise httpx.ConnectError("No available proxy for LLM POST request")

    async def _post_chat_completion(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
        timeout: float,
        compat_retry: bool = False,
    ) -> tuple[httpx.Response | None, int]:
        url = f"{base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        base_messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        payload_variants: list[dict[str, Any]] = [
            {
                "model": model,
                "messages": base_messages,
                "response_format": {"type": "json_object"},
                "reasoning_effort": "low",
            }
        ]
        if compat_retry:
            payload_variants.append(
                {
                    "model": model,
                    "messages": base_messages,
                    "response_format": {"type": "json_object"},
                }
            )
            payload_variants.append(
                {
                    "model": model,
                    "messages": base_messages,
                }
            )

        last_resp: httpx.Response | None = None
        total_ms = 0
        for idx, payload in enumerate(payload_variants):
            t0 = time.perf_counter()
            resp = await self._http_post_with_failover(url, headers=headers, json_body=payload, timeout=timeout)
            total_ms = int((time.perf_counter() - t0) * 1000)
            last_resp = resp
            if resp.status_code == 200:
                return resp, total_ms
            if resp.status_code in (400, 422) and idx + 1 < len(payload_variants):
                continue
            return resp, total_ms
        return last_resp, total_ms

    async def _probe_models_endpoint(
        self,
        base_url: str,
        api_key: str,
    ) -> tuple[bool, int | None, list[str], int, str]:
        t0 = time.perf_counter()
        try:
            resp = await self._http_get_with_failover(
                f"{base_url}/models",
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=12.0,
            )
            ms = int((time.perf_counter() - t0) * 1000)
            if resp.status_code == 200:
                raw = resp.json()
                raw_items = raw.get("data") or raw.get("models") or [] if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
                ids = [
                    str(m.get("id") if isinstance(m, dict) else m).strip()
                    for m in raw_items
                    if (isinstance(m, dict) and m.get("id")) or isinstance(m, str)
                ]
                return True, 200, [i for i in ids if i], ms, ""
            return False, resp.status_code, [], ms, f"HTTP {resp.status_code}"
        except Exception as exc:
            ms = int((time.perf_counter() - t0) * 1000)
            return False, None, [], ms, type(exc).__name__

    async def check_health(self) -> ProviderHealthResult:
        if not self.is_configured:
            return ProviderHealthResult(provider="llm", status="unconfigured", latency_ms=0, message="Missing LLM credentials")

        active = self.model
        if not self.has_fallback:
            ok, status_code, ids_list, ms, err = await self._probe_models_endpoint(self.base_url, self.api_key)
            if ok:
                ids = set(ids_list)
                chosen = active if (not ids or active in ids) else next((m for m in PREFERRED_LLM_MODELS if m in ids), active)
                return ProviderHealthResult(provider="llm", status="healthy", latency_ms=ms, model=chosen, message=f"Reasoning model {chosen} online")
            if status_code is not None:
                return ProviderHealthResult(provider="llm", status="degraded", latency_ms=ms, model=active, message=f"LLM HTTP {status_code}")
            return ProviderHealthResult(provider="llm", status="offline", latency_ms=ms, model=active, message=f"LLM error: {err}")

        primary_coro = (
            self._probe_models_endpoint(self.base_url, self.api_key)
            if self.has_primary
            else asyncio.sleep(0, result=(False, None, [], 0, "unconfigured"))
        )
        fallback_coro = self._probe_models_endpoint(self.fallback_base_url, self.fallback_api_key)
        (p_ok, p_code, p_ids, p_ms, p_err), (f_ok, f_code, f_ids, f_ms, f_err) = await asyncio.gather(
            primary_coro,
            fallback_coro,
        )

        if f_ok and f_ids and not self._discovered_fallback_model:
            self._discovered_fallback_model = f_ids[0]

        p_id_set = set(p_ids)
        chosen_primary = active if (not p_id_set or active in p_id_set) else next((m for m in PREFERRED_LLM_MODELS if m in p_id_set), active)
        chosen_fallback = self.fallback_model

        if p_ok and f_ok:
            return ProviderHealthResult(
                provider="llm",
                status="healthy",
                latency_ms=p_ms,
                model=chosen_primary,
                message=f"Primary {chosen_primary} online | Fallback {chosen_fallback} ready",
            )
        if p_ok and not f_ok:
            return ProviderHealthResult(
                provider="llm",
                status="healthy",
                latency_ms=p_ms,
                model=chosen_primary,
                message=f"Primary {chosen_primary} online (Fallback lỗi)",
            )
        if not p_ok and f_ok:
            return ProviderHealthResult(
                provider="llm",
                status="degraded",
                latency_ms=f_ms,
                model=chosen_fallback,
                message=f"Primary lỗi -> Fallback {chosen_fallback} sẵn sàng",
            )

        status = "degraded" if (p_code is not None or f_code is not None) else "offline"
        return ProviderHealthResult(
            provider="llm",
            status=status,
            latency_ms=max(p_ms, f_ms),
            model=active,
            message=f"Primary ({p_err}) & Fallback ({f_err}) lỗi",
        )

    async def test_provider(self, slot: str, model_override: str | None = None) -> dict[str, Any]:
        slot_norm = (slot or "primary").strip().lower()
        if slot_norm not in {"primary", "fallback"}:
            raise ValueError(f"Unsupported LLM provider slot: {slot}")

        if slot_norm == "primary":
            base_url = self.base_url
            api_key = self.api_key
            target_model = (model_override or "").strip() or self.model
            label = "Provider #1"
        else:
            base_url = self.fallback_base_url
            api_key = self.fallback_api_key
            target_model = (model_override or "").strip() or self.fallback_model
            label = "Provider #2"

        if not (base_url and api_key):
            return {
                "ok": False,
                "provider_slot": slot_norm,
                "configured": False,
                "model": target_model,
                "resolved_model": "",
                "latency_ms": 0,
                "status_code": None,
                "message": f"{label} chưa được cấu hình thông tin kết nối.",
            }

        t0 = time.perf_counter()
        try:
            resp, ms = await self._post_chat_completion(
                base_url=base_url,
                api_key=api_key,
                model=target_model,
                system_prompt="Reply with valid JSON only.",
                user_prompt='Return exactly {"ok": true}',
                timeout=min(18.0, self.timeout_sec),
                compat_retry=True,
            )
            if resp is None:
                return {
                    "ok": False,
                    "provider_slot": slot_norm,
                    "configured": True,
                    "model": target_model,
                    "resolved_model": "",
                    "latency_ms": ms,
                    "status_code": None,
                    "message": f"{label} không nhận được phản hồi.",
                }

            if resp.status_code != 200:
                err_excerpt = ""
                try:
                    err_body = resp.json()
                    if isinstance(err_body, dict):
                        err_obj = err_body.get("error")
                        if isinstance(err_obj, dict):
                            err_excerpt = str(err_obj.get("message") or "")
                        elif err_obj:
                            err_excerpt = str(err_obj)
                        else:
                            err_excerpt = str(err_body.get("detail") or err_body.get("message") or "")
                except Exception:
                    err_excerpt = (resp.text or "").strip()
                err_excerpt = err_excerpt[:140].strip()
                msg = f"{label} lỗi HTTP {resp.status_code}" + (f": {err_excerpt}" if err_excerpt else "")
                return {
                    "ok": False,
                    "provider_slot": slot_norm,
                    "configured": True,
                    "model": target_model,
                    "resolved_model": "",
                    "latency_ms": ms,
                    "status_code": resp.status_code,
                    "message": msg,
                }

            body = resp.json()
            resolved_model = str(body.get("model") or target_model)
            await _record_llm_usage(body, resp.headers, resolved_model, "", ms, call_type="healthcheck")
            choices = body.get("choices") or []
            if not choices or not isinstance(choices[0], dict):
                return {
                    "ok": False,
                    "provider_slot": slot_norm,
                    "configured": True,
                    "model": target_model,
                    "resolved_model": resolved_model,
                    "latency_ms": ms,
                    "status_code": 200,
                    "message": f"{label} trả phản hồi không hợp lệ (thiếu choices).",
                }
            return {
                "ok": True,
                "provider_slot": slot_norm,
                "configured": True,
                "model": target_model,
                "resolved_model": resolved_model,
                "latency_ms": ms,
                "status_code": 200,
                "message": f"{label} hoạt động tốt ({resolved_model} • {ms} ms).",
            }
        except Exception as exc:
            ms = int((time.perf_counter() - t0) * 1000)
            return {
                "ok": False,
                "provider_slot": slot_norm,
                "configured": True,
                "model": target_model,
                "resolved_model": "",
                "latency_ms": ms,
                "status_code": None,
                "message": f"{label} lỗi kết nối ({type(exc).__name__}).",
            }

    async def evaluate_match_context(
        self,
        match: EngineMatchInput,
        ctx: MatchQuantitativeContext,
        candidate_picks: list[dict[str, Any]],
    ) -> LlmBatchEvaluation:
        if not self.is_configured or not candidate_picks:
            return LlmBatchEvaluation(available=False, error="unconfigured_or_empty")

        active_model = self.model
        payload_summary = {
            "match": f"{match.team_a} vs {match.team_b}",
            "tournament": match.tournament,
            "bo_format": f"BO{match.bo_format}",
            "data_reliability": round(ctx.data_reliability or 0.0, 3),
            "is_showmatch": ctx.is_showmatch,
            "sample_games": {"team_a": ctx.team_a.sample_games, "team_b": ctx.team_b.sample_games},
            "elo": {"team_a": round(ctx.team_a.elo, 1), "team_b": round(ctx.team_b.elo, 1)},
            "avg_total_kills": {"team_a": round(ctx.team_a.avg_total_kills, 2), "team_b": round(ctx.team_b.avg_total_kills, 2)},
            "pre_10m_kills": {"team_a": round(ctx.team_a.pre_10m_kills_avg, 2), "team_b": round(ctx.team_b.pre_10m_kills_avg, 2)},
            "candidates": candidate_picks[:12],
        }
        fb_cache_tag = f"{self.fallback_base_url}|{self.fallback_model}" if self.has_fallback else ""
        cache_model_identity = f"{self.base_url}|{active_model}|{fb_cache_tag}"
        cache_key = _build_llm_cache_key(cache_model_identity, payload_summary)
        hit, cached = _lru_get(_LLM_CACHE, cache_key, _LLM_CACHE_TTL_SEC)
        if hit:
            return cached

        system_prompt = "You are an institutional esports quantitative analyst. Output valid JSON only."
        user_prompt = (
            "Analyze this pre-match League of Legends dataset and return a strict JSON object with keys: "
            "\"is_anomaly\" (boolean: true if showmatch/caster cup/zero pro history), "
            "\"anomaly_warning_vi\" (string in Vietnamese, empty if none), and "
            "\"selections\" (map of selection_id -> {\"log_odds_delta\": float in [-0.25, 0.25], \"reasoning_vi\": concise 1-2 sentence Vietnamese quant rationale citing stats vs de-vigged odds}). "
            "If data_reliability < 0.25 or sample_games == 0, set log_odds_delta to 0.0 and warn against fake edges.\n"
            f"Dataset JSON:\n{json.dumps(payload_summary, ensure_ascii=False)}"
        )

        attempts: list[tuple[str, str, str, bool]] = []
        if self.has_primary:
            models_to_try = [active_model] + [m for m in PREFERRED_LLM_MODELS[:2] if m != active_model]
            for cand_model in models_to_try:
                attempts.append((self.base_url, self.api_key, cand_model, False))
        if self.has_fallback:
            attempts.append((self.fallback_base_url, self.fallback_api_key, self.fallback_model, True))

        for target_base, target_key, cand_model, use_compat_retry in attempts:
            try:
                resp, ms = await self._post_chat_completion(
                    base_url=target_base,
                    api_key=target_key,
                    model=cand_model,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    timeout=self.timeout_sec,
                    compat_retry=use_compat_retry,
                )
                if resp is None or resp.status_code != 200:
                    continue
                body = resp.json()
                resolved_model = str(body.get("model") or cand_model)
                await _record_llm_usage(body, resp.headers, resolved_model, match.match_id, ms)

                parsed = _parse_json_object(body["choices"][0]["message"]["content"])
                notes = {
                    str(sid): LlmMarketNote(
                        log_odds_delta=max(-0.25, min(0.25, float(item.get("log_odds_delta") or 0.0))),
                        reasoning_vi=str(item.get("reasoning_vi") or "").strip(),
                    )
                    for sid, item in (parsed.get("selections") or {}).items()
                    if isinstance(item, dict)
                }
                out = LlmBatchEvaluation(
                    available=True,
                    model_used=resolved_model,
                    latency_ms=ms,
                    is_anomaly=bool(parsed.get("is_anomaly", False)),
                    anomaly_warning_vi=str(parsed.get("anomaly_warning_vi") or "").strip(),
                    market_notes=notes,
                )
                _lru_set(_LLM_CACHE, cache_key, out, _LLM_CACHE_MAXSIZE, _LLM_CACHE_TTL_SEC)
                return out
            except Exception:
                continue
        return LlmBatchEvaluation(available=False, latency_ms=0, error="llm_request_failed")

    async def disambiguate_team_name(
        self,
        raw_name: str,
        tournament: str,
        candidates: list[str],
    ) -> str | None:
        clean_raw = (raw_name or "").strip()
        clean_tourn = (tournament or "").strip()
        clean_cands = [c.strip() for c in dict.fromkeys(candidates or []) if c and c.strip()][:8]
        if not self.is_configured or not clean_raw or not clean_cands:
            return None

        cache_key = (clean_raw.lower(), clean_tourn.lower(), tuple(clean_cands))
        hit, cached_val = _lru_get(_DISAMBIG_CACHE, cache_key, _DISAMBIG_CACHE_TTL_SEC)
        if hit:
            return cached_val

        system_prompt = "You resolve esports team names. Output valid JSON only."
        prompt = (
            "Select the single matching canonical League of Legends team from Candidates for the sportsbook Raw team name, "
            "or null if none refer to the same team.\n"
            f"Raw team: {clean_raw}\n"
            f"Tournament: {clean_tourn or 'Unknown'}\n"
            f"Candidates: {json.dumps(clean_cands, ensure_ascii=False)}\n"
            'Output strict JSON only: {"matched": "<exact candidate string or null>"}'
        )
        cand_by_lower = {c.lower(): c for c in clean_cands}
        active_model = self.model
        attempts: list[tuple[str, str, str, bool]] = []
        if self.has_primary:
            models_to_try = [active_model] + [m for m in PREFERRED_LLM_MODELS[:2] if m != active_model]
            for cand_model in models_to_try:
                attempts.append((self.base_url, self.api_key, cand_model, False))
        if self.has_fallback:
            attempts.append((self.fallback_base_url, self.fallback_api_key, self.fallback_model, True))

        req_timeout = min(15.0, self.timeout_sec)
        for target_base, target_key, cand_model, use_compat_retry in attempts:
            try:
                resp, ms = await self._post_chat_completion(
                    base_url=target_base,
                    api_key=target_key,
                    model=cand_model,
                    system_prompt=system_prompt,
                    user_prompt=prompt,
                    timeout=req_timeout,
                    compat_retry=use_compat_retry,
                )
                if resp is None or resp.status_code != 200:
                    continue
                body = resp.json()
                resolved_model = str(body.get("model") or cand_model)
                await _record_llm_usage(body, resp.headers, resolved_model, "", ms)
                parsed = _parse_json_object(body["choices"][0]["message"]["content"])
                picked = parsed.get("matched")
                resolved: str | None = None
                if isinstance(picked, str):
                    p_str = picked.strip()
                    if p_str in clean_cands:
                        resolved = p_str
                    elif p_str.lower() in cand_by_lower:
                        resolved = cand_by_lower[p_str.lower()]
                _lru_set(_DISAMBIG_CACHE, cache_key, resolved, _DISAMBIG_CACHE_MAXSIZE, _DISAMBIG_CACHE_TTL_SEC)
                return resolved
            except Exception:
                continue
        return None


async def _record_llm_usage(
    body: dict[str, Any],
    headers: Any,
    model: str,
    match_id: str,
    latency_ms: int,
    *,
    call_type: str = "match_eval",
) -> None:
    usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
    in_tok = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    out_tok = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    tot_tok = int(usage.get("total_tokens") or (in_tok + out_tok))
    p_det = usage.get("prompt_tokens_details") if isinstance(usage.get("prompt_tokens_details"), dict) else {}
    c_det = usage.get("completion_tokens_details") if isinstance(usage.get("completion_tokens_details"), dict) else {}
    cached_tok = int(p_det.get("cached_tokens") or 0)
    reason_tok = int(c_det.get("reasoning_tokens") or 0)
    api_cost = extract_api_reported_cost(body, headers)
    cost_usd, cost_src = estimate_usage_cost("llm", model, in_tok, out_tok, cached_input_tokens=cached_tok, api_cost_usd=api_cost)
    await emit_usage_event(
        AiUsageEvent(
            provider="llm", model=model, call_type=call_type, match_id=match_id,  # type: ignore[arg-type]
            input_tokens=in_tok, output_tokens=out_tok, total_tokens=tot_tok,
            cached_input_tokens=cached_tok, reasoning_tokens=reason_tok,
            question_count=0, cost_usd=cost_usd, cost_source=cost_src, latency_ms=latency_ms,
        )
    )


def build_default_reasoning_vi(
    *,
    market_name_vi: str,
    selection_name_vi: str,
    round_label: str,
    win_prob: float,
    devig_prob: float,
    ev_pct: float,
    stat_prob: float | None,
    jev_prob: float | None,
    data_reliability: float,
    is_modelable: bool,
    market_type: str = "",
) -> str:
    if not is_modelable:
        if market_type == "kills_odd_even":
            return "Kèo Chẵn/Lẻ mang tính nhiễu ngẫu nhiên thuần túy (~50/50 sau khử biên), hệ thống tự động loại bỏ (NO_EDGE / SKIP)."
        return "Kèo phụ ngẫu nhiên / thiếu biến mục tiêu định lượng ổn định: hệ thống tự động bỏ qua (NO_EDGE / SKIP)."
    if data_reliability < 0.25:
        return f"Dữ liệu lịch sử mỏng (độ tin cậy {data_reliability:.0%}); xác suất tổng hợp ({win_prob:.1%}) được co mạnh về xác suất khử biên thị trường ({devig_prob:.1%}) để tránh tín hiệu ảo."
    parts = [f"[{round_label} - {market_name_vi}: {selection_name_vi}] Xác suất thắng tổng hợp đạt {win_prob:.1%} so với thị trường khử biên {devig_prob:.1%} (EV {ev_pct:+.1f}%)."]
    if stat_prob is not None and jev_prob is not None:
        parts.append(f"Mô hình định lượng ({stat_prob:.1%}) và TypeSafe Jev ({jev_prob:.1%}) đồng thuận về độ lệch giá trị.")
    elif stat_prob is not None:
        parts.append(f"Mô hình định lượng ước tính xác suất thực đạt {stat_prob:.1%} (độ tin cậy dữ liệu {data_reliability:.0%}).")
    return " ".join(parts)


__all__ = [
    "LlmBatchEvaluation",
    "LlmClient",
    "LlmMarketNote",
    "build_default_reasoning_vi",
    "list_available_fallback_llm_models",
    "list_available_llm_models",
]
