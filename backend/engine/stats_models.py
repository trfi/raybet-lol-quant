"""Unified quantitative statistical model facade evaluating all Raybet LOL main, prop, and outright markets."""
from __future__ import annotations

from dataclasses import dataclass

from backend.engine.count_models import (
    MapKillDistribution, build_map_kill_distribution, eb_shrink, max_player_stat_over_prob,
    nb_over_prob, nb_pmf_grid, pre_10m_kills_over_prob, race_to_k_joint,
    support_total_kills_over_prob, surviving_champions_over_prob,
)
from backend.engine.market_classifier import ParsedMarketSpec, ParsedSelectionSpec, classify_market, parse_selection
from backend.engine.objective_models import (
    dragon_handicap_prob, dragon_soul_prob, elder_dragon_prob, evaluate_champion_or_outright_market,
    first_baron_prob_a, first_dragon_prob_a, first_herald_prob_a, first_inhibitor_prob_a, first_tower_prob_a,
    game_duration_over_prob, total_barons_over_prob, total_dragons_over_prob,
    total_inhibitors_over_prob, total_towers_over_prob, tower_handicap_prob,
)
from backend.engine.schemas import EngineMarketInput, EngineMatchInput, MatchQuantitativeContext
from backend.engine.series_models import (
    SeriesProjection, compute_neutral_map_prob, compute_side_map_probs, logit, project_series, sigmoid,
)

_CHAMP_OR_OUTRIGHT_TYPES = frozenset({
    "most_picked_champion", "most_banned_champion", "champion_pick_ou",
    "champion_ban_ou", "unique_champions_ou", "outright_winner",
})


@dataclass(frozen=True)
class MatchStatBundle:
    series: SeriesProjection
    map_kills: dict[int, MapKillDistribution]


def build_match_stat_bundle(match: EngineMatchInput, ctx: MatchQuantitativeContext) -> MatchStatBundle:
    series = project_series(ctx, bo_format=match.bo_format, team_a_side_map1=match.team_a_side_map1)
    max_r = 5 if match.bo_format >= 5 else (3 if match.bo_format == 3 else max(1, match.bo_format))
    map_kills = {
        r_idx: build_map_kill_distribution(ctx, series.map_win_probs_a.get(r_idx, series.neutral_map_prob_a), round_index=r_idx)
        for r_idx in range(1, max_r + 1)
    }
    return MatchStatBundle(series=series, map_kills=map_kills)


def _resolve_side_key(outcome_key: str, round_index: int, match: EngineMatchInput) -> str | None:
    if outcome_key not in {"blue", "red"}:
        return outcome_key
    if not match.side_confirmed:
        return None
    if round_index == 1 or (round_index == 0 and match.bo_format == 1):
        a_is_blue = match.team_a_side_map1.lower().startswith("b")
        if outcome_key == "blue":
            return "A" if a_is_blue else "B"
        return "B" if a_is_blue else "A"
    return None


def evaluate_market_stat_probs(
    market: EngineMarketInput, match: EngineMatchInput, ctx: MatchQuantitativeContext, bundle: MatchStatBundle,
) -> tuple[ParsedMarketSpec, list[ParsedSelectionSpec], list[float | None]]:
    spec = classify_market(market.market_name, market.round_label, match.team_a, match.team_b, market.raw_market_type)
    sel_specs = [parse_selection(sel.name, spec, match.team_a, match.team_b, sel.line, idx) for idx, sel in enumerate(market.selections)]
    if not spec.is_modelable:
        return spec, sel_specs, [None for _ in sel_specs]

    if spec.market_type in _CHAMP_OR_OUTRIGHT_TYPES:
        raw_probs = evaluate_champion_or_outright_market(market, spec, sel_specs, match, ctx, bundle.series.exact_scores)
    else:
        r_idx = spec.round_index if spec.round_index in bundle.map_kills else 1
        kill_dist = bundle.map_kills[r_idx]
        p_map_a = bundle.series.map_win_probs_a.get(r_idx, bundle.series.neutral_map_prob_a)
        raw_probs = [_score_single_selection(spec, s_spec, match, ctx, bundle, kill_dist, p_map_a) for s_spec in sel_specs]

    if any(p is None for p in raw_probs):
        return spec, sel_specs, [None for _ in sel_specs]

    valid = [float(p) for p in raw_probs if p is not None]
    if len(valid) >= 2 and (tot := sum(valid)) > 0:
        return spec, sel_specs, [v / tot for v in valid]
    return spec, sel_specs, [float(v) for v in valid]


