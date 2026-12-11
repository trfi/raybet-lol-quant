"""System status, health check, pipeline trigger, SSE stream, and config routes."""
from __future__ import annotations

import asyncio
import importlib
import inspect
import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from backend.app.schemas import (
    ConfigImportRequest,
    ConfigPatchRequest,
    LlmProviderTestRequest,
    PipelineRunRequest,
)
from backend.app.services.diagnostics_service import get_daily_review_diagnostics
from backend.app.services.sync_service import (
    MAX_SQLITE_UPLOAD_BYTES,
    apply_runtime_config_updates,
    build_config_export_bundle,
    create_sqlite_backup_for_download,
    import_config_bundle,
    restore_sqlite_database,
)
from backend.app.services.system_test_service import (
    check_provider_individually,
    select_proxy_by_index,
    test_llm_provider,
    test_proxy_by_index,
)
from backend.app.services.usage_service import get_ai_usage_summary
from backend.config import (
    _safe_base_url,
    get_config_store,
    get_proxy_pool,
    load_llm_fallback_credentials,
    load_raybet_credentials,
)
from backend.db.engine import backup_sqlite_db, get_session
from backend.db.repository import list_matches, list_predictions
from backend.notifications.telegram import get_telegram_notifier
from backend.scheduler.adapters import check_all_providers_health
from backend.scheduler.events import get_event_bus, iso_now
from backend.scheduler.pipeline import get_scheduler_manager
from backend.scheduler.upcoming_match_resume import get_upcoming_match_resume_watcher

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/system/status")
async def get_system_status() -> dict[str, Any]:
    store = get_config_store()
    cfg = store.settings
    bus = get_event_bus()
    state = bus.state
    creds = load_raybet_credentials(cfg.data_dir)

    async with get_session() as session:
        matches = await list_matches(session, status="pre_match")
        preds = await list_predictions(session, min_win_prob=0.0, min_ev_pct=-100.0, include_skip=False, limit=500)

    total_markets = sum(m.market_count for m in matches)
    tier_s = sum(1 for p in preds if p.tier == "S")
    top_n = preds[:10]
    avg_win_prob = round(sum(p.win_prob for p in top_n) / len(top_n), 4) if top_n else 0.0
    avg_ev_pct = round(sum(p.ev_pct for p in top_n) / len(top_n), 2) if top_n else 0.0

    balance_k = state.account_balance_k if state.account_balance_k is not None else creds.cached_balance_k
    session_valid = (
        bool(creds.is_configured)
        if state.account_session_valid is None
        else bool(state.account_session_valid)
    )
    upcoming_state = get_upcoming_match_resume_watcher().state
    watching_upcoming = not cfg.scheduler_enabled and bool(
        getattr(cfg, "scheduler_auto_resume_before_match_enabled", False)
    )
    return {
        "server_time": iso_now(),
        "account": {
            "username": creds.username or "truongfiu",
            "balance_k": round(balance_k, 2),
            "currency": "VND_K",
            "session_valid": session_valid,
            "token_expires_in_sec": state.token_expires_in_sec,
            "last_synced_at": state.account_last_synced_at or state.last_run_at,
        },
        "providers": {k: v.to_dict() for k, v in state.providers.items()},
        "scheduler": {
            "enabled": cfg.scheduler_enabled,
            "running": state.running,
            "interval_minutes": cfg.scan_interval_minutes,
            "last_run_at": state.last_run_at,
            "next_run_at": state.next_run_at,
            "resume_at": cfg.scheduler_resume_at or None,
            "auto_resume_before_match_enabled": bool(
                getattr(cfg, "scheduler_auto_resume_before_match_enabled", False)
            ),
            "auto_resume_before_match_hours": float(
                getattr(cfg, "scheduler_auto_resume_before_match_hours", 3.0)
            ),
            "auto_pause_no_match_enabled": bool(
                getattr(cfg, "scheduler_auto_pause_no_match_enabled", False)
            ),
            "auto_pause_no_match_hours": float(
                getattr(cfg, "scheduler_auto_pause_no_match_hours", 12.0)
            ),
            "next_upcoming_match_label": upcoming_state.next_upcoming_match_label if watching_upcoming else None,
            "next_upcoming_match_at": upcoming_state.next_upcoming_match_at if watching_upcoming else None,
            "current_stage": state.current_stage,
            "progress_pct": state.progress_pct,
            "last_run_summary": state.last_run_summary,
        },
        "safety": {
            "dry_run_default": cfg.dry_run_default,
            "allow_live_execution": cfg.allow_live_execution,
            "max_single_stake_k": cfg.max_single_stake_k,
            "max_odds_drift_pct": cfg.max_odds_drift_pct,
        },
        "kpis": {
            "upcoming_matches": len(matches),
            "total_markets_analyzed": total_markets,
            "active_signals": len(preds),
            "tier_s_signals": tier_s,
            "avg_top_win_prob": avg_win_prob,
            "avg_top_ev_pct": avg_ev_pct,
        },
    }


