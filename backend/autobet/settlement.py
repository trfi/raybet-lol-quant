"""Automatic bet settlement pass with closing-line CLV stamping and instant single-order lookup."""
from __future__ import annotations

import asyncio
import importlib
import inspect
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.autobet.locks import compute_daily_risk_state
from backend.config import get_config_store
from backend.db.engine import get_session
from backend.db.models import BetLedgerRecord, MatchRecord
from backend.db.repository import compute_clv_pct, save_runtime_settings, stamp_closing_lines_for_match
from backend.notifications.telegram import get_telegram_notifier

PENDING_SETTLEMENT_INTERVAL_MINUTES = 5
PRE_START_SETTLEMENT_INTERVAL_SEC = 1800.0
OUTRIGHT_ONLY_SETTLEMENT_INTERVAL_SEC = 3600.0
_VN_TZ = timezone(timedelta(hours=7))

_SETTLEMENT_LOCK: asyncio.Lock | None = None
_LAST_OUTRIGHT_CHECK_MONO: float | None = None
_LAST_PRE_START_CHECK_MONO: float | None = None


def _get_settlement_lock() -> asyncio.Lock:
    global _SETTLEMENT_LOCK
    if _SETTLEMENT_LOCK is None:
        _SETTLEMENT_LOCK = asyncio.Lock()
    return _SETTLEMENT_LOCK


def reset_settlement_watcher_state() -> None:
    global _SETTLEMENT_LOCK, _LAST_OUTRIGHT_CHECK_MONO, _LAST_PRE_START_CHECK_MONO
    _SETTLEMENT_LOCK = None
    _LAST_OUTRIGHT_CHECK_MONO = None
    _LAST_PRE_START_CHECK_MONO = None


def is_outright_bet(rec: BetLedgerRecord) -> bool:
    round_lbl = str(getattr(rec, "round_label", "") or "").strip().lower()
    mtype = str(getattr(rec, "market_type", "") or "").strip().lower()
    return round_lbl in {"chung cuộc", "outright"} or mtype.startswith("outright")


def _build_settlement_payload(bets: list[BetLedgerRecord]) -> list[dict[str, Any]]:
    return [
        {
            "bet_id": b.bet_id,
            "match_id": b.match_id,
            "market_id": b.market_id,
            "selection_id": b.selection_id,
            "round_label": b.round_label,
            "mode": b.mode,
            "raybet_order_id": b.raybet_order_id,
            "executed_odds": b.executed_odds,
        }
        for b in bets
    ]


async def _fetch_upstream_settlements(
    bets: list[BetLedgerRecord],
    *,
    date_hints: dict[str, str] | None = None,
) -> dict[str, dict[str, Any]]:
    try:
        mod = importlib.import_module("backend.providers.raybet")
        fn = getattr(mod, "fetch_bet_settlements", None)
    except Exception:
        fn = None
    if fn is None or not bets:
        return {}

    payload = _build_settlement_payload(bets)
    proxy = get_config_store().effective_proxy()
    kwargs: dict[str, Any] = {"proxy_url": proxy}
    if date_hints:
        try:
            sig = inspect.signature(fn)
            if "date_hints" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            ):
                kwargs["date_hints"] = date_hints
        except (TypeError, ValueError):
            pass
    try:
        res = fn(payload, **kwargs)
        settlements = await res if inspect.isawaitable(res) else (res or {})
        return settlements if isinstance(settlements, dict) else {}
    except Exception:
        return {}


async def _call_fetch_upstream(
    bets: list[BetLedgerRecord],
    *,
    date_hints: dict[str, str] | None = None,
) -> dict[str, dict[str, Any]]:
    fn = _fetch_upstream_settlements
    if date_hints:
        try:
            sig = inspect.signature(fn)
            if "date_hints" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            ):
                return await fn(bets, date_hints=date_hints)
        except (TypeError, ValueError):
            pass
    return await fn(bets)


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
    *,
    notify: bool = True,
) -> list[dict[str, Any]]:
    settled_items: list[dict[str, Any]] = []
    stamped_matches: set[str] = set()
    now = datetime.now(timezone.utc)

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
        if notify:
            notifier = get_telegram_notifier()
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


async def _dispatch_post_commit_notifications(settled_items: list[dict[str, Any]]) -> None:
    if not settled_items:
        return
    pnl_by_mode: dict[str, float] = {}
    modes = sorted({str(item.get("mode") or "dry_run") for item in settled_items})
    async with get_session() as session:
        for mode in modes:
            risk = await compute_daily_risk_state(session, mode=mode)
            pnl_by_mode[mode] = risk.today_realized_pnl_k
    notifier = get_telegram_notifier()
    for item in settled_items:
        mode = str(item.get("mode") or "dry_run")
        await notifier.notify_bet_settled(
            mode=mode,
            match_label=item["match_label"],
            selection_name_vi=item["selection_name_vi"],
            status=item["status"],
            profit_k=item["profit_k"],
            today_pnl_k=pnl_by_mode.get(mode, 0.0),
        )


