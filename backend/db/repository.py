"""Database repository helpers aligned with docs/api_contract.md."""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, delete, desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.models import (
    AiUsageLogRecord,
    AppSettingRecord,
    AutoBetDecisionRecord,
    BacktestRunRecord,
    BetLedgerRecord,
    MarketSnapshotRecord,
    MatchRecord,
    NewMatchWatcherRecord,
    PipelineRunRecord,
    PredictionRecord,
)


def _as_utc(dt: datetime | str | None) -> datetime | None:
    if dt is None:
        return None
    if isinstance(dt, str):
        try:
            dt = datetime.fromisoformat(dt.replace("Z", "+00:00"))
        except ValueError:
            return None
    return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


async def upsert_match(session: AsyncSession, data: dict[str, Any]) -> MatchRecord:
    rec = await session.get(MatchRecord, data["match_id"])
    if rec is None:
        rec = MatchRecord(match_id=data["match_id"])
        session.add(rec)
    for k in (
        "tournament_id", "tournament_name", "bo_type", "status", "start_time",
        "team_home", "team_away", "team_home_logo", "team_away_logo",
        "market_count", "data_reliability", "is_showmatch_or_thin",
        "home_score", "away_score", "result_synced_at",
    ):
        if k in data:
            setattr(rec, k, data[k])
    if "raw_markets" in data:
        rec.raw_markets_json = json.dumps(data["raw_markets"], ensure_ascii=False, default=str)
    if "historical_context" in data:
        rec.historical_context_json = json.dumps(data["historical_context"], ensure_ascii=False, default=str)
    if "round_scores" in data:
        rec.round_scores_json = json.dumps(data["round_scores"], ensure_ascii=False, default=str)
    if "archived_predictions" in data:
        rec.archived_predictions_json = json.dumps(data["archived_predictions"], ensure_ascii=False, default=str)
    if "settlement_results" in data:
        rec.settlement_results_json = json.dumps(data["settlement_results"], ensure_ascii=False, default=str)
    rec.updated_at = datetime.now(timezone.utc)
    return rec


async def add_market_snapshots(session: AsyncSession, snapshots: list[dict[str, Any]]) -> int:
    if not snapshots:
        return 0
    match_ids = {str(s.get("match_id", "")) for s in snapshots if s.get("match_id")}
    latest: dict[tuple[str, str], tuple[float, datetime]] = {}
    if match_ids:
        rn = (
            func.row_number()
            .over(
                partition_by=(MarketSnapshotRecord.match_id, MarketSnapshotRecord.selection_id),
                order_by=(desc(MarketSnapshotRecord.captured_at), desc(MarketSnapshotRecord.id)),
            )
            .label("rn")
        )
        subq = (
            select(
                MarketSnapshotRecord.match_id,
                MarketSnapshotRecord.selection_id,
                MarketSnapshotRecord.decimal_odds,
                MarketSnapshotRecord.captured_at,
                rn,
            )
            .where(MarketSnapshotRecord.match_id.in_(match_ids))
            .subquery()
        )
        res = await session.execute(
            select(subq.c.match_id, subq.c.selection_id, subq.c.decimal_odds, subq.c.captured_at).where(subq.c.rn == 1)
        )
        for mid, sid, odds_val, cap_at in res.all():
            ts = _as_utc(cap_at) or datetime.now(timezone.utc)
            latest[(str(mid), str(sid))] = (float(odds_val), ts)

    rows: list[MarketSnapshotRecord] = []
    now = datetime.now(timezone.utc)
    for snap in snapshots:
        snap_data = dict(snap)
        key = (str(snap_data.get("match_id", "")), str(snap_data.get("selection_id", "")))
        new_odds = float(snap_data.get("decimal_odds", 1.0))
        captured_at = _as_utc(snap_data.get("captured_at")) or now
        snap_data["captured_at"] = captured_at

        prev = latest.get(key)
        if prev is None:
            snap_data["is_opening"] = True
            snap_data.setdefault("is_closing", False)
            rows.append(MarketSnapshotRecord(**snap_data))
            latest[key] = (new_odds, captured_at)
            continue

        prev_odds, prev_ts = prev
        elapsed_sec = (captured_at - prev_ts).total_seconds()
        if abs(new_odds - prev_odds) < 1e-4 and elapsed_sec < 3600.0:
            continue

        snap_data.setdefault("is_opening", False)
        snap_data.setdefault("is_closing", False)
        rows.append(MarketSnapshotRecord(**snap_data))
        latest[key] = (new_odds, captured_at)

    if rows:
        session.add_all(rows)
    return len(rows)


