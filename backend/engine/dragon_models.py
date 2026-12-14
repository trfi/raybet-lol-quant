"""Duration-coupled Dragon, Elemental Soul, Dragon Handicap, and Elder Dragon models."""
from __future__ import annotations

import math

import numpy as np
from scipy.stats import binom

from backend.engine.count_models import eb_shrink, nb_over_prob
from backend.engine.schemas import MatchQuantitativeContext
from backend.engine.series_models import sigmoid

_D_GRID = np.arange(9, dtype=np.float64)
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


def _elemental_drake_pmf(ctx: MatchQuantitativeContext, p_map_a: float, mean_dur: float) -> np.ndarray:
    ta, tb = ctx.team_a, ctx.team_b
    if ta.avg_elemental_drakes is None and tb.avg_elemental_drakes is None:
        return _dragon_count_pmf(ctx, p_map_a, mean_dur)
    na, nb = ta.effective_sample_size or float(ta.sample_games), tb.effective_sample_size or float(tb.sample_games)
    prior_elem = max(2.0, ctx.league_avg_dragons - 0.15)
    ea = eb_shrink(ta.avg_elemental_drakes, na, 0.5 * prior_elem, 12.0) if ta.avg_elemental_drakes is not None else 0.5 * prior_elem
    eb = eb_shrink(tb.avg_elemental_drakes, nb, 0.5 * prior_elem, 12.0) if tb.avg_elemental_drakes is not None else 0.5 * prior_elem
    pace_ratio = min(1.30, max(0.72, (ea + eb) / prior_elem))
    closeness = 1.0 - abs(2.0 * p_map_a - 1.0)
    pmf = np.zeros(8, dtype=np.float64)
    for off, w_q in zip(_DUR_OFFSETS, _DUR_WEIGHTS):
        d_q = min(48.0, max(18.0, mean_dur + float(off)))
        cap_e = max(1, min(7, int(math.floor((d_q - 4.2) / 5.0))))
        mu_e = max(0.4, ((d_q - 5.4) / 5.95) * pace_ratio * (0.88 + 0.16 * closeness))
        pmf[: cap_e + 1] += float(w_q) * binom.pmf(np.arange(cap_e + 1), cap_e, min(0.95, max(0.08, mu_e / cap_e)))
    s = float(pmf.sum())
    return pmf / s if s > 0 else pmf


def _dragon_share_rates(ctx: MatchQuantitativeContext, use_elemental: bool = False) -> tuple[float, float]:
    ta, tb = ctx.team_a, ctx.team_b
    na, nb = ta.effective_sample_size or float(ta.sample_games), tb.effective_sample_size or float(tb.sample_games)
    prior_half = 0.5 * (max(2.0, ctx.league_avg_dragons - 0.15) if use_elemental else ctx.league_avg_dragons)
    raw_a = ta.avg_elemental_drakes if (use_elemental and ta.avg_elemental_drakes is not None) else ta.avg_dragons_for
    raw_b = tb.avg_elemental_drakes if (use_elemental and tb.avg_elemental_drakes is not None) else tb.avg_dragons_for
    da, db = eb_shrink(raw_a, na, prior_half, 12.0), eb_shrink(raw_b, nb, prior_half, 12.0)
    pref = da / max(1e-6, da + db) - 0.5
    return min(0.88, max(0.52, 0.68 + 0.25 * pref)), min(0.48, max(0.12, 0.32 + 0.25 * pref))


def first_dragon_prob_a(ctx: MatchQuantitativeContext, p_map_a: float) -> float:
    ta, tb = ctx.team_a, ctx.team_b
    na, nb = ta.effective_sample_size or float(ta.sample_games), tb.effective_sample_size or float(tb.sample_games)
    fda, fdb = eb_shrink(ta.first_dragon_rate, na, 0.50, 12.0), eb_shrink(tb.first_dragon_rate, nb, 0.50, 12.0)
    ag_share = (0.35 + float(ta.early_agency_score)) / (0.70 + float(ta.early_agency_score) + float(tb.early_agency_score))
    return _clip(0.50 * (fda / max(1e-6, fda + fdb)) + 0.25 * ag_share + 0.25 * p_map_a)


