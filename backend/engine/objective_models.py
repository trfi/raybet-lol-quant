"""Duration-coupled objective models (Barons, Towers, Inhibitors) & Dragon/Champion facade."""
from __future__ import annotations

import numpy as np
from scipy.stats import binom

from backend.engine.champion_models import evaluate_champion_or_outright_market
from backend.engine.count_models import eb_shrink, nb_over_prob
from backend.engine.dragon_models import (
    _clip,
    dragon_handicap_prob,
    dragon_soul_prob,
    elder_dragon_prob,
    expected_map_duration_min,
    first_dragon_prob_a,
    game_duration_over_prob,
    total_dragons_over_prob,
)
from backend.engine.schemas import MatchQuantitativeContext

_T_GRID = np.arange(12, dtype=np.float64)


def first_tower_prob_a(ctx: MatchQuantitativeContext, p_map_a: float) -> float:
    ta, tb = ctx.team_a, ctx.team_b
    na, nb = ta.effective_sample_size or float(ta.sample_games), tb.effective_sample_size or float(tb.sample_games)
    fta, ftb = eb_shrink(ta.first_tower_rate, na, 0.50, 12.0), eb_shrink(tb.first_tower_rate, nb, 0.50, 12.0)
    ft_share = fta / max(1e-6, fta + ftb)
    ag_share = (0.35 + float(ta.early_agency_score)) / (0.70 + float(ta.early_agency_score) + float(tb.early_agency_score))

    siege: list[float] = []
    if ta.avg_turret_plates is not None and tb.avg_turret_plates is not None:
        pa, pb = eb_shrink(ta.avg_turret_plates, na, 4.0, 10.0), eb_shrink(tb.avg_turret_plates, nb, 4.0, 10.0)
        siege.append(pa / max(1e-6, pa + pb))
    if ta.first_herald_rate is not None and tb.first_herald_rate is not None:
        ha, hb = eb_shrink(ta.first_herald_rate, na, 0.50, 12.0), eb_shrink(tb.first_herald_rate, nb, 0.50, 12.0)
        siege.append(ha / max(1e-6, ha + hb))
    if ta.avg_void_grubs is not None and tb.avg_void_grubs is not None:
        ga, gb = eb_shrink(ta.avg_void_grubs, na, 2.8, 10.0), eb_shrink(tb.avg_void_grubs, nb, 2.8, 10.0)
        siege.append(ga / max(1e-6, ga + gb))

    if siege:
        siege_share = sum(siege) / len(siege)
        return _clip(0.38 * ft_share + 0.24 * siege_share + 0.18 * ag_share + 0.20 * p_map_a)
    return _clip(0.48 * ft_share + 0.26 * ag_share + 0.26 * p_map_a)


def first_herald_prob_a(ctx: MatchQuantitativeContext, p_map_a: float) -> float | None:
    ta, tb = ctx.team_a, ctx.team_b
    if ta.first_herald_rate is None or tb.first_herald_rate is None:
        return None
    na, nb = ta.effective_sample_size or float(ta.sample_games), tb.effective_sample_size or float(tb.sample_games)
    ha, hb = eb_shrink(ta.first_herald_rate, na, 0.50, 12.0), eb_shrink(tb.first_herald_rate, nb, 0.50, 12.0)
    return _clip(ha / max(1e-6, ha + hb))


def first_baron_prob_a(ctx: MatchQuantitativeContext, p_map_a: float) -> float:
    ta, tb = ctx.team_a, ctx.team_b
    na, nb = ta.effective_sample_size or float(ta.sample_games), tb.effective_sample_size or float(tb.sample_games)
    fba, fbb = eb_shrink(ta.first_baron_rate, na, 0.50, 12.0), eb_shrink(tb.first_baron_rate, nb, 0.50, 12.0)
    ba = eb_shrink(ta.avg_barons_for, na, 0.5 * ctx.league_avg_barons, 12.0)
    bb = eb_shrink(tb.avg_barons_for, nb, 0.5 * ctx.league_avg_barons, 12.0)
    return _clip(0.55 * p_map_a + 0.25 * (fba / max(1e-6, fba + fbb)) + 0.20 * (ba / max(1e-6, ba + bb)))


