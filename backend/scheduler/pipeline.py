"""Background pre-match pipeline, steam move checks, bankroll sync, and APScheduler lifecycle manager."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timezone
import json
from typing import Any

from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_EXECUTED, EVENT_JOB_MISSED
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger

from sqlalchemy import select

from backend.config import get_config_store, parse_iso_utc
from backend.db.engine import backup_sqlite_db, get_session
from backend.db.models import BetLedgerRecord, MatchRecord, PipelineRunRecord
from backend.db.repository import (
    add_market_snapshots,
    archive_stale_matches,
    list_bets,
    prune_old_snapshots,
    prune_seen_new_matches,
    replace_match_predictions,
    save_runtime_settings,
    upsert_match,
)
from backend.notifications.telegram import get_telegram_command_poller, get_telegram_notifier
from backend.providers.raybet.socket_listener import get_socket_listener
from backend.scheduler.adapters import (
    check_all_providers_health,
    enrich_match_historical_stats,
    fetch_raybet_prematch_matches,
    run_engine_predictions,
)
from backend.scheduler.events import get_event_bus, iso_now
from backend.scheduler.new_match_watcher import get_new_match_watcher
from backend.scheduler.upcoming_match_resume import (
    UPCOMING_MATCH_WATCH_INTERVAL_MINUTES,
    get_upcoming_match_resume_watcher,
    should_auto_pause_for_no_matches,
)
from backend.scheduler.normalizer import (
    build_snapshots,
    extract_historical_api_payload,
    extract_match_fields,
)
from backend.scheduler.steam_detector import (
    apply_adverse_steam_warnings,
    build_telegram_steam_batch,
    detect_steam_moves,
)

VN_TIMEZONE_NAME = "Asia/Ho_Chi_Minh"
MAX_CONCURRENT_MATCH_ANALYSIS = 3


class PreMatchPipeline:
    def __init__(
        self,
        on_run_finished: Callable[[], Any] | None = None,
        on_auto_paused: Callable[[], Any] | None = None,
    ) -> None:
        self._lock = asyncio.Lock()
        self.bus = get_event_bus()
        self._on_run_finished = on_run_finished
        self._on_auto_paused = on_auto_paused

    async def run_once(
        self, trigger: str = "scheduled", force_refresh_stats: bool = False, include_props: bool = True
    ) -> dict[str, Any]:
        if self._lock.locked():
            return {
                "run_id": self.bus.state.current_run_id or "",
                "status": "already_running",
                "started_at": iso_now(),
                "message": "Chu trình quét đang chạy",
            }
        async with self._lock:
            return await self._execute(trigger, force_refresh_stats, include_props)

    def _emit(self, run_id: str, stage: str, pct: int, msg: str, matches: int, signals: int) -> None:
        self.bus.state.current_stage = stage
        self.bus.state.progress_pct = pct
        self.bus.publish({
            "run_id": run_id,
            "stage": stage,
            "progress_pct": pct,
            "message": msg,
            "matches_found": matches,
            "signals_generated": signals,
        })

    async def _sync_bankroll_if_enabled(self) -> None:
        store = get_config_store()
        cfg = store.settings
        if not bool(getattr(cfg, "auto_sync_bankroll", False)):
            return
        bal = self.bus.state.account_balance_k
        if bal is None or bal <= 0.0:
            return
        floor_k = float(getattr(cfg, "bankroll_min_floor_k", 50.0))
        cap_k = max(floor_k, float(getattr(cfg, "bankroll_max_cap_k", 2000.0)))
        clamped = round(min(max(float(bal), floor_k), cap_k), 2)
        if abs(float(cfg.bankroll_k) - clamped) >= 0.01:
            cfg.bankroll_k = clamped
            async with get_session() as session:
                await save_runtime_settings(session, store.persist_dict())

    async def _maybe_auto_pause_no_match(
        self,
        raw_matches: list[Any],
        rb_health_status: str,
        trigger: str,
    ) -> str | None:
        if trigger == "manual" or rb_health_status != "healthy":
            return None
        store = get_config_store()
        cfg = store.settings
        if not cfg.scheduler_enabled or not bool(getattr(cfg, "scheduler_auto_pause_no_match_enabled", False)):
            return None

        pause_hours = max(0.5, float(getattr(cfg, "scheduler_auto_pause_no_match_hours", 12.0)))
        resume_enabled = bool(getattr(cfg, "scheduler_auto_resume_before_match_enabled", False))
        resume_hours = float(getattr(cfg, "scheduler_auto_resume_before_match_hours", 3.0))
        should_pause, nearest = should_auto_pause_for_no_matches(
            raw_matches,
            pause_hours=pause_hours,
            resume_before_enabled=resume_enabled,
            resume_before_hours=resume_hours,
        )
        if not should_pause:
            return None

        cfg.scheduler_enabled = False
        watcher = get_upcoming_match_resume_watcher()
        watcher.reset_state()
        watcher.set_next_upcoming_preview(nearest)
        async with get_session() as session:
            await save_runtime_settings(session, store.persist_dict())
        if self._on_auto_paused is not None:
            try:
                self._on_auto_paused()
            except Exception:
                pass
        elif _manager is not None:
            try:
                _manager.reschedule()
            except Exception:
                pass
        hours_lbl = f"{pause_hours:g} giờ"
        return f"Tự tạm dừng auto-scan (không có trận trong {hours_lbl} tới)"

    async def _execute(self, trigger: str, force_refresh_stats: bool, include_props: bool) -> dict[str, Any]:
        run_id = f"run_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"
        started_iso = iso_now()
        self.bus.state.running = True
        self.bus.state.current_run_id = run_id
        self._emit(run_id, "scraping_raybet", 10, "Đang quét danh sách trận & kèo LOL từ Raybet", 0, 0)

        async with get_session() as session:
            session.add(PipelineRunRecord(run_id=run_id, trigger=trigger, status="running"))

        total_markets = total_signals = matches_count = 0
        err_msg = ""
        try:
            raw_matches, rb_health = await fetch_raybet_prematch_matches(include_props=include_props)
            self.bus.state.providers["raybet"] = rb_health
            if rb_health.status != "healthy" and (
                "auth" in rb_health.message.lower()
                or "captcha" in rb_health.message.lower()
                or "401" in rb_health.message
                or "token" in rb_health.message.lower()
            ):
                self.bus.state.account_session_valid = False
                await get_telegram_notifier().notify_session_expired(rb_health.message)

            extracted: list[tuple[Any, dict[str, Any]]] = []
            for raw_m in raw_matches:
                mdata = extract_match_fields(raw_m)
                if mdata["match_id"]:
                    extracted.append((raw_m, mdata))

            if rb_health.status == "healthy":
                active_ids = {mdata["match_id"] for _, mdata in extracted}
                async with get_session() as session:
                    await archive_stale_matches(session, active_ids)

            matches_count = len(extracted)
            self.bus.state.matches_found = matches_count
            total_markets = sum(mdata["market_count"] for _, mdata in extracted)
            cfg = get_config_store().settings

            sem = asyncio.Semaphore(MAX_CONCURRENT_MATCH_ANALYSIS)
            db_lock = asyncio.Lock()
            completed = 0
            jev_failed_in_run = False
            jev_succeeded_in_run = False
            llm_failed_in_run = False
            llm_succeeded_in_run = False
            notifier = get_telegram_notifier()

            async def _analyze_and_persist(raw_m: Any, mdata: dict[str, Any]) -> int:
                nonlocal completed, total_signals, jev_failed_in_run, jev_succeeded_in_run, llm_failed_in_run, llm_succeeded_in_run
                match_label = f"{mdata['team_home']} vs {mdata['team_away']}".strip() or mdata["match_id"]
                outright_teams = (
                    list(
                        dict.fromkeys(
                            str(s.get("name_vi") or s.get("name") or s.get("raw_name") or "").strip()
                            for mk in (mdata.get("raw_markets") or [])
                            if isinstance(mk, dict) and str(mk.get("market_type") or "") == "outright_winner"
                            for s in (mk.get("selections") or [])
                            if isinstance(s, dict)
                            and str(s.get("name_vi") or s.get("name") or s.get("raw_name") or "").strip()
                        )
                    )
                    if mdata["bo_type"] == 0
                    else None
                )
                async with sem:
                    hist_ctx, stats_health = await enrich_match_historical_stats(
                        mdata["team_home"],
                        mdata["team_away"],
                        tournament=mdata["tournament_name"],
                        bo_format="OUTRIGHT" if mdata["bo_type"] == 0 else f"BO{mdata['bo_type']}",
                        match_id=mdata["match_id"],
                        force_refresh=force_refresh_stats,
                        outright_teams=outright_teams,
                    )
                    hist_payload, rel, low_warn = extract_historical_api_payload(hist_ctx)
                    mdata["historical_context"] = hist_payload
                    mdata["data_reliability"] = rel
                    mdata["is_showmatch_or_thin"] = low_warn

                    preds, extra, ai_health = await run_engine_predictions(
                        raw_m, hist_ctx, cfg.bankroll_k, cfg.kelly_fraction, cfg.max_single_stake_k
                    )

                if extra.get("kill_distribution") and not mdata["historical_context"].get("kill_distribution"):
                    mdata["historical_context"]["kill_distribution"] = extra["kill_distribution"]
                if extra.get("data_reliability") is not None:
                    mdata["data_reliability"] = float(extra["data_reliability"])
                    mdata["historical_context"]["data_reliability"] = mdata["data_reliability"]
                if extra.get("prop_reliability") is not None:
                    mdata["historical_context"]["prop_reliability"] = float(extra["prop_reliability"])
                if extra.get("is_low_data_warning") is not None:
                    mdata["is_showmatch_or_thin"] = bool(extra["is_low_data_warning"])
                    mdata["historical_context"]["is_low_data_warning"] = mdata["is_showmatch_or_thin"]
                if extra.get("warnings"):
                    existing_w = list(mdata["historical_context"].get("warnings") or [])
                    for w in extra["warnings"]:
                        if w not in existing_w:
                            existing_w.append(w)
                    mdata["historical_context"]["warnings"] = existing_w

                steam_batch = []
                sig_count = 0
                max_snap_age = max(15.0, 1.5 * float(getattr(cfg, "scan_interval_minutes", 5)))
                active_sig_sels = {
                    str(p.get("selection_id") or "")
                    for p in (preds or [])
                    if p.get("tier") in {"S", "A", "B"}
                }
                async with db_lock:
                    self.bus.state.providers["lol_stats"] = stats_health
                    if "jev" in ai_health:
                        jev_h = ai_health["jev"]
                        if jev_h.status == "degraded":
                            jev_failed_in_run = True
                            self.bus.state.providers["jev"] = jev_h
                        elif extra.get("decision_available") is not None:
                            if jev_h.status == "healthy":
                                jev_succeeded_in_run = True
                            self.bus.state.providers["jev"] = jev_h
                        elif not jev_failed_in_run or jev_succeeded_in_run:
                            self.bus.state.providers["jev"] = jev_h
                    if "llm" in ai_health:
                        llm_h = ai_health["llm"]
                        if llm_h.status == "degraded":
                            llm_failed_in_run = True
                            self.bus.state.providers["llm"] = llm_h
                        elif extra.get("llm_attempted") is not False:
                            if llm_h.status == "healthy":
                                llm_succeeded_in_run = True
                            self.bus.state.providers["llm"] = llm_h
                        elif not llm_failed_in_run or llm_succeeded_in_run:
                            self.bus.state.providers["llm"] = llm_h
                    self.bus.state.current_stage = "saving_signals"
                    async with get_session() as session:
                        if extra.get("decision_available") is True:
                            if extra.get("decision_risk") is not None:
                                mdata["historical_context"]["decision_risk"] = extra["decision_risk"]
                            if extra.get("decision_model"):
                                mdata["historical_context"]["decision_model"] = extra["decision_model"]
                            if extra.get("decision_reliability_confidence") is not None or extra.get("decision_market_confidences"):
                                mdata["historical_context"]["decision_shadow"] = {
                                    "reliability_confidence": extra.get("decision_reliability_confidence"),
                                    "market_confidences": extra.get("decision_market_confidences") or {},
                                }
                        else:
                            prev_rec = await session.get(MatchRecord, mdata["match_id"])
                            if prev_rec and prev_rec.historical_context_json:
                                try:
                                    prev_hist = json.loads(prev_rec.historical_context_json)
                                    if isinstance(prev_hist, dict) and isinstance(prev_hist.get("decision_risk"), dict):
                                        mdata["historical_context"]["decision_risk"] = prev_hist["decision_risk"]
                                except Exception:
                                    pass
                        await upsert_match(session, mdata)
                        snaps = build_snapshots(mdata["match_id"], mdata["raw_markets"])
                        if snaps:
                            await add_market_snapshots(session, snaps)
                            await session.flush()
                        steam_alerts = await detect_steam_moves(
                            session,
                            mdata["match_id"],
                            threshold_pct=float(getattr(cfg, "steam_move_threshold_pct", 5.0)),
                            window_min=int(getattr(cfg, "steam_move_window_min", 30)),
                            match_label=match_label,
                            team_a=mdata["team_home"],
                            team_b=mdata["team_away"],
                            max_snapshot_age_min=max_snap_age,
                        )
                        pending_sels: set[str] = set()
                        if steam_alerts:
                            p_rows = (
                                await session.execute(
                                    select(BetLedgerRecord.selection_id).where(
                                        BetLedgerRecord.match_id == mdata["match_id"],
                                        BetLedgerRecord.status == "pending",
                                    )
                                )
                            ).scalars().all()
                            pending_sels = {str(s) for s in p_rows if s}
                        steam_batch = build_telegram_steam_batch(
                            steam_alerts,
                            data_reliability=float(mdata.get("data_reliability") or 0.0),
                            active_signal_sel_ids=active_sig_sels,
                            pending_bet_sel_ids=pending_sels,
                        )
                        if preds:
                            apply_adverse_steam_warnings(
                                preds,
                                mdata["match_id"],
                                team_a=mdata["team_home"],
                                team_b=mdata["team_away"],
                            )
                            await replace_match_predictions(session, mdata["match_id"], preds)
                            sig_count = sum(1 for p in preds if p.get("tier") in {"S", "A", "B"})

                    completed += 1
                    total_signals += sig_count
                    pct = 20 + int((completed / max(matches_count, 1)) * 70)
                    self._emit(
                        run_id,
                        "running_quant_jev_llm",
                        min(92, pct),
                        f"Đã phân tích ({completed}/{matches_count}): {match_label}",
                        matches_count,
                        total_signals,
                    )

                if steam_batch:
                    await notifier.notify_match_steam_batch(
                        match_id=mdata["match_id"],
                        match_label=match_label,
                        items=steam_batch,
                    )
                return sig_count

            if extracted:
                self._emit(
                    run_id,
                    "fetching_lol_stats",
                    20,
                    f"Đang tải lịch sử LOL & phân tích Quant/Jev/LLM cho {matches_count} trận",
                    matches_count,
                    0,
                )
                await asyncio.gather(*(_analyze_and_persist(raw_m, mdata) for raw_m, mdata in extracted))

            from backend.autobet.engine import get_autobet_engine
            from backend.autobet.settlement import auto_settle_pending_bets

            async with get_session() as session:
                await auto_settle_pending_bets(session)

            try:
                account, provs = await check_all_providers_health(force_ai_ping=False)
                self.bus.state.account_balance_k = float(account.get("balance_k") or 0.0)
                self.bus.state.account_session_valid = bool(account.get("session_valid", False))
                self.bus.state.token_expires_in_sec = account.get("token_expires_in_sec")
                self.bus.state.account_last_synced_at = account.get("last_synced_at") or iso_now()
                if "raybet" in provs:
                    self.bus.state.providers["raybet"] = provs["raybet"]
                if not self.bus.state.account_session_valid:
                    rb_msg = provs["raybet"].message if "raybet" in provs else "Phiên Raybet hết hạn"
                    await notifier.notify_session_expired(rb_msg)
                else:
                    await self._sync_bankroll_if_enabled()
            except Exception:
                pass

            if cfg.auto_bet_enabled:
                await get_autobet_engine().evaluate_and_execute(manual_trigger=False)

            pause_note = await self._maybe_auto_pause_no_match(raw_matches, rb_health.status, trigger)
            summary = f"Đã quét {matches_count} trận, {total_markets} kèo, {total_signals} tín hiệu"
            if pause_note:
                summary = f"{summary} · {pause_note}"
            self.bus.state.signals_generated = total_signals
            self.bus.state.last_run_at = iso_now()
            self.bus.state.last_run_summary = summary
            self._emit(run_id, "idle", 100, summary, matches_count, total_signals)
        except Exception as exc:
            err_msg = str(exc)
            self.bus.state.last_run_summary = f"Lỗi chu trình: {err_msg}"
            self._emit(run_id, "error", 100, self.bus.state.last_run_summary, matches_count, total_signals)
        finally:
            self.bus.state.running = False
            try:
                async with get_session() as session:
                    rec = await session.get(PipelineRunRecord, run_id)
                    if rec is not None:
                        rec.status = "failed" if err_msg else "completed"
                        rec.matches_scraped = matches_count
                        rec.markets_analyzed = total_markets
                        rec.signals_generated = total_signals
                        rec.error_message = err_msg
                        rec.finished_at = datetime.now(timezone.utc)
            finally:
                if self._on_run_finished is not None:
                    try:
                        self._on_run_finished()
                    except Exception:
                        pass
                elif _manager is not None:
                    try:
                        _manager.sync_next_run_at()
                    except Exception:
                        pass

        return {
            "run_id": run_id,
            "status": "completed" if not err_msg else "error",
            "started_at": started_iso,
            "message": self.bus.state.last_run_summary,
        }


async def run_daily_db_maintenance() -> dict[str, Any]:
    """Prune non-opening/non-closing snapshots past retention and take online SQLite backup."""
    cfg = get_config_store().settings
    retention_days = int(getattr(cfg, "snapshot_retention_days", 21))
    async with get_session() as session:
        pruned = await prune_old_snapshots(session, retention_days=retention_days)
        pruned_seen = await prune_seen_new_matches(session, retention_days=30)
    backup_info: dict[str, Any] = {}
    try:
        backup_info = await asyncio.to_thread(backup_sqlite_db, cfg.db_path, None, 7)
    except Exception as exc:
        backup_info = {"ok": False, "error": str(exc)}
    return {"pruned_snapshots": pruned, "pruned_seen_new_matches": pruned_seen, "backup": backup_info}


async def build_daily_digest_summary() -> dict[str, Any]:
    """Compile UTC+7 daily stats for the 23:55 Telegram Daily Digest."""
    from backend.app.services.usage_service import get_ai_usage_summary
    from backend.autobet.locks import _as_utc, vn_day_bounds_utc

    cfg = get_config_store().settings
    mode = (cfg.auto_bet_mode or "dry_run").strip().lower()
    today_vn, start_utc, end_utc = vn_day_bounds_utc()

    async with get_session() as session:
        rows = await list_bets(session, mode=mode, status="all", limit=500)
        usage = await get_ai_usage_summary(session)

    today_bets = []
    today_settled = []
    for r in rows:
        if r.status == "cancelled":
            continue
        placed = _as_utc(r.placed_at)
        if placed is not None and start_utc <= placed < end_utc:
            today_bets.append(r)
        if r.status in {"won", "lost", "void"}:
            ref_dt = _as_utc(r.settled_at) or placed
            if ref_dt is not None and start_utc <= ref_dt < end_utc:
                today_settled.append(r)

    won = sum(1 for r in today_settled if r.status == "won")
    lost = sum(1 for r in today_settled if r.status == "lost")
    pending = sum(1 for r in today_bets if r.status == "pending")
    decided = won + lost
    staked_k = round(sum(float(r.stake_k or 0.0) for r in today_bets), 2)
    pnl_k = round(sum(float(r.profit_k or 0.0) for r in today_settled), 2)
    clv_vals = [float(r.clv_pct) for r in today_bets if getattr(r, "clv_pct", None) is not None]
    avg_clv = round(sum(clv_vals) / len(clv_vals), 2) if clv_vals else None

    state = get_event_bus().state
    return {
        "date_vn": today_vn,
        "mode": mode,
        "bets_count": len(today_bets),
        "won_bets": won,
        "lost_bets": lost,
        "pending_bets": pending,
        "hit_rate": round(won / decided, 4) if decided > 0 else 0.0,
        "staked_k": staked_k,
        "pnl_k": pnl_k,
        "avg_clv_pct": avg_clv,
        "ai_cost_usd": float(usage.get("last_24h_cost_usd") or 0.0),
        "session_valid": bool(state.account_session_valid),
        "balance_k": float(state.account_balance_k if state.account_balance_k is not None else cfg.bankroll_k),
    }


async def run_daily_telegram_digest() -> bool:
    cfg = get_config_store().settings
    if not (cfg.telegram_enabled and bool(getattr(cfg, "telegram_daily_digest_enabled", True))):
        return False
    summary = await build_daily_digest_summary()
    return await get_telegram_notifier().send_daily_digest(summary)


class SchedulerManager:
    def __init__(self) -> None:
        self.pipeline = PreMatchPipeline(on_run_finished=self.sync_next_run_at, on_auto_paused=self.reschedule)
        self._scheduler: AsyncIOScheduler | None = None
        self._job_id = "prematch_lol_scan"
        self._resume_job_id = "prematch_lol_auto_resume"
        self._upcoming_resume_job_id = "prematch_lol_upcoming_match_watch"
        self._settlement_job_id = "pending_bet_settlement"
        self._result_sync_job_id = "match_result_sync"
        self._new_match_job_id = "new_match_watch"
        self._maintenance_job_id = "daily_db_maintenance"
        self._digest_job_id = "daily_telegram_digest"
        get_new_match_watcher().set_on_check_finished(self.sync_new_match_next_run_at)
        get_upcoming_match_resume_watcher().set_on_trigger_resume(self._activate_auto_resume)

    def _on_job_event(self, event: Any) -> None:
        jid = getattr(event, "job_id", None)
        if jid == self._job_id:
            self.sync_next_run_at()
        elif jid == self._new_match_job_id:
            self.sync_new_match_next_run_at()

    def sync_new_match_next_run_at(self) -> str | None:
        watcher = get_new_match_watcher()
        if self._scheduler is None:
            watcher.state.next_run_at = None
            return None
        cfg = get_config_store().settings
        if not (cfg.telegram_enabled and bool(getattr(cfg, "telegram_notify_new_matches", False))):
            watcher.state.next_run_at = None
            return None
        job = self._scheduler.get_job(self._new_match_job_id)
        nxt = getattr(job, "next_run_time", None) if job is not None else None
        if nxt is not None:
            nxt_utc = nxt.replace(tzinfo=timezone.utc) if nxt.tzinfo is None else nxt.astimezone(timezone.utc)
            iso_val = nxt_utc.isoformat().replace("+00:00", "Z")
        else:
            iso_val = None
        watcher.state.next_run_at = iso_val
        return iso_val

    def sync_next_run_at(self) -> str | None:
        if self._scheduler is None:
            self.pipeline.bus.state.next_run_at = None
            return None
        cfg = get_config_store().settings
        if not cfg.scheduler_enabled:
            self.pipeline.bus.state.next_run_at = None
            return None
        job = self._scheduler.get_job(self._job_id)
        nxt = getattr(job, "next_run_time", None) if job is not None else None
        if nxt is not None:
            nxt_utc = nxt.replace(tzinfo=timezone.utc) if nxt.tzinfo is None else nxt.astimezone(timezone.utc)
            iso_val = nxt_utc.isoformat().replace("+00:00", "Z")
        else:
            iso_val = None
        self.pipeline.bus.state.next_run_at = iso_val
        return iso_val

    def start(self) -> None:
        if self._scheduler is not None and self._scheduler.running:
            return
        self._scheduler = AsyncIOScheduler(timezone="UTC")
        self._scheduler.add_listener(
            self._on_job_event,
            EVENT_JOB_EXECUTED | EVENT_JOB_ERROR | EVENT_JOB_MISSED,
        )
        self._scheduler.start()
        self.reschedule()

    def _ensure_daily_jobs(self) -> None:
        if self._scheduler is None:
            return
        self._scheduler.add_job(
            run_daily_db_maintenance,
            CronTrigger(hour=3, minute=30, timezone=VN_TIMEZONE_NAME),
            id=self._maintenance_job_id,
            max_instances=1,
            coalesce=True,
            replace_existing=True,
        )
        self._scheduler.add_job(
            run_daily_telegram_digest,
            CronTrigger(hour=23, minute=55, timezone=VN_TIMEZONE_NAME),
            id=self._digest_job_id,
            max_instances=1,
            coalesce=True,
            replace_existing=True,
        )
        from backend.autobet.settlement import (
            PENDING_SETTLEMENT_INTERVAL_MINUTES,
            run_pending_settlement_pass,
        )

        self._scheduler.add_job(
            run_pending_settlement_pass,
            "interval",
            minutes=PENDING_SETTLEMENT_INTERVAL_MINUTES,
            id=self._settlement_job_id,
            max_instances=1,
            coalesce=True,
            replace_existing=True,
        )
        from backend.app.services.match_result_service import (
            MATCH_RESULT_SYNC_INTERVAL_MINUTES,
            sync_recent_started_matches,
        )

        self._scheduler.add_job(
            sync_recent_started_matches,
            "interval",
            minutes=MATCH_RESULT_SYNC_INTERVAL_MINUTES,
            id=self._result_sync_job_id,
            max_instances=1,
            coalesce=True,
            replace_existing=True,
        )

    def _reconcile_opt_in_services(self) -> None:
        if self._scheduler is None or not self._scheduler.running:
            return
        cfg = get_config_store().settings
        poller = get_telegram_command_poller()
        if cfg.telegram_enabled and bool(getattr(cfg, "telegram_commands_enabled", False)):
            poller.start()
        elif poller.is_running:
            asyncio.create_task(poller.stop())

        listener = get_socket_listener()
        if bool(getattr(cfg, "socketcluster_enabled", False)):
            listener.start()
        elif listener.is_running:
            asyncio.create_task(listener.stop())

    async def _activate_auto_resume(self, trigger: str = "scheduled_resume") -> bool:
        store = get_config_store()
        cfg = store.settings
        if cfg.scheduler_enabled:
            return False
        cfg.scheduler_enabled = True
        cfg.scheduler_resume_at = ""
        get_upcoming_match_resume_watcher().reset_state()
        async with get_session() as session:
            await save_runtime_settings(session, store.persist_dict())
        self.reschedule()
        self.trigger_background(force_refresh_stats=False, include_props=True, trigger=trigger)
        return True

    async def _execute_scheduled_resume(self) -> bool:
        cfg = get_config_store().settings
        if cfg.scheduler_enabled or not cfg.scheduler_resume_at:
            return False
        return await self._activate_auto_resume(trigger="scheduled_resume")

    def reschedule(self) -> None:
        if self._scheduler is None:
            return
        cfg = get_config_store().settings
        if self._scheduler.get_job(self._job_id):
            self._scheduler.remove_job(self._job_id)
        if self._scheduler.get_job(self._resume_job_id):
            self._scheduler.remove_job(self._resume_job_id)
        if self._scheduler.get_job(self._upcoming_resume_job_id):
            self._scheduler.remove_job(self._upcoming_resume_job_id)
        if cfg.scheduler_enabled:
            if cfg.scheduler_resume_at:
                cfg.scheduler_resume_at = ""
            self._scheduler.add_job(
                self.pipeline.run_once,
                "interval",
                minutes=max(1, int(cfg.scan_interval_minutes)),
                id=self._job_id,
                kwargs={"trigger": "scheduled"},
                max_instances=1,
                coalesce=True,
            )
        else:
            if cfg.scheduler_resume_at:
                resume_dt = parse_iso_utc(cfg.scheduler_resume_at)
                if resume_dt is not None:
                    now_utc = datetime.now(timezone.utc)
                    run_date = resume_dt if resume_dt > now_utc else now_utc
                    self._scheduler.add_job(
                        self._execute_scheduled_resume,
                        DateTrigger(run_date=run_date),
                        id=self._resume_job_id,
                        max_instances=1,
                        coalesce=True,
                        misfire_grace_time=None,
                        replace_existing=True,
                    )
            if bool(getattr(cfg, "scheduler_auto_resume_before_match_enabled", False)):
                upcoming_watcher = get_upcoming_match_resume_watcher()
                upcoming_watcher.set_on_trigger_resume(self._activate_auto_resume)
                self._scheduler.add_job(
                    upcoming_watcher.check_once,
                    "interval",
                    minutes=UPCOMING_MATCH_WATCH_INTERVAL_MINUTES,
                    id=self._upcoming_resume_job_id,
                    max_instances=1,
                    coalesce=True,
                    replace_existing=True,
                )
        self.sync_next_run_at()

        if self._scheduler.get_job(self._new_match_job_id):
            self._scheduler.remove_job(self._new_match_job_id)
        if cfg.telegram_enabled and bool(getattr(cfg, "telegram_notify_new_matches", False)):
            watcher = get_new_match_watcher()
            watcher.set_on_check_finished(self.sync_new_match_next_run_at)
            self._scheduler.add_job(
                watcher.check_once,
                "interval",
                minutes=max(1, int(getattr(cfg, "new_match_scan_interval_minutes", 10))),
                id=self._new_match_job_id,
                kwargs={"trigger": "scheduled"},
                max_instances=1,
                coalesce=True,
                replace_existing=True,
            )
        self.sync_new_match_next_run_at()

        self._ensure_daily_jobs()
        self._reconcile_opt_in_services()

    def trigger_background(
        self, force_refresh_stats: bool = False, include_props: bool = True, trigger: str = "manual"
    ) -> dict[str, Any]:
        run_id = f"run_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"
        if not self.pipeline.bus.state.running:
            asyncio.create_task(
                self.pipeline.run_once(trigger=trigger, force_refresh_stats=force_refresh_stats, include_props=include_props)
            )
            return {"run_id": run_id, "status": "started", "started_at": iso_now(), "message": "Đã kích hoạt quét & phân tích kèo LOL trước trận"}
        return {"run_id": self.pipeline.bus.state.current_run_id or run_id, "status": "already_running", "started_at": iso_now(), "message": "Hệ thống đang chạy lượt quét trước đó"}

    def shutdown(self) -> None:
        if self._scheduler is not None and self._scheduler.running:
            self._scheduler.shutdown(wait=False)
        self._scheduler = None
        from backend.autobet.settlement import reset_settlement_watcher_state

        self.pipeline.bus.state.next_run_at = None
        get_new_match_watcher().state.next_run_at = None
        get_upcoming_match_resume_watcher().reset_state()
        reset_settlement_watcher_state()


_manager: SchedulerManager | None = None


def get_scheduler_manager() -> SchedulerManager:
    global _manager
    if _manager is None:
        _manager = SchedulerManager()
    return _manager
