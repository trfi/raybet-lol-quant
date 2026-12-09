from __future__ import annotations

import math
import re
from collections import defaultdict
from datetime import datetime, timezone

import numpy as np

from .entity_resolver import normalize_name
from .models import (
    EntityResolutionResult,
    GameRecord,
    GolTeamSummary,
    H2HRecentMatch,
    H2HSummary,
    KillBucket,
    MatchHistoricalContext,
    PlayerGameStat,
    PlayerPropProfile,
    ReliabilityLabel,
    RoleType,
    TeamAggregateStats,
)


ROLE_ORDER: dict[RoleType, int] = {
    "TOP": 0,
    "JUNGLE": 1,
    "MID": 2,
    "BOT": 3,
    "SUPPORT": 4,
    "UNKNOWN": 5,
}
CANONICAL_ROLES: tuple[RoleType, ...] = ("TOP", "JUNGLE", "MID", "BOT", "SUPPORT")
ROLE_KILL_PRIORS: tuple[float, ...] = (0.21, 0.22, 0.27, 0.25, 0.05)
ROLE_DEATH_PRIORS: tuple[float, ...] = (0.21, 0.21, 0.18, 0.17, 0.23)
_PATCH_RE = re.compile(r"(\d+\.\d+)")


def _patch_prefix(patch: str) -> str:
    raw = (patch or "").strip()
    if not raw:
        return ""
    m = _PATCH_RE.search(raw)
    if m:
        return m.group(1)
    parts = [p for p in raw.split(".") if p]
    return ".".join(parts[:2]) if len(parts) >= 2 else raw


