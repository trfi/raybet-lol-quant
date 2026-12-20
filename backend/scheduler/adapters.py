"""Provider and prediction-engine integration adapters."""
from __future__ import annotations

import asyncio
import importlib
import inspect
import time
from typing import Any

from backend.config import (
    get_config_store,
    load_jev_credentials,
    load_llm_credentials,
    load_llm_fallback_credentials,
    load_raybet_credentials,
)
from backend.scheduler.events import ProviderHealth, iso_now

_LOL_STATS_CACHE: dict[str, Any] = {}
MATCH_SUMMARIES_CACHE_TTL_SEC = 60.0
_MATCH_SUMMARIES_LOCK: asyncio.Lock | None = None
_MATCH_SUMMARIES_CACHE: dict[str, Any] | None = None


def _get_match_summaries_lock() -> asyncio.Lock:
    global _MATCH_SUMMARIES_LOCK
    if _MATCH_SUMMARIES_LOCK is None:
        _MATCH_SUMMARIES_LOCK = asyncio.Lock()
    return _MATCH_SUMMARIES_LOCK


def clear_match_summaries_cache() -> None:
    global _MATCH_SUMMARIES_CACHE, _MATCH_SUMMARIES_LOCK
    _MATCH_SUMMARIES_CACHE = None
    _MATCH_SUMMARIES_LOCK = None


def _try_import(module_path: str) -> Any | None:
    try:
        return importlib.import_module(module_path)
    except Exception:
        return None


async def _maybe_await(val: Any) -> Any:
    return await val if inspect.isawaitable(val) else val


def _build_llm_disambiguator() -> Any | None:
    eng_mod = _try_import("backend.engine")
    if eng_mod is None:
        return None
    try:
        get_eng = getattr(eng_mod, "get_engine", None)
        eng = get_eng() if callable(get_eng) else None
        jev_client = getattr(eng, "jev", None)
        llm_client = getattr(eng, "llm", None)
        if jev_client is None:
            jev_cls = getattr(eng_mod, "JevClient", None)
            jev_client = jev_cls() if jev_cls is not None else None
        if llm_client is None:
            llm_cls = getattr(eng_mod, "LlmClient", None)
            llm_client = llm_cls() if llm_cls is not None else None
        jev_fn = getattr(jev_client, "disambiguate_team_name_result", None)
        llm_fn = getattr(llm_client, "disambiguate_team_name", None)
        if not callable(jev_fn) and not callable(llm_fn):
            return None

        async def _disambiguate(raw_name: str, tournament: str, candidates: list[str]) -> str | None:
            if callable(jev_fn) and getattr(jev_client, "is_configured", False):
                res = await _maybe_await(jev_fn(raw_name, tournament, candidates))
                status = getattr(res, "status", "unavailable")
                if status == "matched":
                    return getattr(res, "matched", None)
                if status == "no_match":
                    return None
            if callable(llm_fn) and getattr(llm_client, "is_configured", False):
                return await _maybe_await(llm_fn(raw_name, tournament, candidates))
            return None

        return _disambiguate
    except Exception:
        return None


def get_lol_stats_service(proxy_url: str | None = None) -> Any | None:
    """Return a cached LolStatsService singleton, updating its proxy_url smoothly on failover."""
    mod = _try_import("backend.providers.lol_stats")
    if mod is None:
        return None
    svc_cls = getattr(mod, "LolStatsService", None)
    if svc_cls is None:
        return None

    normalized_proxy = (proxy_url or "").strip() or None
    cfg = get_config_store().settings
    oe_api_url = (getattr(cfg, "oe_api_url", "") or "").strip()
    oe_api_key = (getattr(cfg, "oe_api_key", "") or "").strip()
    oe_api_timeout_sec = float(getattr(cfg, "oe_api_timeout_sec", 2.5) or 2.5)

    cached = _LOL_STATS_CACHE.get("default")
    if cached is not None:
        cached.set_proxy_url(normalized_proxy)
        cached.configure_oe_api(
            oe_api_url=oe_api_url,
            oe_api_key=oe_api_key,
            oe_api_timeout_sec=oe_api_timeout_sec,
        )
        return cached

    svc = svc_cls(
        proxy_url=normalized_proxy,
        llm_disambiguator=_build_llm_disambiguator(),
        oe_api_url=oe_api_url,
        oe_api_key=oe_api_key,
        oe_api_timeout_sec=oe_api_timeout_sec,
    )
    _LOL_STATS_CACHE["default"] = svc
    return svc


