from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
import math
from typing import Any

from .models import (
    ChampionMetaSummary,
    ChampionPresenceEntry,
    GameRecord,
    PlayerGameStat,
    RoleType,
    TournamentStage,
)
from .tournament_meta import parse_utc, stage_game_weight

ROLE_POOL_WEIGHTS: dict[RoleType, float] = {
    "TOP": 0.30, "BOT": 0.25, "MID": 0.20, "JUNGLE": 0.15, "SUPPORT": 0.10,
}
_HIGH_KILL_SUPPORTS = frozenset({
    "pyke", "senna", "camille", "neeko", "lux", "zyra", "brand",
    "pantheon", "elise", "ashe", "sylas", "xerath", "velkoz", "heimerdinger",
})
_ENGAGE_SUPPORTS = frozenset({
    "nautilus", "leona", "rell", "alistar", "blitzcrank", "thresh",
    "rakan", "poppy", "maokai", "bard", "sett", "amumu",
})
_ENCHANTER_SUPPORTS = frozenset({
    "lulu", "milio", "janna", "soraka", "yuumi", "sona", "nami",
    "braum", "tahmkench", "taric", "renataglasc", "karma",
})


def _champ_key(name: str) -> str:
    return "".join(ch for ch in (name or "").lower() if ch.isalnum())


def _extract_draft(game: GameRecord) -> tuple[list[tuple[str, bool]], list[str]]:
    if game.blue_picks or game.red_picks:
        picks = [(c.strip(), game.winner_side == "blue") for c in game.blue_picks if c.strip()]
        picks += [(c.strip(), game.winner_side == "red") for c in game.red_picks if c.strip()]
    else:
        picks = [(p.champion.strip(), p.won) for p in game.players if p.champion.strip()]
    bans = [b.strip() for b in (*game.blue_bans, *game.red_bans) if b.strip()]
    return picks, bans


def _prior_rates(games: list[GameRecord]) -> tuple[dict[str, float], dict[str, float], dict[str, str]]:
    pick_cnt: Counter[str] = Counter()
    ban_cnt: Counter[str] = Counter()
    prior_labels: dict[str, str] = {}
    total_picks = 0
    total_bans = 0
    for g in games:
        picks, bans = _extract_draft(g)
        if picks:
            total_picks += 1
            for ch, _ in picks:
                if k := _champ_key(ch):
                    prior_labels.setdefault(k, ch)
                    pick_cnt[k] += 1
        if bans:
            total_bans += 1
            for ch in bans:
                if k := _champ_key(ch):
                    prior_labels.setdefault(k, ch)
                    ban_cnt[k] += 1
    return (
        {k: min(1.0, v / total_picks) for k, v in pick_cnt.items()} if total_picks else {},
        {k: min(1.0, v / total_bans) for k, v in ban_cnt.items()} if total_bans else {},
        prior_labels,
    )


def _prior_rates_from_counts(prior_counts: dict[str, Any]) -> tuple[dict[str, float], dict[str, float], dict[str, str]]:
    total_picks = max(0, int(prior_counts.get("total_pick_games") or 0))
    total_bans = max(0, int(prior_counts.get("total_ban_games") or 0))
    pick_cnt: Counter[str] = Counter()
    ban_cnt: Counter[str] = Counter()
    prior_labels: dict[str, str] = {}
    for item in prior_counts.get("champions") or []:
        if not isinstance(item, dict):
            continue
        ch = str(item.get("champion") or "").strip()
        k = _champ_key(ch)
        if not k:
            continue
        prior_labels.setdefault(k, ch)
        pick_cnt[k] += max(0, int(item.get("picks") or 0))
        ban_cnt[k] += max(0, int(item.get("bans") or 0))
    return (
        {k: min(1.0, v / total_picks) for k, v in pick_cnt.items() if v > 0} if total_picks > 0 else {},
        {k: min(1.0, v / total_bans) for k, v in ban_cnt.items() if v > 0} if total_bans > 0 else {},
        prior_labels,
    )