def compute_clv_pct(
    bet_devig_prob: float | None, closing_devig_prob: float | None
) -> float | None:
    if bet_devig_prob is None or closing_devig_prob is None:
        return None
    if bet_devig_prob <= 0.0 or closing_devig_prob <= 0.0:
        return None
    return round((float(closing_devig_prob) - float(bet_devig_prob)) * 100.0, 2)


async def _get_latest_snapshots_for_match(
    session: AsyncSession, match_id: str, *, mark_closing: bool = False
) -> dict[str, MarketSnapshotRecord]:
    stmt = (
        select(MarketSnapshotRecord)
        .where(MarketSnapshotRecord.match_id == match_id)
        .order_by(desc(MarketSnapshotRecord.captured_at), desc(MarketSnapshotRecord.id))
    )
    snaps = list((await session.execute(stmt)).scalars().all())
    by_sel: dict[str, MarketSnapshotRecord] = {}
    for snap in snaps:
        if snap.selection_id not in by_sel:
            by_sel[snap.selection_id] = snap
            if mark_closing and not snap.is_closing:
                snap.is_closing = True
    return by_sel


async def stamp_closing_lines_for_match(session: AsyncSession, match_id: str) -> int:
    stmt_closing = (
        select(MarketSnapshotRecord)
        .where(MarketSnapshotRecord.match_id == match_id, MarketSnapshotRecord.is_closing.is_(True))
        .order_by(desc(MarketSnapshotRecord.captured_at), desc(MarketSnapshotRecord.id))
    )
    closing_snaps = list((await session.execute(stmt_closing)).scalars().all())
    by_sel: dict[str, MarketSnapshotRecord] = {}
    for snap in closing_snaps:
        by_sel.setdefault(snap.selection_id, snap)

    if not by_sel:
        by_sel = await _get_latest_snapshots_for_match(session, match_id, mark_closing=True)
    if not by_sel:
        return 0

    bets_stmt = select(BetLedgerRecord).where(
        BetLedgerRecord.match_id == match_id,
        BetLedgerRecord.status != "cancelled",
    )
    bets = list((await session.execute(bets_stmt)).scalars().all())
    updated = 0
    for bet in bets:
        if bet.closing_odds is not None:
            continue
        snap = by_sel.get(bet.selection_id)
        if snap is None:
            continue
        bet.closing_odds = round(float(snap.decimal_odds), 4)
        bet.closing_devig_prob = round(float(snap.implied_prob_devig), 4)
        bet_devig = (
            bet.implied_prob_devig_at_bet
            if bet.implied_prob_devig_at_bet is not None
            else (1.0 / bet.executed_odds if bet.executed_odds > 1.0 else None)
        )
        bet.clv_pct = compute_clv_pct(bet_devig, bet.closing_devig_prob)
        updated += 1
    if updated:
        await session.flush()
    return updated


def _serialize_archived_prediction(rec: PredictionRecord) -> dict[str, Any]:
    try:
        warnings = json.loads(rec.warnings_json) if rec.warnings_json else []
        if not isinstance(warnings, list):
            warnings = []
    except Exception:
        warnings = []
    return {
        "signal_id": rec.signal_id,
        "match_id": rec.match_id,
        "market_id": rec.market_id,
        "selection_id": rec.selection_id,
        "round_label": rec.round_label,
        "market_name_vi": rec.market_name_vi,
        "market_category": rec.market_category,
        "market_type": rec.market_type,
        "selection_name_vi": rec.selection_name_vi,
        "line": rec.line,
        "decimal_odds": rec.decimal_odds,
        "implied_prob_raw": rec.implied_prob_raw,
        "implied_prob_devig": rec.implied_prob_devig,
        "overround_pct": rec.overround_pct,
        "stat_prob": rec.stat_prob,
        "jev_prob": rec.jev_prob,
        "llm_prob": rec.llm_prob,
        "win_prob": rec.win_prob,
        "edge_pct": rec.edge_pct,
        "ev_pct": rec.ev_pct,
        "confidence": rec.confidence,
        "data_reliability": rec.data_reliability,
        "data_reliability_label": rec.data_reliability_label,
        "kelly_stake_k": rec.kelly_stake_k,
        "tier": rec.tier,
        "reasoning_vi": rec.reasoning_vi,
        "warnings": warnings,
    }


