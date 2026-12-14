from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend.providers.lol_stats import (
    DiskCache,
    EntityResolutionResult,
    GameRecord,
    GolTeamSummary,
    LolStatsService,
    PlayerGameStat,
    RateLimitedHttpClient,
    TeamEntityResolver,
    aggregate_team_stats,
    build_match_historical_context,
    make_acronym,
    score_candidate,
)
from backend.providers.lol_stats.sources.golgg import GolGGClient
from backend.providers.lol_stats.sources.leaguepedia import LeaguepediaClient
from backend.providers.lol_stats.sources.oracles_elixir import OraclesElixirSource


class _StubLeaguepedia(LeaguepediaClient):
    async def search_team_redirects(self, patterns):
        return []

    async def search_teams_directory(self, patterns):
        return []


class _StubGolGG(GolGGClient):
    async def list_teams(self, season: str = "S16", split: str = "ALL"):
        return [
            {"gol_team_id": "2846", "name": "The Bandits", "href": ""},
            {"gol_team_id": "2901", "name": "Babos Gaming", "href": ""},
        ]


def test_acronym_and_scoring():
    assert make_acronym("Gaozi Black Sword") == "GBS"
    assert make_acronym("WE Gold") == "WEG"
    assert score_candidate("GBS", "Gaozi Black Sword", "LOL Caster and Host Championship") >= 0.90
    assert score_candidate("TBP", "The Bandits Prime", "Prime League 2nd Division") >= 0.90
    assert score_candidate("OIG", "OIG (LCC Team)", "LOL Caster and Host Championship") > 0.85


@pytest.mark.asyncio
async def test_entity_resolver_curated_and_llm_fallback(tmp_path: Path):
    cache = DiskCache(tmp_path / "cache.db")
    http = RateLimitedHttpClient(cache=cache)
    oe = OraclesElixirSource(http, csv_dir=tmp_path / "oe")

    async def fake_llm(raw: str, tournament: str, candidates: list[str]) -> str | None:
        if raw == "Mystery Squad" and "Alpha Gaming" in candidates:
            return "Alpha Gaming"
        return None

    resolver = TeamEntityResolver(
        leaguepedia=_StubLeaguepedia(http),
        golgg=_StubGolGG(http),
        oe_source=oe,
        llm_disambiguator=fake_llm,
    )

    res_weg = await resolver.resolve_team("WEG", tournament="LOL Caster and Host Championship/BO3")
    assert res_weg.canonical_name == "WE Gold"
    assert res_weg.method == "exact_alias"
    assert res_weg.is_showmatch_or_amateur is True

    res_tbp = await resolver.resolve_team("The Bandits Prime", tournament="Prime League 2nd Division Fall Playoffs/BO5")
    assert res_tbp.canonical_name == "The Bandits Prime"
    assert res_tbp.gol_team_id == "2846"
    assert res_tbp.is_showmatch_or_amateur is False

    res_unknown = await resolver.resolve_team("CompletelyUnknown999", tournament="Showmatch Cup")
    assert res_unknown.method == "unresolved"
    assert res_unknown.is_low_data is True


def test_oracles_elixir_csv_indexer(tmp_path: Path):
    oe_dir = tmp_path / "oe"
    oe_dir.mkdir()
    csv_path = oe_dir / "sample_2026.csv"
    csv_path.write_text(
        "\n".join(
            [
                "gameid,league,split,date,patch,position,side,teamname,playername,champion,result,gamelength,kills,deaths,assists,teamkills,total cs,totalgold,damagetochampions,killsat10,golddiffat15,firstblood,firsttower,firstdragon",
                "G1,LEC,Summer,2026-11-01,26.22,top,Blue,Team Alpha,TopA,Renekton,1,1800,4,1,5,18,240,12000,19000,,,,,",
                "G1,LEC,Summer,2026-11-01,26.22,sup,Blue,Team Alpha,SupA,Rell,1,1800,2,2,14,18,35,8500,5000,,,,,",
                "G1,LEC,Summer,2026-11-01,26.22,team,Blue,Team Alpha,,,1,1800,18,10,40,18,,,,3,2100,1,1,1",
                "G1,LEC,Summer,2026-11-01,26.22,mid,Red,Team Beta,MidB,Syndra,0,1800,6,3,3,10,270,13000,24000,,,,,",
                "G1,LEC,Summer,2026-11-01,26.22,sup,Red,Team Beta,SupB,Nautilus,0,1800,1,5,7,10,30,7200,4100,,,,,",
                "G1,LEC,Summer,2026-11-01,26.22,team,Red,Team Beta,,,0,1800,10,18,22,10,,,,1,-2100,0,0,0",
            ]
        ),
        encoding="utf-8",
    )
    http = RateLimitedHttpClient(cache=DiskCache(tmp_path / "c.db"))
    oe = OraclesElixirSource(http, csv_dir=oe_dir)
    loaded = oe.load_local_csvs()
    assert loaded == 1
    games = oe.get_games_for_team("Team Alpha")
    assert len(games) == 1
    g = games[0]
    assert g.winner_side == "blue"
    assert g.kills_at_10_blue == 3
    assert g.kills_at_10_red == 1
    assert g.first_blood_side == "blue"
    assert len(g.players) == 4


