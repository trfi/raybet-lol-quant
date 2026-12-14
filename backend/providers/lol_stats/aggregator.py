from __future__ import annotations

import math
import re
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

import numpy as np

from .champion_meta import build_champion_meta, compute_team_champion_metrics
from .entity_resolver import CURATED_ALIASES, normalize_name, strip_org_suffixes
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
from .region_priors import (
    compute_region_elo_offset,
    compute_schedule_fatigue,
    infer_region_code,
    is_marquee_brand,
)
from .tournament_meta import (
    _is_recent_game,
    build_tournament_meta_snapshot,
    compute_patch_decay_weight,
    is_play_in_game,
    parse_utc,
    patch_prefix,
    resolve_tournament_patch,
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
_BO_CLEAN_RE = re.compile(r"/\s*(BO\d|OUTRIGHT)\b.*$", re.I)
_RIOT_ID_RE = re.compile(r"^(?:LOLTMNT|ESPORTSTMNT)", re.I)


def _matches_tournament(game_tournament: str, target_tournament: str) -> bool:
    if not game_tournament or not target_tournament:
        return False
    clean_t = _BO_CLEAN_RE.sub("", target_tournament).strip()
    nt = re.sub(r"\band\b", " ", normalize_name(clean_t.replace("&", " "))).strip()
    ng = re.sub(r"\band\b", " ", normalize_name(game_tournament.replace("&", " "))).strip()
    nt = re.sub(r"\s+", " ", nt)
    ng = re.sub(r"\s+", " ", ng)
    if not nt or not ng:
        return False
    if nt in ng or ng in nt:
        return True
    toks_t = [t for t in nt.split() if len(t) > 1]
    return len(toks_t) >= 2 and all(tok in ng for tok in toks_t[:2])


def _patch_prefix(patch: str) -> str:
    return patch_prefix(patch)


def _parse_utc(date_str: str) -> datetime | None:
    return parse_utc(date_str)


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
    if not t_norm:
        return False
    return any(t_norm == normalize_name(a) for a in aliases if a)


def _build_alias_map(*resolutions: EntityResolutionResult) -> dict[str, str]:
    alias_map: dict[str, str] = {}
    for res in resolutions:
        canon_norm = normalize_name(res.canonical_name)
        canon = strip_org_suffixes(canon_norm) or canon_norm
        if not canon:
            continue
        names = [res.canonical_name, res.raw_name, res.leaguepedia_page, res.gol_team_name, *res.leaguepedia_aliases]
        for raw in names:
            if not raw:
                continue
            if n := normalize_name(raw):
                alias_map[n] = canon
                if s := strip_org_suffixes(n):
                    alias_map.setdefault(s, canon)
    return alias_map


def _canonical_team_key(team_name: str, alias_map: dict[str, str] | None = None) -> str:
    norm = normalize_name(team_name)
    if not norm:
        return ""
    if alias_map and norm in alias_map:
        return alias_map[norm]
    if curated := CURATED_ALIASES.get(norm):
        norm = normalize_name(curated)
        if alias_map and norm in alias_map:
            return alias_map[norm]
    stripped = strip_org_suffixes(norm)
    if alias_map and stripped in alias_map:
        return alias_map[stripped]
    return stripped


def _effective_riot_id(game: GameRecord) -> str | None:
    rid = (game.riot_platform_game_id or "").strip()
    if rid:
        return rid.upper()
    gid = (game.game_id or "").strip()
    if gid and _RIOT_ID_RE.match(gid):
        return gid.upper()
    return None


def _within_one_day(date_a: str, date_b: str) -> bool:
    dt_a = parse_utc(date_a)
    dt_b = parse_utc(date_b)
    if dt_a is not None and dt_b is not None:
        return abs((dt_a.date() - dt_b.date()).days) <= 1
    return (date_a or "")[:10] == (date_b or "")[:10]


def _merge_players(
    primary_players: list[PlayerGameStat],
    secondary_players: list[PlayerGameStat],
    surviving_game_id: str,
) -> list[PlayerGameStat]:
    merged: list[PlayerGameStat] = []
    by_name: dict[tuple[str, str], int] = {}
    by_role: dict[tuple[str, RoleType], int] = {}

    for p in (*primary_players, *secondary_players):
        norm_p = normalize_name(p.player_name)
        side_key = p.side if p.side in ("blue", "red") else ""
        name_key = (side_key, norm_p) if norm_p else None
        role_key = (side_key, p.role) if (side_key and p.role != "UNKNOWN") else None

        idx: int | None = None
        if name_key is not None and name_key in by_name:
            idx = by_name[name_key]
        elif role_key is not None and role_key in by_role:
            idx = by_role[role_key]

        if idx is None:
            normalized_p = p.model_copy(update={"game_id": surviving_game_id})
            idx = len(merged)
            merged.append(normalized_p)
        else:
            cur = merged[idx]
            updates: dict[str, Any] = {}
            if cur.game_id != surviving_game_id:
                updates["game_id"] = surviving_game_id
            if not cur.champion and p.champion:
                updates["champion"] = p.champion
            if cur.role == "UNKNOWN" and p.role != "UNKNOWN":
                updates["role"] = p.role
            if cur.side == "unknown" and p.side != "unknown":
                updates["side"] = p.side
            if cur.cs == 0 and p.cs > 0:
                updates["cs"] = p.cs
            if cur.gold == 0 and p.gold > 0:
                updates["gold"] = p.gold
            if cur.damage == 0 and p.damage > 0:
                updates["damage"] = p.damage
            if updates:
                merged[idx] = cur.model_copy(update=updates)

        final_p = merged[idx]
        final_side = final_p.side if final_p.side in ("blue", "red") else ""
        if fn := normalize_name(final_p.player_name):
            by_name[(final_side, fn)] = idx
        if final_side and final_p.role != "UNKNOWN":
            by_role[(final_side, final_p.role)] = idx

    return merged


def attach_players_to_games(
    games: list[GameRecord],
    players: list[PlayerGameStat],
) -> list[GameRecord]:
    if not games or not players:
        return list(games)
    by_gid: dict[str, list[PlayerGameStat]] = defaultdict(list)
    for p in players:
        if p.game_id:
            by_gid[p.game_id].append(p)
    out: list[GameRecord] = []
    for g in games:
        extra = by_gid.get(g.game_id)
        if extra:
            out.append(g.model_copy(update={"players": _merge_players(g.players, extra, g.game_id)}))
        else:
            out.append(g)
    return out


def _pick_tournament_label(a: GameRecord, b: GameRecord) -> str:
    ta, tb = (a.tournament or "").strip(), (b.tournament or "").strip()
    if not ta:
        return tb
    if not tb:
        return ta
    if is_play_in_game(ta) and not is_play_in_game(tb):
        return ta
    if is_play_in_game(tb) and not is_play_in_game(ta):
        return tb
    if a.source == "leaguepedia" and b.source != "leaguepedia":
        return ta
    if b.source == "leaguepedia" and a.source != "leaguepedia":
        return tb
    return ta if len(ta) >= len(tb) else tb


def _pick_draft_list(primary: list[str], secondary: list[str]) -> list[str]:
    p_clean = [c.strip() for c in primary if c and c.strip()]
    s_clean = [c.strip() for c in secondary if c and c.strip()]
    return p_clean if len(p_clean) >= len(s_clean) else s_clean


def _merge_game_records(existing: GameRecord, incoming: GameRecord) -> GameRecord:
    prefer_incoming = (
        (incoming.source == "oracles_elixir" and existing.source != "oracles_elixir")
        or (
            incoming.source == existing.source
            and incoming.kills_at_10_blue is not None
            and existing.kills_at_10_blue is None
        )
    )
    primary, secondary = (incoming, existing) if prefer_incoming else (existing, incoming)
    surviving_id = primary.game_id or secondary.game_id
    primary_players, secondary_players = (
        (primary.players, secondary.players)
        if len(primary.players) >= len(secondary.players)
        else (secondary.players, primary.players)
    )
    merged_players = _merge_players(primary_players, secondary_players, surviving_id)
    tier = 3 if (existing.tier == 3 or incoming.tier == 3) else (primary.tier if primary.league else secondary.tier)
    canon_patch = patch_prefix(primary.patch) or patch_prefix(secondary.patch) or primary.patch or secondary.patch
    date_utc = primary.date_utc if len(primary.date_utc) >= len(secondary.date_utc) else secondary.date_utc

    return GameRecord(
        game_id=surviving_id,
        source=primary.source,
        tournament=_pick_tournament_label(existing, incoming),
        league=primary.league or secondary.league,
        tier=tier,
        date_utc=date_utc,
        patch=canon_patch,
        best_of=max(primary.best_of, secondary.best_of),
        blue_team=primary.blue_team or secondary.blue_team,
        red_team=primary.red_team or secondary.red_team,
        winner_side=primary.winner_side if primary.winner_side in ("blue", "red") else secondary.winner_side,
        blue_kills=primary.blue_kills if primary.blue_kills > 0 else secondary.blue_kills,
        red_kills=primary.red_kills if primary.red_kills > 0 else secondary.red_kills,
        duration_min=primary.duration_min if primary.duration_min > 0 else secondary.duration_min,
        blue_gold=primary.blue_gold if primary.blue_gold > 0 else secondary.blue_gold,
        red_gold=primary.red_gold if primary.red_gold > 0 else secondary.red_gold,
        blue_dragons=primary.blue_dragons if primary.blue_dragons > 0 else secondary.blue_dragons,
        red_dragons=primary.red_dragons if primary.red_dragons > 0 else secondary.red_dragons,
        blue_barons=primary.blue_barons if primary.blue_barons > 0 else secondary.blue_barons,
        red_barons=primary.red_barons if primary.red_barons > 0 else secondary.red_barons,
        blue_towers=primary.blue_towers if primary.blue_towers > 0 else secondary.blue_towers,
        red_towers=primary.red_towers if primary.red_towers > 0 else secondary.red_towers,
        kills_at_10_blue=primary.kills_at_10_blue if primary.kills_at_10_blue is not None else secondary.kills_at_10_blue,
        kills_at_10_red=primary.kills_at_10_red if primary.kills_at_10_red is not None else secondary.kills_at_10_red,
        gold_diff_at_15_blue=(
            primary.gold_diff_at_15_blue if primary.gold_diff_at_15_blue is not None else secondary.gold_diff_at_15_blue
        ),
        first_blood_side=primary.first_blood_side if primary.first_blood_side in ("blue", "red") else secondary.first_blood_side,
        first_tower_side=primary.first_tower_side if primary.first_tower_side in ("blue", "red") else secondary.first_tower_side,
        first_dragon_side=primary.first_dragon_side if primary.first_dragon_side in ("blue", "red") else secondary.first_dragon_side,
        first_baron_side=primary.first_baron_side if primary.first_baron_side in ("blue", "red") else secondary.first_baron_side,
        blue_picks=_pick_draft_list(primary.blue_picks, secondary.blue_picks),
        red_picks=_pick_draft_list(primary.red_picks, secondary.red_picks),
        blue_bans=_pick_draft_list(primary.blue_bans, secondary.blue_bans),
        red_bans=_pick_draft_list(primary.red_bans, secondary.red_bans),
        riot_platform_game_id=primary.riot_platform_game_id or secondary.riot_platform_game_id,
        players=merged_players,
    )


def _dedupe_games(
    games: list[GameRecord],
    alias_map: dict[str, str] | None = None,
) -> list[GameRecord]:
    merged: list[GameRecord] = []
    by_gid: dict[str, int] = {}
    by_riot_id: dict[str, int] = {}
    by_tuple: dict[tuple[str, str, int, int], list[int]] = defaultdict(list)

    for g in games:
        rid = _effective_riot_id(g)
        tkey = (
            _canonical_team_key(g.blue_team, alias_map),
            _canonical_team_key(g.red_team, alias_map),
            g.blue_kills,
            g.red_kills,
        )
        idx: int | None = None
        if g.game_id and g.game_id in by_gid:
            idx = by_gid[g.game_id]
        elif rid and rid in by_riot_id:
            idx = by_riot_id[rid]
        else:
            for cand_idx in by_tuple.get(tkey, ()):
                cand = merged[cand_idx]
                cand_rid = _effective_riot_id(cand)
                if rid and cand_rid and rid != cand_rid:
                    continue
                if g.source != cand.source:
                    if not _within_one_day(g.date_utc, cand.date_utc):
                        continue
                elif (g.date_utc or "")[:10] != (cand.date_utc or "")[:10]:
                    continue
                if (
                    g.duration_min == 0.0
                    or cand.duration_min == 0.0
                    or round(g.duration_min) == round(cand.duration_min)
                    or abs(g.duration_min - cand.duration_min) <= 0.5
                ):
                    idx = cand_idx
                    break

        if idx is not None:
            combined = _merge_game_records(merged[idx], g)
            merged[idx] = combined
            if g.game_id:
                by_gid[g.game_id] = idx
            if combined.game_id:
                by_gid[combined.game_id] = idx
            if comb_rid := _effective_riot_id(combined):
                by_riot_id[comb_rid] = idx
        else:
            idx = len(merged)
            merged.append(g)
            if g.game_id:
                by_gid[g.game_id] = idx
            if rid:
                by_riot_id[rid] = idx
            by_tuple[tkey].append(idx)

    return sorted(merged, key=lambda x: x.date_utc, reverse=True)


def aggregate_team_stats(
    resolution: EntityResolutionResult,
    raw_games: list[GameRecord],
    raw_players: list[PlayerGameStat],
    gol_summary: GolTeamSummary | None = None,
    now: datetime | None = None,
    latest_patch_prefix: str = "",
    tournament_name: str = "",
    canonical_tournament: str = "",
    is_showmatch: bool = False,
) -> TeamAggregateStats:
    ref_now = (now if now.tzinfo else now.replace(tzinfo=timezone.utc)) if now is not None else datetime.now(timezone.utc)
    aliases = list(
        dict.fromkeys(
            n for n in [resolution.canonical_name, resolution.raw_name, resolution.leaguepedia_page, resolution.gol_team_name, *resolution.leaguepedia_aliases] if n
        )
    )
    alias_map = _build_alias_map(resolution)
    attached_games = attach_players_to_games(raw_games, raw_players)
    games = _dedupe_games(
        [g for g in attached_games if _matches_alias(g.blue_team, aliases) or _matches_alias(g.red_team, aliases)],
        alias_map=alias_map,
    )
    marquee = is_marquee_brand(resolution.canonical_name, aliases)
    showmatch_flag = is_showmatch or resolution.is_showmatch_or_amateur

    if not games and gol_summary and gol_summary.games_played > 0:
        avg_total = gol_summary.kills_per_game + gol_summary.deaths_per_game
        fb = gol_summary.first_blood_rate if gol_summary.first_blood_rate is not None else 0.5
        ft = gol_summary.first_tower_rate if gol_summary.first_tower_rate is not None else 0.5
        pre10 = max(1.6, min(6.0, avg_total * 0.13 * (0.9 + 0.2 * fb)))
        pre10_team = pre10 * (gol_summary.kills_per_game / max(1.0, avg_total))
        p = gol_summary.win_rate
        base_rd = round(max(65.0, 200.0 / math.sqrt(1.0 + 0.25 * gol_summary.games_played)), 1)
        region_code = infer_region_code([], tournament_name, is_showmatch=showmatch_flag)
        region_offset = compute_region_elo_offset(region_code, [], aliases, gol_summary=gol_summary)
        champ_m = compute_team_champion_metrics(
            [], [], first_blood_rate=fb, first_tower_rate=ft, pre_10m_team_kills=pre10_team, now=ref_now,
        )
        return TeamAggregateStats(
            team_name=resolution.raw_name,
            resolved_name=resolution.canonical_name,
            games_played=gol_summary.games_played,
            effective_sample_size=round(float(gol_summary.games_played), 2),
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
            pre_10m_team_kills=pre10_team,
            early_stats_source="proxy",
            first_blood_rate=fb,
            first_to_5_kills_rate=max(0.15, min(0.85, 0.5 * p + 0.5 * fb)),
            first_to_10_kills_rate=max(0.15, min(0.85, 0.65 * p + 0.35 * fb)),
            first_tower_rate=ft,
            avg_game_duration_min=gol_summary.avg_duration_min,
            avg_dragons_for=gol_summary.dragons_per_game if gol_summary.dragons_per_game is not None else 2.3,
            avg_barons_for=gol_summary.barons_per_game if gol_summary.barons_per_game is not None else 0.62,
            patch_version=latest_patch_prefix,
            region_code=region_code,
            region_elo_offset=region_offset,
            champion_pool_depth=champ_m["champion_pool_depth"],
            support_kill_aggression=champ_m["support_kill_aggression"],
            early_agency_score=champ_m["early_agency_score"],
            is_marquee_brand=marquee,
            bo3_win_rate=_bo3_win_prob(p),
            bo5_win_rate=_bo5_win_prob(p),
        )

    resolved_patch = latest_patch_prefix or next((_patch_prefix(g.patch) for g in games if _patch_prefix(g.patch)), "")
    patch_games_count = sum(1 for g in games if resolved_patch and _patch_prefix(g.patch) == resolved_patch)
    in_tournament_games = sum(
        1
        for g in games
        if _is_recent_game(g, ref_now, 180.0)
        and (
            _matches_tournament(g.tournament, tournament_name)
            or (canonical_tournament and _matches_tournament(g.tournament, canonical_tournament))
        )
    )

    wins: list[float] = []
    weights: list[float] = []
    blue_wins: list[float] = []
    red_wins: list[float] = []
    kills_for: list[float] = []
    kills_against: list[float] = []
    total_kills: list[float] = []
    durations: list[float] = []
    duration_weights: list[float] = []
    dragons_for: list[float] = []
    dragons_against: list[float] = []
    dragon_weights: list[float] = []
    barons_for: list[float] = []
    barons_against: list[float] = []
    baron_weights: list[float] = []
    towers_for: list[float] = []
    towers_against: list[float] = []
    tower_weights: list[float] = []
    direct_pre10_total: list[float] = []
    direct_pre10_team: list[float] = []
    fb_hits: list[float] = []
    ft_hits: list[float] = []
    fd_hits: list[float] = []
    fbaron_hits: list[float] = []
    surviving_vals: list[float] = []

    for g in games:
        is_blue = _matches_alias(g.blue_team, aliases)
        team_side = "blue" if is_blue else "red"
        won = 1.0 if g.winner_side == team_side else 0.0
        w = compute_patch_decay_weight(g.patch, resolved_patch, g.date_utc, ref_now)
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
        if (g.blue_dragons + g.red_dragons) > 0:
            dragons_for.append(float(g.blue_dragons if is_blue else g.red_dragons))
            dragons_against.append(float(g.red_dragons if is_blue else g.blue_dragons))
            dragon_weights.append(w)
        if (g.blue_towers + g.red_towers) > 0:
            towers_for.append(float(g.blue_towers if is_blue else g.red_towers))
            towers_against.append(float(g.red_towers if is_blue else g.blue_towers))
            tower_weights.append(w)
        bf = float(g.blue_barons if is_blue else g.red_barons)
        ba = float(g.red_barons if is_blue else g.blue_barons)
        if (bf + ba) > 0 or (g.duration_min > 10.0 and ((g.blue_towers + g.red_towers) > 0 or (g.blue_dragons + g.red_dragons) > 0)):
            barons_for.append(bf)
            barons_against.append(ba)
            baron_weights.append(w)
        if g.first_baron_side in ("blue", "red"):
            fbaron_hits.append(1.0 if g.first_baron_side == team_side else 0.0)
        elif (bf + ba) > 0:
            if bf > 0 and ba == 0:
                fbaron_hits.append(1.0)
            elif ba > 0 and bf == 0:
                fbaron_hits.append(0.0)
        if g.kills_at_10_blue is not None and g.kills_at_10_red is not None:
            direct_pre10_total.append(float(g.kills_at_10_blue + g.kills_at_10_red))
            direct_pre10_team.append(float(g.kills_at_10_blue if is_blue else g.kills_at_10_red))
        if g.first_blood_side in ("blue", "red"):
            fb_hits.append(1.0 if g.first_blood_side == team_side else 0.0)
        if g.first_tower_side in ("blue", "red"):
            ft_hits.append(1.0 if g.first_tower_side == team_side else 0.0)
        if g.first_dragon_side in ("blue", "red"):
            fd_hits.append(1.0 if g.first_dragon_side == team_side else 0.0)
        if won == 1.0:
            dominance = max(-10.0, min(15.0, kf - ka))
            surviving_vals.append(max(1.8, min(4.6, 2.9 + 0.08 * dominance)))

    decayed_wr, _ = _weighted_mean_std(wins, weights, 0.5, 0.2)
    n = len(games)
    effective_sample_size = round(max(0.01, sum(weights)), 2) if n > 0 else 0.0
    shrunk_wr = (decayed_wr * n + 0.5 * 6.0) / (n + 6.0) if n > 0 else 0.5
    last10 = float(np.mean(wins[:10])) if wins else 0.5
    blue_wr = float(np.mean(blue_wins)) if blue_wins else min(0.95, shrunk_wr + 0.025)
    red_wr = float(np.mean(red_wins)) if red_wins else max(0.05, shrunk_wr - 0.025)

    kf_mean, kf_std = _weighted_mean_std(kills_for, weights, 13.0, 5.0)
    ka_mean, ka_std = _weighted_mean_std(kills_against, weights, 13.0, 5.0)
    tot_mean, tot_std = _weighted_mean_std(total_kills, weights, 26.0, 6.8)
    dur_mean, dur_std = _weighted_mean_std(durations, duration_weights, 31.5, 4.5)
    drag_f_mean, _ = _weighted_mean_std(dragons_for, dragon_weights, 2.3, 1.1)
    drag_a_mean, _ = _weighted_mean_std(dragons_against, dragon_weights, 2.3, 1.1)
    baron_f_mean, _ = _weighted_mean_std(barons_for, baron_weights, 0.62, 0.6)
    baron_a_mean, _ = _weighted_mean_std(barons_against, baron_weights, 0.62, 0.6)
    tower_f_mean, _ = _weighted_mean_std(towers_for, tower_weights, 6.3, 2.5)
    tower_a_mean, _ = _weighted_mean_std(towers_against, tower_weights, 6.3, 2.5)

    if gol_summary and n < 8 and gol_summary.games_played > n:
        alpha = n / (n + gol_summary.games_played)
        kf_mean = alpha * kf_mean + (1 - alpha) * gol_summary.kills_per_game
        ka_mean = alpha * ka_mean + (1 - alpha) * gol_summary.deaths_per_game
        tot_mean = kf_mean + ka_mean
        dur_mean = alpha * dur_mean + (1 - alpha) * gol_summary.avg_duration_min
        if not dragons_for and gol_summary.dragons_per_game is not None:
            drag_f_mean = gol_summary.dragons_per_game
        if not barons_for and gol_summary.barons_per_game is not None:
            baron_f_mean = gol_summary.barons_per_game

    gol_fallback = gol_summary if n < 8 else None
    fb_rate = (
        float(np.mean(fb_hits))
        if fb_hits
        else (gol_fallback.first_blood_rate if gol_fallback and gol_fallback.first_blood_rate is not None else max(0.25, min(0.75, 0.35 + 0.30 * shrunk_wr)))
    )
    ft_rate = (
        float(np.mean(ft_hits))
        if ft_hits
        else (gol_fallback.first_tower_rate if gol_fallback and gol_fallback.first_tower_rate is not None else shrunk_wr)
    )
    fd_rate = (
        float(np.mean(fd_hits))
        if fd_hits
        else max(0.20, min(0.82, 0.55 * (drag_f_mean / max(0.5, drag_f_mean + drag_a_mean)) + 0.45 * shrunk_wr))
    )
    fbaron_rate = (
        float(np.mean(fbaron_hits))
        if fbaron_hits
        else max(0.18, min(0.85, 0.65 * shrunk_wr + 0.35 * (baron_f_mean / max(0.2, baron_f_mean + baron_a_mean))))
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

    if any(g.players for g in games):
        team_players: list[PlayerGameStat] = []
        for g in games:
            is_blue = _matches_alias(g.blue_team, aliases)
            team_side = "blue" if is_blue else "red"
            for p in g.players:
                if p.side in ("blue", "red"):
                    if p.side == team_side:
                        team_players.append(p)
                elif _matches_alias(p.team, aliases):
                    team_players.append(p)
    else:
        team_players = [p for p in raw_players if _matches_alias(p.team, aliases)]
    roster_profiles, sup_avg, sup_std, max_k_avg, max_k_std, max_d_avg, max_d_std, role_kill_shares, role_death_shares = _aggregate_players(
        resolution.canonical_name, team_players, kf_mean, ka_mean
    )
    roster_continuity = _compute_roster_continuity(games, team_players, ref_now)
    champ_metrics = compute_team_champion_metrics(
        games,
        team_players,
        first_blood_rate=fb_rate,
        first_tower_rate=ft_rate,
        pre_10m_team_kills=pre10_team,
        support_avg_kills=sup_avg,
        now=ref_now,
    )
    region_code = infer_region_code(games, tournament_name, is_showmatch=showmatch_flag)
    region_offset = compute_region_elo_offset(region_code, games, aliases, gol_summary=gol_fallback)
    rest_hours, maps_72h = compute_schedule_fatigue(games, ref_now)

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
        in_tournament_games=in_tournament_games,
        effective_sample_size=effective_sample_size,
        region_code=region_code,
        region_elo_offset=region_offset,
        champion_pool_depth=champ_metrics["champion_pool_depth"],
        support_kill_aggression=champ_metrics["support_kill_aggression"],
        early_agency_score=champ_metrics["early_agency_score"],
        avg_dragons_for=drag_f_mean,
        avg_dragons_against=drag_a_mean,
        first_dragon_rate=fd_rate,
        avg_barons_for=baron_f_mean,
        avg_barons_against=baron_a_mean,
        first_baron_rate=fbaron_rate,
        avg_towers_for=tower_f_mean,
        avg_towers_against=tower_a_mean,
        rest_hours=rest_hours,
        maps_played_last_72h=maps_72h,
        is_marquee_brand=marquee,
        top_champions=champ_metrics["top_champions"],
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
    aliases_a = [n for n in [res_a.canonical_name, res_a.raw_name, res_a.leaguepedia_page, res_a.gol_team_name, *res_a.leaguepedia_aliases] if n]
    aliases_b = [n for n in [res_b.canonical_name, res_b.raw_name, res_b.leaguepedia_page, res_b.gol_team_name, *res_b.leaguepedia_aliases] if n]
    alias_map = _build_alias_map(res_a, res_b)

    h2h_games = _dedupe_games(
        [
            g
            for g in all_games
            if (_matches_alias(g.blue_team, aliases_a) and _matches_alias(g.red_team, aliases_b))
            or (_matches_alias(g.blue_team, aliases_b) and _matches_alias(g.red_team, aliases_a))
        ],
        alias_map=alias_map,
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
    tournament_games: list[GameRecord] | None = None,
    canonical_tournament: str = "",
    oe_patch_prior_counts: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> MatchHistoricalContext:
    alias_map = _build_alias_map(res_a, res_b)
    combined_games = _dedupe_games(games_a + games_b, alias_map=alias_map)
    tourn_games = _dedupe_games(tournament_games or [], alias_map=alias_map)
    target_patch, _ = resolve_tournament_patch(tourn_games, combined_games, now=now)
    is_showmatch = res_a.is_showmatch_or_amateur or res_b.is_showmatch_or_amateur
    stats_a = aggregate_team_stats(
        res_a, games_a, players_a, gol_a, now=now, latest_patch_prefix=target_patch,
        tournament_name=tournament, canonical_tournament=canonical_tournament, is_showmatch=is_showmatch,
    )
    stats_b = aggregate_team_stats(
        res_b, games_b, players_b, gol_b, now=now, latest_patch_prefix=target_patch,
        tournament_name=tournament, canonical_tournament=canonical_tournament, is_showmatch=is_showmatch,
    )
    h2h = build_h2h_summary(res_a, res_b, combined_games)
    tourn_meta = build_tournament_meta_snapshot(
        tournament_name=tournament,
        tournament_games=tourn_games,
        recent_pro_games=combined_games,
        bo_format=bo_format,
        patch_games_a=stats_a.patch_games_count,
        patch_games_b=stats_b.patch_games_count,
        now=now,
    )
    if not tourn_meta.patch_version and isinstance(oe_patch_prior_counts, dict):
        prior_p = patch_prefix(str(oe_patch_prior_counts.get("patch") or ""))
        if prior_p:
            tourn_meta = tourn_meta.model_copy(update={"patch_version": prior_p, "patch_source": "oracles_elixir"})
    effective_priors = oe_patch_prior_counts
    if isinstance(oe_patch_prior_counts, dict) and tourn_meta.patch_version:
        prior_p = patch_prefix(str(oe_patch_prior_counts.get("patch") or ""))
        if prior_p and prior_p != patch_prefix(tourn_meta.patch_version):
            effective_priors = None
    champ_meta = build_champion_meta(
        tourn_games,
        tourn_meta.stage,
        patch_prior_games=combined_games,
        prior_counts=effective_priors,
    )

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

    is_outright = str(bo_format).strip().upper() == "OUTRIGHT"
    sample_a = stats_a.games_played
    sample_b = stats_b.games_played
    warnings: list[str] = []
    if is_showmatch:
        warnings.append("Giải đấu showmatch/caster (Tier-3): biến động draft & tâm lý cao hơn giải chính.")

    if is_outright:
        eff = tourn_meta.effective_stage_games
        reliability = round(max(0.05, min(0.95, eff / (eff + 18.0))), 3) if eff > 0 else 0.05
        if is_showmatch:
            reliability = min(reliability, 0.58)
        low_data_warning = eff < 6.0
        if low_data_warning:
            warnings.append(
                f"Dữ liệu lịch sử của giải đấu mỏng ({tourn_meta.games_played} ván) — hệ thống co về xác suất thị trường."
            )
    else:
        min_sample = min(sample_a, sample_b)
        min_eff_sample = min(stats_a.effective_sample_size, stats_b.effective_sample_size)
        sample_factor = min(1.0, min_eff_sample / 15.0)
        conf_factor = min(res_a.confidence, res_b.confidence)
        reliability = round(max(0.05, min(0.98, 0.70 * sample_factor + 0.30 * conf_factor)), 3)
        if is_showmatch:
            reliability = min(reliability, 0.58)
        for res_team, team_stats in ((res_a, stats_a), (res_b, stats_b)):
            if team_stats.rest_hours is not None and team_stats.rest_hours > 2160.0:
                days_stale = team_stats.rest_hours / 24.0
                if team_stats.rest_hours > 4320.0:
                    reliability = round(min(reliability, 0.20), 3)
                    warnings.append(
                        f"{res_team.raw_name}: Không có dữ liệu thi đấu trong {days_stale:.0f} ngày gần đây (>180 ngày), hạ mạnh độ tin cậy mô hình."
                    )
                else:
                    stale_cap = round(0.38 - 0.18 * ((team_stats.rest_hours - 2160.0) / 2160.0), 3)
                    reliability = round(min(reliability, stale_cap), 3)
                    warnings.append(
                        f"{res_team.raw_name}: Thiếu dữ liệu thi đấu gần đây (nghỉ {days_stale:.0f} ngày > 90 ngày), giảm độ tin cậy mô hình."
                    )
            if team_stats.roster_continuity < 0.70:
                mult = max(0.55, 0.55 + 0.45 * (team_stats.roster_continuity / 0.70))
                reliability = round(max(0.05, reliability * mult), 3)
                warnings.append(
                    f"{res_team.raw_name}: Đội hình có biến động lớn gần đây (độ ổn định đội hình {team_stats.roster_continuity:.0%}), giảm độ tin cậy mô hình."
                )
        low_data_warning = reliability < 0.55 or min_sample < 5 or res_a.method == "unresolved" or res_b.method == "unresolved"
        if sample_a < 5:
            warnings.append(f"Dữ liệu lịch sử của {res_a.raw_name} mỏng ({sample_a} ván) — hệ thống co về xác suất thị trường.")
        if sample_b < 5:
            warnings.append(f"Dữ liệu lịch sử của {res_b.raw_name} mỏng ({sample_b} ván) — hệ thống co về xác suất thị trường.")
        if res_a.method == "unresolved":
            warnings.append(f"Chưa khớp chắc chắn đội {res_a.raw_name} trên Leaguepedia/Gol.gg.")
        if res_b.method == "unresolved":
            warnings.append(f"Chưa khớp chắc chắn đội {res_b.raw_name} trên Leaguepedia/Gol.gg.")

    label: ReliabilityLabel = "high" if reliability >= 0.72 else ("medium" if reliability >= 0.45 else "low")
    prop_reliability = round(max(0.02, min(reliability, reliability * tourn_meta.meta_maturity)), 3)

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
        prop_reliability=prop_reliability,
        data_reliability_label=label,
        sample_games_a=sample_a,
        sample_games_b=sample_b,
        is_low_data_warning=low_data_warning,
        tournament_meta=tourn_meta,
        champion_meta=champ_meta,
        sources_used=sources_used or [],
        warnings=warnings,
    )
