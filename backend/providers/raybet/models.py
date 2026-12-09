from __future__ import annotations

from datetime import datetime
from enum import IntEnum
from typing import Any

from pydantic import BaseModel, Field

LOL_GAME_ID = 70
DEFAULT_VND_K_EXRATE = 0.30
RAYBET_IMAGE_CDN = "https://cfrbvnpdstatics.vnfreecdns.com"

GAME_API_MIRRORS: tuple[str, ...] = (
    "https://vncfgameinfo.365raylines.com/v2",
    "https://vncfgameinfo.365raylinks.com/v2",
)
MERCHANT_API_MIRRORS: tuple[str, ...] = (
    "https://vncfapi.365raylines.com",
    "https://vnimpvapi.vn365raylinks.com",
)
SOCKET_CLUSTER_HOST = "wss://vncfsocket.365raylines.com:443/socketcluster/"


class RaybetMatchListType(IntEnum):
    PENDING_LIVE = 0
    LIVE = 1
    TODAY = 2
    UPCOMING = 3
    FINISHED = 4
    OUTRIGHT = 5


class RaybetMatchStatus(IntEnum):
    UNOPENED = 0
    PRE_MATCH = 1
    LIVE = 2
    FINISHED = 3
    DELAYED = 4
    CANCELLED = 5


class RaybetError(RuntimeError):
    """Base exception for Raybet provider errors."""


class RaybetBlockedError(RaybetError):
    """Raised when rbvn6.com or API mirrors return HTTP 403 / Cloudflare block."""


class RaybetAuthError(RaybetError):
    """Raised when JWT or merchant session authentication fails."""


class CaptchaRequiredError(RaybetAuthError):
    """Raised when fresh login requires Cloudflare Turnstile or GeeTest verification."""


class LiveExecutionDisabledError(RaybetError):
    """Raised when live bet placement is attempted without explicit live execution unlock."""


class RaybetBetRejectedError(RaybetError):
    """Raised when pre-bet validation or Raybet order placement rejects a slip."""


class RaybetTeam(BaseModel):
    team_id: int
    pos: int = 1
    name: str
    raw_name: str = ""
    logo_url: str = ""
    total_score: int | None = None
    round_scores: dict[str, int] = Field(default_factory=dict)


class RaybetSelection(BaseModel):
    selection_id: str
    odds_id: int
    name_vi: str
    name: str
    raw_name: str = ""
    raw_value: str = ""
    line: float | None = None
    side: str = ""
    team_id: int = 0
    decimal_odds: float
    implied_prob_raw: float
    implied_prob_devig: float
    min_stake_k: float = 34.0
    max_stake_k: float = 3333.0
    bet_limit_raw: tuple[int, int] = (10, 1000)
    is_suspended: bool = False
    raw_status: int = 1
    win_result: int = -1
    enable_parlay: bool = True
    last_update: int | None = None


class RaybetMarket(BaseModel):
    market_id: str
    odds_group_id: int
    round_key: str = "full"
    round_label: str = "Toàn trận"
    market_type: str
    raw_market_type: str
    market_category: str = "main"
    market_name_vi: str
    market_name_en: str = ""
    tag: str = ""
    sort_index: int = 0
    is_suspended: bool = False
    overround_pct: float = 0.0
    selections: list[RaybetSelection] = Field(default_factory=list)


class RaybetRoundMarkets(BaseModel):
    round_key: str
    round_label: str
    markets: list[RaybetMarket] = Field(default_factory=list)


class RaybetMatchDetail(BaseModel):
    match_id: str
    game_id: int = LOL_GAME_ID
    tournament_id: str = ""
    tournament_name: str = ""
    tournament: str = ""
    bo_type: int = 3
    bo_format: str = "BO3"
    status: str = "pre_match"
    raw_status: int = 1
    enable_parlay: bool = False
    start_time: datetime | None = None
    end_time: datetime | None = None
    team_a: str
    team_b: str
    team_home: str
    team_away: str
    team_home_logo: str = ""
    team_away_logo: str = ""
    home_team_info: RaybetTeam | None = None
    away_team_info: RaybetTeam | None = None
    market_count: int = 0
    markets: list[RaybetMarket] = Field(default_factory=list)

    def group_by_round(self) -> list[RaybetRoundMarkets]:
        order = ["outright", "full", "r1", "r2", "r3", "r4", "r5"]
        grouped: dict[str, list[RaybetMarket]] = {}
        labels: dict[str, str] = {}
        for m in self.markets:
            grouped.setdefault(m.round_key, []).append(m)
            labels[m.round_key] = m.round_label
        keys = [k for k in order if k in grouped] + [k for k in grouped if k not in order]
        return [RaybetRoundMarkets(round_key=k, round_label=labels[k], markets=grouped[k]) for k in keys]


class RaybetAccountProfile(BaseModel):
    user_id: int
    username: str
    nickname: str = ""
    currency: str = "VND(K)"
    balance_k: float
    status: int = 1
    max_stake_pct: float = 0.0
    max_bonus_k: float = 0.0


class BetSelectionPreview(BaseModel):
    match_id: str
    market_id: str
    selection_id: str
    round_label: str
    market_name_vi: str
    selection_name_vi: str
    live_odds: float
    decimal_odds: float
    is_suspended: bool
    min_stake_k: float
    max_stake_k: float
    match_status: str = "pre_match"


class BetExecutionResult(BaseModel):
    executed: bool
    dry_run: bool = True
    mode: str = "dry_run"
    order_id: str | None = None
    match_id: str
    market_id: str
    selection_id: str
    stake_k: int
    executed_odds: float
    potential_payout_k: float
    updated_balance_k: float | None = None
    serialized_order_payload: dict[str, Any] = Field(default_factory=dict)
    message: str = ""