def test_aggregator_builds_complete_context():
    now = datetime(2026, 12, 9, 0, 0, tzinfo=timezone.utc)
    res_a = EntityResolutionResult(
        raw_name="OIG",
        canonical_name="OIG (LCC Team)",
        leaguepedia_page="OIG (LCC Team)",
        leaguepedia_aliases=["OIG (LCC Team)", "OIG"],
        confidence=0.98,
        method="exact_alias",
        is_low_data=True,
        is_showmatch_or_amateur=True,
    )
    res_b = EntityResolutionResult(
        raw_name="WEG",
        canonical_name="WE Gold",
        leaguepedia_page="WE Gold",
        leaguepedia_aliases=["WE Gold", "WEG"],
        confidence=0.98,
        method="exact_alias",
        is_low_data=True,
        is_showmatch_or_amateur=True,
    )
    games = [
        GameRecord(
            game_id="G1",
            source="leaguepedia",
            tournament="LoL Caster & Host Championship 2026",
            date_utc="2026-12-08 11:00:00",
            blue_team="WE Gold",
            red_team="OIG (LCC Team)",
            winner_side="blue",
            blue_kills=21,
            red_kills=11,
            duration_min=32.0,
        ),
        GameRecord(
            game_id="G2",
            source="leaguepedia",
            tournament="LoL Caster & Host Championship 2026",
            date_utc="2026-12-07 10:00:00",
            blue_team="OIG (LCC Team)",
            red_team="PIG (LCC Team)",
            winner_side="blue",
            blue_kills=15,
            red_kills=8,
            duration_min=29.5,
        ),
    ]
    players = [
        PlayerGameStat(game_id="G1", player_name="xiye", team="WE Gold", role="MID", side="blue", kills=9, deaths=2, assists=8, won=True),
        PlayerGameStat(game_id="G1", player_name="11", team="WE Gold", role="SUPPORT", side="blue", kills=2, deaths=2, assists=14, won=True),
        PlayerGameStat(game_id="G1", player_name="SupO", team="OIG (LCC Team)", role="SUPPORT", side="red", kills=1, deaths=6, assists=7, won=False),
    ]
    ctx = build_match_historical_context(
        match_id="m_1",
        tournament="LOL Caster and Host Championship",
        bo_format="BO3",
        res_a=res_a,
        res_b=res_b,
        games_a=games,
        games_b=games,
        players_a=players,
        players_b=players,
        gol_a=None,
        gol_b=GolTeamSummary(team_name="WE Gold", gol_team_id="99", games_played=0),
        sources_used=["leaguepedia"],
    )
    api_payload = ctx.to_api_historical_stats()
    assert ctx.h2h.total_games == 1
    assert ctx.team_b.support_avg_kills == pytest.approx(2.0)
    assert ctx.team_b.max_player_kills_avg == pytest.approx(9.0)
    assert ctx.is_low_data_warning is True
    assert sum(b.prob_pct for b in ctx.kill_distribution) == pytest.approx(100.0, abs=0.4)
    assert "team_comparison" in api_payload
    assert "player_props" in api_payload


