from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import re
import time
from pathlib import Path
from typing import Any

from .aggregator import _matches_alias, _matches_tournament, attach_players_to_games, build_match_historical_context
from .cache import DiskCache, RateLimitedHttpClient
from .entity_resolver import LLMDisambiguator, TeamEntityResolver, is_showmatch_tournament
from .tournament_meta import _is_recent_game, parse_utc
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


_TOURN_STOPWORDS = frozenset({
    "the", "of", "and", "in", "for", "at", "on", "to", "lol", "league",
    "main", "event", "stage", "playoffs", "playoff", "finals", "final",
    "group", "groups", "swiss", "knockout", "bracket", "play", "regular", "season",
})
_INTL_TAGS = frozenset({"worlds", "world", "msi"})
_REGIONAL_TAGS = frozenset({"lck", "lpl", "lec", "lcs", "lta", "pcs", "vcs", "cblol", "lla", "prm", "prime", "lfl", "nlc"})
_BO_STRIP_RE = re.compile(r"/\s*(BO\d|OUTRIGHT)\b.*$", re.I)
OE_PRIMARY_LEAGUES: frozenset[str] = frozenset({
    "LCK", "LPL", "LEC", "LCS", "CBLOL", "LCP", "PRM", "PRMP", "EM", "LCKC",
})
_OE_FRESH_SKIP_LP_HOURS = 6.0
_OE_MAX_DELTA_AGE_HOURS = 168.0
_LP_DELTA_LOOKBACK_HOURS = 48.0
OUTRIGHT_TOURNAMENT_LOOKBACK_DAYS = 90

_OE_LEAGUE_MAP_RULES: tuple[tuple[re.Pattern[str], list[str]], ...] = (
    (re.compile(r"\blck\s*(?:challengers|cl\b|academy)|\blckc\b", re.I), ["LCKC"]),
    (re.compile(r"\bldl\b", re.I), ["LDL"]),
    (re.compile(r"demacia\s*cup|\bdcup\b", re.I), ["DCup"]),
    (re.compile(r"kespa\s*cup", re.I), ["KeSPA Cup"]),
    (re.compile(r"\bnacl\b|north\s+american?\s+challengers", re.I), ["NACL"]),
    (re.compile(r"cblol\s+academy|\bcblola\b", re.I), ["CBLOLA"]),
    (re.compile(r"prime\s+league|\bprmp?\b", re.I), ["PRM", "PRMP"]),
    (re.compile(r"(?:emea|eu)\s+masters|\bem\b", re.I), ["EM"]),
    (re.compile(r"\blfl\b.*(?:div(?:ision)?\s*2)|\blfl2\b", re.I), ["LFL2"]),
    (re.compile(r"\blfl\b", re.I), ["LFL"]),
    (re.compile(r"\bnlc\b", re.I), ["NLC"]),
    (re.compile(r"superliga|\blvp\b", re.I), ["SL"]),
    (re.compile(r"ultraliga", re.I), ["UL"]),
    (re.compile(r"\btcl\b|turkish\s+championship", re.I), ["TCL"]),
    (re.compile(r"arabian\s+league", re.I), ["AL"]),
    (re.compile(r"hitpoint", re.I), ["HPM"]),
    (re.compile(r"\blit\b", re.I), ["LIT"]),
    (re.compile(r"\blplol\b", re.I), ["LPLOL"]),
    (re.compile(r"\bpcs\b|pacific\s+championship", re.I), ["PCS"]),
    (re.compile(r"\bvcs\b|vietnam\s+championship", re.I), ["VCS"]),
    (re.compile(r"\bljl\b|japan\s+league", re.I), ["LJL"]),
    (re.compile(r"worlds|world\s+championship|\bwlds\b", re.I), ["WLDs"]),
    (re.compile(r"\bmsi\b|mid[\s\-]?season\s+invitational", re.I), ["MSI"]),
    (re.compile(r"first\s+stand|\bfst\b", re.I), ["FST"]),
    (re.compile(r"esports\s+world\s+cup|\bewc\b", re.I), ["EWC"]),
    (re.compile(r"\blta\s*(?:north|\bn\b)", re.I), ["LTA N", "LTA"]),
    (re.compile(r"\blta\s*(?:south|\bs\b)", re.I), ["LTA S", "LTA"]),
    (re.compile(r"\blta\b", re.I), ["LTA", "LTA N", "LTA S"]),
    (re.compile(r"\blck\b|champions\s+korea", re.I), ["LCK"]),
    (re.compile(r"\blpl\b|lol\s+pro\s+league", re.I), ["LPL"]),
    (re.compile(r"\blec\b|emea\s+championship", re.I), ["LEC"]),
    (re.compile(r"\blcs\b|championship\s+series", re.I), ["LCS"]),
    (re.compile(r"\bcblol\b", re.I), ["CBLOL"]),
    (re.compile(r"\blcp\b", re.I), ["LCP"]),
)