async def _settle_pending_subset(
    session: AsyncSession,
    pending: list[BetLedgerRecord],
    *,
    date_hints: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    if not pending:
        return []
    settlements = await _call_fetch_upstream(pending, date_hints=date_hints)
    if not settlements:
        return []
    return await _apply_settlements(session, pending, settlements, notify=True)


async def auto_settle_pending_bets(session: AsyncSession) -> list[dict[str, Any]]:
    async with _get_settlement_lock():
        stmt = select(BetLedgerRecord).where(BetLedgerRecord.status == "pending")
        pending = list((await session.execute(stmt)).scalars().all())
        return await _settle_pending_subset(session, pending)


async def settle_match_pending_bets(
    match_id: str,
    *,
    date_hint: str | None = None,
) -> list[dict[str, Any]]:
    """Settle pending bets for a single match without holding a SQLite write lock across HTTP I/O."""
    mid = str(match_id or "").strip()
    if not mid:
        return []
    async with _get_settlement_lock():
        async with get_session() as session:
            stmt = select(BetLedgerRecord).where(
                BetLedgerRecord.status == "pending",
                BetLedgerRecord.match_id == mid,
            )
            pending = list((await session.execute(stmt)).scalars().all())
            if not pending:
                return []
            hint = date_hint
            if not hint:
                mrec = await session.get(MatchRecord, mid)
                if mrec is not None:
                    ref_dt = _as_utc_dt(mrec.start_time) or _as_utc_dt(mrec.updated_at)
                    if ref_dt is not None:
                        hint = ref_dt.astimezone(_VN_TZ).strftime("%Y-%m-%d")

        hints = {mid: hint} if hint else None
        settlements = await _call_fetch_upstream(pending, date_hints=hints)
        if not settlements:
            return []

        bet_ids = [b.bet_id for b in pending if b.bet_id in settlements]
        if not bet_ids:
            return []

        async with get_session() as session:
            stmt = select(BetLedgerRecord).where(
                BetLedgerRecord.status == "pending",
                BetLedgerRecord.bet_id.in_(bet_ids),
            )
            fresh_pending = list((await session.execute(stmt)).scalars().all())
            settled = await _apply_settlements(session, fresh_pending, settlements, notify=False)

    if settled:
        await _dispatch_post_commit_notifications(settled)
        if any(item.get("mode") == "live" for item in settled):
            await refresh_balance_after_live_settlement()
    return settled


async def settle_single_bet_by_order_id(
    session: AsyncSession, raybet_order_id: str
) -> dict[str, Any] | None:
    """Resolve and settle a single pending bet immediately upon SocketCluster settlement push."""
    oid = str(raybet_order_id or "").strip()
    if not oid:
        return None
    async with _get_settlement_lock():
        stmt = select(BetLedgerRecord).where(
            BetLedgerRecord.status == "pending",
            BetLedgerRecord.raybet_order_id == oid,
        )
        rec = (await session.execute(stmt)).scalar_one_or_none()
        if rec is None:
            return None
        settlements = await _call_fetch_upstream([rec])
        if not settlements:
            return None
        settled = await _apply_settlements(session, [rec], settlements, notify=True)
        return settled[0] if settled else None


async def refresh_balance_after_live_settlement() -> None:
    """Refresh Raybet balance (zero AI calls) and auto-sync bankroll when live bets settle."""
    from backend.scheduler.events import get_event_bus, iso_now

    store = get_config_store()
    cfg = store.settings
    try:
        mod = importlib.import_module("backend.providers.raybet")
        fn = getattr(mod, "check_session_health", None)
        if fn is None:
            return
        res = fn(proxy_url=store.effective_proxy(), data_dir=cfg.data_dir)
        info = await res if inspect.isawaitable(res) else res
    except Exception:
        return

    if not info:
        return
    if isinstance(info, dict):
        valid = bool(info.get("session_valid", info.get("authenticated", False)))
        balance_k = info.get("balance_k")
        token_ttl = info.get("token_expires_in_sec")
    else:
        valid = bool(getattr(info, "session_valid", getattr(info, "authenticated", False)))
        balance_k = getattr(info, "balance_k", None)
        token_ttl = getattr(info, "token_expires_in_sec", None)
    bus = get_event_bus()
    bus.state.account_session_valid = valid
    if token_ttl is not None:
        bus.state.token_expires_in_sec = token_ttl
    bus.state.account_last_synced_at = iso_now()
    if balance_k is not None:
        bus.state.account_balance_k = float(balance_k)
        if valid and float(balance_k) > 0.0 and bool(getattr(cfg, "auto_sync_bankroll", False)):
            floor_k = float(getattr(cfg, "bankroll_min_floor_k", 50.0))
            cap_k = max(floor_k, float(getattr(cfg, "bankroll_max_cap_k", 2000.0)))
            clamped = round(min(max(float(balance_k), floor_k), cap_k), 2)
            if abs(float(cfg.bankroll_k) - clamped) >= 0.01:
                cfg.bankroll_k = clamped
                async with get_session() as session:
                    await save_runtime_settings(session, store.persist_dict())


def _as_utc_dt(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


async def run_pending_settlement_pass(
    *,
    now_mono: float | None = None,
    now_utc: datetime | None = None,
    force_outright: bool = False,
) -> dict[str, Any]:
    """Independent lightweight settlement pass that runs even while auto-scan is paused."""
    global _LAST_OUTRIGHT_CHECK_MONO, _LAST_PRE_START_CHECK_MONO

    now = time.monotonic() if now_mono is None else float(now_mono)
    current_utc = _as_utc_dt(now_utc) or datetime.now(timezone.utc)

    async with _get_settlement_lock():
        async with get_session() as session:
            stmt = select(BetLedgerRecord).where(BetLedgerRecord.status == "pending")
            pending = list((await session.execute(stmt)).scalars().all())
            if not pending:
                return {"checked": False, "reason": "no_pending", "settled_count": 0, "settled": []}

            match_ids = sorted({b.match_id for b in pending if b.match_id})
            start_by_match: dict[str, datetime | None] = {}
            date_hints: dict[str, str] = {}
            if match_ids:
                m_rows = (
                    await session.execute(
                        select(MatchRecord.match_id, MatchRecord.start_time, MatchRecord.updated_at).where(
                            MatchRecord.match_id.in_(match_ids)
                        )
                    )
                ).all()
                for mid, st, upd in m_rows:
                    st_utc = _as_utc_dt(st)
                    start_by_match[str(mid)] = st_utc
                    ref_dt = st_utc or _as_utc_dt(upd)
                    if ref_dt is not None:
                        date_hints[str(mid)] = ref_dt.astimezone(_VN_TZ).strftime("%Y-%m-%d")

            outright_bets: list[BetLedgerRecord] = []
            pre_start_bets: list[BetLedgerRecord] = []
            active_bets: list[BetLedgerRecord] = []
            for bet in pending:
                if is_outright_bet(bet):
                    outright_bets.append(bet)
                else:
                    match_start = start_by_match.get(bet.match_id)
                    if match_start is not None and match_start > current_utc:
                        pre_start_bets.append(bet)
                    else:
                        active_bets.append(bet)

            outright_due = bool(outright_bets) and (
                force_outright
                or _LAST_OUTRIGHT_CHECK_MONO is None
                or (now - _LAST_OUTRIGHT_CHECK_MONO) >= OUTRIGHT_ONLY_SETTLEMENT_INTERVAL_SEC
            )
            pre_start_due = bool(pre_start_bets) and (
                force_outright
                or _LAST_PRE_START_CHECK_MONO is None
                or (now - _LAST_PRE_START_CHECK_MONO) >= PRE_START_SETTLEMENT_INTERVAL_SEC
            )

            due_bets: list[BetLedgerRecord] = list(active_bets)
            if pre_start_due:
                due_bets.extend(pre_start_bets)
                _LAST_PRE_START_CHECK_MONO = now
            if outright_due:
                due_bets.extend(outright_bets)
                _LAST_OUTRIGHT_CHECK_MONO = now

            if not due_bets:
                reason = "pre_start_throttled" if pre_start_bets else "outright_throttled"
                return {"checked": False, "reason": reason, "settled_count": 0, "settled": []}

        settlements = await _call_fetch_upstream(due_bets, date_hints=date_hints)
        settled: list[dict[str, Any]] = []
        if settlements:
            due_ids = [b.bet_id for b in due_bets if b.bet_id in settlements]
            if due_ids:
                async with get_session() as session:
                    fresh_pending = list(
                        (
                            await session.execute(
                                select(BetLedgerRecord).where(
                                    BetLedgerRecord.status == "pending",
                                    BetLedgerRecord.bet_id.in_(due_ids),
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    settled = await _apply_settlements(session, fresh_pending, settlements, notify=False)

    if settled:
        await _dispatch_post_commit_notifications(settled)
        if any(item.get("mode") == "live" for item in settled):
            await refresh_balance_after_live_settlement()

    return {
        "checked": True,
        "reason": "settled" if settled else "pending_unresolved",
        "settled_count": len(settled),
        "settled": settled,
    }
