from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend.config import Settings, get_config_store
from backend.engine import backtest as backtest_mod
from backend.providers.lol_stats import (
    DiskCache,
    EntityResolutionResult,
    GameRecord,
    LolStatsService,
    OE_PRIMARY_LEAGUES,
    PlayerGameStat,
    RateLimitedHttpClient,
    TeamEntityResolver,
    TeamRatingSummary,
    aggregate_team_stats,
    build_champion_meta,
    build_match_historical_context,
    canonical_patch_prefix,
    map_tournament_to_oe_leagues,
    normalize_name,
    patch_prefix,
)
from backend.providers.lol_stats.sources.golgg import GolGGClient
from backend.providers.lol_stats.sources.leaguepedia import LeaguepediaClient
from backend.providers.lol_stats.sources.oracles_elixir import OraclesElixirSource, classify_oe_tier
from backend.providers.lol_stats.tournament_meta import parse_patch_tuple, stage_game_weight
from backend.proxy_pool import ProxyPoolManager, get_proxy_pool
from backend.scheduler.adapters import clear_lol_stats_service_cache, get_lol_stats_service


GOLDEN_PATH = Path(__file__).resolve().parent / "fixtures" / "oe_contract_golden.json"


def _load_golden() -> dict[str, Any]:
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))


def test_golden_contract_parity() -> None:
    golden = _load_golden()
    assert golden["version"] == 2

    for case in golden["normalize_name"]:
        assert normalize_name(case["input"]) == case["expected"], f"normalize_name mismatch for {case['input']!r}"
    assert normalize_name("小爬虫") != normalize_name("我超威")
    assert normalize_name("小爬虫") != ""

    for case in golden["canonical_patch_prefix"]:
        assert canonical_patch_prefix(case["input"]) == case["expected"], f"patch mismatch for {case['input']!r}"
        assert patch_prefix(case["input"]) == case["expected"]
    assert parse_patch_tuple("16.04") == (26, 4)
    assert parse_patch_tuple("25.S1.2") == (25, 2)
    assert parse_patch_tuple("14.24") == (14, 24)

    player = PlayerGameStat.model_validate(golden["raybet_player_stat_dto"])
    assert player.player_name == "Faker"
    assert player.won is True
    assert player.dpm == pytest.approx(904.6)
    assert player.damage_share == pytest.approx(0.312)
    assert player.cspm == pytest.approx(9.48)
    assert player.vision_score == pytest.approx(34.0)
    assert player.kills_at_10 == 1
    assert player.gold_diff_at_15 == 620

    rating = TeamRatingSummary.model_validate(golden["team_rating_summary_dto"])
    assert rating.team_norm == "t1"
    assert rating.global_elo == pytest.approx(1642.5)
    assert rating.global_rd == pytest.approx(64.2)
    assert rating.games_rated == 42
    assert rating.win_rate_ahead_15 == pytest.approx(0.84)
    assert rating.avg_elemental_drakes == pytest.approx(2.6)
    assert rating.avg_elders == pytest.approx(0.15)

    dtos = golden["raybet_game_record_dtos"]
    assert len(dtos) >= 2
    g0 = GameRecord.model_validate(dtos[0])
    assert g0.first_baron_side == "blue"
    assert g0.first_herald_side == "blue"
    assert g0.first_midtower_side == "blue"
    assert g0.first_to_three_towers_side == "blue"
    assert g0.blue_inhibitors == 2 and g0.red_inhibitors == 0
    assert g0.blue_elemental_drakes == 3 and g0.blue_elders == 1
    assert g0.blue_void_grubs == 4 and g0.blue_turret_plates == 7
    assert g0.kills_at_10_blue == 3 and g0.deaths_at_10_blue == 1 and g0.gold_diff_at_10_blue == 920
    assert g0.kills_at_15_blue == 6 and g0.deaths_at_15_red == 6 and g0.xp_diff_at_15_blue == 1420 and g0.cs_diff_at_15_blue == 18
    assert g0.riot_platform_game_id == "LOLTMNT01_194821"
    assert len(g0.players) == 1
    assert g0.players[0].gold_diff_at_15 == 620

    g1 = GameRecord.model_validate(dtos[1])
    assert g1.kills_at_10_blue is None
    assert g1.blue_inhibitors is None and g1.blue_elemental_drakes is None and g1.blue_elders is None
    assert g1.blue_void_grubs is None and g1.blue_turret_plates is None and g1.gold_diff_at_10_blue is None
    assert g1.kills_at_15_blue is None and g1.xp_diff_at_15_blue is None and g1.cs_diff_at_15_blue is None
    assert g1.riot_platform_game_id is None
    assert g1.first_baron_side == "unknown"
    assert g1.first_herald_side == "unknown"
    assert g1.first_midtower_side == "unknown"
    assert g1.first_to_three_towers_side == "unknown"
    assert g1.players == []
    assert len(g1.blue_bans) == 4


def test_oe_league_mapping_and_tier_classification() -> None:
    assert map_tournament_to_oe_leagues("Prime League 2nd Division Fall Playoffs/BO5") == ["PRM", "PRMP"]
    assert map_tournament_to_oe_leagues("World Championship 2026 Play-In") == ["WLDs"]
    assert map_tournament_to_oe_leagues("LCK Challengers League 2026 Spring") == ["LCKC"]
    assert map_tournament_to_oe_leagues("EMEA Masters 2026 Summer") == ["EM"]
    assert map_tournament_to_oe_leagues("LCK 2026 Split 1/BO3") == ["LCK"]
    assert map_tournament_to_oe_leagues("LPL 2026 Split 1") == ["LPL"]
    assert map_tournament_to_oe_leagues("LEC 2026 Winter") == ["LEC"]
    assert map_tournament_to_oe_leagues("LCS 2026 Spring") == ["LCS"]
    assert map_tournament_to_oe_leagues("CBLOL 2026 Split 1") == ["CBLOL"]
    assert map_tournament_to_oe_leagues("LCP 2026 Season") == ["LCP"]
    assert map_tournament_to_oe_leagues("MSI 2026") == ["MSI"]
    assert map_tournament_to_oe_leagues("First Stand 2026") == ["FST"]
    assert map_tournament_to_oe_leagues("Esports World Cup 2026") == ["EWC"]
    assert map_tournament_to_oe_leagues("LOL Caster and Host Championship") == []

    for lg in ("LCK", "LPL", "LEC", "LCS", "CBLOL", "LTA", "LTA N", "LTA S", "LCP", "WLDs", "MSI", "FST", "EWC"):
        assert classify_oe_tier(lg) == 1
    assert classify_oe_tier("PRM") == 2
    assert classify_oe_tier("LCKC") == 2
    assert classify_oe_tier("Showmatch Cup") == 3


