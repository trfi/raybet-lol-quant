"""Match and market normalization helpers for the pre-match pipeline."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def obj_to_dict(obj: Any) -> dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if hasattr(obj, "__dict__"):
        return dict(obj.__dict__)
    return {}


def extract_match_fields(raw_match: Any) -> dict[str, Any]:
    d = obj_to_dict(raw_match)
    match_id = str(d.get("match_id") or d.get("id") or "")
    team_a = d.get("team_home") or d.get("team_a") or d.get("home_team") or ""
    team_b = d.get("team_away") or d.get("team_b") or d.get("away_team") or ""
    if isinstance(team_a, dict):
        team_a = team_a.get("name", "")
    if isinstance(team_b, dict):
        team_b = team_b.get("name", "")
    markets = d.get("markets") or d.get("raw_markets") or []
    start_time = d.get("start_time")
    if isinstance(start_time, str):
        try:
            start_time = datetime.fromisoformat(start_time.replace("Z", "+00:00"))
        except Exception:
            start_time = None
    elif isinstance(start_time, (int, float)) and start_time > 0:
        ts = start_time / 1000.0 if start_time > 1e12 else start_time
        start_time = datetime.fromtimestamp(ts, tz=timezone.utc)
    if isinstance(start_time, datetime):
        start_time = (
            start_time.astimezone(timezone.utc)
            if start_time.tzinfo is not None
            else start_time.replace(tzinfo=timezone.utc)
        )

    bo_fmt_str = str(d.get("bo_format") or "").strip().upper()
    bo_val = d.get("bo_type")
    if bo_fmt_str == "OUTRIGHT" or bo_val == 0 or str(bo_val).strip() == "0":
        bo_int = 0
    else:
        bo_raw = bo_val if bo_val is not None else (d.get("bo") if d.get("bo") is not None else (d.get("bo_format") or 3))
        if isinstance(bo_raw, str):
            bo_up = bo_raw.strip().upper()
            if bo_up == "OUTRIGHT":
                bo_int = 0
            else:
                digits = "".join(ch for ch in bo_up if ch.isdigit())
                bo_int = int(digits) if digits else 3
        else:
            bo_int = int(bo_raw)

    return {
        "match_id": match_id,
        "tournament_id": str(d.get("tournament_id") or ""),
        "tournament_name": str(d.get("tournament_name") or d.get("tournament") or ""),
        "bo_type": bo_int,
        "status": str(d.get("status") or "pre_match"),
        "start_time": start_time,
        "team_home": str(team_a),
        "team_away": str(team_b),
        "team_home_logo": str(d.get("team_home_logo") or d.get("home_logo") or ""),
        "team_away_logo": str(d.get("team_away_logo") or d.get("away_logo") or ""),
        "market_count": len(markets),
        "raw_markets": [obj_to_dict(m) for m in markets],
    }


def extract_historical_api_payload(hist_ctx: Any) -> tuple[dict[str, Any], float, bool]:
    if hist_ctx is None:
        return {}, 0.0, True
    if hasattr(hist_ctx, "to_api_historical_stats"):
        api_stats = dict(hist_ctx.to_api_historical_stats() or {})
        rel = float(getattr(hist_ctx, "data_reliability", api_stats.get("data_reliability", 0.0)))
        low = bool(getattr(hist_ctx, "is_low_data_warning", rel < 0.4))
        ta = getattr(hist_ctx, "team_a", None)
        tb = getattr(hist_ctx, "team_b", None)
        if ta is not None:
            api_stats["team_a"] = obj_to_dict(ta)
        if tb is not None:
            api_stats["team_b"] = obj_to_dict(tb)
        for key in ("prop_reliability", "tournament_meta", "champion_meta"):
            val = getattr(hist_ctx, key, None)
            if val is not None and api_stats.get(key) is None:
                api_stats[key] = (
                    val if isinstance(val, (int, float, str, bool, list, dict)) else obj_to_dict(val)
                )
        return api_stats, rel, low
    d = dict(obj_to_dict(hist_ctx))
    rel = float(d.get("data_reliability", 0.0))
    return d, rel, bool(d.get("is_low_data_warning", rel < 0.4))


def build_snapshots(match_id: str, raw_markets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    snaps: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    for m in raw_markets:
        m_id = str(m.get("market_id") or m.get("id") or "")
        round_lbl = str(m.get("round_label") or m.get("round") or "Toàn trận")
        m_name = str(m.get("market_name_vi") or m.get("name") or "")
        m_cat = str(m.get("market_category") or "main")
        for sel in m.get("selections") or m.get("odds") or []:
            sd = obj_to_dict(sel)
            odds_val = float(sd.get("decimal_odds") or sd.get("odds") or 1.0)
            if odds_val <= 1.0:
                continue
            snaps.append({
                "match_id": match_id,
                "market_id": m_id,
                "selection_id": str(sd.get("selection_id") or sd.get("id") or ""),
                "round_label": round_lbl,
                "market_name": m_name,
                "market_category": m_cat,
                "selection_name": str(sd.get("name_vi") or sd.get("name") or ""),
                "line": str(sd.get("line") if sd.get("line") is not None else ""),
                "decimal_odds": odds_val,
                "implied_prob_devig": float(sd.get("implied_prob_devig") or (1.0 / odds_val)),
                "overround": float(m.get("overround_pct") or 0.0),
                "captured_at": now,
            })
    return snaps