def build_champion_meta(
    tournament_games: list[GameRecord],
    current_stage: TournamentStage = "early_swiss_group",
    *,
    patch_prior_games: list[GameRecord] | None = None,
    prior_counts: dict[str, Any] | None = None,
    prior_alpha: float = 8.0,
    top_n: int = 8,
) -> ChampionMetaSummary:
    prior_pick_map: dict[str, float] = {}
    prior_ban_map: dict[str, float] = {}
    prior_labels: dict[str, str] = {}
    if isinstance(prior_counts, dict) and prior_counts:
        prior_pick_map, prior_ban_map, prior_labels = _prior_rates_from_counts(prior_counts)
    if not prior_pick_map and not prior_ban_map:
        prior_pick_map, prior_ban_map, prior_labels = _prior_rates(patch_prior_games or [])
    labels: dict[str, str] = {}
    raw_p, raw_b, raw_w = Counter(), Counter(), Counter()
    wp, wb, ww = defaultdict(float), defaultdict(float), defaultdict(float)
    sample_games, n_eff_pick, n_eff_ban = 0, 0.0, 0.0

    for g in tournament_games:
        picks, bans = _extract_draft(g)
        if not picks and not bans:
            continue
        w = stage_game_weight(g.tournament, current_stage)
        sample_games += 1
        if picks:
            n_eff_pick += w
        if bans:
            n_eff_ban += w
        for ch, won in picks:
            if k := _champ_key(ch):
                labels.setdefault(k, ch)
                raw_p[k] += 1
                wp[k] += w
                if won:
                    raw_w[k] += 1
                    ww[k] += w
        for ch in bans:
            if k := _champ_key(ch):
                labels.setdefault(k, ch)
                raw_b[k] += 1
                wb[k] += w

    if sample_games == 0 or (n_eff_pick <= 0.0 and n_eff_ban <= 0.0):
        return ChampionMetaSummary()

    if n_eff_ban == 0.0 and prior_ban_map:
        for k, ch in prior_labels.items():
            if prior_ban_map.get(k, 0.0) > 0.0:
                labels.setdefault(k, ch)

    entries = [
        ChampionPresenceEntry(
            champion=label,
            picks=raw_p[k],
            bans=raw_b[k],
            wins=raw_w[k],
            pick_rate=round(min(1.0, wp[k] / n_eff_pick), 3) if n_eff_pick > 0.0 else 0.0,
            ban_rate=round(min(1.0, wb[k] / n_eff_ban), 3) if n_eff_ban > 0.0 else 0.0,
            presence_rate=round(
                min(
                    1.0,
                    (wp[k] / n_eff_pick if n_eff_pick > 0.0 else 0.0)
                    + (wb[k] / n_eff_ban if n_eff_ban > 0.0 else 0.0),
                ),
                3,
            ),
            win_rate=round((ww[k] + 1.0) / (wp[k] + 2.0) if wp[k] > 0.0 else 0.5, 3),
            posterior_pick_prob=round(min(1.0, (wp[k] + prior_alpha * prior_pick_map.get(k, 0.06)) / (n_eff_pick + prior_alpha)), 3),
            posterior_ban_prob=round(min(1.0, (wb[k] + prior_alpha * prior_ban_map.get(k, 0.06)) / (n_eff_ban + prior_alpha)), 3),
        )
        for k, label in labels.items()
    ]
    top_picks = sorted(entries, key=lambda e: (e.posterior_pick_prob, e.pick_rate, e.picks), reverse=True)[:top_n]
    top_bans = sorted(entries, key=lambda e: (e.posterior_ban_prob, e.ban_rate, e.bans), reverse=True)[:top_n]
    return ChampionMetaSummary(
        sample_games=sample_games,
        top_picks=top_picks,
        top_bans=top_bans,
        unique_champions_picked=sum(1 for cnt in raw_p.values() if cnt > 0),
    )