def test_local_csv_reader_upgrades(tmp_path: Path) -> None:
    oe_dir = tmp_path / "oe"
    oe_dir.mkdir()
    csv_path = oe_dir / "2026_sample.csv"
    csv_path.write_text(
        "\n".join(
            [
                "gameid,league,year,split,playoffs,date,patch,position,side,teamname,playername,champion,result,gamelength,kills,deaths,assists,teamkills,total cs,totalgold,damagetochampions,killsat10,golddiffat15,firstblood,firsttower,firstdragon,firstbaron,ban1,ban2,ban3,ban4,ban5,pick1,pick2,pick3,pick4,pick5",
                "LOLTMNT01_555,LCP,2026,Split 1,1,2026-03-10 10:00:00,16.04,mid,Blue,Đà Nẵng Esports,MidA,Azir,1,1860,6,1,8,19,290,14100,26000,,,,,,,,,,,,,,,,",
                "LOLTMNT01_555,LCP,2026,Split 1,1,2026-03-10 10:00:00,16.04,team,Blue,Đà Nẵng Esports,,,1,1860,19,9,45,19,,61500,,4,1900,1,1,0,1,Skarner,Ashe,,Ziggs,NA,Rumble,Vi,Azir,Varus,Nautilus",
                "LOLTMNT01_555,LCP,2026,Split 1,1,2026-03-10 10:00:00,16.04,mid,Red,Gen.G Esports,Chovy,Orianna,0,1860,3,4,4,9,280,12100,19000,,,,,,,,,,,,,,,,",
                "LOLTMNT01_555,LCP,2026,Split 1,1,2026-03-10 10:00:00,16.04,team,Red,Gen.G Esports,,,0,1860,9,19,20,9,,53200,,1,-1900,0,0,1,0,Yone,Aurora,Jax,Poppy,Alistar,,,,,",
            ]
        ),
        encoding="utf-8",
    )
    oe = OraclesElixirSource(RateLimitedHttpClient(cache=DiskCache(tmp_path / "c.db")), csv_dir=oe_dir)
    assert oe.load_local_csvs() == 1
    games = oe.get_games_for_team("Da Nang Esports")
    assert len(games) == 1
    g = games[0]
    assert g.tier == 1
    assert g.patch == "26.4"
    assert g.tournament == "LCP 2026 Split 1 Playoffs"
    assert g.blue_gold == 61500
    assert g.red_gold == 53200
    assert g.first_baron_side == "blue"
    assert g.blue_bans == ["Skarner", "Ashe", "Ziggs"]
    assert g.red_bans == ["Yone", "Aurora", "Jax", "Poppy", "Alistar"]
    assert g.blue_picks == ["Rumble", "Vi", "Azir", "Varus", "Nautilus"]
    assert g.red_picks == ["Orianna"]
    assert g.riot_platform_game_id == "LOLTMNT01_555"


@pytest.mark.asyncio
async def test_proxy_enabled_direct_bypass_and_no_proxy_pool_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = get_config_store()
    monkeypatch.setattr(store.settings, "proxy_enabled", True)
    monkeypatch.setattr(store.settings, "proxy_url", "http://demo:secret@192.0.2.10:8080")
    pool = get_proxy_pool()
    pool.sync_proxies(["http://demo:secret@192.0.2.10:8080"])
    pool.reset()

    report_failure_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        ProxyPoolManager,
        "report_failure",
        lambda self, p, reason="": report_failure_calls.append((p, reason)),
    )

    init_kwargs: list[dict[str, Any]] = []
    golden = _load_golden()
    real_async_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("X-API-Key") == "secret-key"
        if request.url.path == "/api/v1/raybet/match-bundle":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": {
                        "team_a_games": [golden["raybet_game_record_dtos"][0]],
                        "team_b_games": [],
                        "tournament_games": [],
                        "resolved_patch": "26.5",
                        "patch_champion_priors": None,
                    },
                    "meta": {"data_as_of": "2026-03-15 10:00:00", "sync_version": 7},
                },
            )
        if request.url.path == "/api/v1/lol/teams":
            return httpx.Response(
                200,
                json={"success": True, "data": [{"display_name": "T1"}], "meta": {"sync_version": 7, "pagination": {"has_more": False}}},
            )
        raise httpx.ConnectError("connection refused")

    transport = httpx.MockTransport(handler)

    def _capture_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        init_kwargs.append(dict(kwargs))
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _capture_client)

    oe = OraclesElixirSource(
        RateLimitedHttpClient(cache=DiskCache(tmp_path / "c.db"), proxy_url="http://demo:secret@192.0.2.10:8080"),
        csv_dir=tmp_path / "missing",
        oe_api_url="http://oe-api:8080",
        oe_api_key="secret-key",
        oe_api_timeout_sec=1.5,
    )
    bundle = await oe.fetch_match_bundle(team_a_aliases=["T1"], team_b_aliases=["Gen.G"])
    assert bundle["available"] is True
    assert bundle["source"] == "oe_api"
    assert len(bundle["team_a_games"]) == 1
    assert init_kwargs[0].get("proxy") is None
    assert init_kwargs[0].get("trust_env") is False
    assert oe.list_known_teams() == ["T1"]

    # Force a connection error on a fresh source and ensure ProxyPoolManager.report_failure is never called
    def fail_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("oe-api down")

    fail_transport = httpx.MockTransport(fail_handler)
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: real_async_client(*a, **{**kw, "transport": fail_transport}))
    oe_down = OraclesElixirSource(
        RateLimitedHttpClient(cache=DiskCache(tmp_path / "c2.db"), proxy_url="http://demo:secret@192.0.2.10:8080"),
        csv_dir=tmp_path / "missing",
        oe_api_url="http://oe-api:8080",
    )
    res_down = await oe_down.fetch_match_bundle(team_a_aliases=["T1"])
    assert res_down["available"] is False
    assert oe_down.is_circuit_open is True
    assert report_failure_calls == []
    await oe.aclose()
    await oe_down.aclose()


