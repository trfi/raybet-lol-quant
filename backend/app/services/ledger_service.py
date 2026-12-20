"""Bet ledger analytics, CLV breakdowns, UTC+7 equity curve, and CSV export."""
from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.serializers import serialize_bet
from backend.db.models import AutoBetDecisionRecord, BetLedgerRecord
from backend.db.repository import list_bets

VN_TZ = timezone(timedelta(hours=7))

_CATEGORY_LABELS: dict[str, str] = {
    "main": "Kèo chính",
    "prop": "Kèo phụ",
}

_SOURCE_LABELS: dict[str, str] = {
    "auto_bet": "Auto-Bet",
    "manual": "1-Click",
}

_MARKET_TYPE_LABELS: dict[str, str] = {
    "match_winner": "Đội thắng trận",
    "map_winner": "Đội thắng ván",
    "map_handicap": "Chấp ván",
    "exact_map_score": "Tỉ số ván",
    "total_maps_ou": "Tổng số ván",
    "total_kills_ou": "Tổng mạng",
    "team_total_kills_ou": "Tổng mạng đội",
    "kill_handicap": "Chấp mạng",
    "pre_10m_kills_ou": "Mạng trước 10p",
    "race_to_kills": "Đua mạng",
    "max_player_kills_ou": "Max mạng cá nhân",
    "max_player_deaths_ou": "Max chết cá nhân",
    "support_kills_ou": "Mạng Hỗ trợ",
    "duration_ou": "Thời gian ván",
    "first_blood": "Chiến công đầu",
    "surviving_players_ou": "Tướng sống sót",
}


