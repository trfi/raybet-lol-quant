"""Serializers for signals, bets, backtests, and re-exports for match serializers."""
from __future__ import annotations

import json
from typing import Any

from backend.app.match_serializer import serialize_match_detail, serialize_match_summary
from backend.db.models import BacktestRunRecord, BetLedgerRecord, PredictionRecord
from backend.scheduler.events import format_iso_utc as _iso

__all__ = [
    "serialize_signal",
    "serialize_bet",
    "serialize_backtest",
    "serialize_match_summary",
    "serialize_match_detail",
]


def _parse_json(raw: str, default: Any) -> Any:
    try:
        return json.loads(raw)
    except Exception:
        return default


def serialize_signal(rec: PredictionRecord, placed_modes: list[str] | None = None) -> dict[str, Any]:
    modes = sorted(set(placed_modes or []))
    return {
        "signal_id": rec.signal_id,
        "match_id": rec.match_id,
        "tournament": rec.tournament_name,
        "bo_format": rec.bo_format,
        "team_a": rec.team_a,
        "team_b": rec.team_b,
        "start_time": _iso(rec.start_time),
        "round_label": rec.round_label,
        "market_id": rec.market_id,
        "selection_id": rec.selection_id,
        "market_type": rec.market_type,
        "market_category": rec.market_category,
        "market_name_vi": rec.market_name_vi,
        "selection_name_vi": rec.selection_name_vi,
        "line": rec.line,
        "decimal_odds": round(rec.decimal_odds, 4),
        "odds_updated_at": _iso(rec.odds_updated_at),
        "win_prob": round(rec.win_prob, 4),
        "implied_prob_raw": round(rec.implied_prob_raw, 4),
        "implied_prob_devig": round(rec.implied_prob_devig, 4),
        "overround_pct": round(rec.overround_pct, 2),
        "edge_pct": round(rec.edge_pct, 2),
        "ev_pct": round(rec.ev_pct, 2),
        "tier": rec.tier,
        "kelly_stake_k": round(rec.kelly_stake_k, 1),
        "min_stake_k": round(rec.min_stake_k, 1),
        "max_stake_k": round(rec.max_stake_k, 1),
        "stat_prob": round(rec.stat_prob, 4) if rec.stat_prob is not None else None,
        "jev_prob": round(rec.jev_prob, 4) if rec.jev_prob is not None else None,
        "llm_prob": round(rec.llm_prob, 4) if rec.llm_prob is not None else None,
        "data_reliability": round(rec.data_reliability, 3),
        "data_reliability_label": rec.data_reliability_label,
        "reasoning_vi": rec.reasoning_vi,
        "warnings": _parse_json(rec.warnings_json, []),
        "already_placed": bool(modes),
        "placed_modes": modes,
    }


def serialize_bet(rec: BetLedgerRecord) -> dict[str, Any]:
    return {
        "bet_id": rec.bet_id,
        "raybet_order_id": rec.raybet_order_id,
        "mode": rec.mode,
        "status": rec.status,
        "match_id": rec.match_id,
        "market_id": rec.market_id,
        "selection_id": rec.selection_id,
        "match_label": rec.match_label,
        "tournament": rec.tournament,
        "round_label": rec.round_label,
        "market_type": rec.market_type or "",
        "market_category": rec.market_category or "main",
        "source": rec.source or "manual",
        "market_name_vi": rec.market_name_vi,
        "selection_name_vi": rec.selection_name_vi,
        "stake_k": round(rec.stake_k, 2),
        "executed_odds": round(rec.executed_odds, 4),
        "closing_odds": round(rec.closing_odds, 4) if rec.closing_odds is not None else None,
        "closing_devig_prob": round(rec.closing_devig_prob, 4) if rec.closing_devig_prob is not None else None,
        "clv_pct": round(rec.clv_pct, 2) if rec.clv_pct is not None else None,
        "potential_payout_k": round(rec.potential_payout_k, 2),
        "profit_k": round(rec.profit_k, 2),
        "win_prob_at_bet": round(rec.win_prob_at_bet, 4),
        "ev_pct_at_bet": round(rec.ev_pct_at_bet, 2),
        "tier": rec.tier,
        "placed_at": _iso(rec.placed_at),
        "settled_at": _iso(rec.settled_at),
    }


def serialize_backtest(rec: BacktestRunRecord) -> dict[str, Any]:
    metrics = _parse_json(rec.metrics_json, {})
    cal = metrics.get("suggested_calibration")
    cal_dict = cal if isinstance(cal, dict) else {}
    return {
        "run_id": rec.run_id,
        "created_at": _iso(rec.created_at),
        "mode": metrics.get("mode", "walk_forward"),
        "bet_mode": metrics.get("bet_mode"),
        "sample_matches": rec.sample_matches,
        "sample_bets": rec.sample_bets,
        "brier_score": round(rec.brier_score, 4),
        "log_loss": round(rec.log_loss, 4),
        "overall_hit_rate": round(rec.overall_hit_rate, 4),
        "overall_roi_pct": round(rec.overall_roi_pct, 2),
        "max_drawdown_pct": round(rec.max_drawdown_pct, 2),
        "avg_clv_pct": metrics.get("avg_clv_pct"),
        "clv_sample_count": int(metrics.get("clv_sample_count") or 0),
        "suggested_temperature": cal_dict.get("temperature"),
        "suggested_weights": cal_dict.get("weights"),
        "suggested_calibration": cal,
        "tier_breakdown": metrics.get("tier_breakdown", []),
        "calibration_bins": metrics.get("calibration_bins", []),
    }
