"""Elo/Glicko-2 cross-region, fatigue & Fearless Draft side-adjusted map and Bo1/Bo2/Bo3/Bo5 series solver."""
from __future__ import annotations

from dataclasses import dataclass
import math

from backend.engine.schemas import MatchQuantitativeContext, TeamQuantitativeStats

_TIER_ELO_OFFSET = {1: 110.0, 2: 0.0, 3: -100.0, 4: -175.0}
_LN10_OVER_400 = math.log(10.0) / 400.0


@dataclass(frozen=True)
class SeriesProjection:
    bo_format: int
    neutral_map_prob_a: float
    map_win_probs_a: dict[int, float]
    match_win_prob_a: float
    match_win_prob_b: float
    exact_scores: dict[str, float]

    def handicap_prob(self, side: str, line: float) -> float:
        total = 0.0
        for score_str, p in self.exact_scores.items():
            sa, sb = (int(x) for x in score_str.split("-"))
            diff = (sa - sb) if side == "A" else (sb - sa)
            if diff + line > 0.0:
                total += p
        return _clip_prob(total)

    def total_maps_over_prob(self, line: float) -> float:
        total = 0.0
        for score_str, p in self.exact_scores.items():
            sa, sb = (int(x) for x in score_str.split("-"))
            if (sa + sb) > line:
                total += p
        return _clip_prob(total)


def logit(p: float) -> float:
    pc = min(1.0 - 1e-6, max(1e-6, float(p)))
    return math.log(pc / (1.0 - pc))


def sigmoid(x: float) -> float:
    if x >= 35.0:
        return 1.0 - 1e-15
    if x <= -35.0:
        return 1e-15
    return 1.0 / (1.0 + math.exp(-x))


def _clip_prob(p: float) -> float:
    return min(0.995, max(0.005, float(p)))


def _effective_elo_offset(team: TeamQuantitativeStats) -> float:
    if team.region_elo_offset != 0.0 or team.region_code:
        return float(team.region_elo_offset)
    return _TIER_ELO_OFFSET.get(team.league_tier, 0.0)


def _fatigue_penalty(team: TeamQuantitativeStats) -> float:
    if team.rest_hours is None or team.rest_hours >= 36.0 or team.maps_played_last_72h < 4:
        return 0.0
    shortfall = (36.0 - max(8.0, float(team.rest_hours))) / 28.0
    load_extra = min(1.5, (team.maps_played_last_72h - 3) / 4.0)
    return 0.04 + 0.08 * shortfall * load_extra


def _oe_micro_log_odds(ctx: MatchQuantitativeContext) -> float:
    ta, tb = ctx.team_a, ctx.team_b
    adj = 0.0
    if ta.win_rate_ahead_15 is not None and tb.win_rate_ahead_15 is not None:
        adj += 0.25 * (float(ta.win_rate_ahead_15) - float(tb.win_rate_ahead_15))
    if ta.comeback_rate_behind_15 is not None and tb.comeback_rate_behind_15 is not None:
        adj += 0.15 * (float(ta.comeback_rate_behind_15) - float(tb.comeback_rate_behind_15))
    lane_vals = list(ctx.lane_diff_at_15.values())
    if not lane_vals and ta.lane_gd15_by_role and tb.lane_gd15_by_role:
        lane_vals = [
            float(ta.lane_gd15_by_role[r]) - float(tb.lane_gd15_by_role[r])
            for r in ta.lane_gd15_by_role if r in tb.lane_gd15_by_role
        ]
    if lane_vals:
        adj += 0.08 * math.tanh((sum(lane_vals) / len(lane_vals)) / 500.0)
    return max(-0.14, min(0.14, adj))


def compute_neutral_map_prob(ctx: MatchQuantitativeContext) -> float:
    ta, tb = ctx.team_a, ctx.team_b
    use_global = (
        ta.global_elo is not None and tb.global_elo is not None
        and ta.global_games_rated >= 5 and tb.global_games_rated >= 5
    )
    if use_global:
        region_adj = 0.25 * (_effective_elo_offset(ta) - _effective_elo_offset(tb))
        elo_diff = (float(ta.global_elo) - float(tb.global_elo)) + region_adj
        rd_a = float(ta.global_rd) if ta.global_rd is not None else ta.glicko_rd
        rd_b = float(tb.global_rd) if tb.global_rd is not None else tb.glicko_rd
        combined_rd = math.hypot(rd_a, rd_b)
        oe_micro = _oe_micro_log_odds(ctx)
    else:
        region_adj = _effective_elo_offset(ta) - _effective_elo_offset(tb)
        elo_diff = (ta.elo - tb.elo) + region_adj
        combined_rd = math.hypot(ta.glicko_rd, tb.glicko_rd)
        oe_micro = 0.0

    g_phi = 1.0 / math.sqrt(1.0 + (3.0 * (_LN10_OVER_400 ** 2) * (combined_rd ** 2)) / (math.pi ** 2))
    elo_log_odds = g_phi * _LN10_OVER_400 * elo_diff

    na = ta.effective_sample_size or float(ta.sample_games)
    nb = tb.effective_sample_size or float(tb.sample_games)
    shrunk_wr_a = (na * ta.recent_win_rate + 10.0 * 0.5) / (na + 10.0)
    shrunk_wr_b = (nb * tb.recent_win_rate + 10.0 * 0.5) / (nb + 10.0)
    form_log_odds = logit(shrunk_wr_a) - logit(shrunk_wr_b)

    h2h_n = float(ctx.h2h.total_maps)
    h2h_log_odds = logit((ctx.h2h.team_a_map_wins + 4.0) / (h2h_n + 8.0)) if h2h_n > 0 else 0.0
    fatigue_adj = _fatigue_penalty(tb) - _fatigue_penalty(ta)

    rel = ctx.data_reliability if ctx.data_reliability is not None else 0.5
    blended = rel * (0.62 * elo_log_odds + 0.28 * form_log_odds + 0.10 * h2h_log_odds + fatigue_adj + oe_micro)
    return _clip_prob(sigmoid(blended))


