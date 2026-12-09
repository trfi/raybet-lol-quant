"""Pre-match steam move detection and adverse sharp-money cache."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.models import MarketSnapshotRecord

ADVERSE_STEAM_TTL_SEC = 60.0 * 60.0
STEAM_NOTIFY_COOLDOWN_SEC = 30.0 * 60.0


@dataclass(frozen=True)
class SteamAlert:
    match_id: str
    market_id: str
    selection_id: str
    match_label: str
    round_label: str
    market_name: str
    selection_name: str
    old_odds: float
    new_odds: float
    old_prob: float
    new_prob: float
    delta_prob_pct: float
    direction: str
    window_min: int
    detected_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "match_id": self.match_id,
            "market_id": self.market_id,
            "selection_id": self.selection_id,
            "match_label": self.match_label,
            "round_label": self.round_label,
            "market_name": self.market_name,
            "selection_name": self.selection_name,
            "old_odds": round(self.old_odds, 4),
            "new_odds": round(self.new_odds, 4),
            "old_prob": round(self.old_prob, 4),
            "new_prob": round(self.new_prob, 4),
            "delta_prob_pct": round(self.delta_prob_pct, 2),
            "direction": self.direction,
            "window_min": self.window_min,
            "detected_at": self.detected_at.isoformat().replace("+00:00", "Z"),
        }


_adverse_steam_cache: dict[tuple[str, str], tuple[float, SteamAlert]] = {}
_notify_cooldowns: dict[tuple[str, str], float] = {}


def _as_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _purge_expired(now_mono: float | None = None) -> None:
    now = now_mono if now_mono is not None else time.monotonic()
    expired_keys = [k for k, (exp, _) in _adverse_steam_cache.items() if exp <= now]
    for k in expired_keys:
        _adverse_steam_cache.pop(k, None)


def record_adverse_steam(alert: SteamAlert, *, ttl_sec: float = ADVERSE_STEAM_TTL_SEC) -> None:
    now = time.monotonic()
    _purge_expired(now)
    _adverse_steam_cache[(alert.match_id, alert.selection_id)] = (now + max(1.0, float(ttl_sec)), alert)


def get_adverse_steam_flag(match_id: str, selection_id: str) -> SteamAlert | None:
    now = time.monotonic()
    key = (str(match_id), str(selection_id))
    entry = _adverse_steam_cache.get(key)
    if entry is None:
        return None
    expires_at, alert = entry
    if expires_at <= now:
        _adverse_steam_cache.pop(key, None)
        return None
    return alert


def has_adverse_steam(match_id: str, selection_id: str) -> bool:
    return get_adverse_steam_flag(match_id, selection_id) is not None


def should_notify_steam(
    match_id: str,
    selection_id: str,
    *,
    cooldown_sec: float = STEAM_NOTIFY_COOLDOWN_SEC,
) -> bool:
    now = time.monotonic()
    key = (str(match_id), str(selection_id))
    last = _notify_cooldowns.get(key, 0.0)
    if now - last < cooldown_sec:
        return False
    _notify_cooldowns[key] = now
    return True


def clear_steam_cache() -> None:
    _adverse_steam_cache.clear()
    _notify_cooldowns.clear()


async def detect_steam_moves(
    session: AsyncSession,
    match_id: str,
    threshold_pct: float = 5.0,
    window_min: int = 30,
    *,
    match_label: str = "",
) -> list[SteamAlert]:
    """Compare current de-vigged implied probability against baseline snapshot window_min ago."""
    stmt = (
        select(MarketSnapshotRecord)
        .where(MarketSnapshotRecord.match_id == match_id)
        .order_by(MarketSnapshotRecord.captured_at.asc(), MarketSnapshotRecord.id.asc())
    )
    rows = list((await session.execute(stmt)).scalars().all())
    if len(rows) < 2:
        return []

    by_sel: dict[str, list[MarketSnapshotRecord]] = defaultdict(list)
    for row in rows:
        if row.selection_id:
            by_sel[row.selection_id].append(row)

    alerts: list[SteamAlert] = []
    win_min = max(1, int(window_min))
    thresh = max(0.1, float(threshold_pct))

    for sel_id, snaps in by_sel.items():
        if len(snaps) < 2:
            continue
        latest = snaps[-1]
        latest_ts = _as_utc(latest.captured_at)
        cutoff = latest_ts - timedelta(minutes=win_min)

        prior_before_cutoff = [s for s in snaps[:-1] if _as_utc(s.captured_at) <= cutoff]
        if prior_before_cutoff:
            baseline = prior_before_cutoff[-1]
        else:
            baseline = snaps[0]

        if baseline.id == latest.id:
            continue

        old_prob = float(baseline.implied_prob_devig or 0.0)
        new_prob = float(latest.implied_prob_devig or 0.0)
        if old_prob <= 0.0 or new_prob <= 0.0:
            continue

        delta_pct = round((new_prob - old_prob) * 100.0, 2)
        if abs(delta_pct) < thresh:
            continue

        direction = "for" if delta_pct > 0 else "against"
        alert = SteamAlert(
            match_id=match_id,
            market_id=str(latest.market_id or ""),
            selection_id=sel_id,
            match_label=match_label or match_id,
            round_label=str(latest.round_label or "Toàn trận"),
            market_name=str(latest.market_name or ""),
            selection_name=str(latest.selection_name or ""),
            old_odds=float(baseline.decimal_odds or 1.0),
            new_odds=float(latest.decimal_odds or 1.0),
            old_prob=old_prob,
            new_prob=new_prob,
            delta_prob_pct=delta_pct,
            direction=direction,
            window_min=win_min,
            detected_at=latest_ts,
        )
        if direction == "against":
            record_adverse_steam(alert)
        alerts.append(alert)

    return alerts
