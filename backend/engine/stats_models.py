"""Unified quantitative statistical model facade evaluating all Raybet LOL main and prop markets."""
from __future__ import annotations

from dataclasses import dataclass

from backend.engine.count_models import (
    MapKillDistribution,
    build_map_kill_distribution,
    eb_shrink,
    max_player_stat_over_prob,
    nb_over_prob,
    nb_pmf_grid,
    pre_10m_kills_over_prob,
    race_to_k_joint,
    support_total_kills_over_prob,
    surviving_champions_over_prob,
)
from backend.engine.market_classifier import ParsedMarketSpec, ParsedSelectionSpec, classify_market, parse_selection
from backend.engine.schemas import EngineMarketInput, EngineMatchInput, MatchQuantitativeContext
from backend.engine.series_models import (
    SeriesProjection,
    compute_neutral_map_prob,
    compute_side_map_probs,
    logit,
    project_series,
    sigmoid,
)


@dataclass(frozen=True)
class MatchStatBundle:
    series: SeriesProjection
    map_kills: dict[int, MapKillDistribution]


def build_match_stat_bundle(match: EngineMatchInput, ctx: MatchQuantitativeContext) -> MatchStatBundle:
    series = project_series(ctx, bo_format=match.bo_format, team_a_side_map1=match.team_a_side_map1)
    max_r = 5 if match.bo_format >= 5 else (3 if match.bo_format == 3 else max(1, match.bo_format))
    map_kills: dict[int, MapKillDistribution] = {}
    for r_idx in range(1, max_r + 1):
        p_map = series.map_win_probs_a.get(r_idx, series.neutral_map_prob_a)
        map_kills[r_idx] = build_map_kill_distribution(ctx, p_map)
    return MatchStatBundle(series=series, map_kills=map_kills)


def evaluate_market_stat_probs(
    market: EngineMarketInput,
    match: EngineMatchInput,
    ctx: MatchQuantitativeContext,
    bundle: MatchStatBundle,
) -> tuple[ParsedMarketSpec, list[ParsedSelectionSpec], list[float | None]]:
    spec = classify_market(market.market_name, market.round_label, match.team_a, match.team_b, market.raw_market_type)
    sel_specs = [
        parse_selection(sel.name, spec, match.team_a, match.team_b, sel.line, idx)
        for idx, sel in enumerate(market.selections)
    ]
    if not spec.is_modelable:
        return spec, sel_specs, [None for _ in sel_specs]

    r_idx = spec.round_index if spec.round_index in bundle.map_kills else 1
    kill_dist = bundle.map_kills[r_idx]
    p_map_a = bundle.series.map_win_probs_a.get(r_idx, bundle.series.neutral_map_prob_a)

    raw_probs: list[float | None] = []
    for s_spec in sel_specs:
        p = _score_single_selection(spec, s_spec, ctx, bundle, kill_dist, p_map_a)
        raw_probs.append(p)

    if any(p is None for p in raw_probs):
        return spec, sel_specs, [None for _ in sel_specs]

    valid = [float(p) for p in raw_probs if p is not None]
    # Enforce exact normalization across mutually exclusive market outcomes (2-way or 4/6-way exact score)
    if len(valid) >= 2:
        tot = sum(valid)
        if tot > 0:
            normed = [v / tot for v in valid]
            return spec, sel_specs, normed
    return spec, sel_specs, [float(v) for v in valid]


