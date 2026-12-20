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
from backend.engine.kelly import _fold_text, classify_correlation_group

ADVERSE_STEAM_TTL_SEC = 60.0 * 60.0
STEAM_NOTIFY_COOLDOWN_SEC = 30.0 * 60.0
OPENING_DRIFT_MIN_PCT = 8.0
OPENING_DRIFT_MULTIPLIER = 1.6
TOTAL_MAPS_SWEEP_PROB_THRESHOLD = 0.35

_FULL_MATCH_ROUNDS = frozenset({"", "toàn trận", "full", "match"})
_MATCH_WINNER_NAMES = frozenset({"doi thang", "winner", "match winner", "match_winner"})
_STEAM_SIDE_MARKETS = frozenset({
    "match_winner", "map_winner", "map_handicap", "exact_map_score",
    "kill_handicap", "tower_handicap", "dragon_handicap", "first_inhibitor",
    "race_to_kills_winner", "race_to_kills_handicap",
    "first_blood", "first_tower", "first_dragon", "first_herald", "first_baron",
})
_SHARP_STEAM_WARNING_MARKER = "Sharp Steam ngược chiều"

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
    basis: str = "window_30m"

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
            "basis": self.basis,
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
_adverse_side_steam_cache: dict[tuple[str, str], tuple[float, SteamAlert]] = {}
_notify_cooldowns: dict[tuple[str, str], float] = {}
_last_notified_snapshot_id: dict[tuple[str, str], int] = {}


def _as_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def is_full_match_winner(
    round_label: str | None,
    market_category: str | None,
    market_name: str | None,
    line: Any = "",
) -> bool:
    if (round_label or "").strip().lower() not in _FULL_MATCH_ROUNDS:
        return False
    if (market_category or "main").strip().lower() != "main":
        return False
    if line is not None and str(line).strip() != "":
        return False
    return _fold_text(market_name or "") in _MATCH_WINNER_NAMES


def _resolve_match_teams(team_a: str, team_b: str, match_label: str) -> tuple[str, str]:
    ta, tb = (team_a or "").strip(), (team_b or "").strip()
    if ta or tb:
        return ta, tb
    parts = re.split(r"\s+vs\.?\s+", (match_label or "").strip(), maxsplit=1, flags=re.IGNORECASE)
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip()
    return "", ""


def _match_side_key(selection_name: str, team_a: str, team_b: str) -> str:
    f_sel = _fold_text(selection_name)
    if not f_sel:
        return ""
    fa, fb = _fold_text(team_a), _fold_text(team_b)
    pos_a = f_sel.find(fa) if fa else -1
    pos_b = f_sel.find(fb) if fb else -1
    if pos_a != -1 and (pos_b == -1 or pos_a <= pos_b):
        return "side:A"
    if pos_b != -1:
        return "side:B"
    return ""


def _is_over_selection(selection_name: str) -> bool:
    sel = (selection_name or "").strip()
    if not sel:
        return False
    f_sel = _fold_text(sel)
    if sel.startswith("<") or any(k in f_sel for k in ("under", "xiu", "nho")):
        return False
    return sel.startswith(">") or any(k in f_sel for k in ("over", "tai", "lon"))


def _is_steam_side_market(market_type: str) -> bool:
    return market_type in _STEAM_SIDE_MARKETS or (
        market_type.startswith("race_to_") and market_type.endswith(("_winner", "_handicap"))
    )


def resolve_selection_side_key(
    *,
    correlation_group: str = "",
    market_type: str = "",
    round_label: str = "",
    selection_name: str = "",
    team_a: str = "",
    team_b: str = "",
    match_label: str = "",
) -> str:
    if correlation_group in {"side:A", "side:B"}:
        return correlation_group
    mt = (market_type or "").strip().lower()
    if mt and not _is_steam_side_market(mt):
        return ""
    ta, tb = _resolve_match_teams(team_a, team_b, match_label)
    if mt == "exact_map_score":
        grp = classify_correlation_group(mt, round_label, selection_name, ta, tb)
        return grp if grp in {"side:A", "side:B"} else ""
    if _is_steam_side_market(mt) or (not mt and selection_name and (ta or tb)):
        return _match_side_key(selection_name, ta, tb)
    return ""


def _purge_expired(now_mono: float | None = None) -> None:
    now = now_mono if now_mono is not None else time.monotonic()
    for cache in (_adverse_steam_cache, _adverse_side_steam_cache):
        expired_keys = [k for k, (exp, _) in cache.items() if exp <= now]
        for k in expired_keys:
            cache.pop(k, None)


def record_adverse_steam(alert: SteamAlert, *, ttl_sec: float = ADVERSE_STEAM_TTL_SEC) -> None:
    now = time.monotonic()
    _purge_expired(now)
    _adverse_steam_cache[(alert.match_id, alert.selection_id)] = (now + max(1.0, float(ttl_sec)), alert)