def _to_vn_dt(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    aware = dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    return aware.astimezone(VN_TZ)


def _to_vn_date(dt: datetime) -> str:
    vn = _to_vn_dt(dt)
    assert vn is not None
    return vn.strftime("%Y-%m-%d")


def _build_breakdown(
    rows: list[BetLedgerRecord],
    *,
    key_fn: Callable[[BetLedgerRecord], str],
    label_fn: Callable[[str], str],
    order: tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    grouped: dict[str, list[BetLedgerRecord]] = defaultdict(list)
    for r in rows:
        grouped[key_fn(r)].append(r)

    keys = list(grouped.keys())
    if order:
        rank = {k: i for i, k in enumerate(order)}
        keys.sort(key=lambda k: (rank.get(k, 99), -len(grouped[k]), k))
    else:
        keys.sort(key=lambda k: (-len(grouped[k]), k))

    out: list[dict[str, Any]] = []
    for k in keys:
        grp = grouped[k]
        won = sum(1 for r in grp if r.status == "won")
        lost = sum(1 for r in grp if r.status == "lost")
        decided = won + lost
        staked = sum(r.stake_k for r in grp)
        settled_staked = sum(r.stake_k for r in grp if r.status in {"won", "lost"})
        profit = sum(r.profit_k for r in grp)
        clvs = [float(r.clv_pct) for r in grp if r.clv_pct is not None]
        out.append({
            "key": k,
            "label": label_fn(k),
            "bets": len(grp),
            "won": won,
            "lost": lost,
            "hit_rate": round(won / decided, 4) if decided > 0 else 0.0,
            "staked_k": round(staked, 2),
            "profit_k": round(profit, 2),
            "roi_pct": round((profit / settled_staked) * 100.0, 2) if settled_staked > 0 else 0.0,
            "avg_clv_pct": round(sum(clvs) / len(clvs), 2) if clvs else None,
        })
    return out


async def _count_bets_by_mode(session: AsyncSession, status: str = "all") -> dict[str, int]:
    stmt = select(BetLedgerRecord.mode, func.count(BetLedgerRecord.bet_id)).group_by(BetLedgerRecord.mode)
    if status != "all":
        stmt = stmt.where(BetLedgerRecord.status == status)
    counts = {"live": 0, "dry_run": 0}
    for mode_val, cnt in (await session.execute(stmt)).all():
        key = "live" if str(mode_val or "").strip().lower() == "live" else "dry_run"
        counts[key] += int(cnt or 0)
    counts["all"] = counts["live"] + counts["dry_run"]
    return counts


async def get_bet_ledger(
    session: AsyncSession, mode: str = "all", status: str = "all"
) -> dict[str, Any]:
    rows = await list_bets(session, mode=mode, status=status)
    mode_counts = await _count_bets_by_mode(session, status=status)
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
    clv_values = [float(r.clv_pct) for r in active_rows if r.clv_pct is not None]
    avg_clv = round(sum(clv_values) / len(clv_values), 2) if clv_values else None

    by_day: dict[str, dict[str, float]] = defaultdict(
        lambda: {"profit": 0.0, "staked": 0.0, "count": 0}
    )
    for r in reversed(active_rows):
        day = _to_vn_date(r.placed_at)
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

    breakdowns = {
        "by_tier": _build_breakdown(
            active_rows,
            key_fn=lambda r: (r.tier or "SKIP").upper(),
            label_fn=lambda k: f"Tier {k}",
            order=("S", "A", "B", "SKIP"),
        ),
        "by_category": _build_breakdown(
            active_rows,
            key_fn=lambda r: (r.market_category or "main").lower(),
            label_fn=lambda k: _CATEGORY_LABELS.get(k, k),
            order=("main", "prop"),
        ),
        "by_market_type": _build_breakdown(
            active_rows,
            key_fn=lambda r: r.market_type or "other",
            label_fn=lambda k: _MARKET_TYPE_LABELS.get(k, k),
        ),
        "by_tournament": _build_breakdown(
            active_rows,
            key_fn=lambda r: r.tournament or "Khác",
            label_fn=lambda k: k,
        ),
        "by_source": _build_breakdown(
            active_rows,
            key_fn=lambda r: (r.source or "manual").lower(),
            label_fn=lambda k: _SOURCE_LABELS.get(k, k),
            order=("auto_bet", "manual"),
        ),
    }

    return {
        "mode_counts": mode_counts,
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
            "avg_clv_pct": avg_clv,
            "clv_sample_count": len(clv_values),
        },
        "breakdowns": breakdowns,
        "equity_curve": curve,
        "items": [serialize_bet(r) for r in rows],
    }


async def export_bets_csv(
    session: AsyncSession, mode: str = "all", status: str = "all"
) -> str:
    rows = await list_bets(session, mode=mode, status=status, limit=5000)
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow([
        "bet_id",
        "placed_at_vn",
        "mode",
        "source",
        "status",
        "tournament",
        "match_label",
        "round_label",
        "market_category",
        "market_type",
        "market_name_vi",
        "selection_name_vi",
        "tier",
        "stake_k",
        "executed_odds",
        "closing_odds",
        "clv_pct",
        "win_prob_at_bet",
        "ev_pct_at_bet",
        "potential_payout_k",
        "profit_k",
        "settled_at_vn",
        "raybet_order_id",
    ])
    for r in rows:
        placed_vn = _to_vn_dt(r.placed_at)
        settled_vn = _to_vn_dt(r.settled_at)
        writer.writerow([
            r.bet_id,
            placed_vn.strftime("%Y-%m-%d %H:%M:%S") if placed_vn else "",
            r.mode,
            r.source or "manual",
            r.status,
            r.tournament,
            r.match_label,
            r.round_label,
            r.market_category or "main",
            r.market_type or "",
            r.market_name_vi,
            r.selection_name_vi,
            r.tier,
            round(r.stake_k, 2),
            round(r.executed_odds, 4),
            round(r.closing_odds, 4) if r.closing_odds is not None else "",
            round(r.clv_pct, 2) if r.clv_pct is not None else "",
            round(r.win_prob_at_bet, 4),
            round(r.ev_pct_at_bet, 2),
            round(r.potential_payout_k, 2),
            round(r.profit_k, 2),
            settled_vn.strftime("%Y-%m-%d %H:%M:%S") if settled_vn else "",
            r.raybet_order_id or "",
        ])
    return buf.getvalue()


def _is_pending_live_bet(rec: BetLedgerRecord) -> bool:
    mode = (rec.mode or "").strip().lower()
    status = (rec.status or "").strip().lower()
    return mode == "live" and status in {"pending", "placed_dry_run"}


async def delete_bets_bulk(session: AsyncSession, bet_ids: list[str]) -> dict[str, Any]:
    """Hard-delete selected bets and cascade-delete matching Auto-Bet placed logs."""
    clean_ids: list[str] = []
    seen: set[str] = set()
    for raw in bet_ids:
        bid = str(raw or "").strip()
        if bid and bid not in seen:
            seen.add(bid)
            clean_ids.append(bid)
    if not clean_ids:
        raise HTTPException(status_code=400, detail="Vui lòng chọn ít nhất một đơn cược để xóa.")

    stmt = select(BetLedgerRecord).where(BetLedgerRecord.bet_id.in_(clean_ids))
    records = list((await session.execute(stmt)).scalars().all())
    if not records:
        raise HTTPException(status_code=404, detail="Không tìm thấy đơn cược nào để xóa.")

    blocked_live = [r.bet_id for r in records if _is_pending_live_bet(r)]
    if blocked_live:
        raise HTTPException(
            status_code=400,
            detail="Không thể xóa đơn LIVE đang chờ kết quả. Chỉ hỗ trợ xóa đơn LIVE đã chốt hoặc đơn Dry-Run.",
        )

    rec_by_id = {r.bet_id: r for r in records}
    deleted_ids = [bid for bid in clean_ids if bid in rec_by_id]
    not_found_ids = [bid for bid in clean_ids if bid not in rec_by_id]
    deleted_id_set = set(deleted_ids)

    match_ids = {r.match_id for r in records if r.match_id}
    decision_ids_to_delete: list[int] = []
    if match_ids:
        dec_stmt = select(AutoBetDecisionRecord).where(
            AutoBetDecisionRecord.outcome == "placed",
            AutoBetDecisionRecord.match_id.in_(match_ids),
        )
        placed_decisions = list((await session.execute(dec_stmt)).scalars().all())
        tokens = tuple(f"({bid})" for bid in deleted_ids)
        auto_bet_keys: set[tuple[str, str, str]] = {
            (r.match_id, str(r.selection_id or "").strip(), (r.mode or "dry_run").strip().lower())
            for r in records
            if (r.source or "").strip().lower() == "auto_bet" and r.selection_id
        }
        for dec in placed_decisions:
            reason = str(dec.reason_vi or "")
            if any(tok in reason for tok in tokens):
                decision_ids_to_delete.append(dec.id)
                continue
            if "(" not in reason:
                key = (dec.match_id, str(dec.selection_id or "").strip(), (dec.mode or "dry_run").strip().lower())
                if key in auto_bet_keys:
                    decision_ids_to_delete.append(dec.id)

    if decision_ids_to_delete:
        await session.execute(
            delete(AutoBetDecisionRecord).where(AutoBetDecisionRecord.id.in_(decision_ids_to_delete))
        )

    await session.execute(delete(BetLedgerRecord).where(BetLedgerRecord.bet_id.in_(deleted_ids)))
    await session.flush()

    from backend.autobet.engine import get_autobet_engine

    get_autobet_engine().prune_placed_decisions(deleted_id_set)

    return {
        "ok": True,
        "deleted_count": len(deleted_ids),
        "deleted_bet_ids": deleted_ids,
        "deleted_decisions_count": len(decision_ids_to_delete),
        "not_found_ids": not_found_ids,
    }
