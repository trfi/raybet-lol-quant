"""Rolling out-of-sample team state for walk-forward calibration backtests."""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any

from backend.engine.backtest_replay import _g
from backend.engine.schemas import TeamQuantitativeStats


def _avg_tail(vals: list[float], n: int, default: float) -> float:
    tail = vals[-n:]
    return sum(tail) / len(tail) if tail else default


def _opt_avg_tail(vals: list[float], n: int) -> float | None:
    tail = vals[-n:]
    return (sum(tail) / len(tail)) if tail else None


def _opt_float(val: Any) -> float | None:
    try:
        return None if val is None else float(val)
    except (TypeError, ValueError):
        return None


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
    kills_for: list[float] = field(default_factory=list)
    kills_against: list[float] = field(default_factory=list)
    pre10_totals: list[float] = field(default_factory=list)
    first_blood: list[float] = field(default_factory=list)
    first_tower: list[float] = field(default_factory=list)
    first_dragon: list[float] = field(default_factory=list)
    first_baron: list[float] = field(default_factory=list)
    first_herald: list[float] = field(default_factory=list)
    dragons: list[float] = field(default_factory=list)
    dragons_against: list[float] = field(default_factory=list)
    elemental_drakes: list[float] = field(default_factory=list)
    elders: list[float] = field(default_factory=list)
    barons: list[float] = field(default_factory=list)
    barons_against: list[float] = field(default_factory=list)
    towers: list[float] = field(default_factory=list)
    towers_against: list[float] = field(default_factory=list)
    inhibitors: list[float] = field(default_factory=list)
    inhibitors_against: list[float] = field(default_factory=list)
    turret_plates: list[float] = field(default_factory=list)
    void_grubs: list[float] = field(default_factory=list)
    duration_min: list[float] = field(default_factory=list)
    gd15: list[float] = field(default_factory=list)
    k10: list[float] = field(default_factory=list)
    d10: list[float] = field(default_factory=list)
    k15: list[float] = field(default_factory=list)
    d15: list[float] = field(default_factory=list)
    ahead_15: list[float] = field(default_factory=list)
    behind_15: list[float] = field(default_factory=list)

    def to_stats(self, tier: int = 2) -> TeamQuantitativeStats:
        n = self.games
        wr = _avg_tail([float(w) for w in self.wins], 10, 0.50)
        b_wr = (self.blue_wins + 2.6) / (self.blue_games + 5.0)
        r_wr = (self.red_wins + 2.4) / (self.red_games + 5.0)
        kf, ka = _avg_tail(self.kills_for, 20, 13.5), _avg_tail(self.kills_against, 20, 13.5)
        fb, ft = _avg_tail(self.first_blood, 20, 0.50), _avg_tail(self.first_tower, 20, 0.50)
        fd, fbar = _avg_tail(self.first_dragon, 20, 0.50), _avg_tail(self.first_baron, 20, 0.50)
        fh, gd15_avg = _opt_avg_tail(self.first_herald, 20), _opt_avg_tail(self.gd15, 20)
        plates, grubs = _opt_avg_tail(self.turret_plates, 20), _opt_avg_tail(self.void_grubs, 20)
        ag_terms = [fb, ft] + ([fh] if fh is not None else [])
        if gd15_avg is not None:
            ag_terms.append(0.5 + 0.35 * math.tanh(gd15_avg / 2500.0))
        early_agency = max(0.15, min(0.85, sum(ag_terms) / len(ag_terms))) if (self.first_blood or self.first_tower or self.gd15) else 0.50
        src = "direct" if (len(self.k10) >= 3 or len(self.gd15) >= 3) else "proxy"
        rd = max(65.0, 200.0 / math.sqrt(1.0 + 0.25 * n))
        return TeamQuantitativeStats(
            team_name=self.name, canonical_name=self.name, league_tier=tier, elo=self.elo, glicko_rd=rd,
            sample_games=n, effective_sample_size=float(n), recent_win_rate=wr, blue_side_win_rate=b_wr,
            red_side_win_rate=r_wr, avg_kills_for=kf, avg_kills_against=ka, avg_total_kills=kf + ka,
            pre_10m_kills_avg=_avg_tail(self.pre10_totals, 15, 3.4), first_blood_rate=fb, first_tower_rate=ft,
            first_dragon_rate=fd, first_baron_rate=fbar, first_herald_rate=fh,
            avg_game_duration_min=_avg_tail(self.duration_min, 20, 31.5), early_agency_score=early_agency,
            avg_dragons_for=_avg_tail(self.dragons, 20, 2.15), avg_dragons_against=_avg_tail(self.dragons_against, 20, 2.15),
            avg_barons_for=_avg_tail(self.barons, 20, 0.65), avg_barons_against=_avg_tail(self.barons_against, 20, 0.65),
            avg_towers_for=_avg_tail(self.towers, 20, 6.2), avg_towers_against=_avg_tail(self.towers_against, 20, 6.2),
            avg_inhibitors_for=_opt_avg_tail(self.inhibitors, 20), avg_inhibitors_against=_opt_avg_tail(self.inhibitors_against, 20),
            avg_elemental_drakes=_opt_avg_tail(self.elemental_drakes, 20), avg_elders=_opt_avg_tail(self.elders, 20),
            avg_turret_plates=plates, avg_void_grubs=grubs, avg_gd15=gd15_avg,
            win_rate_ahead_15=_opt_avg_tail(self.ahead_15, 30), comeback_rate_behind_15=_opt_avg_tail(self.behind_15, 30),
            kills_at_10_for=_opt_avg_tail(self.k10, 15), deaths_at_10_avg=_opt_avg_tail(self.d10, 15),
            kills_at_15_for=_opt_avg_tail(self.k15, 15), deaths_at_15_avg=_opt_avg_tail(self.d15, 15),
            early_stats_source=src,
        )


