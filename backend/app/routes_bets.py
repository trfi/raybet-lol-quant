"""1-Click bet execution, ledger tracking, and backtest calibration routes."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from backend.app.schemas import (
    BacktestRunRequest,
    BetPlaceRequest,
    BetPreviewRequest,
    BetSettleRequest,
)
from backend.app.serializers import serialize_bet
from backend.app.services.backtest_service import get_latest_backtest, run_backtest_job
from backend.app.services.bet_service import place_bet, preview_bet
from backend.app.services.ledger_service import get_bet_ledger
from backend.db.engine import get_session
from backend.db.models import BetLedgerRecord

router = APIRouter(prefix="/api", tags=["bets"])


@router.post("/bets/preview")
async def post_bet_preview(req: BetPreviewRequest) -> dict[str, Any]:
    async with get_session() as session:
        return await preview_bet(session, req)


@router.post("/bets/place")
async def post_bet_place(req: BetPlaceRequest) -> Any:
    async with get_session() as session:
        return await place_bet(session, req, notify_live_telegram=True)


@router.get("/bets")
async def get_bets(
    mode: str = Query(default="all"),
    status: str = Query(default="all"),
) -> dict[str, Any]:
    async with get_session() as session:
        return await get_bet_ledger(session, mode=mode, status=status)


@router.post("/bets/{bet_id}/cancel")
async def cancel_bet(bet_id: str) -> dict[str, Any]:
    async with get_session() as session:
        rec = await session.get(BetLedgerRecord, bet_id)
        if rec is None:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy đơn cược {bet_id}")
        if rec.mode == "live":
            raise HTTPException(
                status_code=400,
                detail="Không thể hủy đơn cược THẬT (LIVE) đã được Raybet chấp nhận.",
            )
        if rec.status != "pending":
            raise HTTPException(
                status_code=400,
                detail=f"Không thể hủy đơn cược ở trạng thái '{rec.status}'. Chỉ hỗ trợ hủy đơn Dry-Run đang chờ.",
            )
        rec.status = "cancelled"
        rec.profit_k = 0.0
        rec.settled_at = datetime.now(timezone.utc)
        await session.flush()
        return serialize_bet(rec)


@router.post("/bets/{bet_id}/settle")
async def settle_bet(bet_id: str, req: BetSettleRequest) -> dict[str, Any]:
    async with get_session() as session:
        rec = await session.get(BetLedgerRecord, bet_id)
        if rec is None:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy đơn cược {bet_id}")
        rec.status = req.status
        if req.status == "won":
            rec.profit_k = round(rec.stake_k * (rec.executed_odds - 1.0), 2)
        elif req.status == "lost":
            rec.profit_k = round(-rec.stake_k, 2)
        else:
            rec.profit_k = 0.0
        rec.settled_at = datetime.now(timezone.utc)
        await session.flush()
        return serialize_bet(rec)


@router.get("/backtest/latest")
async def get_backtest_latest() -> dict[str, Any]:
    async with get_session() as session:
        return await get_latest_backtest(session)


@router.post("/backtest/run")
async def post_backtest_run(req: BacktestRunRequest | None = None) -> dict[str, Any]:
    body = req or BacktestRunRequest()
    async with get_session() as session:
        return await run_backtest_job(
            session,
            max_matches=body.max_matches,
            min_win_prob=body.min_win_prob,
            min_ev_pct=body.min_ev_pct,
        )
