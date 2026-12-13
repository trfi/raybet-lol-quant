"""Walk-forward and real-odds replay backtest runner delegating to backend.engine.backtest."""
from __future__ import annotations

import importlib
import inspect
import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.serializers import serialize_backtest
from backend.config import get_settings
from backend.db.models import BacktestRunRecord, BetLedgerRecord, MarketSnapshotRecord, PredictionRecord
from backend.db.repository import compute_clv_pct, list_backtests


async def _maybe_await(val: Any) -> Any:
    return await val if inspect.isawaitable(val) else val


async def get_latest_backtest(session: AsyncSession) -> dict[str, Any]:
    runs = await list_backtests(session, limit=1)
    if runs:
        return serialize_backtest(runs[0])
    return {
        "run_id": "",
        "created_at": None,
        "mode": "walk_forward",
        "bet_mode": None,
        "sample_matches": 0,
        "sample_bets": 0,
        "brier_score": 0.0,
        "log_loss": 0.0,
        "overall_hit_rate": 0.0,
        "overall_roi_pct": 0.0,
        "max_drawdown_pct": 0.0,
        "avg_clv_pct": None,
        "clv_sample_count": 0,
        "suggested_temperature": None,
        "suggested_weights": None,
        "suggested_calibration": None,
        "tier_breakdown": [],
        "calibration_bins": [],
    }


def _dedupe_replay_bets(bets: list[BetLedgerRecord]) -> list[BetLedgerRecord]:
    """Keep one settled bet per selection, preferring LIVE over Dry-Run."""
    chosen: dict[tuple[str, str], BetLedgerRecord] = {}
    for b in bets:
        sel_key = (b.selection_id or "").strip() or (b.market_id or "").strip() or b.bet_id
        key = (b.match_id or "", sel_key)
        prev = chosen.get(key)
        if prev is None:
            chosen[key] = b
        elif prev.mode != "live" and b.mode == "live":
            chosen[key] = b
    return sorted(chosen.values(), key=lambda r: (r.placed_at, r.bet_id))


async def _build_replay_dataset(
    session: AsyncSession, max_matches: int, bet_mode: str = "all"
) -> list[dict[str, Any]]:
    norm_bet_mode = (bet_mode or "all").strip().lower()
    if norm_bet_mode not in {"all", "live", "dry_run"}:
        norm_bet_mode = "all"
    stmt = select(BetLedgerRecord).where(BetLedgerRecord.status.in_(("won", "lost")))
    if norm_bet_mode in {"live", "dry_run"}:
        stmt = stmt.where(BetLedgerRecord.mode == norm_bet_mode)
    stmt = stmt.order_by(BetLedgerRecord.placed_at.asc())
    raw_bets = list((await session.execute(stmt)).scalars().all())
    bets = _dedupe_replay_bets(raw_bets)[: max(50, max_matches * 5)]
    if not bets:
        return []

    match_ids = {b.match_id for b in bets if b.match_id}
    pred_by_sig: dict[str, PredictionRecord] = {}
    pred_by_sel: dict[tuple[str, str], PredictionRecord] = {}
    closing_by_sel: dict[tuple[str, str], MarketSnapshotRecord] = {}

    if match_ids:
        p_rows = (
            await session.execute(select(PredictionRecord).where(PredictionRecord.match_id.in_(match_ids)))
        ).scalars().all()
        for p in p_rows:
            pred_by_sig[p.signal_id] = p
            if p.selection_id:
                pred_by_sel[(p.match_id, p.selection_id)] = p

        s_rows = (
            await session.execute(
                select(MarketSnapshotRecord)
                .where(MarketSnapshotRecord.match_id.in_(match_ids))
                .order_by(desc(MarketSnapshotRecord.is_closing), desc(MarketSnapshotRecord.captured_at), desc(MarketSnapshotRecord.id))
            )
        ).scalars().all()
        for s in s_rows:
            closing_by_sel.setdefault((s.match_id, s.selection_id), s)

    payload: list[dict[str, Any]] = []
    for b in bets:
        pred = pred_by_sig.get(b.signal_id) or pred_by_sel.get((b.match_id, b.selection_id))
        snap = closing_by_sel.get((b.match_id, b.selection_id))
        closing_devig = b.closing_devig_prob
        if closing_devig is None and snap is not None:
            closing_devig = round(float(snap.implied_prob_devig), 4)
        bet_devig = (
            b.implied_prob_devig_at_bet
            if b.implied_prob_devig_at_bet is not None
            else (round(float(pred.implied_prob_devig), 4) if pred is not None else (round(1.0 / b.executed_odds, 4) if b.executed_odds > 1.0 else None))
        )
        clv = b.clv_pct if b.clv_pct is not None else compute_clv_pct(bet_devig, closing_devig)
        payload.append({
            "match_id": b.match_id,
            "won": 1 if b.status == "won" else 0,
            "status": b.status,
            "win_prob": float(b.win_prob_at_bet or 0.5),
            "decimal_odds": float(b.executed_odds or 1.0),
            "stake_k": float(b.stake_k or 0.0),
            "profit_k": float(b.profit_k or 0.0),
            "tier": b.tier or "B",
            "clv_pct": clv,
            "implied_prob_devig": bet_devig,
            "closing_devig_prob": closing_devig,
            "stat_prob": pred.stat_prob if pred is not None else None,
            "jev_prob": pred.jev_prob if pred is not None else None,
            "llm_prob": pred.llm_prob if pred is not None else None,
        })
    return payload


