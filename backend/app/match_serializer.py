"""Match detail and odds-movement serializers."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime
from typing import Any

from backend.db.models import MarketSnapshotRecord, MatchRecord, PredictionRecord


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat().replace("+00:00", "Z") if dt is not None else None


def _parse_json(raw: str, default: Any) -> Any:
    try:
        return json.loads(raw)
    except Exception:
        return default


def extract_winner_odds(raw_markets: list[dict[str, Any]]) -> tuple[float | None, float | None]:
    for m in raw_markets:
        mtype = str(m.get("market_type") or "").lower()
        rlbl = str(m.get("round_label") or m.get("round") or "Toàn trận").lower()
        mname = str(m.get("market_name_vi") or m.get("name") or "").lower()
        if ("winner" in mtype or "đội thắng" in mname) and ("toàn" in rlbl or "full" in rlbl or "match" in rlbl):
            sels = m.get("selections") or m.get("odds") or []
            if len(sels) >= 2:
                o_a = float(sels[0].get("decimal_odds") or sels[0].get("odds") or 0) or None
                o_b = float(sels[1].get("decimal_odds") or sels[1].get("odds") or 0) or None
                return o_a, o_b
    return None, None


def serialize_match_summary(rec: MatchRecord, preds: list[PredictionRecord]) -> dict[str, Any]:
    hist = _parse_json(rec.historical_context_json, {})
    raw_markets = _parse_json(rec.raw_markets_json, [])
    team_a_odds, team_b_odds = extract_winner_odds(raw_markets)

    active = [p for p in preds if p.tier in {"S", "A", "B"}]
    tier_rank = {"S": 0, "A": 1, "B": 2, "SKIP": 3}
    best_tier = min((p.tier for p in active), key=lambda t: tier_rank.get(t, 9), default=None)
    best_win_prob = max((p.win_prob for p in active), default=None)

    team_a_info = hist.get("team_a", {}) if isinstance(hist, dict) else {}
    team_b_info = hist.get("team_b", {}) if isinstance(hist, dict) else {}
    tourn_meta = hist.get("tournament_meta") if isinstance(hist, dict) and isinstance(hist.get("tournament_meta"), dict) else {}
    summary: dict[str, Any] = {
        "match_id": rec.match_id,
        "tournament": rec.tournament_name,
        "bo_format": "OUTRIGHT" if rec.bo_type == 0 else f"BO{rec.bo_type}",
        "status": rec.status,
        "start_time": _iso(rec.start_time),
        "team_a": {
            "name": rec.team_home,
            "logo_url": rec.team_home_logo or None,
            "resolved_name": team_a_info.get("canonical_name") or rec.team_home,
            "elo": team_a_info.get("elo"),
            "recent_win_rate": team_a_info.get("recent_win_rate"),
            "match_odds": team_a_odds,
        },
        "team_b": {
            "name": rec.team_away,
            "logo_url": rec.team_away_logo or None,
            "resolved_name": team_b_info.get("canonical_name") or rec.team_away,
            "elo": team_b_info.get("elo"),
            "recent_win_rate": team_b_info.get("recent_win_rate"),
            "match_odds": team_b_odds,
        },
        "market_count": rec.market_count,
        "signal_count": len(active),
        "best_tier": best_tier,
        "best_win_prob": round(best_win_prob, 4) if best_win_prob is not None else None,
        "data_reliability": round(rec.data_reliability, 3),
        "is_low_data_warning": bool(rec.is_showmatch_or_thin or rec.data_reliability < 0.4),
    }
    if tourn_meta.get("patch_version"):
        summary["tournament_patch"] = str(tourn_meta["patch_version"])
    if tourn_meta.get("stage"):
        summary["tournament_stage"] = str(tourn_meta["stage"])
    return summary


def serialize_match_detail(
    rec: MatchRecord, preds: list[PredictionRecord], snapshots: list[MarketSnapshotRecord]
) -> dict[str, Any]:
    pred_by_sel = {p.selection_id: p for p in preds if p.selection_id}
    raw_markets = _parse_json(rec.raw_markets_json, [])
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for m in raw_markets:
        rlbl = str(m.get("round_label") or m.get("round") or "Toàn trận")
        sels_out = []
        for s in m.get("selections") or m.get("odds") or []:
            sid = str(s.get("selection_id") or s.get("id") or "")
            p = pred_by_sel.get(sid)
            odds_val = float(s.get("decimal_odds") or s.get("odds") or 1.0)
            sels_out.append({
                "selection_id": sid,
                "name_vi": str(s.get("name_vi") or s.get("name") or ""),
                "line": s.get("line"),
                "decimal_odds": round(odds_val, 4),
                "implied_prob_devig": round(p.implied_prob_devig, 4) if p else round(1.0 / max(odds_val, 1.01), 4),
                "win_prob": round(p.win_prob, 4) if p else None,
                "ev_pct": round(p.ev_pct, 2) if p else None,
                "edge_pct": round(p.edge_pct, 2) if p else None,
                "tier": p.tier if p else "SKIP",
                "kelly_stake_k": round(p.kelly_stake_k, 1) if p else 0.0,
                "signal_id": p.signal_id if p and p.tier != "SKIP" else None,
                "stat_prob": round(p.stat_prob, 4) if p and p.stat_prob is not None else None,
                "jev_prob": round(p.jev_prob, 4) if p and p.jev_prob is not None else None,
                "llm_prob": round(p.llm_prob, 4) if p and p.llm_prob is not None else None,
                "reasoning_vi": p.reasoning_vi if p and p.reasoning_vi else None,
                "warnings": _parse_json(p.warnings_json, []) if p else [],
            })
        grouped[rlbl].append({
            "market_id": str(m.get("market_id") or m.get("id") or ""),
            "market_type": str(m.get("market_type") or "other"),
            "market_category": str(m.get("market_category") or "main"),
            "market_name_vi": str(m.get("market_name_vi") or m.get("name") or ""),
            "is_suspended": bool(m.get("is_suspended", False)),
            "overround_pct": round(float(m.get("overround_pct") or 0.0), 2),
            "selections": sels_out,
        })

    order = ["Toàn trận", "Chung cuộc", "R1", "R2", "R3", "R4", "R5"]
    ordered_keys = [r for r in order if r in grouped] + [r for r in grouped if r not in order]
    round_key_map = {"Toàn trận": "full", "Chung cuộc": "outright"}
    rounds = [
        {"round_key": round_key_map.get(r, r.lower()), "round_label": r, "markets": grouped[r]}
        for r in ordered_keys
    ]
    return {
        "match": serialize_match_summary(rec, preds),
        "rounds": rounds,
        "odds_movement": _build_odds_movement(snapshots, rec.team_home, rec.team_away),
        "historical_stats": _normalize_historical_stats(_parse_json(rec.historical_context_json, {}), rec.data_reliability),
    }


def _build_odds_movement(
    snapshots: list[MarketSnapshotRecord], team_a: str, team_b: str
) -> list[dict[str, Any]]:
    by_ts: dict[str, dict[str, Any]] = {}
    for snap in snapshots:
        ts = _iso(snap.captured_at) or ""
        bucket = by_ts.setdefault(ts, {"timestamp": ts, "team_a_odds": None, "team_b_odds": None, "total_kills_line": None, "total_kills_under_odds": None})
        sname = snap.selection_name.lower()
        if team_a and team_a.lower() in sname:
            bucket["team_a_odds"] = round(snap.decimal_odds, 3)
        elif team_b and team_b.lower() in sname:
            bucket["team_b_odds"] = round(snap.decimal_odds, 3)
        elif "tổng" in snap.market_name.lower() and ("<" in sname or "xỉu" in sname or "under" in sname):
            try:
                bucket["total_kills_line"] = float(snap.line) if snap.line else None
            except ValueError:
                pass
            bucket["total_kills_under_odds"] = round(snap.decimal_odds, 3)
    return list(by_ts.values())[-50:]


def _normalize_historical_stats(hist: dict[str, Any], reliability: float) -> dict[str, Any]:
    if not isinstance(hist, dict):
        hist = {}
    team_a = hist.get("team_a") if isinstance(hist.get("team_a"), dict) else {}
    team_b = hist.get("team_b") if isinstance(hist.get("team_b"), dict) else {}
    team_comp = hist.get("team_comparison") or {"team_a": team_a, "team_b": team_b}
    authoritative_rel = reliability if reliability > 0 else float(hist.get("data_reliability", reliability))
    raw_prop_rel = hist.get("prop_reliability")
    prop_rel = round(float(raw_prop_rel), 3) if raw_prop_rel is not None else None
    tourn_meta = hist.get("tournament_meta") if isinstance(hist.get("tournament_meta"), dict) else None
    champ_meta = hist.get("champion_meta") if isinstance(hist.get("champion_meta"), dict) else None
    return {
        "data_reliability": round(authoritative_rel, 3),
        "prop_reliability": prop_rel,
        "sample_games_a": int(hist.get("sample_games_a", team_a.get("sample_games", 0))),
        "sample_games_b": int(hist.get("sample_games_b", team_b.get("sample_games", 0))),
        "warnings": list(hist.get("warnings") or []),
        "tournament_meta": tourn_meta,
        "champion_meta": champ_meta,
        "h2h": hist.get("h2h") or {"total_matches": 0, "team_a_wins": 0, "team_b_wins": 0, "avg_total_kills": None, "recent_results": []},
        "team_comparison": team_comp,
        "kill_distribution": hist.get("kill_distribution") or [],
        "player_props": hist.get("player_props") or [],
    }
