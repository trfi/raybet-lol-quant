"""Player-level order-statistic, support kills, and surviving champions count models."""
from __future__ import annotations

import math

import numpy as np
from scipy.stats import gamma as gamma_dist, nbinom

from backend.engine.schemas import MatchQuantitativeContext, TeamQuantitativeStats

_ROLES_ORDER = ("TOP", "JUNGLE", "MID", "BOT", "SUPPORT")
_ROLE_KILL_SHARES = (0.21, 0.22, 0.27, 0.25, 0.05)
_ROLE_DEATH_SHARES = (0.21, 0.21, 0.18, 0.17, 0.23)


def _clip(p: float) -> float:
    return min(0.995, max(0.005, float(p)))


def _normalized_role_shares(raw: list[float] | tuple[float, ...] | None, fallback: tuple[float, ...]) -> tuple[float, ...]:
    if raw and len(raw) == 5:
        vals = [max(0.005, float(v)) for v in raw]
        if (tot := sum(vals)) > 0:
            return tuple(v / tot for v in vals)
    return fallback


def _kill_role_shares_with_damage(team: TeamQuantitativeStats) -> tuple[float, ...]:
    ks = _normalized_role_shares(team.role_kill_shares, _ROLE_KILL_SHARES)
    if team.role_damage_shares and len(team.role_damage_shares) == 5:
        ds = _normalized_role_shares(team.role_damage_shares, ks)
        blended = [0.78 * k + 0.22 * d for k, d in zip(ks, ds)]
        tot = sum(blended) or 1.0
        return tuple(v / tot for v in blended)
    return ks


def _lane_role_mults(ctx: MatchQuantitativeContext) -> tuple[tuple[float, ...], tuple[float, ...]]:
    ld_map = dict(ctx.lane_diff_at_15)
    if not ld_map and ctx.team_a.lane_gd15_by_role and ctx.team_b.lane_gd15_by_role:
        ld_map = {
            r: float(ctx.team_a.lane_gd15_by_role[r]) - float(ctx.team_b.lane_gd15_by_role[r])
            for r in _ROLES_ORDER if r in ctx.team_a.lane_gd15_by_role and r in ctx.team_b.lane_gd15_by_role
        }
    if not ld_map:
        return (1.0, 1.0, 1.0, 1.0, 1.0), (1.0, 1.0, 1.0, 1.0, 1.0)
    shifts = [0.12 * math.tanh(float(ld_map.get(r, 0.0)) / 900.0) for r in _ROLES_ORDER]
    return tuple(1.0 + s for s in shifts), tuple(1.0 - s for s in shifts)


def max_player_stat_over_prob(
    ctx: MatchQuantitativeContext, kill_dist: object, line: float, stat: str = "kills", scale: float = 1.0,
) -> float:
    k_floor = math.floor(line)
    if k_floor < 0:
        return 0.995
    mean_a = float(getattr(kill_dist, "mean_kills_a"))
    mean_b = float(getattr(kill_dist, "mean_kills_b"))
    if stat == "kills":
        sa, sb = _kill_role_shares_with_damage(ctx.team_a), _kill_role_shares_with_damage(ctx.team_b)
        ma, mb = _lane_role_mults(ctx)
        sa = _normalized_role_shares([s * m for s, m in zip(sa, ma)], sa)
        sb = _normalized_role_shares([s * m for s, m in zip(sb, mb)], sb)
        team_specs = ((mean_a * scale, sa), (mean_b * scale, sb))
    else:
        sa = _normalized_role_shares(ctx.team_a.role_death_shares, _ROLE_DEATH_SHARES)
        sb = _normalized_role_shares(ctx.team_b.role_death_shares, _ROLE_DEATH_SHARES)
        team_specs = ((mean_b * scale, sa), (mean_a * scale, sb))

    g_factors = gamma_dist.ppf(np.linspace(0.15, 0.85, 5), a=8.0, scale=1.0 / 8.0)
    r_p = 4.8 if stat == "kills" else 5.5
    cdf_all_below = 0.0
    for g in g_factors:
        prod_cdf = 1.0
        for t_mu, shares in team_specs:
            for sh in shares:
                mu_p = max(0.15, t_mu * sh * g)
                prod_cdf *= float(nbinom.cdf(k_floor, r_p, r_p / (r_p + mu_p)))
        cdf_all_below += prod_cdf / len(g_factors)
    return _clip(1.0 - cdf_all_below)


def support_total_kills_over_prob(ctx: MatchQuantitativeContext, kill_dist: object, line: float) -> float:
    from backend.engine.count_models import eb_shrink, nb_over_prob

    ta, tb = ctx.team_a, ctx.team_b
    na, nb = ta.effective_sample_size or float(ta.sample_games), tb.effective_sample_size or float(tb.sample_games)
    sup_a, sup_b = eb_shrink(ta.support_avg_kills, na, 0.85, 12.0), eb_shrink(tb.support_avg_kills, nb, 0.85, 12.0)
    mean_tot = float(getattr(kill_dist, "mean_total_kills"))
    pace_factor = mean_tot / max(10.0, ctx.league_avg_total_kills)
    agg_mult = min(1.8, max(0.5, 0.5 * (float(ta.support_kill_aggression) + float(tb.support_kill_aggression))))
    return nb_over_prob((sup_a + sup_b) * pace_factor * agg_mult, dispersion_r=4.2, line=line)


def surviving_champions_over_prob(
    ctx: MatchQuantitativeContext, kill_dist: object, map_win_prob_a: float, line: float,
) -> float:
    dominance = abs(map_win_prob_a - 0.5) * 2.0
    bloodiness = min(1.5, max(0.6, float(getattr(kill_dist, "mean_total_kills")) / 27.5))
    mean_alive = min(8.2, max(3.8, 5.75 + 1.15 * dominance - 0.55 * (bloodiness - 1.0)))
    grid = np.arange(1, 11, dtype=np.float64)
    weights = np.exp(-0.5 * ((grid - mean_alive) / 1.65) ** 2)
    weights /= float(weights.sum())
    return _clip(float(weights[grid > line].sum()))
