"""Match result synchronization service for started/completed matches (zero AI calls)."""
from __future__ import annotations

import asyncio
import importlib
import inspect
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import desc, select

from backend.autobet.settlement import settle_match_pending_bets
from backend.config import get_config_store
from backend.db.engine import get_session
from backend.db.models import AutoBetDecisionRecord, MatchRecord
from backend.db.repository import archive_match_predictions
from backend.providers.raybet.results import (
    clean_selection_id,
    compute_played_rounds,
    parse_round_number,
)

MATCH_RESULT_SYNC_INTERVAL_MINUTES = 10
MATCH_RESULT_LOOKBACK_DAYS = 7
MATCH_RESULT_PER_MATCH_COOLDOWN_MINUTES = 10
MATCH_RESULT_BATCH_LIMIT = 20

_VN_TZ = timezone(timedelta(hours=7))
_SYNC_LOCK: asyncio.Lock | None = None


def _get_sync_lock() -> asyncio.Lock:
    global _SYNC_LOCK
    if _SYNC_LOCK is None:
        _SYNC_LOCK = asyncio.Lock()
    return _SYNC_LOCK


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _parse_json_dict(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def apply_match_result(
    rec: MatchRecord,
    payload: dict[str, Any],
    *,
    now: datetime | None = None,
) -> bool:
    """Persist score, round scores, status, and selection outcomes onto MatchRecord."""
    ts = _as_utc(now) or datetime.now(timezone.utc)
    changed = False

    upstream_status = str(payload.get("status") or "").lower()
    if upstream_status in {"finished", "cancelled"} and rec.status != upstream_status:
        rec.status = upstream_status
        changed = True
    elif upstream_status == "started" and rec.status == "pre_match":
        rec.status = "started"
        changed = True

    if payload.get("home_score") is not None:
        new_home = int(payload["home_score"])
        if rec.home_score != new_home:
            rec.home_score = new_home
            changed = True
    if payload.get("away_score") is not None:
        new_away = int(payload["away_score"])
        if rec.away_score != new_away:
            rec.away_score = new_away
            changed = True

    raw_round_scores = payload.get("round_scores")
    if isinstance(raw_round_scores, dict) and raw_round_scores:
        existing_rounds = _parse_json_dict(rec.round_scores_json)
        merged_rounds = {**existing_rounds, **raw_round_scores}
        serialized_rounds = json.dumps(merged_rounds, ensure_ascii=False)
        if serialized_rounds != rec.round_scores_json:
            rec.round_scores_json = serialized_rounds
            changed = True

    incoming_outcomes = payload.get("selection_outcomes")
    if isinstance(incoming_outcomes, dict) and incoming_outcomes:
        existing_outcomes = _parse_json_dict(rec.settlement_results_json)
        for raw_sid, verdict in incoming_outcomes.items():
            sid = clean_selection_id(raw_sid)
            if sid and verdict in {"won", "lost", "void"}:
                if existing_outcomes.get(sid) != verdict:
                    existing_outcomes[sid] = verdict
                    changed = True
        if existing_outcomes:
            rec.settlement_results_json = json.dumps(existing_outcomes, ensure_ascii=False)

    if rec.status == "cancelled":
        existing_outcomes = _parse_json_dict(rec.settlement_results_json)
        try:
            raw_markets = json.loads(rec.raw_markets_json or "[]")
        except Exception:
            raw_markets = []
        for m in raw_markets if isinstance(raw_markets, list) else []:
            for s in m.get("selections") or m.get("odds") or []:
                sid = clean_selection_id(s.get("selection_id") or s.get("id"))
                if sid and sid not in existing_outcomes:
                    existing_outcomes[sid] = "void"
                    changed = True
        if existing_outcomes:
            rec.settlement_results_json = json.dumps(existing_outcomes, ensure_ascii=False)
    elif rec.status == "finished":
        max_played = compute_played_rounds(
            rec.home_score,
            rec.away_score,
            _parse_json_dict(rec.round_scores_json),
        )
        if max_played is not None:
            existing_outcomes = _parse_json_dict(rec.settlement_results_json)
            try:
                raw_markets = json.loads(rec.raw_markets_json or "[]")
            except Exception:
                raw_markets = []
            for m in raw_markets if isinstance(raw_markets, list) else []:
                if not isinstance(m, dict):
                    continue
                round_num = parse_round_number(
                    m.get("round_key") or m.get("round_label") or m.get("round")
                )
                if round_num is None or round_num <= max_played:
                    continue
                for s in m.get("selections") or m.get("odds") or []:
                    if not isinstance(s, dict):
                        continue
                    sid = clean_selection_id(s.get("selection_id") or s.get("id"))
                    if sid and sid not in existing_outcomes:
                        existing_outcomes[sid] = "void"
                        changed = True
            if existing_outcomes:
                rec.settlement_results_json = json.dumps(existing_outcomes, ensure_ascii=False)

    rec.result_synced_at = ts
    if changed:
        rec.updated_at = ts
    return changed


async def _fetch_upstream_results(
    match_ids: list[str], date_hints: dict[str, str]
) -> dict[str, dict[str, Any]]:
    try:
        mod = importlib.import_module("backend.providers.raybet")
        fn = getattr(mod, "fetch_match_results", None)
    except Exception:
        fn = None
    if fn is None:
        return {}

    proxy = get_config_store().effective_proxy()
    try:
        res = fn(match_ids, date_hints=date_hints, proxy_url=proxy)
        data = await res if inspect.isawaitable(res) else (res or {})
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _date_hint(rec: MatchRecord) -> str | None:
    dt = _as_utc(rec.start_time) or _as_utc(rec.updated_at)
    return dt.astimezone(_VN_TZ).strftime("%Y-%m-%d") if dt else None


async def sync_single_match_result(match_id: str) -> dict[str, Any] | None:
    """Sync a single match's score and selection outcomes from Raybet on demand."""
    async with _get_sync_lock():
        async with get_session() as session:
            rec = await session.get(MatchRecord, match_id)
            if rec is None:
                return None
            hints = {rec.match_id: h} if (h := _date_hint(rec)) else {}

        fetched = await _fetch_upstream_results([match_id], hints)
        payload = fetched.get(match_id)

        async with get_session() as session:
            rec = await session.get(MatchRecord, match_id)
            if rec is None:
                return None
            if payload is None:
                return {
                    "ok": False,
                    "updated": False,
                    "status": rec.status,
                    "settled_bets_count": 0,
                    "message": "Chưa lấy được kết quả mới từ Raybet cho trận này.",
                }
            updated = apply_match_result(rec, payload)
            if rec.status != "pre_match":
                await archive_match_predictions(session, rec)
            await session.flush()
            status_labels = {
                "finished": "Đã chốt kết quả trận",
                "cancelled": "Trận đã bị hủy trên Raybet",
                "started": "Trận đang diễn ra / chưa chốt đầy đủ kết quả",
                "pre_match": "Trận vẫn đang ở trạng thái sắp đấu",
            }
            result_info = {
                "ok": True,
                "updated": updated,
                "status": rec.status,
                "home_score": rec.home_score,
                "away_score": rec.away_score,
                "message": status_labels.get(rec.status, "Đã đồng bộ dữ liệu trận"),
            }

    settled_bets = await settle_match_pending_bets(match_id, date_hint=hints.get(match_id))
    return {
        **result_info,
        "settled_bets_count": len(settled_bets),
    }


def _match_needs_decision_sync(
    rec: MatchRecord,
    needed_sids: set[str],
    now: datetime,
) -> bool:
    if rec.status == "cancelled":
        return False
    start_dt = _as_utc(rec.start_time)
    if rec.status == "pre_match":
        return start_dt is not None and start_dt <= now
    if rec.status == "started":
        return start_dt is None or start_dt <= now
    if rec.status == "finished":
        existing = _parse_json_dict(rec.settlement_results_json)
        if not existing:
            return True
        if needed_sids:
            cleaned_keys = {clean_selection_id(k) for k in existing}
            if any(sid not in cleaned_keys for sid in needed_sids):
                return True
        return False
    return False


async def sync_skipped_decision_matches(
    *,
    days: int | None = None,
    now_utc: datetime | None = None,
    max_matches: int = 50,
) -> dict[str, Any]:
    """Sync Raybet scores/selection outcomes for unresolved matches referenced by skipped/blocked Auto-Bet decisions."""
    now = _as_utc(now_utc) or datetime.now(timezone.utc)
    async with _get_sync_lock():
        async with get_session() as session:
            dec_stmt = select(
                AutoBetDecisionRecord.match_id,
                AutoBetDecisionRecord.selection_id,
            ).where(AutoBetDecisionRecord.outcome.in_(("skipped", "blocked")))
            if days is not None and days > 0:
                dec_stmt = dec_stmt.where(
                    AutoBetDecisionRecord.timestamp >= (now - timedelta(days=int(days)))
                )
            dec_rows = (await session.execute(dec_stmt)).all()
            sids_by_match: dict[str, set[str]] = {}
            for mid, raw_sid in dec_rows:
                clean_mid = str(mid or "").strip()
                if not clean_mid:
                    continue
                bucket = sids_by_match.setdefault(clean_mid, set())
                csid = clean_selection_id(raw_sid)
                if csid:
                    bucket.add(csid)

            if not sids_by_match:
                return {
                    "ok": True,
                    "checked": 0,
                    "updated": 0,
                    "finished": 0,
                    "message": "Không có trận đấu nào cần đồng bộ kết quả.",
                }

            m_rows = list(
                (
                    await session.execute(
                        select(MatchRecord)
                        .where(MatchRecord.match_id.in_(list(sids_by_match.keys())))
                        .order_by(desc(MatchRecord.start_time).nullslast(), desc(MatchRecord.updated_at))
                    )
                )
                .scalars()
                .all()
            )

            due: list[MatchRecord] = []
            date_hints: dict[str, str] = {}
            for rec in m_rows:
                if not _match_needs_decision_sync(rec, sids_by_match.get(rec.match_id, set()), now):
                    continue
                due.append(rec)
                if hint := _date_hint(rec):
                    date_hints[rec.match_id] = hint
                if len(due) >= max(1, int(max_matches)):
                    break

        if not due:
            return {
                "ok": True,
                "checked": 0,
                "updated": 0,
                "finished": 0,
                "message": "Tất cả trận đã qua giờ đấu đều đã có kết quả hoặc chưa bắt đầu.",
            }

        due_ids = [r.match_id for r in due]
        fetched = await _fetch_upstream_results(due_ids, date_hints)
        if not fetched:
            return {
                "ok": False,
                "checked": len(due_ids),
                "updated": 0,
                "finished": 0,
                "message": f"Chưa lấy được kết quả mới từ Raybet cho {len(due_ids)} trận.",
            }

        updated_count = 0
        finished_count = 0
        async with get_session() as session:
            rows = list(
                (await session.execute(select(MatchRecord).where(MatchRecord.match_id.in_(due_ids))))
                .scalars()
                .all()
            )
            for rec in rows:
                payload = fetched.get(rec.match_id)
                if not payload:
                    continue
                if apply_match_result(rec, payload, now=now):
                    updated_count += 1
                if rec.status != "pre_match":
                    await archive_match_predictions(session, rec)
                if rec.status in {"finished", "cancelled"}:
                    finished_count += 1
            await session.flush()

        msg = (
            f"Đã kiểm tra {len(due_ids)} trận: cập nhật {updated_count} trận, chốt xong {finished_count} trận."
            if updated_count > 0
            else f"Đã kiểm tra {len(due_ids)} trận nhưng chưa có kết quả chốt mới trên Raybet."
        )
        return {
            "ok": True,
            "checked": len(due_ids),
            "updated": updated_count,
            "finished": finished_count,
            "message": msg,
        }


async def sync_recent_started_matches(
    *,
    now_utc: datetime | None = None,
    lookback_days: int = MATCH_RESULT_LOOKBACK_DAYS,
    cooldown_minutes: int = MATCH_RESULT_PER_MATCH_COOLDOWN_MINUTES,
    max_matches: int = MATCH_RESULT_BATCH_LIMIT,
) -> dict[str, Any]:
    """Background pass that syncs Raybet scores/outcomes for recent started and decision-referenced matches."""
    now = _as_utc(now_utc) or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=max(1, int(lookback_days)))
    cooldown_cutoff = now - timedelta(minutes=max(0, int(cooldown_minutes)))

    async with _get_sync_lock():
        async with get_session() as session:
            stmt = (
                select(MatchRecord)
                .where(MatchRecord.status == "started")
                .order_by(desc(MatchRecord.start_time).nullslast(), desc(MatchRecord.updated_at))
                .limit(max_matches * 3)
            )
            candidates = list((await session.execute(stmt)).scalars().all())
            seen_ids = {r.match_id for r in candidates}

            dec_stmt = (
                select(AutoBetDecisionRecord.match_id, AutoBetDecisionRecord.selection_id)
                .where(
                    AutoBetDecisionRecord.outcome.in_(("skipped", "blocked")),
                    AutoBetDecisionRecord.timestamp >= cutoff,
                )
            )
            dec_sids_by_match: dict[str, set[str]] = {}
            for mid, raw_sid in (await session.execute(dec_stmt)).all():
                clean_mid = str(mid or "").strip()
                if not clean_mid:
                    continue
                bucket = dec_sids_by_match.setdefault(clean_mid, set())
                csid = clean_selection_id(raw_sid)
                if csid:
                    bucket.add(csid)

            extra_ids = [mid for mid in dec_sids_by_match if mid not in seen_ids]
            if extra_ids:
                extra_rows = list(
                    (
                        await session.execute(
                            select(MatchRecord)
                            .where(MatchRecord.match_id.in_(extra_ids))
                            .order_by(desc(MatchRecord.start_time).nullslast(), desc(MatchRecord.updated_at))
                        )
                    )
                    .scalars()
                    .all()
                )
                for rec in extra_rows:
                    if _match_needs_decision_sync(rec, dec_sids_by_match.get(rec.match_id, set()), now):
                        candidates.append(rec)

            due: list[MatchRecord] = []
            date_hints: dict[str, str] = {}
            for rec in candidates:
                ref_dt = _as_utc(rec.start_time) or _as_utc(rec.updated_at)
                if ref_dt is not None and ref_dt < cutoff:
                    continue
                if rec.start_time is not None and _as_utc(rec.start_time) > now:
                    continue
                synced = _as_utc(rec.result_synced_at)
                if synced is not None and synced > cooldown_cutoff:
                    continue
                due.append(rec)
                if hint := _date_hint(rec):
                    date_hints[rec.match_id] = hint
                if len(due) >= max_matches:
                    break

        if not due:
            return {"checked": 0, "updated": 0, "finished": 0}

        due_ids = [r.match_id for r in due]
        fetched = await _fetch_upstream_results(due_ids, date_hints)
        if not fetched:
            return {"checked": len(due_ids), "updated": 0, "finished": 0}

        updated_count = 0
        finished_count = 0
        async with get_session() as session:
            rows = list(
                (await session.execute(select(MatchRecord).where(MatchRecord.match_id.in_(due_ids))))
                .scalars()
                .all()
            )
            for rec in rows:
                payload = fetched.get(rec.match_id)
                if not payload:
                    continue
                if apply_match_result(rec, payload, now=now):
                    updated_count += 1
                if rec.status != "pre_match":
                    await archive_match_predictions(session, rec)
                if rec.status in {"finished", "cancelled"}:
                    finished_count += 1
            await session.flush()

        return {"checked": len(due_ids), "updated": updated_count, "finished": finished_count}
