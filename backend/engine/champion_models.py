"""Beta-Binomial Champion Pick/Ban, Unique Champions O/U, and Outright Tournament Winner models."""
from __future__ import annotations

import math
import re
from typing import Any

import numpy as np

from backend.engine.count_models import nb_over_prob
from backend.engine.market_classifier import ParsedMarketSpec, ParsedSelectionSpec
from backend.engine.schemas import EngineMarketInput, EngineMatchInput, MatchQuantitativeContext
from backend.engine.series_models import sigmoid
from backend.providers.lol_stats.entity_resolver import CURATED_ALIASES, normalize_name, strip_org_suffixes


def _clip(p: float) -> float:
    return min(0.995, max(0.005, float(p)))


def _norm_token(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _team_elo_keys(name: str) -> list[str]:
    raw = (name or "").strip()
    if not raw:
        return []
    norm = normalize_name(raw)
    candidates = [raw, CURATED_ALIASES.get(raw.lower()), CURATED_ALIASES.get(norm)]
    keys: list[str] = []
    for cand in candidates:
        if not cand:
            continue
        for tok in (
            _norm_token(cand),
            _norm_token(strip_org_suffixes(normalize_name(cand))),
        ):
            if tok and tok not in keys:
                keys.append(tok)
    return keys


def _index_champions(cm: dict[str, Any]) -> dict[str, dict[str, Any]]:
    idx: dict[str, dict[str, Any]] = {}
    for bucket in ("champions", "top_picks", "top_bans"):
        for item in cm.get(bucket) or []:
            if isinstance(item, dict) and (nm := str(item.get("champion") or item.get("name") or "").strip()):
                if key := _norm_token(nm):
                    idx[key] = {**idx.get(key, {}), **item, "_key": key}
    return idx


def _find_champ(idx: dict[str, dict[str, Any]], *texts: str) -> dict[str, Any] | None:
    for t in texts:
        if (nt := _norm_token(t)) in idx:
            return idx[nt]
    ordered = sorted(idx.values(), key=lambda e: len(e["_key"]), reverse=True)
    for t in texts:
        low, nt = (t or "").lower(), _norm_token(t)
        for entry in ordered:
            ck = entry["_key"]
            if len(ck) >= 4 and ck in nt:
                return entry
            if len(ck) >= 2 and re.search(rf"\b{re.escape(ck)}\b", low):
                return entry
    return None


def evaluate_champion_or_outright_market(
    market: EngineMarketInput,
    spec: ParsedMarketSpec,
    sel_specs: list[ParsedSelectionSpec],
    match: EngineMatchInput,
    ctx: MatchQuantitativeContext,
    exact_scores: dict[str, float],
) -> list[float | None]:
    mt = spec.market_type
    if mt == "outright_winner":
        ratings = (ctx.tournament_meta or {}).get("team_elo_ratings")
        if not isinstance(ratings, dict) or not ratings:
            return [None for _ in sel_specs]
        norm_r: dict[str, float] = {}
        for k, v in ratings.items():
            if not k or v is None:
                continue
            fv = float(v)
            for key in _team_elo_keys(str(k)):
                norm_r.setdefault(key, fv)
        elos = [
            next((norm_r[key] for key in _team_elo_keys(s.outcome_key) if key in norm_r), None)
            for s in sel_specs
        ]
        if sum(x is not None for x in elos) < max(1, (len(sel_specs) + 1) // 2):
            return [None for _ in sel_specs]
        mean_e = sum(x for x in elos if x is not None) / max(1, sum(x is not None for x in elos))
        weights = [10.0 ** (((x if x is not None else mean_e - 120.0) - 1500.0) / 260.0) for x in elos]
        tot = sum(weights) or 1.0
        return [w / tot for w in weights]

    cm = ctx.champion_meta or {}
    champ_idx = _index_champions(cm)
    sample_g = int(cm.get("sample_games") or ctx.tournament_games_played or 0)
    is_tourn_scope = match.is_outright or spec.round_key == "outright"
    team_pool = {_norm_token(c) for c in (*ctx.team_a.top_champions, *ctx.team_b.top_champions) if c}

    if mt in {"most_picked_champion", "most_banned_champion"}:
        if not champ_idx:
            return [None for _ in sel_specs]
        is_pick = mt == "most_picked_champion"
        matched = [_find_champ(champ_idx, sel.name) for sel in market.selections]
        if sum(m is not None for m in matched) < max(1, (len(sel_specs) + 1) // 2):
            return [None for _ in sel_specs]
        est_tot = max(sample_g + 12, int((ctx.tournament_meta or {}).get("expected_total_games") or 80))
        rem_g = float(est_tot - sample_g) if is_tourn_scope else float(max(1, match.bo_format))
        mus, sds = [], []
        for entry in matched:
            p_raw = float((entry or {}).get("posterior_pick_prob" if is_pick else "posterior_ban_prob") or (entry or {}).get("pick_rate" if is_pick else "ban_rate") or 0.03)
            if is_pick and not is_tourn_scope and entry and entry["_key"] in team_pool:
                p_raw = min(0.92, p_raw * 1.20)
            cur = float((entry or {}).get("picks" if is_pick else "bans") or 0.0) if is_tourn_scope else 0.0
            mus.append(cur + rem_g * p_raw)
            sds.append(math.sqrt(max(0.8, rem_g * p_raw * (1.0 - min(0.98, p_raw)) + 0.6)))
        zs = np.linspace(-3.5, 3.5, 15)
        wz = np.exp(-0.5 * zs * zs)
        wz /= float(wz.sum())
        probs = []
        for i, (mi, si) in enumerate(zip(mus, sds)):
            xs = mi + si * zs
            prod = np.ones_like(zs)
            for j, (mj, sj) in enumerate(zip(mus, sds)):
                if i != j:
                    prod *= 0.5 * (1.0 + np.vectorize(math.erf)((xs - mj) / (sj * math.sqrt(2.0))))
            probs.append(max(1e-4, float((wz * prod).sum())))
        tot = sum(probs) or 1.0
        return [p / tot for p in probs]

    line = next((s.line for s in sel_specs if s.line is not None), None)
    if line is None:
        return [None for _ in sel_specs]
    exp_maps = float(sum((int(k[0]) + int(k[2])) * v for k, v in exact_scores.items())) if (spec.round_index == 0 and exact_scores) else 1.0

    if mt == "unique_champions_ou":
        if is_tourn_scope or line >= 50.0:
            uniq_cur = int(cm.get("unique_champions_picked") or 0)
            if sample_g <= 0 or uniq_cur <= 0:
                return [None for _ in sel_specs]
            if uniq_cur > line:
                p_over = 0.995
            else:
                alpha = -math.log(max(0.03, 1.0 - min(0.96, uniq_cur / 170.0))) / float(sample_g)
                est_tot = max(sample_g + 12, int((ctx.tournament_meta or {}).get("expected_total_games") or 85))
                exp_final = 170.0 * (1.0 - math.exp(-alpha * (1.06 if ctx.is_fearless_draft else 1.0) * float(est_tot)))
                p_over = _clip(sigmoid((exp_final - line) / 5.5))
        else:
            if not cm and not ctx.is_fearless_draft and ctx.team_a.sample_games == 0:
                return [None for _ in sel_specs]
            mu_u = exp_maps * (9.1 if ctx.is_fearless_draft else 6.4) * (0.88 + 0.11 * (ctx.team_a.champion_pool_depth + ctx.team_b.champion_pool_depth))
            p_over = _clip(sigmoid((mu_u - line) / 2.8))
        return [p_over if s.outcome_key == "over" else (1.0 - p_over) for s in sel_specs]

    if not champ_idx:
        return [None for _ in sel_specs]
    entry = _find_champ(champ_idx, market.market_name, *(s.name for s in market.selections))
    if entry is None:
        return [None for _ in sel_specs]
    is_pick = mt == "champion_pick_ou"
    p_post = float(entry.get("posterior_pick_prob" if is_pick else "posterior_ban_prob") or entry.get("pick_rate" if is_pick else "ban_rate") or 0.0)
    if is_pick and not is_tourn_scope and entry["_key"] in team_pool:
        p_post = min(0.95, p_post * 1.20)
    if is_tourn_scope or line >= 5.0:
        cur = float(entry.get("picks" if is_pick else "bans") or 0.0)
        est_tot = max(sample_g + 15, int((ctx.tournament_meta or {}).get("expected_total_games") or 80))
        p_over = 0.995 if cur > line else nb_over_prob(max(5.0, float(est_tot - sample_g)) * max(0.01, p_post), 8.0, line - cur)
    elif is_pick and ctx.is_fearless_draft and spec.round_index == 0:
        p_over = _clip(1.0 - ((1.0 - min(0.95, p_post)) ** exp_maps)) if line < 1.0 else 0.005
    else:
        p_over = nb_over_prob(max(0.02, exp_maps * p_post), 6.0, line)
    return [p_over if s.outcome_key == "over" else (1.0 - p_over) for s in sel_specs]
