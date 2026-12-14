"""Overdispersed count models (Correlated Bivariate Negative Binomial, Race-to-K, Order Statistics)."""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np
from scipy.stats import gamma as gamma_dist, nbinom

from backend.engine.count_player_models import (
    _ROLE_DEATH_SHARES,
    _ROLE_KILL_SHARES,
    _clip,
    _normalized_role_shares,
    max_player_stat_over_prob,
    support_total_kills_over_prob,
    surviving_champions_over_prob,
)
from backend.engine.schemas import MatchQuantitativeContext

_MAX_K = 60
_K_GRID = np.arange(_MAX_K + 1, dtype=np.float64)


@dataclass(frozen=True)
class MapKillDistribution:
    joint_pmf: np.ndarray
    mean_kills_a: float
    mean_kills_b: float
    mean_total_kills: float

    def total_kills_over(self, line: float) -> float:
        idx_sum = _K_GRID[:, None] + _K_GRID[None, :]
        return _clip(float(self.joint_pmf[idx_sum > line].sum()))

    def team_kills_over(self, side: str, line: float) -> float:
        marg = self.joint_pmf.sum(axis=1) if side == "A" else self.joint_pmf.sum(axis=0)
        return _clip(float(marg[_K_GRID > line].sum()))

    def kill_handicap_cover(self, side: str, line: float) -> float:
        diff = (_K_GRID[:, None] - _K_GRID[None, :]) if side == "A" else (_K_GRID[None, :] - _K_GRID[:, None])
        return _clip(float(self.joint_pmf[(diff + line) > 0.0].sum()))

    def ui_histogram(self) -> list[dict[str, float | str]]:
        idx_sum = _K_GRID[:, None] + _K_GRID[None, :]
        buckets = [
            ("<20", idx_sum < 20),
            ("20-24", (idx_sum >= 20) & (idx_sum <= 24)),
            ("25-27", (idx_sum >= 25) & (idx_sum <= 27)),
            ("28-32", (idx_sum >= 28) & (idx_sum <= 32)),
            (">32", idx_sum > 32),
        ]
        return [{"bucket": lbl, "prob_pct": round(float(self.joint_pmf[mask].sum()) * 100.0, 2)} for lbl, mask in buckets]


def eb_shrink(obs: float, n: float, prior: float, strength: float = 12.0) -> float:
    eff_n = max(0.0, float(n))
    return (eff_n * float(obs) + strength * float(prior)) / (eff_n + strength)


def nb_pmf_grid(mean: float, dispersion_r: float, grid: np.ndarray = _K_GRID) -> np.ndarray:
    mu = max(0.05, float(mean))
    r = max(0.6, float(dispersion_r))
    pmf = nbinom.pmf(grid, r, r / (r + mu))
    s = float(pmf.sum())
    return pmf / s if s > 0 else pmf


def nb_over_prob(mean: float, dispersion_r: float, line: float) -> float:
    mu, r = max(0.05, float(mean)), max(0.6, float(dispersion_r))
    k_floor = math.floor(line)
    if k_floor < 0:
        return 0.995
    return _clip(1.0 - float(nbinom.cdf(k_floor, r, r / (r + mu))))


def build_map_kill_distribution(
    ctx: MatchQuantitativeContext,
    map_win_prob_a: float,
    round_index: int = 1,
) -> MapKillDistribution:
    ta, tb = ctx.team_a, ctx.team_b
    na = ta.effective_sample_size or float(ta.sample_games)
    nb = tb.effective_sample_size or float(tb.sample_games)
    prior_team = 0.5 * ctx.league_avg_total_kills

    ka_for = eb_shrink(ta.avg_kills_for, na, prior_team, 12.0)
    ka_agn = eb_shrink(ta.avg_kills_against, na, prior_team, 12.0)
    kb_for = eb_shrink(tb.avg_kills_for, nb, prior_team, 12.0)
    kb_agn = eb_shrink(tb.avg_kills_against, nb, prior_team, 12.0)

    base_a, base_b = 0.5 * (ka_for + kb_agn), 0.5 * (kb_for + ka_agn)
    if ctx.h2h.avg_total_kills and ctx.h2h.total_maps > 0:
        h2h_tot = eb_shrink(ctx.h2h.avg_total_kills, ctx.h2h.total_maps, base_a + base_b, 10.0)
        scale = h2h_tot / max(1.0, base_a + base_b)
        base_a, base_b = base_a * scale, base_b * scale

    disp_scale = 1.0
    if ctx.is_fearless_draft and round_index >= 4:
        chaos_mult = 1.04 if round_index == 4 else 1.07
        disp_scale = 0.85 if round_index == 4 else 0.78
        base_a, base_b = base_a * chaos_mult, base_b * chaos_mult

    swing, pa = 3.2, map_win_prob_a
    mu_a_win, mu_b_loss = max(4.0, base_a + (1.0 - pa) * swing), max(2.5, base_b - (1.0 - pa) * swing)
    mu_a_loss, mu_b_win = max(2.5, base_a - pa * swing), max(4.0, base_b + pa * swing)

    g_shape = 7.5 * disp_scale
    g_factors = gamma_dist.ppf(np.linspace(0.1, 0.9, 5), a=g_shape, scale=1.0 / g_shape)
    joint = np.zeros((_MAX_K + 1, _MAX_K + 1), dtype=np.float64)
    w_q = 1.0 / len(g_factors)
    r_win, r_loss = 12.0 * disp_scale, 10.0 * disp_scale

    for g in g_factors:
        pa_w, pb_l = nb_pmf_grid(mu_a_win * g, r_win), nb_pmf_grid(mu_b_loss * g, r_loss)
        pa_l, pb_w = nb_pmf_grid(mu_a_loss * g, r_loss), nb_pmf_grid(mu_b_win * g, r_win)
        joint += w_q * (pa * np.outer(pa_w, pb_l) + (1.0 - pa) * np.outer(pa_l, pb_w))

    joint /= float(joint.sum())
    mean_a = float((joint.sum(axis=1) * _K_GRID).sum())
    mean_b = float((joint.sum(axis=0) * _K_GRID).sum())
    return MapKillDistribution(joint, mean_a, mean_b, mean_a + mean_b)