@router.post("/system/refresh-auth")
async def refresh_auth_and_health() -> dict[str, Any]:
    bus = get_event_bus()
    sig = inspect.signature(check_all_providers_health)
    if "force_ai_ping" in sig.parameters:
        account, providers = await check_all_providers_health(force_ai_ping=True)
    else:
        account, providers = await check_all_providers_health()
    bus.state.providers = providers
    bus.state.account_balance_k = float(account.get("balance_k") or 0.0)
    bus.state.account_session_valid = bool(account.get("session_valid", False))
    bus.state.token_expires_in_sec = account.get("token_expires_in_sec")
    bus.state.account_last_synced_at = account.get("last_synced_at") or iso_now()

    notifier = get_telegram_notifier()
    if bus.state.account_session_valid:
        await notifier.notify_session_recovered(
            str(account.get("username") or "truongfiu"),
            bus.state.account_balance_k,
        )
    else:
        rb_msg = providers.get("raybet").message if "raybet" in providers else "Phiên Raybet hết hạn"
        await notifier.notify_session_expired(rb_msg)

    return {
        "account": account,
        "providers": {k: v.to_dict() for k, v in providers.items()},
    }


@router.post("/system/backup")
async def trigger_db_backup() -> dict[str, Any]:
    cfg = get_config_store().settings
    try:
        return await asyncio.to_thread(backup_sqlite_db, cfg.db_path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/system/backup/download")
async def download_db_backup() -> FileResponse:
    info = await create_sqlite_backup_for_download()
    backup_path = str(info["backup_path"])
    filename = str(info["filename"])
    return FileResponse(
        path=backup_path,
        media_type="application/x-sqlite3",
        filename=filename,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/system/backup/restore")
async def restore_db_backup(
    request: Request,
    safe_mode: bool = Query(default=True),
) -> dict[str, Any]:
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_SQLITE_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"File SQLite vượt quá giới hạn cho phép ({MAX_SQLITE_UPLOAD_BYTES // (1024 * 1024)} MB).",
                )
        except ValueError:
            pass
    raw_bytes = await request.body()
    return await restore_sqlite_database(raw_bytes, safe_mode=safe_mode)


@router.get("/system/config/export")
async def export_runtime_config() -> JSONResponse:
    bundle, filename = build_config_export_bundle()
    return JSONResponse(
        content=bundle,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/system/config/import")
async def import_runtime_config(req: ConfigImportRequest) -> dict[str, Any]:
    return await import_config_bundle(req.settings, safe_mode=req.safe_mode)


@router.post("/system/proxies/reset")
async def reset_proxy_pool() -> dict[str, Any]:
    store = get_config_store()
    pool = get_proxy_pool()
    pool.sync_proxies(store.all_configured_proxies())
    status = pool.reset()
    return {
        "status": "ok",
        "proxy_pool_status": status,
    }


@router.post("/system/proxies/{index}/test")
async def test_single_proxy(index: int) -> dict[str, Any]:
    return await test_proxy_by_index(index)


@router.post("/system/proxies/{index}/select")
async def select_single_proxy(index: int) -> dict[str, Any]:
    return select_proxy_by_index(index)


@router.post("/system/llm/test")
async def test_single_llm_provider(req: LlmProviderTestRequest) -> dict[str, Any]:
    return await test_llm_provider(req.provider, req.model)


@router.post("/system/providers/{provider_name}/check")
async def check_single_provider(provider_name: str) -> dict[str, Any]:
    return await check_provider_individually(provider_name)


@router.post("/pipeline/run", status_code=202)
async def trigger_pipeline_run(req: PipelineRunRequest | None = None) -> dict[str, Any]:
    body = req or PipelineRunRequest()
    return get_scheduler_manager().trigger_background(
        force_refresh_stats=body.force_refresh_stats,
        include_props=body.include_props,
    )


@router.get("/pipeline/events")
async def stream_pipeline_events() -> StreamingResponse:
    bus = get_event_bus()

    async def event_generator():
        async for payload in bus.subscribe():
            if payload.get("message") == "heartbeat":
                yield ": heartbeat\n\n"
            else:
                yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@router.get("/config")
async def get_runtime_config() -> dict[str, Any]:
    return get_config_store().public_config_dict()


@router.patch("/config")
async def patch_runtime_config(patch: ConfigPatchRequest) -> dict[str, Any]:
    raw_patch = patch.model_dump(exclude_none=True)
    if "scheduler_resume_at" in patch.model_fields_set and patch.scheduler_resume_at is None:
        raw_patch["scheduler_resume_at"] = ""
    public_cfg, _, _, _ = await apply_runtime_config_updates(
        raw_patch,
        safe_mode=False,
    )
    return public_cfg


@router.get("/config/llm-models")
async def get_llm_models() -> dict[str, Any]:
    store = get_config_store()
    cfg = store.settings
    available: list[dict[str, Any]] = []
    try:
        mod = importlib.import_module("backend.engine")
        fn = getattr(mod, "list_available_llm_models", None)
        if fn is not None:
            sig = inspect.signature(fn)
            kwargs = {"proxy_url": store.effective_proxy()} if "proxy_url" in sig.parameters else {}
            res = fn(**kwargs)
            available = await res if inspect.isawaitable(res) else list(res or [])
    except Exception:
        available = []

    current = cfg.llm_model
    if not current and available:
        default_item = next((m for m in available if m.get("is_default")), available[0])
        current = str(default_item.get("id", ""))

    fb_creds = load_llm_fallback_credentials(cfg.data_dir)
    fallback_available: list[dict[str, Any]] = []
    try:
        fn_fb = None
        for mod_name in ("backend.engine.llm_models", "backend.engine"):
            try:
                m = importlib.import_module(mod_name)
                fn_fb = getattr(m, "list_available_fallback_llm_models", None)
                if fn_fb is not None:
                    break
            except Exception:
                continue
        if fn_fb is not None:
            sig = inspect.signature(fn_fb)
            kwargs = {"proxy_url": store.effective_proxy()} if "proxy_url" in sig.parameters else {}
            res = fn_fb(**kwargs)
            fallback_available = await res if inspect.isawaitable(res) else list(res or [])
    except Exception:
        fallback_available = []

    fallback_current = cfg.llm_fallback_model or fb_creds.model
    if not fallback_current and fallback_available:
        default_fb = next((m for m in fallback_available if m.get("is_default")), fallback_available[0])
        fallback_current = str(default_fb.get("id", ""))

    return {
        "current_model": current,
        "available_models": available,
        "fallback_enabled": cfg.llm_fallback_enabled,
        "fallback_configured": fb_creds.is_configured,
        "fallback_base_url": _safe_base_url(fb_creds.base_url),
        "fallback_current_model": fallback_current,
        "fallback_available_models": fallback_available,
    }


@router.get("/usage/ai")
async def get_ai_usage() -> dict[str, Any]:
    async with get_session() as session:
        return await get_ai_usage_summary(session)


@router.get("/diagnostics/daily-review")
async def get_daily_review_diagnostics_route(
    days: int = Query(default=30, ge=1, le=90),
) -> dict[str, Any]:
    async with get_session() as session:
        return await get_daily_review_diagnostics(session, days=days)
