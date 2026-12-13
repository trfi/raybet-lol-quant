from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

from ..cache import RateLimitedHttpClient
from ..models import GameRecord, PlayerGameStat, RoleType, SideType


LEAGUEPEDIA_API = "https://lol.fandom.com/api.php"
HOST_KEY = "lol.fandom.com"
TTL_MATCH_STATS_SEC = 6 * 3600
TTL_TOURNAMENT_GAMES_SEC = 2 * 3600
TTL_TOURNAMENT_TEAMS_SEC = 12 * 3600
TTL_TEAM_ALIAS_SEC = 3 * 86400

_BO_SUFFIX_RE = re.compile(r"/\s*(BO\d|OUTRIGHT)\b.*$", re.I)
_STAGE_SUFFIX_RE = re.compile(
    r"\s+(main\s+event|play[\s\-]?ins?|swiss(\s+stage)?|group(\s+stage)?s?|knockout(\s+stage)?|playoffs?|bracket(\s+stage)?|finals?)$",
    re.I,
)
_SCOREBOARD_GAME_FIELDS = (
    "GameId,Tournament,DateTime_UTC,Team1,Team2,WinTeam,"
    "Team1Kills,Team2Kills,Team1Gold,Team2Gold,"
    "Team1Dragons,Team2Dragons,Team1Barons,Team2Barons,"
    "Team1Towers,Team2Towers,Team1Picks,Team2Picks,Team1Bans,Team2Bans,"
    "Gamelength_Number,Patch,RiotPlatformGameId"
)


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(float(val)) if val not in (None, "") else default
    except (TypeError, ValueError):
        return default


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val) if val not in (None, "") else default
    except (TypeError, ValueError):
        return default


def _normalize_role(raw: str | None) -> RoleType:
    val = (raw or "").strip().lower()
    mapping: dict[str, RoleType] = {
        "top": "TOP",
        "jungle": "JUNGLE",
        "jng": "JUNGLE",
        "mid": "MID",
        "middle": "MID",
        "bot": "BOT",
        "adc": "BOT",
        "support": "SUPPORT",
        "sup": "SUPPORT",
    }
    return mapping.get(val, "UNKNOWN")


def _infer_tier(tournament: str) -> int:
    t = tournament.lower()
    if any(k in t for k in ("lck", "lpl", "lec", "lcs", "lta", "worlds", "msi", "first stand")):
        if not any(k in t for k in ("challengers", "academy", "ldl", "2nd")):
            return 1
    if any(k in t for k in ("caster", "host", "streamer", "showmatch", "all-star", "cup", "creator")):
        return 3
    return 2


def _sql_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _parse_champ_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        items = [str(x).strip() for x in raw]
    else:
        items = [part.strip() for part in str(raw or "").split(",")]
    return [c for c in items if c and c.lower() != "none"]


def _parse_side_value(raw: Any, t1: str, t2: str) -> SideType:
    val = str(raw or "").strip()
    if not val:
        return "unknown"
    low = val.lower()
    if low in ("1", "blue") or (t1 and val == t1):
        return "blue"
    if low in ("2", "red") or (t2 and val == t2):
        return "red"
    return "unknown"


def _row_to_game_record(r: dict[str, Any]) -> GameRecord:
    t1 = r.get("Team1", "")
    t2 = r.get("Team2", "")
    win = r.get("WinTeam", "")
    winner_side: SideType = "blue" if win == t1 else ("red" if win == t2 else "unknown")
    tournament = r.get("Tournament", "")
    return GameRecord(
        game_id=r.get("GameId") or f"{t1}_{t2}_{r.get('DateTime UTC', '')}",
        source="leaguepedia",
        tournament=tournament,
        league=tournament.split(" 20")[0] if " 20" in tournament else tournament,
        tier=_infer_tier(tournament),
        date_utc=r.get("DateTime UTC", ""),
        patch=r.get("Patch", ""),
        blue_team=t1,
        red_team=t2,
        winner_side=winner_side,
        blue_kills=_safe_int(r.get("Team1Kills")),
        red_kills=_safe_int(r.get("Team2Kills")),
        duration_min=_safe_float(r.get("Gamelength Number")),
        blue_gold=_safe_int(r.get("Team1Gold")),
        red_gold=_safe_int(r.get("Team2Gold")),
        blue_dragons=_safe_int(r.get("Team1Dragons")),
        red_dragons=_safe_int(r.get("Team2Dragons")),
        blue_barons=_safe_int(r.get("Team1Barons")),
        red_barons=_safe_int(r.get("Team2Barons")),
        blue_towers=_safe_int(r.get("Team1Towers")),
        red_towers=_safe_int(r.get("Team2Towers")),
        first_blood_side=_parse_side_value(r.get("FirstBlood"), t1, t2),
        first_tower_side=_parse_side_value(r.get("FirstTower"), t1, t2),
        first_dragon_side=_parse_side_value(r.get("FirstDragon"), t1, t2),
        blue_picks=_parse_champ_list(r.get("Team1Picks")),
        red_picks=_parse_champ_list(r.get("Team2Picks")),
        blue_bans=_parse_champ_list(r.get("Team1Bans")),
        red_bans=_parse_champ_list(r.get("Team2Bans")),
        riot_platform_game_id=r.get("RiotPlatformGameId") or None,
    )


