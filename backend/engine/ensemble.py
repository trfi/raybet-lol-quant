"""Bayesian log-odds shrinkage ensemble with cross-market Bo3/Bo5 Bregman IPF coherence."""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Sequence

from backend.engine.series_models import logit, sigmoid


@dataclass(frozen=True)
class EnsembleOutcome:
    win_prob: float
    llm_prob: float | None
    confidence: float
    weights_used: dict[str, float]


def reliability_label(reliability: float) -> str:
    if reliability >= 0.70:
        return "high"
    if reliability >= 0.40:
        return "medium"
    return "low"


def combine_market_probabilities(
    devig_probs: Sequence[float],
    stat_probs: Sequence[float | None],
    jev_probs: Sequence[float] | None,
    llm_deltas: Sequence[float] | None,
    data_reliability: float,
    is_modelable: bool = True,
    *,
    weights_override: dict[str, float] | None = None,
    temperature: float = 1.0,
    jev_confidence: float | None = None,
    apply_jev_confidence_weighting: bool = False,
) -> list[EnsembleOutcome]:
    n = len(devig_probs)
    if not is_modelable or any(sp is None for sp in stat_probs):
        return [
            EnsembleOutcome(
                win_prob=float(p_mkt),
                llm_prob=None,
                confidence=0.0,
                weights_used={"market": 1.0, "stat": 0.0, "jev": 0.0, "llm": 0.0},
            )
            for p_mkt in devig_probs
        ]

    rel = max(0.02, min(0.98, float(data_reliability)))
    if rel < 0.22:
        non_mkt_budget = (rel * rel) / 0.22
    else:
        non_mkt_budget = min(0.72, 0.72 * rel)

    w_mkt = 1.0 - non_mkt_budget
    has_jev = jev_probs is not None and len(jev_probs) == n
    has_llm = llm_deltas is not None and len(llm_deltas) == n

    raw_stat = 0.56
    raw_jev = 0.32 if has_jev else 0.0
    raw_llm = 0.12 if has_llm else 0.0
    denom = raw_stat + raw_jev + raw_llm
    w_stat = non_mkt_budget * (raw_stat / denom)
    w_jev = non_mkt_budget * (raw_jev / denom)
    w_llm = non_mkt_budget * (raw_llm / denom)

    if weights_override:
        o_mkt = max(0.0, float(weights_override.get("market", weights_override.get("w_mkt", 0.0))))
        o_stat = max(0.0, float(weights_override.get("stat", weights_override.get("w_stat", 0.0))))
        o_jev = max(0.0, float(weights_override.get("jev", weights_override.get("w_jev", 0.0)))) if has_jev else 0.0
        o_llm = max(0.0, float(weights_override.get("llm", weights_override.get("w_llm", 0.0)))) if has_llm else 0.0
        o_sum = o_mkt + o_stat + o_jev + o_llm
        if o_sum > 0.0:
            w_mkt, w_stat, w_jev, w_llm = o_mkt / o_sum, o_stat / o_sum, o_jev / o_sum, o_llm / o_sum

    if apply_jev_confidence_weighting and has_jev and jev_confidence is not None:
        w_jev_eff = w_jev * (0.35 + 0.65 * max(0.0, min(1.0, float(jev_confidence))))
        w_mkt, w_jev = w_mkt + (w_jev - w_jev_eff), w_jev_eff

    temp = max(0.25, min(4.0, float(temperature)))
    unnorm_probs: list[float] = []
    llm_implied: list[float | None] = []

    for i in range(n):
        lo_mkt = logit(devig_probs[i])
        lo_stat = logit(float(stat_probs[i]))  # type: ignore[arg-type]
        lo_jev = logit(jev_probs[i]) if has_jev and jev_probs is not None else lo_stat

        if has_llm and llm_deltas is not None:
            anchor_lo = 0.5 * (lo_mkt + lo_stat)
            lo_llm = anchor_lo + float(llm_deltas[i]) * rel
            llm_implied.append(sigmoid(lo_llm))
        else:
            lo_llm = lo_stat
            llm_implied.append(None)

        pooled_lo = (w_mkt * lo_mkt + w_stat * lo_stat + w_jev * lo_jev + w_llm * lo_llm) / temp
        unnorm_probs.append(sigmoid(pooled_lo))

    tot = sum(unnorm_probs) or 1.0
    norm_probs = [p / tot for p in unnorm_probs]
    drift = 1.0 - sum(norm_probs)
    if norm_probs and abs(drift) > 0:
        best_i = max(range(n), key=lambda k: norm_probs[k])
        norm_probs[best_i] += drift

    if has_llm and any(x is not None for x in llm_implied):
        s_llm = sum(x for x in llm_implied if x is not None) or 1.0
        llm_implied = [x / s_llm if x is not None else None for x in llm_implied]

    weights = {"market": round(w_mkt, 4), "stat": round(w_stat, 4), "jev": round(w_jev, 4), "llm": round(w_llm, 4)}
    outcomes: list[EnsembleOutcome] = []
    for i in range(n):
        sp = float(stat_probs[i])  # type: ignore[arg-type]
        jp = float(jev_probs[i]) if has_jev and jev_probs is not None else sp
        disagreement = abs(sp - jp) + 0.5 * abs(sp - devig_probs[i])
        agreement_factor = max(0.35, 1.0 - 1.4 * disagreement)
        conf = round(max(0.05, min(0.98, rel * (0.65 + 0.35 * agreement_factor))), 4)
        outcomes.append(EnsembleOutcome(win_prob=norm_probs[i], llm_prob=llm_implied[i], confidence=conf, weights_used=weights))
    return outcomes