def map_tournament_to_oe_leagues(tournament: str) -> list[str]:
    clean = _BO_STRIP_RE.sub("", tournament or "").strip()
    if not clean or is_showmatch_tournament(clean):
        return []
    for pat, codes in _OE_LEAGUE_MAP_RULES:
        if pat.search(clean):
            return list(codes)
    return []


def _tournament_tokens(name: str) -> set[str]:
    clean = _BO_STRIP_RE.sub("", name or "").replace("&", " ").lower()
    raw = re.findall(r"[a-z0-9]+", clean)
    out: set[str] = set()
    for tok in raw:
        if tok in _TOURN_STOPWORDS or len(tok) <= 1:
            continue
        if tok.isdigit() or re.fullmatch(r"s\d{1,2}", tok):
            continue
        out.add(tok)
    return out


def _is_subseq_acronym(short: str, full: str) -> bool:
    if not (2 <= len(short) <= 4 and len(full) > len(short) and short[0] == full[0]):
        return False
    it = iter(full)
    return all(ch in it for ch in short)


def _has_acronym_match(toks_a: set[str], toks_b: set[str]) -> bool:
    for a in toks_a:
        for b in toks_b:
            if a != b and (_is_subseq_acronym(a, b) or _is_subseq_acronym(b, a)):
                return True
    return False


def infer_canonical_tournament(
    raybet_tournament: str,
    lp_games: list[GameRecord],
    aliases_a: list[str],
    aliases_b: list[str],
) -> str:
    if not raybet_tournament or not lp_games:
        return ""
    r_toks = _tournament_tokens(raybet_tournament)
    r_intl = r_toks & _INTL_TAGS

    parsed_dates = [dt for g in lp_games if (dt := parse_utc(g.date_utc)) is not None]
    anchor = max(parsed_dates) if parsed_dates else None

    stats: dict[str, dict[str, Any]] = {}
    for g in lp_games:
        t_name = (g.tournament or "").strip()
        if not t_name:
            continue
        if anchor is not None and (dt := parse_utc(g.date_utc)) is not None:
            if (anchor - dt).total_seconds() > 60.0 * 86400.0:
                continue
        is_a = _matches_alias(g.blue_team, aliases_a) or _matches_alias(g.red_team, aliases_a)
        is_b = _matches_alias(g.blue_team, aliases_b) or _matches_alias(g.red_team, aliases_b)
        if not (is_a or is_b):
            continue
        rec = stats.setdefault(t_name, {"a": False, "b": False, "count": 0, "latest": ""})
        rec["a"] = rec["a"] or is_a
        rec["b"] = rec["b"] or is_b
        rec["count"] += 1
        if g.date_utc > rec["latest"]:
            rec["latest"] = g.date_utc

    best_name = ""
    best_key: tuple[int, int, str, int] = (-1, -1, "", -1)
    for cand, rec in stats.items():
        c_toks = _tournament_tokens(cand)
        if r_intl and not (c_toks & _INTL_TAGS) and (c_toks & _REGIONAL_TAGS):
            continue
        overlap = len(r_toks & c_toks)
        acro = _has_acronym_match(r_toks, c_toks)
        shared = bool(rec["a"] and rec["b"])
        if shared:
            if overlap < 1 and not acro:
                continue
        else:
            if overlap < 2 and not (overlap >= 1 and acro):
                continue
        rank_key = (1 if shared else 0, overlap + (1 if acro else 0), rec["latest"], rec["count"])
        if rank_key > best_key:
            best_key = rank_key
            best_name = cand
    return best_name


