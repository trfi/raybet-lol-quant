"""Walk-forward Brier and Log-Loss calibration tracker for 9 Early & Objective LoL markets."""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any

from backend.engine.backtest_replay import _clip_prob, _g
from backend.engine.count_models import eb_shrink, pre_10m_kills_over_prob
from backend.engine.objective_models import (
    first_baron_prob_a,
    first_dragon_prob_a,
    first_tower_prob_a,
    game_duration_over_prob,
    total_dragons_over_prob,
    total_inhibitors_over_prob,
    total_towers_over_prob,
)
from backend.engine.schemas import MatchQuantitativeContext

OBJECTIVE_MARKET_LINES: dict[str, float | None] = {
    "first_blood": None,
    "first_tower": None,
    "first_dragon": None,
    "first_baron": None,
    "total_dragons_ou": 4.5,
    "total_towers_ou": 12.5,
    "total_inhibitors_ou": 1.5,
    "game_duration_ou": 31.5,
    "pre_10m_kills_ou": 3.5,
}


def _opt_float(val: Any) -> float | None:
    try:
        return None if val is None else float(val)
    except (TypeError, ValueError):
        return None


@dataclass
class _MarketScoreAcc:
    brier: list[float] = field(default_factory=list)
    logloss: list[float] = field(default_factory=list)
    base_brier: list[float] = field(default_factory=list)
    base_logloss: list[float] = field(default_factory=list)
    prior_hits: int = 0
    prior_count: int = 0

    def add(self, pred: float, outcome: int, *, use_prior_baseline: bool = False) -> None:
        p = _clip_prob(pred)
        bp = _clip_prob((self.prior_hits + 2.0) / (self.prior_count + 4.0)) if use_prior_baseline else 0.50
        y = 1 if outcome else 0
        self.brier.append((p - y) ** 2)
        self.logloss.append(-(y * math.log(p) + (1 - y) * math.log(1.0 - p)))
        self.base_brier.append((bp - y) ** 2)
        self.base_logloss.append(-(y * math.log(bp) + (1 - y) * math.log(1.0 - bp)))
        self.prior_hits += y
        self.prior_count += 1

    def to_dict(self, line: float | None) -> dict[str, Any]:
        n = len(self.brier)
        if n == 0:
            return {
                "samples": 0, "brier_score": None, "log_loss": None,
                "baseline_brier": None, "baseline_log_loss": None,
                "brier_skill_vs_baseline": None, "line": line,
            }
        b = sum(self.brier) / n
        ll = sum(self.logloss) / n
        bb = sum(self.base_brier) / n
        bll = sum(self.base_logloss) / n
        return {
            "samples": n,
            "brier_score": round(b, 4),
            "log_loss": round(ll, 4),
            "baseline_brier": round(bb, 4),
            "baseline_log_loss": round(bll, 4),
            "brier_skill_vs_baseline": round(bb - b, 4),
            "line": line,
        }


class ObjectiveBacktestTracker:
    def __init__(self) -> None:
        self._acc: dict[str, _MarketScoreAcc] = {k: _MarketScoreAcc() for k in OBJECTIVE_MARKET_LINES}

    def evaluate_game(self, g: Any, ctx: MatchQuantitativeContext, p_blue_stat: float) -> None:
        na = ctx.team_a.effective_sample_size or float(ctx.team_a.sample_games)
        nb = ctx.team_b.effective_sample_size or float(ctx.team_b.sample_games)

        if (s := str(_g(g, "first_blood_side") or "").lower()) in {"blue", "red"}:
            fba = eb_shrink(ctx.team_a.first_blood_rate, na, 0.5, 14.0)
            fbb = eb_shrink(ctx.team_b.first_blood_rate, nb, 0.5, 14.0)
            p_fb = 0.70 * (fba / max(1e-6, fba + fbb)) + 0.30 * p_blue_stat
            self._acc["first_blood"].add(p_fb, 1 if s == "blue" else 0, use_prior_baseline=True)
        if (s := str(_g(g, "first_tower_side") or "").lower()) in {"blue", "red"}:
            self._acc["first_tower"].add(first_tower_prob_a(ctx, p_blue_stat), 1 if s == "blue" else 0, use_prior_baseline=True)
        if (s := str(_g(g, "first_dragon_side") or "").lower()) in {"blue", "red"}:
            self._acc["first_dragon"].add(first_dragon_prob_a(ctx, p_blue_stat), 1 if s == "blue" else 0, use_prior_baseline=True)
        if (s := str(_g(g, "first_baron_side") or "").lower()) in {"blue", "red"}:
            self._acc["first_baron"].add(first_baron_prob_a(ctx, p_blue_stat), 1 if s == "blue" else 0, use_prior_baseline=True)

        bd, rd = _opt_float(_g(g, "blue_dragons")), _opt_float(_g(g, "red_dragons"))
        if bd is not None and rd is not None and (bd + rd) > 0:
            line = float(OBJECTIVE_MARKET_LINES["total_dragons_ou"] or 4.5)
            self._acc["total_dragons_ou"].add(total_dragons_over_prob(ctx, p_blue_stat, line), 1 if (bd + rd) > line else 0, use_prior_baseline=True)

        bt, rt = _opt_float(_g(g, "blue_towers")), _opt_float(_g(g, "red_towers"))
        if bt is not None and rt is not None and (bt + rt) > 0:
            line = float(OBJECTIVE_MARKET_LINES["total_towers_ou"] or 12.5)
            self._acc["total_towers_ou"].add(total_towers_over_prob(ctx, p_blue_stat, line), 1 if (bt + rt) > line else 0, use_prior_baseline=True)

        bi, ri = _opt_float(_g(g, "blue_inhibitors")), _opt_float(_g(g, "red_inhibitors"))
        if bi is not None and ri is not None:
            line = float(OBJECTIVE_MARKET_LINES["total_inhibitors_ou"] or 1.5)
            self._acc["total_inhibitors_ou"].add(total_inhibitors_over_prob(ctx, p_blue_stat, line), 1 if (bi + ri) > line else 0, use_prior_baseline=True)

        dur = _opt_float(_g(g, "duration_min"))
        if dur is not None and dur >= 15.0:
            line = float(OBJECTIVE_MARKET_LINES["game_duration_ou"] or 31.5)
            self._acc["game_duration_ou"].add(game_duration_over_prob(ctx, p_blue_stat, line), 1 if dur > line else 0, use_prior_baseline=True)

        k10_b, k10_r = _opt_float(_g(g, "kills_at_10_blue")), _opt_float(_g(g, "kills_at_10_red"))
        if k10_b is not None and k10_r is not None:
            line = float(OBJECTIVE_MARKET_LINES["pre_10m_kills_ou"] or 3.5)
            self._acc["pre_10m_kills_ou"].add(pre_10m_kills_over_prob(ctx, line), 1 if (k10_b + k10_r) > line else 0, use_prior_baseline=True)

    def summarize(self) -> dict[str, dict[str, Any]]:
        return {k: self._acc[k].to_dict(line) for k, line in OBJECTIVE_MARKET_LINES.items()}