@pytest.mark.asyncio
async def test_503_warming_up_timeout_circuit_breaker_and_local_csv_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0
    real_async_client = httpx.AsyncClient

    def warming_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            503,
            headers={"Retry-After": "15"},
            json={"success": False, "error": {"type": "unavailable", "code": "WARMING_UP", "message": "syncing"}},
        )

    transport = httpx.MockTransport(warming_handler)
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: real_async_client(*a, **{**kw, "transport": transport}))

    oe_dir = tmp_path / "oe"
    oe_dir.mkdir()
    (oe_dir / "fallback.csv").write_text(
        "\n".join(
            [
                "gameid,league,year,split,playoffs,date,patch,position,side,teamname,playername,champion,result,gamelength,kills,deaths,assists,teamkills,total cs,totalgold,damagetochampions,killsat10,golddiffat15,firstblood,firsttower,firstdragon,firstbaron",
                "LOLTMNT01_777,LCK,2026,Split 1,0,2026-03-14 10:00:00,16.05,team,Blue,T1,,,1,1800,16,8,35,16,,59000,,3,1400,1,1,1,1",
                "LOLTMNT01_777,LCK,2026,Split 1,0,2026-03-14 10:00:00,16.05,team,Red,Gen.G,,,0,1800,8,16,18,8,,51000,,1,-1400,0,0,0,0",
            ]
        ),
        encoding="utf-8",
    )

    oe = OraclesElixirSource(
        RateLimitedHttpClient(cache=DiskCache(tmp_path / "c.db")),
        csv_dir=oe_dir,
        oe_api_url="http://oe-api:8080",
    )
    bundle1 = await oe.fetch_match_bundle(team_a_aliases=["T1"], team_b_aliases=["Gen.G"])
    assert calls == 1
    assert oe.last_status == "api:warming_up"
    assert oe.is_circuit_open is True
    assert bundle1["available"] is True
    assert bundle1["source"] == "local_csv"
    assert len(bundle1["team_a_games"]) == 1

    # Second call within 30s must NOT hit HTTP again due to open circuit breaker
    bundle2 = await oe.fetch_match_bundle(team_a_aliases=["T1"])
    assert calls == 1
    assert bundle2["source"] == "local_csv"

    # Timeout with no local CSV returns source_unavailable (available=False)
    def timeout_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    t_transport = httpx.MockTransport(timeout_handler)
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: real_async_client(*a, **{**kw, "transport": t_transport}))
    oe_no_csv = OraclesElixirSource(
        RateLimitedHttpClient(cache=DiskCache(tmp_path / "c2.db")),
        csv_dir=tmp_path / "empty_dir",
        oe_api_url="http://oe-api:8080",
    )
    bundle_t = await oe_no_csv.fetch_match_bundle(team_a_aliases=["T1"])
    assert bundle_t["available"] is False
    assert bundle_t["source"] == "unavailable"
    assert oe_no_csv.last_status == "api:degraded"
    await oe.aclose()
    await oe_no_csv.aclose()