def clear_lol_stats_service_cache() -> None:
    _LOL_STATS_CACHE.clear()


async def fetch_raybet_prematch_matches(include_props: bool = True) -> tuple[list[Any], ProviderHealth]:
    """Fetch upcoming pre-match LOL matches and markets via backend.providers.raybet."""
    t0 = time.perf_counter()
    mod = _try_import("backend.providers.raybet")
    if mod is None:
        return [], ProviderHealth("unconfigured", 0, "Module backend.providers.raybet chưa sẵn sàng", iso_now())

    proxy = get_config_store().effective_proxy()
    try:
        fn = getattr(mod, "fetch_prematch_lol_matches", None)
        if fn is not None:
            matches = await _maybe_await(fn(include_props=include_props, proxy_url=proxy))
            ms = int((time.perf_counter() - t0) * 1000)
            return list(matches), ProviderHealth("healthy", ms, f"Đã tải {len(matches)} trận LOL từ rbvn6.com", iso_now())
        return [], ProviderHealth("offline", 0, "Không tìm thấy fetch_prematch_lol_matches", iso_now())
    except Exception as exc:
        ms = int((time.perf_counter() - t0) * 1000)
        return [], ProviderHealth("offline", ms, f"Lỗi Raybet: {exc}", iso_now())


async def fetch_raybet_prematch_match_summaries(
    *,
    max_age_sec: float = MATCH_SUMMARIES_CACHE_TTL_SEC,
    force_refresh: bool = False,
) -> tuple[list[Any], ProviderHealth]:
    """Lightweight public /v2/match discovery shared with a short TTL cache across watchers."""
    global _MATCH_SUMMARIES_CACHE

    proxy = get_config_store().effective_proxy()
    async with _get_match_summaries_lock():
        if not force_refresh and max_age_sec > 0 and _MATCH_SUMMARIES_CACHE is not None:
            cached = _MATCH_SUMMARIES_CACHE
            if cached["proxy"] == proxy and (time.monotonic() - cached["fetched_mono"]) < max_age_sec:
                return list(cached["matches"]), cached["health"]

        t0 = time.perf_counter()
        mod = _try_import("backend.providers.raybet")
        if mod is None:
            return [], ProviderHealth("unconfigured", 0, "Module backend.providers.raybet chưa sẵn sàng", iso_now())

        try:
            fn = getattr(mod, "fetch_prematch_lol_match_summaries", None)
            if fn is not None:
                matches = list(await _maybe_await(fn(proxy_url=proxy)))
                ms = int((time.perf_counter() - t0) * 1000)
                health = ProviderHealth("healthy", ms, f"Đã tải {len(matches)} trận LOL sắp đấu từ rbvn6.com", iso_now())
                _MATCH_SUMMARIES_CACHE = {
                    "matches": list(matches),
                    "health": health,
                    "proxy": proxy,
                    "fetched_mono": time.monotonic(),
                }
                return matches, health
            return [], ProviderHealth("offline", 0, "Không tìm thấy fetch_prematch_lol_match_summaries", iso_now())
        except Exception as exc:
            ms = int((time.perf_counter() - t0) * 1000)
            return [], ProviderHealth("offline", ms, f"Lỗi Raybet: {exc}", iso_now())


async def enrich_match_historical_stats(
    team_a: str,
    team_b: str,
    *,
    tournament: str = "",
    bo_format: str = "BO3",
    match_id: str = "",
    force_refresh: bool = False,
    outright_teams: list[str] | None = None,
) -> tuple[Any | None, ProviderHealth]:
    """Fetch MatchHistoricalContext via cached backend.providers.lol_stats.LolStatsService."""
    t0 = time.perf_counter()
    proxy = get_config_store().effective_proxy()
    try:
        svc = get_lol_stats_service(proxy_url=proxy)
        if svc is not None:
            ctx = await svc.get_match_context(
                team_a,
                team_b,
                tournament=tournament,
                bo_format=bo_format,
                match_id=match_id,
                force_refresh=force_refresh,
                outright_teams=outright_teams,
            )
            ms = int((time.perf_counter() - t0) * 1000)
            sources = ", ".join(getattr(ctx, "sources_used", []) or ["cache"])
            return ctx, ProviderHealth("healthy", ms, f"Nguồn dữ liệu: {sources}", iso_now())
        return None, ProviderHealth("unconfigured", 0, "Module backend.providers.lol_stats chưa sẵn sàng", iso_now())
    except Exception as exc:
        ms = int((time.perf_counter() - t0) * 1000)
        return None, ProviderHealth("degraded", ms, f"Lỗi LoL Stats: {exc}", iso_now())


