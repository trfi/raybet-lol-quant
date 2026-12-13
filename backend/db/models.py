"""SQLAlchemy ORM models for matches, odds history, stats cache, predictions, and bets."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, Index, Integer, String, Text, TypeDecorator
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator[datetime]):
    """Convert aware datetimes to UTC before SQLite storage and read them back as UTC-aware."""

    impl = DateTime(timezone=False)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is not None:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


class Base(DeclarativeBase):
    pass


class MatchRecord(Base):
    __tablename__ = "matches"

    match_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tournament_id: Mapped[str] = mapped_column(String(64), default="")
    tournament_name: Mapped[str] = mapped_column(String(256), default="")
    bo_type: Mapped[int] = mapped_column(Integer, default=3)
    status: Mapped[str] = mapped_column(String(32), default="pre_match")
    start_time: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    team_home: Mapped[str] = mapped_column(String(128), default="")
    team_away: Mapped[str] = mapped_column(String(128), default="")
    team_home_logo: Mapped[str] = mapped_column(String(512), default="")
    team_away_logo: Mapped[str] = mapped_column(String(512), default="")
    market_count: Mapped[int] = mapped_column(Integer, default=0)
    raw_markets_json: Mapped[str] = mapped_column(Text, default="[]")
    historical_context_json: Mapped[str] = mapped_column(Text, default="{}")
    data_reliability: Mapped[float] = mapped_column(Float, default=0.0)
    is_showmatch_or_thin: Mapped[bool] = mapped_column(Boolean, default=False)
    home_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    away_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    round_scores_json: Mapped[str] = mapped_column(Text, default="{}")
    archived_predictions_json: Mapped[str] = mapped_column(Text, default="[]")
    settlement_results_json: Mapped[str] = mapped_column(Text, default="{}")
    result_synced_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class MarketSnapshotRecord(Base):
    __tablename__ = "market_snapshots"
    __table_args__ = (
        Index("ix_snapshots_match_sel_time", "match_id", "selection_id", "captured_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    match_id: Mapped[str] = mapped_column(String(64), index=True)
    market_id: Mapped[str] = mapped_column(String(64), default="")
    selection_id: Mapped[str] = mapped_column(String(64), index=True)
    round_label: Mapped[str] = mapped_column(String(32), default="Toàn trận")
    market_name: Mapped[str] = mapped_column(String(256), default="")
    market_category: Mapped[str] = mapped_column(String(32), default="main")
    selection_name: Mapped[str] = mapped_column(String(256), default="")
    line: Mapped[str] = mapped_column(String(32), default="")
    decimal_odds: Mapped[float] = mapped_column(Float, default=1.0)
    implied_prob_devig: Mapped[float] = mapped_column(Float, default=0.5)
    overround: Mapped[float] = mapped_column(Float, default=0.0)
    is_opening: Mapped[bool] = mapped_column(Boolean, default=False)
    is_closing: Mapped[bool] = mapped_column(Boolean, default=False)
    captured_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class TeamStatsCacheRecord(Base):
    __tablename__ = "team_stats_cache"

    cache_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    team_name: Mapped[str] = mapped_column(String(128), index=True)
    canonical_name: Mapped[str] = mapped_column(String(128), default="")
    league: Mapped[str] = mapped_column(String(128), default="")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    sample_size: Mapped[int] = mapped_column(Integer, default=0)
    reliability: Mapped[float] = mapped_column(Float, default=0.0)
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class PredictionRecord(Base):
    __tablename__ = "predictions"
    __table_args__ = (
        Index("ix_predictions_tier_winprob", "tier", "win_prob"),
    )

    signal_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    match_id: Mapped[str] = mapped_column(String(64), index=True)
    market_id: Mapped[str] = mapped_column(String(64), default="")
    selection_id: Mapped[str] = mapped_column(String(64), index=True)
    tournament_name: Mapped[str] = mapped_column(String(256), default="")
    bo_format: Mapped[str] = mapped_column(String(16), default="BO3")
    team_a: Mapped[str] = mapped_column(String(128), default="")
    team_b: Mapped[str] = mapped_column(String(128), default="")
    round_label: Mapped[str] = mapped_column(String(32), default="Toàn trận")
    market_name_vi: Mapped[str] = mapped_column(String(256), default="")
    market_category: Mapped[str] = mapped_column(String(32), default="main")
    market_type: Mapped[str] = mapped_column(String(64), default="match_winner")
    selection_name_vi: Mapped[str] = mapped_column(String(256), default="")
    line: Mapped[float | None] = mapped_column(Float, nullable=True)
    decimal_odds: Mapped[float] = mapped_column(Float, default=1.0)
    implied_prob_raw: Mapped[float] = mapped_column(Float, default=0.5)
    implied_prob_devig: Mapped[float] = mapped_column(Float, default=0.5)
    overround_pct: Mapped[float] = mapped_column(Float, default=0.0)
    stat_prob: Mapped[float | None] = mapped_column(Float, nullable=True)
    jev_prob: Mapped[float | None] = mapped_column(Float, nullable=True)
    llm_prob: Mapped[float | None] = mapped_column(Float, nullable=True)
    win_prob: Mapped[float] = mapped_column(Float, default=0.5)
    edge_pct: Mapped[float] = mapped_column(Float, default=0.0)
    ev_pct: Mapped[float] = mapped_column(Float, default=0.0)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    data_reliability: Mapped[float] = mapped_column(Float, default=0.0)
    data_reliability_label: Mapped[str] = mapped_column(String(16), default="low")
    kelly_stake_k: Mapped[float] = mapped_column(Float, default=0.0)
    min_stake_k: Mapped[float] = mapped_column(Float, default=10.0)
    max_stake_k: Mapped[float] = mapped_column(Float, default=1000.0)
    tier: Mapped[str] = mapped_column(String(16), default="SKIP")
    reasoning_vi: Mapped[str] = mapped_column(Text, default="")
    warnings_json: Mapped[str] = mapped_column(Text, default="[]")
    start_time: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    odds_updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class BetLedgerRecord(Base):
    __tablename__ = "bet_ledger"

    bet_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    signal_id: Mapped[str] = mapped_column(String(128), default="", index=True)
    match_id: Mapped[str] = mapped_column(String(64), index=True)
    market_id: Mapped[str] = mapped_column(String(64), default="")
    selection_id: Mapped[str] = mapped_column(String(64), default="")
    match_label: Mapped[str] = mapped_column(String(256), default="")
    tournament: Mapped[str] = mapped_column(String(256), default="")
    round_label: Mapped[str] = mapped_column(String(32), default="Toàn trận")
    market_name_vi: Mapped[str] = mapped_column(String(256), default="")
    selection_name_vi: Mapped[str] = mapped_column(String(256), default="")
    market_type: Mapped[str] = mapped_column(String(64), default="")
    market_category: Mapped[str] = mapped_column(String(32), default="main")
    source: Mapped[str] = mapped_column(String(16), default="manual")
    mode: Mapped[str] = mapped_column(String(16), default="dry_run", index=True)
    stake_k: Mapped[float] = mapped_column(Float, default=0.0)
    expected_odds: Mapped[float] = mapped_column(Float, default=1.0)
    executed_odds: Mapped[float] = mapped_column(Float, default=1.0)
    potential_payout_k: Mapped[float] = mapped_column(Float, default=0.0)
    win_prob_at_bet: Mapped[float] = mapped_column(Float, default=0.0)
    ev_pct_at_bet: Mapped[float] = mapped_column(Float, default=0.0)
    implied_prob_devig_at_bet: Mapped[float | None] = mapped_column(Float, nullable=True)
    overround_pct_at_bet: Mapped[float | None] = mapped_column(Float, nullable=True)
    closing_odds: Mapped[float | None] = mapped_column(Float, nullable=True)
    closing_devig_prob: Mapped[float | None] = mapped_column(Float, nullable=True)
    clv_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    tier: Mapped[str] = mapped_column(String(16), default="B")
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    profit_k: Mapped[float] = mapped_column(Float, default=0.0)
    raybet_order_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    raw_response_json: Mapped[str] = mapped_column(Text, default="{}")
    placed_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    settled_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class BacktestRunRecord(Base):
    __tablename__ = "backtest_runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    sample_matches: Mapped[int] = mapped_column(Integer, default=0)
    sample_bets: Mapped[int] = mapped_column(Integer, default=0)
    brier_score: Mapped[float] = mapped_column(Float, default=0.0)
    log_loss: Mapped[float] = mapped_column(Float, default=0.0)
    overall_hit_rate: Mapped[float] = mapped_column(Float, default=0.0)
    overall_roi_pct: Mapped[float] = mapped_column(Float, default=0.0)
    max_drawdown_pct: Mapped[float] = mapped_column(Float, default=0.0)
    metrics_json: Mapped[str] = mapped_column(Text, default="{}")


class PipelineRunRecord(Base):
    __tablename__ = "pipeline_runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    trigger: Mapped[str] = mapped_column(String(32), default="scheduled")
    status: Mapped[str] = mapped_column(String(32), default="running")
    matches_scraped: Mapped[int] = mapped_column(Integer, default=0)
    markets_analyzed: Mapped[int] = mapped_column(Integer, default=0)
    signals_generated: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class AppSettingRecord(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value_json: Mapped[str] = mapped_column(Text, default="{}")
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class AiUsageLogRecord(Base):
    __tablename__ = "ai_usage_logs"
    __table_args__ = (
        Index("ix_ai_usage_created_provider", "created_at", "provider"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(32), index=True)
    model: Mapped[str] = mapped_column(String(128), default="")
    call_type: Mapped[str] = mapped_column(String(32), default="match_eval")
    match_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0)
    question_count: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    cost_source: Mapped[str] = mapped_column(String(32), default="estimated")
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)


class AutoBetDecisionRecord(Base):
    __tablename__ = "auto_bet_decisions"
    __table_args__ = (
        Index("ix_autobet_decisions_timestamp", "timestamp"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    match_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    market_id: Mapped[str] = mapped_column(String(64), default="")
    selection_id: Mapped[str] = mapped_column(String(64), default="")
    match_name: Mapped[str] = mapped_column(String(256), default="")
    selection_label: Mapped[str] = mapped_column(String(256), default="")
    tier: Mapped[str] = mapped_column(String(16), default="")
    odds: Mapped[float] = mapped_column(Float, default=1.0)
    stake_k: Mapped[float] = mapped_column(Float, default=0.0)
    win_prob: Mapped[float | None] = mapped_column(Float, nullable=True)
    ev_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    mode: Mapped[str] = mapped_column(String(16), default="dry_run")
    outcome: Mapped[str] = mapped_column(String(32), default="skipped")
    reason_code: Mapped[str] = mapped_column(String(32), default="")
    reason_vi: Mapped[str] = mapped_column(Text, default="")
    correlation_group: Mapped[str] = mapped_column(String(64), default="")


class NewMatchWatcherRecord(Base):
    __tablename__ = "new_match_watcher_seen"
    __table_args__ = (
        Index("ix_new_match_watcher_first_seen", "first_seen_at"),
    )

    match_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tournament_name: Mapped[str] = mapped_column(String(256), default="")
    team_home: Mapped[str] = mapped_column(String(128), default="")
    team_away: Mapped[str] = mapped_column(String(128), default="")
    bo_format: Mapped[str] = mapped_column(String(16), default="BO3")
    start_time: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    notified_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