async def archive_match_predictions(
    session: AsyncSession, match_rec: MatchRecord, *, force_stamp_closing: bool = False
) -> int:
    pred_rows = list(
        (await session.execute(select(PredictionRecord).where(PredictionRecord.match_id == match_rec.match_id)))
        .scalars()
        .all()
    )
    if pred_rows:
        match_rec.archived_predictions_json = json.dumps(
            [_serialize_archived_prediction(p) for p in pred_rows],
            ensure_ascii=False,
            default=str,
        )
        await session.execute(delete(PredictionRecord).where(PredictionRecord.match_id == match_rec.match_id))
    if pred_rows or force_stamp_closing:
        await _get_latest_snapshots_for_match(session, match_rec.match_id, mark_closing=True)
        await stamp_closing_lines_for_match(session, match_rec.match_id)
    return len(pred_rows)


async def prune_non_prematch_predictions(session: AsyncSession) -> int:
    """Archive and delete orphaned predictions whose match is no longer pre_match."""
    pred_match_ids = select(PredictionRecord.match_id).distinct()
    stmt = select(MatchRecord).where(
        MatchRecord.status != "pre_match",
        MatchRecord.match_id.in_(pred_match_ids),
    )
    orphaned = list((await session.execute(stmt)).scalars().all())
    if not orphaned:
        return 0
    for m in orphaned:
        await archive_match_predictions(session, m)
    await session.flush()
    return len(orphaned)


async def archive_stale_matches(session: AsyncSession, active_match_ids: set[str]) -> int:
    stmt = select(MatchRecord).where(MatchRecord.status == "pre_match")
    rows = list((await session.execute(stmt)).scalars().all())
    stale = [m for m in rows if m.match_id not in active_match_ids]

    now = datetime.now(timezone.utc)
    for m in stale:
        m.status = "started"
        m.updated_at = now
        await archive_match_predictions(session, m, force_stamp_closing=True)

    orphaned_cleaned = await prune_non_prematch_predictions(session)
    if stale or orphaned_cleaned:
        await session.flush()
    return len(stale)


async def prune_old_snapshots(session: AsyncSession, retention_days: int = 21) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, int(retention_days)))
    res = await session.execute(
        delete(MarketSnapshotRecord).where(
            MarketSnapshotRecord.captured_at < cutoff,
            MarketSnapshotRecord.is_opening.is_(False),
            MarketSnapshotRecord.is_closing.is_(False),
        )
    )
    return int(res.rowcount or 0)


async def replace_match_predictions(
    session: AsyncSession, match_id: str, predictions: list[dict[str, Any]]
) -> int:
    await session.execute(delete(PredictionRecord).where(PredictionRecord.match_id == match_id))
    rows: list[PredictionRecord] = []
    now = datetime.now(timezone.utc)
    for p in predictions:
        rel = float(p.get("data_reliability", 0.0))
        rel_label = str(p.get("data_reliability_label") or ("high" if rel >= 0.7 else ("medium" if rel >= 0.4 else "low")))
        rows.append(
            PredictionRecord(
                signal_id=str(p["signal_id"]),
                match_id=match_id,
                market_id=str(p.get("market_id", "")),
                selection_id=str(p.get("selection_id", "")),
                tournament_name=str(p.get("tournament", p.get("tournament_name", ""))),
                bo_format=str(p.get("bo_format", "BO3")),
                team_a=str(p.get("team_a", "")),
                team_b=str(p.get("team_b", "")),
                round_label=str(p.get("round_label", "Toàn trận")),
                market_name_vi=str(p.get("market_name_vi", p.get("market_name", ""))),
                market_category=str(p.get("market_category", "main")),
                market_type=str(p.get("market_type", "match_winner")),
                selection_name_vi=str(p.get("selection_name_vi", p.get("selection_name", ""))),
                line=p.get("line"),
                decimal_odds=float(p.get("decimal_odds", 1.0)),
                implied_prob_raw=float(p.get("implied_prob_raw", 0.5)),
                implied_prob_devig=float(p.get("implied_prob_devig", 0.5)),
                overround_pct=float(p.get("overround_pct", 0.0)),
                stat_prob=p.get("stat_prob"),
                jev_prob=p.get("jev_prob"),
                llm_prob=p.get("llm_prob"),
                win_prob=float(p.get("win_prob", 0.5)),
                edge_pct=float(p.get("edge_pct", 0.0)),
                ev_pct=float(p.get("ev_pct", 0.0)),
                confidence=float(p.get("confidence", 0.0)),
                data_reliability=rel,
                data_reliability_label=rel_label,
                kelly_stake_k=float(p.get("kelly_stake_k", 0.0)),
                min_stake_k=float(p.get("min_stake_k", 10.0)),
                max_stake_k=float(p.get("max_stake_k", 1000.0)),
                tier=str(p.get("tier", "SKIP")),
                reasoning_vi=str(p.get("reasoning_vi", "")),
                warnings_json=json.dumps(p.get("warnings", []), ensure_ascii=False),
                start_time=p.get("start_time"),
                odds_updated_at=p.get("odds_updated_at") or now,
                created_at=now,
            )
        )
    session.add_all(rows)
    return len(rows)