def test_lp_oe_dual_source_merge_preserves_counts_cutoff_playin_bans_and_first_baron() -> None:
    now = datetime(2026, 10, 25, 0, 0, tzinfo=timezone.utc)
    res_a = EntityResolutionResult(
        raw_name="T1",
        canonical_name="T1",
        leaguepedia_page="T1",
        leaguepedia_aliases=["T1"],
        confidence=0.98,
        method="exact_alias",
        is_low_data=False,
    )
    res_b = EntityResolutionResult(
        raw_name="GEN",
        canonical_name="Gen.G",
        leaguepedia_page="Gen.G",
        leaguepedia_aliases=["Gen.G", "GEN", "Gen.G Esports"],
        confidence=0.98,
        method="exact_alias",
        is_low_data=False,
    )

    # Game 1: present in BOTH LP (Play-In label, no bans, no @10/@15) and OE (WLDs label, bans, @10/@15, first_baron_side, both barons=1)
    lp_g1 = GameRecord(
        game_id="Worlds/2026/Play-In_1_1",
        source="leaguepedia",
        tournament="Worlds 2026 Play-In",
        league="Worlds",
        tier=1,
        date_utc="2026-10-10 12:00:00",
        patch="26.20",
        blue_team="T1",
        red_team="Gen.G",
        winner_side="blue",
        blue_kills=18,
        red_kills=11,
        duration_min=34.0,
        blue_barons=1,
        red_barons=1,
        blue_picks=["Rumble", "Vi", "Azir", "Varus", "Nautilus"],
        red_picks=["Jax", "Sejuani", "Orianna", "Kalista", "Rell"],
        blue_bans=[],
        red_bans=[],
        riot_platform_game_id="LOLTMNT01_9001",
    )
    lp_players_g1 = [
        PlayerGameStat(game_id="Worlds/2026/Play-In_1_1", player_name="Faker", team="T1", role="MID", side="blue", champion="Azir", kills=7, deaths=1, assists=8, won=True),
        PlayerGameStat(game_id="Worlds/2026/Play-In_1_1", player_name="Keria", team="T1", role="SUPPORT", side="blue", champion="Nautilus", kills=1, deaths=2, assists=14, won=True),
    ]
    oe_g1 = GameRecord(
        game_id="LOLTMNT01_9001",
        source="oracles_elixir",
        tournament="WLDs 2026",
        league="WLDs",
        tier=1,
        date_utc="2026-10-10 12:01:00",
        patch="26.20",
        blue_team="T1",
        red_team="Gen.G Esports",
        winner_side="blue",
        blue_kills=18,
        red_kills=11,
        duration_min=34.05,
        blue_barons=1,
        red_barons=1,
        kills_at_10_blue=4,
        kills_at_10_red=1,
        gold_diff_at_15_blue=2100,
        first_blood_side="blue",
        first_tower_side="blue",
        first_dragon_side="blue",
        first_baron_side="blue",
        blue_picks=["Rumble", "Vi", "Azir", "Varus", "Nautilus"],
        red_picks=["Jax", "Sejuani", "Orianna", "Kalista", "Rell"],
        blue_bans=["Skarner", "Aurora", "Yone", "Ashe", "Corki"],
        red_bans=["Maokai", "Poppy", "Ziggs", "Sylas", "Braum"],
        riot_platform_game_id="LOLTMNT01_9001",
        players=[
            PlayerGameStat(game_id="LOLTMNT01_9001", player_name="Faker", team="T1", role="MID", side="blue", champion="Azir", kills=7, deaths=1, assists=8, won=True),
            PlayerGameStat(game_id="LOLTMNT01_9001", player_name="Keria", team="T1", role="SUPPORT", side="blue", champion="Nautilus", kills=1, deaths=2, assists=14, won=True),
        ],
    )

    # Game 2: non-Riot-ID LPL-style game crossing midnight (+-1 day) matched by secondary tuple
    lp_g2 = GameRecord(
        game_id="LPL_2026_100",
        source="leaguepedia",
        tournament="LPL 2026 Playoffs",
        league="LPL",
        tier=1,
        date_utc="2026-10-15 23:45:00",
        patch="26.20",
        blue_team="T1",
        red_team="Gen.G",
        winner_side="blue",
        blue_kills=14,
        red_kills=7,
        duration_min=29.2,
        blue_bans=[],
        red_bans=[],
    )
    oe_g2 = GameRecord(
        game_id="11347-11347_game_1",
        source="oracles_elixir",
        tournament="LPL 2026 Split 2 Playoffs",
        league="LPL",
        tier=1,
        date_utc="2026-10-16 00:05:00",
        patch="26.20",
        blue_team="T1",
        red_team="Gen.G Esports",
        winner_side="blue",
        blue_kills=14,
        red_kills=7,
        duration_min=29.0,
        first_baron_side="blue",
        blue_bans=["Skarner", "Aurora", "Vi", "Jax", "Kalista"],
        red_bans=["Yone", "Azir", "Ashe", "Rumble", "Rell"],
        players=[
            PlayerGameStat(game_id="11347-11347_game_1", player_name="Faker", team="T1", role="MID", side="blue", champion="Orianna", kills=5, deaths=0, assists=7, won=True),
        ],
    )

    # Game 3: >45 days older than Game 2; its champion "Teemo" must be excluded by 45d champion_pool_depth cutoff
    lp_old = GameRecord(
        game_id="LCK_OLD_1",
        source="leaguepedia",
        tournament="LCK 2026 Split 1",
        league="LCK",
        tier=1,
        date_utc="2026-08-01 10:00:00",
        patch="26.15",
        blue_team="T1",
        red_team="Gen.G",
        winner_side="blue",
        blue_kills=12,
        red_kills=6,
        duration_min=30.0,
        riot_platform_game_id="LOLTMNT01_1001",
    )
    lp_players_old = [
        PlayerGameStat(game_id="LCK_OLD_1", player_name="Faker", team="T1", role="MID", side="blue", champion="Teemo", kills=4, deaths=1, assists=5, won=True),
    ]
    oe_old = GameRecord(
        game_id="LOLTMNT01_1001",
        source="oracles_elixir",
        tournament="LCK 2026 Split 1",
        league="LCK",
        tier=1,
        date_utc="2026-08-01 10:00:00",
        patch="26.15",
        blue_team="T1",
        red_team="Gen.G Esports",
        winner_side="blue",
        blue_kills=12,
        red_kills=6,
        duration_min=30.0,
        riot_platform_game_id="LOLTMNT01_1001",
        players=[],
    )

    ctx = build_match_historical_context(
        match_id="m_merge",
        tournament="Worlds 2026 Knockout",
        bo_format="BO5",
        res_a=res_a,
        res_b=res_b,
        games_a=[lp_g1, oe_g1, lp_g2, oe_g2, lp_old, oe_old],
        games_b=[lp_g1, oe_g1, lp_g2, oe_g2, lp_old, oe_old],
        players_a=[*lp_players_g1, *oe_g1.players, *oe_g2.players, *lp_players_old],
        players_b=[],
        tournament_games=[lp_g1, oe_g1, lp_g2, oe_g2],
        now=now,
    )

    assert ctx.team_a.games_played == 3
    assert ctx.h2h.total_games == 3
    faker = next(p for p in ctx.team_a.active_roster if p.player_name == "Faker")
    assert faker.games == 3  # NOT doubled to 5 or 6
    assert "Teemo" not in ctx.team_a.top_champions  # 45d cutoff preserved via surviving game_id normalization
    assert ctx.team_a.first_baron_rate == pytest.approx(1.0)  # direct first_baron_side used despite 1-1 barons
    assert ctx.team_a.pre_10m_kills == pytest.approx(5.0)
    # Play-In tournament label preserved on merged game 1 -> 0.35 + 1.0 = 1.35 effective stage games in Knockout!
    assert stage_game_weight("Worlds 2026 Play-In", "knockout_playoffs") == pytest.approx(0.35)
    assert ctx.tournament_meta.effective_stage_games == pytest.approx(1.35, abs=0.01)
    # OE bans merged onto LP games
    top_ban_names = {e.champion for e in ctx.champion_meta.top_bans}
    assert "Skarner" in top_ban_names and "Aurora" in top_ban_names

    # Synthetic raw_players-only fallback when games carry no attached players
    stats_fallback = aggregate_team_stats(
        res_a,
        [GameRecord(game_id="G_SYNTH", source="leaguepedia", date_utc="2026-10-20 10:00:00", blue_team="T1", red_team="Gen.G", winner_side="blue", blue_kills=15, red_kills=8)],
        [PlayerGameStat(game_id="UNMATCHED_SYNTH", player_name="Faker", team="T1", role="MID", side="blue", kills=8, deaths=1, assists=6, won=True)],
        now=now,
    )
    assert any(p.player_name == "Faker" and p.games == 1 for p in stats_fallback.active_roster)


