"""OpenAI-compatible reasoning LLM client with dynamic runtime model selection and automatic failover."""
from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx

from backend.config import get_settings, load_llm_credentials, load_llm_fallback_credentials
from backend.engine.llm_models import (
    DEFAULT_LLM_MODEL,
    PREFERRED_LLM_MODELS,
    list_available_fallback_llm_models,
    list_available_llm_models,
)
from backend.engine.llm_prompts import (
    _DISAMBIG_CACHE,
    _DISAMBIG_CACHE_MAXSIZE,
    _DISAMBIG_CACHE_TTL_SEC,
    _LLM_CACHE,
    _LLM_CACHE_MAXSIZE,
    _LLM_CACHE_TTL_SEC,
    LlmBatchEvaluation,
    LlmMarketNote,
    _build_llm_cache_key,
    _lru_get,
    _lru_set,
    build_default_reasoning_vi,
    build_match_payload_summary,
    parse_json_object,
    record_llm_usage,
)
from backend.engine.llm_transport import post_chat_completion, probe_models_endpoint, run_provider_test
from backend.engine.schemas import EngineMatchInput, MatchQuantitativeContext, ProviderHealthResult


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
        return (get_settings().llm_model or "").strip() or self._creds_model or DEFAULT_LLM_MODEL

    @property
    def fallback_model(self) -> str:
        if self._explicit_fallback_model:
            return self._explicit_fallback_model
        return (getattr(get_settings(), "llm_fallback_model", "") or "").strip() or self._creds_fallback_model or self._discovered_fallback_model or "gpt-4o-mini"

    @property
    def has_primary(self) -> bool:
        return bool(self.base_url and self.api_key)

    @property
    def has_fallback(self) -> bool:
        return bool(getattr(get_settings(), "llm_fallback_enabled", True) and self.fallback_base_url and self.fallback_api_key)

    @property
    def is_configured(self) -> bool:
        return bool(self.has_primary or self.has_fallback)

    def _build_attempts(self, active_model: str) -> list[tuple[str, str, str, bool]]:
        attempts: list[tuple[str, str, str, bool]] = []
        if self.has_primary:
            for m in [active_model] + [x for x in PREFERRED_LLM_MODELS[:2] if x != active_model]:
                attempts.append((self.base_url, self.api_key, m, False))
        if self.has_fallback:
            attempts.append((self.fallback_base_url, self.fallback_api_key, self.fallback_model, True))
        return attempts

    async def check_health(self, force_ping: bool = False) -> ProviderHealthResult:
        _ = force_ping
        if not self.is_configured:
            return ProviderHealthResult(provider="llm", status="unconfigured", latency_ms=0, message="Missing LLM credentials")
        active = self.model
        if not self.has_fallback:
            ok, code, ids_list, ms, err = await probe_models_endpoint(self.base_url, self.api_key)
            if ok:
                ids = set(ids_list)
                chosen = active if (not ids or active in ids) else next((m for m in PREFERRED_LLM_MODELS if m in ids), active)
                return ProviderHealthResult(provider="llm", status="healthy", latency_ms=ms, model=chosen, message=f"Reasoning model {chosen} online")
            st = "degraded" if code is not None else "offline"
            return ProviderHealthResult(provider="llm", status=st, latency_ms=ms, model=active, message=f"LLM HTTP {code}" if code is not None else f"LLM error: {err}")

        p_coro = probe_models_endpoint(self.base_url, self.api_key) if self.has_primary else asyncio.sleep(0, result=(False, None, [], 0, "unconfigured"))
        (p_ok, p_code, p_ids, p_ms, p_err), (f_ok, f_code, f_ids, f_ms, f_err) = await asyncio.gather(p_coro, probe_models_endpoint(self.fallback_base_url, self.fallback_api_key))
        if f_ok and f_ids and not self._discovered_fallback_model:
            self._discovered_fallback_model = f_ids[0]
        p_set = set(p_ids)
        c_prim = active if (not p_set or active in p_set) else next((m for m in PREFERRED_LLM_MODELS if m in p_set), active)
        c_fb = self.fallback_model
        if p_ok and f_ok:
            return ProviderHealthResult(provider="llm", status="healthy", latency_ms=p_ms, model=c_prim, message=f"Primary {c_prim} online | Fallback {c_fb} ready")
        if p_ok:
            return ProviderHealthResult(provider="llm", status="healthy", latency_ms=p_ms, model=c_prim, message=f"Primary {c_prim} online (Fallback lỗi)")
        if f_ok:
            return ProviderHealthResult(provider="llm", status="degraded", latency_ms=f_ms, model=c_fb, message=f"Primary lỗi -> Fallback {c_fb} sẵn sàng")
        return ProviderHealthResult(provider="llm", status="degraded" if (p_code is not None or f_code is not None) else "offline", latency_ms=max(p_ms, f_ms), model=active, message=f"Primary ({p_err}) & Fallback ({f_err}) lỗi")

    async def test_provider(self, slot: str, model_override: str | None = None) -> dict[str, Any]:
        slot_norm = (slot or "primary").strip().lower()
        if slot_norm not in {"primary", "fallback"}:
            raise ValueError(f"Unsupported LLM provider slot: {slot}")
        if slot_norm == "primary":
            return await run_provider_test("primary", "Provider #1", self.base_url, self.api_key, (model_override or "").strip() or self.model, self.timeout_sec)
        return await run_provider_test("fallback", "Provider #2", self.fallback_base_url, self.fallback_api_key, (model_override or "").strip() or self.fallback_model, self.timeout_sec)

    async def evaluate_match_context(self, match: EngineMatchInput, ctx: MatchQuantitativeContext, candidate_picks: list[dict[str, Any]]) -> LlmBatchEvaluation:
        if not self.is_configured or not candidate_picks:
            return LlmBatchEvaluation(available=False, error="unconfigured_or_empty")
        active_model = self.model
        payload_summary = build_match_payload_summary(match, ctx, candidate_picks)
        fb_tag = f"{self.fallback_base_url}|{self.fallback_model}" if self.has_fallback else ""
        cache_key = _build_llm_cache_key(f"{self.base_url}|{active_model}|{fb_tag}", payload_summary)
        hit, cached = _lru_get(_LLM_CACHE, cache_key, _LLM_CACHE_TTL_SEC)
        if hit:
            return cached

        user_prompt = (
            'Analyze this pre-match League of Legends dataset and return a strict JSON object with keys: '
            '"is_anomaly" (boolean: true if showmatch/caster cup/zero pro history), '
            '"anomaly_warning_vi" (string in Vietnamese, empty if none), and '
            '"selections" (map of selection_id -> {"log_odds_delta": float in [-0.25, 0.25], "reasoning_vi": concise 1-2 sentence Vietnamese quant rationale citing stats vs de-vigged odds}). '
            'If data_reliability < 0.25 or sample_games == 0, set log_odds_delta to 0.0 and warn against fake edges.\n'
            f"Dataset JSON:\n{json.dumps(payload_summary, ensure_ascii=False)}"
        )
        for target_base, target_key, cand_model, compat in self._build_attempts(active_model):
            try:
                resp, ms = await post_chat_completion(base_url=target_base, api_key=target_key, model=cand_model, system_prompt="You are an institutional esports quantitative analyst. Output valid JSON only.", user_prompt=user_prompt, timeout=self.timeout_sec, compat_retry=compat)
                if resp is None or resp.status_code != 200:
                    continue
                body = resp.json()
                resolved = str(body.get("model") or cand_model)
                await record_llm_usage(body, resp.headers, resolved, match.match_id, ms)
                parsed = parse_json_object(body["choices"][0]["message"]["content"])
                notes = {str(sid): LlmMarketNote(log_odds_delta=max(-0.25, min(0.25, float(item.get("log_odds_delta") or 0.0))), reasoning_vi=str(item.get("reasoning_vi") or "").strip()) for sid, item in (parsed.get("selections") or {}).items() if isinstance(item, dict)}
                out = LlmBatchEvaluation(available=True, model_used=resolved, latency_ms=ms, is_anomaly=bool(parsed.get("is_anomaly", False)), anomaly_warning_vi=str(parsed.get("anomaly_warning_vi") or "").strip(), market_notes=notes)
                _lru_set(_LLM_CACHE, cache_key, out, _LLM_CACHE_MAXSIZE, _LLM_CACHE_TTL_SEC)
                return out
            except Exception:
                continue
        return LlmBatchEvaluation(available=False, latency_ms=0, error="llm_request_failed")

    async def disambiguate_team_name(self, raw_name: str, tournament: str, candidates: list[str]) -> str | None:
        clean_raw, clean_tourn = (raw_name or "").strip(), (tournament or "").strip()
        clean_cands = [c.strip() for c in dict.fromkeys(candidates or []) if c and c.strip()][:8]
        if not self.is_configured or not clean_raw or not clean_cands:
            return None
        cache_key = (clean_raw.lower(), clean_tourn.lower(), tuple(clean_cands))
        hit, cached_val = _lru_get(_DISAMBIG_CACHE, cache_key, _DISAMBIG_CACHE_TTL_SEC)
        if hit:
            return cached_val
        prompt = f"Select the single matching canonical League of Legends team from Candidates for the sportsbook Raw team name, or null if none refer to the same team.\nRaw team: {clean_raw}\nTournament: {clean_tourn or 'Unknown'}\nCandidates: {json.dumps(clean_cands, ensure_ascii=False)}\nOutput strict JSON only: {{\"matched\": \"<exact candidate string or null>\"}}"
        cand_by_lower = {c.lower(): c for c in clean_cands}
        for target_base, target_key, cand_model, compat in self._build_attempts(self.model):
            try:
                resp, ms = await post_chat_completion(base_url=target_base, api_key=target_key, model=cand_model, system_prompt="You resolve esports team names. Output valid JSON only.", user_prompt=prompt, timeout=min(15.0, self.timeout_sec), compat_retry=compat)
                if resp is None or resp.status_code != 200:
                    continue
                body = resp.json()
                await record_llm_usage(body, resp.headers, str(body.get("model") or cand_model), "", ms)
                picked = parse_json_object(body["choices"][0]["message"]["content"]).get("matched")
                resolved = picked.strip() if isinstance(picked, str) and picked.strip() in clean_cands else (cand_by_lower.get(picked.strip().lower()) if isinstance(picked, str) else None)
                _lru_set(_DISAMBIG_CACHE, cache_key, resolved, _DISAMBIG_CACHE_MAXSIZE, _DISAMBIG_CACHE_TTL_SEC)
                return resolved
            except Exception:
                continue
        return None


__all__ = ["LlmBatchEvaluation", "LlmClient", "LlmMarketNote", "_DISAMBIG_CACHE", "_LLM_CACHE", "_build_llm_cache_key", "build_default_reasoning_vi", "httpx", "list_available_fallback_llm_models", "list_available_llm_models"]
