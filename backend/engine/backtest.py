"""Chronological walk-forward calibration and Quarter-Kelly ROI backtester on historical LoL games."""
from __future__ import annotations

from dataclasses import dataclass, field
import importlib
import inspect
import math
from typing import Any, Sequence

import numpy as np
from scipy.optimize import minimize, minimize_scalar

from backend.engine.adapters import finalize_reliability
from backend.engine.count_models import build_map_kill_distribution
from backend.engine.devig import devig_market
from backend.engine.ensemble import combine_market_probabilities
from backend.engine.kelly import evaluate_bet_sizing
from backend.engine.schemas import MatchQuantitativeContext, TeamQuantitativeStats
from backend.engine.series_models import compute_neutral_map_prob, compute_side_map_probs, logit, sigmoid


@dataclass
class _RollingTeamState:
    name: str
    elo: float = 1500.0
    games: int = 0
    wins: list[int] = field(default_factory=list)
    blue_wins: int = 0
    blue_games: int = 0
    red_wins: int = 0
    red_games: int = 0
    kills_for: list[int] = field(default_factory=list)
    kills_against: list[int] = field(default_factory=list)
    pre10_totals: list[float] = field(default_factory=list)

    def to_stats(self, tier: int = 2) -> TeamQuantitativeStats:
        n = self.games
        last10 = self.wins[-10:] if self.wins else []
        wr = sum(last10) / len(last10) if last10 else 0.50
        b_wr = (self.blue_wins + 2.6) / (self.blue_games + 5.0)
        r_wr = (self.red_wins + 2.4) / (self.red_games + 5.0)
        kf = sum(self.kills_for[-20:]) / len(self.kills_for[-20:]) if self.kills_for else 13.5
        ka = sum(self.kills_against[-20:]) / len(self.kills_against[-20:]) if self.kills_against else 13.5
        p10 = sum(self.pre10_totals[-15:]) / len(self.pre10_totals[-15:]) if self.pre10_totals else 3.4
        rd = max(65.0, 200.0 / math.sqrt(1.0 + 0.25 * n))
        return TeamQuantitativeStats(
            team_name=self.name, canonical_name=self.name, league_tier=tier, elo=self.elo, glicko_rd=rd,
            sample_games=n, effective_sample_size=float(n), recent_win_rate=wr, blue_side_win_rate=b_wr,
            red_side_win_rate=r_wr, avg_kills_for=kf, avg_kills_against=ka, avg_total_kills=kf + ka,
            pre_10m_kills_avg=p10,
        )


