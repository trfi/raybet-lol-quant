"""Core 24/7 Auto-Bet execution engine enforcing Lock 1/2/3, Option 1 correlation haircut, time window, and steam guard."""
from __future__ import annotations

import asyncio
from collections import deque
import math
from typing import Any

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.autobet.locks import (
    MIN_RAYBET_STAKE_K,
    check_adverse_steam_lock,
    check_decision_risk_lock,
    check_quality_lock,
    check_time_to_start_lock,
    compute_daily_risk_state,
    count_same_correlation_group_bets,
    format_locks_payload,
    has_duplicate_market_or_selection,
    resolve_correlation_group,
)
from backend.autobet.reasons import classify_reason_code
from backend.config import get_settings
from backend.db.engine import get_session
from backend.db.models import AutoBetDecisionRecord, BetLedgerRecord, MatchRecord, PredictionRecord
from backend.db.repository import (
    count_auto_bet_decisions,
    insert_auto_bet_decision,
    list_auto_bet_decisions,
    list_auto_bet_decisions_page,
    list_predictions,
)
from backend.notifications.telegram import get_telegram_notifier
from backend.scheduler.events import format_iso_utc, iso_now


def _apply_haircut(
    base_stake_k: float,
    prior_same_group_count: int,
    *,
    enabled: bool,
    factor: float,
    min_stake_k: float,
) -> float:
    try:
        from backend.engine.kelly import apply_correlation_haircut
        return apply_correlation_haircut(
            base_stake_k,
            prior_same_group_count,
            enabled=enabled,
            factor=factor,
            min_stake_k=min_stake_k,
        )
    except Exception:
        if not enabled or prior_same_group_count <= 0:
            return float(math.floor(base_stake_k))
        scaled = math.floor(float(base_stake_k) * (float(factor) ** int(prior_same_group_count)))
        return float(max(math.ceil(min_stake_k), scaled))


def _serialize_decision_record(rec: AutoBetDecisionRecord) -> dict[str, Any]:
    ts = format_iso_utc(rec.timestamp) or iso_now()
    reason_code = classify_reason_code(rec.reason_vi, outcome=rec.outcome, explicit_code=getattr(rec, "reason_code", ""))
    return {
        "timestamp": ts,
        "match_id": rec.match_id,
        "market_id": getattr(rec, "market_id", "") or "",
        "selection_id": getattr(rec, "selection_id", "") or "",
        "match_name": rec.match_name,
        "selection_label": rec.selection_label,
        "tier": rec.tier,
        "odds": round(float(rec.odds or 1.0), 3),
        "stake_k": round(float(rec.stake_k or 0.0), 1),
        "win_prob": round(float(rec.win_prob), 4) if getattr(rec, "win_prob", None) is not None else None,
        "ev_pct": round(float(rec.ev_pct), 2) if getattr(rec, "ev_pct", None) is not None else None,
        "mode": rec.mode,
        "outcome": rec.outcome,
        "reason_code": reason_code,
        "reason_vi": rec.reason_vi,
        "correlation_group": rec.correlation_group or "",
    }


RECENT_DECISIONS_LIMIT = 200


