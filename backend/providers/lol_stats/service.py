from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path
from typing import Any

from .aggregator import build_match_historical_context
from .cache import DiskCache, RateLimitedHttpClient
from .entity_resolver import LLMDisambiguator, TeamEntityResolver, is_showmatch_tournament
from .models import (
    EntityResolutionResult,
    GameRecord,
    GolTeamSummary,
    MatchHistoricalContext,
    PlayerGameStat,
)
from .sources.golgg import GolGGClient
from .sources.leaguepedia import LeaguepediaClient
from .sources.liquipedia import LiquipediaClient
from .sources.lolesports import LoLEsportsClient
from .sources.oracles_elixir import OraclesElixirSource


class LolStatsService:
    """Unified LoL esports historical ingestion, entity resolution, and aggregation service."""

    def __init__(
        self,
        *,
        proxy_url: str | None = None,
        cache_db_path: Path | str | None = None,
        oe_csv_dir: Path | str | None = None,
        llm_disambiguator: LLMDisambiguator | None = None,
    ) -> None:
        self.cache = DiskCache(cache_db_path)
        self.http = RateLimitedHttpClient(cache=self.cache, proxy_url=proxy_url)
        self.leaguepedia = LeaguepediaClient(self.http)
        self.golgg = GolGGClient(self.http)
        self.lolesports = LoLEsportsClient(self.http)
        self.oe_source = OraclesElixirSource(self.http, csv_dir=oe_csv_dir)
        self.liquipedia = LiquipediaClient(self.http)
        self.resolver = TeamEntityResolver(
            leaguepedia=self.leaguepedia,
            golgg=self.golgg,
            oe_source=self.oe_source,
            liquipedia=self.liquipedia,
            llm_disambiguator=llm_disambiguator,
        )

    def set_proxy_url(self, proxy_url: str | None) -> None:
        self.http.proxy_url = proxy_url or None

    def set_llm_disambiguator(self, llm_disambiguator: LLMDisambiguator | None) -> None:
        self.resolver.llm_disambiguator = llm_disambiguator

    async def get_match_context(
        self,
        team_a: str,
        team_b: str,
        *,
        tournament: str = "",
        bo_format: str = "BO3",
        match_id: str = "",
        force_refresh: bool = False,
    ) -> MatchHistoricalContext:
        if str(bo_format).strip().upper() == "OUTRIGHT":
            tourn_query = tournament or team_a
            showmatch = is_showmatch_tournament(tourn_query)
            sources_used: list[str] = []
            tourn_games: list[GameRecord] = []
            if tourn_query:
                try:
                    tourn_games = await self.leaguepedia.fetch_tournament_games(
                        tourn_query, limit=160, force_refresh=force_refresh
                    )
                    if tourn_games:
                        sources_used.append("leaguepedia")
                except Exception:
                    tourn_games = []
            res_a = EntityResolutionResult(
                raw_name=team_a or tourn_query,
                canonical_name=team_a or tourn_query,
                confidence=1.0,
                method="exact_alias",
                is_low_data=len(tourn_games) < 6,
                is_showmatch_or_amateur=showmatch,
            )
            res_b = EntityResolutionResult(
                raw_name=team_b or "Chung cuộc",
                canonical_name=team_b or "Chung cuộc",
                confidence=1.0,
                method="exact_alias",
                is_low_data=len(tourn_games) < 6,
                is_showmatch_or_amateur=showmatch,
            )
            return build_match_historical_context(
                match_id=match_id,
                tournament=tourn_query,
                bo_format="OUTRIGHT",
                res_a=res_a,
                res_b=res_b,
                games_a=[],
                games_b=[],
                players_a=[],
                players_b=[],
                sources_used=sources_used,
                tournament_games=tourn_games,
            )

        tourn_hint: list[str] = []
        if tournament:
            keyword = tournament.split("/")[0].strip()
            # Keep meaningful prefix for Cargo LIKE query (e.g. "Caster" or "Prime League")
            if "caster" in keyword.lower():
                keyword = "Caster"
            elif "prime league" in keyword.lower():
                keyword = "Prime League"
            try:
                tourn_hint = await self.leaguepedia.fetch_tournament_teams(keyword)
            except Exception:
                tourn_hint = []

        res_a, res_b = await asyncio.gather(
            self.resolver.resolve_team(team_a, tournament=tournament, tournament_teams_hint=tourn_hint),
            self.resolver.resolve_team(team_b, tournament=tournament, tournament_teams_hint=tourn_hint),
        )

        query_names = list(
            dict.fromkeys(
                n
                for n in (
                    res_a.leaguepedia_page,
                    res_a.canonical_name,
                    res_a.raw_name,
                    res_b.leaguepedia_page,
                    res_b.canonical_name,
                    res_b.raw_name,
                )
                if n
            )
        )

        sources_used: list[str] = []
        lp_games: list[GameRecord] = []
        lp_players: list[PlayerGameStat] = []
        tourn_games: list[GameRecord] = []

        try:
            lp_games = await self.leaguepedia.fetch_games_for_teams(
                query_names, limit=120, force_refresh=force_refresh
            )
            if lp_games:
                sources_used.append("leaguepedia")
        except Exception:
            lp_games = []

        try:
            lp_players = await self.leaguepedia.fetch_players_for_teams(
                query_names, limit=300, force_refresh=force_refresh
            )
        except Exception:
            lp_players = []

        if tournament:
            try:
                tourn_games = await self.leaguepedia.fetch_tournament_games(
                    tournament, limit=160, force_refresh=force_refresh
                )
                if tourn_games and "leaguepedia" not in sources_used:
                    sources_used.append("leaguepedia")
            except Exception:
                tourn_games = []

        oe_games_a = self.oe_source.get_games_for_team(res_a.canonical_name) or self.oe_source.get_games_for_team(res_a.raw_name)
        oe_games_b = self.oe_source.get_games_for_team(res_b.canonical_name) or self.oe_source.get_games_for_team(res_b.raw_name)
        if oe_games_a or oe_games_b:
            sources_used.append("oracles_elixir")

        gol_a, gol_b = await asyncio.gather(
            self._fetch_gol_safe(res_a),
            self._fetch_gol_safe(res_b),
        )
        if gol_a or gol_b:
            sources_used.append("golgg")

        oe_players_a = [p for g in oe_games_a for p in g.players]
        oe_players_b = [p for g in oe_games_b for p in g.players]

        return build_match_historical_context(
            match_id=match_id,
            tournament=tournament,
            bo_format=bo_format,
            res_a=res_a,
            res_b=res_b,
            games_a=lp_games + oe_games_a,
            games_b=lp_games + oe_games_b,
            players_a=lp_players + oe_players_a,
            players_b=lp_players + oe_players_b,
            gol_a=gol_a,
            gol_b=gol_b,
            sources_used=sources_used,
            tournament_games=tourn_games,
        )

    async def _fetch_gol_safe(self, res: EntityResolutionResult) -> GolTeamSummary | None:
        if not res.gol_team_id:
            return None
        try:
            return await self.golgg.fetch_team_summary(res.gol_team_id, team_name=res.gol_team_name or res.canonical_name)
        except Exception:
            return None

    async def get_historical_games_for_backtest(self, limit: int = 80) -> list[GameRecord]:
        """Fetch recent finished matches from local OE CSVs + Leaguepedia for calibration backtesting."""
        self.oe_source.load_local_csvs()
        oe_games: list[GameRecord] = []
        for team_games in self.oe_source._team_index.values():
            oe_games.extend(team_games)
        deduped: dict[str, GameRecord] = {g.game_id: g for g in oe_games}

        if len(deduped) < limit:
            try:
                lp_recent = await self.leaguepedia.fetch_recent_games(limit=limit)
                for g in lp_recent:
                    deduped.setdefault(g.game_id, g)
            except Exception:
                pass
        return sorted(deduped.values(), key=lambda g: g.date_utc, reverse=True)[:limit]

    @staticmethod
    def _format_source_error(exc: Exception) -> str:
        msg = str(exc or "")
        low = msg.lower()
        if "ratelimited" in low:
            return "ratelimited"
        if "maxlag" in low:
            return "maxlag"
        m = re.search(r"\b([45]\d{2})\b", msg)
        if m:
            return m.group(1)
        if "timeout" in low:
            return "timeout"
        if "proxy" in low:
            return "proxy"
        if "connect" in low:
            return "connect"
        return type(exc).__name__

    async def check_health(self, *, force_ping: bool = False) -> dict[str, Any]:
        t0 = time.monotonic()
        lp_ok = False
        lp_err = ""
        gol_ok = False
        gol_err = ""
        riot_ok = False
        riot_err = ""

        recent_lp_ok = (
            self.leaguepedia.last_success_at is not None
            and (time.time() - self.leaguepedia.last_success_at) <= 6 * 3600
        )
        if not force_ping and (recent_lp_ok or self.cache.has_valid_entry("leaguepedia")):
            lp_ok = True
        else:
            try:
                rows = await self.leaguepedia.cargo_query(
                    tables="ScoreboardGames",
                    fields="GameId",
                    limit=1,
                    ttl_sec=3600,
                    force_refresh=force_ping,
                )
                lp_ok = len(rows) >= 1
                if not lp_ok:
                    lp_err = "empty"
            except Exception as exc:
                lp_ok = False
                lp_err = self._format_source_error(exc)

        try:
            teams = await self.golgg.list_teams()
            gol_ok = len(teams) > 0
            if not gol_ok:
                gol_err = "empty"
        except Exception as exc:
            gol_ok = False
            gol_err = self._format_source_error(exc)

        try:
            leagues = await self.lolesports.get_leagues()
            riot_ok = len(leagues) > 0
            if not riot_ok:
                riot_err = "empty"
        except Exception as exc:
            riot_ok = False
            riot_err = self._format_source_error(exc)

        self.oe_source.load_local_csvs()
        latency_ms = int((time.monotonic() - t0) * 1000)

        if lp_ok and (gol_ok or riot_ok):
            status = "healthy"
        elif lp_ok or gol_ok or riot_ok:
            status = "degraded"
        else:
            status = "offline"

        lp_lbl = "OK" if lp_ok else f"ERR({lp_err or 'unknown'})"
        gol_lbl = "OK" if gol_ok else f"ERR({gol_err or 'unknown'})"
        riot_lbl = "OK" if riot_ok else f"ERR({riot_err or 'unknown'})"
        return {
            "status": status,
            "latency_ms": latency_ms,
            "sources": {
                "leaguepedia": "ok" if lp_ok else f"error:{lp_err or 'unknown'}",
                "golgg": "ok" if gol_ok else f"error:{gol_err or 'unknown'}",
                "lolesports": "ok" if riot_ok else f"error:{riot_err or 'unknown'}",
                "oracles_elixir": self.oe_source.last_status,
            },
            "message": (
                f"Leaguepedia={lp_lbl}, "
                f"Gol.gg={gol_lbl}, "
                f"LoLEsports={riot_lbl}, "
                f"OE={self.oe_source.last_status}"
            ),
        }