async def run_walk_forward_backtest(
    games: Sequence[Any] | None = None, max_matches: int = 200, min_win_prob: float = 0.55,
    min_ev_pct: float = 1.5, initial_bankroll_k: float = 206.0,
) -> dict[str, Any]:
    records = list(games) if games is not None else await _load_provider_games(max_matches)
    ordered = sorted(records, key=lambda g: str(_g(g, "date_utc") or _g(g, "game_id") or ""))
    if max_matches > 0:
        ordered = ordered[-max_matches:]

    teams: dict[str, _RollingTeamState] = {}
    brier_terms: list[float] = []
    logloss_terms: list[float] = []
    prob_outcome_pairs: list[tuple[float, int]] = []
    settled_bets: list[dict[str, Any]] = []

    bankroll = float(initial_bankroll_k)
    peak_bankroll = bankroll
    max_dd_pct = 0.0

    for g in ordered:
        blue = str(_g(g, "blue_team") or "").strip()
        red = str(_g(g, "red_team") or "").strip()
        winner_side = str(_g(g, "winner_side") or "").lower()
        if not blue or not red or winner_side not in {"blue", "red"}:
            continue

        bk = int(_g(g, "blue_kills") or 0)
        rk = int(_g(g, "red_kills") or 0)
        tier_num = int(_g(g, "tier") or 2)
        blue_won = 1 if winner_side == "blue" else 0

        st_a = teams.setdefault(blue, _RollingTeamState(name=blue))
        st_b = teams.setdefault(red, _RollingTeamState(name=red))

        ctx = finalize_reliability(
            MatchQuantitativeContext(team_a=st_a.to_stats(tier_num), team_b=st_b.to_stats(tier_num)),
            str(_g(g, "tournament") or ""),
        )
        p_neutral = compute_neutral_map_prob(ctx)
        p_blue_stat, _ = compute_side_map_probs(ctx, p_neutral)
        kill_dist = build_map_kill_distribution(ctx, p_blue_stat)

        # Coarse baseline bookmaker pricing (Elo-only without side/form/kill-pace adjustments + 5.6% vig)
        elo_only_p = sigmoid((st_a.elo - st_b.elo) * (math.log(10.0) / 400.0) + 0.04)
        vig = 1.056
        odds_blue = float(_g(g, "blue_odds") or round(max(1.08, 1.0 / max(0.05, min(0.95, elo_only_p * vig))), 3))
        odds_red = float(_g(g, "red_odds") or round(max(1.08, 1.0 / max(0.05, min(0.95, (1.0 - elo_only_p) * vig))), 3))
        dv = devig_market([odds_blue, odds_red], method="shin")
        ens = combine_market_probabilities(dv.true_probs, [p_blue_stat, 1.0 - p_blue_stat], None, None, ctx.data_reliability or 0.5)

        p_ens_blue = min(0.995, max(0.005, ens[0].win_prob))
        brier_terms.append((p_ens_blue - blue_won) ** 2)
        logloss_terms.append(-(blue_won * math.log(p_ens_blue) + (1 - blue_won) * math.log(1.0 - p_ens_blue)))
        prob_outcome_pairs.append((p_ens_blue, blue_won))
        prob_outcome_pairs.append((1.0 - p_ens_blue, 1 - blue_won))

        candidates = [
            (ens[0].win_prob, dv.true_probs[0], odds_blue, ens[0].confidence, blue_won),
            (ens[1].win_prob, dv.true_probs[1], odds_red, ens[1].confidence, 1 - blue_won),
        ]
        if bk + rk > 0:
            p_over = kill_dist.total_kills_over(26.5)
            dv_k = devig_market([1.89, 1.89], method="shin")
            ens_k = combine_market_probabilities(dv_k.true_probs, [p_over, 1.0 - p_over], None, None, ctx.data_reliability or 0.5)
            over_won = 1 if (bk + rk) > 26.5 else 0
            candidates.append((ens_k[0].win_prob, dv_k.true_probs[0], 1.89, ens_k[0].confidence, over_won))
            candidates.append((ens_k[1].win_prob, dv_k.true_probs[1], 1.89, ens_k[1].confidence, 1 - over_won))

        for wp, dp, odds_val, conf, won in candidates:
            decision = evaluate_bet_sizing(
                win_prob=wp,
                implied_prob_devig=dp,
                decimal_odds=odds_val,
                confidence=conf,
                data_reliability=ctx.data_reliability or 0.5,
                bankroll_k=max(50.0, bankroll),
            )
            if decision.tier != "SKIP" and wp >= min_win_prob and decision.ev_pct >= min_ev_pct and decision.recommended_stake_k > 0:
                pnl = decision.recommended_stake_k * (odds_val - 1.0) if won else -decision.recommended_stake_k
                bankroll += pnl
                peak_bankroll = max(peak_bankroll, bankroll)
                dd = ((peak_bankroll - bankroll) / max(1.0, peak_bankroll)) * 100.0
                max_dd_pct = max(max_dd_pct, dd)
                settled_bets.append({"tier": decision.tier, "won": won, "odds": odds_val, "stake_k": decision.recommended_stake_k, "pnl_k": pnl})

        _update_team_state(st_a, st_b, blue_won, bk, rk, _g(g, "kills_at_10_blue"), _g(g, "kills_at_10_red"))

    return _summarize_backtest(len(brier_terms), brier_terms, logloss_terms, prob_outcome_pairs, settled_bets, max_dd_pct)


