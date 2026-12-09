from __future__ import annotations

import re
from datetime import datetime

from .entity_resolver import is_showmatch_tournament, normalize_name
from .models import GameRecord, GolTeamSummary, RegionCode
from .tournament_meta import parse_utc

REGION_ELO_BASE: dict[RegionCode, float] = {
    "LCK": 85.0,
    "LPL": 85.0,
    "LEC": 20.0,
    "LTA": 20.0,
    "LCP": -15.0,
    "ERL_T2": -95.0,
    "MINOR_T3": -130.0,
    "SHOWMATCH": -180.0,
}

_ERL_T2_RE = re.compile(
    r"(challengers|academy|\bldl\b|prime league|\blfl\b|superliga|\bnlc\b|emea masters|eu masters|ultraliga|2nd division|division 2|\bnacl\b|\berl\b|\blcl\b|\btcl\b)",
    re.I,
)
_INTERNATIONAL_RE = re.compile(r"(worlds|world championship|\bmsi\b|mid[- ]season|first stand|ewc|esports world cup)", re.I)
_MARQUEE_ALIASES = frozenset({
    "t1", "skt", "sktt1", "geng", "gengesports", "blg", "bilibiligaming",
    "g2", "g2esports", "tes", "topesports", "hle", "hanwhalife", "hanwhalifeesports",
    "dk", "dpluskia", "dwgkia", "damwonkia", "fnc", "fnatic", "wbg", "weibogaming",
    "jdg", "jdgaming", "kc", "karminecorp",
})


def is_marquee_brand(team_name: str, aliases: list[str] | None = None) -> bool:
    for candidate in (team_name, *(aliases or [])):
        if normalize_name(candidate).replace(" ", "") in _MARQUEE_ALIASES:
            return True
    return False


def _match_region_label(text: str) -> RegionCode | None:
    t = (text or "").strip()
    if not t:
        return None
    if is_showmatch_tournament(t):
        return "SHOWMATCH"
    if _ERL_T2_RE.search(t):
        return "ERL_T2"
    low = f" {t.lower()} "
    if re.search(r"\blck\b", low):
        return "LCK"
    if re.search(r"\blpl\b", low):
        return "LPL"
    if re.search(r"\blec\b", low):
        return "LEC"
    if re.search(r"\b(lta|lcs|cblol)\b", low):
        return "LTA"
    if re.search(r"\b(lcp|pcs|vcs|ljl)\b", low):
        return "LCP"
    return None


def infer_region_code(
    games: list[GameRecord],
    tournament_hint: str = "",
    *,
    is_showmatch: bool = False,
) -> RegionCode:
    if is_showmatch or is_showmatch_tournament(tournament_hint):
        return "SHOWMATCH"
    for g in games:
        label = f"{g.league} {g.tournament}".strip()
        if not _INTERNATIONAL_RE.search(label):
            if matched := _match_region_label(label):
                return matched
    if hint_match := _match_region_label(tournament_hint):
        return hint_match
    if any(g.tier == 3 for g in games):
        return "MINOR_T3"
    return "LEC" if any(g.tier == 1 for g in games) else "ERL_T2"


def compute_region_elo_offset(
    region_code: RegionCode,
    games: list[GameRecord],
    aliases: list[str],
    gol_summary: GolTeamSummary | None = None,
) -> float:
    base = REGION_ELO_BASE.get(region_code, -95.0)
    alias_norms = {normalize_name(a) for a in aliases if a}
    gd15_vals: list[float] = []
    kpm_diffs: list[float] = []
    for g in games:
        is_blue = normalize_name(g.blue_team) in alias_norms
        if g.gold_diff_at_15_blue is not None:
            gd15_vals.append(float(g.gold_diff_at_15_blue if is_blue else -g.gold_diff_at_15_blue))
        kf = float(g.blue_kills if is_blue else g.red_kills)
        ka = float(g.red_kills if is_blue else g.blue_kills)
        if (kf + ka) > 0:
            kpm_diffs.append((kf - ka) / (g.duration_min if g.duration_min > 10.0 else 31.0))

    if not gd15_vals and gol_summary and gol_summary.gold_diff_at_15 is not None:
        gd15_vals.append(float(gol_summary.gold_diff_at_15))

    adj_parts: list[float] = []
    if gd15_vals:
        adj_parts.append(max(-12.0, min(12.0, (sum(gd15_vals) / len(gd15_vals)) / 150.0)))
    if kpm_diffs:
        adj_parts.append(max(-10.0, min(10.0, (sum(kpm_diffs) / len(kpm_diffs)) * 45.0)))

    sample_scale = min(1.0, max(len(games), 1 if gol_summary else 0) / 10.0)
    win_quality = max(-18.0, min(18.0, ((sum(adj_parts) / len(adj_parts)) * sample_scale) if adj_parts else 0.0))
    return round(base + win_quality, 1)


def compute_schedule_fatigue(games: list[GameRecord], now: datetime) -> tuple[float | None, int]:
    past_dts = [dt for g in games if (dt := parse_utc(g.date_utc)) is not None and dt <= now]
    if not past_dts:
        return None, 0
    latest = max(past_dts)
    rest_hours = round(max(0.0, (now - latest).total_seconds() / 3600.0), 1)
    maps_72h = sum(1 for dt in past_dts if (now - dt).total_seconds() <= 72.0 * 3600.0)
    return rest_hours, maps_72h