@pytest.mark.asyncio
async def test_leaguepedia_ttls_and_healthcheck_reuse_and_error_codes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.providers.lol_stats.service import LolStatsService
    from backend.providers.lol_stats.sources.leaguepedia import (
        TTL_MATCH_STATS_SEC,
        TTL_TEAM_ALIAS_SEC,
        TTL_TOURNAMENT_TEAMS_SEC,
    )

    assert TTL_MATCH_STATS_SEC == 6 * 3600
    assert TTL_TOURNAMENT_TEAMS_SEC == 12 * 3600
    assert TTL_TEAM_ALIAS_SEC == 3 * 86400

    svc = LolStatsService(cache_db_path=tmp_path / "cache.db", oe_csv_dir=tmp_path / "missing_oe")
    recorded_ttls: dict[str, int] = {}

    async def fake_cargo_query(**kwargs):
        recorded_ttls[kwargs["tables"]] = int(kwargs["ttl_sec"])
        return []

    monkeypatch.setattr(svc.leaguepedia, "cargo_query", fake_cargo_query)
    await svc.leaguepedia.fetch_games_for_teams(["T1"])
    await svc.leaguepedia.fetch_players_for_teams(["T1"])
    await svc.leaguepedia.fetch_tournament_teams("LCK")
    await svc.leaguepedia.search_team_redirects(["T1"])
    await svc.leaguepedia.search_teams_directory(["T1"])

    assert recorded_ttls["ScoreboardGames"] == 12 * 3600  # overwritten by fetch_tournament_teams
    assert recorded_ttls["ScoreboardPlayers"] == 6 * 3600
    assert recorded_ttls["TeamRedirects"] == 3 * 86400
    assert recorded_ttls["Teams"] == 3 * 86400

    # Verify check_health surfaces exact error code when Leaguepedia fails and no cache exists
    async def fail_lp(**_kwargs):
        raise RuntimeError("HTTP fetch failed for https://lol.fandom.com/api.php: Client error '403 Forbidden'")

    async def ok_gol():
        return [{"name": "T1"}]

    async def ok_riot():
        return [{"id": "lck"}]

    monkeypatch.setattr(svc.leaguepedia, "cargo_query", fail_lp)
    monkeypatch.setattr(svc.golgg, "list_teams", ok_gol)
    monkeypatch.setattr(svc.lolesports, "get_leagues", ok_riot)

    res_err = await svc.check_health()
    assert res_err["status"] == "degraded"
    assert "Leaguepedia=ERR(403)" in res_err["message"]
    assert res_err["sources"]["leaguepedia"] == "error:403"

    # Once a valid leaguepedia cache entry exists, check_health(force_ping=False) reuses OK without pinging
    svc.cache.set("leaguepedia", "sample_query", [{"GameId": "G1"}], ttl_sec=3600)
    res_cached_ok = await svc.check_health(force_ping=False)
    assert res_cached_ok["status"] == "healthy"
    assert "Leaguepedia=OK" in res_cached_ok["message"]

    # force_ping=True bypasses cache reuse and surfaces live error code (e.g. ratelimited)
    async def fail_rl(**_kwargs):
        raise RuntimeError("Leaguepedia Cargo error: {'code': 'ratelimited'}")

    monkeypatch.setattr(svc.leaguepedia, "cargo_query", fail_rl)
    res_forced = await svc.check_health(force_ping=True)
    assert res_forced["status"] == "degraded"
    assert "Leaguepedia=ERR(ratelimited)" in res_forced["message"]


