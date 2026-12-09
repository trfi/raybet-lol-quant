"""Duration-coupled objective models (Dragons, Soul, Barons, Towers, Inhibitors) & champion model facade."""
from __future__ import annotations

import math

import numpy as np
from scipy.stats import binom

from backend.engine.champion_models import evaluate_champion_or_outright_market
from backend.engine.count_models import eb_shrink, nb_over_prob
from backend.engine.schemas import MatchQuantitativeContext
from backend.engine.series_models import sigmoid

_T_GRID = np.arange(12, dtype=np.float64)
_DUR_OFFSETS = np.array([-6.3, -4.2, -2.1, 0.0, 2.1, 4.2, 6.3], dtype=np.float64)
_DUR_WEIGHTS = np.exp(-0.5 * (_DUR_OFFSETS / 4.2) ** 2)
_DUR_WEIGHTS /= float(_DUR_WEIGHTS.sum())


def _clip(p: float) -> float:
    return min(0.995, max(0.005, float(p)))


def expected_map_duration_min(ctx: MatchQuantitativeContext, p_map_a: float = 0.5) -> float:
    ta, tb = ctx.team_a, ctx.team_b
    na, nb = ta.effective_sample_size or float(ta.sample_games), tb.effective_sample_size or float(tb.sample_games)
    da = eb_shrink(ta.avg_game_duration_min, na, ctx.league_avg_duration_min, 10.0)
    db = eb_shrink(tb.avg_game_duration_min, nb, ctx.league_avg_duration_min, 10.0)
    ag_diff = max(-1.0, min(1.0, float(ta.early_agency_score) - float(tb.early_agency_score)))
    w_a = 0.50 + 0.25 * ag_diff
    stomp_trim = 0.85 * max(0.0, abs(2.0 * p_map_a - 1.0) - 0.35)
    return min(44.0, max(22.0, w_a * da + (1.0 - w_a) * db - stomp_trim))


def game_duration_over_prob(ctx: MatchQuantitativeContext, p_map_a: float, line: float) -> float:
    return _clip(sigmoid((expected_map_duration_min(ctx, p_map_a) - line) / 2.75))


def _dragon_count_pmf(ctx: MatchQuantitativeContext, p_map_a: float, mean_dur: float) -> np.ndarray:
    ta, tb = ctx.team_a, ctx.team_b
    na, nb = ta.effective_sample_size or float(ta.sample_games), tb.effective_sample_size or float(tb.sample_games)
    obs_tot = 0.5 * ((ta.avg_dragons_for + ta.avg_dragons_against) + (tb.avg_dragons_for + tb.avg_dragons_against))
    shrunk_tot = eb_shrink(obs_tot, 0.5 * (na + nb), ctx.league_avg_dragons, 12.0)
    pace_ratio = min(1.30, max(0.72, shrunk_tot / max(2.0, ctx.league_avg_dragons)))
    closeness = 1.0 - abs(2.0 * p_map_a - 1.0)
    pmf = np.zeros(9, dtype=np.float64)
    for off, w_q in zip(_DUR_OFFSETS, _DUR_WEIGHTS):
        d_q = min(50.0, max(18.0, mean_dur + float(off)))
        cap_d = max(1, min(8, int(math.floor((d_q - 4.2) / 5.0))))
        mu_d = max(0.4, ((d_q - 5.2) / 5.85) * pace_ratio * (0.88 + 0.16 * closeness))
        pmf[: cap_d + 1] += float(w_q) * binom.pmf(np.arange(cap_d + 1), cap_d, min(0.95, max(0.08, mu_d / cap_d)))
    s = float(pmf.sum())
    return pmf / s if s > 0 else pmf


def first_dragon_prob_a(ctx: MatchQuantitativeContext, p_map_a: float) -> float:
    ta, tb = ctx.team_a, ctx.team_b
    na, nb = ta.effective_sample_size or float(ta.sample_games), tb.effective_sample_size or float(tb.sample_games)
    fda, fdb = eb_shrink(ta.first_dragon_rate, na, 0.50, 12.0), eb_shrink(tb.first_dragon_rate, nb, 0.50, 12.0)
    ag_share = (0.35 + float(ta.early_agency_score)) / (0.70 + float(ta.early_agency_score) + float(tb.early_agency_score))
    return _clip(0.50 * (fda / max(1e-6, fda + fdb)) + 0.25 * ag_share + 0.25 * p_map_a)


def total_dragons_over_prob(ctx: MatchQuantitativeContext, p_map_a: float, line: float) -> float:
    pmf = _dragon_count_pmf(ctx, p_map_a, expected_map_duration_min(ctx, p_map_a))
    return _clip(float(pmf[np.arange(len(pmf), dtype=np.float64) > line].sum()))


def dragon_soul_prob(ctx: MatchQuantitativeContext, p_map_a: float, outcome_key: str) -> float:
    pmf = _dragon_count_pmf(ctx, p_map_a, expected_map_duration_min(ctx, p_map_a))
    ta, tb = ctx.team_a, ctx.team_b
    na, nb = ta.effective_sample_size or float(ta.sample_games), tb.effective_sample_size or float(tb.sample_games)
    da = eb_shrink(ta.avg_dragons_for, na, 0.5 * ctx.league_avg_dragons, 12.0)
    db = eb_shrink(tb.avg_dragons_for, nb, 0.5 * ctx.league_avg_dragons, 12.0)
    pref = da / max(1e-6, da + db) - 0.5
    qw, ql = min(0.88, max(0.52, 0.68 + 0.25 * pref)), min(0.48, max(0.12, 0.32 + 0.25 * pref))
    p_sa = p_sb = 0.0
    for k in range(4, len(pmf)):
        ne = min(7, k)
        sa_w = sum(math.comb(ne, j) * (qw ** j) * ((1.0 - qw) ** (ne - j)) for j in range(4, ne + 1))
        sb_w = sum(math.comb(ne, j) * ((1.0 - qw) ** j) * (qw ** (ne - j)) for j in range(4, ne + 1))
        sa_l = sum(math.comb(ne, j) * (ql ** j) * ((1.0 - ql) ** (ne - j)) for j in range(4, ne + 1))
        sb_l = sum(math.comb(ne, j) * ((1.0 - ql) ** j) * (ql ** (ne - j)) for j in range(4, ne + 1))
        p_sa += float(pmf[k]) * (p_map_a * sa_w + (1.0 - p_map_a) * sa_l)
        p_sb += float(pmf[k]) * (p_map_a * sb_w + (1.0 - p_map_a) * sb_l)
    p_yes = _clip(p_sa + p_sb)
    if outcome_key in {"yes", "no"}:
        return p_yes if outcome_key == "yes" else (1.0 - p_yes)
    return _clip(p_sa) if outcome_key == "A" else _clip(p_sb)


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
    mean_dur = expected_map_duration_min(ctx, p_map_a)
    closeness = 1.0 - abs(2.0 * p_map_a - 1.0)
    mu_extra = max(0.15, 0.55 + 0.65 * max(0.0, (mean_dur - 29.0) / 6.0) + 0.45 * closeness * max(0.2, mean_dur / 31.5 - 0.7))
    return nb_over_prob(mu_extra, dispersion_r=3.5, line=line - 1.0)


__all__ = [
    "dragon_soul_prob", "evaluate_champion_or_outright_market", "expected_map_duration_min",
    "first_baron_prob_a", "first_dragon_prob_a", "game_duration_over_prob", "total_barons_over_prob",
    "total_dragons_over_prob", "total_inhibitors_over_prob", "total_towers_over_prob", "tower_handicap_prob",
]