def test_build_champion_meta_prior_counts_seeds_high_ban_zero_pick_champions() -> None:
    # LP tournament games have picks only, NO bans (n_eff_ban == 0.0)
    tourn_games = [
        GameRecord(
            game_id="T1",
            source="leaguepedia",
            tournament="LCK 2026 Split 1",
            date_utc="2026-03-10 10:00:00",
            blue_team="T1",
            red_team="Gen.G",
            winner_side="blue",
            blue_picks=["Rumble", "Vi", "Azir", "Varus", "Nautilus"],
            red_picks=["Jax", "Sejuani", "Orianna", "Kalista", "Rell"],
            blue_bans=[],
            red_bans=[],
        ),
        GameRecord(
            game_id="T2",
            source="leaguepedia",
            tournament="LCK 2026 Split 1",
            date_utc="2026-03-11 10:00:00",
            blue_team="T1",
            red_team="Gen.G",
            winner_side="red",
            blue_picks=["Rumble", "Viego", "Ahri", "Ezreal", "Leona"],
            red_picks=["Ambessa", "Vi", "Azir", "Kai'Sa", "Braum"],
            blue_bans=[],
            red_bans=[],
        ),
    ]
    prior_counts = {
        "patch": "26.5",
        "total_pick_games": 100,
        "total_ban_games": 100,
        "champions": [
            {"champion": "Skarner", "picks": 0, "bans": 92, "wins": 0},
            {"champion": "Azir", "picks": 60, "bans": 20, "wins": 33},
        ],
    }
    meta = build_champion_meta(tourn_games, "early_swiss_group", prior_counts=prior_counts, prior_alpha=8.0)
    assert meta.sample_games == 2
    assert meta.unique_champions_picked == 17  # 0-pick Skarner must not inflate unique_champions_picked
    assert meta.top_bans[0].champion == "Skarner"
    assert meta.top_bans[0].picks == 0
    assert meta.top_bans[0].posterior_ban_prob == pytest.approx(0.92, abs=0.002)

    azir = next(e for e in meta.top_picks if e.champion == "Azir")
    expected_azir_post = round((2.0 + 8.0 * 0.60) / (2.0 + 8.0), 3)
    assert azir.posterior_pick_prob == pytest.approx(expected_azir_post, abs=0.001)


@pytest.mark.asyncio
async def test_outright_standard_oe_flow_health_and_aliases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    golden = _load_golden()
    real_async_client = httpx.AsyncClient
    health_mode = {"mode": "ok"}
    bundle_requests: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            m = health_mode["mode"]
            if m == "ok":
                return httpx.Response(200, json={"status": "ok", "ready": True, "games_total": 20010, "data_as_of": "2026-12-14 14:00:00", "sync_version": 5})
            if m == "warming_up":
                return httpx.Response(200, json={"status": "warming_up", "ready": False, "games_total": 0, "sync_version": 0})
            return httpx.Response(200, json={"status": "degraded", "ready": True, "games_total": 100, "sync_version": 1})
        if request.url.path == "/api/v1/lol/teams":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": [
                        {"display_name": "T1", "team_name": "T1"},
                        {"display_name": "Gen.G Esports", "team_name": "Gen.G Esports"},
                    ],
                    "meta": {"sync_version": 5, "pagination": {"has_more": False}},
                },
            )
        if request.url.path == "/api/v1/raybet/match-bundle":
            body = json.loads(request.content.decode("utf-8"))
            bundle_requests.append(body)
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": {
                        "team_a_games": [golden["raybet_game_record_dtos"][0]] if body.get("team_a_aliases") else [],
                        "team_b_games": [golden["raybet_game_record_dtos"][0]] if body.get("team_b_aliases") else [],
                        "tournament_games": [golden["raybet_game_record_dtos"][0]],
                        "resolved_patch": "26.5",
                        "patch_champion_priors": {
                            "patch": "26.5",
                            "total_pick_games": 100,
                            "total_ban_games": 100,
                            "champions": [{"champion": "Skarner", "picks": 10, "bans": 88, "wins": 6}],
                        },
                    },
                    "meta": {"data_as_of": "2026-03-15 10:00:00", "sync_version": 5},
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: real_async_client(*a, **{**kw, "transport": transport}))

    svc = LolStatsService(
        cache_db_path=tmp_path / "cache.db",
        oe_csv_dir=tmp_path / "missing_oe",
        oe_api_url="http://oe-api:8080",
        oe_api_key="k",
    )

    async def empty_lp(*_a: Any, **_kw: Any) -> list[Any]:
        return []

    async def stub_gol_teams(*_a: Any, **_kw: Any) -> list[dict[str, str]]:
        return [{"gol_team_id": "10", "name": "Gen.G eSports", "href": ""}]

    async def ok_riot(*_a: Any, **_kw: Any) -> list[dict[str, str]]:
        return [{"id": "lck"}]

    monkeypatch.setattr(svc.leaguepedia, "fetch_tournament_games", empty_lp)
    monkeypatch.setattr(svc.leaguepedia, "fetch_games_for_teams", empty_lp)
    monkeypatch.setattr(svc.leaguepedia, "fetch_players_for_teams", empty_lp)
    monkeypatch.setattr(svc.leaguepedia, "fetch_tournament_teams", empty_lp)
    monkeypatch.setattr(svc.leaguepedia, "search_team_redirects", empty_lp)
    monkeypatch.setattr(svc.leaguepedia, "search_teams_directory", empty_lp)
    monkeypatch.setattr(svc.golgg, "list_teams", stub_gol_teams)
    monkeypatch.setattr(svc.golgg, "fetch_team_summary", lambda *_a, **_kw: _async_none())
    monkeypatch.setattr(svc.lolesports, "get_leagues", ok_riot)

    # 1. OUTRIGHT flow uses OE match-bundle with empty team aliases + league_codes=["LCK"]
    outright_ctx = await svc.get_match_context(
        "LCK 2026 Split 1",
        "Chung cuộc",
        tournament="LCK 2026 Split 1",
        bo_format="OUTRIGHT",
    )
    assert "oracles_elixir" in outright_ctx.sources_used
    assert outright_ctx.tournament_meta.games_played == 1
    assert outright_ctx.tournament_meta.patch_version == "26.5"
    assert bundle_requests[0]["team_a_aliases"] == []
    assert bundle_requests[0]["league_codes"] == ["LCK"]

    # 2. Standard match refreshes OE teams cache and appends gol_team_name + OE name into leaguepedia_aliases
    std_ctx = await svc.get_match_context(
        "T1",
        "GEN",
        tournament="LCK 2026 Split 1/BO3",
        bo_format="BO3",
    )
    assert "Gen.G eSports" in std_ctx.team_b_resolution.leaguepedia_aliases
    assert "Gen.G Esports" in std_ctx.team_b_resolution.leaguepedia_aliases
    assert "oracles_elixir" in std_ctx.sources_used
    assert std_ctx.team_a.games_played == 1

    # 3. Health check status formatting across ok / warming_up / degraded
    svc.cache.set("leaguepedia", "h", [{"GameId": "G1"}], ttl_sec=3600)
    h_ok = await svc.check_health()
    assert h_ok["status"] == "healthy"
    assert "OE=api:ok(2026-12-14,20010g)" in h_ok["message"]

    health_mode["mode"] = "warming_up"
    h_warm = await svc.check_health()
    assert h_warm["status"] == "degraded"
    assert "OE=api:warming_up" in h_warm["message"]

    health_mode["mode"] = "degraded"
    h_deg = await svc.check_health()
    assert h_deg["status"] == "degraded"
    assert "OE=api:degraded" in h_deg["message"]
    await svc.aclose()


