"""1-Click bet preview, Dry-Run simulation, and guarded Live bet execution."""
from __future__ import annotations

import importlib
import inspect
import json
import math
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.schemas import BetPlaceRequest, BetPreviewRequest
from backend.config import get_config_store, load_raybet_credentials
from backend.db.models import BetLedgerRecord, MatchRecord, PredictionRecord
from backend.scheduler.events import get_event_bus


async def _maybe_await(val: Any) -> Any:
    return await val if inspect.isawaitable(val) else val


async def _query_live_odds(match_id: str, market_id: str, selection_id: str) -> dict[str, Any] | None:
    try:
        mod = importlib.import_module("backend.providers.raybet")
    except Exception:
        return None
    proxy = get_config_store().effective_proxy()
    for fn_name in ("preview_bet_selection", "check_selection_odds", "get_selection_preview"):
        fn = getattr(mod, fn_name, None)
        if fn is not None:
            try:
                sig = inspect.signature(fn)
                kwargs = {"proxy_url": proxy} if "proxy_url" in sig.parameters else {}
                res = await _maybe_await(fn(match_id, market_id, selection_id, **kwargs))
                if hasattr(res, "model_dump"):
                    return res.model_dump()
                if isinstance(res, dict):
                    return res
            except Exception:
                return None
    return None


async def _find_context(
    session: AsyncSession, match_id: str, market_id: str, selection_id: str, signal_id: str | None
) -> tuple[MatchRecord | None, PredictionRecord | None, dict[str, Any]]:
    match = await session.get(MatchRecord, match_id)
    pred = await session.get(PredictionRecord, signal_id) if signal_id else None
    if pred is None and selection_id:
        stmt = (
            select(PredictionRecord)
            .where(PredictionRecord.match_id == match_id, PredictionRecord.selection_id == selection_id)
            .limit(1)
        )
        pred = (await session.execute(stmt)).scalar_one_or_none()
    sel_info: dict[str, Any] = {}
    if match is not None:
        try:
            for m in json.loads(match.raw_markets_json or "[]"):
                for s in m.get("selections") or m.get("odds") or []:
                    sid = str(s.get("selection_id") or s.get("id") or "")
                    if sid == selection_id:
                        sel_info = {
                            "market_name_vi": m.get("market_name_vi") or m.get("name") or "",
                            "market_type": m.get("market_type") or "",
                            "market_category": m.get("market_category") or "main",
                            "round_label": m.get("round_label") or m.get("round") or "Toàn trận",
                            "selection_name_vi": s.get("name_vi") or s.get("name") or "",
                            "decimal_odds": float(s.get("decimal_odds") or s.get("odds") or 1.0),
                            "implied_prob_devig": float(s["implied_prob_devig"]) if s.get("implied_prob_devig") is not None else None,
                            "overround_pct": float(m["overround_pct"]) if m.get("overround_pct") is not None else None,
                            "is_suspended": bool(m.get("is_suspended", False) or s.get("is_suspended", False)),
                            "min_stake_k": float(s.get("min_stake_k", 10.0)),
                            "max_stake_k": float(s.get("max_stake_k", 1000.0)),
                        }
                        break
        except Exception:
            pass
    return match, pred, sel_info


