"""Expected Value, Quarter-Kelly stake sizing in VND (K), and High-Winrate Tier classification."""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
import unicodedata

_SCORE_RE = re.compile(r"(\d)\s*[-:]\s*(\d)")
_SIDE_CLUSTER_MARKETS = frozenset({"match_winner", "map_winner", "map_handicap", "exact_map_score", "kill_handicap"})
_PROP_GROUP_PREFIX = {
    "total_kills_ou": "kills_total",
    "team_total_kills_ou": "team_kills",
    "pre_10m_kills_ou": "pre10m",
    "race_to_kills_winner": "race",
    "race_to_kills_handicap": "race",
    "race_to_kills_total_ou": "race",
    "race_max_player_kills_ou": "race",
    "max_player_kills_ou": "max_kills",
    "max_player_deaths_ou": "max_deaths",
    "support_total_kills_ou": "support_kills",
    "game_duration_ou": "duration",
    "surviving_champions_ou": "surviving",
    "first_blood": "first_blood",
    "total_maps_ou": "total_maps",
}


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
    min_int_k = float(math.ceil(max(0.0, float(min_stake_k))))

    if 0.0 < stake_k < min_int_k:
        if tier in {"S", "A"} and min_int_k <= hard_cap_k:
            stake_k = min_int_k
        else:
            return KellyDecision(ev, ev_pct, edge, edge_pct, round(full_kelly, 6), 0.0, "SKIP", 0.0)

    stake_k = float(math.floor(stake_k))
    if stake_k <= 0.0:
        return KellyDecision(ev, ev_pct, edge, edge_pct, round(full_kelly, 6), 0.0, "SKIP", 0.0)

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


def _fold_text(text: str) -> str:
    norm = unicodedata.normalize("NFD", (text or "").lower().strip()).replace("đ", "d")
    return "".join(ch for ch in norm if unicodedata.category(ch) != "Mn")


def classify_correlation_group(
    market_type: str,
    round_label: str,
    selection_name_vi: str,
    team_a: str = "",
    team_b: str = "",
) -> str:
    mt = (market_type or "").strip().lower()
    rl = (round_label or "Toàn trận").strip() or "Toàn trận"

    if mt in _SIDE_CLUSTER_MARKETS:
        sel = (selection_name_vi or "").strip()
        f_sel = _fold_text(sel)
        fa, fb = _fold_text(team_a), _fold_text(team_b)

        if mt == "exact_map_score":
            sm = _SCORE_RE.search(sel)
            if sm:
                s1, s2 = int(sm.group(1)), int(sm.group(2))
                pos_a = f_sel.find(fa) if fa else -1
                pos_b = f_sel.find(fb) if fb else -1
                if pos_b != -1 and (pos_a == -1 or pos_b < pos_a):
                    s1, s2 = s2, s1
                if s1 > s2:
                    return "side:A"
                if s2 > s1:
                    return "side:B"

        if fa and fa in f_sel and (not fb or fb not in f_sel or f_sel.find(fa) <= f_sel.find(fb)):
            return "side:A"
        if fb and fb in f_sel:
            return "side:B"

        stripped = re.sub(r"[+-]?\d+(?:\.\d+)?", "", f_sel).strip()
        return f"side:{stripped or 'unknown'}"

    prefix = _PROP_GROUP_PREFIX.get(mt, mt or "other")
    return f"{prefix}:{rl}"


def apply_correlation_haircut(
    base_stake_k: float,
    prior_same_group_count: int,
    *,
    enabled: bool = True,
    factor: float = 0.7,
    min_stake_k: float = 34.0,
) -> float:
    base_val = max(0.0, float(base_stake_k))
    if base_val <= 0.0:
        return 0.0
    if not enabled or prior_same_group_count <= 0:
        return float(math.floor(base_val))
    f = min(1.0, max(0.1, float(factor)))
    scaled = float(math.floor(base_val * (f ** int(prior_same_group_count))))
    floor_min = float(math.ceil(max(1.0, float(min_stake_k))))
    return max(scaled, floor_min)


def apply_portfolio_kelly_scaling(
    stakes: list[float],
    bankroll_k: float,
    max_concurrent_exposure_pct: float = 0.45,
) -> list[float]:
    clean = [max(0.0, float(s)) for s in stakes]
    if not clean or bankroll_k <= 0.0:
        return [float(math.floor(s)) for s in clean]
    total = sum(clean)
    cap = max(0.0, float(bankroll_k) * max(0.0, float(max_concurrent_exposure_pct)))
    if total <= cap or total <= 0.0:
        return [float(math.floor(s)) for s in clean]
    ratio = cap / total
    return [float(math.floor(s * ratio)) for s in clean]