async def _async_none() -> None:
    return None


@pytest.mark.asyncio
async def test_backtest_cursor_pagination_and_adapter_wiring(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    golden = _load_golden()
    dto_a = dict(golden["raybet_game_record_dtos"][0], game_id="G_PAGE1", date_utc="2026-03-20 10:00:00", players=[])
    dto_b = dict(golden["raybet_game_record_dtos"][1], game_id="G_PAGE2", date_utc="2026-03-19 10:00:00", players=[])

    seen_params: list[dict[str, str]] = []
    real_async_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/raybet/backtest-games"
        params = dict(request.url.params)
        seen_params.append(params)
        if "cursor_game_id" not in params:
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": [dto_a],
                    "meta": {
                        "sync_version": 3,
                        "pagination": {
                            "limit": 1,
                            "returned": 1,
                            "has_more": True,
                            "next_cursor_date": "2026-03-20 10:00:00",
                            "next_cursor_game_id": "G_PAGE1",
                        },
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": [dto_b],
                "meta": {
                    "sync_version": 3,
                    "pagination": {
                        "limit": 1,
                        "returned": 1,
                        "has_more": False,
                    },
                },
            },
        )

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: real_async_client(*a, **{**kw, "transport": transport}))

    store = get_config_store()
    monkeypatch.setattr(store.settings, "oe_api_url", "http://oe-api:8080")
    monkeypatch.setattr(store.settings, "oe_api_key", "bt-key")
    monkeypatch.setattr(store.settings, "oe_api_timeout_sec", 2.0)
    clear_lol_stats_service_cache()

    svc = get_lol_stats_service()
    assert svc is not None
    assert svc.oe_source.oe_api_url == "http://oe-api:8080"

    games = await svc.oe_source.iter_all_games(limit=2, leagues=["LCK", "LPL"], include_players=False)
    assert [g.game_id for g in games] == ["G_PAGE1", "G_PAGE2"]
    assert seen_params[0]["include_players"] == "false"
    assert seen_params[0]["leagues"] == "LCK,LPL"
    assert seen_params[1]["cursor_date"] == "2026-03-20 10:00:00"
    assert seen_params[1]["cursor_game_id"] == "G_PAGE1"

    # Verify backtest._load_provider_games delegates to get_lol_stats_service()
    monkeypatch.setattr(svc.leaguepedia, "fetch_recent_games", lambda limit=80: _async_empty())
    seen_params.clear()
    loaded = await backtest_mod._load_provider_games(limit=50)
    assert [g.game_id for g in loaded] == ["G_PAGE1", "G_PAGE2"]
    await svc.aclose()


async def _async_empty() -> list[Any]:
    return []


def test_isolation_from_local_dotenv_oe_api_url(tmp_path: Path) -> None:
    assert Settings().oe_api_url == ""
    assert get_config_store().settings.oe_api_url == ""
    svc = LolStatsService(cache_db_path=tmp_path / "cache.db", oe_csv_dir=tmp_path / "missing")
    assert svc.oe_source.oe_api_url == ""
    assert svc.oe_source.is_api_configured is False
    assert svc.oe_source.api_enabled is False


