"""Real-odds settled bet replay backtester, Brier/log-loss summary, and calibration weight optimizer."""
from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np
from scipy.optimize import minimize, minimize_scalar

from backend.engine.series_models import logit


def _g(obj: Any, key: str) -> Any:
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def _clip_prob(p: float) -> float:
    return min(0.995, max(0.005, float(p)))


def summarize_backtest(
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


def _fit_calibration_and_weights(rows: list[dict[str, Any]]) -> dict[str, Any]:
    default_weights = {"w_mkt": 0.40, "w_stat": 0.34, "w_jev": 0.19, "w_llm": 0.07}
    n = len(rows)
    if n < 15:
        return {
            "ready": False, "sample_size": n, "temperature": 1.0, "calibrated_log_loss": None,
            "weights": default_weights, "note": f"Cần tối thiểu 15 lệnh đã tất toán để hiệu chỉnh (hiện có {n}).",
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
        lo_j = np.array([logit(_clip_prob(r["jev_prob"] if r.get("jev_prob") is not None else r["stat_prob"])) for r in comp_rows], dtype=np.float64)
        lo_l = np.array([logit(_clip_prob(r["llm_prob"] if r.get("llm_prob") is not None else r["stat_prob"])) for r in comp_rows], dtype=np.float64)
        prior_vec = np.array([0.40, 0.34, 0.19, 0.07], dtype=np.float64)

        def _weight_loss(z: np.ndarray) -> float:
            ez = np.exp(z - np.max(z))
            w = ez / np.sum(ez)
            pooled = (w[0] * lo_m + w[1] * lo_s + w[2] * lo_j + w[3] * lo_l) / opt_temp
            probs = np.clip(1.0 / (1.0 + np.exp(-np.clip(pooled, -30.0, 30.0))), 1e-6, 1.0 - 1e-6)
            ll = float(-np.mean(y_c * np.log(probs) + (1.0 - y_c) * np.log(1.0 - probs)))
            return ll + 0.002 * float(np.sum((w - prior_vec) ** 2))

        opt_w = minimize(_weight_loss, np.log(prior_vec), method="Nelder-Mead", options={"maxiter": 400})
        if opt_w.success:
            ez = np.exp(opt_w.x - np.max(opt_w.x))
            w_round = [round(float(v), 4) for v in (ez / np.sum(ez))]
            w_round[0] = round(w_round[0] + (1.0 - sum(w_round)), 4)
            weights_out = {"w_mkt": w_round[0], "w_stat": w_round[1], "w_jev": w_round[2], "w_llm": w_round[3]}
            cal_ll = round(float(_weight_loss(opt_w.x)), 4)

    return {
        "ready": True, "sample_size": n, "temperature": opt_temp, "calibrated_log_loss": cal_ll,
        "weights": weights_out, "note": f"Hiệu chỉnh thành công trên {n} lệnh đã tất toán (T={opt_temp:.2f}).",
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
    bankroll = peak_bankroll = float(initial_bankroll_k)
    max_dd_pct = 0.0

    for idx, row in enumerate(settled_bets or []):
        status = str(_g(row, "status") or "").strip().lower()
        raw_won = _g(row, "won")
        if raw_won is None:
            if status not in {"won", "lost"}:
                continue
            won = 1 if status == "won" else 0
        else:
            if status in {"pending", "void", "cancelled", "canceled", "error"}:
                continue
            won = 1 if bool(raw_won) else 0

        odds_raw = _g(row, "decimal_odds") if _g(row, "decimal_odds") is not None else _g(row, "odds")
        odds_val = max(1.01, float(odds_raw or 1.85))
        wp_raw = _g(row, "win_prob") if _g(row, "win_prob") is not None else _g(row, "predicted_win_prob")
        wp = _clip_prob(float(wp_raw if wp_raw is not None else (1.0 / odds_val)))
        stake_k = max(0.0, float(_g(row, "stake_k") or 10.0))
        profit_raw = _g(row, "profit_k")
        pnl_k = float(profit_raw) if profit_raw is not None else (stake_k * (odds_val - 1.0) if won else -stake_k)
        tier = str(_g(row, "tier") or "B").upper()
        match_ids.add(str(_g(row, "match_id") or f"bet_{idx}"))

        devig_p = _g(row, "implied_prob_devig") if _g(row, "implied_prob_devig") is not None else _g(row, "devig_prob")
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
        max_dd_pct = max(max_dd_pct, ((peak_bankroll - bankroll) / max(1.0, peak_bankroll)) * 100.0)

        decided.append({
            "tier": tier, "won": won, "odds": odds_val, "stake_k": stake_k, "pnl_k": pnl_k, "win_prob": wp,
            "devig_prob": float(devig_p) if devig_p is not None else None,
            "stat_prob": float(_g(row, "stat_prob")) if _g(row, "stat_prob") is not None else None,
            "jev_prob": float(_g(row, "jev_prob")) if _g(row, "jev_prob") is not None else None,
            "llm_prob": float(_g(row, "llm_prob")) if _g(row, "llm_prob") is not None else None,
        })

    summary = summarize_backtest(len(match_ids), brier_terms, logloss_terms, prob_outcome_pairs, decided, max_dd_pct)
    summary["mode"] = "replay"
    summary["avg_clv_pct"] = round(sum(clv_values) / len(clv_values), 2) if clv_values else None
    summary["clv_sample_count"] = len(clv_values)
    summary["suggested_calibration"] = _fit_calibration_and_weights(decided)
    return summary
