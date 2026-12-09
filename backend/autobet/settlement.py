"""Automatic bet settlement pass with closing-line CLV stamping and instant single-order lookup."""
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
from backend.db.repository import compute_clv_pct, stamp_closing_lines_for_match
from backend.notifications.telegram import get_telegram_notifier


def _build_settlement_payload(bets: list[BetLedgerRecord]) -> list[dict[str, Any]]:
    return [
        {
            "bet_id": b.bet_id,
            "match_id": b.match_id,
            "market_id": b.market_id,
            "selection_id": b.selection_id,
            "mode": b.mode,
            "raybet_order_id": b.raybet_order_id,
            "executed_odds": b.executed_odds,
        }
        for b in bets
    ]


async def _fetch_upstream_settlements(bets: list[BetLedgerRecord]) -> dict[str, dict[str, Any]]:
    try:
        mod = importlib.import_module("backend.providers.raybet")
        fn = getattr(mod, "fetch_bet_settlements", None)
    except Exception:
        fn = None
    if fn is None:
        return {}

    proxy = get_config_store().effective_proxy()
    try:
        res = fn(_build_settlement_payload(bets), proxy_url=proxy)
        settlements = await res if inspect.isawaitable(res) else (res or {})
        return settlements if isinstance(settlements, dict) else {}
    except Exception:
        return {}


async def _stamp_clv_if_missing(session: AsyncSession, rec: BetLedgerRecord, stamped_matches: set[str]) -> None:
    if getattr(rec, "closing_odds", None) is None and rec.match_id and rec.match_id not in stamped_matches:
        stamped_matches.add(rec.match_id)
        try:
            await stamp_closing_lines_for_match(session, rec.match_id)
        except Exception:
            pass
    if getattr(rec, "clv_pct", None) is None and getattr(rec, "closing_devig_prob", None) is not None:
        bet_devig = getattr(rec, "implied_prob_devig_at_bet", None)
        if bet_devig is None and rec.executed_odds and rec.executed_odds > 1.0:
            bet_devig = 1.0 / float(rec.executed_odds)
        rec.clv_pct = compute_clv_pct(bet_devig, rec.closing_devig_prob)


async def _apply_settlements(
    session: AsyncSession,
    pending: list[BetLedgerRecord],
    settlements: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    settled_items: list[dict[str, Any]] = []
    stamped_matches: set[str] = set()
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
        await _stamp_clv_if_missing(session, rec, stamped_matches)

        settled_items.append({
            "bet_id": rec.bet_id,
            "mode": rec.mode,
            "match_label": rec.match_label,
            "selection_name_vi": rec.selection_name_vi,
            "status": rec.status,
            "profit_k": rec.profit_k,
            "clv_pct": getattr(rec, "clv_pct", None),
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


async def auto_settle_pending_bets(session: AsyncSession) -> list[dict[str, Any]]:
    stmt = select(BetLedgerRecord).where(BetLedgerRecord.status == "pending")
    pending = list((await session.execute(stmt)).scalars().all())
    if not pending:
        return []
    settlements = await _fetch_upstream_settlements(pending)
    if not settlements:
        return []
    return await _apply_settlements(session, pending, settlements)


async def settle_single_bet_by_order_id(
    session: AsyncSession, raybet_order_id: str
) -> dict[str, Any] | None:
    """Resolve and settle a single pending bet immediately upon SocketCluster settlement push."""
    oid = str(raybet_order_id or "").strip()
    if not oid:
        return None
    stmt = select(BetLedgerRecord).where(
        BetLedgerRecord.status == "pending",
        BetLedgerRecord.raybet_order_id == oid,
    )
    rec = (await session.execute(stmt)).scalar_one_or_none()
    if rec is None:
        return None
    settlements = await _fetch_upstream_settlements([rec])
    if not settlements:
        return None
    settled = await _apply_settlements(session, [rec], settlements)
    return settled[0] if settled else None