def _rec_side(g: Any, field_name: str, a_list: list[float], b_list: list[float]) -> None:
    side = str(_g(g, field_name) or "").lower()
    if side in {"blue", "red"}:
        a_list.append(1.0 if side == "blue" else 0.0)
        b_list.append(1.0 if side == "red" else 0.0)


def _rec_pair(g: Any, blue_k: str, red_k: str, a_for: list[float], b_for: list[float],
              a_agn: list[float] | None = None, b_agn: list[float] | None = None, require_pos: bool = False) -> None:
    bv, rv = _opt_float(_g(g, blue_k)), _opt_float(_g(g, red_k))
    if bv is None or rv is None or (require_pos and (bv + rv) <= 0.0):
        return
    a_for.append(bv)
    b_for.append(rv)
    if a_agn is not None and b_agn is not None:
        a_agn.append(rv)
        b_agn.append(bv)


def update_rolling_team_state(a: _RollingTeamState, b: _RollingTeamState, g: Any, a_won: int, bk: int, rk: int) -> None:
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
        a.kills_for.append(float(bk))
        a.kills_against.append(float(rk))
        b.kills_for.append(float(rk))
        b.kills_against.append(float(bk))

    _rec_side(g, "first_blood_side", a.first_blood, b.first_blood)
    _rec_side(g, "first_tower_side", a.first_tower, b.first_tower)
    _rec_side(g, "first_dragon_side", a.first_dragon, b.first_dragon)
    _rec_side(g, "first_baron_side", a.first_baron, b.first_baron)
    _rec_side(g, "first_herald_side", a.first_herald, b.first_herald)

    _rec_pair(g, "blue_dragons", "red_dragons", a.dragons, b.dragons, a.dragons_against, b.dragons_against, require_pos=True)
    _rec_pair(g, "blue_elemental_drakes", "red_elemental_drakes", a.elemental_drakes, b.elemental_drakes)
    _rec_pair(g, "blue_elders", "red_elders", a.elders, b.elders)
    _rec_pair(g, "blue_barons", "red_barons", a.barons, b.barons, a.barons_against, b.barons_against, require_pos=True)
    _rec_pair(g, "blue_towers", "red_towers", a.towers, b.towers, a.towers_against, b.towers_against, require_pos=True)
    _rec_pair(g, "blue_inhibitors", "red_inhibitors", a.inhibitors, b.inhibitors, a.inhibitors_against, b.inhibitors_against)
    _rec_pair(g, "blue_turret_plates", "red_turret_plates", a.turret_plates, b.turret_plates)
    _rec_pair(g, "blue_void_grubs", "red_void_grubs", a.void_grubs, b.void_grubs)
    _rec_pair(g, "kills_at_10_blue", "kills_at_10_red", a.k10, b.k10)
    _rec_pair(g, "deaths_at_10_blue", "deaths_at_10_red", a.d10, b.d10)
    _rec_pair(g, "kills_at_15_blue", "kills_at_15_red", a.k15, b.k15)
    _rec_pair(g, "deaths_at_15_blue", "deaths_at_15_red", a.d15, b.d15)

    k10_b, k10_r = _opt_float(_g(g, "kills_at_10_blue")), _opt_float(_g(g, "kills_at_10_red"))
    if k10_b is not None and k10_r is not None:
        tot10 = k10_b + k10_r
        a.pre10_totals.append(tot10)
        b.pre10_totals.append(tot10)
    if (dur := _opt_float(_g(g, "duration_min"))) is not None and dur >= 15.0:
        a.duration_min.append(dur)
        b.duration_min.append(dur)
    if (gd := _opt_float(_g(g, "gold_diff_at_15_blue"))) is not None:
        a.gd15.append(gd)
        b.gd15.append(-gd)
        if gd > 0:
            a.ahead_15.append(float(a_won))
            b.behind_15.append(float(1 - a_won))
        elif gd < 0:
            a.behind_15.append(float(a_won))
            b.ahead_15.append(float(1 - a_won))
