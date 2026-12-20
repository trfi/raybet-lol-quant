from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend.providers.lol_stats import (
    DiskCache, EntityResolutionResult, GameRecord, GolTeamSummary, LolStatsService,
    PlayerGameStat, RateLimitedHttpClient, aggregate_team_stats, build_champion_meta,
    build_match_historical_context, build_tournament_meta_snapshot, classify_tournament_stage,
    compute_patch_decay_weight, compute_region_elo_offset, compute_schedule_fatigue,
    compute_team_champion_metrics, infer_region_code, is_marquee_brand, resolve_tournament_patch,
)
from backend.providers.lol_stats.sources.leaguepedia import LeaguepediaClient, TTL_TOURNAMENT_GAMES_SEC


def _g(gid: str, **kw) -> GameRecord:
    defaults = dict(
        game_id=gid, source="leaguepedia", tournament="Worlds 2026 Main Event", league="Worlds",
        tier=1, date_utc="2026-10-15 12:00:00", patch="16.18", blue_team="T1", red_team="G2 Esports",
        winner_side="blue", blue_kills=16, red_kills=10, duration_min=31.0, blue_dragons=3, red_dragons=2,
        blue_barons=1, red_barons=0, blue_towers=9, red_towers=3, gold_diff_at_15_blue=1800,
    )
    defaults.update(kw)
    return GameRecord(**defaults)


