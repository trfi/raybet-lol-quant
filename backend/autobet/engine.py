"""Core 24/7 Auto-Bet execution engine enforcing all 3 bankroll safety locks."""
from __future__ import annotations

import asyncio
from collections import deque
from typing import Any

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy import select

from backend.app.schemas import BetPlaceRequest
from backend.app.services.bet_service import place_bet
from backend.autobet.locks import (
    MIN_RAYBET_STAKE_K,
    check_quality_lock,
    compute_daily_risk_state,
    format_locks_payload,
    has_duplicate_market_or_selection,
)
from backend.config import get_settings
from backend.db.engine import get_session
from backend.db.models import BetLedgerRecord, MatchRecord, PredictionRecord
from backend.db.repository import list_predictions
from backend.notifications.telegram import get_telegram_notifier
from backend.scheduler.events import iso_now


class AutoBetEngine:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._recent_decisions: deque[dict[str, Any]] = deque(maxlen=40)

    def _record(
        self,
        *,
        match_name: str,
        selection_label: str,
        tier: str,
        odds: float,
        stake_k: float,
        mode: str,
        outcome: str,
        reason_vi: str,
    ) -> None:
        self._recent_decisions.appendleft({
            "timestamp": iso_now(),
            "match_name": match_name,
            "selection_label": selection_label,
            "tier": tier,
            "odds": round(float(odds), 3),
            "stake_k": round(float(stake_k), 1),
            "mode": mode,
            "outcome": outcome,
            "reason_vi": reason_vi,
        })

    async def get_status(self) -> dict[str, Any]:
        cfg = get_settings()
        async with get_session() as session:
            risk = await compute_daily_risk_state(session, mode=cfg.auto_bet_mode)
        return {
            "enabled": bool(cfg.auto_bet_enabled),
            "mode": risk.mode,
            "active_locks": format_locks_payload(risk),
            "paused_reason": risk.paused_reason,
            "today_date_vn": risk.today_date_vn,
            "today_auto_bets_count": risk.today_auto_bets_count,
            "recent_decisions": list(self._recent_decisions),
        }

    async def evaluate_and_execute(self, *, manual_trigger: bool = False) -> dict[str, Any]:
        async with self._lock:
            cfg = get_settings()
            mode = (cfg.auto_bet_mode or "dry_run").strip().lower()
            if not cfg.auto_bet_enabled and not manual_trigger:
                return await self.get_status()

            notifier = get_telegram_notifier()
            async with get_session() as session:
                risk = await compute_daily_risk_state(session, mode=mode)
                if risk.stop_loss_tripped:
                    await notifier.notify_risk_limit_hit(
                        "STOP_LOSS",
                        "CHẠM GIỚI HẠN CẮT LỖ NGÀY (STOP-LOSS)",
                        f"Lãi/lỗ thực tế hôm nay ({mode.upper()}): {risk.today_realized_pnl_k:+.1f} K <= -{risk.daily_stop_loss_k:g} K.",
                    )
                    return await self._status_from_risk(risk)

                if risk.daily_cap_reached:
                    await notifier.notify_risk_limit_hit(
                        "DAILY_CAP",
                        "CHẠM TRẦN VỐN CƯỢC NGÀY",
                        f"Tổng vốn đã vào hôm nay ({mode.upper()}): {risk.today_staked_k:g} / {risk.daily_max_stake_k:g} K.",
                    )
                    return await self._status_from_risk(risk)

                if mode == "live" and not cfg.allow_live_execution:
                    return await self._status_from_risk(risk)

                preds = await list_predictions(
                    session,
                    min_win_prob=0.0,
                    min_ev_pct=-100.0,
                    include_skip=False,
                    limit=200,
                )
                existing = list(
                    (await session.execute(select(BetLedgerRecord).where(BetLedgerRecord.mode == mode)))
                    .scalars()
                    .all()
                )
                matches = {
                    m.match_id: m
                    for m in (await session.execute(select(MatchRecord))).scalars().all()
                }

                # Sort highest win_prob & EV first so best slips get priority under daily stake cap
                preds.sort(key=lambda p: (-p.win_prob, -p.ev_pct))

                for pred in preds:
                    await self._process_candidate(session, pred, matches.get(pred.match_id), existing, mode)

                final_risk = await compute_daily_risk_state(session, mode=mode)
                return await self._status_from_risk(final_risk)

    async def _process_candidate(
        self,
        session: Any,
        pred: PredictionRecord,
        match_rec: MatchRecord | None,
        existing: list[BetLedgerRecord],
        mode: str,
    ) -> None:
        cfg = get_settings()
        notifier = get_telegram_notifier()
        match_name = f"{pred.team_a} vs {pred.team_b}".strip() or pred.match_id
        sel_label = f"{pred.round_label} • {pred.market_name_vi}: {pred.selection_name_vi}"
        stake_k = max(float(pred.min_stake_k or MIN_RAYBET_STAKE_K), round(float(pred.kelly_stake_k or 0.0), 1))
        stake_k = min(stake_k, float(cfg.max_single_stake_k), float(pred.max_stake_k or cfg.max_single_stake_k))

        # Lock 3: Tier whitelist + Winrate/EV + Low-Reliability exclusion
        is_low_warn = bool(match_rec.is_showmatch_or_thin) if match_rec else (pred.data_reliability < cfg.auto_bet_min_reliability)
        rel = float(match_rec.data_reliability if match_rec else pred.data_reliability)
        ok_qual, reason_qual = check_quality_lock(
            tier=pred.tier,
            win_prob=pred.win_prob,
            ev_pct=pred.ev_pct,
            data_reliability=rel,
            is_low_data_warning=is_low_warn,
        )
        if not ok_qual:
            self._record(
                match_name=match_name, selection_label=sel_label, tier=pred.tier,
                odds=pred.decimal_odds, stake_k=stake_k, mode=mode, outcome="skipped", reason_vi=reason_qual,
            )
            return

        # Lock 1: Anti-duplicate per exact selection or market (allows other markets in same match)
        if has_duplicate_market_or_selection(existing, pred.match_id, pred.market_id, pred.selection_id):
            self._record(
                match_name=match_name, selection_label=sel_label, tier=pred.tier,
                odds=pred.decimal_odds, stake_k=stake_k, mode=mode, outcome="skipped",
                reason_vi="Đã vào kèo/lựa chọn này trước đó (Khóa chống vào trùng)",
            )
            return

        # Lock 2: Re-check daily cap and stop-loss right before each placement
        risk = await compute_daily_risk_state(session, mode=mode)
        if risk.stop_loss_tripped:
            self._record(
                match_name=match_name, selection_label=sel_label, tier=pred.tier,
                odds=pred.decimal_odds, stake_k=stake_k, mode=mode, outcome="blocked",
                reason_vi=risk.paused_reason or "Đã chạm Stop-Loss ngày",
            )
            await notifier.notify_risk_limit_hit("STOP_LOSS", "CHẠM GIỚI HẠN CẮT LỖ NGÀY", risk.paused_reason or "")
            return

        if risk.daily_max_stake_k > 0 and (risk.today_staked_k + stake_k) > risk.daily_max_stake_k:
            reason = f"Vượt trần vốn ngày ({risk.today_staked_k:g} + {stake_k:g} > {risk.daily_max_stake_k:g} K)"
            self._record(
                match_name=match_name, selection_label=sel_label, tier=pred.tier,
                odds=pred.decimal_odds, stake_k=stake_k, mode=mode, outcome="blocked", reason_vi=reason,
            )
            if risk.daily_cap_remaining_k < MIN_RAYBET_STAKE_K:
                await notifier.notify_risk_limit_hit("DAILY_CAP", "CHẠM TRẦN VỐN CƯỢC NGÀY", reason)
            return

        req = BetPlaceRequest(
            match_id=pred.match_id,
            market_id=pred.market_id,
            selection_id=pred.selection_id,
            signal_id=pred.signal_id,
            stake_k=stake_k,
            expected_odds=pred.decimal_odds,
            max_odds_drift_pct=cfg.max_odds_drift_pct,
            mode="live" if mode == "live" else "dry_run",
            dry_run=(mode != "live"),
            confirm_live=(mode == "live" and cfg.allow_live_execution),
        )
        try:
            res = await place_bet(session, req)
            if isinstance(res, JSONResponse):
                self._record(
                    match_name=match_name, selection_label=sel_label, tier=pred.tier,
                    odds=pred.decimal_odds, stake_k=stake_k, mode=mode, outcome="blocked",
                    reason_vi="Odds biến động hoặc kèo đang tạm khóa trên Raybet",
                )
                return
            placed_rec = await session.get(BetLedgerRecord, res["bet_id"])
            if placed_rec is not None:
                existing.append(placed_rec)
            self._record(
                match_name=match_name, selection_label=sel_label, tier=pred.tier,
                odds=res["executed_odds"], stake_k=res["stake_k"], mode=mode, outcome="placed",
                reason_vi=f"Auto-Bet thành công ({res['bet_id']})",
            )
            updated_risk = await compute_daily_risk_state(session, mode=mode)
            await notifier.notify_bet_placed(
                mode=mode,
                match_label=match_name,
                round_label=pred.round_label,
                market_name_vi=pred.market_name_vi,
                selection_name_vi=pred.selection_name_vi,
                odds=res["executed_odds"],
                stake_k=res["stake_k"],
                win_prob=pred.win_prob,
                ev_pct=pred.ev_pct,
                tier=pred.tier,
                today_staked_k=updated_risk.today_staked_k,
                daily_max_stake_k=updated_risk.daily_max_stake_k,
                source="AUTO-BET",
            )
        except HTTPException as exc:
            self._record(
                match_name=match_name, selection_label=sel_label, tier=pred.tier,
                odds=pred.decimal_odds, stake_k=stake_k, mode=mode, outcome="blocked",
                reason_vi=str(exc.detail),
            )

    async def _status_from_risk(self, risk: Any) -> dict[str, Any]:
        cfg = get_settings()
        return {
            "enabled": bool(cfg.auto_bet_enabled),
            "mode": risk.mode,
            "active_locks": format_locks_payload(risk),
            "paused_reason": risk.paused_reason,
            "today_date_vn": risk.today_date_vn,
            "today_auto_bets_count": risk.today_auto_bets_count,
            "recent_decisions": list(self._recent_decisions),
        }


_engine: AutoBetEngine | None = None


def get_autobet_engine() -> AutoBetEngine:
    global _engine
    if _engine is None:
        _engine = AutoBetEngine()
    return _engine