async def preview_bet(session: AsyncSession, req: BetPreviewRequest) -> dict[str, Any]:
    cfg = get_config_store().settings
    creds = load_raybet_credentials(cfg.data_dir)
    bus_state = get_event_bus().state
    balance_k = bus_state.account_balance_k if bus_state.account_balance_k is not None else creds.cached_balance_k

    _match, pred, sel_info = await _find_context(session, req.match_id, req.market_id, req.selection_id, req.signal_id)
    live_data = await _query_live_odds(req.match_id, req.market_id, req.selection_id)

    live_odds = float(
        (live_data or {}).get("live_odds")
        or (live_data or {}).get("decimal_odds")
        or sel_info.get("decimal_odds")
        or (pred.decimal_odds if pred else req.expected_odds)
    )
    is_suspended = bool((live_data or {}).get("is_suspended", sel_info.get("is_suspended", False)))
    min_stake_k = float((live_data or {}).get("min_stake_k", sel_info.get("min_stake_k", pred.min_stake_k if pred else 10.0)))
    max_stake_k = float((live_data or {}).get("max_stake_k", sel_info.get("max_stake_k", pred.max_stake_k if pred else 1000.0)))

    drift_pct = ((live_odds - req.expected_odds) / max(req.expected_odds, 1e-6)) * 100.0
    safe_cap = min(max_stake_k, cfg.max_single_stake_k)
    warnings: list[str] = []
    if is_suspended:
        warnings.append("Kèo đang tạm khóa trên Raybet")
    if abs(drift_pct) > cfg.max_odds_drift_pct:
        warnings.append(f"Odds biến động {drift_pct:+.2f}% vượt ngưỡng {cfg.max_odds_drift_pct:.1f}%")
    if req.stake_k < min_stake_k:
        warnings.append(f"Tiền cược thấp hơn mức tối thiểu {min_stake_k:.1f} K")
    if req.stake_k > safe_cap:
        warnings.append(f"Tiền cược vượt giới hạn an toàn {safe_cap:.1f} K")
    if balance_k > 0 and req.stake_k > balance_k:
        warnings.append(f"Tiền cược vượt số dư hiện có ({balance_k:.1f} K)")

    win_prob = pred.win_prob if pred else (1.0 / max(live_odds, 1.01))
    payout = round(req.stake_k * live_odds, 2)
    return {
        "match_id": req.match_id,
        "market_id": req.market_id,
        "selection_id": req.selection_id,
        "market_name_vi": sel_info.get("market_name_vi") or (pred.market_name_vi if pred else ""),
        "selection_name_vi": sel_info.get("selection_name_vi") or (pred.selection_name_vi if pred else ""),
        "round_label": sel_info.get("round_label") or (pred.round_label if pred else "Toàn trận"),
        "expected_odds": round(req.expected_odds, 4),
        "live_odds": round(live_odds, 4),
        "odds_drift_pct": round(drift_pct, 2),
        "odds_changed": abs(live_odds - req.expected_odds) > 1e-4,
        "is_suspended": is_suspended,
        "min_stake_k": round(min_stake_k, 1),
        "max_stake_k": round(max_stake_k, 1),
        "account_balance_k": round(balance_k, 2),
        "stake_k": round(req.stake_k, 2),
        "potential_payout_k": payout,
        "potential_profit_k": round(payout - req.stake_k, 2),
        "updated_ev_pct": round((win_prob * live_odds - 1.0) * 100.0, 2),
        "can_place": not is_suspended and abs(drift_pct) <= cfg.max_odds_drift_pct and min_stake_k <= req.stake_k <= safe_cap,
        "warnings": warnings,
    }


