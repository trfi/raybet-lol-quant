"""Read-only daily review diagnostics aggregation service for operational health checks."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import case, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.services.diagnostics_meta import (
    aggregate_actionable_unmodeled_markets,
    aggregate_active_meta_radar,
    aggregate_quant_family_clv,
    aggregate_raybet_schema_discovery,
    aggregate_settlement_health,
)
from backend.db.models import (
    AutoBetDecisionRecord,
    BetLedgerRecord,
    MarketSnapshotRecord,
    PipelineRunRecord,
    PredictionRecord,
)
from backend.db.repository import _as_utc
from backend.proxy_pool import mask_proxy_entry
from backend.scheduler.events import iso_now

_URL_TOKEN_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://[^\s\"'<>),;]+")
_INLINE_CRED_RE = re.compile(r"(://[^:/@\s]*:)([^\s@]+)(@)")
_BARE_PROXY_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3}:\d{1,5}:[^:\s]+:)([^\s,;\"'<>]+)")
_BOT_TOKEN_RE = re.compile(r"(/bot)([^/\s\"'<>]+)(/|$)", re.IGNORECASE)
_BEARER_RE = re.compile(r"(Bearer\s+)([^\s,;\"'<>]+)", re.IGNORECASE)
_QUERY_SECRET_RE = re.compile(
    r"([?&](?:api_key|apikey|token|access_token|secret|password|key)=)([^&\s\"'<>]+)",
    re.IGNORECASE,
)


def scrub_sensitive_text(raw: str | None, max_len: int = 500) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    text = _URL_TOKEN_RE.sub(lambda m: mask_proxy_entry(m.group(0)), text)
    text = _INLINE_CRED_RE.sub(r"\1****\3", text)
    text = _BARE_PROXY_RE.sub(r"\1****", text)
    text = _BOT_TOKEN_RE.sub(r"\1****\3", text)
    text = _BEARER_RE.sub(r"\1****", text)
    text = _QUERY_SECRET_RE.sub(r"\1****", text)
    return text[:max_len]


def _iso_utc(dt: datetime | None) -> str | None:
    aware = _as_utc(dt)
    if aware is None:
        return None
    return aware.isoformat().replace("+00:00", "Z")


async def _aggregate_pipeline_runs_24h(
    session: AsyncSession, cutoff_24h: datetime
) -> dict[str, Any]:
    stmt = (
        select(PipelineRunRecord)
        .where(PipelineRunRecord.started_at >= cutoff_24h)
        .order_by(desc(PipelineRunRecord.started_at))
    )
    runs = list((await session.execute(stmt)).scalars().all())

    completed = 0
    failed = 0
    running = 0
    durations: list[float] = []
    recent_errors: list[dict[str, Any]] = []

    for r in runs:
        status = (r.status or "").strip().lower()
        if status == "completed":
            completed += 1
        elif status == "failed":
            failed += 1
        elif status == "running":
            running += 1

        if r.finished_at is not None and r.started_at is not None:
            start_utc = _as_utc(r.started_at)
            fin_utc = _as_utc(r.finished_at)
            if start_utc is not None and fin_utc is not None:
                durations.append(max(0.0, (fin_utc - start_utc).total_seconds()))

        err_raw = (r.error_message or "").strip()
        if (status == "failed" or status == "error" or err_raw) and len(recent_errors) < 10:
            recent_errors.append(
                {
                    "run_id": r.run_id,
                    "started_at": _iso_utc(r.started_at),
                    "error_message": scrub_sensitive_text(err_raw),
                }
            )

    avg_duration_sec = round(sum(durations) / len(durations), 2) if durations else None
    return {
        "total": len(runs),
        "completed": completed,
        "failed": failed,
        "running": running,
        "avg_duration_sec": avg_duration_sec,
        "recent_errors": recent_errors,
    }


async def _aggregate_autobet_decisions_24h(
    session: AsyncSession, cutoff_24h: datetime
) -> dict[str, Any]:
    outcome_stmt = (
        select(
            AutoBetDecisionRecord.outcome,
            func.count(AutoBetDecisionRecord.id).label("cnt"),
        )
        .where(AutoBetDecisionRecord.timestamp >= cutoff_24h)
        .group_by(AutoBetDecisionRecord.outcome)
    )
    by_outcome: dict[str, int] = {"placed": 0, "skipped": 0, "blocked": 0}
    total = 0
    for outcome, cnt in (await session.execute(outcome_stmt)).all():
        key = str(outcome or "unknown").strip().lower()
        c = int(cnt or 0)
        by_outcome[key] = by_outcome.get(key, 0) + c
        total += c

    reasons_stmt = (
        select(
            AutoBetDecisionRecord.reason_vi,
            AutoBetDecisionRecord.outcome,
            func.count(AutoBetDecisionRecord.id).label("cnt"),
        )
        .where(
            AutoBetDecisionRecord.timestamp >= cutoff_24h,
            AutoBetDecisionRecord.outcome.in_(("skipped", "blocked")),
        )
        .group_by(AutoBetDecisionRecord.reason_vi, AutoBetDecisionRecord.outcome)
        .order_by(
            desc(func.count(AutoBetDecisionRecord.id)),
            AutoBetDecisionRecord.outcome.asc(),
            AutoBetDecisionRecord.reason_vi.asc(),
        )
        .limit(15)
    )
    top_reasons = [
        {
            "reason_vi": scrub_sensitive_text(str(reason_vi or "")),
            "count": int(cnt or 0),
            "outcome": str(outcome or ""),
        }
        for reason_vi, outcome, cnt in (await session.execute(reasons_stmt)).all()
    ]
    return {
        "total": total,
        "by_outcome": by_outcome,
        "top_skip_block_reasons": top_reasons,
    }


async def _aggregate_market_snapshots_stats(
    session: AsyncSession, cutoff_24h: datetime
) -> dict[str, int]:
    stmt = select(
        func.count(MarketSnapshotRecord.id).label("total_rows"),
        func.count(case((MarketSnapshotRecord.captured_at >= cutoff_24h, 1))).label("rows_24h"),
        func.count(case((MarketSnapshotRecord.is_opening.is_(True), 1))).label("opening_count"),
        func.count(case((MarketSnapshotRecord.is_closing.is_(True), 1))).label("closing_count"),
    )
    row = (await session.execute(stmt)).one()
    return {
        "total_rows": int(row.total_rows or 0),
        "rows_24h": int(row.rows_24h or 0),
        "opening_count": int(row.opening_count or 0),
        "closing_count": int(row.closing_count or 0),
    }


async def _aggregate_unmodelable_markets_sample(
    session: AsyncSession,
) -> list[dict[str, Any]]:
    stmt = (
        select(
            PredictionRecord.market_type,
            PredictionRecord.market_name_vi,
            func.count(PredictionRecord.signal_id).label("cnt"),
        )
        .where(PredictionRecord.stat_prob.is_(None))
        .group_by(PredictionRecord.market_type, PredictionRecord.market_name_vi)
        .order_by(
            desc(func.count(PredictionRecord.signal_id)),
            PredictionRecord.market_type.asc(),
            PredictionRecord.market_name_vi.asc(),
        )
        .limit(20)
    )
    return [
        {
            "market_type": str(market_type or ""),
            "market_name_vi": str(market_name_vi or ""),
            "count": int(cnt or 0),
        }
        for market_type, market_name_vi, cnt in (await session.execute(stmt)).all()
    ]


async def _aggregate_bets_totals(
    session: AsyncSession, cutoff_bets: datetime
) -> dict[str, dict[str, int]]:
    stmt = (
        select(
            BetLedgerRecord.mode,
            BetLedgerRecord.status,
            func.count(BetLedgerRecord.bet_id).label("cnt"),
        )
        .where(
            BetLedgerRecord.placed_at >= cutoff_bets,
            BetLedgerRecord.status != "cancelled",
        )
        .group_by(BetLedgerRecord.mode, BetLedgerRecord.status)
    )
    by_mode: dict[str, dict[str, int]] = {
        "live": {"total": 0, "settled": 0, "pending": 0, "won": 0, "lost": 0, "void": 0},
        "dry_run": {"total": 0, "settled": 0, "pending": 0, "won": 0, "lost": 0, "void": 0},
    }
    all_totals: dict[str, int] = {"total": 0, "settled": 0, "pending": 0}

    for mode, status, cnt in (await session.execute(stmt)).all():
        mode_key = str(mode or "dry_run").strip().lower()
        status_key = str(status or "").strip().lower()
        c = int(cnt or 0)

        all_totals["total"] += c
        if status_key in {"won", "lost", "void"}:
            all_totals["settled"] += c
        elif status_key == "pending":
            all_totals["pending"] += c

        bucket = by_mode.get(mode_key)
        if bucket is not None:
            bucket["total"] += c
            if status_key in {"won", "lost", "void"}:
                bucket[status_key] += c
                bucket["settled"] += c
            elif status_key == "pending":
                bucket["pending"] += c

    return {
        "live": by_mode["live"],
        "dry_run": by_mode["dry_run"],
        "all": all_totals,
    }


async def get_daily_review_diagnostics(
    session: AsyncSession, days: int = 30
) -> dict[str, Any]:
    window_days = max(1, min(90, int(days)))
    now = datetime.now(timezone.utc)
    cutoff_24h = now - timedelta(hours=24)
    cutoff_bets = now - timedelta(days=window_days)

    return {
        "generated_at": iso_now(),
        "window_days": window_days,
        "pipeline_runs_24h": await _aggregate_pipeline_runs_24h(session, cutoff_24h),
        "autobet_decisions_24h": await _aggregate_autobet_decisions_24h(session, cutoff_24h),
        "market_snapshots_stats": await _aggregate_market_snapshots_stats(session, cutoff_24h),
        "unmodelable_markets_sample": await _aggregate_unmodelable_markets_sample(session),
        "bets_totals": await _aggregate_bets_totals(session, cutoff_bets),
        "actionable_unmodeled_markets": await aggregate_actionable_unmodeled_markets(session),
        "active_meta_radar": await aggregate_active_meta_radar(session),
        "settlement_health": await aggregate_settlement_health(session, now),
        "quant_family_clv": await aggregate_quant_family_clv(session, cutoff_bets),
        "raybet_schema_discovery": await aggregate_raybet_schema_discovery(session, scrub_sensitive_text),
    }
