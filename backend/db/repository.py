"""Database repository helpers aligned with docs/api_contract.md."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.models import (
    AiUsageLogRecord,
    AppSettingRecord,
    BacktestRunRecord,
    BetLedgerRecord,
    MarketSnapshotRecord,
    MatchRecord,
    PipelineRunRecord,
    PredictionRecord,
)


async def upsert_match(session: AsyncSession, data: dict[str, Any]) -> MatchRecord:
    rec = await session.get(MatchRecord, data["match_id"])
    if rec is None:
        rec = MatchRecord(match_id=data["match_id"])
        session.add(rec)
    for k in (
        "tournament_id", "tournament_name", "bo_type", "status", "start_time",
        "team_home", "team_away", "team_home_logo", "team_away_logo",
        "market_count", "data_reliability", "is_showmatch_or_thin",
    ):
        if k in data:
            setattr(rec, k, data[k])
    if "raw_markets" in data:
        rec.raw_markets_json = json.dumps(data["raw_markets"], ensure_ascii=False, default=str)
    if "historical_context" in data:
        rec.historical_context_json = json.dumps(data["historical_context"], ensure_ascii=False, default=str)
    rec.updated_at = datetime.now(timezone.utc)
    return rec


async def add_market_snapshots(session: AsyncSession, snapshots: list[dict[str, Any]]) -> int:
    rows = [MarketSnapshotRecord(**snap) for snap in snapshots]
    session.add_all(rows)
    return len(rows)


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


async def list_matches(session: AsyncSession, status: str | None = None) -> list[MatchRecord]:
    stmt = select(MatchRecord).order_by(MatchRecord.start_time.asc().nullslast(), desc(MatchRecord.updated_at))
    if status:
        stmt = stmt.where(MatchRecord.status == status)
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
    stmt = stmt.order_by(MarketSnapshotRecord.captured_at.asc()).limit(limit)
    return list((await session.execute(stmt)).scalars().all())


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