@pytest.mark.asyncio
async def test_leaguepedia_picks_bans_and_fetch_tournament_games(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = LeaguepediaClient(RateLimitedHttpClient(cache=DiskCache(tmp_path / "cache.db")))
    calls: list[dict] = []

    async def fake_cargo(**kwargs):
        calls.append(kwargs)
        return [{
            "GameId": "W26_1", "Tournament": "Worlds 2026 Main Event", "DateTime UTC": "2026-10-15 12:00:00",
            "Team1": "T1", "Team2": "BLG", "WinTeam": "T1", "Team1Kills": "17", "Team2Kills": "11",
            "Team1Dragons": "3", "Team2Dragons": "2", "Team1Barons": "1", "Team2Barons": "0",
            "Team1Towers": "9", "Team2Towers": "4", "Gamelength Number": "32.5", "Patch": "16.18",
            "Team1Picks": "KSante, Vi, Orianna, Kai'Sa, Rell", "Team2Picks": "Rumble, Sejuani, Azir, Xayah, Nautilus",
            "Team1Bans": "Aurora, Yone, Skarner, Kalista, Ziggs", "Team2Bans": "Ashe, Jax, Smolder, Poppy, Renata Glasc",
            "FirstDragon": "T1", "FirstTower": "BLG",
        }]

    monkeypatch.setattr(client, "cargo_query", fake_cargo)
    assert TTL_TOURNAMENT_GAMES_SEC == 7200
    games = await client.fetch_tournament_games("Worlds 2026 Main Event/BO3")
    assert games[0].blue_picks == ["KSante", "Vi", "Orianna", "Kai'Sa", "Rell"]
    assert games[0].blue_bans == ["Aurora", "Yone", "Skarner", "Kalista", "Ziggs"]
    assert (games[0].first_dragon_side, games[0].first_tower_side) == ("blue", "red")
    assert calls[0]["ttl_sec"] == 7200 and "Team1Picks,Team2Picks,Team1Bans,Team2Bans" in calls[0]["fields"]
    assert 'Tournament="Worlds 2026 Main Event"' in calls[0]["where"] and 'LIKE "Worlds 2026%"' in calls[0]["where"]


def test_tournament_patch_stage_playin_discount_and_patch_decay() -> None:
    now = datetime(2026, 10, 20, 12, 0, tzinfo=timezone.utc)
    newer = [_g("P1", tournament="LCK 2026 Summer", tier=1, patch="16.20", date_utc="2026-10-19 10:00:00"),
             _g("P2", tournament="ERL Cup", tier=2, patch="16.21", date_utc="2026-10-20 10:00:00")]
    assert resolve_tournament_patch([_g("T1", patch="16.18")], newer, now=now) == ("26.18", "tournament_games")
    assert resolve_tournament_patch([], newer, now=now) == ("26.20", "recent_pro")
    stale_msi_2019 = [_g("MSI19", tournament="MSI 2019 Main Event", tier=1, patch="9.8", date_utc="2019-05-12 10:00:00")]
    stale_erl_2025 = [_g("ERL25", tournament="PRM 2025", tier=2, patch="15.4", date_utc="2025-11-01 10:00:00")]
    assert resolve_tournament_patch([], stale_msi_2019, now=now) == ("", "fallback")
    assert resolve_tournament_patch([], stale_erl_2025, now=now) == ("", "fallback")
    assert resolve_tournament_patch([], stale_msi_2019 + newer, now=now) == ("26.20", "recent_pro")
    assert classify_tournament_stage("Worlds 2026 Play-In", 6, "BO3") == ("play_in", True)
    assert classify_tournament_stage("Worlds 2026 Swiss Stage", 8, "BO1") == ("early_swiss_group", False)
    assert classify_tournament_stage("Worlds 2026 Swiss Stage", 24, "BO3") == ("mid_late_swiss_group", True)
    assert classify_tournament_stage("Worlds 2026 Knockout", 40, "BO5") == ("knockout_playoffs", True)
    assert classify_tournament_stage("LoL Caster and Host Championship", 10, "BO3") == ("early_swiss_group", False)

    mixed = [_g("PI1", tournament="Worlds 2026 Play-In", blue_kills=25, red_kills=20, winner_side="red"),
             _g("PI2", tournament="Worlds 2026 Play-In", blue_kills=24, red_kills=20, winner_side="red"),
             _g("ME1", blue_kills=12, red_kills=8, winner_side="blue"),
             _g("ME2", blue_kills=13, red_kills=7, winner_side="blue")]
    snap = build_tournament_meta_snapshot(tournament_name="Worlds 2026 Main Event", tournament_games=mixed, patch_games_a=2, patch_games_b=2)
    assert snap.effective_stage_games == pytest.approx(2.7, abs=0.01)
    assert snap.blue_side_wr == pytest.approx(2.0 / 2.7, abs=0.01) and snap.avg_total_kills < 27.0
    assert build_tournament_meta_snapshot(tournament_name="Worlds 2026 Main Event", tournament_games=[], recent_pro_games=newer, now=now).meta_maturity == pytest.approx(0.42, abs=0.001)
    snap_stale = build_tournament_meta_snapshot(tournament_name="Prime League 2nd Division Fall Relegation", tournament_games=[], recent_pro_games=stale_msi_2019, now=now)
    assert snap_stale.patch_version == "" and snap_stale.patch_source == "fallback"
    assert [round(compute_patch_decay_weight(p, "16.18", "2026-10-20 12:00:00", now), 2) for p in ("16.18", "16.17", "16.16", "16.15", "15.18")] == [1.0, 0.82, 0.62, 0.38, 0.38]
    assert compute_patch_decay_weight("16.18", "16.18", "2026-09-05 12:00:00", now) == pytest.approx(0.5, abs=0.01)
    assert compute_patch_decay_weight("16.14", "16.18", "2026-10-02 12:00:00", now) == pytest.approx(0.19, abs=0.01)


def test_champion_meta_and_region_priors() -> None:
    games = [_g(f"G{i}", blue_picks=["Orianna", "Vi", "KSante", "Kai'Sa", "Rell"], red_picks=["Azir", "Sejuani", "Rumble", "Xayah", "Nautilus"],
                blue_bans=["Aurora", "Yone", "Skarner", "Kalista", "Ziggs"], red_bans=["Ashe", "Jax", "Smolder", "Poppy", "Renata Glasc"]) for i in range(10)]
    games.append(_g("PI", tournament="Worlds 2026 Play-In", blue_picks=["Teemo"], blue_bans=["Shaco"]))
    cm = build_champion_meta(games, current_stage="early_swiss_group")
    picks_map, bans_map = {e.champion: e for e in cm.top_picks}, {e.champion: e for e in cm.top_bans}
    assert cm.sample_games == 11 and cm.unique_champions_picked == 11
    assert bans_map["Aurora"].ban_rate > 0.85 and bans_map["Aurora"].pick_rate == 0.0
    assert bans_map["Aurora"].posterior_ban_prob > bans_map["Aurora"].posterior_pick_prob * 4
    assert picks_map["Orianna"].pick_rate > 0.85 and picks_map["Orianna"].ban_rate == 0.0

    # ERL tournaments omitting ban columns must not dilute posterior_ban_prob toward zero
    no_ban_games = [_g(f"NB{i}", blue_picks=["Skarner", "Nautilus", "Orianna", "Kai'Sa", "Rell"]) for i in range(50)]
    prior_games = [_g(f"PR{i}", blue_picks=["Orianna"], blue_bans=["Skarner"]) for i in range(10)]
    cm_nb = build_champion_meta(no_ban_games, current_stage="knockout_playoffs", patch_prior_games=prior_games)
    nb_bans = {e.champion: e for e in cm_nb.top_bans}
    assert nb_bans["Skarner"].ban_rate == 0.0 and nb_bans["Skarner"].posterior_ban_prob == pytest.approx(1.0, abs=0.01)

    deep = ([PlayerGameStat(game_id=f"G{i}", player_name="T", team="T1", role="TOP", champion=c, won=True) for i, c in enumerate(["KSante", "Rumble", "Jax", "Renekton", "Gnar"])]
            + [PlayerGameStat(game_id=f"G{i}", player_name="B", team="T1", role="BOT", champion=c, won=True) for i, c in enumerate(["Kai'Sa", "Xayah", "Ashe", "Jhin", "Varus"])]
            + [PlayerGameStat(game_id="G0", player_name="S", team="T1", role="SUPPORT", champion="Pyke", kills=4, won=True)])
    shallow = ([PlayerGameStat(game_id=f"G{i}", player_name="T", team="G2", role="TOP", champion="KSante", won=False) for i in range(5)]
               + [PlayerGameStat(game_id=f"G{i}", player_name="B", team="G2", role="BOT", champion="Kai'Sa", won=False) for i in range(5)]
               + [PlayerGameStat(game_id="G0", player_name="S", team="G2", role="SUPPORT", champion="Lulu", kills=0, won=False)])
    md = compute_team_champion_metrics(games[:5], deep, support_avg_kills=2.2, first_blood_rate=0.7, first_tower_rate=0.7, pre_10m_team_kills=2.5)
    ms = compute_team_champion_metrics(games[:5], shallow, support_avg_kills=0.4, first_blood_rate=0.3, first_tower_rate=0.3, pre_10m_team_kills=0.9)
    assert 0.2 <= ms["champion_pool_depth"] < md["champion_pool_depth"] <= 1.0 and len(md["top_champions"]) <= 5
    assert md["support_kill_aggression"] > ms["support_kill_aggression"] and md["early_agency_score"] > ms["early_agency_score"]

    now = datetime(2026, 10, 20, 12, 0, tzinfo=timezone.utc)
    lck = [_g(f"L{i}", tournament="LCK 2026 Summer", league="LCK", date_utc=f"2026-10-{19 - i:02d} 12:00:00", blue_team="T1", red_team="KT", gold_diff_at_15_blue=2400) for i in range(4)]
    erl = [_g("E1", tournament="LCK Challengers 2026", league="LCK CL", tier=2, blue_team="T1 EA", red_team="DK CL")]
    lec = [_g("EU1", tournament="LEC 2026 Summer", league="LEC", tier=1, blue_team="G2", red_team="FNC", gold_diff_at_15_blue=300)]
    assert (infer_region_code(lck), infer_region_code(erl), infer_region_code(lec), infer_region_code([], "LoL Caster Cup")) == ("LCK", "ERL_T2", "LEC", "SHOWMATCH")
    assert compute_region_elo_offset("LCK", lck, ["T1"]) > compute_region_elo_offset("LEC", lec, ["G2"]) > compute_region_elo_offset("ERL_T2", erl, ["T1 EA"])
    assert compute_schedule_fatigue(lck, now) == (24.0, 3)
    assert is_marquee_brand("T1") and is_marquee_brand("Karmine Corp", ["KC"]) and not is_marquee_brand("Babos Gaming")


def test_gol_dilution_guard_and_api_contract() -> None:
    now = datetime(2026, 10, 20, 12, 0, tzinfo=timezone.utc)
    res_a = EntityResolutionResult(raw_name="T1", canonical_name="T1", confidence=0.98, method="exact_alias", is_low_data=False)
    res_b = EntityResolutionResult(raw_name="G2", canonical_name="G2 Esports", leaguepedia_aliases=["G2"], confidence=0.96, method="exact_alias", is_low_data=False)
    games_many = [_g(f"A{i}", tournament="LCK 2026 Summer", league="LCK", date_utc=f"2026-10-{19 - i:02d} 10:00:00", blue_team="T1", red_team="GEN", blue_kills=10, red_kills=8, duration_min=28.0) for i in range(10)]
    games_few = [_g(f"B{i}", tournament="LEC 2026 Summer", league="LEC", date_utc=f"2026-10-{19 - i:02d} 10:00:00", blue_team="G2 Esports", red_team="FNC", blue_kills=10, red_kills=8, duration_min=28.0) for i in range(4)]
    old_gol = GolTeamSummary(team_name="T1", gol_team_id="1", games_played=40, kills_per_game=20.0, deaths_per_game=20.0, avg_duration_min=40.0)
    assert aggregate_team_stats(res_a, games_many, [], gol_summary=old_gol, now=now, latest_patch_prefix="16.18").avg_total_kills == pytest.approx(18.0, abs=0.5)
    assert aggregate_team_stats(res_b, games_few, [], gol_summary=old_gol, now=now, latest_patch_prefix="16.18").avg_total_kills > 30.0

    t_games = [_g("W1", blue_picks=["Orianna", "Vi", "KSante", "Kai'Sa", "Rell"], blue_bans=["Aurora", "Yone", "Skarner", "Kalista", "Ziggs"])]
    payload = build_match_historical_context(
        match_id="m_w", tournament="Worlds 2026 Main Event/BO3", bo_format="BO3", res_a=res_a, res_b=res_b,
        games_a=games_many + t_games, games_b=games_few + t_games, players_a=[], players_b=[], tournament_games=t_games, now=now,
    ).to_api_historical_stats()
    assert payload["prop_reliability"] <= payload["data_reliability"]
    assert {"tournament_name", "patch_version", "patch_source", "stage", "is_fearless_draft", "games_played", "effective_stage_games", "meta_maturity", "blue_side_wr", "avg_total_kills", "avg_duration_min", "avg_total_dragons", "avg_total_barons", "avg_total_towers"} <= set(payload["tournament_meta"])
    assert {"sample_games", "top_picks", "top_bans", "unique_champions_picked"} <= set(payload["champion_meta"])
    expected_team_keys = {"patch_version", "patch_games_count", "in_tournament_games", "region_code", "region_elo_offset", "champion_pool_depth", "support_kill_aggression", "early_agency_score", "avg_dragons_for", "avg_dragons_against", "first_dragon_rate", "avg_barons_for", "avg_barons_against", "first_baron_rate", "avg_towers_for", "avg_towers_against", "first_tower_rate", "rest_hours", "maps_played_last_72h", "is_marquee_brand", "top_champions"}
    assert expected_team_keys <= set(payload["team_comparison"]["team_a"]) and expected_team_keys <= set(payload["team_comparison"]["team_b"])


@pytest.mark.asyncio
async def test_service_outright_skips_two_team_lookup_and_scores_from_tournament(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = LolStatsService(cache_db_path=tmp_path / "cache.db")
    tourn_40 = [
        _g(f"W_{i}", blue_kills=10 + (i % 15), red_kills=6 + (i // 15), blue_picks=["Orianna", "Vi", "KSante", "Kai'Sa", "Rell"], blue_bans=["Aurora", "Yone"])
        for i in range(40)
    ]

    async def fail_if_called(*_a, **_kw):
        raise AssertionError("2-team lookup must not run for OUTRIGHT")

    monkeypatch.setattr(svc.resolver, "resolve_team", fail_if_called)
    monkeypatch.setattr(svc.leaguepedia, "fetch_games_for_teams", fail_if_called)
    monkeypatch.setattr(svc.leaguepedia, "fetch_players_for_teams", fail_if_called)

    async def fake_tourn_40(_t, **_kw):
        return tourn_40

    monkeypatch.setattr(svc.leaguepedia, "fetch_tournament_games", fake_tourn_40)
    ctx_out = await svc.get_match_context("Worlds 2026 Main Event", "Chung cuộc", tournament="Worlds 2026 Main Event", bo_format="OUTRIGHT", match_id="m_out")
    assert ctx_out.data_reliability == pytest.approx(40.0 / 58.0, abs=0.01)
    assert ctx_out.prop_reliability > 0.50 and ctx_out.is_low_data_warning is False
    assert ctx_out.champion_meta.sample_games == 40 and not any("Chung cuộc" in w for w in ctx_out.warnings)

    async def fake_tourn_2(_t, **_kw):
        return tourn_40[:2]

    monkeypatch.setattr(svc.leaguepedia, "fetch_tournament_games", fake_tourn_2)
    ctx_thin = await svc.get_match_context("Worlds 2026 Main Event", "Chung cuộc", tournament="Worlds 2026 Main Event", bo_format="OUTRIGHT", match_id="m_thin")
    assert ctx_thin.data_reliability == pytest.approx(2.0 / 20.0, abs=0.01)
    assert ctx_thin.is_low_data_warning is True and not any("Chung cuộc" in w for w in ctx_thin.warnings)


@pytest.mark.asyncio
async def test_leaguepedia_canonical_tournament_fallback_and_pool_depth_discrimination(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.providers.lol_stats.service import infer_canonical_tournament

    # 1. Abbreviation mismatch: Raybet "Prime League 2nd Division Fall Playoffs" -> LP "PRM 2nd Division 26-27 Fall Playoffs"
    prm_games = [
        _g(f"PRM_{i}", tournament="PRM 2nd Division 26-27 Fall Playoffs", league="PRM", tier=2,
           date_utc=f"2026-12-{1 + i:02d} 18:00:00", patch="26.23", blue_kills=12 + i, red_kills=8 + (i % 5),
           blue_team="DKB XPERION NXT" if i % 2 == 0 else "The Bandits Prime",
           red_team="The Bandits Prime" if i % 2 == 0 else "Eintracht Spandau",
           blue_picks=["Ambessa", "Wukong", "Orianna", "Lucian", "Rell"], blue_bans=["Aurora", "Skarner"])
        for i in range(12)
    ]
    assert infer_canonical_tournament(
        "Prime League 2nd Division Fall Playoffs", prm_games, ["DKB XPERION NXT"], ["The Bandits Prime"]
    ) == "PRM 2nd Division 26-27 Fall Playoffs"

    # 2. Day-1 Worlds guard: T1 & GEN sharing recent LCK Summer games must NOT map "Worlds 2026 Main Event" to "LCK 2026 Summer"
    lck_games = [
        _g(f"LCK_{i}", tournament="LCK 2026 Summer", league="LCK", tier=1,
           date_utc=f"2026-09-2{i} 10:00:00", blue_team="T1", red_team="Gen.G")
        for i in range(4)
    ]
    assert infer_canonical_tournament("Worlds 2026 Main Event", lck_games, ["T1"], ["Gen.G"]) == ""

    # 3. End-to-end LolStatsService fallback populates tournament_meta, champion_meta, and in_tournament_games
    svc = LolStatsService(cache_db_path=tmp_path / "cache_fb.db")
    res_a = EntityResolutionResult(raw_name="DKB XPERION NXT", canonical_name="DKB XPERION NXT", confidence=0.98, method="exact_alias", is_low_data=False)
    res_b = EntityResolutionResult(raw_name="The Bandits Prime", canonical_name="The Bandits Prime", confidence=0.98, method="exact_alias", is_low_data=False)

    async def fake_resolve(name: str, **_kw):
        return res_a if "DKB" in name else res_b

    async def fake_fetch_games(_names, **_kw):
        return prm_games

    async def fake_fetch_players(_names, **_kw):
        return []

    async def fake_fetch_tourn(t_name: str, **_kw):
        return prm_games if t_name.startswith("PRM 2nd Division") else []

    async def fake_tourn_teams(_kw):
        return []

    monkeypatch.setattr(svc.resolver, "resolve_team", fake_resolve)
    monkeypatch.setattr(svc.leaguepedia, "fetch_games_for_teams", fake_fetch_games)
    monkeypatch.setattr(svc.leaguepedia, "fetch_players_for_teams", fake_fetch_players)
    monkeypatch.setattr(svc.leaguepedia, "fetch_tournament_games", fake_fetch_tourn)
    monkeypatch.setattr(svc.leaguepedia, "fetch_tournament_teams", fake_tourn_teams)
    ctx = await svc.get_match_context("DKB XPERION NXT", "The Bandits Prime", tournament="Prime League 2nd Division Fall Playoffs", bo_format="BO5", match_id="m_prm")
    assert ctx.tournament_meta.games_played == 12
    assert ctx.champion_meta.sample_games == 12
    assert ctx.team_a.in_tournament_games == 6 and ctx.team_b.in_tournament_games == 12
    assert ctx.tournament_meta.meta_maturity > 0.60

    # 4. Ampersand vs "and" fallback in LeaguepediaClient.fetch_tournament_games
    lp_client = LeaguepediaClient(RateLimitedHttpClient(cache=DiskCache(tmp_path / "cache_amp.db")))
    seen_wheres: list[str] = []

    async def fake_amp_cargo(**kwargs):
        seen_wheres.append(kwargs["where"])
        if "&" in kwargs["where"]:
            return [{"GameId": "CH1", "Tournament": "LoL Caster & Host Championship 2026", "DateTime UTC": "2026-12-08 12:00:00", "Team1": "WEG", "Team2": "OIG", "WinTeam": "WEG", "Team1Kills": "18", "Team2Kills": "12", "Gamelength Number": "30.0", "Patch": "26.23"}]
        return []

    monkeypatch.setattr(lp_client, "cargo_query", fake_amp_cargo)
    amp_games = await lp_client.fetch_tournament_games("LOL Caster and Host Championship")
    assert len(amp_games) == 1 and len(seen_wheres) == 2

    # 5. champion_pool_depth separates 5-champ/role from 12-champ/role rosters without saturating at 1.0
    roles = ("TOP", "JUNGLE", "MID", "BOT", "SUPPORT")
    p5 = [PlayerGameStat(game_id=f"P5_{i}", player_name=r, team="FivePool", role=r, champion=f"C{i}", won=True) for r in roles for i in range(5)]
    p12 = [PlayerGameStat(game_id=f"P12_{i}", player_name=r, team="DeepPool", role=r, champion=f"C{i}", won=True) for r in roles for i in range(12)]
    d5 = compute_team_champion_metrics([], p5)["champion_pool_depth"]
    d12 = compute_team_champion_metrics([], p12)["champion_pool_depth"]
    assert 0.45 < d5 < 0.65
    assert 0.78 < d12 < 0.95
    assert (d12 - d5) > 0.25


def test_stale_team_history_decays_reliability_and_caps_in_tournament_games() -> None:
    from datetime import timedelta

    now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    res_kanji = EntityResolutionResult(
        raw_name="Kanji Esports AKA",
        canonical_name="Kanji Esports",
        leaguepedia_page="Kanji Esports",
        leaguepedia_aliases=["Kanji Esports", "Kanji Esports AKA"],
        confidence=0.94,
        method="fuzzy_trigram",
        is_low_data=False,
    )
    res_active = EntityResolutionResult(
        raw_name="BvP",
        canonical_name="BvP",
        leaguepedia_page="BvP",
        leaguepedia_aliases=["BvP"],
        confidence=0.95,
        method="exact_alias",
        is_low_data=False,
    )

    # 1. Regression for match 38486947: 28 games from 396 days ago (>180d & >90d)
    stale_dt = (now - timedelta(days=396)).strftime("%Y-%m-%d %H:%M:%S")
    stale_games_a = [
        _g(
            f"STALE_{i}",
            tournament="PRM 2nd Division 2025 Fall Relegation",
            league="PRM",
            tier=2,
            date_utc=stale_dt,
            patch="15.20",
            blue_team="Kanji Esports",
            red_team=f"Opp{i}",
        )
        for i in range(28)
    ]
    recent_games_b = [
        _g(
            f"ACT_{i}",
            tournament="PRM 2nd Division 2026 Fall Relegation",
            league="PRM",
            tier=2,
            date_utc=(now - timedelta(days=2 + (i % 10))).strftime("%Y-%m-%d %H:%M:%S"),
            patch="26.23",
            blue_team="BvP",
            red_team=f"Rival{i}",
        )
        for i in range(18)
    ]
    tourn_games = recent_games_b[:4]
    ctx_stale = build_match_historical_context(
        match_id="38486947",
        tournament="Prime League 2nd Division Fall Relegation",
        bo_format="BO3",
        res_a=res_kanji,
        res_b=res_active,
        games_a=stale_games_a,
        games_b=recent_games_b,
        players_a=[],
        players_b=[],
        tournament_games=tourn_games,
        canonical_tournament="PRM 2nd Division 2026 Fall Relegation",
        now=now,
    )
    assert ctx_stale.team_a.games_played == 28
    assert ctx_stale.team_a.rest_hours is not None and ctx_stale.team_a.rest_hours > 9000.0
    assert ctx_stale.team_a.in_tournament_games == 0
    assert ctx_stale.team_a.effective_sample_size <= 0.1
    assert ctx_stale.data_reliability <= 0.20
    assert ctx_stale.data_reliability_label == "low"
    assert ctx_stale.is_low_data_warning is True
    assert any("180 ngày" in w for w in ctx_stale.warnings)

    # 2. Mid-stale window (120 days: > 90d/2160h, <= 180d): in_tournament_games counts, but reliability capped < 0.40
    mid_stale_dt = (now - timedelta(days=120)).strftime("%Y-%m-%d %H:%M:%S")
    mid_games_a = [
        _g(
            f"MID_{i}",
            tournament="PRM 2nd Division 2026 Summer",
            league="PRM",
            tier=2,
            date_utc=mid_stale_dt,
            patch="26.20",
            blue_team="Kanji Esports",
            red_team=f"Opp{i}",
        )
        for i in range(20)
    ]
    ctx_mid = build_match_historical_context(
        match_id="m_mid_stale",
        tournament="Prime League 2nd Division Fall Relegation",
        bo_format="BO3",
        res_a=res_kanji,
        res_b=res_active,
        games_a=mid_games_a,
        games_b=recent_games_b,
        players_a=[],
        players_b=[],
        tournament_games=tourn_games,
        canonical_tournament="PRM 2nd Division 2026 Summer",
        now=now,
    )
    assert ctx_mid.team_a.in_tournament_games == 20
    assert ctx_mid.data_reliability <= 0.35
    assert ctx_mid.is_low_data_warning is True
    assert any("90 ngày" in w for w in ctx_mid.warnings)

    # 3. Both teams active recently -> high reliability & recent in_tournament_games preserved
    recent_games_a = [
        _g(
            f"ACTA_{i}",
            tournament="PRM 2nd Division 2026 Fall Relegation",
            league="PRM",
            tier=2,
            date_utc=(now - timedelta(days=2 + (i % 10))).strftime("%Y-%m-%d %H:%M:%S"),
            patch="26.23",
            blue_team="Kanji Esports",
            red_team=f"RivalA{i}",
        )
        for i in range(18)
    ]
    ctx_fresh = build_match_historical_context(
        match_id="m_fresh",
        tournament="Prime League 2nd Division Fall Relegation",
        bo_format="BO3",
        res_a=res_kanji,
        res_b=res_active,
        games_a=recent_games_a,
        games_b=recent_games_b,
        players_a=[],
        players_b=[],
        tournament_games=tourn_games,
        canonical_tournament="PRM 2nd Division 2026 Fall Relegation",
        now=now,
    )
    assert ctx_fresh.team_a.in_tournament_games == 18
    assert ctx_fresh.team_a.effective_sample_size > 14.0
    assert ctx_fresh.data_reliability >= 0.72
    assert ctx_fresh.data_reliability_label == "high"


@pytest.mark.asyncio
async def test_outright_recency_filter_team_elo_ratings_and_sll_showmatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import timedelta
    from types import SimpleNamespace

    from backend.providers.lol_stats.entity_resolver import CURATED_ALIASES, is_showmatch_tournament
    from backend.providers.lol_stats.models import TeamRatingSummary
    from backend.scheduler.upcoming_match_resume import extract_qualifying_upcoming_matches

    assert CURATED_ALIASES["navi"] == "Natus Vincere"

    for sll_name in ("SLL", "SLL Winter", "SLL 2026 Winter", "SOOP LoL Winter", "SOOP LOL League"):
        assert is_showmatch_tournament(sll_name) is True
    for pro_name in ("LPL", "LCK", "LEC", "LCS", "PCS", "VCS", "Worlds 2026", "MSI", "asllan cup"):
        assert is_showmatch_tournament(pro_name) is False

    now = datetime(2026, 12, 20, 4, 0, tzinfo=timezone.utc)
    upcoming = extract_qualifying_upcoming_matches(
        [
            SimpleNamespace(match_id="sll_1", tournament_name="SLL Winter", bo_type=3, bo_format="BO3", team_home="JGC", team_away="BBYT", start_time=now + timedelta(hours=5)),
            SimpleNamespace(match_id="lec_1", tournament_name="LEC Winter", bo_type=3, bo_format="BO3", team_home="KC", team_away="G2", start_time=now + timedelta(hours=8)),
        ],
        now_utc=now,
    )
    assert [m["match_id"] for m in upcoming] == ["lec_1"]

    svc = LolStatsService(cache_db_path=tmp_path / "cache_out.db", oe_api_url="http://oe-api:8080")
    stale_lec = [
        _g(f"LEC26_{i}", source="oracles_elixir", tournament="LEC 2026 Summer", league="LEC", date_utc="2026-08-25 16:00:00", patch="26.17")
        for i in range(40)
    ]

    async def empty_lp(*_a, **_kw):
        return []

    seen_lookbacks: list[int] = []
    rating_map = {
        "KC": TeamRatingSummary(team_norm="karmine corp", team_name="Karmine Corp", global_elo=1620.0, games_rated=45),
        "G2": TeamRatingSummary(team_norm="g2 esports", team_name="G2 Esports", global_elo=1650.0, games_rated=50),
        "MKOI": TeamRatingSummary(team_norm="movistar koi", team_name="Movistar KOI", global_elo=1590.0, games_rated=40),
        "FNC": TeamRatingSummary(team_norm="fnatic", team_name="Fnatic", global_elo=1560.0, games_rated=40),
        "NAVI": TeamRatingSummary(team_norm="natus vincere", team_name="Natus Vincere", global_elo=1480.0, games_rated=30),
    }

    async def fake_bundle(**kw):
        if kw.get("include_tournament_games"):
            seen_lookbacks.append(int(kw.get("tournament_lookback_days") or 0))
            return {
                "available": True,
                "source": "oe_api",
                "team_a_games": [],
                "team_b_games": [],
                "tournament_games": stale_lec,
                "resolved_patch": "26.17",
                "patch_champion_priors": None,
                "team_a_rating": None,
                "team_b_rating": None,
                "data_as_of": "2026-08-25 16:00:00",
                "last_synced_at": "2026-12-20 00:00:00",
                "sync_meta": {},
            }
        a_key = (kw.get("team_a_aliases") or [""])[0]
        b_key = (kw.get("team_b_aliases") or [""])[0]
        return {
            "available": True,
            "source": "oe_api",
            "team_a_games": [],
            "team_b_games": [],
            "tournament_games": [],
            "resolved_patch": "",
            "patch_champion_priors": None,
            "team_a_rating": rating_map.get(a_key),
            "team_b_rating": rating_map.get(b_key),
            "data_as_of": "2026-08-25 16:00:00",
            "last_synced_at": "2026-12-20 00:00:00",
            "sync_meta": {},
        }

    monkeypatch.setattr(svc.leaguepedia, "fetch_tournament_games", empty_lp)
    monkeypatch.setattr(svc.oe_source, "fetch_match_bundle", fake_bundle)

    ctx = await svc.get_match_context(
        "LEC Winter",
        "Chung cuộc",
        tournament="LEC Winter",
        bo_format="OUTRIGHT",
        match_id="38489053",
        outright_teams=["KC", "G2", "MKOI", "FNC", "NAVI"],
        now=now,
    )
    assert seen_lookbacks == [90]
    assert ctx.tournament_meta.games_played == 0
    assert ctx.data_reliability == pytest.approx(0.05)
    assert ctx.is_low_data_warning is True
    assert ctx.tournament_meta.team_elo_ratings == {
        "KC": 1620.0,
        "G2": 1650.0,
        "MKOI": 1590.0,
        "FNC": 1560.0,
        "NAVI": 1480.0,
    }