async def _load_provider_games(limit: int) -> list[Any]:
    try:
        mod = importlib.import_module("backend.providers.lol_stats")
        svc_cls = getattr(mod, "LolStatsService", None)
        if svc_cls is not None:
            svc = svc_cls()
            fn = getattr(svc, "get_historical_games_for_backtest", None)
            if fn is not None:
                res = fn(limit=max(40, limit))
                return list(await res if inspect.isawaitable(res) else res)
    except Exception:
        pass
    return []


def _update_team_state(a: _RollingTeamState, b: _RollingTeamState, a_won: int, bk: int, rk: int, k10_b: Any, k10_r: Any) -> None:
    exp_a = 1.0 / (1.0 + 10.0 ** ((b.elo - a.elo) / 400.0))
    delta = 28.0 * (float(a_won) - exp_a)
    a.elo += delta
    b.elo -= delta
    a.games += 1
    b.games += 1
    a.wins.append(a_won)
    b.wins.append(1 - a_won)
    a.blue_games += 1
    a.blue_wins += a_won
    b.red_games += 1
    b.red_wins += 1 - a_won
    if bk + rk > 0:
        a.kills_for.append(bk)
        a.kills_against.append(rk)
        b.kills_for.append(rk)
        b.kills_against.append(bk)
    if k10_b is not None and k10_r is not None:
        tot10 = float(k10_b) + float(k10_r)
        a.pre10_totals.append(tot10)
        b.pre10_totals.append(tot10)


def _summarize_backtest(
    n_matches: int,
    brier: list[float],
    logloss: list[float],
    pairs: list[tuple[float, int]],
    bets: list[dict[str, Any]],
    max_dd_pct: float,
) -> dict[str, Any]:
    tot_stake = sum(b["stake_k"] for b in bets)
    tot_pnl = sum(b["pnl_k"] for b in bets)
    tier_rows = []
    for t in ("S", "A", "B"):
        tb = [b for b in bets if b["tier"] == t]
        st = sum(x["stake_k"] for x in tb)
        pnl = sum(x["pnl_k"] for x in tb)
        tier_rows.append({
            "tier": t, "bets": len(tb),
            "hit_rate": round(sum(x["won"] for x in tb) / len(tb), 4) if tb else 0.0,
            "avg_odds": round(sum(x["odds"] for x in tb) / len(tb), 3) if tb else 0.0,
            "roi_pct": round((pnl / st) * 100.0, 2) if st > 0 else 0.0, "profit_k": round(pnl, 2),
        })

    bins_spec = [("55-60%", 0.55, 0.60), ("60-65%", 0.60, 0.65), ("65-70%", 0.65, 0.70), ("70-80%", 0.70, 0.80), ("80%+", 0.80, 1.01)]
    cal_bins = [
        {
            "bin_label": lbl,
            "predicted_avg": round(sum(p for p, _ in pts) / len(pts), 4) if (pts := [(p, y) for p, y in pairs if lo <= p < hi]) else round(0.5 * (lo + min(hi, 0.9)), 4),
            "actual_win_rate": round(sum(y for _, y in pts) / len(pts), 4) if pts else 0.0,
            "count": len(pts),
        }
        for lbl, lo, hi in bins_spec
    ]

    return {
        "sample_matches": n_matches, "sample_bets": len(bets),
        "brier_score": round(sum(brier) / len(brier), 4) if brier else 0.0,
        "log_loss": round(sum(logloss) / len(logloss), 4) if logloss else 0.0,
        "overall_hit_rate": round(sum(b["won"] for b in bets) / len(bets), 4) if bets else 0.0,
        "overall_roi_pct": round((tot_pnl / tot_stake) * 100.0, 2) if tot_stake > 0 else 0.0,
        "max_drawdown_pct": round(max_dd_pct, 2), "tier_breakdown": tier_rows, "calibration_bins": cal_bins,
    }