def _parse_utc(date_str: str) -> datetime | None:
    if not date_str:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d"):
        try:
            return datetime.strptime(date_str[:19], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _decay_weight(date_str: str, now: datetime, half_life_days: float = 45.0) -> float:
    dt = _parse_utc(date_str)
    if not dt:
        return 0.5
    age_days = max(0.0, (now - dt).total_seconds() / 86400.0)
    return math.exp(-math.log(2.0) * age_days / half_life_days)


def _weighted_mean_std(values: list[float], weights: list[float], default_mean: float, default_std: float) -> tuple[float, float]:
    if not values:
        return default_mean, default_std
    arr = np.asarray(values, dtype=float)
    w = np.asarray(weights, dtype=float)
    w_sum = float(np.sum(w))
    if w_sum <= 0:
        return float(np.mean(arr)), float(np.std(arr)) if len(arr) > 1 else default_std
    mean = float(np.sum(arr * w) / w_sum)
    var = float(np.sum(w * (arr - mean) ** 2) / w_sum)
    return mean, max(0.5, math.sqrt(max(var, 0.0)))


def _bo3_win_prob(p: float) -> float:
    return p * p * (3.0 - 2.0 * p)


def _bo5_win_prob(p: float) -> float:
    return (p ** 3) * (10.0 - 15.0 * p + 6.0 * p * p)


def _matches_alias(team_name: str, aliases: list[str]) -> bool:
    t_norm = normalize_name(team_name)
    return any(t_norm == normalize_name(a) for a in aliases if a)


def _dedupe_games(games: list[GameRecord]) -> list[GameRecord]:
    by_key: dict[str, GameRecord] = {}
    for g in games:
        key = f"{g.date_utc[:10]}|{normalize_name(g.blue_team)}|{normalize_name(g.red_team)}|{g.blue_kills}|{g.red_kills}"
        existing = by_key.get(key)
        if existing is None or (g.kills_at_10_blue is not None and existing.kills_at_10_blue is None):
            by_key[key] = g
    return sorted(by_key.values(), key=lambda x: x.date_utc, reverse=True)


def aggregate_team_stats(
    resolution: EntityResolutionResult,
    raw_games: list[GameRecord],
    raw_players: list[PlayerGameStat],
    gol_summary: GolTeamSummary | None = None,
    now: datetime | None = None,
    latest_patch_prefix: str = "",
) -> TeamAggregateStats:
    ref_now = now or datetime.now(timezone.utc)
    aliases = list(dict.fromkeys([resolution.canonical_name, resolution.raw_name, *resolution.leaguepedia_aliases]))
    games = _dedupe_games(
        [g for g in raw_games if _matches_alias(g.blue_team, aliases) or _matches_alias(g.red_team, aliases)]
    )

    if not games and gol_summary and gol_summary.games_played > 0:
        avg_total = gol_summary.kills_per_game + gol_summary.deaths_per_game
        fb = gol_summary.first_blood_rate if gol_summary.first_blood_rate is not None else 0.5
        ft = gol_summary.first_tower_rate if gol_summary.first_tower_rate is not None else 0.5
        pre10 = max(1.6, min(6.0, avg_total * 0.13 * (0.9 + 0.2 * fb)))
        p = gol_summary.win_rate
        base_rd = round(max(65.0, 200.0 / math.sqrt(1.0 + 0.25 * gol_summary.games_played)), 1)
        return TeamAggregateStats(
            team_name=resolution.raw_name,
            resolved_name=resolution.canonical_name,
            games_played=gol_summary.games_played,
            decayed_win_rate=p,
            win_rate_last_10=p,
            blue_side_wr=min(0.95, p + 0.03),
            red_side_wr=max(0.05, p - 0.03),
            elo_rating=1500.0 + 400.0 * math.log10(max(0.05, p) / max(0.05, 1.0 - min(0.95, p))),
            glicko_rd=base_rd,
            avg_kills_for=gol_summary.kills_per_game,
            avg_kills_against=gol_summary.deaths_per_game,
            avg_total_kills=avg_total,
            pre_10m_kills=pre10,
            pre_10m_team_kills=pre10 * (gol_summary.kills_per_game / max(1.0, avg_total)),
            early_stats_source="proxy",
            first_blood_rate=fb,
            first_to_5_kills_rate=max(0.15, min(0.85, 0.5 * p + 0.5 * fb)),
            first_to_10_kills_rate=max(0.15, min(0.85, 0.65 * p + 0.35 * fb)),
            first_tower_rate=ft,
            avg_game_duration_min=gol_summary.avg_duration_min,
            bo3_win_rate=_bo3_win_prob(p),
            bo5_win_rate=_bo5_win_prob(p),
        )

    resolved_patch = latest_patch_prefix or next((_patch_prefix(g.patch) for g in games if _patch_prefix(g.patch)), "")
    patch_games_count = sum(1 for g in games if resolved_patch and _patch_prefix(g.patch) == resolved_patch)

    wins: list[float] = []
    weights: list[float] = []
    blue_wins: list[float] = []
    red_wins: list[float] = []
    kills_for: list[float] = []
    kills_against: list[float] = []
    total_kills: list[float] = []
    durations: list[float] = []
    duration_weights: list[float] = []
    direct_pre10_total: list[float] = []
    direct_pre10_team: list[float] = []
    fb_hits: list[float] = []
    ft_hits: list[float] = []
    surviving_vals: list[float] = []

    for g in games:
        is_blue = _matches_alias(g.blue_team, aliases)
        team_side = "blue" if is_blue else "red"
        won = 1.0 if g.winner_side == team_side else 0.0
        g_patch = _patch_prefix(g.patch)
        is_old_patch = bool(resolved_patch and g_patch and g_patch != resolved_patch)
        w = _decay_weight(g.date_utc, ref_now, half_life_days=20.0 if is_old_patch else 45.0)
        if is_old_patch:
            w *= 0.65
        kf = float(g.blue_kills if is_blue else g.red_kills)
        ka = float(g.red_kills if is_blue else g.blue_kills)

        wins.append(won)
        weights.append(w)
        if is_blue:
            blue_wins.append(won)
        else:
            red_wins.append(won)
        kills_for.append(kf)
        kills_against.append(ka)
        total_kills.append(kf + ka)
        if g.duration_min > 10.0:
            durations.append(g.duration_min)
            duration_weights.append(w)
        if g.kills_at_10_blue is not None and g.kills_at_10_red is not None:
            direct_pre10_total.append(float(g.kills_at_10_blue + g.kills_at_10_red))
            direct_pre10_team.append(float(g.kills_at_10_blue if is_blue else g.kills_at_10_red))
        if g.first_blood_side in ("blue", "red"):
            fb_hits.append(1.0 if g.first_blood_side == team_side else 0.0)
        if g.first_tower_side in ("blue", "red"):
            ft_hits.append(1.0 if g.first_tower_side == team_side else 0.0)
        if won == 1.0:
            dominance = max(-10.0, min(15.0, kf - ka))
            surviving_vals.append(max(1.8, min(4.6, 2.9 + 0.08 * dominance)))

    decayed_wr, _ = _weighted_mean_std(wins, weights, 0.5, 0.2)
    n = len(games)
    shrunk_wr = (decayed_wr * n + 0.5 * 6.0) / (n + 6.0) if n > 0 else 0.5
    last10 = float(np.mean(wins[:10])) if wins else 0.5
    blue_wr = float(np.mean(blue_wins)) if blue_wins else min(0.95, shrunk_wr + 0.025)
    red_wr = float(np.mean(red_wins)) if red_wins else max(0.05, shrunk_wr - 0.025)

    kf_mean, kf_std = _weighted_mean_std(kills_for, weights, 13.0, 5.0)
    ka_mean, ka_std = _weighted_mean_std(kills_against, weights, 13.0, 5.0)
    tot_mean, tot_std = _weighted_mean_std(total_kills, weights, 26.0, 6.8)
    dur_mean, dur_std = _weighted_mean_std(durations, duration_weights, 31.5, 4.5)

    if gol_summary and gol_summary.games_played > n:
        alpha = n / (n + gol_summary.games_played)
        kf_mean = alpha * kf_mean + (1 - alpha) * gol_summary.kills_per_game
        ka_mean = alpha * ka_mean + (1 - alpha) * gol_summary.deaths_per_game
        tot_mean = kf_mean + ka_mean
        dur_mean = alpha * dur_mean + (1 - alpha) * gol_summary.avg_duration_min

    fb_rate = (
        float(np.mean(fb_hits))
        if fb_hits
        else (gol_summary.first_blood_rate if gol_summary and gol_summary.first_blood_rate is not None else max(0.25, min(0.75, 0.35 + 0.30 * shrunk_wr)))
    )
    ft_rate = (
        float(np.mean(ft_hits))
        if ft_hits
        else (gol_summary.first_tower_rate if gol_summary and gol_summary.first_tower_rate is not None else shrunk_wr)
    )

    if direct_pre10_total:
        pre10_total = float(np.mean(direct_pre10_total))
        pre10_team = float(np.mean(direct_pre10_team))
        early_source = "direct" if len(direct_pre10_total) >= 5 else "hybrid"
    else:
        pace_factor = 31.0 / max(22.0, dur_mean)
        pre10_total = max(1.6, min(6.2, tot_mean * 0.132 * pace_factor))
        pre10_team = pre10_total * (kf_mean / max(1.0, tot_mean))
        early_source = "proxy"

    kill_share = kf_mean / max(1.0, tot_mean)
    first_5_rate = max(0.15, min(0.88, 0.55 * kill_share + 0.25 * fb_rate + 0.20 * shrunk_wr))
    first_10_rate = max(0.15, min(0.90, 0.50 * kill_share + 0.35 * shrunk_wr + 0.15 * ft_rate))

    team_players = [p for p in raw_players if _matches_alias(p.team, aliases)]
    roster_profiles, sup_avg, sup_std, max_k_avg, max_k_std, max_d_avg, max_d_std, role_kill_shares, role_death_shares = _aggregate_players(
        resolution.canonical_name, team_players, kf_mean, ka_mean
    )
    roster_continuity = _compute_roster_continuity(games, team_players, ref_now)

    elo_clamped = max(0.08, min(0.92, shrunk_wr))
    elo = 1500.0 + 400.0 * math.log10(elo_clamped / (1.0 - elo_clamped))
    base_rd = max(65.0, 200.0 / math.sqrt(1.0 + 0.25 * n))
    if roster_continuity < 0.70:
        glicko_rd = round(min(260.0, base_rd * (1.0 + (0.70 - roster_continuity) * 1.5)), 1)
    else:
        glicko_rd = round(base_rd, 1)

    return TeamAggregateStats(
        team_name=resolution.raw_name,
        resolved_name=resolution.canonical_name,
        games_played=n,
        decayed_win_rate=decayed_wr,
        win_rate_last_10=last10,
        blue_side_wr=blue_wr,
        red_side_wr=red_wr,
        blue_games=len(blue_wins),
        red_games=len(red_wins),
        elo_rating=round(elo, 1),
        glicko_rd=glicko_rd,
        avg_kills_for=kf_mean,
        std_kills_for=kf_std,
        avg_kills_against=ka_mean,
        std_kills_against=ka_std,
        avg_total_kills=tot_mean,
        std_total_kills=tot_std,
        pre_10m_kills=pre10_total,
        pre_10m_team_kills=pre10_team,
        early_stats_source=early_source,
        first_blood_rate=fb_rate,
        first_to_5_kills_rate=first_5_rate,
        first_to_10_kills_rate=first_10_rate,
        first_tower_rate=ft_rate,
        avg_game_duration_min=dur_mean,
        std_game_duration_min=dur_std,
        support_avg_kills=sup_avg,
        support_std_kills=sup_std,
        max_player_kills_avg=max_k_avg,
        max_player_kills_std=max_k_std,
        max_player_deaths_avg=max_d_avg,
        max_player_deaths_std=max_d_std,
        surviving_champions_est=float(np.mean(surviving_vals)) if surviving_vals else 3.2,
        bo3_win_rate=_bo3_win_prob(shrunk_wr),
        bo5_win_rate=_bo5_win_prob(shrunk_wr),
        role_kill_shares=role_kill_shares,
        role_death_shares=role_death_shares,
        patch_version=resolved_patch,
        patch_games_count=patch_games_count,
        roster_continuity=roster_continuity,
        active_roster=roster_profiles,
        recent_game_ids=[g.game_id for g in games[:15]],
    )


def _compute_role_shares(
    by_game: dict[str, list[PlayerGameStat]],
    team_avg_kills: float,
    team_avg_deaths: float,
) -> tuple[list[float], list[float]]:
    kill_obs: dict[RoleType, list[float]] = {r: [] for r in CANONICAL_ROLES}
    death_obs: dict[RoleType, list[float]] = {r: [] for r in CANONICAL_ROLES}

    complete_games = 0
    for glist in by_game.values():
        known = [p for p in glist if p.role in kill_obs]
        if len(known) >= 4:
            complete_games += 1
            tk = sum(p.kills for p in known)
            td = sum(p.deaths for p in known)
            if tk > 0:
                for p in known:
                    kill_obs[p.role].append(p.kills / tk)
            if td > 0:
                for p in known:
                    death_obs[p.role].append(p.deaths / td)

    if complete_games == 0:
        for glist in by_game.values():
            for p in glist:
                if p.role in kill_obs:
                    kill_obs[p.role].append(max(0.01, min(0.65, p.kills / max(1.0, team_avg_kills))))
                    death_obs[p.role].append(max(0.01, min(0.65, p.deaths / max(1.0, team_avg_deaths))))

    prior_strength = 12.0
    raw_k: list[float] = []
    raw_d: list[float] = []
    for role, pk, pd in zip(CANONICAL_ROLES, ROLE_KILL_PRIORS, ROLE_DEATH_PRIORS):
        ko = kill_obs[role]
        do = death_obs[role]
        nk = len(ko)
        nd = len(do)
        raw_k.append((sum(ko) + prior_strength * pk) / (nk + prior_strength))
        raw_d.append((sum(do) + prior_strength * pd) / (nd + prior_strength))

    sum_k = sum(raw_k) or 1.0
    sum_d = sum(raw_d) or 1.0
    norm_k = [round(v / sum_k, 4) for v in raw_k]
    norm_d = [round(v / sum_d, 4) for v in raw_d]
    norm_k[max(range(5), key=lambda i: norm_k[i])] = round(norm_k[max(range(5), key=lambda i: norm_k[i])] + (1.0 - sum(norm_k)), 4)
    norm_d[max(range(5), key=lambda i: norm_d[i])] = round(norm_d[max(range(5), key=lambda i: norm_d[i])] + (1.0 - sum(norm_d)), 4)
    return norm_k, norm_d


def _compute_roster_continuity(
    games: list[GameRecord],
    team_players: list[PlayerGameStat],
    ref_now: datetime,
) -> float:
    if not games or not team_players:
        return 1.0
    players_by_game: dict[str, set[str]] = defaultdict(set)
    for p in team_players:
        pname = (p.player_name or "").strip().lower()
        if pname and p.game_id:
            players_by_game[p.game_id].add(pname)

    anchor_dt = next((dt for g in games if (dt := _parse_utc(g.date_utc)) is not None), ref_now)
    window_rosters: list[set[str]] = []
    for g in games:
        rset = players_by_game.get(g.game_id)
        if not rset or len(rset) < 3:
            continue
        dt = _parse_utc(g.date_utc)
        if dt is not None and (anchor_dt - dt).total_seconds() > 45.0 * 86400.0:
            continue
        window_rosters.append(rset)

    if len(window_rosters) < 2:
        return 1.0

    latest = window_rosters[0]
    overlaps = [len(latest & prev) / max(len(latest), len(prev), 1) for prev in window_rosters[1:]]
    return round(max(0.2, min(1.0, sum(overlaps) / len(overlaps))), 3)


def _aggregate_players(
    team_label: str,
    players: list[PlayerGameStat],
    team_avg_kills: float,
    team_avg_deaths: float = 13.0,
) -> tuple[list[PlayerPropProfile], float, float, float, float, float, float, list[float], list[float]]:
    if not players:
        return [], 0.9, 0.9, 6.5, 2.5, 5.0, 1.8, list(ROLE_KILL_PRIORS), list(ROLE_DEATH_PRIORS)

    by_game: dict[str, list[PlayerGameStat]] = defaultdict(list)
    by_player: dict[tuple[str, RoleType], list[PlayerGameStat]] = defaultdict(list)
    support_kills: list[float] = []
    max_kills_per_game: list[float] = []
    max_deaths_per_game: list[float] = []

    for p in players:
        by_game[p.game_id].append(p)
        by_player[(p.player_name, p.role)].append(p)
        if p.role == "SUPPORT":
            support_kills.append(float(p.kills))

    for glist in by_game.values():
        max_kills_per_game.append(float(max(p.kills for p in glist)))
        max_deaths_per_game.append(float(max(p.deaths for p in glist)))

    role_kill_shares, role_death_shares = _compute_role_shares(by_game, team_avg_kills, team_avg_deaths)

    profiles: list[PlayerPropProfile] = []
    for (pname, role), plist in by_player.items():
        if not pname:
            continue
        k_avg = float(np.mean([p.kills for p in plist]))
        k_std = float(np.std([p.kills for p in plist])) if len(plist) > 1 else 1.5
        d_avg = float(np.mean([p.deaths for p in plist]))
        d_std = float(np.std([p.deaths for p in plist])) if len(plist) > 1 else 1.4
        a_avg = float(np.mean([p.assists for p in plist]))
        profiles.append(
            PlayerPropProfile(
                team=team_label,
                player_name=pname,
                role=role,
                games=len(plist),
                avg_kills=round(k_avg, 2),
                std_kills=round(k_std, 2),
                avg_deaths=round(d_avg, 2),
                std_deaths=round(d_std, 2),
                avg_assists=round(a_avg, 2),
                kill_share_pct=round(100.0 * k_avg / max(1.0, team_avg_kills), 1),
            )
        )

    profiles.sort(key=lambda x: (ROLE_ORDER.get(x.role, 5), -x.games))
    top_profiles = profiles[:6]

    sup_avg = float(np.mean(support_kills)) if support_kills else 0.9
    sup_std = float(np.std(support_kills)) if len(support_kills) > 1 else 0.9
    mk_avg = float(np.mean(max_kills_per_game)) if max_kills_per_game else 6.5
    mk_std = float(np.std(max_kills_per_game)) if len(max_kills_per_game) > 1 else 2.5
    md_avg = float(np.mean(max_deaths_per_game)) if max_deaths_per_game else 5.0
    md_std = float(np.std(max_deaths_per_game)) if len(max_deaths_per_game) > 1 else 1.8
    return top_profiles, sup_avg, sup_std, mk_avg, mk_std, md_avg, md_std, role_kill_shares, role_death_shares


def build_h2h_summary(
    res_a: EntityResolutionResult,
    res_b: EntityResolutionResult,
    all_games: list[GameRecord],
) -> H2HSummary:
    aliases_a = [res_a.canonical_name, res_a.raw_name, *res_a.leaguepedia_aliases]
    aliases_b = [res_b.canonical_name, res_b.raw_name, *res_b.leaguepedia_aliases]

    h2h_games = _dedupe_games(
        [
            g
            for g in all_games
            if (_matches_alias(g.blue_team, aliases_a) and _matches_alias(g.red_team, aliases_b))
            or (_matches_alias(g.blue_team, aliases_b) and _matches_alias(g.red_team, aliases_a))
        ]
    )
    if not h2h_games:
        return H2HSummary()

    # Group individual maps into series by date + tournament
    series_map: dict[tuple[str, str], list[GameRecord]] = defaultdict(list)
    a_game_wins = 0
    b_game_wins = 0
    kills_list: list[int] = []

    for g in h2h_games:
        a_is_blue = _matches_alias(g.blue_team, aliases_a)
        a_won = (g.winner_side == "blue" and a_is_blue) or (g.winner_side == "red" and not a_is_blue)
        if a_won:
            a_game_wins += 1
        elif g.winner_side in ("blue", "red"):
            b_game_wins += 1
        kills_list.append(g.blue_kills + g.red_kills)
        series_map[(g.date_utc[:10], g.tournament)].append(g)

    recent_results: list[H2HRecentMatch] = []
    a_series_wins = 0
    b_series_wins = 0
    for (date_day, tourn), sgames in sorted(series_map.items(), reverse=True):
        aw = sum(
            1
            for g in sgames
            if (g.winner_side == "blue" and _matches_alias(g.blue_team, aliases_a))
            or (g.winner_side == "red" and _matches_alias(g.red_team, aliases_a))
        )
        bw = len(sgames) - aw
        if aw > bw:
            a_series_wins += 1
            winner_name = res_a.raw_name
        elif bw > aw:
            b_series_wins += 1
            winner_name = res_b.raw_name
        else:
            winner_name = "Draw"
        recent_results.append(
            H2HRecentMatch(
                date=date_day,
                tournament=tourn,
                score=f"{aw} - {bw}",
                winner=winner_name,
                avg_kills=round(float(np.mean([g.blue_kills + g.red_kills for g in sgames])), 1),
            )
        )

    return H2HSummary(
        total_matches=len(series_map),
        total_games=len(h2h_games),
        team_a_wins=a_series_wins,
        team_b_wins=b_series_wins,
        team_a_game_wins=a_game_wins,
        team_b_game_wins=b_game_wins,
        avg_total_kills=round(float(np.mean(kills_list)), 2) if kills_list else 0.0,
        recent_results=recent_results[:6],
    )


def build_kill_distribution(all_games: list[GameRecord], fallback_mean: float, fallback_std: float) -> list[KillBucket]:
    totals = [g.blue_kills + g.red_kills for g in all_games if (g.blue_kills + g.red_kills) > 0]
    if len(totals) < 6:
        # Smooth Gaussian fallback discretized into integer kill counts
        rng = np.random.default_rng(42)
        totals = [int(round(v)) for v in np.clip(rng.normal(fallback_mean, max(3.5, fallback_std), size=400), 8, 55)]

    n = len(totals)
    buckets = [
        ("<20", sum(1 for k in totals if k < 20)),
        ("20-24", sum(1 for k in totals if 20 <= k <= 24)),
        ("25-27", sum(1 for k in totals if 25 <= k <= 27)),
        ("28-32", sum(1 for k in totals if 28 <= k <= 32)),
        (">32", sum(1 for k in totals if k > 32)),
    ]
    return [KillBucket(bucket=label, prob_pct=round(100.0 * cnt / n, 1)) for label, cnt in buckets]


def build_match_historical_context(
    *,
    match_id: str,
    tournament: str,
    bo_format: str,
    res_a: EntityResolutionResult,
    res_b: EntityResolutionResult,
    games_a: list[GameRecord],
    games_b: list[GameRecord],
    players_a: list[PlayerGameStat],
    players_b: list[PlayerGameStat],
    gol_a: GolTeamSummary | None = None,
    gol_b: GolTeamSummary | None = None,
    sources_used: list[str] | None = None,
) -> MatchHistoricalContext:
    combined_games = _dedupe_games(games_a + games_b)
    latest_patch = next((_patch_prefix(g.patch) for g in combined_games if _patch_prefix(g.patch)), "")
    stats_a = aggregate_team_stats(res_a, games_a, players_a, gol_a, latest_patch_prefix=latest_patch)
    stats_b = aggregate_team_stats(res_b, games_b, players_b, gol_b, latest_patch_prefix=latest_patch)
    h2h = build_h2h_summary(res_a, res_b, combined_games)

    # Expected combined total kills: average of both teams' attack+defense tempo
    exp_kills_mean = 0.5 * (
        (stats_a.avg_kills_for + stats_b.avg_kills_against) * 0.5
        + (stats_b.avg_kills_for + stats_a.avg_kills_against) * 0.5
        + 0.5 * (stats_a.avg_total_kills + stats_b.avg_total_kills)
    )
    if h2h.total_games >= 2 and h2h.avg_total_kills > 0:
        w_h2h = min(0.25, h2h.total_games * 0.05)
        exp_kills_mean = (1.0 - w_h2h) * exp_kills_mean + w_h2h * h2h.avg_total_kills
    exp_kills_std = math.sqrt(0.5 * (stats_a.std_total_kills ** 2 + stats_b.std_total_kills ** 2))
    exp_pre10 = 0.5 * (stats_a.pre_10m_kills + stats_b.pre_10m_kills)

    kill_dist = build_kill_distribution(combined_games, exp_kills_mean, exp_kills_std)

    sample_a = stats_a.games_played
    sample_b = stats_b.games_played
    min_sample = min(sample_a, sample_b)
    sample_factor = min(1.0, min_sample / 15.0)
    conf_factor = min(res_a.confidence, res_b.confidence)
    reliability = round(max(0.05, min(0.98, 0.70 * sample_factor + 0.30 * conf_factor)), 3)
    if res_a.is_showmatch_or_amateur or res_b.is_showmatch_or_amateur:
        reliability = min(reliability, 0.58)

    warnings: list[str] = []
    if res_a.is_showmatch_or_amateur or res_b.is_showmatch_or_amateur:
        warnings.append("Giải đấu showmatch/caster (Tier-3): biến động draft & tâm lý cao hơn giải chính.")
    for res_team, team_stats in ((res_a, stats_a), (res_b, stats_b)):
        if team_stats.roster_continuity < 0.70:
            mult = max(0.55, 0.55 + 0.45 * (team_stats.roster_continuity / 0.70))
            reliability = round(max(0.05, reliability * mult), 3)
            warnings.append(
                f"{res_team.raw_name}: Đội hình có biến động lớn gần đây (độ ổn định đội hình {team_stats.roster_continuity:.0%}), giảm độ tin cậy mô hình."
            )

    label: ReliabilityLabel = "high" if reliability >= 0.72 else ("medium" if reliability >= 0.45 else "low")
    low_data_warning = reliability < 0.55 or min_sample < 5 or res_a.method == "unresolved" or res_b.method == "unresolved"

    if sample_a < 5:
        warnings.append(f"Dữ liệu lịch sử của {res_a.raw_name} mỏng ({sample_a} ván) — hệ thống co về xác suất thị trường.")
    if sample_b < 5:
        warnings.append(f"Dữ liệu lịch sử của {res_b.raw_name} mỏng ({sample_b} ván) — hệ thống co về xác suất thị trường.")
    if res_a.method == "unresolved":
        warnings.append(f"Chưa khớp chắc chắn đội {res_a.raw_name} trên Leaguepedia/Gol.gg.")
    if res_b.method == "unresolved":
        warnings.append(f"Chưa khớp chắc chắn đội {res_b.raw_name} trên Leaguepedia/Gol.gg.")

    return MatchHistoricalContext(
        match_id=match_id,
        tournament=tournament,
        bo_format=bo_format,
        team_a_resolution=res_a,
        team_b_resolution=res_b,
        team_a=stats_a,
        team_b=stats_b,
        h2h=h2h,
        kill_distribution=kill_dist,
        player_props=(stats_a.active_roster + stats_b.active_roster),
        expected_total_kills_mean=round(exp_kills_mean, 2),
        expected_total_kills_std=round(exp_kills_std, 2),
        expected_pre_10m_kills_mean=round(exp_pre10, 2),
        data_reliability=reliability,
        data_reliability_label=label,
        sample_games_a=sample_a,
        sample_games_b=sample_b,
        is_low_data_warning=low_data_warning,
        sources_used=sources_used or [],
        warnings=warnings,
    )
