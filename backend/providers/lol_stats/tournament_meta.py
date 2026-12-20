from __future__ import annotations

import math
import re
from collections import Counter
from datetime import datetime, timezone

from .entity_resolver import is_showmatch_tournament
from .models import GameRecord, TournamentMetaSnapshot, TournamentStage

_PATCH_RE = re.compile(r"(\d+)\.(?:[Ss]\d+\.)?(\d+)")
_PLAY_IN_RE = re.compile(r"(play[\s\-]?in|qualifier|gauntlet)", re.I)
_KNOCKOUT_RE = re.compile(r"(playoff|knockout|quarterfinal|semifinal|final|bracket|elimination)", re.I)
_LATE_SWISS_RE = re.compile(r"(round\s*[45]|week\s*[34]|late\s*swiss|tiebreaker)", re.I)


def parse_patch_tuple(patch: str) -> tuple[int, int] | None:
    m = _PATCH_RE.search((patch or "").strip())
    if not m:
        return None
    major, minor = int(m.group(1)), int(m.group(2))
    if 15 <= major <= 24:
        major += 10
    return (major, minor)


def patch_prefix(patch: str) -> str:
    parsed = parse_patch_tuple(patch)
    return f"{parsed[0]}.{parsed[1]}" if parsed else ""


canonical_patch_prefix = patch_prefix


