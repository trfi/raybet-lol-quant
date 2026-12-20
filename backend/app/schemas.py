"""Pydantic request schemas for FastAPI endpoints."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from backend.config import parse_iso_utc


class PipelineRunRequest(BaseModel):
    force_refresh_stats: bool = False
    include_props: bool = True


class ConfigPatchRequest(BaseModel):
    proxy_url: str | None = None
    proxy_urls: list[str] | None = None
    proxy_enabled: bool | None = None
    scan_interval_minutes: int | None = Field(default=None, ge=1, le=120)
    scheduler_enabled: bool | None = None
    scheduler_resume_at: str | None = None
    scheduler_auto_resume_before_match_enabled: bool | None = None
    scheduler_auto_resume_before_match_hours: float | None = Field(default=None, ge=0.25, le=48.0)
    scheduler_auto_pause_no_match_enabled: bool | None = None
    scheduler_auto_pause_no_match_hours: float | None = Field(default=None, ge=0.5, le=168.0)
    bankroll_k: float | None = Field(default=None, gt=0)
    kelly_fraction: float | None = Field(default=None, ge=0.05, le=1.0)
    max_single_stake_k: float | None = Field(default=None, gt=0)
    min_win_prob: float | None = Field(default=None, ge=0.0, le=0.95)
    min_ev_pct: float | None = Field(default=None, ge=-50.0, le=100.0)
    max_odds_drift_pct: float | None = Field(default=None, ge=0.0, le=50.0)
    allow_live_execution: bool | None = None
    llm_model: str | None = None
    llm_fallback_enabled: bool | None = None
    llm_fallback_model: str | None = None
    auto_bet_enabled: bool | None = None
    auto_bet_mode: Literal["dry_run", "live"] | None = None
    daily_max_stake_k: float | None = Field(default=None, ge=0.0)
    daily_stop_loss_k: float | None = Field(default=None, ge=0.0)
    auto_bet_allowed_tiers: list[Literal["S", "A", "B"]] | None = None
    auto_bet_skip_low_reliability: bool | None = None
    auto_bet_min_reliability: float | None = Field(default=None, ge=0.0, le=1.0)
    auto_bet_min_win_prob: float | None = Field(default=None, ge=0.0, le=0.95)
    auto_bet_min_ev_pct: float | None = Field(default=None, ge=-50.0, le=100.0)
    correlation_haircut_enabled: bool | None = None
    correlation_haircut_factor: float | None = Field(default=None, ge=0.2, le=1.0)
    auto_bet_min_mins_before_start: int | None = Field(default=None, ge=0, le=1440)
    auto_bet_max_hours_before_start: float | None = Field(default=None, ge=0.0, le=168.0)
    auto_sync_bankroll: bool | None = None
    bankroll_min_floor_k: float | None = Field(default=None, gt=0.0)
    bankroll_max_cap_k: float | None = Field(default=None, gt=0.0)
    steam_move_threshold_pct: float | None = Field(default=None, ge=1.0, le=50.0)
    steam_move_window_min: int | None = Field(default=None, ge=5, le=240)
    steam_block_adverse_autobet: bool | None = None
    telegram_enabled: bool | None = None
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    telegram_notify_on_bet: bool | None = None
    telegram_notify_on_expiry: bool | None = None
    telegram_notify_on_risk: bool | None = None
    telegram_notify_new_matches: bool | None = None
    new_match_scan_interval_minutes: int | None = Field(default=None, ge=1, le=120)
    telegram_daily_digest_enabled: bool | None = None
    telegram_commands_enabled: bool | None = None
    socketcluster_enabled: bool | None = None
    snapshot_retention_days: int | None = Field(default=None, ge=1, le=365)

    @field_validator("scheduler_resume_at", mode="before")
    @classmethod
    def _validate_scheduler_resume_at(cls, value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        if not text:
            return ""
        dt = parse_iso_utc(text)
        if dt is None:
            raise ValueError("Thời điểm hẹn bật auto-scan không đúng định dạng ISO-8601.")
        return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


class ConfigImportRequest(BaseModel):
    settings: dict[str, Any]
    safe_mode: bool = True


class RaybetCredentialsUpdateRequest(BaseModel):
    local_storage_json: str | None = None
    user_token: str | None = None
    jwt: str | None = None
    device_id: str | None = None


class LlmProviderTestRequest(BaseModel):
    provider: Literal["primary", "fallback"]
    model: str | None = None


class BetPreviewRequest(BaseModel):
    match_id: str
    market_id: str
    selection_id: str
    expected_odds: float = Field(gt=1.0)
    stake_k: float = Field(gt=0)
    signal_id: str | None = None


class BetPlaceRequest(BaseModel):
    match_id: str
    market_id: str
    selection_id: str
    signal_id: str | None = None
    stake_k: float = Field(gt=0)
    expected_odds: float = Field(gt=1.0)
    max_odds_drift_pct: float = Field(default=3.0, ge=0.0, le=50.0)
    mode: Literal["dry_run", "live"] = "dry_run"
    dry_run: bool = True
    confirm_live: bool = False


class BetSettleRequest(BaseModel):
    status: Literal["won", "lost", "void"]


class BetBulkDeleteRequest(BaseModel):
    bet_ids: list[str] = Field(min_length=1, max_length=500)


class BacktestRunRequest(BaseModel):
    mode: Literal["walk_forward", "replay"] = "walk_forward"
    bet_mode: Literal["all", "live", "dry_run"] = "all"
    max_matches: int = Field(default=200, ge=10, le=2000)
    min_win_prob: float | None = Field(default=None, ge=0.0, le=0.95)
    min_ev_pct: float | None = None