def record_adverse_side_steam(
    alert: SteamAlert,
    side_key: str,
    *,
    market_category: str = "main",
    line: Any = "",
    ttl_sec: float = ADVERSE_STEAM_TTL_SEC,
) -> bool:
    if alert.direction != "against" or alert.movement_classification != "sharp_steam":
        return False
    if side_key not in {"side:A", "side:B"}:
        return False
    if not is_full_match_winner(alert.round_label, market_category, alert.market_name, line):
        return False
    now = time.monotonic()
    _purge_expired(now)
    _adverse_side_steam_cache[(str(alert.match_id), side_key)] = (now + max(1.0, float(ttl_sec)), alert)
    return True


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


def get_adverse_side_steam_flag(match_id: str, side_key: str) -> SteamAlert | None:
    if side_key not in {"side:A", "side:B"}:
        return None
    now = time.monotonic()
    key = (str(match_id), side_key)
    entry = _adverse_side_steam_cache.get(key)
    if entry is None:
        return None
    expires_at, alert = entry
    if expires_at <= now:
        _adverse_side_steam_cache.pop(key, None)
        return None
    return alert


def get_match_adverse_side_steam_flags(match_id: str) -> dict[str, SteamAlert]:
    out: dict[str, SteamAlert] = {}
    for side_key in ("side:A", "side:B"):
        flag = get_adverse_side_steam_flag(match_id, side_key)
        if flag is not None:
            out[side_key] = flag
    return out


def has_adverse_steam(match_id: str, selection_id: str) -> bool:
    return get_adverse_steam_flag(match_id, selection_id) is not None


def find_adverse_steam_hit(
    match_id: str,
    selection_id: str,
    *,
    correlation_group: str = "",
    market_type: str = "",
    round_label: str = "",
    selection_name_vi: str = "",
    team_a: str = "",
    team_b: str = "",
) -> tuple[str, SteamAlert] | None:
    direct = get_adverse_steam_flag(match_id, selection_id)
    if direct is not None:
        return "direct", direct

    side_key = resolve_selection_side_key(
        correlation_group=correlation_group,
        market_type=market_type,
        round_label=round_label,
        selection_name=selection_name_vi,
        team_a=team_a,
        team_b=team_b,
    )
    if side_key:
        side_flag = get_adverse_side_steam_flag(match_id, side_key)
        if side_flag is not None:
            return "side", side_flag

    if (market_type or "").strip().lower() == "total_maps_ou" and _is_over_selection(selection_name_vi):
        sweep_candidates = [
            flag
            for flag in get_match_adverse_side_steam_flags(match_id).values()
            if float(flag.new_prob) < TOTAL_MAPS_SWEEP_PROB_THRESHOLD
        ]
        if sweep_candidates:
            return "total_maps_over", min(sweep_candidates, key=lambda f: f.new_prob)

    return None


def steam_span_note(flag: SteamAlert) -> str:
    return " so với giá mở cửa" if flag.basis == "opening" else f" trong {flag.window_min}p"


def format_adverse_steam_warning(kind: str, flag: SteamAlert) -> str:
    span = steam_span_note(flag)
    detail = f"{flag.selection_name}: {flag.old_odds:.2f} → {flag.new_odds:.2f}, {flag.delta_prob_pct:+.1f}%{span}"
    if kind == "direct":
        return f"⚠️ {_SHARP_STEAM_WARNING_MARKER} ({detail})"
    if kind == "total_maps_over":
        return f"⚠️ {_SHARP_STEAM_WARNING_MARKER} kèo chính — nguy cơ quét trắng ({detail})"
    return f"⚠️ {_SHARP_STEAM_WARNING_MARKER} kèo chính ({detail})"


