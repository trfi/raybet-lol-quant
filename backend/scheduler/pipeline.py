"""Background pre-match pipeline and APScheduler lifecycle manager."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from backend.config import get_config_store
from backend.db.engine import get_session
from backend.db.models import PipelineRunRecord
from backend.db.repository import (
    add_market_snapshots,
    replace_match_predictions,
    upsert_match,
)
from backend.notifications.telegram import get_telegram_notifier
from backend.scheduler.adapters import (
    check_all_providers_health,
    enrich_match_historical_stats,
    fetch_raybet_prematch_matches,
    run_engine_predictions,
)
from backend.scheduler.events import get_event_bus, iso_now
from backend.scheduler.normalizer import (
    build_snapshots,
    extract_historical_api_payload,
    extract_match_fields,
)


class PreMatchPipeline:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self.bus = get_event_bus()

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
            if rb_health.status != "healthy" and ("auth" in rb_health.message.lower() or "captcha" in rb_health.message.lower() or "401" in rb_health.message or "token" in rb_health.message.lower()):
                self.bus.state.account_session_valid = False
                await get_telegram_notifier().notify_session_expired(rb_health.message)
            matches_count = len(raw_matches)
            self.bus.state.matches_found = matches_count
            cfg = get_config_store().settings

            for idx, raw_m in enumerate(raw_matches):
                mdata = extract_match_fields(raw_m)
                if not mdata["match_id"]:
                    continue
                total_markets += mdata["market_count"]
                pct = 20 + int((idx / max(matches_count, 1)) * 65)

                self._emit(run_id, "fetching_lol_stats", pct, f"Đang tải lịch sử LOL: {mdata['team_home']} vs {mdata['team_away']}", matches_count, total_signals)
                hist_ctx, stats_health = await enrich_match_historical_stats(
                    mdata["team_home"],
                    mdata["team_away"],
                    tournament=mdata["tournament_name"],
                    bo_format=f"BO{mdata['bo_type']}",
                    match_id=mdata["match_id"],
                    force_refresh=force_refresh_stats,
                )
                self.bus.state.providers["lol_stats"] = stats_health
                hist_payload, rel, low_warn = extract_historical_api_payload(hist_ctx)
                mdata["historical_context"] = hist_payload
                mdata["data_reliability"] = rel
                mdata["is_showmatch_or_thin"] = low_warn

                self._emit(run_id, "running_quant_jev_llm", min(90, pct + 15), f"Đang đánh giá Quant/Jev/LLM: {mdata['team_home']} vs {mdata['team_away']}", matches_count, total_signals)
                preds, extra, ai_health = await run_engine_predictions(
                    raw_m, hist_ctx, cfg.bankroll_k, cfg.kelly_fraction, cfg.max_single_stake_k
                )
                self.bus.state.providers.update(ai_health)
                if extra.get("kill_distribution") and not mdata["historical_context"].get("kill_distribution"):
                    mdata["historical_context"]["kill_distribution"] = extra["kill_distribution"]
                if extra.get("data_reliability") is not None:
                    mdata["data_reliability"] = float(extra["data_reliability"])
                    mdata["historical_context"]["data_reliability"] = mdata["data_reliability"]
                if extra.get("is_low_data_warning") is not None:
                    mdata["is_showmatch_or_thin"] = bool(extra["is_low_data_warning"])
                    mdata["historical_context"]["is_low_data_warning"] = mdata["is_showmatch_or_thin"]
                if extra.get("warnings"):
                    existing = list(mdata["historical_context"].get("warnings") or [])
                    for w in extra["warnings"]:
                        if w not in existing:
                            existing.append(w)
                    mdata["historical_context"]["warnings"] = existing

                self.bus.state.current_stage = "saving_signals"
                async with get_session() as session:
                    await upsert_match(session, mdata)
                    snaps = build_snapshots(mdata["match_id"], mdata["raw_markets"])
                    if snaps:
                        await add_market_snapshots(session, snaps)
                    if preds:
                        await replace_match_predictions(session, mdata["match_id"], preds)
                        total_signals += sum(1 for p in preds if p.get("tier") in {"S", "A", "B"})

            # Auto-settle finished pending bets first so daily stop-loss uses exact realized P&L
            from backend.autobet.engine import get_autobet_engine
            from backend.autobet.settlement import auto_settle_pending_bets

            async with get_session() as session:
                await auto_settle_pending_bets(session)

            # Verify live Raybet session during scheduled scans to fire Telegram expiry alert promptly
            try:
                account, provs = await check_all_providers_health()
                self.bus.state.account_balance_k = float(account.get("balance_k") or 0.0)
                self.bus.state.account_session_valid = bool(account.get("session_valid", False))
                self.bus.state.token_expires_in_sec = account.get("token_expires_in_sec")
                self.bus.state.account_last_synced_at = account.get("last_synced_at") or iso_now()
                if not self.bus.state.account_session_valid:
                    rb_msg = provs["raybet"].message if "raybet" in provs else "Phiên Raybet hết hạn"
                    await get_telegram_notifier().notify_session_expired(rb_msg)
            except Exception:
                pass

            if cfg.auto_bet_enabled:
                await get_autobet_engine().evaluate_and_execute(manual_trigger=False)

            summary = f"Đã quét {matches_count} trận, {total_markets} kèo, {total_signals} tín hiệu"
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
            async with get_session() as session:
                rec = await session.get(PipelineRunRecord, run_id)
                if rec is not None:
                    rec.status = "failed" if err_msg else "completed"
                    rec.matches_scraped = matches_count
                    rec.markets_analyzed = total_markets
                    rec.signals_generated = total_signals
                    rec.error_message = err_msg
                    rec.finished_at = datetime.now(timezone.utc)

        return {
            "run_id": run_id,
            "status": "completed" if not err_msg else "error",
            "started_at": started_iso,
            "message": self.bus.state.last_run_summary,
        }


class SchedulerManager:
    def __init__(self) -> None:
        self.pipeline = PreMatchPipeline()
        self._scheduler: AsyncIOScheduler | None = None
        self._job_id = "prematch_lol_scan"

    def start(self) -> None:
        if self._scheduler is not None and self._scheduler.running:
            return
        self._scheduler = AsyncIOScheduler(timezone="UTC")
        self._scheduler.start()
        self.reschedule()

    def reschedule(self) -> None:
        if self._scheduler is None:
            return
        cfg = get_config_store().settings
        if self._scheduler.get_job(self._job_id):
            self._scheduler.remove_job(self._job_id)
        if cfg.scheduler_enabled:
            job = self._scheduler.add_job(
                self.pipeline.run_once,
                "interval",
                minutes=max(1, int(cfg.scan_interval_minutes)),
                id=self._job_id,
                kwargs={"trigger": "scheduled"},
                max_instances=1,
                coalesce=True,
            )
            nxt = job.next_run_time
            self.pipeline.bus.state.next_run_at = nxt.isoformat().replace("+00:00", "Z") if nxt else None
        else:
            self.pipeline.bus.state.next_run_at = None

    def trigger_background(self, force_refresh_stats: bool = False, include_props: bool = True) -> dict[str, Any]:
        run_id = f"run_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"
        if not self.pipeline.bus.state.running:
            asyncio.create_task(
                self.pipeline.run_once(trigger="manual", force_refresh_stats=force_refresh_stats, include_props=include_props)
            )
            return {"run_id": run_id, "status": "started", "started_at": iso_now(), "message": "Đã kích hoạt quét & phân tích kèo LOL trước trận"}
        return {"run_id": self.pipeline.bus.state.current_run_id or run_id, "status": "already_running", "started_at": iso_now(), "message": "Hệ thống đang chạy lượt quét trước đó"}

    def shutdown(self) -> None:
        if self._scheduler is not None and self._scheduler.running:
            self._scheduler.shutdown(wait=False)
        self._scheduler = None


_manager: SchedulerManager | None = None


def get_scheduler_manager() -> SchedulerManager:
    global _manager
    if _manager is None:
        _manager = SchedulerManager()
    return _manager