async def place_bet(
    session: AsyncSession,
    req: BetPlaceRequest,
    *,
    notify_live_telegram: bool = False,
    source: str = "manual",
) -> Any:
    cfg = get_config_store().settings
    is_live = req.mode == "live" or not req.dry_run
    if is_live and (req.mode != "live" or req.dry_run or not req.confirm_live or not cfg.allow_live_execution):
        raise HTTPException(status_code=403, detail="Chế độ ĐẶT CƯỢC THẬT (LIVE) chưa được bật hoặc thiếu confirm_live.")

    enforce_int_stake = is_live or source == "auto_bet"
    effective_stake_k = float(math.floor(req.stake_k)) if enforce_int_stake else round(float(req.stake_k), 2)
    if effective_stake_k <= 0:
        raise HTTPException(status_code=400, detail="Tiền cược phải lớn hơn 0 K.")

    prev = await preview_bet(
        session,
        BetPreviewRequest(
            match_id=req.match_id, market_id=req.market_id, selection_id=req.selection_id,
            expected_odds=req.expected_odds, stake_k=effective_stake_k, signal_id=req.signal_id,
        ),
    )
    if prev["is_suspended"]:
        return JSONResponse(status_code=409, content={"detail": "Kèo đang bị tạm khóa trên Raybet", "live_odds": prev["live_odds"]})
    if abs(prev["odds_drift_pct"]) > req.max_odds_drift_pct:
        return JSONResponse(status_code=409, content={"detail": f"Odds thay đổi {prev['odds_drift_pct']:+.2f}% vượt ngưỡng {req.max_odds_drift_pct:.1f}%", "live_odds": prev["live_odds"]})
    min_stake_floor = max(float(prev["min_stake_k"]), 34.0) if enforce_int_stake else float(prev["min_stake_k"])
    safe_cap = min(prev["max_stake_k"], cfg.max_single_stake_k)
    if effective_stake_k < min_stake_floor or effective_stake_k > safe_cap:
        raise HTTPException(status_code=400, detail=f"Tiền cược {effective_stake_k:g} K ngoài phạm vi [{min_stake_floor:g}, {safe_cap:g}] K")
    if is_live and prev["account_balance_k"] > 0 and effective_stake_k > prev["account_balance_k"]:
        raise HTTPException(status_code=400, detail=f"Số dư không đủ ({prev['account_balance_k']} K)")

    match, pred, sel_info = await _find_context(session, req.match_id, req.market_id, req.selection_id, req.signal_id)
    now = datetime.now(timezone.utc)
    bet_id = f"{'bet_live' if is_live else 'bet_dry'}_{now.strftime('%Y%m%d_%H%M%S_%f')[:21]}"
    raybet_order_id, raw_resp = await _execute_live_if_armed(is_live, req, float(prev["live_odds"]), effective_stake_k)

    exec_odds = float(prev["live_odds"])
    payout_k = round(effective_stake_k * exec_odds, 2)
    match_label = f"{match.team_home} vs {match.team_away}" if match else (f"{pred.team_a} vs {pred.team_b}" if pred else req.match_id)
    market_type = pred.market_type if pred else str(sel_info.get("market_type") or "")
    market_category = pred.market_category if pred else str(sel_info.get("market_category") or "main")
    devig_at_bet = (
        round(float(pred.implied_prob_devig), 4)
        if pred is not None
        else (round(float(sel_info["implied_prob_devig"]), 4) if sel_info.get("implied_prob_devig") is not None else None)
    )
    overround_at_bet = (
        round(float(pred.overround_pct), 2)
        if pred is not None and pred.overround_pct is not None and float(pred.overround_pct) > 0.0
        else (
            round(float(sel_info["overround_pct"]), 2)
            if sel_info.get("overround_pct") is not None and float(sel_info["overround_pct"]) > 0.0
            else None
        )
    )
    rec = BetLedgerRecord(
        bet_id=bet_id, signal_id=req.signal_id or "", match_id=req.match_id, market_id=req.market_id,
        selection_id=req.selection_id, match_label=match_label,
        tournament=match.tournament_name if match else (pred.tournament_name if pred else ""),
        round_label=prev["round_label"], market_name_vi=prev["market_name_vi"],
        selection_name_vi=prev["selection_name_vi"], market_type=market_type,
        market_category=market_category, source=source, mode="live" if is_live else "dry_run",
        stake_k=effective_stake_k, expected_odds=req.expected_odds, executed_odds=exec_odds,
        potential_payout_k=payout_k, win_prob_at_bet=pred.win_prob if pred else round(1.0 / exec_odds, 4),
        ev_pct_at_bet=prev["updated_ev_pct"], implied_prob_devig_at_bet=devig_at_bet,
        overround_pct_at_bet=overround_at_bet,
        tier=pred.tier if pred else "B", status="pending",
        profit_k=0.0, raybet_order_id=raybet_order_id,
        raw_response_json=json.dumps(raw_resp, ensure_ascii=False, default=str), placed_at=now,
    )
    session.add(rec)
    await session.flush()
    if is_live and notify_live_telegram:
        try:
            from backend.autobet.locks import compute_daily_risk_state
            from backend.notifications.telegram import get_telegram_notifier

            risk = await compute_daily_risk_state(session, mode="live")
            await get_telegram_notifier().notify_bet_placed(
                mode="live",
                match_label=rec.match_label,
                round_label=rec.round_label,
                market_name_vi=rec.market_name_vi,
                selection_name_vi=rec.selection_name_vi,
                odds=rec.executed_odds,
                stake_k=rec.stake_k,
                win_prob=rec.win_prob_at_bet,
                ev_pct=rec.ev_pct_at_bet,
                tier=rec.tier,
                today_staked_k=risk.today_staked_k,
                daily_max_stake_k=risk.daily_max_stake_k,
                source="AUTO-BET" if source == "auto_bet" else "1-CLICK",
            )
        except Exception:
            pass
    msg = f"Đã đặt cược LIVE {effective_stake_k:g} K @ {exec_odds:.2f}" if is_live else f"Đã ghi nhận đơn Dry-Run {effective_stake_k:g} K @ {exec_odds:.2f} (Không trừ tiền thật)"
    return {
        "bet_id": rec.bet_id, "raybet_order_id": rec.raybet_order_id, "mode": rec.mode,
        "source": rec.source,
        "status": "placed_live" if is_live else "placed_dry_run", "match_label": rec.match_label,
        "round_label": rec.round_label, "market_name_vi": rec.market_name_vi,
        "selection_name_vi": rec.selection_name_vi, "stake_k": round(rec.stake_k, 2),
        "executed_odds": round(rec.executed_odds, 4), "potential_payout_k": round(rec.potential_payout_k, 2),
        "win_prob_at_bet": round(rec.win_prob_at_bet, 4), "ev_pct_at_bet": round(rec.ev_pct_at_bet, 2),
        "placed_at": now.isoformat().replace("+00:00", "Z"), "message": msg,
    }


async def _execute_live_if_armed(
    is_live: bool, req: BetPlaceRequest, live_odds: float, stake_k: float
) -> tuple[str | None, dict[str, Any]]:
    if not is_live:
        return None, {"simulated": True}
    try:
        mod = importlib.import_module("backend.providers.raybet")
        bettor_cls = getattr(mod, "RaybetBettor", None)
        if bettor_cls is None:
            raise HTTPException(status_code=503, detail="RaybetBettor chưa sẵn sàng cho chế độ LIVE")
        bettor = bettor_cls(proxy_url=get_config_store().effective_proxy())
        live_res = await _maybe_await(
            bettor.place_bet(
                match_id=req.match_id, market_id=req.market_id, selection_id=req.selection_id,
                stake_k=stake_k, expected_odds=live_odds, dry_run=False, allow_live_execution=True,
            )
        )
        raw = live_res.model_dump() if hasattr(live_res, "model_dump") else (live_res if isinstance(live_res, dict) else {"result": str(live_res)})
        order_id = str(raw.get("order_id") or raw.get("raybet_order_id") or "") or None
        return order_id, raw
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Lỗi đặt cược LIVE tới Raybet: {exc}")
