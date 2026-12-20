"""Strictly read-only VPS metrics collector for Raybet Daily Quant & Ops Review.

Reads ONLY RAYBET_VPS_URL and RAYBET_VPS_PASSWORD from environment or repo-root .env,
authenticates in memory without printing secrets, and outputs a compact JSON snapshot to stdout.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
from typing import Any
from urllib.parse import urlparse

import httpx

ENV_PATH = Path(__file__).resolve().parents[1] / ".env"
VN_TZ = timezone(timedelta(hours=7))
COMPACT_BET_KEYS = (
    "bet_id", "mode", "source", "status", "tier", "match_label", "tournament",
    "round_label", "market_type", "market_category", "market_name_vi", "selection_name_vi",
    "stake_k", "executed_odds", "profit_k", "clv_pct", "win_prob_at_bet", "placed_at", "settled_at",
)


def _load_vps_env() -> tuple[str, str]:
    url = os.getenv("RAYBET_VPS_URL", "").strip()
    pwd = os.getenv("RAYBET_VPS_PASSWORD", "").strip()
    if (not url or not pwd) and ENV_PATH.exists():
        for raw_line in ENV_PATH.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k == "RAYBET_VPS_URL" and not url:
                url = v
            elif k == "RAYBET_VPS_PASSWORD" and not pwd:
                pwd = v
    return url.rstrip("/"), pwd


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _summarize_window(items: list[dict[str, Any]], cutoff: datetime) -> dict[str, Any]:
    window = [
        b for b in items
        if b.get("status") != "cancelled"
        and (dt := _parse_iso(b.get("settled_at") or b.get("placed_at"))) is not None
        and dt >= cutoff
    ]
    won = sum(1 for b in window if b.get("status") == "won")
    lost = sum(1 for b in window if b.get("status") == "lost")
    pending = sum(1 for b in window if b.get("status") == "pending")
    decided = won + lost
    staked = sum(float(b.get("stake_k") or 0.0) for b in window if b.get("status") in {"won", "lost"})
    profit = sum(float(b.get("profit_k") or 0.0) for b in window if b.get("status") in {"won", "lost"})
    clvs = [float(b["clv_pct"]) for b in window if b.get("clv_pct") is not None]
    return {
        "total": len(window), "decided": decided, "won": won, "lost": lost, "pending": pending,
        "hit_rate": round(won / decided, 4) if decided > 0 else None,
        "staked_k": round(staked, 2), "profit_k": round(profit, 2),
        "roi_pct": round((profit / staked) * 100.0, 2) if staked > 0 else None,
        "avg_clv_pct": round(sum(clvs) / len(clvs), 2) if clvs else None, "clv_samples": len(clvs),
    }


def _safe_get(client: httpx.Client, path: str, headers: dict[str, str]) -> dict[str, Any]:
    try:
        resp = client.get(path, headers=headers)
        if resp.status_code == 200:
            data = resp.json()
            return data if isinstance(data, dict) else {"items": data}
        return {"_error": f"HTTP {resp.status_code}"}
    except Exception as exc:
        return {"_error": f"{type(exc).__name__}"}


def _pick_sample_match_ids(
    match_items: list[dict[str, Any]],
    diag: dict[str, Any],
    bets_items: list[dict[str, Any]] | None = None,
) -> list[str]:
    priority_ids: list[str] = []
    wire = ((diag.get("raybet_schema_discovery") or {}).get("exotic_and_outright_wire_samples") or [])
    cold = ((diag.get("active_meta_radar") or {}).get("cold_start_matches") or [])
    for item in [*wire, *cold]:
        mid = str((item or {}).get("match_id") or "")
        if mid and mid not in priority_ids:
            priority_ids.append(mid)

    def _ts(raw: str | None) -> float:
        dt = _parse_iso(raw)
        return dt.timestamp() if dt is not None else 0.0

    def _is_active(m: dict[str, Any]) -> bool:
        return str(m.get("status") or "").strip().lower() in {"pre_match", "live", "started"}

    def _needs_meta_focus(m: dict[str, Any]) -> bool:
        return str(m.get("bo_format") or "").upper() == "OUTRIGHT" or bool(m.get("is_low_data_warning")) or not m.get("tournament_patch")

    active_matches = [m for m in match_items if _is_active(m)]
    active_matches.sort(
        key=lambda m: (
            0 if _needs_meta_focus(m) else 1,
            _ts(m.get("start_time")) or float("inf"),
            -int(m.get("signal_count") or 0),
        )
    )
    for m in active_matches:
        mid = str(m.get("match_id") or "")
        if mid and mid not in priority_ids:
            priority_ids.append(mid)

    by_id = {str(m.get("match_id") or ""): m for m in match_items if m.get("match_id")}
    recent_bet_matches: dict[str, float] = {}
    for b in bets_items or []:
        if str(b.get("status") or "").lower() == "cancelled":
            continue
        mid = str(b.get("match_id") or "")
        if not mid or mid not in by_id:
            continue
        ts = _ts(b.get("placed_at") or b.get("settled_at"))
        if ts >= recent_bet_matches.get(mid, -1.0):
            recent_bet_matches[mid] = ts
    for mid, _ in sorted(
        recent_bet_matches.items(),
        key=lambda kv: (kv[1], _ts(by_id[kv[0]].get("start_time"))),
        reverse=True,
    ):
        if mid not in priority_ids:
            priority_ids.append(mid)

    rest = [m for m in match_items if not _is_active(m)]
    rest.sort(key=lambda m: (_ts(m.get("start_time")), int(m.get("signal_count") or 0)), reverse=True)
    for m in rest:
        mid = str(m.get("match_id") or "")
        if mid and mid not in priority_ids:
            priority_ids.append(mid)
    return priority_ids[:6]


def _extract_match_meta_sample(detail: dict[str, Any]) -> dict[str, Any]:
    m = detail.get("match") or {}
    hs = detail.get("historical_stats") or {}
    tc = hs.get("team_comparison") or {}
    cm = hs.get("champion_meta") or {}
    slim_team = lambda d: {
        k: d.get(k) for k in (
            "patch_version", "patch_games_count", "in_tournament_games", "region_code",
            "global_elo", "global_rd", "global_games_rated",
            "win_rate_ahead_15", "comeback_rate_behind_15", "avg_gd15",
            "first_herald_rate", "avg_turret_plates", "avg_void_grubs",
            "avg_inhibitors_for", "avg_elemental_drakes", "avg_elders",
            "champion_pool_depth", "early_agency_score", "rest_hours", "maps_played_last_72h",
        ) if isinstance(d, dict) and k in d
    }
    return {
        "match_id": m.get("match_id"), "tournament": m.get("tournament"), "bo_format": m.get("bo_format"),
        "team_a": (m.get("team_a") or {}).get("name"), "team_b": (m.get("team_b") or {}).get("name"),
        "main_reliability": hs.get("data_reliability"), "prop_reliability": hs.get("prop_reliability"),
        "tournament_meta": hs.get("tournament_meta"),
        "champion_meta_summary": {
            "sample_games": cm.get("sample_games"),
            "unique_champions_picked": cm.get("unique_champions_picked"),
            "top_picks_3": (cm.get("top_picks") or [])[:3],
            "top_bans_3": (cm.get("top_bans") or [])[:3],
        } if cm else None,
        "lane_diff_at_15": hs.get("lane_diff_at_15") or None,
        "team_readiness": {"team_a": slim_team(tc.get("team_a")), "team_b": slim_team(tc.get("team_b"))},
        "warnings": (hs.get("warnings") or [])[:6],
    }


def main() -> int:
    base_url, password = _load_vps_env()
    if not base_url:
        print(json.dumps({"ok": False, "error": "RAYBET_VPS_URL is not configured in environment or .env"}, ensure_ascii=False))
        return 1
    parsed = urlparse(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        print(json.dumps({"ok": False, "error": "RAYBET_VPS_URL must be a valid http(s) URL"}, ensure_ascii=False))
        return 1

    headers: dict[str, str] = {"Accept": "application/json"}
    now_utc = datetime.now(timezone.utc)
    safe_host = f"{parsed.scheme}://{parsed.netloc}"

    with httpx.Client(base_url=base_url, timeout=22.0, follow_redirects=True) as client:
        auth_status = _safe_get(client, "/api/auth/status", headers)
        if auth_status.get("auth_required") and not auth_status.get("authenticated"):
            if not password:
                print(json.dumps({"ok": False, "host": safe_host, "error": "VPS requires DASHBOARD_PASSWORD but RAYBET_VPS_PASSWORD is empty"}, ensure_ascii=False))
                return 1
            login_resp = client.post("/api/auth/login", json={"password": password})
            if login_resp.status_code != 200 or not (token := str((login_resp.json() or {}).get("token") or "")):
                print(json.dumps({"ok": False, "host": safe_host, "error": f"VPS login failed (HTTP {login_resp.status_code})"}, ensure_ascii=False))
                return 1
            headers["Authorization"] = f"Bearer {token}"

        status = _safe_get(client, "/api/system/status", headers)
        cfg = _safe_get(client, "/api/config", headers)
        autobet = _safe_get(client, "/api/autobet/status", headers)
        bets_all = _safe_get(client, "/api/bets?mode=all&limit=500", headers)
        bets_live = _safe_get(client, "/api/bets?mode=live&limit=500", headers)
        bets_dry = _safe_get(client, "/api/bets?mode=dry_run&limit=500", headers)
        ai_usage = _safe_get(client, "/api/usage/ai", headers)
        matches = _safe_get(client, "/api/matches?status=all", headers)
        signals = _safe_get(client, "/api/signals?min_win_prob=0&min_ev_pct=-100&tiers=S,A,B", headers)
        backtest = _safe_get(client, "/api/backtest/latest", headers)
        diag = _safe_get(client, "/api/diagnostics/daily-review?days=30", headers)

        match_items = matches.get("items") if isinstance(matches.get("items"), list) else []
        all_items = bets_all.get("items") if isinstance(bets_all.get("items"), list) else []
        clean_diag = {} if diag.get("_error") else diag
        sampled_details = []
        for mid in _pick_sample_match_ids(match_items, clean_diag, bets_items=all_items):
            det = _safe_get(client, f"/api/matches/{mid}", headers)
            if not det.get("_error") and det.get("match"):
                sampled_details.append(_extract_match_meta_sample(det))

    live_items = bets_live.get("items") if isinstance(bets_live.get("items"), list) else []
    dry_items = bets_dry.get("items") if isinstance(bets_dry.get("items"), list) else []
    decisions = autobet.get("recent_decisions") if isinstance(autobet.get("recent_decisions"), list) else []

    reasons_low = [str(d.get("reason_vi") or "").lower() for d in decisions]
    guard_triggers = {
        "outright_skip_count": sum(1 for r in reasons_low if "chung cuộc" in r or "outright" in r),
        "low_reliability_skip_count": sum(1 for r in reasons_low if "độ tin cậy" in r),
        "adverse_steam_skip_count": sum(1 for r in reasons_low if "steam" in r),
        "brand_tax_drift_count": sum(1 for r in reasons_low if "brand tax" in r or "đám đông" in r),
        "correlation_haircut_placed_count": sum(1 for r in reasons_low if "co nhẹ kelly" in r),
    }

    low_rel_matches = [
        {
            "match_id": m.get("match_id"), "tournament": m.get("tournament"), "bo_format": m.get("bo_format"),
            "tournament_patch": m.get("tournament_patch"), "tournament_stage": m.get("tournament_stage"),
            "team_a": (m.get("team_a") or {}).get("name"), "team_a_resolved": (m.get("team_a") or {}).get("resolved_name"),
            "team_b": (m.get("team_b") or {}).get("name"), "team_b_resolved": (m.get("team_b") or {}).get("resolved_name"),
            "data_reliability": m.get("data_reliability"), "status": m.get("status"),
        }
        for m in match_items
        if float(m.get("data_reliability") or 0.0) < 0.40 or m.get("is_low_data_warning") or str(m.get("bo_format") or "").upper() == "OUTRIGHT"
    ][:20]

    actionable_unmodeled = clean_diag.get("actionable_unmodeled_markets") if isinstance(clean_diag.get("actionable_unmodeled_markets"), list) else []

    report = {
        "ok": True,
        "collected_at_vn": now_utc.astimezone(VN_TZ).strftime("%Y-%m-%d %H:%M:%S+07:00"),
        "host": safe_host,
        "system_status": status,
        "config_summary": {k: v for k, v in cfg.items() if k not in {"telegram_bot_token", "proxy_url", "proxy_urls", "proxy_pool_status", "oe_api_key"}},
        "autobet": {
            "enabled": autobet.get("enabled"), "mode": autobet.get("mode"), "paused_reason": autobet.get("paused_reason"),
            "today_date_vn": autobet.get("today_date_vn"), "today_auto_bets_count": autobet.get("today_auto_bets_count"),
            "active_locks": autobet.get("active_locks"),
            "guard_triggers_recent": guard_triggers,
            "recent_decision_outcomes": dict(Counter(str(d.get("outcome") or "unknown") for d in decisions)),
            "top_skip_or_block_reasons": [{"reason": r, "count": c} for r, c in Counter(str(d.get("reason_vi") or "") for d in decisions if d.get("outcome") != "placed").most_common(10)],
            "recent_decisions_sample": decisions[:12],
        },
        "ledger": {
            "live_summary": bets_live.get("summary"),
            "dry_run_summary": bets_dry.get("summary"),
            "windows_all": {k: _summarize_window(all_items, now_utc - td) for k, td in (("last_24h", timedelta(hours=24)), ("last_14d", timedelta(days=14)), ("last_30d", timedelta(days=30)))},
            "windows_live": {k: _summarize_window(live_items, now_utc - td) for k, td in (("last_24h", timedelta(hours=24)), ("last_14d", timedelta(days=14)), ("last_30d", timedelta(days=30)))},
            "windows_dry_run": {k: _summarize_window(dry_items, now_utc - td) for k, td in (("last_24h", timedelta(hours=24)), ("last_14d", timedelta(days=14)), ("last_30d", timedelta(days=30)))},
            "breakdowns_live": bets_live.get("breakdowns"),
            "breakdowns_all": bets_all.get("breakdowns"),
            "equity_curve_recent_14": (bets_all.get("equity_curve") or [])[-14:],
            "recent_bets_15": [{k: b.get(k) for k in COMPACT_BET_KEYS if k in b} for b in all_items[:15]],
        },
        "ai_usage": {
            "total_cost_usd": ai_usage.get("total_cost_usd"), "last_24h_cost_usd": ai_usage.get("last_24h_cost_usd"),
            "total_calls": ai_usage.get("total_calls"), "by_provider": ai_usage.get("by_provider"), "by_model": ai_usage.get("by_model"),
        },
        "matches_and_meta": {
            "total_matches_returned": len(match_items),
            "outright_matches_count": sum(1 for m in match_items if str(m.get("bo_format") or "").upper() == "OUTRIGHT"),
            "low_reliability_or_outright_matches": low_rel_matches,
            "sampled_match_details": sampled_details,
            "active_meta_radar": clean_diag.get("active_meta_radar"),
        },
        "raybet_schema_discovery": clean_diag.get("raybet_schema_discovery"),
        "actionable_unmodeled_markets": actionable_unmodeled,
        "settlement_health": clean_diag.get("settlement_health"),
        "quant_family_clv_30d": clean_diag.get("quant_family_clv"),
        "active_signals_count": signals.get("total"),
        "active_signals_top_10": (signals.get("items") or [])[:10],
        "latest_backtest": backtest,
        "pipeline_and_snapshots_24h": {
            "pipeline_runs_24h": clean_diag.get("pipeline_runs_24h"),
            "autobet_decisions_24h": clean_diag.get("autobet_decisions_24h"),
            "market_snapshots_stats": clean_diag.get("market_snapshots_stats"),
            "bets_totals": clean_diag.get("bets_totals"),
        } if clean_diag else None,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