def compute_side_map_probs(ctx: MatchQuantitativeContext, neutral_p_a: float) -> tuple[float, float]:
    ta, tb = ctx.team_a, ctx.team_b
    na = ta.effective_sample_size or float(ta.sample_games)
    nb = tb.effective_sample_size or float(tb.sample_games)
    base_blue = ctx.league_blue_win_rate

    a_blue = (0.5 * na * ta.blue_side_win_rate + 8.0 * base_blue) / (0.5 * na + 8.0)
    b_red = (0.5 * nb * tb.red_side_win_rate + 8.0 * (1.0 - base_blue)) / (0.5 * nb + 8.0)
    blue_shift = max(-0.22, min(0.22, 0.5 * ((logit(a_blue) - logit(0.5)) - (logit(b_red) - logit(0.5)))))

    a_red = (0.5 * na * ta.red_side_win_rate + 8.0 * (1.0 - base_blue)) / (0.5 * na + 8.0)
    b_blue = (0.5 * nb * tb.blue_side_win_rate + 8.0 * base_blue) / (0.5 * nb + 8.0)
    red_shift = max(-0.22, min(0.22, 0.5 * ((logit(a_red) - logit(0.5)) - (logit(b_blue) - logit(0.5)))))

    base_lo = logit(neutral_p_a)
    return _clip_prob(sigmoid(base_lo + blue_shift)), _clip_prob(sigmoid(base_lo + red_shift))


def project_series(
    ctx: MatchQuantitativeContext,
    bo_format: int = 3,
    team_a_side_map1: str = "blue",
    loser_picks_blue_rate: float = 0.88,
) -> SeriesProjection:
    p_neutral = compute_neutral_map_prob(ctx)
    p_blue, p_red = compute_side_map_probs(ctx, p_neutral)
    p_map1 = p_blue if team_a_side_map1.lower().startswith("b") else p_red

    if bo_format <= 1:
        return SeriesProjection(bo_format, p_neutral, {1: p_map1}, p_map1, 1.0 - p_map1, {"1-0": p_map1, "0-1": 1.0 - p_map1})

    if bo_format == 2:
        p_map2 = p_red if team_a_side_map1.lower().startswith("b") else p_blue
        exact = {"2-0": p_map1 * p_map2, "1-1": p_map1 * (1.0 - p_map2) + (1.0 - p_map1) * p_map2, "0-2": (1.0 - p_map1) * (1.0 - p_map2)}
        p_win_a = exact["2-0"] + 0.5 * exact["1-1"]
        return SeriesProjection(2, p_neutral, {1: p_map1, 2: p_map2}, p_win_a, 1.0 - p_win_a, exact)

    target_wins = 3 if bo_format >= 5 else 2
    max_maps = 2 * target_wins - 1
    p_after_a_loss = loser_picks_blue_rate * p_blue + (1.0 - loser_picks_blue_rate) * p_red
    p_after_b_loss = (1.0 - loser_picks_blue_rate) * p_blue + loser_picks_blue_rate * p_red
    depth_diff = float(ctx.team_a.champion_pool_depth) - float(ctx.team_b.champion_pool_depth)

    states: dict[tuple[int, int, str], float] = {(1, 0, "B"): p_map1, (0, 1, "A"): 1.0 - p_map1}
    map_win_probs: dict[int, float] = {1: p_map1}
    terminal: dict[tuple[int, int], float] = {}

    for m_idx in range(2, max_maps + 1):
        fearless_shift = 0.12 * (m_idx - 2) * depth_diff if (ctx.is_fearless_draft and m_idx >= 3) else 0.0
        next_states: dict[tuple[int, int, str], float] = {}
        reach_mass = win_a_mass = 0.0
        for (wa, wb, last_loser), prob in states.items():
            if wa == target_wins or wb == target_wins:
                terminal[(wa, wb)] = terminal.get((wa, wb), 0.0) + prob
                continue
            base_pm = p_after_a_loss if last_loser == "A" else p_after_b_loss
            pm = _clip_prob(sigmoid(logit(base_pm) + fearless_shift)) if fearless_shift != 0.0 else base_pm
            reach_mass += prob
            win_a_mass += prob * pm
            next_states[(wa + 1, wb, "B")] = next_states.get((wa + 1, wb, "B"), 0.0) + prob * pm
            next_states[(wa, wb + 1, "A")] = next_states.get((wa, wb + 1, "A"), 0.0) + prob * (1.0 - pm)
        map_win_probs[m_idx] = _clip_prob(win_a_mass / reach_mass) if reach_mass > 0 else p_neutral
        states = next_states

    for (wa, wb, _), prob in states.items():
        terminal[(wa, wb)] = terminal.get((wa, wb), 0.0) + prob

    ordered_keys = [(2, 0), (2, 1), (1, 2), (0, 2)] if target_wins == 2 else [(3, 0), (3, 1), (3, 2), (2, 3), (1, 3), (0, 3)]
    total_mass = sum(terminal.values()) or 1.0
    exact_scores = {f"{a}-{b}": terminal.get((a, b), 0.0) / total_mass for a, b in ordered_keys}
    win_a = sum(v for k, v in exact_scores.items() if int(k.split("-")[0]) > int(k.split("-")[1]))
    return SeriesProjection(5 if target_wins == 3 else 3, p_neutral, map_win_probs, win_a, 1.0 - win_a, exact_scores)
