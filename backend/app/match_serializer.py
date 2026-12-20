"""Match detail, summary, post-match accuracy, and odds-movement serializers."""
from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from backend.db.models import BetLedgerRecord, MarketSnapshotRecord, MatchRecord, PredictionRecord
from backend.providers.raybet.results import clean_selection_id
from backend.scheduler.events import format_iso_utc as _iso
from backend.scheduler.steam_detector import is_full_match_winner


def _parse_json(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _pred_attr(p: Any, key: str, default: Any = None) -> Any:
    if isinstance(p, dict):
        return p.get(key, default)
    return getattr(p, key, default)


def _pred_warnings(p: Any) -> list[str]:
    if isinstance(p, dict):
        w = p.get("warnings")
        return list(w) if isinstance(w, list) else []
    return list(_parse_json(getattr(p, "warnings_json", "[]"), []))


def _resolve_predictions(rec: MatchRecord, preds: list[PredictionRecord]) -> list[Any]:
    if preds:
        return list(preds)
    archived = _parse_json(getattr(rec, "archived_predictions_json", "[]"), [])
    return archived if isinstance(archived, list) else []


def _parse_outcomes(rec: MatchRecord) -> dict[str, str]:
    raw = _parse_json(getattr(rec, "settlement_results_json", "{}"), {})
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        if v in {"won", "lost", "void"}:
            s_key = str(k)
            out[s_key] = v
            clean = clean_selection_id(s_key)
            if clean:
                out[clean] = v
    return out


def _lookup_outcome(outcomes: dict[str, str], selection_id: str) -> str | None:
    if not outcomes or not selection_id:
        return None
    if selection_id in outcomes:
        return outcomes[selection_id]
    clean = clean_selection_id(selection_id)
    return outcomes.get(clean) if clean else None


def _compute_prediction_summary(
    effective_preds: list[Any], outcomes: dict[str, str]
) -> dict[str, Any] | None:
    active = [p for p in effective_preds if _pred_attr(p, "tier") in {"S", "A", "B"}]
    if not active:
        return None
    won = lost = void = 0
    by_tier: dict[str, dict[str, int]] = {}
    for p in active:
        tier = str(_pred_attr(p, "tier") or "B")
        bucket = by_tier.setdefault(tier, {"total": 0, "won": 0, "lost": 0, "void": 0})
        bucket["total"] += 1
        sid = str(_pred_attr(p, "selection_id") or "")
        verdict = _lookup_outcome(outcomes, sid)
        if verdict == "won":
            won += 1
            bucket["won"] += 1
        elif verdict == "lost":
            lost += 1
            bucket["lost"] += 1
        elif verdict == "void":
            void += 1
            bucket["void"] += 1
    decided = won + lost
    return {
        "total_signals": len(active),
        "decided": decided,
        "won": won,
        "lost": lost,
        "void": void,
        "hit_rate": round(won / decided, 4) if decided > 0 else None,
        "by_tier": by_tier,
    }


def _compute_mode_profit(bets: list[BetLedgerRecord]) -> float | None:
    settled = [b for b in bets if b.status in {"won", "lost", "void"}]
    return round(sum(float(b.profit_k or 0.0) for b in settled), 2) if settled else None


def _compute_bet_stats(bets: list[BetLedgerRecord] | None) -> dict[str, Any]:
    if not bets:
        return {
            "bet_count": 0,
            "bet_profit_k": None,
            "live_bet_count": 0,
            "dry_run_bet_count": 0,
            "live_bet_profit_k": None,
            "dry_run_bet_profit_k": None,
        }
    non_cancelled = [b for b in bets if b.status != "cancelled"]
    if not non_cancelled:
        return {
            "bet_count": 0,
            "bet_profit_k": None,
            "live_bet_count": 0,
            "dry_run_bet_count": 0,
            "live_bet_profit_k": None,
            "dry_run_bet_profit_k": None,
        }
    live_bets = [b for b in non_cancelled if b.mode == "live"]
    dry_bets = [b for b in non_cancelled if b.mode != "live"]
    live_profit = _compute_mode_profit(live_bets)
    dry_profit = _compute_mode_profit(dry_bets)
    # Never mix real-money and virtual P&L into bet_profit_k when both modes exist on a match
    bet_profit = live_profit if live_bets else dry_profit
    return {
        "bet_count": len(non_cancelled),
        "bet_profit_k": bet_profit,
        "live_bet_count": len(live_bets),
        "dry_run_bet_count": len(dry_bets),
        "live_bet_profit_k": live_profit,
        "dry_run_bet_profit_k": dry_profit,
    }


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


def serialize_match_summary(
    rec: MatchRecord,
    preds: list[PredictionRecord],
    bets: list[BetLedgerRecord] | None = None,
) -> dict[str, Any]:
    hist = _parse_json(rec.historical_context_json, {})
    raw_markets = _parse_json(rec.raw_markets_json, [])
    team_a_odds, team_b_odds = extract_winner_odds(raw_markets)

    effective_preds = _resolve_predictions(rec, preds)
    outcomes = _parse_outcomes(rec)
    active = [p for p in effective_preds if _pred_attr(p, "tier") in {"S", "A", "B"}]
    tier_rank = {"S": 0, "A": 1, "B": 2, "SKIP": 3}
    best_tier = min((str(_pred_attr(p, "tier")) for p in active), key=lambda t: tier_rank.get(t, 9), default=None)
    best_win_prob = max((float(_pred_attr(p, "win_prob") or 0.0) for p in active), default=None)

    team_a_info = hist.get("team_a", {}) if isinstance(hist, dict) else {}
    team_b_info = hist.get("team_b", {}) if isinstance(hist, dict) else {}
    tourn_meta = hist.get("tournament_meta") if isinstance(hist, dict) and isinstance(hist.get("tournament_meta"), dict) else {}
    round_scores = _parse_json(getattr(rec, "round_scores_json", "{}"), {})
    if not isinstance(round_scores, dict):
        round_scores = {}
    bet_stats = _compute_bet_stats(bets)
    prediction_summary = _compute_prediction_summary(effective_preds, outcomes)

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
        "home_score": getattr(rec, "home_score", None),
        "away_score": getattr(rec, "away_score", None),
        "round_scores": round_scores,
        "result_synced_at": _iso(getattr(rec, "result_synced_at", None)),
        "bet_count": bet_stats["bet_count"],
        "bet_profit_k": bet_stats["bet_profit_k"],
        "live_bet_count": bet_stats["live_bet_count"],
        "dry_run_bet_count": bet_stats["dry_run_bet_count"],
        "live_bet_profit_k": bet_stats["live_bet_profit_k"],
        "dry_run_bet_profit_k": bet_stats["dry_run_bet_profit_k"],
        "prediction_summary": prediction_summary,
    }
    if tourn_meta.get("patch_version"):
        summary["tournament_patch"] = str(tourn_meta["patch_version"])
    if tourn_meta.get("stage"):
        summary["tournament_stage"] = str(tourn_meta["stage"])
    return summary


