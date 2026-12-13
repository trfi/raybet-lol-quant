"""Counterfactual outcome analysis for skipped and blocked Auto-Bet decisions."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.autobet.reasons import (
    REASON_ORDER,
    classify_reason_code,
    extract_metrics_from_reason,
    reason_label,
)
from backend.config import get_settings
from backend.db.models import AutoBetDecisionRecord, BetLedgerRecord, MatchRecord, PredictionRecord
from backend.db.repository import list_auto_bet_decisions_for_analysis
from backend.providers.raybet.results import clean_selection_id
from backend.scheduler.events import format_iso_utc, iso_now

FLAT_STAKE_K = 100.0

_WIN_PROB_BUCKETS: tuple[tuple[str, str, float | None, float | None], ...] = (
    ("lt_50", "< 50%", None, 0.50),
    ("50_55", "50% – 55%", 0.50, 0.55),
    ("55_58", "55% – 58%", 0.55, 0.58),
    ("58_60", "58% – 60%", 0.58, 0.60),
    ("ge_60", "≥ 60%", 0.60, None),
)

_EV_BUCKETS: tuple[tuple[str, str, float | None, float | None], ...] = (
    ("lt_0", "< 0%", None, 0.0),
    ("0_1", "0% đến +1%", 0.0, 1.0),
    ("1_2", "+1% đến +2%", 1.0, 2.0),
    ("2_5", "+2% đến +5%", 2.0, 5.0),
    ("ge_5", "≥ +5%", 5.0, None),
)


@dataclass
class _EvaluatedDecision:
    timestamp: str
    match_id: str
    market_id: str
    selection_id: str
    match_name: str
    match_status: str
    match_start_time: datetime | None
    selection_label: str
    tier: str
    odds: float
    kelly_stake_k: float
    effective_stake_k: float
    win_prob: float | None
    ev_pct: float | None
    mode: str
    outcome: str
    reason_code: str
    reason_label: str
    reason_vi: str
    actual_result: str
    hypothetical_profit_k: float | None


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _norm_label(text: str | None) -> str:
    return " ".join(str(text or "").split()).strip().lower()


def _parse_json(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _build_selection_label(round_label: str, market_name: str, selection_name: str) -> str:
    return f"{round_label} • {market_name}: {selection_name}"


def _extract_match_outcomes(rec: MatchRecord) -> dict[str, str]:
    raw = _parse_json(getattr(rec, "settlement_results_json", "{}"), {})
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        if v in {"won", "lost", "void"}:
            clean = clean_selection_id(k)
            if clean:
                out[clean] = str(v)
    return out


def _extract_match_metadata(
    rec: MatchRecord | None,
    active_preds: list[PredictionRecord],
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    by_label: dict[str, dict[str, Any]] = {}
    by_sid: dict[str, dict[str, Any]] = {}

    def _register(
        *,
        round_label: str,
        market_name: str,
        selection_name: str,
        selection_id: str,
        market_id: str = "",
        win_prob: float | None = None,
        ev_pct: float | None = None,
    ) -> None:
        clean_sid = clean_selection_id(selection_id)
        label_key = _norm_label(_build_selection_label(round_label, market_name, selection_name))
        meta = {
            "selection_id": selection_id or clean_sid,
            "clean_sid": clean_sid,
            "market_id": market_id,
            "win_prob": round(float(win_prob), 4) if win_prob is not None else None,
            "ev_pct": round(float(ev_pct), 2) if ev_pct is not None else None,
        }
        if label_key:
            prev = by_label.get(label_key)
            if prev is None:
                by_label[label_key] = dict(meta)
            else:
                for field in ("selection_id", "clean_sid", "market_id"):
                    if not prev.get(field) and meta.get(field):
                        prev[field] = meta[field]
                for field in ("win_prob", "ev_pct"):
                    if prev.get(field) is None and meta.get(field) is not None:
                        prev[field] = meta[field]
        if clean_sid:
            prev_sid = by_sid.get(clean_sid)
            if prev_sid is None:
                by_sid[clean_sid] = dict(meta)
            else:
                if not prev_sid.get("market_id") and meta.get("market_id"):
                    prev_sid["market_id"] = meta["market_id"]
                for field in ("win_prob", "ev_pct"):
                    if prev_sid.get(field) is None and meta.get(field) is not None:
                        prev_sid[field] = meta[field]

    for p in active_preds:
        _register(
            round_label=p.round_label or "Toàn trận",
            market_name=p.market_name_vi or "",
            selection_name=p.selection_name_vi or "",
            selection_id=p.selection_id or "",
            market_id=p.market_id or "",
            win_prob=p.win_prob,
            ev_pct=p.ev_pct,
        )

    if rec is not None:
        archived = _parse_json(getattr(rec, "archived_predictions_json", "[]"), [])
        if isinstance(archived, list):
            for p in archived:
                if not isinstance(p, dict):
                    continue
                _register(
                    round_label=str(p.get("round_label") or "Toàn trận"),
                    market_name=str(p.get("market_name_vi") or p.get("market_name") or ""),
                    selection_name=str(p.get("selection_name_vi") or p.get("selection_name") or ""),
                    selection_id=str(p.get("selection_id") or ""),
                    market_id=str(p.get("market_id") or ""),
                    win_prob=p.get("win_prob"),
                    ev_pct=p.get("ev_pct"),
                )

        raw_markets = _parse_json(getattr(rec, "raw_markets_json", "[]"), [])
        if isinstance(raw_markets, list):
            for m in raw_markets:
                if not isinstance(m, dict):
                    continue
                rlbl = str(m.get("round_label") or m.get("round") or "Toàn trận")
                mname = str(m.get("market_name_vi") or m.get("name") or "")
                mid = str(m.get("market_id") or m.get("id") or "")
                for s in m.get("selections") or m.get("odds") or []:
                    if not isinstance(s, dict):
                        continue
                    sid = str(s.get("selection_id") or s.get("id") or "")
                    sname = str(s.get("name_vi") or s.get("name") or "")
                    _register(
                        round_label=rlbl,
                        market_name=mname,
                        selection_name=sname,
                        selection_id=sid,
                        market_id=mid,
                    )

    return by_label, by_sid


def _aggregate_group(items: list[_EvaluatedDecision]) -> dict[str, Any]:
    won = sum(1 for x in items if x.actual_result == "won")
    lost = sum(1 for x in items if x.actual_result == "lost")
    void = sum(1 for x in items if x.actual_result == "void")
    pending = sum(1 for x in items if x.actual_result == "pending")
    decided = won + lost
    settled = decided + void
    decided_staked = sum(x.effective_stake_k for x in items if x.actual_result in {"won", "lost"})
    profit = sum(float(x.hypothetical_profit_k or 0.0) for x in items if x.actual_result in {"won", "lost", "void"})
    return {
        "total": len(items),
        "settled": settled,
        "decided": decided,
        "pending": pending,
        "won": won,
        "lost": lost,
        "void": void,
        "hit_rate": round(won / decided, 4) if decided > 0 else None,
        "staked_k": round(decided_staked, 2),
        "profit_k": round(profit, 2),
        "roi_pct": round((profit / decided_staked) * 100.0, 2) if decided_staked > 0 else None,
    }


def _match_bucket(val: float, low: float | None, high: float | None) -> bool:
    if low is not None and val < low - 1e-9:
        return False
    if high is not None and val >= high - 1e-9:
        return False
    return True


def _build_threshold_buckets(
    items: list[_EvaluatedDecision],
    *,
    specs: tuple[tuple[str, str, float | None, float | None], ...],
    value_fn: Any,
    threshold: float,
) -> list[dict[str, Any]]:
    grouped: dict[str, list[_EvaluatedDecision]] = {k: [] for k, _, _, _ in specs}
    for item in items:
        val = value_fn(item)
        if val is None:
            continue
        for key, _, low, high in specs:
            if _match_bucket(float(val), low, high):
                grouped[key].append(item)
                break

    out: list[dict[str, Any]] = []
    for key, label, low, high in specs:
        agg = _aggregate_group(grouped[key])
        strictly_below = high is not None and high <= threshold + 1e-9
        crosses = (
            low is not None
            and high is not None
            and low < threshold - 1e-9
            and threshold < high - 1e-9
        )
        out.append({
            "key": key,
            "label": label,
            "below_threshold": strictly_below or crosses,
            "crosses_threshold": crosses,
            **agg,
        })
    return out


def _serialize_item(item: _EvaluatedDecision) -> dict[str, Any]:
    return {
        "timestamp": item.timestamp,
        "match_id": item.match_id,
        "selection_id": item.selection_id,
        "match_name": item.match_name,
        "match_status": item.match_status,
        "selection_label": item.selection_label,
        "tier": item.tier,
        "odds": item.odds,
        "kelly_stake_k": item.kelly_stake_k,
        "effective_stake_k": item.effective_stake_k,
        "win_prob": item.win_prob,
        "ev_pct": item.ev_pct,
        "mode": item.mode,
        "outcome": item.outcome,
        "reason_code": item.reason_code,
        "reason_label": item.reason_label,
        "reason_vi": item.reason_vi,
        "actual_result": item.actual_result,
        "hypothetical_profit_k": item.hypothetical_profit_k,
    }


async def analyze_skipped_decisions(
    session: AsyncSession,
    *,
    days: int | None = None,
    mode: str = "all",
    stake_mode: str = "kelly",
    reason_code: str = "all",
    result: str = "all",
    page: int = 1,
    page_size: int = 25,
    flat_stake_k: float = FLAT_STAKE_K,
) -> dict[str, Any]:
    norm_mode = (mode or "all").strip().lower()
    if norm_mode not in {"all", "dry_run", "live"}:
        norm_mode = "all"

    norm_stake_mode = (stake_mode or "kelly").strip().lower()
    if norm_stake_mode not in {"kelly", "flat"}:
        norm_stake_mode = "kelly"

    norm_reason = (reason_code or "all").strip().lower()
    if norm_reason != "all" and norm_reason not in set(REASON_ORDER):
        norm_reason = "all"

    norm_result = (result or "all").strip().lower()
    if norm_result not in {"all", "settled", "won", "lost", "void", "pending"}:
        norm_result = "all"

    raw_rows = await list_auto_bet_decisions_for_analysis(
        session,
        days=days,
        mode=None if norm_mode == "all" else norm_mode,
    )
    candidate_rows = [r for r in raw_rows if r.outcome in {"skipped", "blocked"}]
    match_ids = sorted({r.match_id for r in candidate_rows if r.match_id})

    matches_by_id: dict[str, MatchRecord] = {}
    preds_by_match: dict[str, list[PredictionRecord]] = defaultdict(list)
    placed_sids: set[tuple[str, str, str]] = set()
    placed_markets: set[tuple[str, str, str]] = set()
    placed_labels: set[tuple[str, str, str]] = set()

    if match_ids:
        m_rows = (
            await session.execute(select(MatchRecord).where(MatchRecord.match_id.in_(match_ids)))
        ).scalars().all()
        matches_by_id = {m.match_id: m for m in m_rows}

        p_rows = (
            await session.execute(select(PredictionRecord).where(PredictionRecord.match_id.in_(match_ids)))
        ).scalars().all()
        for p in p_rows:
            preds_by_match[p.match_id].append(p)

        bet_stmt = select(BetLedgerRecord).where(
            BetLedgerRecord.match_id.in_(match_ids),
            BetLedgerRecord.status != "cancelled",
        )
        if norm_mode != "all":
            bet_stmt = bet_stmt.where(BetLedgerRecord.mode == norm_mode)
        for bet in (await session.execute(bet_stmt)).scalars().all():
            b_mode = str(bet.mode or "dry_run").strip().lower()
            clean_sid = clean_selection_id(bet.selection_id)
            if clean_sid:
                placed_sids.add((bet.match_id, clean_sid, b_mode))
            if bet.market_id:
                placed_markets.add((bet.match_id, str(bet.market_id), b_mode))
            lbl = _norm_label(
                _build_selection_label(bet.round_label or "Toàn trận", bet.market_name_vi or "", bet.selection_name_vi or "")
            )
            if lbl:
                placed_labels.add((bet.match_id, lbl, b_mode))

        placed_dec_stmt = select(AutoBetDecisionRecord).where(
            AutoBetDecisionRecord.match_id.in_(match_ids),
            AutoBetDecisionRecord.outcome == "placed",
        )
        if norm_mode != "all":
            placed_dec_stmt = placed_dec_stmt.where(AutoBetDecisionRecord.mode == norm_mode)
        for dec in (await session.execute(placed_dec_stmt)).scalars().all():
            d_mode = str(dec.mode or "dry_run").strip().lower()
            clean_sid = clean_selection_id(getattr(dec, "selection_id", ""))
            if clean_sid:
                placed_sids.add((dec.match_id, clean_sid, d_mode))
            mid = str(getattr(dec, "market_id", "") or "")
            if mid:
                placed_markets.add((dec.match_id, mid, d_mode))
            lbl = _norm_label(dec.selection_label)
            if lbl:
                placed_labels.add((dec.match_id, lbl, d_mode))

    outcomes_by_match: dict[str, dict[str, str]] = {}
    meta_by_match: dict[str, tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]] = {}
    for mid in match_ids:
        m_rec = matches_by_id.get(mid)
        outcomes_by_match[mid] = _extract_match_outcomes(m_rec) if m_rec is not None else {}
        meta_by_match[mid] = _extract_match_metadata(m_rec, preds_by_match.get(mid, []))

    seen_keys: set[tuple[str, str, str]] = set()
    evaluated: list[_EvaluatedDecision] = []
    now_utc = datetime.now(timezone.utc)
    unresolved_match_ids: set[str] = set()

    for rec in candidate_rows:
        r_code = classify_reason_code(
            rec.reason_vi,
            outcome=rec.outcome,
            explicit_code=getattr(rec, "reason_code", ""),
        )
        if r_code == "duplicate":
            continue

        rec_mode = str(rec.mode or "dry_run").strip().lower()
        norm_lbl = _norm_label(rec.selection_label)
        by_label, by_sid = meta_by_match.get(rec.match_id, ({}, {}))

        raw_sid = str(getattr(rec, "selection_id", "") or "")
        clean_sid = clean_selection_id(raw_sid)
        meta = by_sid.get(clean_sid) if clean_sid else None
        if meta is None and norm_lbl:
            meta = by_label.get(norm_lbl)
        if not clean_sid and meta:
            clean_sid = str(meta.get("clean_sid") or "")
            raw_sid = str(meta.get("selection_id") or clean_sid)

        market_id = str(getattr(rec, "market_id", "") or (meta.get("market_id") if meta else "") or "")

        if (
            (clean_sid and (rec.match_id, clean_sid, rec_mode) in placed_sids)
            or (market_id and (rec.match_id, market_id, rec_mode) in placed_markets)
            or (norm_lbl and (rec.match_id, norm_lbl, rec_mode) in placed_labels)
        ):
            continue

        dedup_key = (rec.match_id, clean_sid or norm_lbl, rec_mode)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        win_prob = getattr(rec, "win_prob", None)
        ev_pct = getattr(rec, "ev_pct", None)
        if win_prob is None and meta is not None:
            win_prob = meta.get("win_prob")
        if ev_pct is None and meta is not None:
            ev_pct = meta.get("ev_pct")
        if win_prob is None or ev_pct is None:
            parsed_wp, parsed_ev = extract_metrics_from_reason(rec.reason_vi)
            if win_prob is None:
                win_prob = parsed_wp
            if ev_pct is None:
                ev_pct = parsed_ev

        m_rec = matches_by_id.get(rec.match_id)
        match_status = str(m_rec.status) if m_rec is not None else "unknown"
        match_start = _as_utc(m_rec.start_time) if m_rec is not None else None

        match_outcomes = outcomes_by_match.get(rec.match_id, {})
        actual = match_outcomes.get(clean_sid) if clean_sid else None
        if actual is None and match_status == "cancelled":
            actual = "void"
        if actual is None:
            actual = "pending"
            if rec.match_id and (
                match_status in {"started", "finished"}
                or (match_start is not None and match_start <= now_utc)
            ):
                unresolved_match_ids.add(rec.match_id)

        odds = round(float(rec.odds or 1.0), 3)
        kelly_stake = round(float(rec.stake_k or 0.0), 1)
        eff_stake = round(float(flat_stake_k), 1) if norm_stake_mode == "flat" else kelly_stake
        if actual == "won":
            hypo_profit: float | None = round(eff_stake * (odds - 1.0), 2)
        elif actual == "lost":
            hypo_profit = round(-eff_stake, 2)
        elif actual == "void":
            hypo_profit = 0.0
        else:
            hypo_profit = None

        evaluated.append(
            _EvaluatedDecision(
                timestamp=format_iso_utc(rec.timestamp) or iso_now(),
                match_id=rec.match_id,
                market_id=market_id,
                selection_id=raw_sid,
                match_name=rec.match_name,
                match_status=match_status,
                match_start_time=match_start,
                selection_label=rec.selection_label,
                tier=rec.tier,
                odds=odds,
                kelly_stake_k=kelly_stake,
                effective_stake_k=eff_stake,
                win_prob=round(float(win_prob), 4) if win_prob is not None else None,
                ev_pct=round(float(ev_pct), 2) if ev_pct is not None else None,
                mode=rec_mode,
                outcome=rec.outcome,
                reason_code=r_code,
                reason_label=reason_label(r_code),
                reason_vi=rec.reason_vi,
                actual_result=actual,
                hypothetical_profit_k=hypo_profit,
            )
        )

    cfg = get_settings()
    global_agg = _aggregate_group(evaluated)
    avg_odds = round(sum(x.odds for x in evaluated) / len(evaluated), 3) if evaluated else 0.0
    summary = {
        "total_decisions": global_agg["total"],
        "settled_count": global_agg["settled"],
        "decided_count": global_agg["decided"],
        "pending_count": global_agg["pending"],
        "won_count": global_agg["won"],
        "lost_count": global_agg["lost"],
        "void_count": global_agg["void"],
        "hit_rate": global_agg["hit_rate"],
        "total_staked_k": global_agg["staked_k"],
        "net_profit_k": global_agg["profit_k"],
        "roi_pct": global_agg["roi_pct"],
        "avg_odds": avg_odds,
        "unresolved_matches_count": len(unresolved_match_ids),
    }

    by_reason_map: dict[str, list[_EvaluatedDecision]] = defaultdict(list)
    for item in evaluated:
        by_reason_map[item.reason_code].append(item)
    by_reason: list[dict[str, Any]] = []
    for code in REASON_ORDER:
        grp = by_reason_map.get(code)
        if not grp:
            continue
        by_reason.append({
            "reason_code": code,
            "label": reason_label(code),
            **_aggregate_group(grp),
        })

    win_prob_buckets = _build_threshold_buckets(
        evaluated,
        specs=_WIN_PROB_BUCKETS,
        value_fn=lambda x: x.win_prob,
        threshold=float(cfg.auto_bet_min_win_prob),
    )
    ev_buckets = _build_threshold_buckets(
        evaluated,
        specs=_EV_BUCKETS,
        value_fn=lambda x: x.ev_pct,
        threshold=float(cfg.auto_bet_min_ev_pct),
    )

    reason_filtered = (
        evaluated if norm_reason == "all" else [x for x in evaluated if x.reason_code == norm_reason]
    )
    result_counts = {
        "all": len(reason_filtered),
        "settled": sum(1 for x in reason_filtered if x.actual_result in {"won", "lost", "void"}),
        "won": sum(1 for x in reason_filtered if x.actual_result == "won"),
        "lost": sum(1 for x in reason_filtered if x.actual_result == "lost"),
        "void": sum(1 for x in reason_filtered if x.actual_result == "void"),
        "pending": sum(1 for x in reason_filtered if x.actual_result == "pending"),
    }

    if norm_result == "all":
        final_rows = reason_filtered
    elif norm_result == "settled":
        final_rows = [x for x in reason_filtered if x.actual_result in {"won", "lost", "void"}]
    else:
        final_rows = [x for x in reason_filtered if x.actual_result == norm_result]

    total_filtered = len(final_rows)
    safe_page_size = max(1, min(100, int(page_size)))
    total_pages = max(1, math.ceil(total_filtered / safe_page_size))
    safe_page = max(1, min(int(page), total_pages))
    start_idx = (safe_page - 1) * safe_page_size
    page_items = [_serialize_item(x) for x in final_rows[start_idx : start_idx + safe_page_size]]

    return {
        "filters": {
            "days": "all" if days is None else str(days),
            "mode": norm_mode,
            "stake_mode": norm_stake_mode,
            "flat_stake_k": round(float(flat_stake_k), 1),
            "reason": norm_reason,
            "result": norm_result,
        },
        "thresholds": {
            "min_win_prob": round(float(cfg.auto_bet_min_win_prob), 4),
            "min_ev_pct": round(float(cfg.auto_bet_min_ev_pct), 2),
            "min_reliability": round(float(cfg.auto_bet_min_reliability), 3),
            "allowed_tiers": list(cfg.auto_bet_allowed_tiers),
            "time_window_min_mins": int(getattr(cfg, "auto_bet_min_mins_before_start", 0)),
            "time_window_max_hours": float(getattr(cfg, "auto_bet_max_hours_before_start", 0.0)),
        },
        "summary": summary,
        "by_reason": by_reason,
        "win_prob_buckets": win_prob_buckets,
        "ev_buckets": ev_buckets,
        "result_counts": result_counts,
        "page": safe_page,
        "page_size": safe_page_size,
        "total": total_filtered,
        "total_pages": total_pages,
        "items": page_items,
    }
