"""Walk-forward backtest runner delegating to backend.engine.backtest."""
from __future__ import annotations

import importlib
import inspect
import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.serializers import serialize_backtest
from backend.db.models import BacktestRunRecord
from backend.db.repository import list_backtests


async def _maybe_await(val: Any) -> Any:
    return await val if inspect.isawaitable(val) else val


async def get_latest_backtest(session: AsyncSession) -> dict[str, Any]:
    runs = await list_backtests(session, limit=1)
    if runs:
        return serialize_backtest(runs[0])
    return {
        "run_id": "",
        "created_at": None,
        "sample_matches": 0,
        "sample_bets": 0,
        "brier_score": 0.0,
        "log_loss": 0.0,
        "overall_hit_rate": 0.0,
        "overall_roi_pct": 0.0,
        "max_drawdown_pct": 0.0,
        "tier_breakdown": [],
        "calibration_bins": [],
    }


async def run_backtest_job(
    session: AsyncSession, max_matches: int = 200, min_win_prob: float | None = None, min_ev_pct: float | None = None
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    run_id = f"bt_{now.strftime('%Y%m%d_%H%M%S')}"
    result: dict[str, Any] = {}

    try:
        mod = importlib.import_module("backend.engine.backtest")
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
        result = {"error": str(exc)}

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
                "tier_breakdown": result.get("tier_breakdown", []),
                "calibration_bins": result.get("calibration_bins", []),
                "error": result.get("error"),
            },
            ensure_ascii=False,
        ),
    )
    session.add(rec)
    await session.flush()
    return serialize_backtest(rec)