async def run_engine_predictions(
    match_obj: Any, historical_ctx: Any, bankroll_k: float, kelly_fraction: float, max_stake_k: float
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, ProviderHealth]]:
    """Run hybrid Quant + Gemini Decision 2 + LLM prediction engine via backend.engine."""
    mod = _try_import("backend.engine")
    cfg = get_config_store().settings
    jev_cred = load_jev_credentials(data_dir=cfg.data_dir)
    llm_cred = load_llm_credentials(data_dir=cfg.data_dir)
    llm_fb = load_llm_fallback_credentials(data_dir=cfg.data_dir)
    llm_configured = llm_cred.is_configured or (cfg.llm_fallback_enabled and llm_fb.is_configured)
    health = {
        "jev": ProviderHealth("healthy" if jev_cred.is_configured else "unconfigured", 0, "Gemini Decision 2 sẵn sàng" if jev_cred.is_configured else "Chưa cấu hình", iso_now()),
        "llm": ProviderHealth("healthy" if llm_configured else "unconfigured", 0, "LLM sẵn sàng" if llm_configured else "Chưa cấu hình", iso_now()),
    }
    if mod is None:
        return [], {}, health

    try:
        from backend.app.services.usage_service import install_usage_sink
        install_usage_sink()
    except Exception:
        pass

    t0 = time.perf_counter()
    try:
        fn = getattr(mod, "evaluate_match", None)
        if fn is not None:
            report = await _maybe_await(
                fn(
                    match_obj,
                    historical_ctx,
                    bankroll_k=bankroll_k,
                    kelly_fraction=kelly_fraction,
                    max_stake_k=max_stake_k,
                    use_ai=True,
                )
            )
            ms = int((time.perf_counter() - t0) * 1000)
            preds = _extract_predictions(report)
            has_jev = any(p.get("jev_prob") is not None for p in preds)
            has_llm = any(p.get("llm_prob") is not None for p in preds)
            llm_attempted = (
                report.get("llm_attempted")
                if isinstance(report, dict)
                else getattr(report, "llm_attempted", None)
            )
            llm_skipped_reason = str(
                (report.get("llm_skipped_reason") if isinstance(report, dict) else getattr(report, "llm_skipped_reason", "")) or ""
            )
            llm_available = (
                report.get("llm_available")
                if isinstance(report, dict)
                else getattr(report, "llm_available", None)
            )
            decision_available = (
                report.get("decision_available")
                if isinstance(report, dict)
                else getattr(report, "decision_available", None)
            )
            health["jev"].latency_ms = ms
            health["llm"].latency_ms = ms
            if not has_jev and jev_cred.is_configured:
                if decision_available is None:
                    health["jev"] = ProviderHealth("healthy", ms, "Gemini Decision 2 sẵn sàng (bỏ qua kèo không đủ điều kiện)", iso_now())
                elif decision_available is True:
                    health["jev"] = ProviderHealth("healthy", ms, "Gemini Decision 2 sẵn sàng", iso_now())
                else:
                    health["jev"] = ProviderHealth("degraded", ms, "Gemini Decision 2 fallback (không trả xác suất cho trận này)", iso_now())
            if not has_llm and llm_configured:
                if llm_attempted is False or bool(llm_skipped_reason):
                    skip_labels = {
                        "low_reliability": "bỏ qua trận độ tin cậy thấp",
                        "no_actionable_candidate": "bỏ qua do không có kèo đạt ngưỡng",
                        "no_candidates": "bỏ qua do không có kèo ứng viên",
                        "use_ai_disabled": "chế độ không dùng AI",
                    }
                    note = skip_labels.get(llm_skipped_reason, f"chủ động bỏ qua ({llm_skipped_reason or 'tiết kiệm chi phí'})")
                    health["llm"] = ProviderHealth("healthy", ms, f"LLM sẵn sàng ({note})", iso_now())
                elif llm_available is True:
                    health["llm"] = ProviderHealth("healthy", ms, "LLM sẵn sàng", iso_now())
                else:
                    health["llm"] = ProviderHealth("degraded", ms, "LLM fallback (dùng lý giải định lượng)", iso_now())
            extra = {
                "kill_distribution": getattr(report, "kill_distribution", []) or [],
                "data_reliability": getattr(report, "data_reliability", None),
                "prop_reliability": getattr(report, "prop_reliability", None),
                "is_low_data_warning": getattr(report, "is_low_data_warning", None),
                "warnings": getattr(report, "warnings", []) or [],
                "llm_attempted": llm_attempted,
                "llm_skipped_reason": llm_skipped_reason,
                "decision_available": (
                    report.get("decision_available")
                    if isinstance(report, dict)
                    else getattr(report, "decision_available", None)
                ),
                "decision_model": str(
                    (report.get("decision_model") if isinstance(report, dict) else getattr(report, "decision_model", "")) or ""
                ),
                "decision_reliability_confidence": (
                    report.get("decision_reliability_confidence")
                    if isinstance(report, dict)
                    else getattr(report, "decision_reliability_confidence", None)
                ),
                "decision_market_confidences": (
                    report.get("decision_market_confidences")
                    if isinstance(report, dict)
                    else getattr(report, "decision_market_confidences", None)
                ) or {},
                "decision_risk": (
                    report.get("decision_risk")
                    if isinstance(report, dict)
                    else getattr(report, "decision_risk", None)
                ),
            }
            return preds, extra, health
    except Exception as exc:
        ms = int((time.perf_counter() - t0) * 1000)
        health["jev"] = ProviderHealth("degraded", ms, f"Lỗi engine: {exc}", iso_now())
        health["llm"] = ProviderHealth("degraded", ms, f"Lỗi engine: {exc}", iso_now())
    return [], {}, health