def _g(obj: Any, key: str) -> Any:
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def _clip_prob(p: float) -> float:
    return min(0.995, max(0.005, float(p)))


def _fit_calibration_and_weights(rows: list[dict[str, Any]]) -> dict[str, Any]:
    default_weights = {"w_mkt": 0.40, "w_stat": 0.34, "w_jev": 0.19, "w_llm": 0.07}
    n = len(rows)
    if n < 15:
        return {
            "ready": False,
            "sample_size": n,
            "temperature": 1.0,
            "calibrated_log_loss": None,
            "weights": default_weights,
            "note": f"Cần tối thiểu 15 lệnh đã tất toán để hiệu chỉnh (hiện có {n}).",
        }

    logits_pred = np.array([logit(_clip_prob(r["win_prob"])) for r in rows], dtype=np.float64)
    ys = np.array([float(r["won"]) for r in rows], dtype=np.float64)

    def _temp_loss(t: float) -> float:
        scaled = np.clip(logits_pred / max(0.25, t), -30.0, 30.0)
        probs = np.clip(1.0 / (1.0 + np.exp(-scaled)), 1e-6, 1.0 - 1e-6)
        return float(-np.mean(ys * np.log(probs) + (1.0 - ys) * np.log(1.0 - probs)))

    res_t = minimize_scalar(_temp_loss, bounds=(0.5, 2.5), method="bounded")
    opt_temp = round(float(res_t.x), 3) if res_t.success else 1.0
    cal_ll = round(float(res_t.fun), 4) if res_t.success else None

    comp_rows = [r for r in rows if r.get("devig_prob") is not None and r.get("stat_prob") is not None]
    weights_out = dict(default_weights)
    if len(comp_rows) >= 15:
        y_c = np.array([float(r["won"]) for r in comp_rows], dtype=np.float64)
        lo_m = np.array([logit(_clip_prob(r["devig_prob"])) for r in comp_rows], dtype=np.float64)
        lo_s = np.array([logit(_clip_prob(r["stat_prob"])) for r in comp_rows], dtype=np.float64)
        lo_j = np.array(
            [logit(_clip_prob(r["jev_prob"])) if r.get("jev_prob") is not None else logit(_clip_prob(r["stat_prob"])) for r in comp_rows],
            dtype=np.float64,
        )
        lo_l = np.array(
            [logit(_clip_prob(r["llm_prob"])) if r.get("llm_prob") is not None else logit(_clip_prob(r["stat_prob"])) for r in comp_rows],
            dtype=np.float64,
        )
        prior_vec = np.array([0.40, 0.34, 0.19, 0.07], dtype=np.float64)

        def _weight_loss(z: np.ndarray) -> float:
            ez = np.exp(z - np.max(z))
            w = ez / np.sum(ez)
            pooled = (w[0] * lo_m + w[1] * lo_s + w[2] * lo_j + w[3] * lo_l) / opt_temp
            probs = np.clip(1.0 / (1.0 + np.exp(-np.clip(pooled, -30.0, 30.0))), 1e-6, 1.0 - 1e-6)
            ll = float(-np.mean(y_c * np.log(probs) + (1.0 - y_c) * np.log(1.0 - probs)))
            reg = 0.002 * float(np.sum((w - prior_vec) ** 2))
            return ll + reg

        init_z = np.log(prior_vec)
        opt_w = minimize(_weight_loss, init_z, method="Nelder-Mead", options={"maxiter": 400})
        if opt_w.success:
            ez = np.exp(opt_w.x - np.max(opt_w.x))
            w = ez / np.sum(ez)
            w_round = [round(float(v), 4) for v in w]
            w_round[0] = round(w_round[0] + (1.0 - sum(w_round)), 4)
            weights_out = {"w_mkt": w_round[0], "w_stat": w_round[1], "w_jev": w_round[2], "w_llm": w_round[3]}
            cal_ll = round(float(_weight_loss(opt_w.x)), 4)

    return {
        "ready": True,
        "sample_size": n,
        "temperature": opt_temp,
        "calibrated_log_loss": cal_ll,
        "weights": weights_out,
        "note": f"Hiệu chỉnh thành công trên {n} lệnh đã tất toán (T={opt_temp:.2f}).",
    }


