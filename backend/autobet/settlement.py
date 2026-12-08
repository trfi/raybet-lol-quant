"""Automatic bet settlement pass querying Raybet for finished match/order results."""
from __future__ import annotations

import importlib
import inspect
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.autobet.locks import compute_daily_risk_state
from backend.config import get_config_store
from backend.db.models import BetLedgerRecord
from backend.notifications.telegram import get_telegram_notifier


async def auto_settle_pending_bets(session: AsyncSession) -> list[dict[str, Any]]:
    stmt = select(BetLedgerRecord).where(BetLedgerRecord.status == "pending")
    pending = list((await session.execute(stmt)).scalars().all())
    if not pending:
        return []

    try:
        mod = importlib.import_module("backend.providers.raybet")
        fn = getattr(mod, "fetch_bet_settlements", None)
    except Exception:
        fn = None
    if fn is None:
        return []

    payload = [
        {
            "bet_id": b.bet_id,
            "match_id": b.match_id,
            "market_id": b.market_id,
            "selection_id": b.selection_id,
            "mode": b.mode,
            "raybet_order_id": b.raybet_order_id,
            "executed_odds": b.executed_odds,
        }
        for b in pending
    ]
    proxy = get_config_store().effective_proxy()
    try:
        res = fn(payload, proxy_url=proxy)
        settlements = await res if inspect.isawaitable(res) else (res or {})
    except Exception:
        return []

    if not isinstance(settlements, dict) or not settlements:
        return []

    settled_items: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    notifier = get_telegram_notifier()

    for rec in pending:
        info = settlements.get(rec.bet_id)
        if not isinstance(info, dict):
            continue
        new_status = str(info.get("status") or "").lower()
        if new_status not in {"won", "lost", "void"}:
            continue

        odds_used = float(info.get("settled_odds") or rec.executed_odds or 1.0)
        rec.status = new_status
        if new_status == "won":
            rec.profit_k = round(rec.stake_k * (odds_used - 1.0), 2)
        elif new_status == "lost":
            rec.profit_k = round(-rec.stake_k, 2)
        else:
            rec.profit_k = 0.0
        rec.settled_at = now
        settled_items.append({
            "bet_id": rec.bet_id,
            "mode": rec.mode,
            "match_label": rec.match_label,
            "selection_name_vi": rec.selection_name_vi,
            "status": rec.status,
            "profit_k": rec.profit_k,
        })

    if settled_items:
        await session.flush()
        for item in settled_items:
            risk = await compute_daily_risk_state(session, mode=item["mode"])
            await notifier.notify_bet_settled(
                mode=item["mode"],
                match_label=item["match_label"],
                selection_name_vi=item["selection_name_vi"],
                status=item["status"],
                profit_k=item["profit_k"],
                today_pnl_k=risk.today_realized_pnl_k,
            )

    return settled_items
