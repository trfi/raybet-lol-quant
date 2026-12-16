"""Central application configuration, secret masking, and runtime settings store."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from backend.credentials import (
    DATA_DIR,
    PROJECT_ROOT,
    JevCredentials,
    LlmCredentials,
    RaybetCredentials,
    load_jev_credentials as _load_jev_raw,
    load_llm_credentials as _load_llm_raw,
    load_llm_fallback_credentials as _load_llm_fallback_raw,
    load_proxy_file_entries,
    load_raybet_credentials,
)
from backend.proxy_pool import (
    ProxyPoolManager,
    get_proxy_pool,
    is_proxy_error,
    mask_proxy_entry,
    normalize_proxy_entry,
    parse_proxy_list,
)

DEFAULT_DB_PATH = DATA_DIR / "runtime" / "raybet.sqlite3"

__all__ = [
    "PROJECT_ROOT",
    "DATA_DIR",
    "DEFAULT_DB_PATH",
    "RaybetCredentials",
    "LlmCredentials",
    "JevCredentials",
    "ProxyPoolManager",
    "Settings",
    "RuntimeConfigStore",
    "mask_proxy_url",
    "mask_proxy_entry",
    "normalize_proxy_entry",
    "parse_proxy_list",
    "is_proxy_error",
    "get_proxy_pool",
    "mask_secret_token",
    "parse_iso_utc",
    "normalize_iso_utc",
    "load_raybet_credentials",
    "load_llm_credentials",
    "load_llm_fallback_credentials",
    "load_proxy_file_entries",
    "load_jev_credentials",
    "get_config_store",
    "get_settings",
]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(PROJECT_ROOT / ".env"), env_file_encoding="utf-8", extra="ignore")

    project_root: Path = PROJECT_ROOT
    data_dir: Path = DATA_DIR
    db_path: Path = DEFAULT_DB_PATH

    dashboard_password: str = Field(default="", alias="DASHBOARD_PASSWORD")

    proxy_url: str = Field(default="", alias="PROXY_URL")
    proxy_urls: Annotated[list[str], NoDecode] = Field(default_factory=list, alias="PROXY_URLS")
    proxy_enabled: bool = Field(default=False, alias="PROXY_ENABLED")
    scheduler_enabled: bool = Field(default=True, alias="SCHEDULER_ENABLED")
    scheduler_resume_at: str = Field(default="", alias="SCHEDULER_RESUME_AT")
    scheduler_auto_resume_before_match_enabled: bool = Field(
        default=False, alias="SCHEDULER_AUTO_RESUME_BEFORE_MATCH_ENABLED"
    )
    scheduler_auto_resume_before_match_hours: float = Field(
        default=3.0, alias="SCHEDULER_AUTO_RESUME_BEFORE_MATCH_HOURS"
    )
    scheduler_auto_pause_no_match_enabled: bool = Field(
        default=False, alias="SCHEDULER_AUTO_PAUSE_NO_MATCH_ENABLED"
    )
    scheduler_auto_pause_no_match_hours: float = Field(
        default=12.0, alias="SCHEDULER_AUTO_PAUSE_NO_MATCH_HOURS"
    )
    scan_interval_minutes: int = Field(default=5, alias="SCAN_INTERVAL_MINUTES")

    bankroll_k: float = Field(default=206.0, alias="BANKROLL_K")
    kelly_fraction: float = Field(default=0.25, alias="KELLY_FRACTION")
    max_single_stake_k: float = Field(default=50.0, alias="MAX_SINGLE_STAKE_K")
    max_odds_drift_pct: float = Field(default=3.0, alias="MAX_ODDS_DRIFT_PCT")
    min_win_prob: float = Field(default=0.60, alias="MIN_WIN_PROB")
    min_ev_pct: float = Field(default=2.0, alias="MIN_EV_PCT")

    dry_run_default: bool = Field(default=True, alias="DRY_RUN_DEFAULT")
    allow_live_execution: bool = Field(default=False, alias="ALLOW_LIVE_EXECUTION")

    # 24/7 Auto-Bet & 3 Bankroll Safety Locks
    auto_bet_enabled: bool = Field(default=False, alias="AUTO_BET_ENABLED")
    auto_bet_mode: str = Field(default="dry_run", alias="AUTO_BET_MODE")
    daily_max_stake_k: float = Field(default=200.0, alias="DAILY_MAX_STAKE_K")
    daily_stop_loss_k: float = Field(default=100.0, alias="DAILY_STOP_LOSS_K")
    auto_bet_allowed_tiers: list[str] = Field(default_factory=lambda: ["S", "A"])
    auto_bet_skip_low_reliability: bool = Field(default=True, alias="AUTO_BET_SKIP_LOW_RELIABILITY")
    auto_bet_min_reliability: float = Field(default=0.40, alias="AUTO_BET_MIN_RELIABILITY")
    auto_bet_min_win_prob: float = Field(default=0.62, alias="AUTO_BET_MIN_WIN_PROB")
    auto_bet_min_ev_pct: float = Field(default=3.0, alias="AUTO_BET_MIN_EV_PCT")
    correlation_haircut_enabled: bool = Field(default=True, alias="CORRELATION_HAIRCUT_ENABLED")
    correlation_haircut_factor: float = Field(default=0.7, alias="CORRELATION_HAIRCUT_FACTOR")
    auto_bet_min_mins_before_start: int = Field(default=0, alias="AUTO_BET_MIN_MINS_BEFORE_START")
    auto_bet_max_hours_before_start: float = Field(default=0.0, alias="AUTO_BET_MAX_HOURS_BEFORE_START")
    auto_sync_bankroll: bool = Field(default=False, alias="AUTO_SYNC_BANKROLL")
    bankroll_min_floor_k: float = Field(default=50.0, alias="BANKROLL_MIN_FLOOR_K")
    bankroll_max_cap_k: float = Field(default=2000.0, alias="BANKROLL_MAX_CAP_K")
    steam_move_threshold_pct: float = Field(default=5.0, alias="STEAM_MOVE_THRESHOLD_PCT")
    steam_move_window_min: int = Field(default=30, alias="STEAM_MOVE_WINDOW_MIN")
    steam_block_adverse_autobet: bool = Field(default=True, alias="STEAM_BLOCK_ADVERSE_AUTOBET")

    # Telegram Bot Notifications
    telegram_enabled: bool = Field(default=False, alias="TELEGRAM_ENABLED")
    telegram_bot_token: str = Field(default="", alias="TELEGRAM_BOT_TOKEN")
    telegram_chat_id: str = Field(default="", alias="TELEGRAM_CHAT_ID")
    telegram_notify_on_bet: bool = Field(default=True, alias="TELEGRAM_NOTIFY_ON_BET")
    telegram_notify_on_expiry: bool = Field(default=True, alias="TELEGRAM_NOTIFY_ON_EXPIRY")
    telegram_notify_on_risk: bool = Field(default=True, alias="TELEGRAM_NOTIFY_ON_RISK")
    telegram_notify_new_matches: bool = Field(default=False, alias="TELEGRAM_NOTIFY_NEW_MATCHES")
    new_match_scan_interval_minutes: int = Field(default=10, alias="NEW_MATCH_SCAN_INTERVAL_MINUTES")
    telegram_daily_digest_enabled: bool = Field(default=True, alias="TELEGRAM_DAILY_DIGEST_ENABLED")
    telegram_commands_enabled: bool = Field(default=False, alias="TELEGRAM_COMMANDS_ENABLED")

    socketcluster_enabled: bool = Field(default=False, alias="SOCKETCLUSTER_ENABLED")
    snapshot_retention_days: int = Field(default=21, alias="SNAPSHOT_RETENTION_DAYS")

    llm_base_url: str = Field(default="", alias="LLM_BASE_URL")
    llm_api_key: str = Field(default="", alias="LLM_API_KEY", repr=False)
    llm_model: str = Field(default="", alias="LLM_MODEL")
    llm_fallback_enabled: bool = Field(default=True, alias="LLM_FALLBACK_ENABLED")
    llm_fallback_base_url: str = Field(default="", alias="LLM_FALLBACK_BASE_URL")
    llm_fallback_api_key: str = Field(default="", alias="LLM_FALLBACK_API_KEY", repr=False)
    llm_fallback_model: str = Field(default="", alias="LLM_FALLBACK_MODEL")
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY", repr=False)
    gemini_decision_base_url: str = Field(
        default="https://generativelanguage.googleapis.com",
        alias="GEMINI_DECISION_BASE_URL",
    )
    gemini_decision_model: str = Field(
        default="gemini-decision-2",
        alias="GEMINI_DECISION_MODEL",
    )
    decision_max_markets_per_batch: int = Field(default=60, alias="DECISION_MAX_MARKETS_PER_BATCH")
    decision_max_input_tokens: int = Field(default=12000, alias="DECISION_MAX_INPUT_TOKENS")
    decision_confidence_weighting_enabled: bool = Field(
        default=False, alias="DECISION_CONFIDENCE_WEIGHTING_ENABLED"
    )
    decision_allow_large_choice: bool = Field(default=False, alias="DECISION_ALLOW_LARGE_CHOICE")

    oe_api_url: str = Field(default="", alias="OE_API_URL")
    oe_api_key: str = Field(default="", alias="OE_API_KEY")
    oe_api_timeout_sec: float = Field(default=2.5, alias="OE_API_TIMEOUT_SEC")

    api_host: str = Field(default="127.0.0.1", alias="API_HOST")
    api_port: int = Field(default=8000, alias="API_PORT")
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:3000", "http://127.0.0.1:3000"]
    )

    @field_validator("proxy_url", mode="before")
    @classmethod
    def _coerce_proxy_url(cls, value: Any) -> str:
        if value is None:
            return ""
        return normalize_proxy_entry(str(value))

    @field_validator("proxy_urls", mode="before")
    @classmethod
    def _coerce_proxy_urls(cls, value: Any) -> list[str]:
        if value is None or value == "":
            return []
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith("["):
                try:
                    loaded = json.loads(stripped)
                    if isinstance(loaded, list):
                        return parse_proxy_list([str(x) for x in loaded])
                except Exception:
                    pass
            return parse_proxy_list(stripped)
        if isinstance(value, (list, tuple, set)):
            return parse_proxy_list([str(x) for x in value])
        return []

    @field_validator("scheduler_resume_at", mode="before")
    @classmethod
    def _coerce_scheduler_resume_at(cls, value: Any) -> str:
        if value is None:
            return ""
        return normalize_iso_utc(str(value))

    @field_validator("oe_api_url", "oe_api_key", mode="before")
    @classmethod
    def _coerce_oe_api_str(cls, value: Any) -> str:
        if value is None:
            return ""
        return str(value).strip()


def mask_proxy_url(url: str) -> str:
    return mask_proxy_entry(url)


def _safe_base_url(url: str) -> str:
    s = (url or "").strip().rstrip("/")
    if not s:
        return ""
    parts = urlsplit(s)
    if parts.scheme and parts.hostname:
        netloc = parts.hostname if parts.port is None else f"{parts.hostname}:{parts.port}"
        path = parts.path.rstrip("/")
        return f"{parts.scheme}://{netloc}{path}"
    return mask_proxy_entry(s)


def mask_secret_token(token: str) -> str:
    t = (token or "").strip()
    if not t:
        return ""
    if len(t) <= 8:
        return "****"
    return f"{t[:4]}****{t[-4:]}"


def parse_iso_utc(raw: str | None) -> datetime | None:
    text = (raw or "").strip()
    if not text:
        return None
    normalized = f"{text[:-1]}+00:00" if text.endswith(("Z", "z")) else text
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def normalize_iso_utc(raw: str | None) -> str:
    dt = parse_iso_utc(raw)
    if dt is None:
        return ""
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def load_llm_credentials(data_dir: Path = DATA_DIR, settings: Settings | None = None) -> LlmCredentials:
    return _load_llm_raw(data_dir=data_dir, settings=settings or get_settings())


def load_llm_fallback_credentials(data_dir: Path = DATA_DIR, settings: Settings | None = None) -> LlmCredentials:
    return _load_llm_fallback_raw(data_dir=data_dir, settings=settings or get_settings())


def load_jev_credentials(data_dir: Path = DATA_DIR, settings: Settings | None = None) -> JevCredentials:
    return _load_jev_raw(data_dir=data_dir, settings=settings or get_settings())


PERSISTED_SETTING_KEYS: tuple[str, ...] = (
    "proxy_url",
    "proxy_urls",
    "proxy_enabled",
    "scan_interval_minutes",
    "scheduler_enabled",
    "scheduler_resume_at",
    "scheduler_auto_resume_before_match_enabled",
    "scheduler_auto_resume_before_match_hours",
    "scheduler_auto_pause_no_match_enabled",
    "scheduler_auto_pause_no_match_hours",
    "bankroll_k",
    "kelly_fraction",
    "max_single_stake_k",
    "min_win_prob",
    "min_ev_pct",
    "max_odds_drift_pct",
    "allow_live_execution",
    "llm_model",
    "llm_fallback_enabled",
    "llm_fallback_model",
    "auto_bet_enabled",
    "auto_bet_mode",
    "daily_max_stake_k",
    "daily_stop_loss_k",
    "auto_bet_allowed_tiers",
    "auto_bet_skip_low_reliability",
    "auto_bet_min_reliability",
    "auto_bet_min_win_prob",
    "auto_bet_min_ev_pct",
    "correlation_haircut_enabled",
    "correlation_haircut_factor",
    "auto_bet_min_mins_before_start",
    "auto_bet_max_hours_before_start",
    "auto_sync_bankroll",
    "bankroll_min_floor_k",
    "bankroll_max_cap_k",
    "steam_move_threshold_pct",
    "steam_move_window_min",
    "steam_block_adverse_autobet",
    "telegram_enabled",
    "telegram_bot_token",
    "telegram_chat_id",
    "telegram_notify_on_bet",
    "telegram_notify_on_expiry",
    "telegram_notify_on_risk",
    "telegram_notify_new_matches",
    "new_match_scan_interval_minutes",
    "telegram_daily_digest_enabled",
    "telegram_commands_enabled",
    "socketcluster_enabled",
    "snapshot_retention_days",
)


@dataclass
class RuntimeConfigStore:
    settings: Settings = field(default_factory=Settings)

    def all_configured_proxies(self) -> list[str]:
        combined = parse_proxy_list([self.settings.proxy_url, *self.settings.proxy_urls])
        if not combined and self.settings.proxy_enabled:
            combined = load_proxy_file_entries(self.settings.data_dir)
        return combined

    def effective_proxies(self) -> list[str]:
        if not self.settings.proxy_enabled:
            return []
        pool = get_proxy_pool()
        pool.sync_proxies(self.all_configured_proxies())
        return pool.get_ordered_proxies()

    def effective_proxy(self) -> str | None:
        proxies = self.effective_proxies()
        return proxies[0] if proxies else None

    def persist_dict(self) -> dict[str, Any]:
        return {k: getattr(self.settings, k) for k in PERSISTED_SETTING_KEYS}

    def public_config_dict(self) -> dict[str, Any]:
        s = self.settings
        configured_proxies = self.all_configured_proxies()
        pool = get_proxy_pool()
        pool.sync_proxies(configured_proxies)
        fb_creds = load_llm_fallback_credentials(s.data_dir)
        return {
            "proxy_url": mask_proxy_entry(configured_proxies[0]) if configured_proxies else mask_proxy_entry(s.proxy_url),
            "proxy_urls": [mask_proxy_entry(p) for p in configured_proxies],
            "proxy_pool_status": pool.status_payload(),
            "proxy_enabled": s.proxy_enabled,
            "scan_interval_minutes": s.scan_interval_minutes,
            "scheduler_enabled": s.scheduler_enabled,
            "scheduler_resume_at": s.scheduler_resume_at or None,
            "scheduler_auto_resume_before_match_enabled": s.scheduler_auto_resume_before_match_enabled,
            "scheduler_auto_resume_before_match_hours": s.scheduler_auto_resume_before_match_hours,
            "scheduler_auto_pause_no_match_enabled": s.scheduler_auto_pause_no_match_enabled,
            "scheduler_auto_pause_no_match_hours": s.scheduler_auto_pause_no_match_hours,
            "bankroll_k": s.bankroll_k,
            "kelly_fraction": s.kelly_fraction,
            "max_single_stake_k": s.max_single_stake_k,
            "min_win_prob": s.min_win_prob,
            "min_ev_pct": s.min_ev_pct,
            "max_odds_drift_pct": s.max_odds_drift_pct,
            "allow_live_execution": s.allow_live_execution,
            "llm_model": s.llm_model,
            "llm_fallback_enabled": s.llm_fallback_enabled,
            "llm_fallback_model": s.llm_fallback_model,
            "llm_fallback_configured": fb_creds.is_configured,
            "llm_fallback_base_url": _safe_base_url(fb_creds.base_url),
            "auto_bet_enabled": s.auto_bet_enabled,
            "auto_bet_mode": s.auto_bet_mode,
            "daily_max_stake_k": s.daily_max_stake_k,
            "daily_stop_loss_k": s.daily_stop_loss_k,
            "auto_bet_allowed_tiers": list(s.auto_bet_allowed_tiers),
            "auto_bet_skip_low_reliability": s.auto_bet_skip_low_reliability,
            "auto_bet_min_reliability": s.auto_bet_min_reliability,
            "auto_bet_min_win_prob": s.auto_bet_min_win_prob,
            "auto_bet_min_ev_pct": s.auto_bet_min_ev_pct,
            "correlation_haircut_enabled": s.correlation_haircut_enabled,
            "correlation_haircut_factor": s.correlation_haircut_factor,
            "auto_bet_min_mins_before_start": s.auto_bet_min_mins_before_start,
            "auto_bet_max_hours_before_start": s.auto_bet_max_hours_before_start,
            "auto_sync_bankroll": s.auto_sync_bankroll,
            "bankroll_min_floor_k": s.bankroll_min_floor_k,
            "bankroll_max_cap_k": s.bankroll_max_cap_k,
            "steam_move_threshold_pct": s.steam_move_threshold_pct,
            "steam_move_window_min": s.steam_move_window_min,
            "steam_block_adverse_autobet": s.steam_block_adverse_autobet,
            "telegram_enabled": s.telegram_enabled,
            "telegram_bot_token": mask_secret_token(s.telegram_bot_token),
            "telegram_chat_id": s.telegram_chat_id,
            "telegram_notify_on_bet": s.telegram_notify_on_bet,
            "telegram_notify_on_expiry": s.telegram_notify_on_expiry,
            "telegram_notify_on_risk": s.telegram_notify_on_risk,
            "telegram_notify_new_matches": s.telegram_notify_new_matches,
            "new_match_scan_interval_minutes": s.new_match_scan_interval_minutes,
            "telegram_daily_digest_enabled": s.telegram_daily_digest_enabled,
            "telegram_commands_enabled": s.telegram_commands_enabled,
            "socketcluster_enabled": s.socketcluster_enabled,
            "snapshot_retention_days": s.snapshot_retention_days,
        }


_store: RuntimeConfigStore | None = None


def get_config_store() -> RuntimeConfigStore:
    global _store
    if _store is None:
        _store = RuntimeConfigStore(settings=Settings())
    return _store


def get_settings() -> Settings:
    return get_config_store().settings