class LeaguepediaClient:
    """Polite async client for Leaguepedia MediaWiki Cargo API."""

    def __init__(self, http: RateLimitedHttpClient) -> None:
        self.http = http
        self.last_success_at: float | None = None
        self.last_error: str = ""

    async def cargo_query(
        self,
        *,
        tables: str,
        fields: str,
        where: str = "",
        order_by: str = "",
        limit: int = 100,
        ttl_sec: int = 3600,
        force_refresh: bool = False,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "action": "cargoquery",
            "format": "json",
            "tables": tables,
            "fields": fields,
            "limit": str(limit),
            "maxlag": "5",
        }
        if where:
            params["where"] = where
        if order_by:
            params["order_by"] = order_by

        cache_raw = json.dumps(params, sort_keys=True)
        if not force_refresh:
            cached = self.http.cache.get("leaguepedia", cache_raw)
            if isinstance(cached, list):
                self.last_success_at = time.time()
                self.last_error = ""
                return cached

        for attempt in range(4):
            text = await self.http.get_text(
                LEAGUEPEDIA_API,
                host_key=HOST_KEY,
                min_interval_sec=2.2,
                params=params,
                max_retries=2,
                force_refresh=True,
            )
            data = json.loads(text)
            if "error" in data:
                code = str(data["error"].get("code", ""))
                if code in ("ratelimited", "maxlag") and attempt < 3:
                    await asyncio.sleep(5.0 * (attempt + 1))
                    continue
                stale = self.http.cache.get("leaguepedia", cache_raw, allow_stale=True)
                if isinstance(stale, list):
                    return stale
                self.last_error = code or "cargo_error"
                raise RuntimeError(f"Leaguepedia Cargo error: {data['error']}")
            rows = [item.get("title", item) for item in data.get("cargoquery", [])]
            self.http.cache.set("leaguepedia", cache_raw, rows, ttl_sec=ttl_sec)
            self.last_success_at = time.time()
            self.last_error = ""
            return rows

        stale = self.http.cache.get("leaguepedia", cache_raw, allow_stale=True)
        return stale if isinstance(stale, list) else []

    async def search_team_redirects(self, patterns: list[str]) -> list[dict[str, Any]]:
        clauses = []
        for p in patterns:
            clean = _sql_escape(p.strip())
            if clean:
                clauses.append(f'AllName LIKE "%{clean}%" OR _pageName LIKE "%{clean}%"')
        if not clauses:
            return []
        where = " OR ".join(clauses)
        return await self.cargo_query(
            tables="TeamRedirects",
            fields="AllName,OtherName,_pageName=PageName",
            where=where,
            limit=50,
            ttl_sec=TTL_TEAM_ALIAS_SEC,
        )

    async def search_teams_directory(self, patterns: list[str]) -> list[dict[str, Any]]:
        clauses = []
        for p in patterns:
            clean = _sql_escape(p.strip())
            if not clean:
                continue
            if len(clean) <= 5 and clean.isalnum():
                clauses.append(f'Short="{clean.upper()}" OR Name LIKE "%{clean}%"')
            else:
                clauses.append(f'OverviewPage="{clean}" OR Name LIKE "%{clean}%"')
        if not clauses:
            return []
        return await self.cargo_query(
            tables="Teams",
            fields="Name,Short,OverviewPage,Region,IsDisbanded",
            where=" OR ".join(clauses),
            limit=50,
            ttl_sec=TTL_TEAM_ALIAS_SEC,
        )

    async def fetch_games_for_teams(
        self,
        team_names: list[str],
        *,
        limit: int = 120,
        force_refresh: bool = False,
    ) -> list[GameRecord]:
        clauses = []
        for name in team_names:
            esc = _sql_escape(name.strip())
            if esc:
                clauses.append(f'Team1="{esc}" OR Team2="{esc}"')
        if not clauses:
            return []

        rows = await self.cargo_query(
            tables="ScoreboardGames",
            fields=_SCOREBOARD_GAME_FIELDS,
            where=" OR ".join(clauses),
            order_by="DateTime_UTC DESC",
            limit=limit,
            ttl_sec=TTL_MATCH_STATS_SEC,
            force_refresh=force_refresh,
        )
        return [_row_to_game_record(r) for r in rows]

    async def fetch_tournament_games(
        self,
        tournament_name: str,
        *,
        limit: int = 160,
        force_refresh: bool = False,
    ) -> list[GameRecord]:
        cleaned = _BO_SUFFIX_RE.sub("", (tournament_name or "").strip()).strip(" /-")
        if not cleaned:
            return []
        variants = [cleaned]
        if re.search(r"\band\b", cleaned, re.I):
            variants.append(re.sub(r"\band\b", "&", cleaned, flags=re.I))
        elif "&" in cleaned:
            variants.append(re.sub(r"\s*&\s*", " and ", cleaned))

        for cand in variants:
            base = _STAGE_SUFFIX_RE.sub("", cand).strip(" /-")
            esc_full = _sql_escape(cand)
            if base and len(base) >= 4 and base.lower() != cand.lower():
                esc_base = _sql_escape(base)
                where = f'Tournament="{esc_full}" OR Tournament LIKE "{esc_base}%"'
            else:
                where = f'Tournament="{esc_full}" OR Tournament LIKE "{esc_full}%"'
            rows = await self.cargo_query(
                tables="ScoreboardGames",
                fields=_SCOREBOARD_GAME_FIELDS,
                where=where,
                order_by="DateTime_UTC DESC",
                limit=limit,
                ttl_sec=TTL_TOURNAMENT_GAMES_SEC,
                force_refresh=force_refresh,
            )
            if rows:
                return [_row_to_game_record(r) for r in rows]
        return []

    async def fetch_recent_games(self, limit: int = 80) -> list[GameRecord]:
        rows = await self.cargo_query(
            tables="ScoreboardGames",
            fields=_SCOREBOARD_GAME_FIELDS,
            where='Team1Kills IS NOT NULL AND Gamelength_Number IS NOT NULL',
            order_by="DateTime_UTC DESC",
            limit=limit,
            ttl_sec=TTL_MATCH_STATS_SEC,
        )
        return [_row_to_game_record(r) for r in rows]

    async def fetch_players_for_teams(
        self,
        team_names: list[str],
        *,
        limit: int = 300,
        force_refresh: bool = False,
    ) -> list[PlayerGameStat]:
        clauses = []
        for name in team_names:
            esc = _sql_escape(name.strip())
            if esc:
                clauses.append(f'Team="{esc}"')
        if not clauses:
            return []

        rows = await self.cargo_query(
            tables="ScoreboardPlayers",
            fields="GameId,Link,Team,Role,Side,Champion,Kills,Deaths,Assists,CS,Gold,DamageToChampions,PlayerWin",
            where=" OR ".join(clauses),
            order_by="DateTime_UTC DESC",
            limit=limit,
            ttl_sec=TTL_MATCH_STATS_SEC,
            force_refresh=force_refresh,
        )
        players: list[PlayerGameStat] = []
        for r in rows:
            side_raw = str(r.get("Side", "")).strip()
            side: SideType = "blue" if side_raw == "1" else ("red" if side_raw == "2" else "unknown")
            players.append(
                PlayerGameStat(
                    game_id=r.get("GameId", ""),
                    player_name=r.get("Link", ""),
                    team=r.get("Team", ""),
                    role=_normalize_role(r.get("Role")),
                    side=side,
                    champion=r.get("Champion", ""),
                    kills=_safe_int(r.get("Kills")),
                    deaths=_safe_int(r.get("Deaths")),
                    assists=_safe_int(r.get("Assists")),
                    cs=_safe_int(r.get("CS")),
                    gold=_safe_int(r.get("Gold")),
                    damage=_safe_int(r.get("DamageToChampions")),
                    won=str(r.get("PlayerWin", "")).lower() in ("yes", "1", "true"),
                )
            )
        return players

    async def fetch_tournament_teams(self, tournament_keyword: str) -> list[str]:
        esc = _sql_escape(tournament_keyword.strip())
        if not esc:
            return []
        rows = await self.cargo_query(
            tables="ScoreboardGames",
            fields="Team1,Team2",
            where=f'Tournament LIKE "%{esc}%"',
            order_by="DateTime_UTC DESC",
            limit=100,
            ttl_sec=TTL_TOURNAMENT_TEAMS_SEC,
        )
        names: set[str] = set()
        for r in rows:
            if r.get("Team1"):
                names.add(r["Team1"])
            if r.get("Team2"):
                names.add(r["Team2"])
        return sorted(names)
