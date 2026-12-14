"""Chronological walk-forward calibration and Quarter-Kelly ROI backtester on historical LoL games."""
from __future__ import annotations

from dataclasses import dataclass, field
import importlib
import inspect
import math
from typing import Any, Sequence

from backend.engine.adapters import finalize_reliability
from backend.engine.backtest_replay import _g, run_real_odds_replay_backtest, summarize_backtest
from backend.engine.count_models import build_map_kill_distribution
from backend.engine.devig import devig_market
from backend.engine.ensemble import combine_market_probabilities
from backend.engine.kelly import evaluate_bet_sizing
from backend.engine.schemas import MatchQuantitativeContext, TeamQuantitativeStats
from backend.engine.series_models import compute_neutral_map_prob, compute_side_map_probs, sigmoid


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
    games: Sequence[Any] | None = None,
    max_matches: int = 200,
    min_win_prob: float = 0.55,
    min_ev_pct: float = 1.5,
    initial_bankroll_k: float = 206.0,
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
    bankroll = peak_bankroll = float(initial_bankroll_k)
    max_dd_pct = 0.0

    for g in ordered:
        blue = str(_g(g, "blue_team") or "").strip()
        red = str(_g(g, "red_team") or "").strip()
        winner_side = str(_g(g, "winner_side") or "").lower()
        if not blue or not red or winner_side not in {"blue", "red"}:
            continue

        bk, rk = int(_g(g, "blue_kills") or 0), int(_g(g, "red_kills") or 0)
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

        elo_only_p = sigmoid((st_a.elo - st_b.elo) * (math.log(10.0) / 400.0) + 0.04)
        vig = 1.056
        odds_blue = float(_g(g, "blue_odds") or round(max(1.08, 1.0 / max(0.05, min(0.95, elo_only_p * vig))), 3))
        odds_red = float(_g(g, "red_odds") or round(max(1.08, 1.0 / max(0.05, min(0.95, (1.0 - elo_only_p) * vig))), 3))
        dv = devig_market([odds_blue, odds_red], method="shin")
        ens = combine_market_probabilities(dv.true_probs, [p_blue_stat, 1.0 - p_blue_stat], None, None, ctx.data_reliability or 0.5)

        p_ens_blue = min(0.995, max(0.005, ens[0].win_prob))
        brier_terms.append((p_ens_blue - blue_won) ** 2)
        logloss_terms.append(-(blue_won * math.log(p_ens_blue) + (1 - blue_won) * math.log(1.0 - p_ens_blue)))
        prob_outcome_pairs.extend([(p_ens_blue, blue_won), (1.0 - p_ens_blue, 1 - blue_won)])

        candidates = [
            (ens[0].win_prob, dv.true_probs[0], odds_blue, ens[0].confidence, blue_won),
            (ens[1].win_prob, dv.true_probs[1], odds_red, ens[1].confidence, 1 - blue_won),
        ]
        if bk + rk > 0:
            p_over = kill_dist.total_kills_over(26.5)
            dv_k = devig_market([1.89, 1.89], method="shin")
            ens_k = combine_market_probabilities(dv_k.true_probs, [p_over, 1.0 - p_over], None, None, ctx.data_reliability or 0.5)
            over_won = 1 if (bk + rk) > 26.5 else 0
            candidates.extend([
                (ens_k[0].win_prob, dv_k.true_probs[0], 1.89, ens_k[0].confidence, over_won),
                (ens_k[1].win_prob, dv_k.true_probs[1], 1.89, ens_k[1].confidence, 1 - over_won),
            ])

        for wp, dp, odds_val, conf, won in candidates:
            decision = evaluate_bet_sizing(
                win_prob=wp, implied_prob_devig=dp, decimal_odds=odds_val,
                confidence=conf, data_reliability=ctx.data_reliability or 0.5, bankroll_k=max(50.0, bankroll),
            )
            if decision.tier != "SKIP" and wp >= min_win_prob and decision.ev_pct >= min_ev_pct and decision.recommended_stake_k > 0:
                pnl = decision.recommended_stake_k * (odds_val - 1.0) if won else -decision.recommended_stake_k
                bankroll += pnl
                peak_bankroll = max(peak_bankroll, bankroll)
                max_dd_pct = max(max_dd_pct, ((peak_bankroll - bankroll) / max(1.0, peak_bankroll)) * 100.0)
                settled_bets.append({"tier": decision.tier, "won": won, "odds": odds_val, "stake_k": decision.recommended_stake_k, "pnl_k": pnl})

        _update_team_state(st_a, st_b, blue_won, bk, rk, _g(g, "kills_at_10_blue"), _g(g, "kills_at_10_red"))

    return summarize_backtest(len(brier_terms), brier_terms, logloss_terms, prob_outcome_pairs, settled_bets, max_dd_pct)


async def _load_provider_games(limit: int) -> list[Any]:
    try:
        adapters_mod = importlib.import_module("backend.scheduler.adapters")
        get_svc = getattr(adapters_mod, "get_lol_stats_service", None)
        svc = get_svc() if callable(get_svc) else None
        if svc is None:
            mod = importlib.import_module("backend.providers.lol_stats")
            if (svc_cls := getattr(mod, "LolStatsService", None)) is not None:
                svc = svc_cls()
        if svc is not None and (fn := getattr(svc, "get_historical_games_for_backtest", None)) is not None:
            target_limit = max(40, int(limit)) if limit > 0 else 200
            res = fn(limit=target_limit)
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


run_backtest = run_walk_forward_backtest
__all__ = ["run_backtest", "run_real_odds_replay_backtest", "run_walk_forward_backtest"]
