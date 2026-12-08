"""Bookmaker margin removal (Shin, Power, Multiplicative de-vigging) for 2-way and multi-way markets."""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Sequence

from scipy.optimize import brentq


@dataclass(frozen=True)
class DevigResult:
    raw_implied: list[float]
    true_probs: list[float]
    overround: float
    overround_pct: float
    method_used: str
    shin_z: float = 0.0


def raw_implied_probs(decimal_odds: Sequence[float]) -> list[float]:
    if not decimal_odds:
        raise ValueError("decimal_odds must not be empty")
    probs: list[float] = []
    for o in decimal_odds:
        if not math.isfinite(o) or o <= 1.0:
            raise ValueError(f"Invalid decimal odds {o}; expected finite value > 1.0")
        probs.append(1.0 / float(o))
    return probs


def devig_multiplicative(decimal_odds: Sequence[float]) -> DevigResult:
    raw = raw_implied_probs(decimal_odds)
    total = sum(raw)
    if total <= 0.0:
        raise ValueError("Sum of implied probabilities must be positive")
    true_p = [p / total for p in raw]
    overround = total - 1.0
    return DevigResult(
        raw_implied=raw,
        true_probs=_normalize_exact(true_p),
        overround=overround,
        overround_pct=round(overround * 100.0, 4),
        method_used="multiplicative",
        shin_z=0.0,
    )


def devig_power(decimal_odds: Sequence[float]) -> DevigResult:
    raw = raw_implied_probs(decimal_odds)
    total = sum(raw)
    overround = total - 1.0
    if len(raw) == 1 or abs(overround) < 1e-9:
        return devig_multiplicative(decimal_odds)
    if overround < 0.0:
        return devig_multiplicative(decimal_odds)

    def objective(k: float) -> float:
        return sum(p ** k for p in raw) - 1.0

    try:
        k_star = brentq(objective, 1.0, 25.0, xtol=1e-11, rtol=1e-11, maxiter=120)
        true_p = [p ** k_star for p in raw]
        return DevigResult(
            raw_implied=raw,
            true_probs=_normalize_exact(true_p),
            overround=overround,
            overround_pct=round(overround * 100.0, 4),
            method_used="power",
            shin_z=0.0,
        )
    except ValueError:
        return devig_multiplicative(decimal_odds)


def devig_shin(decimal_odds: Sequence[float]) -> DevigResult:
    raw = raw_implied_probs(decimal_odds)
    n = len(raw)
    total = sum(raw)
    overround = total - 1.0
    if n < 2 or overround <= 1e-9:
        return devig_multiplicative(decimal_odds)

    if n == 2:
        # Exact closed-form Shin solution for 2-way markets can still exhibit z >= 1 on extreme vig;
        # solving on z in [0, 0.99) handles both 2-way and multi-way uniformly.
        pass

    def shin_probs(z: float) -> list[float]:
        denom = 2.0 * (1.0 - z)
        return [
            (math.sqrt(z * z + 4.0 * (1.0 - z) * (pi * pi) / total) - z) / denom
            for pi in raw
        ]

    def objective(z: float) -> float:
        return sum(shin_probs(z)) - 1.0

    try:
        f_low = objective(0.0)
        f_high = objective(0.995)
        if f_low * f_high > 0.0:
            return devig_power(decimal_odds)
        z_star = brentq(objective, 0.0, 0.995, xtol=1e-11, rtol=1e-11, maxiter=120)
        probs = _normalize_exact(shin_probs(z_star))
        return DevigResult(
            raw_implied=raw,
            true_probs=probs,
            overround=overround,
            overround_pct=round(overround * 100.0, 4),
            method_used="shin",
            shin_z=round(float(z_star), 6),
        )
    except (ValueError, ZeroDivisionError):
        return devig_power(decimal_odds)


def devig_market(decimal_odds: Sequence[float], method: str = "shin") -> DevigResult:
    key = method.strip().lower()
    if key == "shin":
        return devig_shin(decimal_odds)
    if key == "power":
        return devig_power(decimal_odds)
    if key in {"multiplicative", "proportional", "basic"}:
        return devig_multiplicative(decimal_odds)
    raise ValueError(f"Unsupported devig method: {method}")


def _normalize_exact(probs: Sequence[float]) -> list[float]:
    clipped = [max(1e-9, float(p)) for p in probs]
    s = sum(clipped)
    out = [p / s for p in clipped]
    drift = 1.0 - sum(out)
    if out and abs(drift) > 0.0:
        max_idx = max(range(len(out)), key=lambda i: out[i])
        out[max_idx] += drift
    return out
