"""Expected Value, Quarter-Kelly stake sizing in VND (K), vig/Bo1 guards, and script correlation groups."""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
import unicodedata

_SCORE_RE = re.compile(r"(\d)\s*[-:]\s*(\d)")
_SIDE_CLUSTER_MARKETS = frozenset({
    "match_winner", "map_winner", "map_handicap", "exact_map_score", "kill_handicap",
    "tower_handicap", "dragon_handicap", "first_inhibitor",
})
_TEMPO_SCRIPT_MARKETS = frozenset({
    "game_duration_ou", "total_dragons_ou", "dragon_soul", "elder_dragon_prop", "total_barons_ou",
})
_PROP_GROUP_PREFIX = {
    "total_kills_ou": "kills_total", "team_total_kills_ou": "team_kills", "pre_10m_kills_ou": "pre10m",
    "race_to_kills_winner": "race", "race_to_kills_handicap": "race", "race_to_kills_total_ou": "race",
    "race_max_player_kills_ou": "race", "max_player_kills_ou": "max_kills", "max_player_deaths_ou": "max_deaths",
    "support_total_kills_ou": "support_kills", "surviving_champions_ou": "surviving", "first_blood": "first_blood",
    "first_tower": "first_tower", "first_dragon": "first_dragon", "first_herald": "first_herald", "first_baron": "first_baron",
    "total_towers_ou": "towers_total", "total_inhibitors_ou": "inhibitors_total", "total_maps_ou": "total_maps",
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


def _is_bo1_heavy_chalk(bo_format: int, market_type: str, decimal_odds: float) -> bool:
    return bo_format == 1 and market_type in {"match_winner", "map_winner"} and float(decimal_odds) < 1.38


def evaluate_bet_sizing(
    *,
    win_prob: float, implied_prob_devig: float, decimal_odds: float, confidence: float, data_reliability: float,
    bankroll_k: float = 206.0, kelly_fraction: float = 0.25, max_stake_k: float = 50.0, max_bankroll_pct: float = 0.12,
    min_stake_k: float = 10.0, market_max_stake_k: float = 3333.0, is_modelable: bool = True, is_suspended: bool = False,
    overround_pct: float = 0.0, bo_format: int = 3, market_type: str = "",
) -> KellyDecision:
    p = min(0.995, max(0.005, float(win_prob)))
    q, b = 1.0 - p, max(1e-6, float(decimal_odds) - 1.0)
    ev = p * float(decimal_odds) - 1.0
    ev_pct, edge = round(ev * 100.0, 2), p - float(implied_prob_devig)
    edge_pct = round(edge * 100.0, 2)

    if not is_modelable or is_suspended or ev <= 0.0 or b <= 0.0:
        return KellyDecision(ev, ev_pct, edge, edge_pct, 0.0, 0.0, "SKIP", 0.0)

    full_kelly = max(0.0, (b * p - q) / b)
    rel_scale = min(1.0, max(0.0, float(data_reliability) / 0.75))
    tier = classify_signal_tier(
        win_prob=p, ev_pct=ev_pct, edge_pct=edge_pct, confidence=confidence, data_reliability=data_reliability,
        is_modelable=is_modelable, overround_pct=overround_pct, bo_format=bo_format,
        market_type=market_type, decimal_odds=decimal_odds,
    )
    if tier == "SKIP":
        return KellyDecision(ev, ev_pct, edge, edge_pct, round(full_kelly, 6), 0.0, "SKIP", 0.0)

    chalk_mult = 0.55 if _is_bo1_heavy_chalk(bo_format, market_type, decimal_odds) else 1.0
    scaled_fraction = full_kelly * float(kelly_fraction) * (0.5 + 0.5 * rel_scale) * chalk_mult
    raw_stake_k = max(0.0, float(bankroll_k) * min(scaled_fraction, float(max_bankroll_pct)))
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

    score = round(max(0.0, p - 0.50) * 120.0 + min(35.0, ev_pct * 1.6) + float(confidence) * 25.0, 3)
    return KellyDecision(ev, ev_pct, edge, edge_pct, round(full_kelly, 6), stake_k, tier, score)


def classify_signal_tier(
    *,
    win_prob: float, ev_pct: float, edge_pct: float, confidence: float, data_reliability: float,
    is_modelable: bool = True, overround_pct: float = 0.0, bo_format: int = 3,
    market_type: str = "", decimal_odds: float = 2.0,
) -> str:
    if not is_modelable:
        return "SKIP"
    vig_excess = max(0.0, float(overround_pct) - 7.5)
    min_edge_pct = 1.0 + 0.35 * vig_excess
    min_ev_pct = 1.5 + 0.40 * vig_excess
    if data_reliability < 0.25 or win_prob < 0.55 or ev_pct < min_ev_pct or edge_pct < min_edge_pct:
        return "SKIP"
    bo1_chalk = _is_bo1_heavy_chalk(bo_format, market_type, decimal_odds)
    if win_prob >= 0.65 and ev_pct >= max(5.0, min_ev_pct) and data_reliability >= 0.60 and confidence >= 0.55:
        return "A" if bo1_chalk else "S"
    if win_prob >= 0.60 and ev_pct >= max(2.5, min_ev_pct) and data_reliability >= 0.42 and confidence >= 0.42:
        return "A"
    if win_prob >= 0.55 and ev_pct >= min_ev_pct and data_reliability >= 0.28:
        return "B"
    return "SKIP"


def _fold_text(text: str) -> str:
    norm = unicodedata.normalize("NFD", (text or "").lower().strip()).replace("đ", "d")
    return "".join(ch for ch in norm if unicodedata.category(ch) != "Mn")


def classify_correlation_group(
    market_type: str, round_label: str, selection_name_vi: str, team_a: str = "", team_b: str = "",
) -> str:
    mt = (market_type or "").strip().lower()
    rl = (round_label or "Toàn trận").strip() or "Toàn trận"
    sel = (selection_name_vi or "").strip()
    f_sel = _fold_text(sel)

    if mt in _TEMPO_SCRIPT_MARKETS:
        if sel.startswith("<") or f_sel in {"no", "khong", "false"} or f_sel.startswith("khong ") or any(k in f_sel for k in ("under", "xiu", "nho")):
            return f"tempo_short:{rl}"
        return f"tempo_long:{rl}"

    if mt in _SIDE_CLUSTER_MARKETS:
        fa, fb = _fold_text(team_a), _fold_text(team_b)
        if mt == "exact_map_score" and (sm := _SCORE_RE.search(sel)):
            s1, s2 = int(sm.group(1)), int(sm.group(2))
            pos_a, pos_b = (f_sel.find(fa) if fa else -1), (f_sel.find(fb) if fb else -1)
            if pos_b != -1 and (pos_a == -1 or pos_b < pos_a):
                s1, s2 = s2, s1
            if s1 != s2:
                return "side:A" if s1 > s2 else "side:B"
        if fa and fa in f_sel and (not fb or fb not in f_sel or f_sel.find(fa) <= f_sel.find(fb)):
            return "side:A"
        if fb and fb in f_sel:
            return "side:B"
        stripped = re.sub(r"[+-]?\d+(?:\.\d+)?", "", f_sel).strip()
        return f"side:{stripped or 'unknown'}"

    return f"{_PROP_GROUP_PREFIX.get(mt, mt or 'other')}:{rl}"


def apply_correlation_haircut(
    base_stake_k: float, prior_same_group_count: int, *, enabled: bool = True, factor: float = 0.7, min_stake_k: float = 34.0,
) -> float:
    base_val = max(0.0, float(base_stake_k))
    if base_val <= 0.0:
        return 0.0
    if not enabled or prior_same_group_count <= 0:
        return float(math.floor(base_val))
    scaled = float(math.floor(base_val * (min(1.0, max(0.1, float(factor))) ** int(prior_same_group_count))))
    return max(scaled, float(math.ceil(max(1.0, float(min_stake_k)))))


def apply_portfolio_kelly_scaling(
    stakes: list[float], bankroll_k: float, max_concurrent_exposure_pct: float = 0.45,
) -> list[float]:
    clean = [max(0.0, float(s)) for s in stakes]
    if not clean or bankroll_k <= 0.0:
        return [float(math.floor(s)) for s in clean]
    total = sum(clean)
    cap = max(0.0, float(bankroll_k) * max(0.0, float(max_concurrent_exposure_pct)))
    if total <= cap or total <= 0.0:
        return [float(math.floor(s)) for s in clean]
    return [float(math.floor(s * (cap / total))) for s in clean]