def test_local_csv_extended_telemetry_and_na_preservation(tmp_path: Path) -> None:
    oe_dir = tmp_path / "oe"
    oe_dir.mkdir()
    cols = (
        "gameid,league,year,split,playoffs,date,patch,position,side,teamname,playername,champion,result,gamelength,"
        "kills,deaths,assists,teamkills,total cs,totalgold,damagetochampions,dpm,damageshare,cspm,visionscore,"
        "dragons,elementaldrakes,elders,heralds,void_grubs,turretplates,inhibitors,barons,towers,"
        "killsat10,deathsat10,golddiffat10,killsat15,deathsat15,golddiffat15,xpdiffat15,csdiffat15,"
        "firstblood,firsttower,firstdragon,firstbaron,firstherald,firstmidtower,firsttothreetowers"
    )
    (oe_dir / "2026_ext.csv").write_text(
        "\n".join(
            [
                cols,
                "LOLTMNT01_EXT1,LCK,2026,Split 1,0,2026-03-14 10:00:00,16.05,mid,Blue,T1,Faker,Azir,1,1800,6,1,8,18,295,14200,28000,933.3,0.32,9.83,38.0,,,,,,,,,,2,,,,,750,,,,,,,,,",
                "LOLTMNT01_EXT1,LCK,2026,Split 1,0,2026-03-14 10:00:00,16.05,team,Blue,T1,,,1,1800,18,7,40,18,,61000,,,,,,4,3,1,1,4,7,2,1,9,4,1,1100,8,2,2200,1650,24,1,1,1,1,1,1,1",
                "LOLTMNT01_EXT1,LCK,2026,Split 1,0,2026-03-14 10:00:00,16.05,team,Red,Gen.G,,,0,1800,7,18,15,7,,51500,,,,,,1,1,0,0,2,2,0,0,3,1,4,-1100,2,8,-2200,-1650,-24,0,0,0,0,0,0,0",
                "LOLTMNT01_EXT2,LPL,2026,Split 1,0,2026-03-13 10:00:00,16.05,mid,Blue,T1,Faker,Orianna,1,1800,4,2,6,12,260,12000,20000,NA,,NA,NA,,,,,,,,,,NA,,,,,NA,,,,,,,,,",
                "LOLTMNT01_EXT2,LPL,2026,Split 1,0,2026-03-13 10:00:00,16.05,team,Blue,T1,,,1,1800,12,10,28,12,,55000,,,,,,2,NA,NA,NA,NA,NA,NA,1,7,NA,NA,NA,NA,NA,NA,NA,NA,0,0,0,0,0,0,0",
                "LOLTMNT01_EXT2,LPL,2026,Split 1,0,2026-03-13 10:00:00,16.05,team,Red,Gen.G,,,0,1800,10,12,20,10,,52000,,,,,,1,NA,NA,NA,NA,NA,NA,0,4,NA,NA,NA,NA,NA,NA,NA,NA,0,0,0,0,0,0,0",
            ]
        ),
        encoding="utf-8",
    )
    oe = OraclesElixirSource(RateLimitedHttpClient(cache=DiskCache(tmp_path / "c.db")), csv_dir=oe_dir)
    assert oe.load_local_csvs() == 2
    by_id = {g.game_id: g for g in oe.get_games_for_team("T1")}
    g1 = by_id["LOLTMNT01_EXT1"]
    assert g1.blue_inhibitors == 2 and g1.red_inhibitors == 0
    assert g1.blue_elemental_drakes == 3 and g1.red_elemental_drakes == 1
    assert g1.blue_elders == 1 and g1.red_elders == 0
    assert g1.blue_heralds == 1 and g1.red_heralds == 0
    assert g1.blue_void_grubs == 4 and g1.red_void_grubs == 2
    assert g1.blue_turret_plates == 7 and g1.red_turret_plates == 2
    assert g1.first_herald_side == "blue" and g1.first_midtower_side == "blue" and g1.first_to_three_towers_side == "blue"
    assert g1.deaths_at_10_blue == 1 and g1.deaths_at_10_red == 4 and g1.gold_diff_at_10_blue == 1100
    assert g1.kills_at_15_blue == 8 and g1.deaths_at_15_red == 8 and g1.xp_diff_at_15_blue == 1650 and g1.cs_diff_at_15_blue == 24
    assert len(g1.players) == 1
    p1 = g1.players[0]
    assert p1.dpm == pytest.approx(933.3) and p1.damage_share == pytest.approx(0.32)
    assert p1.cspm == pytest.approx(9.83) and p1.vision_score == pytest.approx(38.0)
    assert p1.kills_at_10 == 2 and p1.gold_diff_at_15 == 750

    g2 = by_id["LOLTMNT01_EXT2"]
    assert g2.blue_inhibitors is None and g2.blue_elemental_drakes is None and g2.blue_elders is None
    assert g2.blue_void_grubs is None and g2.blue_turret_plates is None
    assert g2.deaths_at_10_blue is None and g2.gold_diff_at_10_blue is None
    assert g2.kills_at_15_blue is None and g2.xp_diff_at_15_blue is None and g2.cs_diff_at_15_blue is None
    assert g2.first_herald_side == "unknown" and g2.first_midtower_side == "unknown" and g2.first_to_three_towers_side == "unknown"
    assert g2.players[0].dpm is None and g2.players[0].damage_share is None and g2.players[0].gold_diff_at_15 is None