def _extract_predictions(res: Any) -> list[dict[str, Any]]:
    if res is None:
        return []
    if hasattr(res, "markets") and res.markets:
        out: list[dict[str, Any]] = []
        for m in res.markets:
            for s in getattr(m, "selections", []):
                out.append(s.model_dump() if hasattr(s, "model_dump") else dict(s))
        return out
    items = res.get("signals", res.get("predictions", [])) if isinstance(res, dict) else res
    return [i.model_dump() if hasattr(i, "model_dump") else dict(i) for i in (items or [])]


async def _probe_raybet(proxy: str | None) -> tuple[dict[str, Any], ProviderHealth]:
    cfg = get_config_store().settings
    creds = load_raybet_credentials(data_dir=cfg.data_dir)
    now = iso_now()
    account = {
        "username": creds.username or "truongfiu",
        "balance_k": creds.cached_balance_k,
        "currency": "VND_K",
        "session_valid": creds.is_configured,
        "token_expires_in_sec": None,
        "last_synced_at": now,
    }
    health = ProviderHealth(
        "healthy" if creds.is_configured else "unconfigured",
        0,
        "Đã nạp phiên từ data/localStorage.json" if creds.is_configured else "Thiếu credentials",
        now,
    )
    rb_mod = _try_import("backend.providers.raybet")
    if rb_mod is None or not hasattr(rb_mod, "check_session_health"):
        return account, health

    t0 = time.perf_counter()
    try:
        info = await _maybe_await(rb_mod.check_session_health(proxy_url=proxy))
        ms = int((time.perf_counter() - t0) * 1000)
        if isinstance(info, dict):
            account.update({k: v for k, v in info.items() if k in account and v is not None})
            health = ProviderHealth(
                "healthy" if account["session_valid"] else "degraded",
                int(info.get("latency_ms", ms)),
                str(info.get("message") or "Đã xác thực phiên rbvn6.com"),
                iso_now(),
            )
    except Exception as exc:
        health = ProviderHealth("degraded", int((time.perf_counter() - t0) * 1000), f"Lỗi xác thực Raybet: {exc}", iso_now())
    return account, health