@pytest.mark.asyncio
async def test_entity_resolver_blocks_disbanded_or_foreign_short_tags_and_strips_aka(tmp_path: Path) -> None:
    from backend.providers.lol_stats.entity_resolver import normalize_name, strip_org_suffixes

    assert normalize_name("Phong Vũ Buffalo") == "phong vu buffalo"
    assert strip_org_suffixes(normalize_name("Kanji Esports AKA")) == "kanji"

    class _Match38486291Leaguepedia(LeaguepediaClient):
        def __init__(self, http_client: RateLimitedHttpClient, *, pvb_disbanded: str = "Yes", pvb_region: str = "Vietnam") -> None:
            super().__init__(http_client)
            self.pvb_disbanded = pvb_disbanded
            self.pvb_region = pvb_region

        async def search_team_redirects(self, patterns):
            joined = " ".join(patterns).lower()
            if "pvb" in joined:
                return [{"AllName": "PVB", "OtherName": "PVB", "PageName": "Phong Vũ Buffalo"}]
            if "g2" in joined:
                return [{"AllName": "G2", "OtherName": "G2", "PageName": "G2 Esports"}]
            return []

        async def search_teams_directory(self, patterns):
            joined = " ".join(patterns).lower()
            rows = []
            if "pvb" in joined or "phong" in joined:
                rows.append({
                    "Name": "Phong Vũ Buffalo",
                    "Short": "PVB",
                    "OverviewPage": "Phong Vũ Buffalo",
                    "Region": self.pvb_region,
                    "IsDisbanded": self.pvb_disbanded,
                })
            if "kanji" in joined:
                rows.append({
                    "Name": "Kanji Esports",
                    "Short": "KNJ",
                    "OverviewPage": "Kanji Esports",
                    "Region": "Europe",
                    "IsDisbanded": "No",
                })
            if "g2" in joined:
                rows.append({
                    "Name": "G2 Esports",
                    "Short": "G2",
                    "OverviewPage": "G2 Esports",
                    "Region": "Europe",
                    "IsDisbanded": "No",
                })
            return rows

    cache = DiskCache(tmp_path / "cache_38486291.db")
    http = RateLimitedHttpClient(cache=cache)
    oe = OraclesElixirSource(http, csv_dir=tmp_path / "missing_oe")
    prm = "Prime League 2nd Division Fall Relegation"

    # 1. Disbanded + VCS/Vietnam PvB must NOT short-circuit or fuzzy-match in Prime League
    res_disbanded = TeamEntityResolver(_Match38486291Leaguepedia(http, pvb_disbanded="Yes", pvb_region="Vietnam"), _StubGolGG(http), oe)
    pvb_res = await res_disbanded.resolve_team("PvB", tournament=prm, tournament_teams_hint=["DKB XPERION NXT", "Kanji Esports"])
    assert pvb_res.canonical_name == "PvB" and pvb_res.method == "unresolved" and pvb_res.leaguepedia_page is None

    # 2. Active foreign-region short tag (Region=Vietnam, IsDisbanded=No) is also blocked in Prime League
    res_foreign = TeamEntityResolver(_Match38486291Leaguepedia(http, pvb_disbanded="No", pvb_region="Vietnam"), _StubGolGG(http), oe)
    pvb_foreign = await res_foreign.resolve_team("PvB", tournament=prm, tournament_teams_hint=["Kanji Esports"])
    assert pvb_foreign.method == "unresolved" and pvb_foreign.leaguepedia_page is None

    # 3. Same-region active short tag or explicitly confirmed tournament_teams_hint still resolves
    lec_g2 = await res_disbanded.resolve_team("G2", tournament="LEC 2026 Summer")
    assert lec_g2.canonical_name == "G2 Esports" and lec_g2.method in {"exact_alias", "leaguepedia_redirect"}
    hinted_pvb = await res_disbanded.resolve_team("PvB", tournament=prm, tournament_teams_hint=["Phong Vũ Buffalo"])
    assert hinted_pvb.canonical_name == "Phong Vũ Buffalo" and hinted_pvb.method == "leaguepedia_redirect"

    # 4. Kanji Esports AKA strips "aka" and resolves to Kanji Esports even without tournament_teams_hint
    kanji_res = await res_disbanded.resolve_team("Kanji Esports AKA", tournament=prm)
    assert kanji_res.canonical_name == "Kanji Esports" and kanji_res.leaguepedia_page == "Kanji Esports" and kanji_res.confidence >= 0.90

    # 5. Exact TeamRedirects match beyond top-8 LIKE hits still triggers Teams directory disbanded/foreign check
    class _CrowdedRedirectsLeaguepedia(_Match38486291Leaguepedia):
        async def search_team_redirects(self, patterns):
            noise = [{"AllName": f"BvP Clone {i}", "OtherName": "", "PageName": f"BvP Clone {i}"} for i in range(10)]
            return [*noise, {"AllName": "BvP", "OtherName": "BvP", "PageName": "Bilibili Vici Phoenix"}]

        async def search_teams_directory(self, patterns):
            rows = await super().search_teams_directory(patterns)
            if any("bilibili vici phoenix" in p.lower() for p in patterns):
                rows.append({
                    "Name": "Bilibili Vici Phoenix",
                    "Short": "BvP",
                    "OverviewPage": "Bilibili Vici Phoenix",
                    "Region": "China",
                    "IsDisbanded": "Yes",
                })
            return rows

    res_crowded = TeamEntityResolver(_CrowdedRedirectsLeaguepedia(http), _StubGolGG(http), oe)
    bvp_res = await res_crowded.resolve_team("BvP", tournament=prm, tournament_teams_hint=["Kanji Esports"])
    assert bvp_res.method == "unresolved" and bvp_res.leaguepedia_page is None
