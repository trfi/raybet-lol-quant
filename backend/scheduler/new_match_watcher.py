"""Independent lightweight watcher for newly listed pre-match LOL matches on Raybet."""
from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from backend.config import get_config_store
from backend.db.engine import get_session
from backend.db.repository import (
    count_seen_new_matches,
    get_seen_new_match_ids,
    record_seen_new_matches,
)
from backend.notifications.telegram import get_telegram_notifier
from backend.providers.lol_stats.entity_resolver import is_showmatch_tournament
from backend.scheduler.adapters import fetch_raybet_prematch_match_summaries
from backend.scheduler.events import iso_now
from backend.scheduler.upcoming_match_resume import get_upcoming_match_resume_watcher


@dataclass
class NewMatchWatcherState:
    running: bool = False
    last_checked_at: str | None = None
    next_run_at: str | None = None
    known_matches_count: int = 0
    last_new_count: int = 0
    last_filtered_count: int = 0
    last_status: str = "idle"
    last_message: str = ""
    last_error: str = ""


def _extract_match_winner_odds(detail: Any) -> tuple[float | None, float | None]:
    markets = getattr(detail, "markets", None) or []
    home_info = getattr(detail, "home_team_info", None)
    away_info = getattr(detail, "away_team_info", None)
    home_tid = int(getattr(home_info, "team_id", 0) or 0)
    away_tid = int(getattr(away_info, "team_id", 0) or 0)
    home_name = str(getattr(detail, "team_home", "") or getattr(detail, "team_a", "") or "").strip().lower()
    away_name = str(getattr(detail, "team_away", "") or getattr(detail, "team_b", "") or "").strip().lower()

    for mkt in markets:
        r_key = str(getattr(mkt, "round_key", "") or "")
        m_type = str(getattr(mkt, "market_type", "") or "")
        tag = str(getattr(mkt, "tag", "") or "").lower()
        if r_key != "full" or (m_type != "match_winner" and tag != "win"):
            continue
        sels = getattr(mkt, "selections", None) or []
        if len(sels) < 2:
            continue
        h_odds: float | None = None
        a_odds: float | None = None
        for sel in sels:
            odds_val = float(getattr(sel, "decimal_odds", 0.0) or 0.0)
            if odds_val <= 1.0:
                continue
            sid_tid = int(getattr(sel, "team_id", 0) or 0)
            sel_name = str(getattr(sel, "name", "") or getattr(sel, "name_vi", "") or "").strip().lower()
            if home_tid and sid_tid == home_tid:
                h_odds = odds_val
            elif away_tid and sid_tid == away_tid:
                a_odds = odds_val
            elif home_name and sel_name == home_name and h_odds is None:
                h_odds = odds_val
            elif away_name and sel_name == away_name and a_odds is None:
                a_odds = odds_val
        if (h_odds is None or a_odds is None) and len(sels) == 2:
            o0 = float(getattr(sels[0], "decimal_odds", 0.0) or 0.0)
            o1 = float(getattr(sels[1], "decimal_odds", 0.0) or 0.0)
            if o0 > 1.0 and o1 > 1.0:
                h_odds, a_odds = o0, o1
        if h_odds is not None and a_odds is not None:
            return round(h_odds, 2), round(a_odds, 2)
    return None, None


def _is_excluded_showmatch(detail: Any) -> bool:
    for field_name in ("tournament_name", "tournament"):
        val = str(getattr(detail, field_name, "") or "").strip()
        if val and is_showmatch_tournament(val):
            return True
    return False


def _serialize_summary(detail: Any) -> dict[str, Any]:
    start_time = getattr(detail, "start_time", None)
    home_odds, away_odds = _extract_match_winner_odds(detail)
    return {
        "match_id": str(getattr(detail, "match_id", "") or "").strip(),
        "tournament_name": str(getattr(detail, "tournament_name", "") or getattr(detail, "tournament", "") or "").strip(),
        "bo_format": str(getattr(detail, "bo_format", "") or f"BO{int(getattr(detail, 'bo_type', 3) or 3)}"),
        "team_home": str(getattr(detail, "team_home", "") or getattr(detail, "team_a", "") or "").strip(),
        "team_away": str(getattr(detail, "team_away", "") or getattr(detail, "team_b", "") or "").strip(),
        "start_time": start_time,
        "home_odds": home_odds,
        "away_odds": away_odds,
    }