def parse_utc(date_str: str) -> datetime | None:
    if not date_str:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d"):
        try:
            return datetime.strptime(date_str[:19], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def is_play_in_game(tournament_name: str) -> bool:
    return bool(_PLAY_IN_RE.search(tournament_name or ""))


def stage_game_weight(game_tournament: str, current_stage: TournamentStage) -> float:
    return 0.35 if (current_stage != "play_in" and is_play_in_game(game_tournament)) else 1.0


def compute_patch_decay_weight(
    game_patch: str,
    target_patch: str,
    date_str: str,
    now: datetime,
) -> float:
    dt = parse_utc(date_str)
    age_days = max(0.0, (now - dt).total_seconds() / 86400.0) if dt else 30.0
    t_tup, g_tup = parse_patch_tuple(target_patch), parse_patch_tuple(game_patch)
    if not t_tup:
        half_life, mult = 45.0, 1.0
    elif not g_tup:
        half_life, mult = 30.0, 0.75
    elif g_tup[0] != t_tup[0]:
        half_life, mult = 18.0, 0.38
    else:
        diff = abs(t_tup[1] - g_tup[1])
        if diff == 0:
            half_life, mult = 45.0, 1.0
        elif diff == 1:
            half_life, mult = 36.0, 0.82
        elif diff == 2:
            half_life, mult = 27.0, 0.62
        else:
            half_life, mult = 18.0, 0.38
    return mult * math.exp(-math.log(2.0) * age_days / half_life)


def _is_recent_game(g: GameRecord, ref_now: datetime, max_age_days: float) -> bool:
    dt = parse_utc(g.date_utc)
    return dt is not None and (ref_now - dt).total_seconds() <= max_age_days * 86400.0


def resolve_tournament_patch(
    tournament_games: list[GameRecord],
    recent_pro_games: list[GameRecord],
    *,
    now: datetime | None = None,
    max_age_days: float = 180.0,
) -> tuple[str, str]:
    ordered_tourn = sorted(tournament_games, key=lambda g: g.date_utc, reverse=True)
    tourn_patches = [p for g in ordered_tourn if (p := patch_prefix(g.patch))]
    if tourn_patches:
        return Counter(tourn_patches[:12]).most_common(1)[0][0], "tournament_games"
    ref_now = (now if now.tzinfo else now.replace(tzinfo=timezone.utc)) if now is not None else datetime.now(timezone.utc)
    ordered_pro = [
        g for g in sorted(recent_pro_games, key=lambda x: x.date_utc, reverse=True)
        if _is_recent_game(g, ref_now, max_age_days)
    ]
    for g in ordered_pro:
        if g.tier == 1 and (p := patch_prefix(g.patch)):
            return p, "recent_pro"
    for g in ordered_pro:
        if p := patch_prefix(g.patch):
            return p, "team_games"
    return "", "fallback"


def _parse_bo_int(bo_format: str | int) -> int:
    if isinstance(bo_format, int):
        return bo_format
    s = str(bo_format or "BO3").upper()
    if "OUTRIGHT" in s:
        return 0
    m = re.search(r"([1235])", s)
    return int(m.group(1)) if m else 3


def classify_tournament_stage(
    tournament_name: str,
    games_count: int,
    bo_format: str | int = "BO3",
) -> tuple[TournamentStage, bool]:
    name = tournament_name or ""
    bo_int = _parse_bo_int(bo_format)
    if is_play_in_game(name):
        stage: TournamentStage = "play_in"
    elif bo_int == 5 or _KNOCKOUT_RE.search(name):
        stage = "knockout_playoffs"
    elif games_count >= 18 or _LATE_SWISS_RE.search(name):
        stage = "mid_late_swiss_group"
    else:
        stage = "early_swiss_group"
    is_fearless = (not is_showmatch_tournament(name)) and bo_int in (3, 5)
    return stage, is_fearless


def compute_meta_maturity(
    effective_stage_games: float,
    patch_games_a: int,
    patch_games_b: int,
) -> float:
    tourn_term = min(1.0, max(0.0, effective_stage_games) / 45.0)
    patch_term = min(1.0, max(0, min(patch_games_a, patch_games_b)) / 10.0)
    return round(max(0.42, min(1.0, 0.42 + 0.58 * (0.68 * tourn_term + 0.32 * patch_term))), 3)


def _wmean(pairs: list[tuple[float, float]], default: float) -> float:
    w_sum = sum(w for _, w in pairs)
    return (sum(v * w for v, w in pairs) / w_sum) if w_sum > 0.0 else default


def build_tournament_meta_snapshot(
    *,
    tournament_name: str,
    tournament_games: list[GameRecord],
    recent_pro_games: list[GameRecord] | None = None,
    bo_format: str | int = "BO3",
    patch_games_a: int = 0,
    patch_games_b: int = 0,
    team_elo_ratings: dict[str, float] | None = None,
    now: datetime | None = None,
) -> TournamentMetaSnapshot:
    patch_ver, patch_src = resolve_tournament_patch(tournament_games, recent_pro_games or [], now=now)
    stage, is_fearless = classify_tournament_stage(tournament_name, len(tournament_games), bo_format)
    eff_games = 0.0
    bw: list[tuple[float, float]] = []
    kills: list[tuple[float, float]] = []
    durs: list[tuple[float, float]] = []
    drags: list[tuple[float, float]] = []
    bars: list[tuple[float, float]] = []
    twrs: list[tuple[float, float]] = []

    for g in tournament_games:
        w = stage_game_weight(g.tournament, stage)
        eff_games += w
        if g.winner_side in ("blue", "red"):
            bw.append((1.0 if g.winner_side == "blue" else 0.0, w))
        if (tot_k := g.blue_kills + g.red_kills) > 0:
            kills.append((float(tot_k), w))
        if g.duration_min > 10.0:
            durs.append((g.duration_min, w))
        if (tot_d := g.blue_dragons + g.red_dragons) > 0:
            drags.append((float(tot_d), w))
        if (tot_t := g.blue_towers + g.red_towers) > 0:
            twrs.append((float(tot_t), w))
        tot_b = g.blue_barons + g.red_barons
        if tot_b > 0 or (g.duration_min > 10.0 and (tot_t > 0 or tot_d > 0)):
            bars.append((float(tot_b), w))

    return TournamentMetaSnapshot(
        tournament_name=tournament_name,
        patch_version=patch_ver,
        patch_source=patch_src,
        stage=stage,
        is_fearless_draft=is_fearless,
        games_played=len(tournament_games),
        effective_stage_games=round(eff_games, 2),
        meta_maturity=compute_meta_maturity(eff_games, patch_games_a, patch_games_b),
        blue_side_wr=round(_wmean(bw, 0.525), 3),
        avg_total_kills=round(_wmean(kills, 27.2), 2),
        avg_duration_min=round(_wmean(durs, 31.5), 1),
        avg_total_dragons=round(_wmean(drags, 4.6), 2),
        avg_total_barons=round(_wmean(bars, 1.25), 2),
        avg_total_towers=round(_wmean(twrs, 12.6), 2),
        team_elo_ratings=dict(team_elo_ratings or {}),
    )