@pytest.mark.asyncio
async def test_oe_primary_fresh_skip_lp_delta_and_fallbacks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert {"LCK", "LPL", "LEC", "LCS", "CBLOL", "LCP", "PRM", "PRMP", "EM", "LCKC"} <= OE_PRIMARY_LEAGUES
    golden = _load_golden()
    base_dto = golden["raybet_game_record_dtos"][0]
    real_async_client = httpx.AsyncClient
    now = datetime(2026, 3, 16, 12, 0, tzinfo=timezone.utc)

    def _make_dtos(prefix: str, count: int, latest_day: int = 16) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for idx in range(count):
            day = max(1, latest_day - idx)
            hour = "09:30:00" if idx == 0 and latest_day == 16 else "10:00:00"
            out.append(
                dict(
                    base_dto,
                    game_id=f"LOLTMNT01_{prefix}_{idx}",
                    riot_platform_game_id=f"LOLTMNT01_{prefix}_{idx}",
                    date_utc=f"2026-03-{day:02d} {hour}",
                )
            )
        return out

    state: dict[str, Any] = {
        "as_of": "2026-03-16 09:30:00",
        "synced_at": "2026-03-16 11:00:00",
        "latest_day_a": 16,
        "latest_day_b": 16,
        "count_a": 6,
        "count_b": 6,
        "tourn_count": 2,
        "status": 200,
    }
    call_order: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/lol/teams":
            return httpx.Response(
                200,
                json={"success": True, "data": [{"display_name": "T1"}, {"display_name": "Gen.G"}], "meta": {"sync_version": 1, "pagination": {"has_more": False}}},
            )
        if request.url.path == "/api/v1/raybet/match-bundle":
            call_order.append("oe_bundle")
            if state["status"] == 503:
                return httpx.Response(503, json={"success": False, "error": {"code": "WARMING_UP"}})
            rating_a = dict(golden["team_rating_summary_dto"], team_norm="t1", team_name="T1", global_elo=1660.0, games_rated=40)
            rating_b = dict(golden["team_rating_summary_dto"], team_norm="gen g", team_name="Gen.G", global_elo=1630.0, games_rated=38)
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": {
                        "team_a_games": _make_dtos("A", state["count_a"], state["latest_day_a"]),
                        "team_b_games": _make_dtos("B", state["count_b"], state["latest_day_b"]),
                        "tournament_games": _make_dtos("T", state["tourn_count"], state["latest_day_a"]),
                        "resolved_patch": "26.5",
                        "patch_champion_priors": None,
                        "team_a_rating": rating_a,
                        "team_b_rating": rating_b,
                    },
                    "meta": {
                        "data_as_of": state["as_of"],
                        "sync_updated_at": state["synced_at"],
                        "sync_version": 1,
                    },
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: real_async_client(*a, **{**kw, "transport": transport}))

    svc = LolStatsService(
        cache_db_path=tmp_path / "cache.db",
        oe_csv_dir=tmp_path / "missing_oe",
        oe_api_url="http://oe-api:8080",
    )

    lp_calls: list[tuple[str, int]] = []

    async def fake_lp_games(_names: list[str], *, limit: int = 120, force_refresh: bool = False) -> list[GameRecord]:
        call_order.append(f"lp_games:{limit}")
        lp_calls.append(("games", limit))
        return [
            GameRecord(
                game_id="LP_RECENT",
                source="leaguepedia",
                tournament="LCK 2026 Split 1",
                league="LCK",
                date_utc="2026-03-16 05:00:00",
                blue_team="T1",
                red_team="Gen.G",
                winner_side="blue",
                blue_kills=15,
                red_kills=8,
                duration_min=30.0,
            ),
            GameRecord(
                game_id="LP_OLD",
                source="leaguepedia",
                tournament="LCK 2026 Split 1",
                league="LCK",
                date_utc="2026-03-01 05:00:00",
                blue_team="T1",
                red_team="Gen.G",
                winner_side="red",
                blue_kills=8,
                red_kills=16,
                duration_min=31.0,
            ),
        ]

    async def fake_lp_players(_names: list[str], *, limit: int = 300, force_refresh: bool = False) -> list[PlayerGameStat]:
        lp_calls.append(("players", limit))
        return [
            PlayerGameStat(game_id="LP_RECENT", player_name="Faker", team="T1", role="MID", side="blue", kills=7, deaths=1, assists=6, won=True),
            PlayerGameStat(game_id="LP_OLD", player_name="OldSub", team="T1", role="MID", side="blue", kills=1, deaths=5, assists=2, won=False),
        ]

    async def fake_lp_tourn(_t: str, *, limit: int = 160, force_refresh: bool = False) -> list[GameRecord]:
        lp_calls.append(("tourn", limit))
        return []

    monkeypatch.setattr(svc.leaguepedia, "fetch_games_for_teams", fake_lp_games)
    monkeypatch.setattr(svc.leaguepedia, "fetch_players_for_teams", fake_lp_players)
    monkeypatch.setattr(svc.leaguepedia, "fetch_tournament_games", fake_lp_tourn)
    monkeypatch.setattr(svc.leaguepedia, "fetch_tournament_teams", lambda *_a, **_kw: _async_empty())
    monkeypatch.setattr(svc.leaguepedia, "search_team_redirects", lambda *_a, **_kw: _async_empty())
    monkeypatch.setattr(svc.leaguepedia, "search_teams_directory", lambda *_a, **_kw: _async_empty())
    monkeypatch.setattr(svc.golgg, "list_teams", lambda *_a, **_kw: _async_empty())
    monkeypatch.setattr(svc.golgg, "fetch_team_summary", lambda *_a, **_kw: _async_none())

    # 1. Fresh OE (<= 6h old) on LCK with >=5 games each and tournament_games -> skips LP completely!
    ctx_fresh = await svc.get_match_context("T1", "Gen.G", tournament="LCK 2026 Split 1/BO3", now=now)
    assert lp_calls == []
    assert call_order == ["oe_bundle"]
    assert "oracles_elixir" in ctx_fresh.sources_used
    assert "leaguepedia" not in ctx_fresh.sources_used
    assert ctx_fresh.team_a.global_elo == pytest.approx(1660.0)
    assert ctx_fresh.team_b.global_elo == pytest.approx(1630.0)
    assert ctx_fresh.team_a.global_games_rated == 40

    # 2. Lagging league (global as_of is fresh, but team games are 2 days old) -> per-team LP-Delta keeps recent games!
    lp_calls.clear()
    call_order.clear()
    state["as_of"] = "2026-03-16 09:30:00"
    state["latest_day_a"] = 14
    state["latest_day_b"] = 14
    ctx_delta = await svc.get_match_context("T1", "Gen.G", tournament="Prime League 2nd Division/BO3", now=now)
    assert call_order[0] == "oe_bundle"
    assert ("games", 15) in lp_calls
    assert ("players", 60) in lp_calls
    assert all(kind != "tourn" for kind, _ in lp_calls)
    assert "LP_RECENT" in ctx_delta.team_a.recent_game_ids
    assert "LP_OLD" not in ctx_delta.team_a.recent_game_ids

    # 2b. Off-season: data_as_of > 168h old, but last_synced_at is fresh (1h ago) -> stays in OE-Primary delta mode
    lp_calls.clear()
    state["as_of"] = "2026-02-20 10:00:00"
    state["synced_at"] = "2026-03-16 11:00:00"
    await svc.get_match_context("T1", "Gen.G", tournament="LCK 2026 Split 1/BO3", now=now)
    assert ("games", 15) in lp_calls and ("games", 120) not in lp_calls

    # 3. Non-primary league (VCS) or Showmatch -> runs full Leaguepedia (120 / 300 / 160)
    lp_calls.clear()
    state["as_of"] = "2026-03-16 09:30:00"
    state["latest_day_a"] = 16
    state["latest_day_b"] = 16
    await svc.get_match_context("T1", "Gen.G", tournament="VCS 2026 Spring/BO3", now=now)
    assert ("games", 120) in lp_calls and ("players", 300) in lp_calls and ("tourn", 160) in lp_calls

    lp_calls.clear()
    await svc.get_match_context("T1", "Gen.G", tournament="LOL Caster and Host Championship/BO3", now=now)
    assert ("games", 120) in lp_calls and ("players", 300) in lp_calls and ("tourn", 160) in lp_calls

    # 4. OE-Primary league but < 5 OE games -> falls back to full Leaguepedia
    lp_calls.clear()
    state["count_a"] = 3
    await svc.get_match_context("T1", "Gen.G", tournament="LCK 2026 Split 1/BO3", now=now)
    assert ("games", 120) in lp_calls and ("players", 300) in lp_calls and ("tourn", 160) in lp_calls

    # 5. OE 503 WARMING_UP -> falls back to full Leaguepedia cleanly
    lp_calls.clear()
    state["count_a"] = 6
    state["status"] = 503
    await svc.get_match_context("T1", "Gen.G", tournament="LCK 2026 Split 1/BO3", now=now)
    assert ("games", 120) in lp_calls and ("players", 300) in lp_calls and ("tourn", 160) in lp_calls
    await svc.aclose()