def _score_single_selection(
    m_spec: ParsedMarketSpec,
    s_spec: ParsedSelectionSpec,
    ctx: MatchQuantitativeContext,
    bundle: MatchStatBundle,
    kill_dist: MapKillDistribution,
    p_map_a: float,
) -> float | None:
    mt = m_spec.market_type
    key = s_spec.outcome_key
    line = s_spec.line

    if mt == "match_winner":
        return bundle.series.match_win_prob_a if key == "A" else bundle.series.match_win_prob_b

    if mt == "map_winner":
        return p_map_a if key == "A" else (1.0 - p_map_a)

    if mt == "exact_map_score":
        return bundle.series.exact_scores.get(key, 1e-4)

    if mt == "map_handicap":
        if line is None:
            return None
        return bundle.series.handicap_prob(key, line)

    if mt == "total_maps_ou":
        if line is None:
            return None
        p_over = bundle.series.total_maps_over_prob(line)
        return p_over if key == "over" else (1.0 - p_over)

    if mt == "total_kills_ou":
        if line is None:
            return None
        p_over = kill_dist.total_kills_over(line)
        return p_over if key == "over" else (1.0 - p_over)

    if mt == "team_total_kills_ou":
        if line is None or not m_spec.target_team:
            return None
        p_over = kill_dist.team_kills_over(m_spec.target_team, line)
        return p_over if key == "over" else (1.0 - p_over)

    if mt == "kill_handicap":
        if line is None:
            return None
        return kill_dist.kill_handicap_cover(key, line)

    if mt == "pre_10m_kills_ou":
        if line is None:
            return None
        p_over = pre_10m_kills_over_prob(ctx, line)
        return p_over if key == "over" else (1.0 - p_over)

    if mt in {"race_to_kills_winner", "race_to_kills_handicap", "race_to_kills_total_ou", "race_max_player_kills_ou"}:
        k_val = m_spec.race_target or 5
        joint_rk = race_to_k_joint(ctx, k_val, kill_dist)
        if mt == "race_to_kills_winner":
            pa = sum(p for (ka, kb), p in joint_rk.items() if ka == k_val)
            return pa if key == "A" else (1.0 - pa)
        if mt == "race_to_kills_handicap":
            if line is None:
                return None
            return sum(
                p for (ka, kb), p in joint_rk.items()
                if (((ka - kb) if key == "A" else (kb - ka)) + line) > 0.0
            )
        if mt == "race_to_kills_total_ou":
            if line is None:
                return None
            # Raybet uses line < k_val (e.g. 2.5 for race-to-5) for trailing team kills min(ka, kb),
            # and line >= k_val (e.g. 7.5 for race-to-5) for combined kills (ka + kb).
            if line < float(k_val):
                p_over = sum(p for (ka, kb), p in joint_rk.items() if min(ka, kb) > line)
            else:
                p_over = sum(p for (ka, kb), p in joint_rk.items() if (ka + kb) > line)
            return max(0.005, min(0.995, p_over if key == "over" else (1.0 - p_over)))
        if mt == "race_max_player_kills_ou":
            if line is None:
                return None
            expected_rk_total = sum((ka + kb) * p for (ka, kb), p in joint_rk.items())
            scale = min(1.0, expected_rk_total / max(1.0, kill_dist.mean_total_kills))
            p_over = max_player_stat_over_prob(ctx, kill_dist, line, stat="kills", scale=scale)
            return p_over if key == "over" else (1.0 - p_over)

    if mt == "max_player_kills_ou":
        if line is None:
            return None
        p_over = max_player_stat_over_prob(ctx, kill_dist, line, stat="kills")
        return p_over if key == "over" else (1.0 - p_over)

    if mt == "max_player_deaths_ou":
        if line is None:
            return None
        p_over = max_player_stat_over_prob(ctx, kill_dist, line, stat="deaths")
        return p_over if key == "over" else (1.0 - p_over)

    if mt == "support_total_kills_ou":
        if line is None:
            return None
        p_over = support_total_kills_over_prob(ctx, kill_dist, line)
        return p_over if key == "over" else (1.0 - p_over)

    if mt == "surviving_champions_ou":
        if line is None:
            return None
        p_over = surviving_champions_over_prob(ctx, kill_dist, p_map_a, line)
        return p_over if key == "over" else (1.0 - p_over)

    if mt == "game_duration_ou":
        if line is None:
            return None
        na = ctx.team_a.effective_sample_size or float(ctx.team_a.sample_games)
        nb = ctx.team_b.effective_sample_size or float(ctx.team_b.sample_games)
        da = eb_shrink(ctx.team_a.avg_game_duration_min, na, 31.5, 10.0)
        db = eb_shrink(ctx.team_b.avg_game_duration_min, nb, 31.5, 10.0)
        mean_dur = 0.5 * (da + db)
        p_over = sigmoid((mean_dur - line) / 2.75)
        return p_over if key == "over" else (1.0 - p_over)

    if mt == "first_blood":
        na = ctx.team_a.effective_sample_size or float(ctx.team_a.sample_games)
        nb = ctx.team_b.effective_sample_size or float(ctx.team_b.sample_games)
        fba = eb_shrink(ctx.team_a.first_blood_rate, na, 0.5, 14.0)
        fbb = eb_shrink(ctx.team_b.first_blood_rate, nb, 0.5, 14.0)
        p_fb_a = 0.70 * (fba / max(1e-6, fba + fbb)) + 0.30 * p_map_a
        return p_fb_a if key == "A" else (1.0 - p_fb_a)

    return None


__all__ = [
    "MatchStatBundle",
    "SeriesProjection",
    "MapKillDistribution",
    "build_match_stat_bundle",
    "evaluate_market_stat_probs",
    "compute_neutral_map_prob",
    "compute_side_map_probs",
    "project_series",
    "build_map_kill_distribution",
    "eb_shrink",
    "nb_over_prob",
    "nb_pmf_grid",
    "logit",
    "sigmoid",
]