def apply_adverse_steam_warnings(
    predictions: list[dict[str, Any]],
    match_id: str,
    *,
    team_a: str = "",
    team_b: str = "",
) -> int:
    flagged = 0
    for pred in predictions:
        hit = find_adverse_steam_hit(
            match_id,
            str(pred.get("selection_id") or ""),
            market_type=str(pred.get("market_type") or ""),
            round_label=str(pred.get("round_label") or ""),
            selection_name_vi=str(pred.get("selection_name_vi") or pred.get("selection_name") or ""),
            team_a=str(pred.get("team_a") or team_a),
            team_b=str(pred.get("team_b") or team_b),
        )
        raw_warnings = pred.get("warnings")
        cleaned = [
            w for w in (raw_warnings if isinstance(raw_warnings, list) else [])
            if _SHARP_STEAM_WARNING_MARKER not in str(w)
        ]
        if hit is not None:
            cleaned.append(format_adverse_steam_warning(*hit))
            flagged += 1
        pred["warnings"] = cleaned
    return flagged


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
    _adverse_side_steam_cache.clear()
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
    opening_threshold_pct: float | None = None,
    match_label: str = "",
    team_a: str = "",
    team_b: str = "",
    now_utc: datetime | None = None,
    max_snapshot_age_min: float = 15.0,
) -> list[SteamAlert]:
    """Compare fresh de-vigged implied probability against short-window and opening baselines."""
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
    adverse_candidates: list[tuple[SteamAlert, MarketSnapshotRecord]] = []
    win_min = max(1, int(window_min))
    thresh = max(0.1, float(threshold_pct))
    open_thresh = (
        max(0.1, float(opening_threshold_pct))
        if opening_threshold_pct is not None
        else max(OPENING_DRIFT_MIN_PCT, thresh * OPENING_DRIFT_MULTIPLIER)
    )
    ref_now = _as_utc(now_utc) if now_utc is not None else datetime.now(timezone.utc)
    max_age = timedelta(minutes=max(1.0, float(max_snapshot_age_min)))
    resolved_a, resolved_b = _resolve_match_teams(team_a, team_b, match_label)

    for sel_id, snaps in by_sel.items():
        if len(snaps) < 2:
            continue
        latest = snaps[-1]
        latest_ts = _as_utc(latest.captured_at)
        if (ref_now - latest_ts) > max_age:
            continue

        new_prob = float(latest.implied_prob_devig or 0.0)
        if new_prob <= 0.0:
            continue

        cutoff = ref_now - timedelta(minutes=win_min)
        prior_before_cutoff = [s for s in snaps[:-1] if _as_utc(s.captured_at) <= cutoff]
        baseline = prior_before_cutoff[-1] if prior_before_cutoff else snaps[0]
        opening_snap = next((s for s in snaps if getattr(s, "is_opening", False)), snaps[0])

        candidates: list[tuple[float, str, MarketSnapshotRecord, float, float]] = []
        if baseline.id != latest.id:
            base_prob = float(baseline.implied_prob_devig or 0.0)
            if base_prob > 0.0:
                base_delta = round((new_prob - base_prob) * 100.0, 2)
                if abs(base_delta) >= thresh:
                    candidates.append((abs(base_delta), "window_30m", baseline, base_prob, base_delta))

        if opening_snap.id != latest.id:
            open_prob = float(opening_snap.implied_prob_devig or 0.0)
            if open_prob > 0.0:
                open_delta = round((new_prob - open_prob) * 100.0, 2)
                if abs(open_delta) >= open_thresh:
                    candidates.append((abs(open_delta), "opening", opening_snap, open_prob, open_delta))

        if not candidates:
            continue

        _, basis, chosen_snap, old_prob, delta_pct = max(candidates, key=lambda c: c[0])
        alert_window_min = (
            max(win_min, int(round((latest_ts - _as_utc(chosen_snap.captured_at)).total_seconds() / 60.0)))
            if basis == "opening"
            else win_min
        )
        direction = "for" if delta_pct > 0 else "against"
        sel_name = str(latest.selection_name or "")
        movement_cls = classify_steam_movement(
            selection_name=sel_name,
            old_prob=old_prob,
            delta_prob_pct=delta_pct,
            window_min=alert_window_min,
        )
        alert = SteamAlert(
            match_id=match_id,
            market_id=str(latest.market_id or ""),
            selection_id=sel_id,
            match_label=match_label or match_id,
            round_label=str(latest.round_label or "Toàn trận"),
            market_name=str(latest.market_name or ""),
            selection_name=sel_name,
            old_odds=float(chosen_snap.decimal_odds or 1.0),
            new_odds=float(latest.decimal_odds or 1.0),
            old_prob=old_prob,
            new_prob=new_prob,
            delta_prob_pct=delta_pct,
            direction=direction,
            window_min=alert_window_min,
            detected_at=latest_ts,
            snapshot_id=int(latest.id or 0),
            movement_classification=movement_cls,
            basis=basis,
        )
        if direction == "against" and movement_cls == "sharp_steam":
            adverse_candidates.append((alert, latest))
        alerts.append(alert)

    # Mirror drop on the opponent of a marquee favorite's public_brand_drift is Brand Tax, not sharp steam.
    public_drift_markets = {
        a.market_id
        for a in alerts
        if a.market_id and a.direction == "for" and a.movement_classification == "public_brand_drift"
    }
    for alert, snap in adverse_candidates:
        if alert.market_id and alert.market_id in public_drift_markets:
            continue
        record_adverse_steam(alert)
        if is_full_match_winner(alert.round_label, snap.market_category, alert.market_name, snap.line):
            side_key = _match_side_key(alert.selection_name, resolved_a, resolved_b)
            if side_key:
                record_adverse_side_steam(
                    alert,
                    side_key,
                    market_category=str(snap.market_category or "main"),
                    line=snap.line,
                )

    return alerts