def total_barons_over_prob(ctx: MatchQuantitativeContext, p_map_a: float, line: float) -> float:
    mean_dur = expected_map_duration_min(ctx, p_map_a)
    ta, tb = ctx.team_a, ctx.team_b
    na, nb = ta.effective_sample_size or float(ta.sample_games), tb.effective_sample_size or float(tb.sample_games)
    obs = 0.5 * ((ta.avg_barons_for + ta.avg_barons_against) + (tb.avg_barons_for + tb.avg_barons_against))
    base_rate = eb_shrink(obs, 0.5 * (na + nb), ctx.league_avg_barons, 12.0)
    dur_factor = max(0.08, mean_dur - 21.0) / max(3.0, ctx.league_avg_duration_min - 21.0)
    mu = max(0.08, base_rate * dur_factor * (0.90 + 0.18 * (1.0 - abs(2.0 * p_map_a - 1.0))))
    return nb_over_prob(mu, dispersion_r=6.5, line=line)


def _tower_joint_pmf(ctx: MatchQuantitativeContext, p_map_a: float) -> np.ndarray:
    ta, tb = ctx.team_a, ctx.team_b
    na, nb = ta.effective_sample_size or float(ta.sample_games), tb.effective_sample_size or float(tb.sample_games)
    mean_dur = expected_map_duration_min(ctx, p_map_a)
    dur_scale = min(1.30, max(0.72, mean_dur / max(24.0, ctx.league_avg_duration_min)))
    closeness = 1.0 - abs(2.0 * p_map_a - 1.0)
    half_tw = 0.5 * ctx.league_avg_towers
    ta_f, ta_g = eb_shrink(ta.avg_towers_for, na, half_tw, 12.0), eb_shrink(ta.avg_towers_against, na, half_tw, 12.0)
    tb_f, tb_g = eb_shrink(tb.avg_towers_for, nb, half_tw, 12.0), eb_shrink(tb.avg_towers_against, nb, half_tw, 12.0)

    mu_wa = min(10.6, max(7.0, 8.8 + 0.30 * (ta_f - half_tw) + 0.7 * (dur_scale - 1.0)))
    mu_wb = min(10.6, max(7.0, 8.8 + 0.30 * (tb_f - half_tw) + 0.7 * (dur_scale - 1.0)))
    mu_lb = min(7.8, max(0.8, (2.9 + 0.40 * (tb_f - half_tw) + 0.35 * (ta_g - half_tw)) * dur_scale * (0.80 + 0.35 * closeness)))
    mu_la = min(7.8, max(0.8, (2.9 + 0.40 * (ta_f - half_tw) + 0.35 * (tb_g - half_tw)) * dur_scale * (0.80 + 0.35 * closeness)))

    pw_a = np.pad(binom.pmf(np.arange(7), 6, min(0.96, max(0.1, (mu_wa - 5.0) / 6.0))), (5, 0))
    pw_b = np.pad(binom.pmf(np.arange(7), 6, min(0.96, max(0.1, (mu_wb - 5.0) / 6.0))), (5, 0))
    pl_b = np.pad(binom.pmf(np.arange(11), 10, min(0.90, max(0.05, mu_lb / 10.0))), (0, 1))
    pl_a = np.pad(binom.pmf(np.arange(11), 10, min(0.90, max(0.05, mu_la / 10.0))), (0, 1))
    joint = p_map_a * np.outer(pw_a, pl_b) + (1.0 - p_map_a) * np.outer(pl_a, pw_b)
    return joint / float(joint.sum())


def total_towers_over_prob(ctx: MatchQuantitativeContext, p_map_a: float, line: float) -> float:
    joint = _tower_joint_pmf(ctx, p_map_a)
    return _clip(float(joint[(_T_GRID[:, None] + _T_GRID[None, :]) > line].sum()))


