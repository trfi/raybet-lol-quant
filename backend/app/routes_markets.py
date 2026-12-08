"""Pre-match LOL signals and full market explorer endpoints."""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from backend.app.serializers import (
    serialize_match_detail,
    serialize_match_summary,
    serialize_signal,
)
from backend.db.engine import get_session
from backend.db.models import MatchRecord
from backend.db.repository import list_matches, list_odds_history, list_predictions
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
            limit=300,
        )
    items = [serialize_signal(r) for r in rows]
    items.sort(key=lambda x: _signal_sort_key(x, sort_by))
    return {
        "generated_at": iso_now(),
        "total": len(items),
        "items": items,
    }


@router.get("/matches")
async def get_matches(status: str | None = Query(default="pre_match")) -> dict[str, Any]:
    filter_status = None if status in (None, "", "all") else status
    async with get_session() as session:
        matches = await list_matches(session, status=filter_status)
        preds = await list_predictions(session, min_win_prob=0.0, min_ev_pct=-100.0, include_skip=True, limit=1000)

    preds_by_match: dict[str, list[Any]] = defaultdict(list)
    for p in preds:
        preds_by_match[p.match_id].append(p)

    items = [serialize_match_summary(m, preds_by_match.get(m.match_id, [])) for m in matches]
    return {
        "updated_at": iso_now(),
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
        snapshots = await list_odds_history(session, match_id=match_id, limit=300)
    return serialize_match_detail(rec, preds, snapshots)