def total_dragons_over_prob(ctx: MatchQuantitativeContext, p_map_a: float, line: float) -> float:
    pmf = _dragon_count_pmf(ctx, p_map_a, expected_map_duration_min(ctx, p_map_a))
    return _clip(float(pmf[np.arange(len(pmf), dtype=np.float64) > line].sum()))


def _dragon_joint_pmf(ctx: MatchQuantitativeContext, p_map_a: float) -> np.ndarray:
    pmf = _dragon_count_pmf(ctx, p_map_a, expected_map_duration_min(ctx, p_map_a))
    qw, ql = _dragon_share_rates(ctx, use_elemental=False)
    joint = np.zeros((9, 9), dtype=np.float64)
    for k in range(len(pmf)):
        pk = float(pmf[k])
        if pk <= 0.0:
            continue
        js = np.arange(k + 1)
        pa_k = p_map_a * binom.pmf(js, k, qw) + (1.0 - p_map_a) * binom.pmf(js, k, ql)
        for j in range(k + 1):
            joint[j, k - j] += pk * float(pa_k[j])
    tot = float(joint.sum())
    return joint / tot if tot > 0 else joint


def dragon_handicap_prob(ctx: MatchQuantitativeContext, p_map_a: float, side: str, line: float) -> float:
    joint = _dragon_joint_pmf(ctx, p_map_a)
    diff = (_D_GRID[:, None] - _D_GRID[None, :]) if side == "A" else (_D_GRID[None, :] - _D_GRID[:, None])
    return _clip(float(joint[(diff + line) > 0.0].sum()))


def dragon_soul_prob(ctx: MatchQuantitativeContext, p_map_a: float, outcome_key: str) -> float:
    pmf = _elemental_drake_pmf(ctx, p_map_a, expected_map_duration_min(ctx, p_map_a))
    qw, ql = _dragon_share_rates(ctx, use_elemental=True)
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


def elder_dragon_prob(
    ctx: MatchQuantitativeContext, p_map_a: float, outcome_key: str, line: float | None = None,
) -> float | None:
    if outcome_key not in {"yes", "no", "over", "under"}:
        return None
    if outcome_key in {"over", "under"} and line is None:
        return None
    ta, tb = ctx.team_a, ctx.team_b
    na, nb = ta.effective_sample_size or float(ta.sample_games), tb.effective_sample_size or float(tb.sample_games)
    mean_dur = expected_map_duration_min(ctx, p_map_a)
    p_dur_34 = sigmoid((mean_dur - 34.0) / 2.75)
    p_soul = dragon_soul_prob(ctx, p_map_a, "yes")
    prior_mu = max(0.03, 0.55 * p_dur_34 * (0.45 + 0.55 * p_soul))
    if ta.avg_elders is not None or tb.avg_elders is not None:
        ea = eb_shrink(ta.avg_elders, na, 0.5 * prior_mu, 16.0) if ta.avg_elders is not None else 0.5 * prior_mu
        eb = eb_shrink(tb.avg_elders, nb, 0.5 * prior_mu, 16.0) if tb.avg_elders is not None else 0.5 * prior_mu
        mu_elders = max(0.02, 0.55 * (ea + eb) + 0.45 * prior_mu)
    else:
        mu_elders = prior_mu
    if outcome_key in {"yes", "no"}:
        p_yes = _clip(min(nb_over_prob(mu_elders, dispersion_r=2.5, line=0.5), p_soul))
        return p_yes if outcome_key == "yes" else _clip(1.0 - p_yes)
    p_ov = _clip(min(nb_over_prob(mu_elders, dispersion_r=2.5, line=float(line)), p_soul if float(line) < 1.0 else 0.995))
    return p_ov if outcome_key == "over" else _clip(1.0 - p_ov)
