"""Pre-match LOL signals and full market explorer endpoints."""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select

from backend.app.serializers import (
    serialize_match_detail,
    serialize_match_summary,
    serialize_signal,
)
from backend.app.services.match_result_service import sync_single_match_result
from backend.db.engine import get_session
from backend.db.models import BetLedgerRecord, MatchRecord
from backend.db.repository import (
    list_bets_for_matches,
    list_match_odds_movement_snapshots,
    list_matches_filtered,
    list_predictions,
)
from backend.scheduler.events import iso_now

router = APIRouter(prefix="/api", tags=["markets"])


def _signal_sort_key(item: dict[str, Any], sort_by: str) -> tuple[Any, ...]:
    tier_rank = {"S": 0, "A": 1, "B": 2, "SKIP": 3}
    if sort_by == "win_prob":
        return (-item["win_prob"], -item["ev_pct"])
    if sort_by == "ev_pct":
        return (-item["ev_pct"], -item["win_prob"])
    if sort_by == "start_time":
        return (item["start_time"] or "9999", -item["win_prob"])
    score = item["win_prob"] * 100.0 + item["ev_pct"] * 0.65 - tier_rank.get(item["tier"], 3) * 8.0
    return (-score, -item["win_prob"])


@router.get("/signals")
async def get_signals(
    min_win_prob: float = Query(default=0.55, ge=0.0, le=0.95),
    min_ev_pct: float = Query(default=0.0),
    market_category: str = Query(default="all"),
    tiers: str = Query(default="S,A,B"),
    match_id: str | None = Query(default=None),
    sort_by: str = Query(default="score"),
    search: str | None = Query(default=None),
    tournament: str | None = Query(default=None),
    hide_low_data: bool = Query(default=False),
) -> dict[str, Any]:
    tier_list = [t.strip().upper() for t in tiers.split(",") if t.strip()]
    include_skip = "SKIP" in tier_list
    async with get_session() as session:
        rows = await list_predictions(
            session,
            min_win_prob=min_win_prob,
            min_ev_pct=min_ev_pct,
            tiers=tier_list or None,
            market_category=market_category,
            match_id=match_id,
            include_skip=include_skip,
            limit=500,
        )
        placed_stmt = select(
            BetLedgerRecord.match_id,
            BetLedgerRecord.market_id,
            BetLedgerRecord.selection_id,
            BetLedgerRecord.mode,
        ).where(BetLedgerRecord.status != "cancelled")
        placed_rows = (await session.execute(placed_stmt)).all()

    modes_by_sel: dict[tuple[str, str], set[str]] = defaultdict(set)
    modes_by_mkt: dict[tuple[str, str], set[str]] = defaultdict(set)
    for b_mid, b_mkt, b_sel, b_mode in placed_rows:
        if b_sel:
            modes_by_sel[(str(b_mid), str(b_sel))].add(str(b_mode))
        elif b_mkt:
            modes_by_mkt[(str(b_mid), str(b_mkt))].add(str(b_mode))

    tourn_q = (tournament or "").strip().lower()
    search_q = (search or "").strip().lower()
    items: list[dict[str, Any]] = []
    for r in rows:
        if hide_low_data and (r.data_reliability < 0.4 or r.data_reliability_label == "low"):
            continue
        if tourn_q and tourn_q != "all" and tourn_q not in (r.tournament_name or "").lower():
            continue
        if search_q:
            haystack = " ".join(
                (r.team_a, r.team_b, r.tournament_name, r.market_name_vi, r.selection_name_vi, r.round_label)
            ).lower()
            if search_q not in haystack:
                continue
        placed_modes = set(modes_by_sel.get((r.match_id, r.selection_id), set()))
        if not placed_modes and not r.selection_id and r.market_id:
            placed_modes = set(modes_by_mkt.get((r.match_id, r.market_id), set()))
        items.append(serialize_signal(r, placed_modes=sorted(placed_modes)))

    items.sort(key=lambda x: _signal_sort_key(x, sort_by))
    return {
        "generated_at": iso_now(),
        "total": len(items),
        "items": items,
    }


@router.get("/matches")
async def get_matches(
    status: str | None = Query(default="pre_match"),
    search: str | None = Query(default=None),
    has_bets: bool = Query(default=False),
    limit: int | None = Query(default=None, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    filter_status = None if status in (None, "", "all") else status
    async with get_session() as session:
        matches, total = await list_matches_filtered(
            session,
            status=filter_status,
            search=search,
            has_bets=has_bets,
            limit=limit,
            offset=offset,
        )
        match_ids = [m.match_id for m in matches]
        preds = await list_predictions(session, min_win_prob=0.0, min_ev_pct=-100.0, include_skip=True, limit=1000)
        bets = await list_bets_for_matches(session, match_ids)

    preds_by_match: dict[str, list[Any]] = defaultdict(list)
    for p in preds:
        preds_by_match[p.match_id].append(p)
    bets_by_match: dict[str, list[BetLedgerRecord]] = defaultdict(list)
    for b in bets:
        bets_by_match[b.match_id].append(b)

    items = [
        serialize_match_summary(m, preds_by_match.get(m.match_id, []), bets=bets_by_match.get(m.match_id, []))
        for m in matches
    ]
    return {
        "updated_at": iso_now(),
        "total": total,
        "has_more": (offset + len(items)) < total,
        "items": items,
    }


@router.get("/matches/{match_id}")
async def get_match_detail(match_id: str) -> dict[str, Any]:
    async with get_session() as session:
        rec = await session.get(MatchRecord, match_id)
        if rec is None:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy trận đấu {match_id}")
        preds = await list_predictions(
            session, match_id=match_id, min_win_prob=0.0, min_ev_pct=-100.0, include_skip=True, limit=500
        )
        snapshots = await list_match_odds_movement_snapshots(session, match_id=match_id)
        bets = await list_bets_for_matches(session, [match_id])
    return serialize_match_detail(rec, preds, snapshots, bets=bets)


@router.post("/matches/{match_id}/sync-result")
async def post_sync_match_result(match_id: str) -> dict[str, Any]:
    sync_res = await sync_single_match_result(match_id)
    if sync_res is None:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy trận đấu {match_id}")
    async with get_session() as session:
        rec = await session.get(MatchRecord, match_id)
        if rec is None:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy trận đấu {match_id}")
        preds = await list_predictions(
            session, match_id=match_id, min_win_prob=0.0, min_ev_pct=-100.0, include_skip=True, limit=500
        )
        snapshots = await list_match_odds_movement_snapshots(session, match_id=match_id)
        bets = await list_bets_for_matches(session, [match_id])
    return {
        **sync_res,
        "detail": serialize_match_detail(rec, preds, snapshots, bets=bets),
    }