async def _probe_lol_stats(proxy: str | None, *, force_ai_ping: bool = False) -> ProviderHealth:
    svc = get_lol_stats_service(proxy_url=proxy)
    if svc is None:
        return ProviderHealth("unconfigured", 0, "Chưa kiểm tra", iso_now())
    try:
        st = await svc.check_health(force_ping=force_ai_ping)
        return ProviderHealth(
            str(st.get("status", "healthy")),
            int(st.get("latency_ms", 0)),
            str(st.get("message", "LoL Stats online")),
            iso_now(),
        )
    except Exception as exc:
        return ProviderHealth("degraded", 0, f"Lỗi kiểm tra LoL Stats: {exc}", iso_now())


async def _probe_ai_provider(key: str, *, force_ai_ping: bool = False) -> ProviderHealth:
    cfg = get_config_store().settings
    now = iso_now()
    if key == "jev":
        jev = load_jev_credentials(data_dir=cfg.data_dir)
        fallback_health = ProviderHealth(
            "healthy" if jev.is_configured else "unconfigured",
            0,
            f"Gemini Decision 2 ({jev.model})" if jev.is_configured else "Thiếu GEMINI_API_KEY",
            now,
        )
    else:
        llm = load_llm_credentials(data_dir=cfg.data_dir)
        llm_fb = load_llm_fallback_credentials(data_dir=cfg.data_dir)
        llm_configured = llm.is_configured or (cfg.llm_fallback_enabled and llm_fb.is_configured)
        fallback_health = ProviderHealth(
            "healthy" if llm_configured else "unconfigured",
            0,
            llm.base_url or llm_fb.base_url or "Thiếu API key",
            now,
        )

    eng_mod = _try_import("backend.engine")
    if eng_mod is None:
        return fallback_health
    try:
        from backend.app.services.usage_service import install_usage_sink
        install_usage_sink()
    except Exception:
        pass

    try:
        get_eng = getattr(eng_mod, "get_engine", None)
        if callable(get_eng):
            eng = get_eng()
            client = getattr(eng, key, None)
            chk = getattr(client, "check_health", None)
            if callable(chk):
                res = await _maybe_await(chk(force_ping=force_ai_ping))
                item = res.model_dump() if hasattr(res, "model_dump") else dict(res or {})
                return ProviderHealth(
                    str(item.get("status", "healthy")),
                    int(item.get("latency_ms", 0)),
                    str(item.get("message", f"{key} online")),
                    iso_now(),
                )
    except Exception as exc:
        return ProviderHealth("degraded", 0, f"Lỗi kiểm tra AI: {exc}", iso_now())
    return fallback_health


async def check_single_provider_health(
    provider_name: str,
    *,
    force_ai_ping: bool = True,
) -> tuple[dict[str, Any] | None, ProviderHealth]:
    """Validate a single provider independently (raybet, lol_stats, jev, or llm)."""
    name = (provider_name or "").strip().lower()
    proxy = get_config_store().effective_proxy()
    if name == "raybet":
        return await _probe_raybet(proxy)
    if name == "lol_stats":
        return None, await _probe_lol_stats(proxy, force_ai_ping=force_ai_ping)
    if name in {"jev", "llm"}:
        return None, await _probe_ai_provider(name, force_ai_ping=force_ai_ping)
    raise ValueError(f"Unknown provider: {provider_name}")


async def check_all_providers_health(force_ai_ping: bool = False) -> tuple[dict[str, Any], dict[str, ProviderHealth]]:
    """Validate Raybet account session/balance and check all 4 providers (throttling Jev pings by default)."""
    proxy = get_config_store().effective_proxy()
    (account, rb_health), lol_health, jev_health, llm_health = await asyncio.gather(
        _probe_raybet(proxy),
        _probe_lol_stats(proxy, force_ai_ping=force_ai_ping),
        _probe_ai_provider("jev", force_ai_ping=force_ai_ping),
        _probe_ai_provider("llm", force_ai_ping=force_ai_ping),
    )
    providers = {
        "raybet": rb_health,
        "lol_stats": lol_health,
        "jev": jev_health,
        "llm": llm_health,
    }
    return account, providers