def compute_team_champion_metrics(
    games: list[GameRecord],
    team_players: list[PlayerGameStat],
    *,
    first_blood_rate: float = 0.5,
    first_tower_rate: float = 0.5,
    pre_10m_team_kills: float = 1.6,
    support_avg_kills: float = 0.9,
    first_herald_rate: float | None = None,
    avg_gd10: float | None = None,
    avg_gd15: float | None = None,
    avg_turret_plates: float | None = None,
    avg_void_grubs: float | None = None,
    support_avg_damage_share: float | None = None,
    support_avg_vision_score: float | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    ref_now = now or datetime.now(timezone.utc)
    game_dates = {g.game_id: parse_utc(g.date_utc) for g in games}
    anchor = next((dt for dt in game_dates.values() if dt is not None), ref_now)

    role_champs: dict[RoleType, dict[str, list[bool]]] = {r: defaultdict(list) for r in ROLE_POOL_WEIGHTS}
    champ_freq, champ_wins = Counter(), Counter()
    champ_labels: dict[str, str] = {}
    sup_scores: list[float] = []

    for p in team_players:
        ch = (p.champion or "").strip()
        k = _champ_key(ch)
        if not k:
            continue
        dt = game_dates.get(p.game_id)
        if dt is not None and (anchor - dt).total_seconds() > 45.0 * 86400.0:
            continue
        champ_labels.setdefault(k, ch)
        champ_freq[k] += 1
        champ_wins[k] += int(p.won)
        if p.role in role_champs:
            role_champs[p.role][k].append(p.won)
        if p.role == "SUPPORT":
            sup_scores.append(1.45 if k in _HIGH_KILL_SUPPORTS else (1.08 if k in _ENGAGE_SUPPORTS else (0.72 if k in _ENCHANTER_SUPPORTS else 1.0)))

    if champ_freq:
        def _role_depth(role: RoleType) -> float:
            if not role_champs[role]:
                return 0.50
            eff = sum(1.0 if (any(ws) or len(ws) >= 2) else 0.65 for ws in role_champs[role].values())
            return max(0.20, min(0.98, 1.0 - math.exp(-eff / 6.5)))

        depth = sum(weight * _role_depth(role) for role, weight in ROLE_POOL_WEIGHTS.items())
        pool_depth = round(max(0.20, min(0.98, depth)), 3)
    else:
        pool_depth = 0.5

    kill_ratio = max(0.5, min(1.8, support_avg_kills / 0.90))
    if sup_scores:
        w_champ = min(0.55, len(sup_scores) / (len(sup_scores) + 5.0))
        sup_aggr = (1.0 - w_champ) * kill_ratio + w_champ * (sum(sup_scores) / len(sup_scores))
    else:
        sup_aggr = 0.65 * kill_ratio + 0.35

    dmg_factor = (
        max(0.55, min(1.75, support_avg_damage_share / 0.085))
        if support_avg_damage_share is not None
        else None
    )
    vision_factor = (
        max(0.75, min(1.25, 1.0 - (support_avg_vision_score - 95.0) / 140.0))
        if support_avg_vision_score is not None
        else None
    )
    if dmg_factor is not None and vision_factor is not None:
        sup_aggr = 0.65 * sup_aggr + 0.35 * (0.70 * dmg_factor + 0.30 * vision_factor)
    elif dmg_factor is not None:
        sup_aggr = 0.70 * sup_aggr + 0.30 * dmg_factor
    elif vision_factor is not None:
        sup_aggr = 0.80 * sup_aggr + 0.20 * vision_factor

    pre10_norm = max(0.0, min(1.0, (pre_10m_team_kills - 0.6) / 2.2))
    early_terms: list[tuple[float, float]] = [
        (0.35, first_blood_rate),
        (0.35, first_tower_rate),
        (0.30, pre10_norm),
    ]
    if first_herald_rate is not None:
        early_terms.append((0.18, max(0.0, min(1.0, first_herald_rate))))
    if avg_gd10 is not None:
        early_terms.append((0.20, 0.5 + 0.5 * math.tanh(avg_gd10 / 1200.0)))
    if avg_gd15 is not None:
        early_terms.append((0.16, 0.5 + 0.5 * math.tanh(avg_gd15 / 2200.0)))
    if avg_turret_plates is not None:
        early_terms.append((0.12, 0.5 + 0.5 * math.tanh((avg_turret_plates - 4.0) / 3.0)))
    if avg_void_grubs is not None:
        early_terms.append((0.10, 0.5 + 0.5 * math.tanh((avg_void_grubs - 2.5) / 2.0)))
    early_w_sum = sum(w for w, _ in early_terms)
    early_agency = sum(w * v for w, v in early_terms) / early_w_sum

    top_keys = sorted(champ_freq, key=lambda k: (-champ_freq[k], -champ_wins[k], champ_labels[k]))[:5]
    return {
        "champion_pool_depth": pool_depth,
        "support_kill_aggression": round(max(0.5, min(1.8, sup_aggr)), 3),
        "early_agency_score": round(max(0.0, min(1.0, early_agency)), 3),
        "top_champions": [champ_labels[k] for k in top_keys],
    }