def run_real_odds_replay_backtest(
    settled_bets: Sequence[dict[str, Any]],
    *,
    initial_bankroll_k: float = 206.0,
) -> dict[str, Any]:
    decided: list[dict[str, Any]] = []
    match_ids: set[str] = set()
    brier_terms: list[float] = []
    logloss_terms: list[float] = []
    prob_outcome_pairs: list[tuple[float, int]] = []
    clv_values: list[float] = []

    bankroll = float(initial_bankroll_k)
    peak_bankroll = bankroll
    max_dd_pct = 0.0

    for idx, row in enumerate(settled_bets or []):
        status = str(_g(row, "status") or "").strip().lower()
        raw_won = _g(row, "won")
        if raw_won is None:
            if status == "won":
                won = 1
            elif status == "lost":
                won = 0
            else:
                continue
        else:
            if status in {"pending", "void", "cancelled", "canceled", "error"}:
                continue
            won = 1 if bool(raw_won) else 0

        odds_raw = _g(row, "decimal_odds")
        if odds_raw is None:
            odds_raw = _g(row, "odds")
        odds_val = max(1.01, float(odds_raw or 1.85))

        wp_raw = _g(row, "win_prob")
        if wp_raw is None:
            wp_raw = _g(row, "predicted_win_prob")
        wp = _clip_prob(float(wp_raw if wp_raw is not None else (1.0 / odds_val)))

        stake_k = max(0.0, float(_g(row, "stake_k") or 10.0))
        profit_raw = _g(row, "profit_k")
        pnl_k = float(profit_raw) if profit_raw is not None else (stake_k * (odds_val - 1.0) if won else -stake_k)
        tier = str(_g(row, "tier") or "B").upper()

        mid = str(_g(row, "match_id") or f"bet_{idx}")
        match_ids.add(mid)

        devig_p = _g(row, "implied_prob_devig")
        if devig_p is None:
            devig_p = _g(row, "devig_prob")
        closing_p = _g(row, "closing_devig_prob")
        clv = _g(row, "clv_pct")
        if clv is None and devig_p is not None and closing_p is not None:
            clv = round((float(closing_p) - float(devig_p)) * 100.0, 2)
        if clv is not None:
            clv_values.append(float(clv))

        brier_terms.append((wp - won) ** 2)
        logloss_terms.append(-(won * math.log(wp) + (1 - won) * math.log(1.0 - wp)))
        prob_outcome_pairs.append((wp, won))

        bankroll += pnl_k
        peak_bankroll = max(peak_bankroll, bankroll)
        dd = ((peak_bankroll - bankroll) / max(1.0, peak_bankroll)) * 100.0
        max_dd_pct = max(max_dd_pct, dd)

        decided.append({
            "tier": tier,
            "won": won,
            "odds": odds_val,
            "stake_k": stake_k,
            "pnl_k": pnl_k,
            "win_prob": wp,
            "devig_prob": float(devig_p) if devig_p is not None else None,
            "stat_prob": float(_g(row, "stat_prob")) if _g(row, "stat_prob") is not None else None,
            "jev_prob": float(_g(row, "jev_prob")) if _g(row, "jev_prob") is not None else None,
            "llm_prob": float(_g(row, "llm_prob")) if _g(row, "llm_prob") is not None else None,
        })

    summary = _summarize_backtest(len(match_ids), brier_terms, logloss_terms, prob_outcome_pairs, decided, max_dd_pct)
    summary["mode"] = "replay"
    summary["avg_clv_pct"] = round(sum(clv_values) / len(clv_values), 2) if clv_values else None
    summary["clv_sample_count"] = len(clv_values)
    summary["suggested_calibration"] = _fit_calibration_and_weights(decided)
    return summary


run_backtest = run_walk_forward_backtest
