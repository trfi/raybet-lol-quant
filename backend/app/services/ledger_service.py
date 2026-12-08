"""Bet ledger analytics and equity curve calculation (excludes cancelled bets from exposure/P&L)."""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.serializers import serialize_bet
from backend.db.repository import list_bets


async def get_bet_ledger(
    session: AsyncSession, mode: str = "all", status: str = "all"
) -> dict[str, Any]:
    rows = await list_bets(session, mode=mode, status=status)
    active_rows = [r for r in rows if r.status != "cancelled"]
    total = len(rows)
    pending = sum(1 for r in rows if r.status == "pending")
    won = sum(1 for r in rows if r.status == "won")
    lost = sum(1 for r in rows if r.status == "lost")
    void = sum(1 for r in rows if r.status == "void")
    decided = won + lost
    total_staked = sum(r.stake_k for r in active_rows)
    settled_staked = sum(r.stake_k for r in active_rows if r.status in {"won", "lost"})
    net_profit = sum(r.profit_k for r in active_rows)
    avg_odds = (sum(r.executed_odds for r in active_rows) / len(active_rows)) if active_rows else 0.0

    by_day: dict[str, dict[str, float]] = defaultdict(
        lambda: {"profit": 0.0, "staked": 0.0, "count": 0}
    )
    for r in reversed(active_rows):
        day = r.placed_at.strftime("%Y-%m-%d")
        by_day[day]["profit"] += r.profit_k
        by_day[day]["staked"] += r.stake_k
        by_day[day]["count"] += 1

    curve = []
    cum_profit = 0.0
    cum_staked = 0.0
    for day in sorted(by_day.keys()):
        cum_profit += by_day[day]["profit"]
        cum_staked += by_day[day]["staked"]
        curve.append({
            "date": day,
            "cumulative_profit_k": round(cum_profit, 2),
            "cumulative_roi_pct": round((cum_profit / cum_staked) * 100.0, 2) if cum_staked > 0 else 0.0,
            "bets_count": int(by_day[day]["count"]),
        })

    return {
        "summary": {
            "total_bets": total,
            "pending_bets": pending,
            "won_bets": won,
            "lost_bets": lost,
            "void_bets": void,
            "hit_rate": round(won / decided, 4) if decided > 0 else 0.0,
            "total_staked_k": round(total_staked, 2),
            "net_profit_k": round(net_profit, 2),
            "roi_pct": round((net_profit / settled_staked) * 100.0, 2) if settled_staked > 0 else 0.0,
            "avg_odds": round(avg_odds, 3),
        },
        "equity_curve": curve,
        "items": [serialize_bet(r) for r in rows],
    }