class LolStatsService:
    """Unified LoL esports historical ingestion, entity resolution, and aggregation service."""

    def __init__(
        self,
        *,
        proxy_url: str | None = None,
        cache_db_path: Path | str | None = None,
        llm_disambiguator: LLMDisambiguator | None = None,
        oe_api_url: str = "",
        oe_api_key: str = "",
        oe_api_timeout_sec: float = 2.5,
    ) -> None:
        self.cache = DiskCache(cache_db_path)
        self.http = RateLimitedHttpClient(cache=self.cache, proxy_url=proxy_url)
        self.leaguepedia = LeaguepediaClient(self.http)
        self.golgg = GolGGClient(self.http)
        self.lolesports = LoLEsportsClient(self.http)
        self.oe_source = OraclesElixirSource(
            oe_api_url=oe_api_url,
            oe_api_key=oe_api_key,
            oe_api_timeout_sec=oe_api_timeout_sec,
        )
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

    def configure_oe_api(
        self,
        *,
        oe_api_url: str = "",
        oe_api_key: str = "",
        oe_api_timeout_sec: float = 2.5,
    ) -> None:
        self.oe_source.configure_api(
            oe_api_url=oe_api_url,
            oe_api_key=oe_api_key,
            oe_api_timeout_sec=oe_api_timeout_sec,
        )

    async def aclose(self) -> None:
        await self.oe_source.aclose()

    def set_llm_disambiguator(self, llm_disambiguator: LLMDisambiguator | None) -> None:
        self.resolver.llm_disambiguator = llm_disambiguator

    @staticmethod
    def _supplement_tournament_games(
        lp_tourn_games: list[GameRecord],
        oe_tourn_games: list[GameRecord],
        target_tournament: str,
    ) -> list[GameRecord]:
        if not oe_tourn_games:
            return lp_tourn_games
        matched_oe = (
            [g for g in oe_tourn_games if _matches_tournament(g.tournament, target_tournament)]
            if target_tournament
            else []
        )
        candidate_oe = matched_oe or oe_tourn_games
        if not lp_tourn_games:
            return list(candidate_oe)
        if any(not (g.blue_bans or g.red_bans) for g in lp_tourn_games):
            return list(lp_tourn_games) + list(candidate_oe)
        return lp_tourn_games

    async def get_match_context(
        self,
        team_a: str,
        team_b: str,
        *,
        tournament: str = "",
        bo_format: str = "BO3",
        match_id: str = "",
        force_refresh: bool = False,
        outright_teams: list[str] | None = None,
        now: datetime | None = None,
    ) -> MatchHistoricalContext:
        if str(bo_format).strip().upper() == "OUTRIGHT":
            ref_now = (now if now.tzinfo else now.replace(tzinfo=timezone.utc)) if now is not None else datetime.now(timezone.utc)
            tourn_query = tournament or team_a
            showmatch = is_showmatch_tournament(tourn_query)
            league_codes = map_tournament_to_oe_leagues(tourn_query)
            sources_used: list[str] = []
            tourn_games: list[GameRecord] = []
            if tourn_query:
                try:
                    tourn_games = await self.leaguepedia.fetch_tournament_games(
                        tourn_query, limit=160, force_refresh=force_refresh
                    )
                except Exception:
                    tourn_games = []

            oe_bundle = await self.oe_source.fetch_match_bundle(
                team_a_aliases=[],
                team_b_aliases=[],
                league_codes=league_codes or None,
                include_players=False,
                include_tournament_games=bool(league_codes),
                include_patch_priors=True,
                tournament_lookback_days=OUTRIGHT_TOURNAMENT_LOOKBACK_DAYS,
                tournament_limit=160,
            )
            oe_tourn_games = oe_bundle["tournament_games"]
            oe_priors = oe_bundle["patch_champion_priors"]
            tourn_games = [
                g
                for g in self._supplement_tournament_games(tourn_games, oe_tourn_games, tourn_query)
                if _is_recent_game(g, ref_now, float(OUTRIGHT_TOURNAMENT_LOOKBACK_DAYS))
            ]
            if any(g.source == "leaguepedia" for g in tourn_games):
                sources_used.append("leaguepedia")

            candidate_teams = list(dict.fromkeys(t.strip() for t in (outright_teams or []) if t and t.strip()))
            if not candidate_teams and oe_tourn_games:
                seen_t: list[str] = []
                for g in oe_tourn_games:
                    for tn in (g.blue_team, g.red_team):
                        if tn and tn not in seen_t:
                            seen_t.append(tn)
                candidate_teams = seen_t[:24]
            team_elo_ratings: dict[str, float] = {}
            if candidate_teams and self.oe_source.api_enabled:
                team_elo_ratings = await self.oe_source.fetch_team_ratings(candidate_teams)

            if oe_bundle["available"] and (
                any(g.source == "oracles_elixir" for g in tourn_games) or oe_priors or team_elo_ratings
            ):
                sources_used.append("oracles_elixir")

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
                oe_patch_prior_counts=oe_priors,
                team_elo_ratings=team_elo_ratings,
                now=ref_now,
            )

        if self.oe_source.needs_teams_refresh():
            try:
                await self.oe_source.refresh_known_teams_cache()
            except Exception:
                pass

        tourn_hint: list[str] = []
        if tournament:
            keyword = tournament.split("/")[0].strip()
            is_prime_league = "prime league" in keyword.lower()
            if "caster" in keyword.lower():
                keyword = "Caster"
            elif is_prime_league:
                keyword = "Prime League"
            try:
                tourn_hint = await self.leaguepedia.fetch_tournament_teams(keyword)
                if not tourn_hint and is_prime_league:
                    prm_kw = "PRM 2nd Division" if "2nd division" in tournament.lower() else "PRM"
                    tourn_hint = await self.leaguepedia.fetch_tournament_teams(prm_kw)
            except Exception:
                tourn_hint = []

        res_a, res_b = await asyncio.gather(
            self.resolver.resolve_team(team_a, tournament=tournament, tournament_teams_hint=tourn_hint),
            self.resolver.resolve_team(team_b, tournament=tournament, tournament_teams_hint=tourn_hint),
        )

        aliases_a = list(
            dict.fromkeys(
                n
                for n in (
                    res_a.canonical_name,
                    res_a.raw_name,
                    res_a.leaguepedia_page,
                    res_a.gol_team_name,
                    *res_a.leaguepedia_aliases,
                )
                if n
            )
        )
        aliases_b = list(
            dict.fromkeys(
                n
                for n in (
                    res_b.canonical_name,
                    res_b.raw_name,
                    res_b.leaguepedia_page,
                    res_b.gol_team_name,
                    *res_b.leaguepedia_aliases,
                )
                if n
            )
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
        league_codes = map_tournament_to_oe_leagues(tournament)
        showmatch = is_showmatch_tournament(tournament) or res_a.is_showmatch_or_amateur or res_b.is_showmatch_or_amateur
        ref_now = (now if now.tzinfo else now.replace(tzinfo=timezone.utc)) if now is not None else datetime.now(timezone.utc)

        sources_used: list[str] = []
        lp_games: list[GameRecord] = []
        lp_players: list[PlayerGameStat] = []
        tourn_games: list[GameRecord] = []
        gol_a: GolTeamSummary | None = None
        gol_b: GolTeamSummary | None = None

        async def _safe_lp_games(limit: int = 120) -> list[GameRecord]:
            try:
                return await self.leaguepedia.fetch_games_for_teams(query_names, limit=limit, force_refresh=force_refresh)
            except Exception:
                return []

        async def _safe_lp_players(limit: int = 300) -> list[PlayerGameStat]:
            try:
                return await self.leaguepedia.fetch_players_for_teams(query_names, limit=limit, force_refresh=force_refresh)
            except Exception:
                return []

        async def _safe_lp_tourn(limit: int = 160) -> list[GameRecord]:
            if not tournament:
                return []
            try:
                return await self.leaguepedia.fetch_tournament_games(tournament, limit=limit, force_refresh=force_refresh)
            except Exception:
                return []

        def _fetch_oe_bundle() -> Any:
            return self.oe_source.fetch_match_bundle(
                team_a_aliases=aliases_a,
                team_b_aliases=aliases_b,
                league_codes=league_codes or None,
                include_players=True,
                include_tournament_games=bool(league_codes),
                include_patch_priors=True,
                limit_per_team=60,
                tournament_limit=160,
            )

        use_oe_primary = (
            self.oe_source.api_enabled
            and not showmatch
            and bool(OE_PRIMARY_LEAGUES.intersection(league_codes))
        )
        used_oe_primary_skip = False

        if use_oe_primary:
            oe_bundle = await _fetch_oe_bundle()
            oe_games_a = oe_bundle["team_a_games"]
            oe_games_b = oe_bundle["team_b_games"]
            oe_tourn_games = oe_bundle["tournament_games"]
            as_of_raw = str(oe_bundle.get("data_as_of") or (oe_bundle.get("sync_meta") or {}).get("data_as_of") or "").strip()
            synced_raw = str(
                oe_bundle.get("last_synced_at")
                or (oe_bundle.get("sync_meta") or {}).get("last_synced_at")
                or as_of_raw
            ).strip()
            as_of_dt = parse_utc(as_of_raw)
            synced_dt = parse_utc(synced_raw)
            sync_age_hours = ((ref_now - synced_dt).total_seconds() / 3600.0) if synced_dt is not None else None
            latest_a_dt = max((dt for g in oe_games_a if (dt := parse_utc(g.date_utc)) is not None), default=None)
            latest_b_dt = max((dt for g in oe_games_b if (dt := parse_utc(g.date_utc)) is not None), default=None)
            team_anchor_dt = (
                min(latest_a_dt, latest_b_dt)
                if (latest_a_dt is not None and latest_b_dt is not None)
                else (latest_a_dt or latest_b_dt or as_of_dt)
            )
            team_age_hours = ((ref_now - team_anchor_dt).total_seconds() / 3600.0) if team_anchor_dt is not None else None
            oe_primary_ok = (
                bool(oe_bundle.get("available"))
                and oe_bundle.get("source") == "oe_api"
                and len(oe_games_a) >= 5
                and len(oe_games_b) >= 5
                and sync_age_hours is not None
                and sync_age_hours <= _OE_MAX_DELTA_AGE_HOURS
                and team_anchor_dt is not None
            )
            if oe_primary_ok:
                used_oe_primary_skip = True
                need_lp_delta = (
                    team_age_hours is None
                    or team_age_hours > _OE_FRESH_SKIP_LP_HOURS
                    or not oe_tourn_games
                )
                if need_lp_delta:
                    delta_games, delta_players = await asyncio.gather(
                        _safe_lp_games(limit=15),
                        _safe_lp_players(limit=60),
                    )
                    cutoff_dt = team_anchor_dt - timedelta(hours=_LP_DELTA_LOOKBACK_HOURS)
                    kept_ids: set[str] = set()
                    for g in delta_games:
                        g_dt = parse_utc(g.date_utc)
                        if g_dt is None or g_dt >= cutoff_dt:
                            lp_games.append(g)
                            if g.game_id:
                                kept_ids.add(g.game_id)
                    lp_players = [p for p in delta_players if not p.game_id or p.game_id in kept_ids]
                    if not oe_tourn_games:
                        tourn_games = await _safe_lp_tourn(limit=160)
            else:
                lp_games, lp_players, tourn_games, gol_a, gol_b = await asyncio.gather(
                    _safe_lp_games(limit=120),
                    _safe_lp_players(limit=300),
                    _safe_lp_tourn(limit=160),
                    self._fetch_gol_safe(res_a),
                    self._fetch_gol_safe(res_b),
                )
        else:
            lp_games, lp_players, tourn_games, oe_bundle, gol_a, gol_b = await asyncio.gather(
                _safe_lp_games(limit=120),
                _safe_lp_players(limit=300),
                _safe_lp_tourn(limit=160),
                _fetch_oe_bundle(),
                self._fetch_gol_safe(res_a),
                self._fetch_gol_safe(res_b),
            )

        if lp_games:
            lp_games = attach_players_to_games(lp_games, lp_players)
            sources_used.append("leaguepedia")

        oe_games_a = oe_bundle["team_a_games"]
        oe_games_b = oe_bundle["team_b_games"]
        oe_tourn_games = oe_bundle["tournament_games"]
        oe_priors = oe_bundle["patch_champion_priors"]

        combined_for_infer = lp_games + oe_games_a + oe_games_b
        canonical_tournament = ""
        if tournament:
            if not tourn_games and combined_for_infer:
                inferred = infer_canonical_tournament(tournament, combined_for_infer, aliases_a, aliases_b)
                if inferred:
                    canonical_tournament = inferred
                    if lp_games and not (used_oe_primary_skip and oe_tourn_games):
                        try:
                            tourn_games = await self.leaguepedia.fetch_tournament_games(
                                inferred, limit=160, force_refresh=force_refresh
                            )
                        except Exception:
                            tourn_games = []
                    if not tourn_games and not (used_oe_primary_skip and oe_tourn_games):
                        tourn_games = [g for g in combined_for_infer if _matches_tournament(g.tournament, inferred)]
            if tourn_games and any(g.source == "leaguepedia" for g in tourn_games) and "leaguepedia" not in sources_used:
                sources_used.append("leaguepedia")
            tourn_games = self._supplement_tournament_games(
                tourn_games,
                oe_tourn_games,
                canonical_tournament or tournament,
            )

        if oe_bundle["available"] and (oe_games_a or oe_games_b or oe_tourn_games or oe_priors):
            sources_used.append("oracles_elixir")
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
            canonical_tournament=canonical_tournament,
            oe_patch_prior_counts=oe_priors,
            team_a_rating=oe_bundle.get("team_a_rating"),
            team_b_rating=oe_bundle.get("team_b_rating"),
            now=now,
        )

    async def _fetch_gol_safe(self, res: EntityResolutionResult) -> GolTeamSummary | None:
        if not res.gol_team_id:
            return None
        try:
            return await self.golgg.fetch_team_summary(res.gol_team_id, team_name=res.gol_team_name or res.canonical_name)
        except Exception:
            return None

    async def get_historical_games_for_backtest(
        self,
        limit: int = 80,
        *,
        leagues: list[str] | None = None,
    ) -> list[GameRecord]:
        oe_games = await self.oe_source.iter_all_games(
            limit=limit,
            leagues=leagues,
            include_players=False,
        )
        deduped: dict[str, GameRecord] = {g.game_id: g for g in oe_games}

        if len(deduped) < limit:
            try:
                lp_recent = await self.leaguepedia.fetch_recent_games(limit=min(limit, 500))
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

        oe_health = await self.oe_source.check_api_health()
        oe_ok = bool(oe_health.get("ok"))
        oe_configured = bool(oe_health.get("configured"))
        oe_label = str(oe_health.get("label") or self.oe_source.last_status)
        latency_ms = int((time.monotonic() - t0) * 1000)

        if oe_configured:
            if oe_ok and (lp_ok or gol_ok or riot_ok):
                status = "healthy"
            elif lp_ok or gol_ok or riot_ok or oe_ok:
                status = "degraded"
            else:
                status = "offline"
        else:
            if (lp_ok and (gol_ok or riot_ok or oe_ok)) or (oe_ok and (gol_ok or riot_ok)):
                status = "healthy"
            elif lp_ok or gol_ok or riot_ok or oe_ok:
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
                "oracles_elixir": oe_label,
            },
            "message": (
                f"Leaguepedia={lp_lbl}, "
                f"Gol.gg={gol_lbl}, "
                f"LoLEsports={riot_lbl}, "
                f"OE={oe_label}"
            ),
        }