def serialize_match_detail(
    rec: MatchRecord,
    preds: list[PredictionRecord],
    snapshots: list[MarketSnapshotRecord],
    bets: list[BetLedgerRecord] | None = None,
) -> dict[str, Any]:
    from backend.app.serializers import serialize_bet

    effective_preds = _resolve_predictions(rec, preds)
    pred_by_sel: dict[str, Any] = {}
    for p in effective_preds:
        sid = str(_pred_attr(p, "selection_id") or "")
        if sid:
            pred_by_sel[sid] = p
            clean = clean_selection_id(sid)
            if clean:
                pred_by_sel.setdefault(clean, p)

    outcomes = _parse_outcomes(rec)
    raw_markets = _parse_json(rec.raw_markets_json, [])
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for m in raw_markets:
        rlbl = str(m.get("round_label") or m.get("round") or "Toàn trận")
        sels_out = []
        for s in m.get("selections") or m.get("odds") or []:
            sid = str(s.get("selection_id") or s.get("id") or "")
            p = pred_by_sel.get(sid) or pred_by_sel.get(clean_selection_id(sid))
            odds_val = float(s.get("decimal_odds") or s.get("odds") or 1.0)
            p_tier = str(_pred_attr(p, "tier") or "SKIP") if p else "SKIP"
            p_stat = _pred_attr(p, "stat_prob") if p else None
            p_jev = _pred_attr(p, "jev_prob") if p else None
            p_llm = _pred_attr(p, "llm_prob") if p else None
            p_devig = _pred_attr(p, "implied_prob_devig") if p else None
            p_win = _pred_attr(p, "win_prob") if p else None
            p_ev = _pred_attr(p, "ev_pct") if p else None
            p_edge = _pred_attr(p, "edge_pct") if p else None
            p_kelly = _pred_attr(p, "kelly_stake_k") if p else None
            p_sig = _pred_attr(p, "signal_id") if p else None
            p_reason = _pred_attr(p, "reasoning_vi") if p else None
            sels_out.append({
                "selection_id": sid,
                "name_vi": str(s.get("name_vi") or s.get("name") or ""),
                "line": s.get("line"),
                "decimal_odds": round(odds_val, 4),
                "implied_prob_devig": round(float(p_devig), 4) if p_devig is not None else round(1.0 / max(odds_val, 1.01), 4),
                "win_prob": round(float(p_win), 4) if p_win is not None else None,
                "ev_pct": round(float(p_ev), 2) if p_ev is not None else None,
                "edge_pct": round(float(p_edge), 2) if p_edge is not None else None,
                "tier": p_tier,
                "kelly_stake_k": round(float(p_kelly), 1) if p_kelly is not None else 0.0,
                "signal_id": str(p_sig) if p_sig and p_tier != "SKIP" else None,
                "stat_prob": round(float(p_stat), 4) if p_stat is not None else None,
                "jev_prob": round(float(p_jev), 4) if p_jev is not None else None,
                "llm_prob": round(float(p_llm), 4) if p_llm is not None else None,
                "reasoning_vi": str(p_reason) if p_reason else None,
                "warnings": _pred_warnings(p) if p else [],
                "outcome": _lookup_outcome(outcomes, sid),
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
        "match": serialize_match_summary(rec, preds, bets=bets),
        "rounds": rounds,
        "odds_movement": _build_odds_movement(snapshots, rec.team_home, rec.team_away),
        "historical_stats": _normalize_historical_stats(_parse_json(rec.historical_context_json, {}), rec.data_reliability),
        "placed_bets": [serialize_bet(b) for b in (bets or [])],
    }


_TOTAL_KILLS_ROUNDS = frozenset({"", "r1", "map 1", "game 1", "ván 1", "toàn trận", "full", "match"})
_TOTAL_KILLS_EXCLUDE = (
    "phút", "trước", "cá nhân", "hỗ trợ", "đầu tiên", "chẵn", "lẻ",
    "within", "first", "individual", "support", "odd",
)


def _is_two_team_total_kills(snap: MarketSnapshotRecord, fa: str, fb: str) -> bool:
    if (snap.round_label or "").strip().lower() not in _TOTAL_KILLS_ROUNDS:
        return False
    mname = (snap.market_name or "").lower()
    if not any(k in mname for k in ("giết", "mạng", "kill")):
        return False
    if not any(k in mname for k in ("tổng", "total")):
        return False
    if any(ex in mname for ex in _TOTAL_KILLS_EXCLUDE):
        return False
    if (fa and fa in mname) or (fb and fb in mname):
        return False
    return True


def _build_odds_movement(
    snapshots: list[MarketSnapshotRecord], team_a: str, team_b: str
) -> list[dict[str, Any]]:
    by_ts: dict[str, dict[str, Any]] = {}
    fa, fb = (team_a or "").lower().strip(), (team_b or "").lower().strip()
    for snap in snapshots:
        ts = _iso(snap.captured_at) or ""
        sname = (snap.selection_name or "").lower()
        if is_full_match_winner(snap.round_label, snap.market_category, snap.market_name, snap.line):
            pos_a = sname.find(fa) if fa else -1
            pos_b = sname.find(fb) if fb else -1
            if pos_a != -1 and (pos_b == -1 or pos_a <= pos_b):
                bucket = by_ts.setdefault(ts, {"timestamp": ts, "team_a_odds": None, "team_b_odds": None, "total_kills_line": None, "total_kills_under_odds": None})
                bucket["team_a_odds"] = round(snap.decimal_odds, 3)
            elif pos_b != -1:
                bucket = by_ts.setdefault(ts, {"timestamp": ts, "team_a_odds": None, "team_b_odds": None, "total_kills_line": None, "total_kills_under_odds": None})
                bucket["team_b_odds"] = round(snap.decimal_odds, 3)
        elif _is_two_team_total_kills(snap, fa, fb) and ("<" in sname or "xỉu" in sname or "under" in sname):
            bucket = by_ts.setdefault(ts, {"timestamp": ts, "team_a_odds": None, "team_b_odds": None, "total_kills_line": None, "total_kills_under_odds": None})
            try:
                bucket["total_kills_line"] = float(snap.line) if snap.line else None
            except ValueError:
                pass
            bucket["total_kills_under_odds"] = round(snap.decimal_odds, 3)
    points = list(by_ts.values())
    if len(points) > 50:
        return [points[0], *points[-49:]]
    return points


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