def _score_single_selection(
    m_spec: ParsedMarketSpec, s_spec: ParsedSelectionSpec, match: EngineMatchInput,
    ctx: MatchQuantitativeContext, bundle: MatchStatBundle, kill_dist: MapKillDistribution, p_map_a: float,
) -> float | None:
    mt, line = m_spec.market_type, s_spec.line
    resolved_key = _resolve_side_key(s_spec.outcome_key, m_spec.round_index, match)
    if resolved_key is None:
        return None
    key = resolved_key

    if mt == "match_winner":
        return bundle.series.match_win_prob_a if key == "A" else bundle.series.match_win_prob_b
    if mt == "map_winner":
        return p_map_a if key == "A" else (1.0 - p_map_a)
    if mt == "exact_map_score":
        return bundle.series.exact_scores.get(key, 1e-4)
    if mt == "map_handicap":
        return bundle.series.handicap_prob(key, line) if line is not None else None
    if mt == "total_maps_ou":
        return _ou(bundle.series.total_maps_over_prob(line), key) if line is not None else None
    if mt == "total_kills_ou":
        return _ou(kill_dist.total_kills_over(line), key) if line is not None else None
    if mt == "team_total_kills_ou":
        return _ou(kill_dist.team_kills_over(m_spec.target_team, line), key) if (line is not None and m_spec.target_team) else None
    if mt == "kill_handicap":
        return kill_dist.kill_handicap_cover(key, line) if line is not None else None
    if mt == "pre_10m_kills_ou":
        return _ou(pre_10m_kills_over_prob(ctx, line), key) if line is not None else None

    if mt in {"race_to_kills_winner", "race_to_kills_handicap", "race_to_kills_total_ou", "race_max_player_kills_ou"}:
        k_val = m_spec.race_target or 5
        joint_rk = race_to_k_joint(ctx, k_val, kill_dist)
        if mt == "race_to_kills_winner":
            pa = sum(p for (ka, kb), p in joint_rk.items() if ka == k_val)
            return pa if key == "A" else (1.0 - pa)
        if line is None:
            return None
        if mt == "race_to_kills_handicap":
            return sum(p for (ka, kb), p in joint_rk.items() if (((ka - kb) if key == "A" else (kb - ka)) + line) > 0.0)
        if mt == "race_to_kills_total_ou":
            p_ov = sum(p for (ka, kb), p in joint_rk.items() if (min(ka, kb) if line < float(k_val) else (ka + kb)) > line)
            return max(0.005, min(0.995, _ou(p_ov, key)))
        expected_rk = sum((ka + kb) * p for (ka, kb), p in joint_rk.items())
        return _ou(max_player_stat_over_prob(ctx, kill_dist, line, "kills", min(1.0, expected_rk / max(1.0, kill_dist.mean_total_kills))), key)

    if mt == "max_player_kills_ou":
        return _ou(max_player_stat_over_prob(ctx, kill_dist, line, "kills"), key) if line is not None else None
    if mt == "max_player_deaths_ou":
        return _ou(max_player_stat_over_prob(ctx, kill_dist, line, "deaths"), key) if line is not None else None
    if mt == "support_total_kills_ou":
        return _ou(support_total_kills_over_prob(ctx, kill_dist, line), key) if line is not None else None
    if mt == "surviving_champions_ou":
        return _ou(surviving_champions_over_prob(ctx, kill_dist, p_map_a, line), key) if line is not None else None
    if mt == "game_duration_ou":
        return _ou(game_duration_over_prob(ctx, p_map_a, line), key) if line is not None else None
    if mt == "first_blood":
        na = ctx.team_a.effective_sample_size or float(ctx.team_a.sample_games)
        nb = ctx.team_b.effective_sample_size or float(ctx.team_b.sample_games)
        fba, fbb = eb_shrink(ctx.team_a.first_blood_rate, na, 0.5, 14.0), eb_shrink(ctx.team_b.first_blood_rate, nb, 0.5, 14.0)
        p_fb = 0.70 * (fba / max(1e-6, fba + fbb)) + 0.30 * p_map_a
        return p_fb if key == "A" else (1.0 - p_fb)
    if mt == "first_dragon":
        p_fd = first_dragon_prob_a(ctx, p_map_a)
        return p_fd if key == "A" else (1.0 - p_fd)
    if mt == "total_dragons_ou":
        return _ou(total_dragons_over_prob(ctx, p_map_a, line), key) if line is not None else None
    if mt == "dragon_soul":
        return dragon_soul_prob(ctx, p_map_a, key)
    if mt == "dragon_handicap":
        return dragon_handicap_prob(ctx, p_map_a, key, line) if line is not None else None
    if mt == "elder_dragon_prop":
        return elder_dragon_prob(ctx, p_map_a, key, line)
    if mt == "first_herald":
        p_fh = first_herald_prob_a(ctx, p_map_a)
        if p_fh is None:
            return None
        return p_fh if key == "A" else (1.0 - p_fh)
    if mt == "first_baron":
        p_fb = first_baron_prob_a(ctx, p_map_a)
        return p_fb if key == "A" else (1.0 - p_fb)
    if mt == "total_barons_ou":
        return _ou(total_barons_over_prob(ctx, p_map_a, line), key) if line is not None else None
    if mt == "first_tower":
        p_ft = first_tower_prob_a(ctx, p_map_a)
        return p_ft if key == "A" else (1.0 - p_ft)
    if mt == "total_towers_ou":
        return _ou(total_towers_over_prob(ctx, p_map_a, line), key) if line is not None else None
    if mt == "tower_handicap":
        return tower_handicap_prob(ctx, p_map_a, key, line) if line is not None else None
    if mt == "first_inhibitor":
        p_fi = first_inhibitor_prob_a(ctx, p_map_a)
        return p_fi if key == "A" else (1.0 - p_fi)
    if mt == "total_inhibitors_ou":
        return _ou(total_inhibitors_over_prob(ctx, p_map_a, line), key) if line is not None else None
    return None


def _ou(p_over: float, key: str) -> float:
    return p_over if key == "over" else (1.0 - p_over)


__all__ = [
    "MatchStatBundle", "SeriesProjection", "MapKillDistribution", "build_match_stat_bundle",
    "evaluate_market_stat_probs", "compute_neutral_map_prob", "compute_side_map_probs",
    "project_series", "build_map_kill_distribution", "eb_shrink", "nb_over_prob", "nb_pmf_grid", "logit", "sigmoid",
]
