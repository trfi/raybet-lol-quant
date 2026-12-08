"""Expected Value, Quarter-Kelly stake sizing in VND (K), and High-Winrate Tier classification."""
from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class KellyDecision:
    ev: float
    ev_pct: float
    edge: float
    edge_pct: float
    full_kelly_fraction: float
    recommended_stake_k: float
    tier: str
    composite_score: float


def evaluate_bet_sizing(
    *,
    win_prob: float,
    implied_prob_devig: float,
    decimal_odds: float,
    confidence: float,
    data_reliability: float,
    bankroll_k: float = 206.0,
    kelly_fraction: float = 0.25,
    max_stake_k: float = 50.0,
    max_bankroll_pct: float = 0.12,
    min_stake_k: float = 10.0,
    market_max_stake_k: float = 3333.0,
    is_modelable: bool = True,
    is_suspended: bool = False,
) -> KellyDecision:
    p = min(0.995, max(0.005, float(win_prob)))
    q = 1.0 - p
    b = max(1e-6, float(decimal_odds) - 1.0)

    ev = p * float(decimal_odds) - 1.0
    ev_pct = round(ev * 100.0, 2)
    edge = p - float(implied_prob_devig)
    edge_pct = round(edge * 100.0, 2)

    if not is_modelable or is_suspended or ev <= 0.0 or b <= 0.0:
        return KellyDecision(ev, ev_pct, edge, edge_pct, 0.0, 0.0, "SKIP", 0.0)

    full_kelly = max(0.0, (b * p - q) / b)
    rel_scale = min(1.0, max(0.0, float(data_reliability) / 0.75))
    tier = classify_signal_tier(
        win_prob=p,
        ev_pct=ev_pct,
        edge_pct=edge_pct,
        confidence=confidence,
        data_reliability=data_reliability,
        is_modelable=is_modelable,
    )
    if tier == "SKIP":
        return KellyDecision(ev, ev_pct, edge, edge_pct, round(full_kelly, 6), 0.0, "SKIP", 0.0)

    scaled_fraction = full_kelly * float(kelly_fraction) * (0.5 + 0.5 * rel_scale)
    capped_fraction = min(scaled_fraction, float(max_bankroll_pct))
    raw_stake_k = max(0.0, float(bankroll_k) * capped_fraction)

    hard_cap_k = min(float(max_stake_k), float(market_max_stake_k), float(bankroll_k) * float(max_bankroll_pct))
    stake_k = min(raw_stake_k, hard_cap_k)

    # Round to clean 1K VND increments; if positive Kelly falls slightly below Raybet min_stake_k
    # on small bankrolls (e.g. 206K), clamp to min_stake_k only if min_stake_k <= hard_cap_k and tier in {S, A}
    if 0.0 < stake_k < min_stake_k:
        if tier in {"S", "A"} and min_stake_k <= hard_cap_k:
            stake_k = float(min_stake_k)
        else:
            return KellyDecision(ev, ev_pct, edge, edge_pct, round(full_kelly, 6), 0.0, "SKIP", 0.0)

    stake_k = round(math.floor(stake_k * 2.0) / 2.0, 1)

    # Composite ranking score prioritizing high win-rate AND positive risk-adjusted EV
    winrate_bonus = max(0.0, p - 0.50) * 120.0
    ev_component = min(35.0, ev_pct * 1.6)
    conf_component = float(confidence) * 25.0
    score = round(winrate_bonus + ev_component + conf_component, 3)

    return KellyDecision(
        ev=ev,
        ev_pct=ev_pct,
        edge=edge,
        edge_pct=edge_pct,
        full_kelly_fraction=round(full_kelly, 6),
        recommended_stake_k=stake_k,
        tier=tier,
        composite_score=score,
    )


def classify_signal_tier(
    *,
    win_prob: float,
    ev_pct: float,
    edge_pct: float,
    confidence: float,
    data_reliability: float,
    is_modelable: bool = True,
) -> str:
    if not is_modelable:
        return "SKIP"
    if data_reliability < 0.25 or win_prob < 0.55 or ev_pct < 1.5 or edge_pct < 1.0:
        return "SKIP"
    if win_prob >= 0.65 and ev_pct >= 5.0 and data_reliability >= 0.60 and confidence >= 0.55:
        return "S"
    if win_prob >= 0.60 and ev_pct >= 2.5 and data_reliability >= 0.42 and confidence >= 0.42:
        return "A"
    if win_prob >= 0.55 and ev_pct >= 1.5 and data_reliability >= 0.28:
        return "B"
    return "SKIP"
