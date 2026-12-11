"""Lightweight watcher that automatically resumes paused auto-scan before an upcoming LOL match."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.config import get_config_store, parse_iso_utc
from backend.db.engine import get_session
from backend.db.repository import list_matches
from backend.providers.lol_stats.entity_resolver import is_showmatch_tournament
from backend.scheduler.adapters import fetch_raybet_prematch_match_summaries
from backend.scheduler.events import iso_now

UPCOMING_MATCH_WATCH_INTERVAL_MINUTES = 5


@dataclass
class UpcomingMatchResumeState:
    running: bool = False
    last_checked_at: str | None = None
    next_upcoming_match_id: str | None = None
    next_upcoming_match_label: str | None = None
    next_upcoming_match_at: str | None = None
    last_triggered_match_label: str | None = None
    last_triggered_at: str | None = None
    ignored_match_ids: set[str] = field(default_factory=set)


def _to_utc_datetime(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=timezone.utc) if raw.tzinfo is None else raw.astimezone(timezone.utc)
    if isinstance(raw, str):
        return parse_iso_utc(raw)
    return None


def _is_outright_or_showmatch(item: Any) -> bool:
    bo_type = getattr(item, "bo_type", None)
    if bo_type is not None:
        try:
            if int(bo_type) == 0:
                return True
        except (TypeError, ValueError):
            pass
    bo_fmt = str(getattr(item, "bo_format", "") or "").strip().upper()
    if bo_fmt == "OUTRIGHT":
        return True
    for field_name in ("tournament_name", "tournament"):
        val = str(getattr(item, field_name, "") or "").strip()
        if val and is_showmatch_tournament(val):
            return True
    return False


def extract_qualifying_upcoming_matches(
    raw_items: list[Any],
    *,
    now_utc: datetime,
    grace_past_minutes: int = 0,
) -> list[dict[str, Any]]:
    min_start = now_utc - timedelta(minutes=max(0, int(grace_past_minutes)))
    qualifying: list[dict[str, Any]] = []
    for item in raw_items:
        if _is_outright_or_showmatch(item):
            continue
        match_id = str(getattr(item, "match_id", "") or "").strip()
        team_home = str(getattr(item, "team_home", "") or getattr(item, "team_a", "") or "").strip()
        team_away = str(getattr(item, "team_away", "") or getattr(item, "team_b", "") or "").strip()
        start_dt = _to_utc_datetime(getattr(item, "start_time", None))
        if not match_id or not team_home or not team_away or start_dt is None:
            continue
        if grace_past_minutes > 0:
            if start_dt < min_start:
                continue
        elif start_dt <= now_utc:
            continue
        qualifying.append({
            "match_id": match_id,
            "label": f"{team_home} vs {team_away}",
            "start_dt": start_dt,
            "start_iso": start_dt.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        })
    qualifying.sort(key=lambda m: (m["start_dt"], m["match_id"]))
    return qualifying


def should_auto_pause_for_no_matches(
    raw_matches: list[Any],
    *,
    pause_hours: float,
    resume_before_enabled: bool = False,
    resume_before_hours: float = 3.0,
    now_utc: datetime | None = None,
) -> tuple[bool, dict[str, Any] | None]:
    """Return (should_pause, nearest_future_match) with anti-oscillation guard against auto-resume."""
    now = now_utc or datetime.now(timezone.utc)
    effective_hours = max(0.5, float(pause_hours))
    if resume_before_enabled:
        effective_hours = max(effective_hours, max(0.25, float(resume_before_hours)))

    upcoming = extract_qualifying_upcoming_matches(raw_matches, now_utc=now, grace_past_minutes=30)
    cutoff = now + timedelta(hours=effective_hours)
    has_soon = any(m["start_dt"] <= cutoff for m in upcoming)
    nearest_future = next((m for m in upcoming if m["start_dt"] > now), None)
    return (not has_soon), nearest_future


class UpcomingMatchResumeWatcher:
    """Checks public Raybet match listings while auto-scan is paused and resumes before match start."""

    def __init__(self, on_trigger_resume: Callable[[str], Awaitable[bool]] | None = None) -> None:
        self._lock = asyncio.Lock()
        self.state = UpcomingMatchResumeState()
        self._on_trigger_resume = on_trigger_resume

    def set_on_trigger_resume(self, callback: Callable[[str], Awaitable[bool]] | None) -> None:
        self._on_trigger_resume = callback

    def clear_ignored(self) -> None:
        self.state.ignored_match_ids.clear()

    def reset_state(self) -> None:
        self.state.ignored_match_ids.clear()
        self.state.next_upcoming_match_id = None
        self.state.next_upcoming_match_label = None
        self.state.next_upcoming_match_at = None

    def set_next_upcoming_preview(self, match: dict[str, Any] | None) -> None:
        if match is not None:
            self.state.next_upcoming_match_id = match["match_id"]
            self.state.next_upcoming_match_label = match["label"]
            self.state.next_upcoming_match_at = match["start_iso"]
        else:
            self.state.next_upcoming_match_id = None
            self.state.next_upcoming_match_label = None
            self.state.next_upcoming_match_at = None

    async def snapshot_in_window_matches(self, session: Any, *, lead_hours: float) -> set[str]:
        """Record already-imminent DB matches when the operator manually pauses auto-scan."""
        now_utc = datetime.now(timezone.utc)
        cutoff = now_utc + timedelta(hours=max(0.25, float(lead_hours)))
        db_matches = await list_matches(session, status="pre_match")
        upcoming = extract_qualifying_upcoming_matches(db_matches, now_utc=now_utc)
        in_window = {m["match_id"] for m in upcoming if m["start_dt"] <= cutoff}
        self.state.ignored_match_ids = in_window
        next_unignored = next((m for m in upcoming if m["match_id"] not in in_window), None)
        if next_unignored is not None:
            self.state.next_upcoming_match_id = next_unignored["match_id"]
            self.state.next_upcoming_match_label = next_unignored["label"]
            self.state.next_upcoming_match_at = next_unignored["start_iso"]
        else:
            self.state.next_upcoming_match_id = None
            self.state.next_upcoming_match_label = None
            self.state.next_upcoming_match_at = None
        return in_window

    async def check_once(self) -> dict[str, Any]:
        if self._lock.locked():
            return {"checked": False, "resumed": False, "reason": "already_running"}
        async with self._lock:
            return await self._execute(prefetched_summaries=None)

    async def evaluate_summaries(self, summaries: list[Any]) -> dict[str, Any]:
        """Reuse summaries already fetched by NewMatchWatcher without issuing another Raybet request."""
        cfg = get_config_store().settings
        if cfg.scheduler_enabled or not bool(getattr(cfg, "scheduler_auto_resume_before_match_enabled", False)):
            return {"checked": False, "resumed": False, "reason": "inactive"}
        if self._lock.locked():
            return {"checked": False, "resumed": False, "reason": "already_running"}
        async with self._lock:
            return await self._execute(prefetched_summaries=summaries)

    async def _execute(self, *, prefetched_summaries: list[Any] | None) -> dict[str, Any]:
        cfg = get_config_store().settings
        if cfg.scheduler_enabled or not bool(getattr(cfg, "scheduler_auto_resume_before_match_enabled", False)):
            return {"checked": False, "resumed": False, "reason": "inactive"}

        self.state.running = True
        try:
            now_utc = datetime.now(timezone.utc)
            lead_hours = max(0.25, float(getattr(cfg, "scheduler_auto_resume_before_match_hours", 3.0)))
            cutoff = now_utc + timedelta(hours=lead_hours)

            if prefetched_summaries is not None:
                self.state.last_checked_at = iso_now()
                upcoming = extract_qualifying_upcoming_matches(prefetched_summaries, now_utc=now_utc)
            else:
                summaries, health = await fetch_raybet_prematch_match_summaries()
                self.state.last_checked_at = iso_now()

                if health.status == "healthy":
                    upcoming = extract_qualifying_upcoming_matches(summaries, now_utc=now_utc)
                else:
                    async with get_session() as session:
                        db_matches = await list_matches(session, status="pre_match")
                    upcoming = extract_qualifying_upcoming_matches(db_matches, now_utc=now_utc)

            active_ids = {m["match_id"] for m in upcoming}
            if self.state.ignored_match_ids:
                self.state.ignored_match_ids.intersection_update(active_ids)

            candidates = [m for m in upcoming if m["match_id"] not in self.state.ignored_match_ids]
            nearest = candidates[0] if candidates else None
            if nearest is not None:
                self.state.next_upcoming_match_id = nearest["match_id"]
                self.state.next_upcoming_match_label = nearest["label"]
                self.state.next_upcoming_match_at = nearest["start_iso"]
            else:
                self.state.next_upcoming_match_id = None
                self.state.next_upcoming_match_label = None
                self.state.next_upcoming_match_at = None

            if nearest is not None and nearest["start_dt"] <= cutoff:
                self.state.last_triggered_match_label = nearest["label"]
                self.state.last_triggered_at = iso_now()
                resumed = False
                if self._on_trigger_resume is not None:
                    resumed = await self._on_trigger_resume("upcoming_match_resume")
                return {
                    "checked": True,
                    "resumed": resumed,
                    "match_id": nearest["match_id"],
                    "match_label": nearest["label"],
                    "start_time": nearest["start_iso"],
                }

            return {
                "checked": True,
                "resumed": False,
                "next_match_label": nearest["label"] if nearest else None,
                "next_match_at": nearest["start_iso"] if nearest else None,
            }
        finally:
            self.state.running = False


_upcoming_watcher: UpcomingMatchResumeWatcher | None = None


def get_upcoming_match_resume_watcher() -> UpcomingMatchResumeWatcher:
    global _upcoming_watcher
    if _upcoming_watcher is None:
        _upcoming_watcher = UpcomingMatchResumeWatcher()
    return _upcoming_watcher