COMPLETED_MATCH_STATUSES: tuple[str, ...] = ("started", "live", "finished", "cancelled")


async def list_matches(session: AsyncSession, status: str | None = None) -> list[MatchRecord]:
    stmt = select(MatchRecord)
    if status == "completed":
        stmt = stmt.where(MatchRecord.status.in_(COMPLETED_MATCH_STATUSES)).order_by(
            desc(MatchRecord.start_time).nullslast(), desc(MatchRecord.updated_at)
        )
    elif status:
        stmt = stmt.where(MatchRecord.status == status).order_by(
            MatchRecord.start_time.asc().nullslast(), desc(MatchRecord.updated_at)
        )
    else:
        stmt = stmt.order_by(MatchRecord.start_time.asc().nullslast(), desc(MatchRecord.updated_at))
    return list((await session.execute(stmt)).scalars().all())


async def list_matches_filtered(
    session: AsyncSession,
    *,
    status: str | None = "pre_match",
    search: str | None = None,
    has_bets: bool = False,
    limit: int | None = None,
    offset: int = 0,
) -> tuple[list[MatchRecord], int]:
    stmt = select(MatchRecord)
    if status == "completed":
        stmt = stmt.where(MatchRecord.status.in_(COMPLETED_MATCH_STATUSES))
    elif status and status != "all":
        stmt = stmt.where(MatchRecord.status == status)

    search_q = (search or "").strip()
    if search_q:
        pattern = f"%{search_q}%"
        stmt = stmt.where(
            or_(
                MatchRecord.team_home.ilike(pattern),
                MatchRecord.team_away.ilike(pattern),
                MatchRecord.tournament_name.ilike(pattern),
            )
        )

    if has_bets:
        bet_match_ids = select(BetLedgerRecord.match_id).where(BetLedgerRecord.status != "cancelled").distinct()
        stmt = stmt.where(MatchRecord.match_id.in_(bet_match_ids))

    total = int((await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one() or 0)

    if status in ("completed", "finished", "started", "cancelled", "live"):
        stmt = stmt.order_by(desc(MatchRecord.start_time).nullslast(), desc(MatchRecord.updated_at))
    else:
        stmt = stmt.order_by(MatchRecord.start_time.asc().nullslast(), desc(MatchRecord.updated_at))

    if offset > 0:
        stmt = stmt.offset(offset)
    if limit is not None and limit > 0:
        stmt = stmt.limit(limit)

    rows = list((await session.execute(stmt)).scalars().all())
    return rows, total


async def list_bets_for_matches(
    session: AsyncSession, match_ids: list[str]
) -> list[BetLedgerRecord]:
    clean_ids = [str(mid) for mid in match_ids if mid]
    if not clean_ids:
        return []
    stmt = (
        select(BetLedgerRecord)
        .where(BetLedgerRecord.match_id.in_(clean_ids))
        .order_by(desc(BetLedgerRecord.placed_at))
    )
    return list((await session.execute(stmt)).scalars().all())


async def list_predictions(
    session: AsyncSession,
    *,
    min_win_prob: float = 0.0,
    min_ev_pct: float = -100.0,
    tiers: list[str] | None = None,
    market_category: str | None = None,
    match_id: str | None = None,
    include_skip: bool = False,
    limit: int = 200,
) -> list[PredictionRecord]:
    stmt = select(PredictionRecord)
    if match_id:
        stmt = stmt.where(PredictionRecord.match_id == match_id)
    if not include_skip:
        stmt = stmt.where(PredictionRecord.tier != "SKIP")
    if tiers:
        stmt = stmt.where(PredictionRecord.tier.in_(tiers))
    if market_category and market_category != "all":
        stmt = stmt.where(PredictionRecord.market_category == market_category)
    stmt = stmt.where(PredictionRecord.win_prob >= min_win_prob)
    stmt = stmt.where(PredictionRecord.ev_pct >= min_ev_pct)
    stmt = stmt.order_by(desc(PredictionRecord.win_prob), desc(PredictionRecord.ev_pct)).limit(limit)
    return list((await session.execute(stmt)).scalars().all())


async def list_odds_history(
    session: AsyncSession, match_id: str, selection_id: str | None = None, limit: int = 200
) -> list[MarketSnapshotRecord]:
    stmt = select(MarketSnapshotRecord).where(MarketSnapshotRecord.match_id == match_id)
    if selection_id:
        stmt = stmt.where(MarketSnapshotRecord.selection_id == selection_id)
    stmt = stmt.order_by(MarketSnapshotRecord.captured_at.asc(), MarketSnapshotRecord.id.asc()).limit(limit)
    return list((await session.execute(stmt)).scalars().all())


async def list_match_odds_movement_snapshots(
    session: AsyncSession, match_id: str, limit: int = 2000
) -> list[MarketSnapshotRecord]:
    """Fetch match-winner and total-kills snapshots across the full timeline up to closing."""
    stmt = (
        select(MarketSnapshotRecord)
        .where(
            MarketSnapshotRecord.match_id == match_id,
            or_(
                and_(
                    func.lower(MarketSnapshotRecord.round_label).in_(("", "toàn trận", "full", "match")),
                    func.lower(MarketSnapshotRecord.market_category) == "main",
                    or_(MarketSnapshotRecord.line == "", MarketSnapshotRecord.line.is_(None)),
                ),
                and_(
                    func.lower(MarketSnapshotRecord.round_label).in_(("", "r1", "map 1", "game 1", "ván 1", "toàn trận", "full", "match")),
                    or_(
                        MarketSnapshotRecord.market_name.like("%Giết địch tổng số%"),
                        MarketSnapshotRecord.market_name.like("%giết địch tổng số%"),
                        MarketSnapshotRecord.market_name.like("%Tổng số mạng%"),
                        MarketSnapshotRecord.market_name.like("%tổng số mạng%"),
                        MarketSnapshotRecord.market_name.ilike("%total kills%"),
                    ),
                ),
            ),
        )
        .order_by(desc(MarketSnapshotRecord.captured_at), desc(MarketSnapshotRecord.id))
        .limit(limit)
    )
    rows = list((await session.execute(stmt)).scalars().all())
    rows.reverse()
    return rows


async def list_bets(
    session: AsyncSession, mode: str | None = None, status: str | None = None, limit: int = 200
) -> list[BetLedgerRecord]:
    stmt = select(BetLedgerRecord)
    if mode and mode != "all":
        stmt = stmt.where(BetLedgerRecord.mode == mode)
    if status and status != "all":
        stmt = stmt.where(BetLedgerRecord.status == status)
    stmt = stmt.order_by(desc(BetLedgerRecord.placed_at)).limit(limit)
    return list((await session.execute(stmt)).scalars().all())


async def list_backtests(session: AsyncSession, limit: int = 20) -> list[BacktestRunRecord]:
    stmt = select(BacktestRunRecord).order_by(desc(BacktestRunRecord.created_at)).limit(limit)
    return list((await session.execute(stmt)).scalars().all())


async def list_pipeline_runs(session: AsyncSession, limit: int = 20) -> list[PipelineRunRecord]:
    stmt = select(PipelineRunRecord).order_by(desc(PipelineRunRecord.started_at)).limit(limit)
    return list((await session.execute(stmt)).scalars().all())


async def save_runtime_settings(session: AsyncSession, payload: dict[str, Any]) -> None:
    rec = await session.get(AppSettingRecord, "runtime_config")
    if rec is None:
        rec = AppSettingRecord(key="runtime_config")
        session.add(rec)
    rec.value_json = json.dumps(payload, ensure_ascii=False)
    rec.updated_at = datetime.now(timezone.utc)


async def load_runtime_settings(session: AsyncSession) -> dict[str, Any]:
    rec = await session.get(AppSettingRecord, "runtime_config")
    if rec is None:
        return {}
    try:
        return json.loads(rec.value_json)
    except Exception:
        return {}


async def save_proxy_test_results(session: AsyncSession, payload: dict[str, Any]) -> None:
    rec = await session.get(AppSettingRecord, "proxy_test_results")
    if rec is None:
        rec = AppSettingRecord(key="proxy_test_results")
        session.add(rec)
    rec.value_json = json.dumps(payload, ensure_ascii=False)
    rec.updated_at = datetime.now(timezone.utc)


async def load_proxy_test_results(session: AsyncSession) -> dict[str, Any]:
    rec = await session.get(AppSettingRecord, "proxy_test_results")
    if rec is None:
        return {}
    try:
        loaded = json.loads(rec.value_json)
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        return {}


async def insert_ai_usage_log(session: AsyncSession, data: dict[str, Any]) -> AiUsageLogRecord:
    rec = AiUsageLogRecord(
        provider=str(data.get("provider", "llm")),
        model=str(data.get("model", "")),
        call_type=str(data.get("call_type", "match_eval")),
        match_id=str(data["match_id"]) if data.get("match_id") else None,
        input_tokens=int(data.get("input_tokens") or 0),
        output_tokens=int(data.get("output_tokens") or 0),
        total_tokens=int(data.get("total_tokens") or 0),
        question_count=int(data.get("question_count") or 0),
        cost_usd=float(data.get("cost_usd") or 0.0),
        cost_source=str(data.get("cost_source", "estimated")),
        latency_ms=int(data.get("latency_ms") or 0),
    )
    session.add(rec)
    await session.flush()
    return rec


async def list_ai_usage_logs(session: AsyncSession, limit: int = 5000) -> list[AiUsageLogRecord]:
    stmt = select(AiUsageLogRecord).order_by(desc(AiUsageLogRecord.created_at), desc(AiUsageLogRecord.id)).limit(limit)
    return list((await session.execute(stmt)).scalars().all())


MAX_AUTO_BET_DECISIONS = 3000


async def insert_auto_bet_decision(
    session: AsyncSession,
    data: dict[str, Any],
    *,
    max_rows: int = MAX_AUTO_BET_DECISIONS,
) -> AutoBetDecisionRecord:
    ts = _as_utc(data.get("timestamp")) or datetime.now(timezone.utc)
    match_id = str(data.get("match_id", ""))
    market_id = str(data.get("market_id", ""))
    selection_id = str(data.get("selection_id", ""))
    match_name = str(data.get("match_name", ""))
    selection_label = str(data.get("selection_label", ""))
    tier = str(data.get("tier", ""))
    odds = round(float(data.get("odds") or 1.0), 3)
    stake_k = round(float(data.get("stake_k") or 0.0), 1)
    raw_wp = data.get("win_prob")
    win_prob = round(float(raw_wp), 4) if raw_wp is not None else None
    raw_ev = data.get("ev_pct")
    ev_pct = round(float(raw_ev), 2) if raw_ev is not None else None
    mode = str(data.get("mode", "dry_run"))
    outcome = str(data.get("outcome", "skipped"))
    reason_code = str(data.get("reason_code", ""))
    reason_vi = str(data.get("reason_vi", ""))
    correlation_group = str(data.get("correlation_group", ""))

    if outcome in {"skipped", "blocked"} and match_id and (selection_id or selection_label):
        sel_conds = []
        if selection_id:
            sel_conds.append(AutoBetDecisionRecord.selection_id == selection_id)
        if selection_label:
            sel_conds.append(AutoBetDecisionRecord.selection_label == selection_label)
        existing_stmt = (
            select(AutoBetDecisionRecord)
            .where(
                AutoBetDecisionRecord.match_id == match_id,
                AutoBetDecisionRecord.mode == mode,
                AutoBetDecisionRecord.outcome == outcome,
                or_(*sel_conds) if len(sel_conds) > 1 else sel_conds[0],
            )
            .order_by(desc(AutoBetDecisionRecord.timestamp), desc(AutoBetDecisionRecord.id))
        )
        existing = list((await session.execute(existing_stmt)).scalars().all())
        if existing:
            keep = existing[0]
            prev_code = (keep.reason_code or "").strip().lower()
            incoming_code = (reason_code or "").strip().lower()
            preserve_substantive = (
                outcome == "skipped"
                and incoming_code == "time_window"
                and prev_code not in {"", "time_window", "other"}
            )
            if preserve_substantive:
                if not keep.market_id and market_id:
                    keep.market_id = market_id
                if not keep.selection_id and selection_id:
                    keep.selection_id = selection_id
            else:
                keep.timestamp = ts
                if market_id:
                    keep.market_id = market_id
                if selection_id:
                    keep.selection_id = selection_id
                keep.match_name = match_name
                if selection_label:
                    keep.selection_label = selection_label
                keep.tier = tier
                keep.odds = odds
                keep.stake_k = stake_k
                if win_prob is not None:
                    keep.win_prob = win_prob
                if ev_pct is not None:
                    keep.ev_pct = ev_pct
                if reason_code:
                    keep.reason_code = reason_code
                keep.reason_vi = reason_vi
                keep.correlation_group = correlation_group
            if len(existing) > 1:
                dup_ids = [r.id for r in existing[1:]]
                await session.execute(
                    delete(AutoBetDecisionRecord).where(AutoBetDecisionRecord.id.in_(dup_ids))
                )
            await session.flush()
            return keep

    rec = AutoBetDecisionRecord(
        timestamp=ts,
        match_id=match_id,
        market_id=market_id,
        selection_id=selection_id,
        match_name=match_name,
        selection_label=selection_label,
        tier=tier,
        odds=odds,
        stake_k=stake_k,
        win_prob=win_prob,
        ev_pct=ev_pct,
        mode=mode,
        outcome=outcome,
        reason_code=reason_code,
        reason_vi=reason_vi,
        correlation_group=correlation_group,
    )
    session.add(rec)
    await session.flush()

    if max_rows > 0:
        keep_ids = (
            select(AutoBetDecisionRecord.id)
            .order_by(desc(AutoBetDecisionRecord.timestamp), desc(AutoBetDecisionRecord.id))
            .limit(max_rows)
        )
        await session.execute(
            delete(AutoBetDecisionRecord).where(AutoBetDecisionRecord.id.notin_(keep_ids))
        )

    return rec


async def list_auto_bet_decisions_for_analysis(
    session: AsyncSession,
    *,
    days: int | None = None,
    mode: str | None = None,
    max_rows: int = MAX_AUTO_BET_DECISIONS,
) -> list[AutoBetDecisionRecord]:
    stmt = select(AutoBetDecisionRecord)
    if days is not None and days > 0:
        cutoff = datetime.now(timezone.utc) - timedelta(days=int(days))
        stmt = stmt.where(AutoBetDecisionRecord.timestamp >= cutoff)
    if mode in {"dry_run", "live"}:
        stmt = stmt.where(AutoBetDecisionRecord.mode == mode)
    stmt = stmt.order_by(desc(AutoBetDecisionRecord.timestamp), desc(AutoBetDecisionRecord.id))
    if max_rows > 0:
        stmt = stmt.limit(max_rows)
    return list((await session.execute(stmt)).scalars().all())


async def list_auto_bet_decisions(session: AsyncSession, limit: int = 200) -> list[AutoBetDecisionRecord]:
    stmt = (
        select(AutoBetDecisionRecord)
        .order_by(desc(AutoBetDecisionRecord.timestamp), desc(AutoBetDecisionRecord.id))
        .limit(limit)
    )
    return list((await session.execute(stmt)).scalars().all())


async def count_auto_bet_decisions(
    session: AsyncSession, *, max_rows: int = MAX_AUTO_BET_DECISIONS
) -> int:
    val = (await session.execute(select(func.count(AutoBetDecisionRecord.id)))).scalar_one_or_none()
    total = int(val or 0)
    return min(total, max_rows) if max_rows > 0 else total


async def list_auto_bet_decisions_page(
    session: AsyncSession,
    *,
    page: int = 1,
    page_size: int = 25,
    outcome: str | None = None,
    max_rows: int = MAX_AUTO_BET_DECISIONS,
) -> dict[str, Any]:
    recent_subq = (
        select(AutoBetDecisionRecord.id, AutoBetDecisionRecord.outcome)
        .order_by(desc(AutoBetDecisionRecord.timestamp), desc(AutoBetDecisionRecord.id))
        .limit(max(1, int(max_rows)))
        .subquery()
    )
    count_rows = (
        await session.execute(
            select(recent_subq.c.outcome, func.count(recent_subq.c.id)).group_by(recent_subq.c.outcome)
        )
    ).all()
    outcome_counts = {"placed": 0, "skipped": 0, "blocked": 0}
    total_all = 0
    for key, cnt in count_rows:
        n = int(cnt or 0)
        total_all += n
        if key in outcome_counts:
            outcome_counts[str(key)] = n
    counts = {
        "all": total_all,
        "placed": outcome_counts["placed"],
        "skipped": outcome_counts["skipped"],
        "blocked": outcome_counts["blocked"],
    }

    filtered_outcome = outcome if outcome in {"placed", "skipped", "blocked"} else None
    total = counts[filtered_outcome] if filtered_outcome else counts["all"]
    safe_page_size = max(1, min(100, int(page_size)))
    total_pages = max(1, math.ceil(total / safe_page_size))
    safe_page = max(1, min(int(page), total_pages))

    stmt = select(AutoBetDecisionRecord).where(
        AutoBetDecisionRecord.id.in_(select(recent_subq.c.id))
    )
    if filtered_outcome:
        stmt = stmt.where(AutoBetDecisionRecord.outcome == filtered_outcome)
    stmt = (
        stmt.order_by(desc(AutoBetDecisionRecord.timestamp), desc(AutoBetDecisionRecord.id))
        .offset((safe_page - 1) * safe_page_size)
        .limit(safe_page_size)
    )
    rows = list((await session.execute(stmt)).scalars().all())
    return {
        "rows": rows,
        "page": safe_page,
        "page_size": safe_page_size,
        "total": total,
        "total_pages": total_pages,
        "counts": counts,
    }


async def count_seen_new_matches(session: AsyncSession) -> int:
    val = (await session.execute(select(func.count(NewMatchWatcherRecord.match_id)))).scalar_one_or_none()
    return int(val or 0)


async def get_seen_new_match_ids(
    session: AsyncSession,
    match_ids: list[str] | None = None,
) -> set[str]:
    stmt = select(NewMatchWatcherRecord.match_id)
    if match_ids is not None:
        clean_ids = [str(mid) for mid in match_ids if mid]
        if not clean_ids:
            return set()
        stmt = stmt.where(NewMatchWatcherRecord.match_id.in_(clean_ids))
    rows = (await session.execute(stmt)).scalars().all()
    return {str(mid) for mid in rows if mid}


async def record_seen_new_matches(
    session: AsyncSession,
    items: list[dict[str, Any]],
    *,
    notified_at: datetime | None = None,
) -> int:
    clean_items = [it for it in items if str(it.get("match_id") or "").strip()]
    if not clean_items:
        return 0
    ids = [str(it["match_id"]).strip() for it in clean_items]
    existing = await get_seen_new_match_ids(session, ids)
    now = datetime.now(timezone.utc)
    inserted = 0
    seen_batch: set[str] = set()
    for it in clean_items:
        mid = str(it["match_id"]).strip()
        if mid in existing or mid in seen_batch:
            continue
        seen_batch.add(mid)
        session.add(
            NewMatchWatcherRecord(
                match_id=mid,
                tournament_name=str(it.get("tournament_name") or ""),
                team_home=str(it.get("team_home") or ""),
                team_away=str(it.get("team_away") or ""),
                bo_format=str(it.get("bo_format") or "BO3"),
                start_time=_as_utc(it.get("start_time")),
                first_seen_at=now,
                notified_at=notified_at,
            )
        )
        inserted += 1
    if inserted:
        await session.flush()
    return inserted


async def prune_seen_new_matches(session: AsyncSession, retention_days: int = 30) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, int(retention_days)))
    res = await session.execute(
        delete(NewMatchWatcherRecord).where(NewMatchWatcherRecord.first_seen_at < cutoff)
    )
    return int(res.rowcount or 0)
