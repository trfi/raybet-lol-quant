"""Auto-Bet control, Telegram test, and Hot Raybet Credential Updater routes."""
from __future__ import annotations

import importlib
import inspect
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query

from backend.app.schemas import RaybetCredentialsUpdateRequest
from backend.app.services.match_result_service import sync_skipped_decision_matches
from backend.autobet.engine import get_autobet_engine
from backend.autobet.skipped_analysis import analyze_skipped_decisions
from backend.config import get_config_store
from backend.db.engine import get_session
from backend.notifications.telegram import get_telegram_notifier
from backend.scheduler.events import ProviderHealth, get_event_bus, iso_now
from backend.scheduler.new_match_watcher import get_new_match_watcher

router = APIRouter(prefix="/api", tags=["autobet"])


@router.get("/autobet/status")
async def get_autobet_status() -> dict[str, Any]:
    return await get_autobet_engine().get_status()


@router.get("/autobet/decisions")
async def get_autobet_decisions(
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=10, le=100),
    outcome: Literal["all", "placed", "skipped", "blocked"] = Query("all"),
) -> dict[str, Any]:
    return await get_autobet_engine().get_decisions_page(
        page=page,
        page_size=page_size,
        outcome=outcome,
    )


@router.post("/autobet/run")
async def post_autobet_run() -> dict[str, Any]:
    return await get_autobet_engine().evaluate_and_execute(manual_trigger=True)


def _parse_days_param(days: str) -> int | None:
    if days == "all":
        return None
    return int(days)


@router.get("/autobet/skipped-analysis")
async def get_autobet_skipped_analysis(
    days: Literal["7", "30", "all"] = Query("all"),
    mode: Literal["all", "dry_run", "live"] = Query("all"),
    stake_mode: Literal["kelly", "flat"] = Query("kelly"),
    reason: str = Query("all"),
    result: Literal["all", "settled", "won", "lost", "void", "pending"] = Query("all"),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=10, le=100),
) -> dict[str, Any]:
    async with get_session() as session:
        return await analyze_skipped_decisions(
            session,
            days=_parse_days_param(days),
            mode=mode,
            stake_mode=stake_mode,
            reason_code=reason,
            result=result,
            page=page,
            page_size=page_size,
        )


@router.post("/autobet/skipped-analysis/sync-results")
async def post_autobet_skipped_sync_results(
    days: Literal["7", "30", "all"] = Query("all"),
) -> dict[str, Any]:
    return await sync_skipped_decision_matches(days=_parse_days_param(days))


@router.post("/notifications/telegram/test")
async def post_telegram_test() -> dict[str, Any]:
    return await get_telegram_notifier().send_test_message()


@router.get("/notifications/new-matches/status")
async def get_new_matches_watcher_status() -> dict[str, Any]:
    return await get_new_match_watcher().get_status()


@router.post("/notifications/new-matches/check")
async def post_new_matches_watcher_check() -> dict[str, Any]:
    return await get_new_match_watcher().check_once(trigger="manual")


@router.post("/system/credentials/raybet")
async def post_update_raybet_credentials(req: RaybetCredentialsUpdateRequest) -> dict[str, Any]:
    if not any((req.local_storage_json, req.user_token, req.jwt, req.device_id)):
        raise HTTPException(
            status_code=400,
            detail="Vui lòng dán nội dung localStorage.json hoặc cung cấp ít nhất user_token / jwt.",
        )

    store = get_config_store()
    proxy = store.effective_proxy()
    try:
        mod = importlib.import_module("backend.providers.raybet")
        fn = getattr(mod, "update_raybet_credentials", None)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Module Raybet chưa sẵn sàng: {exc}")

    if fn is None:
        raise HTTPException(status_code=503, detail="Chức năng cập nhật phiên Raybet chưa sẵn sàng.")

    try:
        res = fn(
            local_storage_json=req.local_storage_json,
            user_token=req.user_token,
            jwt=req.jwt,
            device_id=req.device_id,
            proxy_url=proxy,
        )
        data = await res if inspect.isawaitable(res) else res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Không thể xác thực token Raybet: {exc}")

    if not isinstance(data, dict):
        raise HTTPException(status_code=500, detail="Phản hồi xác thực Raybet không hợp lệ.")

    ok = bool(data.get("ok", data.get("session_valid", False)))
    username = str(data.get("username") or "truongfiu")
    balance_k = float(data.get("balance_k") or 0.0)
    session_valid = bool(data.get("session_valid", ok))
    message = str(data.get("message") or ("Đã cập nhật & xác thực phiên Raybet thành công." if ok else "Token không hợp lệ."))

    bus = get_event_bus()
    if ok and session_valid:
        bus.state.account_balance_k = balance_k
        bus.state.account_session_valid = True
        bus.state.token_expires_in_sec = data.get("token_expires_in_sec")
        bus.state.account_last_synced_at = iso_now()
        bus.state.providers["raybet"] = ProviderHealth("healthy", 0, message, iso_now())
        await get_telegram_notifier().notify_session_recovered(username, balance_k)
    else:
        bus.state.account_session_valid = False
        bus.state.providers["raybet"] = ProviderHealth("degraded", 0, message, iso_now())

    return {
        "ok": ok,
        "username": username,
        "balance_k": round(balance_k, 2),
        "session_valid": session_valid,
        "message": message,
    }