def enforce_bo3_series_coherence(
    exact_scores: dict[str, float],
    target_win_a: float | None,
    target_over_2_5: float | None,
    iterations: int = 12,
) -> dict[str, float]:
    keys = ("2-0", "2-1", "1-2", "0-2")
    q = {k: max(1e-6, float(exact_scores.get(k, 0.25))) for k in keys}
    s0 = sum(q.values())
    q = {k: v / s0 for k, v in q.items()}

    win_a = min(0.995, max(0.005, target_win_a)) if target_win_a is not None else (q["2-0"] + q["2-1"])
    over = min(0.995, max(0.005, target_over_2_5)) if target_over_2_5 is not None else None

    for _ in range(iterations):
        cur_a = q["2-0"] + q["2-1"]
        cur_b = q["1-2"] + q["0-2"]
        if cur_a > 0:
            scale_a = win_a / cur_a
            q["2-0"] *= scale_a
            q["2-1"] *= scale_a
        if cur_b > 0:
            scale_b = (1.0 - win_a) / cur_b
            q["1-2"] *= scale_b
            q["0-2"] *= scale_b

        if over is not None:
            cur_3 = q["2-1"] + q["1-2"]
            cur_2 = q["2-0"] + q["0-2"]
            if cur_3 > 0:
                s3 = over / cur_3
                q["2-1"] *= s3
                q["1-2"] *= s3
            if cur_2 > 0:
                s2 = (1.0 - over) / cur_2
                q["2-0"] *= s2
                q["0-2"] *= s2

    # Final exact row normalization so 2-0 + 2-1 == win_a and sum == 1.0 to machine precision
    tot = sum(q.values()) or 1.0
    q = {k: v / tot for k, v in q.items()}
    drift = 1.0 - sum(q.values())
    q["2-0"] += drift
    return q


def enforce_bo5_series_coherence(
    exact_scores: dict[str, float],
    target_win_a: float | None,
) -> dict[str, float]:
    a_keys = ("3-0", "3-1", "3-2")
    b_keys = ("2-3", "1-3", "0-3")
    q = {k: max(1e-6, float(exact_scores.get(k, 1.0 / 6.0))) for k in (*a_keys, *b_keys)}
    s0 = sum(q.values())
    q = {k: v / s0 for k, v in q.items()}
    if target_win_a is not None:
        win_a = min(0.995, max(0.005, target_win_a))
        cur_a = sum(q[k] for k in a_keys)
        cur_b = sum(q[k] for k in b_keys)
        for k in a_keys:
            q[k] *= win_a / max(1e-9, cur_a)
        for k in b_keys:
            q[k] *= (1.0 - win_a) / max(1e-9, cur_b)
    tot = sum(q.values()) or 1.0
    return {k: v / tot for k, v in q.items()}