async def run_backtest_job(
    session: AsyncSession,
    *,
    mode: str = "walk_forward",
    bet_mode: str = "all",
    max_matches: int = 200,
    min_win_prob: float | None = None,
    min_ev_pct: float | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    run_id = f"bt_{now.strftime('%Y%m%d_%H%M%S_%f')[:21]}"
    result: dict[str, Any] = {}
    selected_mode = "replay" if mode == "replay" else "walk_forward"
    norm_bet_mode = (bet_mode or "all").strip().lower()
    if norm_bet_mode not in {"all", "live", "dry_run"}:
        norm_bet_mode = "all"

    try:
        mod = importlib.import_module("backend.engine.backtest")
        if selected_mode == "replay":
            fn = getattr(mod, "run_real_odds_replay_backtest", None)
            if fn is not None:
                settled_bets = await _build_replay_dataset(session, max_matches, bet_mode=norm_bet_mode)
                cfg = get_settings()
                res = await _maybe_await(fn(settled_bets, initial_bankroll_k=float(cfg.bankroll_k)))
                result = res.model_dump() if hasattr(res, "model_dump") else (res if isinstance(res, dict) else {})
            else:
                result = {"mode": "replay", "error": "run_real_odds_replay_backtest chưa sẵn sàng"}
        else:
            for fn_name in ("run_walk_forward_backtest", "run_backtest", "evaluate_historical_backtest"):
                fn = getattr(mod, fn_name, None)
                if fn is not None:
                    sig = inspect.signature(fn)
                    kwargs: dict[str, Any] = {}
                    if "max_matches" in sig.parameters:
                        kwargs["max_matches"] = max_matches
                    if min_win_prob is not None and "min_win_prob" in sig.parameters:
                        kwargs["min_win_prob"] = min_win_prob
                    if min_ev_pct is not None and "min_ev_pct" in sig.parameters:
                        kwargs["min_ev_pct"] = min_ev_pct
                    res = await _maybe_await(fn(**kwargs))
                    result = res.model_dump() if hasattr(res, "model_dump") else (res if isinstance(res, dict) else {})
                    break
    except Exception as exc:
        result = {"mode": selected_mode, "error": str(exc)}

    rec = BacktestRunRecord(
        run_id=run_id,
        created_at=now,
        sample_matches=int(result.get("sample_matches", 0)),
        sample_bets=int(result.get("sample_bets", 0)),
        brier_score=float(result.get("brier_score", 0.0)),
        log_loss=float(result.get("log_loss", 0.0)),
        overall_hit_rate=float(result.get("overall_hit_rate", 0.0)),
        overall_roi_pct=float(result.get("overall_roi_pct", 0.0)),
        max_drawdown_pct=float(result.get("max_drawdown_pct", 0.0)),
        metrics_json=json.dumps(
            {
                "mode": result.get("mode", selected_mode),
                "bet_mode": norm_bet_mode if selected_mode == "replay" else None,
                "avg_clv_pct": result.get("avg_clv_pct"),
                "clv_sample_count": int(result.get("clv_sample_count") or 0),
                "tier_breakdown": result.get("tier_breakdown", []),
                "calibration_bins": result.get("calibration_bins", []),
                "suggested_calibration": result.get("suggested_calibration"),
                "error": result.get("error"),
            },
            ensure_ascii=False,
        ),
    )
    session.add(rec)
    await session.flush()
    return serialize_backtest(rec)