def pre_10m_kills_over_prob(ctx: MatchQuantitativeContext, line: float) -> float:
    ta, tb = ctx.team_a, ctx.team_b
    na, nb = ta.effective_sample_size or float(ta.sample_games), tb.effective_sample_size or float(tb.sample_games)
    mu_a = eb_shrink(ta.pre_10m_kills_avg, na, ctx.league_pre_10m_kills, 12.0)
    mu_b = eb_shrink(tb.pre_10m_kills_avg, nb, ctx.league_pre_10m_kills, 12.0)
    return nb_over_prob(max(0.8, 0.5 * (mu_a + mu_b)), dispersion_r=5.5, line=line)


def _direct_early_race_share(ctx: MatchQuantitativeContext, k_target: int, emp_share: float) -> float:
    ta, tb = ctx.team_a, ctx.team_b
    na, nb = ta.effective_sample_size or float(ta.sample_games), tb.effective_sample_size or float(tb.sample_games)
    parts: list[tuple[float, float]] = [(0.45, emp_share)]
    if k_target <= 5:
        if (
            ta.kills_at_10_for is not None and ta.deaths_at_10_avg is not None
            and tb.kills_at_10_for is not None and tb.deaths_at_10_avg is not None
        ):
            sa = eb_shrink(ta.kills_at_10_for / max(0.5, ta.kills_at_10_for + ta.deaths_at_10_avg), na, 0.5, 12.0)
            sb = eb_shrink(tb.kills_at_10_for / max(0.5, tb.kills_at_10_for + tb.deaths_at_10_avg), nb, 0.5, 12.0)
            parts.append((0.30, sa / max(1e-6, sa + sb)))
        if ta.avg_gd10 is not None and tb.avg_gd10 is not None:
            parts.append((0.15, 0.5 + 0.14 * math.tanh((float(ta.avg_gd10) - float(tb.avg_gd10)) / 1800.0)))
    else:
        if (
            ta.kills_at_15_for is not None and ta.deaths_at_15_avg is not None
            and tb.kills_at_15_for is not None and tb.deaths_at_15_avg is not None
        ):
            sa = eb_shrink(ta.kills_at_15_for / max(0.5, ta.kills_at_15_for + ta.deaths_at_15_avg), na, 0.5, 12.0)
            sb = eb_shrink(tb.kills_at_15_for / max(0.5, tb.kills_at_15_for + tb.deaths_at_15_avg), nb, 0.5, 12.0)
            parts.append((0.30, sa / max(1e-6, sa + sb)))
        if ta.avg_xpd15 is not None and tb.avg_xpd15 is not None:
            parts.append((0.15, 0.5 + 0.14 * math.tanh((float(ta.avg_xpd15) - float(tb.avg_xpd15)) / 2200.0)))
    ag_share = (0.35 + float(ta.early_agency_score)) / (0.70 + float(ta.early_agency_score) + float(tb.early_agency_score))
    parts.append((0.10, ag_share))
    w_tot = sum(w for w, _ in parts) or 1.0
    return sum(w * v for w, v in parts) / w_tot


def race_to_k_joint(ctx: MatchQuantitativeContext, k_target: int, kill_dist: MapKillDistribution) -> dict[tuple[int, int], float]:
    ta, tb = ctx.team_a, ctx.team_b
    na, nb = ta.effective_sample_size or float(ta.sample_games), tb.effective_sample_size or float(tb.sample_games)
    ra = ta.first_to_10_kills_rate if k_target >= 10 else ta.first_to_5_kills_rate
    rb = tb.first_to_10_kills_rate if k_target >= 10 else tb.first_to_5_kills_rate
    emp_a, emp_b = eb_shrink(ra, na, 0.5, 14.0), eb_shrink(rb, nb, 0.5, 14.0)
    emp_share = emp_a / max(1e-6, emp_a + emp_b)
    share_kill = kill_dist.mean_kills_a / max(1.0, kill_dist.mean_total_kills)

    if ta.early_stats_source in {"direct", "hybrid"} or tb.early_stats_source in {"direct", "hybrid"}:
        early_w = 0.55 if k_target <= 5 else 0.45
        early_share = _direct_early_race_share(ctx, k_target, emp_share)
        q = _clip((1.0 - early_w) * share_kill + early_w * early_share)
    else:
        q = _clip(0.65 * share_kill + 0.35 * emp_share)

    outcomes: dict[tuple[int, int], float] = {}
    for j in range(k_target):
        comb = math.comb(k_target - 1 + j, j)
        outcomes[(k_target, j)] = comb * (q ** k_target) * ((1.0 - q) ** j)
        outcomes[(j, k_target)] = comb * ((1.0 - q) ** k_target) * (q ** j)
    tot = sum(outcomes.values()) or 1.0
    return {k: v / tot for k, v in outcomes.items()}


__all__ = [
    "MapKillDistribution", "_ROLE_DEATH_SHARES", "_ROLE_KILL_SHARES", "_normalized_role_shares",
    "build_map_kill_distribution", "eb_shrink", "max_player_stat_over_prob", "nb_over_prob",
    "nb_pmf_grid", "pre_10m_kills_over_prob", "race_to_k_joint",
    "support_total_kills_over_prob", "surviving_champions_over_prob",
]