def _public_match_item(item: dict[str, Any]) -> dict[str, Any]:
    st = item.get("start_time")
    if isinstance(st, datetime):
        st_iso: str | None = (
            st.replace(tzinfo=timezone.utc) if st.tzinfo is None else st.astimezone(timezone.utc)
        ).isoformat().replace("+00:00", "Z")
    else:
        st_iso = str(st) if st else None
    return {
        "match_id": item["match_id"],
        "tournament_name": item["tournament_name"],
        "bo_format": item["bo_format"],
        "team_home": item["team_home"],
        "team_away": item["team_away"],
        "start_time": st_iso,
        "home_odds": item.get("home_odds"),
        "away_odds": item.get("away_odds"),
    }


class NewMatchWatcher:
    """Dedicated lightweight watcher that runs independently from PreMatchPipeline."""

    def __init__(self, on_check_finished: Callable[[], Any] | None = None) -> None:
        self._lock = asyncio.Lock()
        self.state = NewMatchWatcherState()
        self._on_check_finished = on_check_finished

    def set_on_check_finished(self, callback: Callable[[], Any] | None) -> None:
        self._on_check_finished = callback

    async def get_status(self) -> dict[str, Any]:
        cfg = get_config_store().settings
        try:
            async with get_session() as session:
                self.state.known_matches_count = await count_seen_new_matches(session)
        except Exception:
            pass
        tg_enabled = bool(cfg.telegram_enabled)
        watcher_toggle = bool(getattr(cfg, "telegram_notify_new_matches", False))
        return {
            "enabled": tg_enabled and watcher_toggle,
            "telegram_enabled": tg_enabled,
            "watcher_enabled": watcher_toggle,
            "running": self.state.running,
            "interval_minutes": int(getattr(cfg, "new_match_scan_interval_minutes", 10)),
            "last_checked_at": self.state.last_checked_at,
            "next_run_at": self.state.next_run_at,
            "known_matches_count": self.state.known_matches_count,
            "last_new_count": self.state.last_new_count,
            "last_filtered_count": self.state.last_filtered_count,
            "last_status": self.state.last_status,
            "last_message": self.state.last_message,
            "last_error": self.state.last_error,
        }

    async def check_once(self, trigger: str = "scheduled") -> dict[str, Any]:
        if self._lock.locked():
            status_payload = await self.get_status()
            return {
                "ok": False,
                "status": "already_running",
                "baseline_initialized": False,
                "notified": False,
                "new_matches_count": 0,
                "filtered_showmatch_count": 0,
                "new_matches": [],
                "message": "Bộ quét trận mới đang chạy lượt trước đó",
                "watcher": status_payload,
            }

        async with self._lock:
            result = await self._execute(trigger=trigger)
        result["watcher"] = await self.get_status()
        return result

    async def _execute(self, *, trigger: str) -> dict[str, Any]:
        self.state.running = True
        try:
            fetch_fn = fetch_raybet_prematch_match_summaries
            if trigger == "manual" and "force_refresh" in inspect.signature(fetch_fn).parameters:
                summaries, health = await fetch_fn(force_refresh=True)
            else:
                summaries, health = await fetch_fn()
            checked_at = iso_now()
            self.state.last_checked_at = checked_at

            if health.status != "healthy":
                err_text = health.message or "Không kết nối được Raybet"
                self.state.last_status = "error"
                self.state.last_error = err_text
                self.state.last_new_count = 0
                self.state.last_filtered_count = 0
                self.state.last_message = f"Lỗi quét trận mới: {err_text}"
                return {
                    "ok": False,
                    "status": "error",
                    "baseline_initialized": False,
                    "notified": False,
                    "new_matches_count": 0,
                    "filtered_showmatch_count": 0,
                    "new_matches": [],
                    "message": self.state.last_message,
                }

            cfg = get_config_store().settings
            if not cfg.scheduler_enabled and bool(getattr(cfg, "scheduler_auto_resume_before_match_enabled", False)):
                try:
                    await get_upcoming_match_resume_watcher().evaluate_summaries(summaries)
                except Exception:
                    pass

            qualifying: list[dict[str, Any]] = []
            filtered_count = 0
            for detail in summaries:
                if _is_excluded_showmatch(detail):
                    filtered_count += 1
                    continue
                item = _serialize_summary(detail)
                if item["match_id"] and item["team_home"] and item["team_away"]:
                    qualifying.append(item)

            qualifying.sort(
                key=lambda x: (
                    x["start_time"].timestamp() if isinstance(x.get("start_time"), datetime) else float("inf"),
                    x["match_id"],
                )
            )
            self.state.last_filtered_count = filtered_count

            async with get_session() as session:
                existing_count = await count_seen_new_matches(session)
                if existing_count == 0:
                    inserted = await record_seen_new_matches(session, qualifying, notified_at=None)
                    self.state.known_matches_count = inserted
                    self.state.last_new_count = 0
                    self.state.last_error = ""
                    self.state.last_status = "baseline"
                    if inserted > 0:
                        self.state.last_message = (
                            f"Đã ghi nhận mốc ban đầu: {inserted} trận LOL đang mở"
                        )
                    else:
                        self.state.last_message = "Chưa có trận LOL chuyên nghiệp nào đang mở để ghi nhận mốc"
                    return {
                        "ok": True,
                        "status": "baseline",
                        "baseline_initialized": True,
                        "notified": False,
                        "new_matches_count": 0,
                        "filtered_showmatch_count": filtered_count,
                        "new_matches": [],
                        "message": self.state.last_message,
                    }

                seen_ids = await get_seen_new_match_ids(session, [m["match_id"] for m in qualifying])

            new_matches = [m for m in qualifying if m["match_id"] not in seen_ids]
            if not new_matches:
                self.state.known_matches_count = existing_count
                self.state.last_new_count = 0
                self.state.last_error = ""
                self.state.last_status = "no_new"
                self.state.last_message = f"Không có trận LOL mới (đang ghi nhớ {existing_count} trận)"
                return {
                    "ok": True,
                    "status": "no_new",
                    "baseline_initialized": False,
                    "notified": False,
                    "new_matches_count": 0,
                    "filtered_showmatch_count": filtered_count,
                    "new_matches": [],
                    "message": self.state.last_message,
                }

            notifier = get_telegram_notifier()
            ok, send_msg = await notifier.notify_new_matches(new_matches, force=(trigger == "manual"))
            if not ok:
                self.state.known_matches_count = existing_count
                self.state.last_new_count = len(new_matches)
                self.state.last_status = "error"
                self.state.last_error = send_msg
                self.state.last_message = f"Phát hiện {len(new_matches)} trận mới nhưng gửi Telegram thất bại: {send_msg}"
                return {
                    "ok": False,
                    "status": "error",
                    "baseline_initialized": False,
                    "notified": False,
                    "new_matches_count": len(new_matches),
                    "filtered_showmatch_count": filtered_count,
                    "new_matches": [_public_match_item(m) for m in new_matches],
                    "message": self.state.last_message,
                }

            now_utc = datetime.now(timezone.utc)
            async with get_session() as session:
                await record_seen_new_matches(session, new_matches, notified_at=now_utc)
                total_known = await count_seen_new_matches(session)

            self.state.known_matches_count = total_known
            self.state.last_new_count = len(new_matches)
            self.state.last_error = ""
            self.state.last_status = "notified"
            self.state.last_message = f"Phát hiện {len(new_matches)} trận LOL mới và đã gửi thông báo Telegram"
            return {
                "ok": True,
                "status": "notified",
                "baseline_initialized": False,
                "notified": True,
                "new_matches_count": len(new_matches),
                "filtered_showmatch_count": filtered_count,
                "new_matches": [_public_match_item(m) for m in new_matches],
                "message": self.state.last_message,
            }
        except Exception as exc:
            self.state.last_checked_at = iso_now()
            self.state.last_status = "error"
            self.state.last_error = str(exc)
            self.state.last_message = f"Lỗi bộ quét trận mới: {exc}"
            return {
                "ok": False,
                "status": "error",
                "baseline_initialized": False,
                "notified": False,
                "new_matches_count": 0,
                "filtered_showmatch_count": 0,
                "new_matches": [],
                "message": self.state.last_message,
            }
        finally:
            self.state.running = False
            if self._on_check_finished is not None:
                try:
                    self._on_check_finished()
                except Exception:
                    pass


_watcher: NewMatchWatcher | None = None


def get_new_match_watcher() -> NewMatchWatcher:
    global _watcher
    if _watcher is None:
        _watcher = NewMatchWatcher()
    return _watcher
