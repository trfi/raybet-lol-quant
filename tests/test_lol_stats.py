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