class AutoBetEngine:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._recent_decisions: deque[dict[str, Any]] = deque(maxlen=RECENT_DECISIONS_LIMIT)

    async def _record(
        self,
        session: AsyncSession | None,
        *,
        match_id: str,
        match_name: str,
        selection_label: str,
        tier: str,
        odds: float,
        stake_k: float,
        mode: str,
        outcome: str,
        reason_vi: str,
        correlation_group: str = "",
        market_id: str = "",
        selection_id: str = "",
        win_prob: float | None = None,
        ev_pct: float | None = None,
        reason_code: str = "",
    ) -> None:
        resolved_code = classify_reason_code(reason_vi, outcome=outcome, explicit_code=reason_code)
        entry = {
            "timestamp": iso_now(),
            "match_id": match_id,
            "market_id": market_id,
            "selection_id": selection_id,
            "match_name": match_name,
            "selection_label": selection_label,
            "tier": tier,
            "odds": round(float(odds), 3),
            "stake_k": round(float(stake_k), 1),
            "win_prob": round(float(win_prob), 4) if win_prob is not None else None,
            "ev_pct": round(float(ev_pct), 2) if ev_pct is not None else None,
            "mode": mode,
            "outcome": outcome,
            "reason_code": resolved_code,
            "reason_vi": reason_vi,
            "correlation_group": correlation_group,
        }
        if outcome in {"skipped", "blocked"} and match_id and (selection_id or selection_label):
            matching = [
                d
                for d in self._recent_decisions
                if (
                    d.get("outcome") == outcome
                    and d.get("match_id") == match_id
                    and d.get("mode") == mode
                    and (
                        (selection_id and d.get("selection_id") == selection_id)
                        or (selection_label and d.get("selection_label") == selection_label)
                    )
                )
            ]
            preserve_prev = (
                outcome == "skipped"
                and resolved_code == "time_window"
                and any(
                    str(d.get("reason_code") or "").strip().lower() not in {"", "time_window", "other"}
                    for d in matching
                )
            )
            if not preserve_prev:
                self._recent_decisions = deque(
                    (d for d in self._recent_decisions if d not in matching),
                    maxlen=RECENT_DECISIONS_LIMIT,
                )
                self._recent_decisions.appendleft(entry)
        else:
            self._recent_decisions.appendleft(entry)
        if session is not None:
            try:
                await insert_auto_bet_decision(session, entry)
            except Exception:
                pass

    async def _load_decisions(self, session: AsyncSession, limit: int = RECENT_DECISIONS_LIMIT) -> list[dict[str, Any]]:
        try:
            rows = await list_auto_bet_decisions(session, limit=limit)
            if rows:
                return [_serialize_decision_record(r) for r in rows]
        except Exception:
            pass
        return list(self._recent_decisions)

    def prune_placed_decisions(self, bet_ids: set[str]) -> None:
        if not bet_ids or not self._recent_decisions:
            return
        tokens = tuple(f"({bid})" for bid in bet_ids if bid)
        if not tokens:
            return
        self._recent_decisions = deque(
            (
                d
                for d in self._recent_decisions
                if not (
                    str(d.get("outcome") or "").lower() == "placed"
                    and any(tok in str(d.get("reason_vi") or "") for tok in tokens)
                )
            ),
            maxlen=RECENT_DECISIONS_LIMIT,
        )

    async def get_decisions_page(
        self,
        *,
        page: int = 1,
        page_size: int = 25,
        outcome: str = "all",
    ) -> dict[str, Any]:
        norm_outcome = (outcome or "all").strip().lower()
        if norm_outcome not in {"all", "placed", "skipped", "blocked"}:
            norm_outcome = "all"
        async with get_session() as session:
            result = await list_auto_bet_decisions_page(
                session,
                page=page,
                page_size=page_size,
                outcome=None if norm_outcome == "all" else norm_outcome,
            )
            return {
                "page": result["page"],
                "page_size": result["page_size"],
                "total": result["total"],
                "total_pages": result["total_pages"],
                "outcome": norm_outcome,
                "counts": result["counts"],
                "items": [_serialize_decision_record(r) for r in result["rows"]],
            }

    async def get_status(self) -> dict[str, Any]:
        cfg = get_settings()
        async with get_session() as session:
            risk = await compute_daily_risk_state(session, mode=cfg.auto_bet_mode)
            return await self._status_from_risk(risk, session=session)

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
                    return await self._status_from_risk(risk, session=session)

                if risk.daily_cap_reached:
                    await notifier.notify_risk_limit_hit(
                        "DAILY_CAP",
                        "CHẠM TRẦN VỐN CƯỢC NGÀY",
                        f"Tổng vốn đã vào hôm nay ({mode.upper()}): {risk.today_staked_k:g} / {risk.daily_max_stake_k:g} K.",
                    )
                    return await self._status_from_risk(risk, session=session)

                if mode == "live" and not cfg.allow_live_execution:
                    return await self._status_from_risk(risk, session=session)

                preds = await list_predictions(
                    session,
                    min_win_prob=0.0,
                    min_ev_pct=-100.0,
                    include_skip=False,
                    limit=1000,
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

                preds.sort(key=lambda p: (-p.win_prob, -p.ev_pct))

                for pred in preds:
                    await self._process_candidate(session, pred, matches.get(pred.match_id), existing, mode)

                final_risk = await compute_daily_risk_state(session, mode=mode)
                return await self._status_from_risk(final_risk, session=session)

    async def _process_candidate(
        self,
        session: AsyncSession,
        pred: PredictionRecord,
        match_rec: MatchRecord | None,
        existing: list[BetLedgerRecord],
        mode: str,
    ) -> None:
        cfg = get_settings()
        notifier = get_telegram_notifier()
        match_name = f"{pred.team_a} vs {pred.team_b}".strip() or pred.match_id
        sel_label = f"{pred.round_label} • {pred.market_name_vi}: {pred.selection_name_vi}"
        corr_group = resolve_correlation_group(
            pred.market_type, pred.round_label, pred.selection_name_vi, pred.team_a, pred.team_b
        )

        effective_min = float(max(math.ceil(MIN_RAYBET_STAKE_K), math.ceil(float(pred.min_stake_k or MIN_RAYBET_STAKE_K))))
        hard_cap = float(math.floor(min(float(cfg.max_single_stake_k), float(pred.max_stake_k or cfg.max_single_stake_k))))
        raw_stake = max(effective_min, float(pred.kelly_stake_k or 0.0))
        stake_k = float(math.floor(min(raw_stake, hard_cap))) if hard_cap >= effective_min else float(math.floor(min(raw_stake, float(cfg.max_single_stake_k))))

        common_meta = {
            "market_id": pred.market_id,
            "selection_id": pred.selection_id,
            "win_prob": pred.win_prob,
            "ev_pct": pred.ev_pct,
        }

        if match_rec is not None and match_rec.status != "pre_match":
            return

        if (
            str(pred.bo_format or "").strip().upper() == "OUTRIGHT"
            or (pred.round_label or "").strip() == "Chung cuộc"
            or str(pred.market_type or "").strip().lower().startswith("outright")
            or (match_rec is not None and match_rec.bo_type == 0)
        ):
            await self._record(
                session, match_id=pred.match_id, match_name=match_name, selection_label=sel_label,
                tier=pred.tier, odds=pred.decimal_odds, stake_k=stake_k, mode=mode,
                outcome="skipped", reason_code="outright",
                reason_vi="Bỏ qua kèo Chung cuộc/Đặc biệt giải đấu trong Auto-Bet để bảo toàn vòng quay vốn ngày",
                correlation_group=corr_group, **common_meta,
            )
            return

        # Lock 1: Anti-duplicate per exact selection or market (checked early so already-placed bets never log late time-window skips)
        if has_duplicate_market_or_selection(existing, pred.match_id, pred.market_id, pred.selection_id):
            await self._record(
                session, match_id=pred.match_id, match_name=match_name, selection_label=sel_label,
                tier=pred.tier, odds=pred.decimal_odds, stake_k=stake_k, mode=mode,
                outcome="skipped", reason_code="duplicate",
                reason_vi="Đã vào kèo/lựa chọn này trước đó (Khóa chống vào trùng)",
                correlation_group=corr_group, **common_meta,
            )
            return

        # Lock 3: Tier whitelist + Winrate/EV + Low-Reliability exclusion
        is_low_warn = bool(match_rec.is_showmatch_or_thin) if match_rec else (pred.data_reliability < cfg.auto_bet_min_reliability)
        rel = min(float(match_rec.data_reliability), float(pred.data_reliability)) if match_rec else float(pred.data_reliability)
        ok_qual, reason_qual = check_quality_lock(
            tier=pred.tier,
            win_prob=pred.win_prob,
            ev_pct=pred.ev_pct,
            data_reliability=rel,
            is_low_data_warning=is_low_warn,
        )
        if not ok_qual:
            await self._record(
                session, match_id=pred.match_id, match_name=match_name, selection_label=sel_label,
                tier=pred.tier, odds=pred.decimal_odds, stake_k=stake_k, mode=mode,
                outcome="skipped", reason_vi=reason_qual, correlation_group=corr_group, **common_meta,
            )
            return

        # Gemini Decision 2 Tier-2 Volatility Risk Gate (persisted fail-safe across scans)
        ok_risk, reason_risk = check_decision_risk_lock(match_rec)
        if not ok_risk:
            await self._record(
                session, match_id=pred.match_id, match_name=match_name, selection_label=sel_label,
                tier=pred.tier, odds=pred.decimal_odds, stake_k=stake_k, mode=mode,
                outcome="skipped", reason_code="decision_risk",
                reason_vi=reason_risk, correlation_group=corr_group, **common_meta,
            )
            return

        # Time-to-Start Window Lock
        start_dt = pred.start_time or (match_rec.start_time if match_rec else None)
        ok_time, reason_time = check_time_to_start_lock(
            start_dt,
            match_status=(match_rec.status if match_rec else None),
        )
        if not ok_time:
            await self._record(
                session, match_id=pred.match_id, match_name=match_name, selection_label=sel_label,
                tier=pred.tier, odds=pred.decimal_odds, stake_k=stake_k, mode=mode,
                outcome="skipped", reason_code="time_window",
                reason_vi=reason_time, correlation_group=corr_group, **common_meta,
            )
            return

        # Adverse Steam Guard
        ok_steam, reason_steam = check_adverse_steam_lock(
            pred.match_id,
            pred.selection_id,
            correlation_group=corr_group,
            market_type=pred.market_type,
            round_label=pred.round_label,
            selection_name_vi=pred.selection_name_vi,
            team_a=pred.team_a,
            team_b=pred.team_b,
        )
        if not ok_steam:
            await self._record(
                session, match_id=pred.match_id, match_name=match_name, selection_label=sel_label,
                tier=pred.tier, odds=pred.decimal_odds, stake_k=stake_k, mode=mode,
                outcome="skipped", reason_code="adverse_steam",
                reason_vi=reason_steam, correlation_group=corr_group, **common_meta,
            )
            return

        # Option 1: Correlation Group Kelly Haircut (soft stake scaling only — never blocks the bet)
        haircut_enabled = bool(getattr(cfg, "correlation_haircut_enabled", True))
        haircut_factor = float(getattr(cfg, "correlation_haircut_factor", 0.7))
        prior_same_group = count_same_correlation_group_bets(
            existing,
            match_id=pred.match_id,
            target_group=corr_group,
            team_a=pred.team_a,
            team_b=pred.team_b,
        )
        haircut_note = ""
        if haircut_enabled and prior_same_group > 0:
            scaled_stake = _apply_haircut(
                stake_k,
                prior_same_group,
                enabled=True,
                factor=haircut_factor,
                min_stake_k=effective_min,
            )
            stake_k = float(math.floor(min(scaled_stake, hard_cap))) if hard_cap >= effective_min else float(math.floor(scaled_stake))
            mult = haircut_factor ** prior_same_group
            haircut_note = f" [Co nhẹ Kelly ×{mult:.2f} do cùng nhóm {corr_group}]"
        else:
            stake_k = float(math.floor(stake_k))

        # Lock 2: Re-check daily cap and stop-loss right before each placement
        risk = await compute_daily_risk_state(session, mode=mode)
        if risk.stop_loss_tripped:
            await self._record(
                session, match_id=pred.match_id, match_name=match_name, selection_label=sel_label,
                tier=pred.tier, odds=pred.decimal_odds, stake_k=stake_k, mode=mode,
                outcome="blocked", reason_code="blocked_risk",
                reason_vi=risk.paused_reason or "Đã chạm Stop-Loss ngày",
                correlation_group=corr_group, **common_meta,
            )
            await notifier.notify_risk_limit_hit("STOP_LOSS", "CHẠM GIỚI HẠN CẮT LỖ NGÀY", risk.paused_reason or "")
            return

        if risk.daily_max_stake_k > 0 and (risk.today_staked_k + stake_k) > risk.daily_max_stake_k:
            reason = f"Vượt trần vốn ngày ({risk.today_staked_k:g} + {stake_k:g} > {risk.daily_max_stake_k:g} K)"
            await self._record(
                session, match_id=pred.match_id, match_name=match_name, selection_label=sel_label,
                tier=pred.tier, odds=pred.decimal_odds, stake_k=stake_k, mode=mode,
                outcome="blocked", reason_code="blocked_risk",
                reason_vi=reason, correlation_group=corr_group, **common_meta,
            )
            if risk.daily_cap_remaining_k < MIN_RAYBET_STAKE_K:
                await notifier.notify_risk_limit_hit("DAILY_CAP", "CHẠM TRẦN VỐN CƯỢC NGÀY", reason)
            return

        from backend.app.schemas import BetPlaceRequest
        from backend.app.services.bet_service import place_bet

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
            res = await place_bet(session, req, source="auto_bet")
            if isinstance(res, JSONResponse):
                await self._record(
                    session, match_id=pred.match_id, match_name=match_name, selection_label=sel_label,
                    tier=pred.tier, odds=pred.decimal_odds, stake_k=stake_k, mode=mode,
                    outcome="blocked", reason_code="blocked_execution",
                    reason_vi="Odds biến động hoặc kèo đang tạm khóa trên Raybet",
                    correlation_group=corr_group, **common_meta,
                )
                return
            placed_rec = await session.get(BetLedgerRecord, res["bet_id"])
            if placed_rec is not None:
                if not getattr(placed_rec, "market_type", ""):
                    placed_rec.market_type = pred.market_type
                existing.append(placed_rec)
            await self._record(
                session, match_id=pred.match_id, match_name=match_name, selection_label=sel_label,
                tier=pred.tier, odds=res["executed_odds"], stake_k=res["stake_k"], mode=mode,
                outcome="placed", reason_code="placed",
                reason_vi=f"Auto-Bet thành công ({res['bet_id']}){haircut_note}",
                correlation_group=corr_group, **common_meta,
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
            await self._record(
                session, match_id=pred.match_id, match_name=match_name, selection_label=sel_label,
                tier=pred.tier, odds=pred.decimal_odds, stake_k=stake_k, mode=mode,
                outcome="blocked", reason_code="blocked_execution",
                reason_vi=str(exc.detail), correlation_group=corr_group, **common_meta,
            )

    async def _status_from_risk(self, risk: Any, *, session: AsyncSession | None = None) -> dict[str, Any]:
        cfg = get_settings()
        decisions = await self._load_decisions(session) if session is not None else list(self._recent_decisions)
        total_count = len(decisions)
        if session is not None:
            try:
                total_count = await count_auto_bet_decisions(session)
            except Exception:
                total_count = len(decisions)
        return {
            "enabled": bool(cfg.auto_bet_enabled),
            "mode": risk.mode,
            "active_locks": format_locks_payload(risk),
            "paused_reason": risk.paused_reason,
            "today_date_vn": risk.today_date_vn,
            "today_auto_bets_count": risk.today_auto_bets_count,
            "decisions_total": total_count,
            "recent_decisions": decisions,
        }


_engine: AutoBetEngine | None = None


def get_autobet_engine() -> AutoBetEngine:
    global _engine
    if _engine is None:
        _engine = AutoBetEngine()
    return _engine