def tower_handicap_prob(ctx: MatchQuantitativeContext, p_map_a: float, side: str, line: float) -> float:
    joint = _tower_joint_pmf(ctx, p_map_a)
    diff = (_T_GRID[:, None] - _T_GRID[None, :]) if side == "A" else (_T_GRID[None, :] - _T_GRID[:, None])
    return _clip(float(joint[(diff + line) > 0.0].sum()))


def total_inhibitors_over_prob(ctx: MatchQuantitativeContext, p_map_a: float, line: float) -> float:
    if line < 1.0:
        return 0.995
    ta, tb = ctx.team_a, ctx.team_b
    na, nb = ta.effective_sample_size or float(ta.sample_games), tb.effective_sample_size or float(tb.sample_games)
    mean_dur = expected_map_duration_min(ctx, p_map_a)
    closeness = 1.0 - abs(2.0 * p_map_a - 1.0)
    mu_extra = max(0.15, 0.55 + 0.65 * max(0.0, (mean_dur - 29.0) / 6.0) + 0.45 * closeness * max(0.2, mean_dur / 31.5 - 0.7))
    obs_totals: list[tuple[float, float]] = []
    if ta.avg_inhibitors_for is not None and ta.avg_inhibitors_against is not None:
        obs_totals.append((float(ta.avg_inhibitors_for) + float(ta.avg_inhibitors_against), na))
    if tb.avg_inhibitors_for is not None and tb.avg_inhibitors_against is not None:
        obs_totals.append((float(tb.avg_inhibitors_for) + float(tb.avg_inhibitors_against), nb))
    if obs_totals:
        prior_tot = 1.0 + mu_extra
        obs_avg = sum(v for v, _ in obs_totals) / len(obs_totals)
        eff_n = sum(w for _, w in obs_totals) / len(obs_totals)
        shrunk_tot = eb_shrink(obs_avg, eff_n, prior_tot, 12.0)
        mu_extra = max(0.15, shrunk_tot - 1.0)
    return nb_over_prob(mu_extra, dispersion_r=3.5, line=line - 1.0)


def first_inhibitor_prob_a(ctx: MatchQuantitativeContext, p_map_a: float) -> float:
    ta, tb = ctx.team_a, ctx.team_b
    na, nb = ta.effective_sample_size or float(ta.sample_games), tb.effective_sample_size or float(tb.sample_games)
    has_inh = ta.avg_inhibitors_for is not None and tb.avg_inhibitors_for is not None
    has_wr = ta.win_rate_ahead_15 is not None and tb.win_rate_ahead_15 is not None
    if has_inh:
        ia = eb_shrink(float(ta.avg_inhibitors_for), na, 0.95, 12.0)
        ib = eb_shrink(float(tb.avg_inhibitors_for), nb, 0.95, 12.0)
        base = 0.72 * p_map_a + 0.28 * (ia / max(1e-6, ia + ib))
    else:
        base = p_map_a
    if has_wr:
        wa = eb_shrink(float(ta.win_rate_ahead_15), na, 0.76, 12.0)
        wb = eb_shrink(float(tb.win_rate_ahead_15), nb, 0.76, 12.0)
        return _clip(base + 0.18 * (wa - wb))
    if not has_inh:
        ag_shift = 0.50 + 0.50 * max(-1.0, min(1.0, float(ta.early_agency_score) - float(tb.early_agency_score)))
        return _clip(0.85 * p_map_a + 0.15 * ag_shift)
    return _clip(base)


__all__ = [
    "dragon_handicap_prob", "dragon_soul_prob", "elder_dragon_prob", "evaluate_champion_or_outright_market",
    "expected_map_duration_min", "first_baron_prob_a", "first_dragon_prob_a", "first_herald_prob_a", "first_inhibitor_prob_a",
    "first_tower_prob_a", "game_duration_over_prob", "total_barons_over_prob", "total_dragons_over_prob",
    "total_inhibitors_over_prob", "total_towers_over_prob", "tower_handicap_prob",
]
