"""Gemini Decision 2 question builders, token-budgeted market selection, and probability calibration."""
from __future__ import annotations

import json
import math
from typing import Any

from backend.engine.schemas import EngineMatchInput
from backend.engine.series_models import logit, sigmoid

PROB_MIN = 0.001
PROB_MAX = 0.999
DEFAULT_MAX_CHOICE_OPTIONS = 12
MAX_LARGE_CHOICE_OPTIONS = 255


def _market_is_eligible(m: dict[str, Any], *, allow_large_choice: bool) -> bool:
    n = len(m.get("labels") or [])
    if n == 2:
        return True
    if n < 2 or str(m.get("market_type") or "").strip().lower().startswith("outright"):
        return False
    return n <= (MAX_LARGE_CHOICE_OPTIONS if allow_large_choice else DEFAULT_MAX_CHOICE_OPTIONS)


def _estimate_market_tokens(m: dict[str, Any]) -> int:
    labels = m.get("labels") or []
    base = 115 + len(str(m.get("market_name") or "")) // 2
    per_opt = sum(max(14, len(str(lbl)) // 2 + 12) for lbl in labels)
    return base + per_opt


def select_markets_within_budget(
    candidate_markets: list[dict[str, Any]],
    *,
    base_state_tokens: int = 1200,
    max_markets: int = 60,
    max_input_tokens: int = 12_000,
    allow_large_choice: bool = False,
) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    budget = max(2_000, int(max_input_tokens))
    used = max(200, int(base_state_tokens)) + 260
    limit = max(1, min(200, int(max_markets)))
    for m in candidate_markets:
        if len(selected) >= limit:
            break
        if not _market_is_eligible(m, allow_large_choice=allow_large_choice):
            continue
        cost = _estimate_market_tokens(m)
        if (used + cost) > budget:
            continue
        selected.append(m)
        used += cost
    return selected


def _build_jev_questions(
    match: EngineMatchInput,
    markets: list[dict[str, Any]],
    *,
    allow_large_choice: bool = False,
) -> dict[str, Any]:
    questions: dict[str, Any] = {
        "data_edge_reliability": {
            "type": "score",
            "instructions": (
                "Evaluate how reliable statistical probability deviations from de-vigged market odds "
                "are for this match based on sample size, patch maturity, and recent game consistency."
            ),
            "criteria": [
                "Showmatch or near-zero sample; anchor tightly to de-vigged market probabilities",
                "Low sample (<8 pro games) or day-1 new patch; apply strong shrinkage toward market",
                "Moderate sample (8-20 pro games); blend quantitative model and market",
                "High sample (>20 pro games in mature tournament patch); trust quantitative signals",
            ],
        }
    }
    if not match.is_outright:
        questions["risk_match_volatility"] = {
            "type": "noul",
            "instructions": (
                f"For {match.team_a} vs {match.team_b} in {match.tournament or 'this tournament'}, "
                "do the match context, tournament stage, or recent_games patterns indicate abnormally high "
                "qualitative volatility (such as a dead-rubber / low-motivation match, chaotic showmatch drafts, "
                "or extreme unmodeled inconsistency) beyond standard team ratings?"
            ),
        }

    choice_cap = MAX_LARGE_CHOICE_OPTIONS if allow_large_choice else DEFAULT_MAX_CHOICE_OPTIONS
    for m in markets:
        labels = m.get("labels") or []
        q_key = f"m_{m['market_id']}"
        if len(labels) == 2:
            questions[q_key] = {
                "type": "noul",
                "instructions": (
                    f"In {match.team_a} vs {match.team_b} ({m['round_label']} - {m['market_name']}), "
                    f"will '{labels[0]}' beat '{labels[1]}'? Anchor conservatively between devig_p and stat_p "
                    "for this market in input without double-counting team stats already priced into stat_p."
                ),
            }
        elif 2 < len(labels) <= choice_cap:
            mtype = str(m.get("market_type") or "").strip().lower()
            if mtype.startswith("outright"):
                continue
            questions[q_key] = {
                "type": "choice",
                "instructions": (
                    f"Which outcome wins {m['round_label']} {m['market_name']} in {match.team_a} vs {match.team_b}? "
                    "Match option indices o0..oN to the options array in input and anchor conservatively between devig_p and stat_p."
                ),
                "criteria": {f"o{idx}": f"Option {idx}: {lbl}" for idx, lbl in enumerate(labels)},
            }
    return questions


def calibrate_jev_market_probs(
    raw_probs: list[float],
    devig_probs: list[float] | None,
    stat_probs: list[float] | None,
    *,
    eff_reliability: float = 1.0,
    max_overshoot_log_odds: float = 0.12,
) -> list[float]:
    n = len(raw_probs)
    if n < 2 or not devig_probs or not stat_probs or len(devig_probs) != n or len(stat_probs) != n:
        tot = sum(raw_probs) or 1.0
        return [p / tot for p in raw_probs]
    margin = max(0.02, max_overshoot_log_odds * max(0.25, min(1.0, float(eff_reliability))))

    def _damp(p_raw: float, p_mkt: float, p_stat: float) -> float:
        lo_raw = logit(min(PROB_MAX, max(PROB_MIN, float(p_raw))))
        lo_mkt = logit(min(PROB_MAX, max(PROB_MIN, float(p_mkt))))
        lo_stat = logit(min(PROB_MAX, max(PROB_MIN, float(p_stat))))
        lo_low, lo_high = min(lo_mkt, lo_stat), max(lo_mkt, lo_stat)
        if lo_raw > lo_high:
            return lo_high + margin * math.tanh((lo_raw - lo_high) / (2.0 * margin))
        if lo_raw < lo_low:
            return lo_low - margin * math.tanh((lo_low - lo_raw) / (2.0 * margin))
        return lo_raw

    if n == 2:
        p0 = min(PROB_MAX, max(PROB_MIN, sigmoid(_damp(raw_probs[0], devig_probs[0], stat_probs[0]))))
        return [p0, 1.0 - p0]
    cal = [sigmoid(_damp(pr, pm, ps)) for pr, pm, ps in zip(raw_probs, devig_probs, stat_probs)]
    tot = sum(cal) or 1.0
    return [v / tot for v in cal]


def estimate_base_state_tokens(state: dict[str, Any]) -> int:
    return max(200, int(len(json.dumps({k: v for k, v in state.items() if k != "markets"}, ensure_ascii=False, separators=(",", ":"))) / 3.5))


def parse_decision_answers(
    answers: dict[str, Any], selected: list[dict[str, Any]], default_rel: float,
) -> tuple[float | None, float | None, tuple[float, float] | None, dict[str, list[float]], dict[str, float]]:
    rel_ans = answers.get("data_edge_reliability") or {}
    rel_score = float(rel_ans["score"]) / 3.0 if "score" in rel_ans else None
    rel_conf = float(rel_ans["confidence"]) if rel_ans.get("confidence") is not None else None
    vol_risk: tuple[float, float] | None = None
    vol_ans = answers.get("risk_match_volatility")
    if isinstance(vol_ans, dict) and "noul" in vol_ans:
        vp = min(PROB_MAX, max(PROB_MIN, float(vol_ans["noul"])))
        vc = float(vol_ans["confidence"]) if vol_ans.get("confidence") is not None else max(vp, 1.0 - vp)
        vol_risk = (vp, vc)

    market_probs: dict[str, list[float]] = {}
    market_confs: dict[str, float] = {}
    for item in selected:
        mid, labels = item["market_id"], item["labels"]
        ans = answers.get(f"m_{mid}")
        if not isinstance(ans, dict):
            continue
        conf = float(ans["confidence"]) if ans.get("confidence") is not None else None
        raw_vec: list[float] | None = None
        if ans.get("type") == "noul" and "noul" in ans and len(labels) == 2:
            p0 = min(PROB_MAX, max(PROB_MIN, float(ans["noul"])))
            raw_vec = [p0, 1.0 - p0]
        elif ans.get("type") == "choice" and isinstance(ans.get("probabilities"), dict):
            pmap = ans["probabilities"]
            keys = [f"o{i}" for i in range(len(labels))]
            if set(keys).issubset(set(pmap.keys())):
                floor = min(1e-4, 1e-3 / max(2, len(labels)))
                raw_vec = [max(floor, float(pmap[k])) for k in keys]
        if raw_vec is None:
            continue
        eff_rel = float(item.get("eff_reliability", default_rel))
        market_probs[mid] = calibrate_jev_market_probs(raw_vec, item.get("devig_probs"), item.get("stat_probs"), eff_reliability=eff_rel)
        if conf is not None:
            market_confs[mid] = round(conf, 4)
    return rel_score, rel_conf, vol_risk, market_probs, market_confs


__all__ = [
    "DEFAULT_MAX_CHOICE_OPTIONS", "MAX_LARGE_CHOICE_OPTIONS", "PROB_MAX", "PROB_MIN",
    "_build_jev_questions", "calibrate_jev_market_probs", "estimate_base_state_tokens",
    "parse_decision_answers", "select_markets_within_budget",
]
