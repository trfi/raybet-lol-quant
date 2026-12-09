"""Pre-match steam move detection and adverse sharp-money cache."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re
import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.models import MarketSnapshotRecord

ADVERSE_STEAM_TTL_SEC = 60.0 * 60.0
STEAM_NOTIFY_COOLDOWN_SEC = 30.0 * 60.0

MARQUEE_PUBLIC_BRANDS: tuple[str, ...] = (
    "T1",
    "G2",
    "BLG",
    "Gen.G",
    "TES",
    "HLE",
    "DK",
    "FNC",
    "WBG",
    "JDG",
    "KC",
)
_MARQUEE_TOKEN_RE = re.compile(
    r"(?:^|[\s\-+:/()\[\]])(?:"
    + "|".join(
        re.escape(b.lower())
        for b in (*MARQUEE_PUBLIC_BRANDS, "geng", "g2 esports", "bilibili gaming", "top esports", "hanwha life", "dplus kia", "fnatic", "weibo gaming", "jd gaming", "karmine corp")
    )
    + r")(?:$|[\s\-+:/()\[\]])",
    re.IGNORECASE,
)


def is_marquee_brand_selection(selection_name: str) -> bool:
    text = (selection_name or "").strip()
    return bool(text and _MARQUEE_TOKEN_RE.search(text))


def classify_steam_movement(
    *,
    selection_name: str,
    old_prob: float,
    delta_prob_pct: float,
    window_min: int,
) -> str:
    if (
        0.0 < float(delta_prob_pct) < 6.5
        and int(window_min) >= 20
        and float(old_prob) >= 0.50
        and is_marquee_brand_selection(selection_name)
    ):
        return "public_brand_drift"
    return "sharp_steam"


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
    snapshot_id: int = 0
    movement_classification: str = "sharp_steam"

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
            "snapshot_id": self.snapshot_id,
            "movement_classification": self.movement_classification,
        }


@dataclass(frozen=True)
class SteamMarketSummary:
    match_id: str
    market_id: str
    round_label: str
    market_name: str
    window_min: int
    primary_alert: SteamAlert
    counter_alert: SteamAlert | None
    max_snapshot_id: int
    is_adverse_to_user: bool
    user_context_tag: str = ""


_adverse_steam_cache: dict[tuple[str, str], tuple[float, SteamAlert]] = {}
_notify_cooldowns: dict[tuple[str, str], float] = {}
_last_notified_snapshot_id: dict[tuple[str, str], int] = {}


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
    _last_notified_snapshot_id.clear()


def _is_primary_round(round_label: str) -> bool:
    norm = (round_label or "").strip().lower()
    return norm in {"", "toàn trận", "full", "match", "r1", "map 1", "game 1", "ván 1"}


def mark_and_filter_unnotified_markets(
    match_id: str,
    summaries: list[SteamMarketSummary],
    *,
    cooldown_sec: float = STEAM_NOTIFY_COOLDOWN_SEC,
) -> list[SteamMarketSummary]:
    """Skip markets whose latest snapshot was already notified or that are still in cooldown."""
    fresh: list[SteamMarketSummary] = []
    for item in summaries:
        key = (str(match_id), str(item.market_id))
        if item.max_snapshot_id > 0 and _last_notified_snapshot_id.get(key) == item.max_snapshot_id:
            continue
        if not should_notify_steam(match_id, item.market_id, cooldown_sec=cooldown_sec):
            continue
        if item.max_snapshot_id > 0:
            _last_notified_snapshot_id[key] = item.max_snapshot_id
        fresh.append(item)
    return fresh


def build_telegram_steam_batch(
    alerts: list[SteamAlert],
    *,
    data_reliability: float,
    active_signal_sel_ids: set[str] | None = None,
    pending_bet_sel_ids: set[str] | None = None,
    min_reliability: float = 0.40,
    cooldown_sec: float = STEAM_NOTIFY_COOLDOWN_SEC,
) -> list[SteamMarketSummary]:
    """Group 2-way mirror alerts into 1 entry per market, apply noise filtering, and dedup snapshots."""
    if not alerts:
        return []

    sig_ids = {str(x) for x in (active_signal_sel_ids or set()) if x}
    pending_ids = {str(x) for x in (pending_bet_sel_ids or set()) if x}

    by_market: dict[str, list[SteamAlert]] = defaultdict(list)
    for alert in alerts:
        mkey = alert.market_id or f"{alert.round_label}::{alert.market_name}"
        by_market[mkey].append(alert)

    match_id = alerts[0].match_id
    candidates: list[SteamMarketSummary] = []
    for mkey, group in by_market.items():
        for_alerts = [a for a in group if a.direction == "for"]
        against_alerts = [a for a in group if a.direction == "against"]

        if for_alerts:
            primary = max(for_alerts, key=lambda a: a.delta_prob_pct)
            counter = min(against_alerts, key=lambda a: a.delta_prob_pct) if against_alerts else None
        else:
            primary = max(group, key=lambda a: abs(a.delta_prob_pct))
            counter = None

        in_pending = any(a.selection_id in pending_ids for a in group)
        in_signals = any(a.selection_id in sig_ids for a in group)

        adverse_pending = any(a.direction == "against" and a.selection_id in pending_ids for a in group)
        adverse_signal = any(a.direction == "against" and a.selection_id in sig_ids for a in group)
        is_adverse_to_user = adverse_pending or adverse_signal

        user_tag = ""
        if adverse_pending and adverse_signal:
            user_tag = "Đơn chờ & Tín hiệu"
        elif adverse_pending:
            user_tag = "Đơn đang chờ"
        elif adverse_signal:
            user_tag = "Tín hiệu Tier S/A/B"

        if primary.movement_classification == "public_brand_drift":
            brand_tag = "Dòng tiền đám đông (Brand Tax)"
            user_tag = f"{user_tag} • {brand_tag}" if user_tag else brand_tag

        keep_for_telegram = (in_pending or in_signals) or (
            float(data_reliability) >= float(min_reliability) and _is_primary_round(primary.round_label)
        )
        if not keep_for_telegram:
            continue

        max_snap_id = max((int(a.snapshot_id or 0) for a in group), default=0)
        candidates.append(
            SteamMarketSummary(
                match_id=match_id,
                market_id=mkey,
                round_label=primary.round_label,
                market_name=primary.market_name,
                window_min=primary.window_min,
                primary_alert=primary,
                counter_alert=counter,
                max_snapshot_id=max_snap_id,
                is_adverse_to_user=is_adverse_to_user,
                user_context_tag=user_tag,
            )
        )

    return mark_and_filter_unnotified_markets(match_id, candidates, cooldown_sec=cooldown_sec)


async def detect_steam_moves(
    session: AsyncSession,
    match_id: str,
    threshold_pct: float = 5.0,
    window_min: int = 30,
    *,
    match_label: str = "",
    now_utc: datetime | None = None,
    max_snapshot_age_min: float = 15.0,
) -> list[SteamAlert]:
    """Compare fresh de-vigged implied probability against baseline snapshot window_min ago."""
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
    ref_now = _as_utc(now_utc) if now_utc is not None else datetime.now(timezone.utc)
    max_age = timedelta(minutes=max(1.0, float(max_snapshot_age_min)))

    for sel_id, snaps in by_sel.items():
        if len(snaps) < 2:
            continue
        latest = snaps[-1]
        latest_ts = _as_utc(latest.captured_at)
        if (ref_now - latest_ts) > max_age:
            continue

        cutoff = ref_now - timedelta(minutes=win_min)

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
        sel_name = str(latest.selection_name or "")
        movement_cls = classify_steam_movement(
            selection_name=sel_name,
            old_prob=old_prob,
            delta_prob_pct=delta_pct,
            window_min=win_min,
        )
        alert = SteamAlert(
            match_id=match_id,
            market_id=str(latest.market_id or ""),
            selection_id=sel_id,
            match_label=match_label or match_id,
            round_label=str(latest.round_label or "Toàn trận"),
            market_name=str(latest.market_name or ""),
            selection_name=sel_name,
            old_odds=float(baseline.decimal_odds or 1.0),
            new_odds=float(latest.decimal_odds or 1.0),
            old_prob=old_prob,
            new_prob=new_prob,
            delta_prob_pct=delta_pct,
            direction=direction,
            window_min=win_min,
            detected_at=latest_ts,
            snapshot_id=int(latest.id or 0),
            movement_classification=movement_cls,
        )
        if direction == "against":
            record_adverse_steam(alert)
        alerts.append(alert)

    return alerts
