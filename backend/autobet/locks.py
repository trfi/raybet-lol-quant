"""Daily UTC+7 bankroll locks, anti-duplicate checks, time window, steam guard, and Option 1 correlation tracking."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import get_settings
from backend.db.models import BetLedgerRecord
from backend.scheduler.steam_detector import find_adverse_steam_hit, steam_span_note

VN_TZ = timezone(timedelta(hours=7))
MIN_RAYBET_STAKE_K = 34.0
DELAYED_PREMATCH_GRACE_MINS = 30.0


@dataclass
class DailyRiskState:
    today_date_vn: str
    mode: str
    daily_max_stake_k: float
    today_staked_k: float
    daily_cap_remaining_k: float
    daily_cap_reached: bool
    daily_stop_loss_k: float
    today_realized_pnl_k: float
    stop_loss_tripped: bool
    today_auto_bets_count: int
    paused_reason: str | None


def vn_day_bounds_utc(now_utc: datetime | None = None) -> tuple[str, datetime, datetime]:
    now = now_utc or datetime.now(timezone.utc)
    now_vn = now.astimezone(VN_TZ)
    start_vn = now_vn.replace(hour=0, minute=0, second=0, microsecond=0)
    end_vn = start_vn + timedelta(days=1)
    return start_vn.strftime("%Y-%m-%d"), start_vn.astimezone(timezone.utc), end_vn.astimezone(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


async def compute_daily_risk_state(session: AsyncSession, mode: str | None = None) -> DailyRiskState:
    cfg = get_settings()
    active_mode = (mode or cfg.auto_bet_mode or "dry_run").strip().lower()
    today_str, start_utc, end_utc = vn_day_bounds_utc()

    stmt = select(BetLedgerRecord).where(BetLedgerRecord.mode == active_mode)
    rows = list((await session.execute(stmt)).scalars().all())

    today_staked_k = 0.0
    today_realized_pnl_k = 0.0
    today_count = 0

    for r in rows:
        if r.status == "cancelled":
            continue
        placed = _as_utc(r.placed_at)
        if placed is not None and start_utc <= placed < end_utc:
            today_staked_k += float(r.stake_k or 0.0)
            today_count += 1
        settled = _as_utc(r.settled_at)
        if r.status in {"won", "lost", "void"}:
            ref_dt = settled or placed
            if ref_dt is not None and start_utc <= ref_dt < end_utc:
                today_realized_pnl_k += float(r.profit_k or 0.0)

    daily_max = max(0.0, float(cfg.daily_max_stake_k))
    stop_loss = max(0.0, float(cfg.daily_stop_loss_k))
    remaining = max(0.0, daily_max - today_staked_k) if daily_max > 0 else 999999.0
    cap_reached = daily_max > 0 and remaining < MIN_RAYBET_STAKE_K
    stop_tripped = stop_loss > 0 and today_realized_pnl_k <= -stop_loss

    paused_reason: str | None = None
    if stop_tripped:
        paused_reason = f"Đã chạm giới hạn cắt lỗ ngày ({today_realized_pnl_k:+.1f} K <= -{stop_loss:g} K)"
    elif cap_reached:
        paused_reason = f"Đã chạm trần vốn cược ngày ({today_staked_k:g} / {daily_max:g} K)"
    elif active_mode == "live" and not cfg.allow_live_execution:
        paused_reason = "Chế độ LIVE chưa được mở khóa (allow_live_execution = false)"

    return DailyRiskState(
        today_date_vn=today_str,
        mode=active_mode,
        daily_max_stake_k=round(daily_max, 2),
        today_staked_k=round(today_staked_k, 2),
        daily_cap_remaining_k=round(remaining, 2),
        daily_cap_reached=cap_reached,
        daily_stop_loss_k=round(stop_loss, 2),
        today_realized_pnl_k=round(today_realized_pnl_k, 2),
        stop_loss_tripped=stop_tripped,
        today_auto_bets_count=today_count,
        paused_reason=paused_reason,
    )


def has_duplicate_market_or_selection(
    existing_bets: list[BetLedgerRecord], match_id: str, market_id: str, selection_id: str
) -> bool:
    """Lock 1: blocks exact duplicate selection or market, while allowing all other markets in the same match."""
    for b in existing_bets:
        if b.status == "cancelled":
            continue
        if b.match_id != match_id:
            continue
        if selection_id and b.selection_id == selection_id:
            return True
        if market_id and b.market_id == market_id:
            return True
    return False


def resolve_correlation_group(
    market_type: str, round_label: str, selection_name_vi: str, team_a: str = "", team_b: str = ""
) -> str:
    from backend.engine.kelly import classify_correlation_group

    return classify_correlation_group(market_type, round_label, selection_name_vi, team_a, team_b)


def count_same_correlation_group_bets(
    existing_bets: list[BetLedgerRecord],
    *,
    match_id: str,
    target_group: str,
    team_a: str = "",
    team_b: str = "",
) -> int:
    """Count active/pending bets in the same match belonging to the same correlation group."""
    if not target_group:
        return 0
    count = 0
    for b in existing_bets:
        if b.match_id != match_id or b.status != "pending":
            continue
        mtype = str(getattr(b, "market_type", "") or "")
        grp = resolve_correlation_group(mtype, b.round_label or "Toàn trận", b.selection_name_vi or "", team_a, team_b)
        if grp == target_group:
            count += 1
    return count


def check_quality_lock(
    *,
    tier: str,
    win_prob: float,
    ev_pct: float,
    data_reliability: float,
    is_low_data_warning: bool,
) -> tuple[bool, str]:
    """Lock 3: Tier whitelist + Min Winrate/EV + Low-Reliability/Showmatch exclusion."""
    cfg = get_settings()
    allowed = {t.strip().upper() for t in (cfg.auto_bet_allowed_tiers or []) if t.strip()}
    if tier.upper() not in allowed:
        return False, f"Tier {tier} không nằm trong danh sách cho phép ({', '.join(sorted(allowed)) or 'trống'})"
    if cfg.auto_bet_skip_low_reliability and (is_low_data_warning or data_reliability < cfg.auto_bet_min_reliability):
        return (
            False,
            f"Bỏ qua do độ tin cậy dữ liệu thấp ({data_reliability * 100:.0f}% < {cfg.auto_bet_min_reliability * 100:.0f}%)",
        )
    if win_prob < cfg.auto_bet_min_win_prob:
        return False, f"Tỉ lệ thắng {win_prob * 100:.1f}% thấp hơn ngưỡng {cfg.auto_bet_min_win_prob * 100:.1f}%"
    if ev_pct < cfg.auto_bet_min_ev_pct:
        return False, f"EV {ev_pct:+.2f}% thấp hơn ngưỡng {cfg.auto_bet_min_ev_pct:+.2f}%"
    return True, "Đạt tiêu chuẩn Auto-Bet"


def check_time_to_start_lock(
    start_time: datetime | None,
    *,
    now_utc: datetime | None = None,
    min_mins_before_start: int | None = None,
    max_hours_before_start: float | None = None,
    match_status: str | None = None,
    delayed_prematch_grace_mins: float = DELAYED_PREMATCH_GRACE_MINS,
) -> tuple[bool, str]:
    """Skip bets outside the configured pre-kickoff time window when enabled."""
    norm_status = (match_status or "").strip().lower()
    if norm_status and norm_status != "pre_match":
        return False, "Trận đấu đã bắt đầu hoặc không còn ở trạng thái trước trận (Cửa sổ thời gian)"

    cfg = get_settings()
    min_mins = int(
        min_mins_before_start
        if min_mins_before_start is not None
        else getattr(cfg, "auto_bet_min_mins_before_start", 0)
    )
    max_hours = float(
        max_hours_before_start
        if max_hours_before_start is not None
        else getattr(cfg, "auto_bet_max_hours_before_start", 0.0)
    )
    if start_time is None or (min_mins <= 0 and max_hours <= 0.0):
        return True, ""

    start_utc = _as_utc(start_time)
    now = _as_utc(now_utc) or datetime.now(timezone.utc)
    assert start_utc is not None
    mins_left = (start_utc - now).total_seconds() / 60.0

    if mins_left <= 0.0:
        if (
            norm_status == "pre_match"
            and min_mins <= 0
            and delayed_prematch_grace_mins > 0.0
            and abs(mins_left) <= float(delayed_prematch_grace_mins)
        ):
            return True, ""
        return False, "Trận đấu đã bắt đầu hoặc quá giờ thi đấu (Cửa sổ thời gian)"
    if min_mins > 0 and mins_left < float(min_mins):
        return False, f"Quá sát giờ thi đấu (còn {mins_left:.0f} phút < tối thiểu {min_mins} phút)"
    if max_hours > 0.0 and (mins_left / 60.0) > max_hours:
        return False, f"Còn quá sớm trước giờ thi đấu (còn {mins_left / 60.0:.1f} giờ > tối đa {max_hours:g} giờ)"
    return True, ""


def check_decision_risk_lock(match_rec: Any | None) -> tuple[bool, str]:
    """Skip Auto-Bet when Gemini Decision 2 flagged Tier-2 volatility risk on this match."""
    if match_rec is None:
        return True, ""
    raw = getattr(match_rec, "historical_context_json", None)
    if not raw:
        return True, ""
    try:
        hist = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return True, ""
    if not isinstance(hist, dict):
        return True, ""
    dr = hist.get("decision_risk")
    if isinstance(dr, dict) and bool(dr.get("blocked")):
        reason = str(dr.get("reason_vi") or "").strip()
        if not reason:
            p = float(dr.get("p") or 0.0)
            reason = f"Bỏ qua do rủi ro biến động trận đấu rất cao theo Gemini Decision 2 ({p:.0%})"
        return False, reason
    return True, ""


def check_adverse_steam_lock(
    match_id: str,
    selection_id: str,
    *,
    correlation_group: str = "",
    market_type: str = "",
    round_label: str = "",
    selection_name_vi: str = "",
    team_a: str = "",
    team_b: str = "",
) -> tuple[bool, str]:
    """Skip Auto-Bet when sharp money moved strongly against this selection or its main-market side."""
    cfg = get_settings()
    if not bool(getattr(cfg, "steam_block_adverse_autobet", True)):
        return True, ""
    hit = find_adverse_steam_hit(
        match_id,
        selection_id,
        correlation_group=correlation_group,
        market_type=market_type,
        round_label=round_label,
        selection_name_vi=selection_name_vi,
        team_a=team_a,
        team_b=team_b,
    )
    if hit is None:
        return True, ""
    kind, flag = hit
    span = steam_span_note(flag)
    label = flag.selection_name or selection_name_vi or selection_id
    detail = f"{label}: {flag.old_odds:.2f} → {flag.new_odds:.2f}, {flag.delta_prob_pct:+.1f}%{span}"
    if kind == "direct":
        return False, f"Bỏ qua do Steam Move ngược chiều ({detail})"
    if kind == "total_maps_over":
        return (
            False,
            f"Bỏ qua do Steam Move ngược chiều kèo chính gây nguy cơ quét trắng ({detail}, xác suất còn {flag.new_prob * 100:.1f}%)",
        )
    return False, f"Bỏ qua do Steam Move ngược chiều kèo chính ({detail})"


def format_locks_payload(risk: DailyRiskState) -> dict[str, Any]:
    cfg = get_settings()
    return {
        "anti_duplicate": "strict_selection_and_market",
        "daily_max_stake_k": risk.daily_max_stake_k,
        "today_staked_k": risk.today_staked_k,
        "daily_cap_remaining_k": risk.daily_cap_remaining_k,
        "daily_cap_reached": risk.daily_cap_reached,
        "daily_stop_loss_k": risk.daily_stop_loss_k,
        "today_realized_pnl_k": risk.today_realized_pnl_k,
        "stop_loss_tripped": risk.stop_loss_tripped,
        "allowed_tiers": list(cfg.auto_bet_allowed_tiers),
        "skip_low_reliability": cfg.auto_bet_skip_low_reliability,
        "min_reliability": cfg.auto_bet_min_reliability,
        "correlation_haircut_enabled": bool(getattr(cfg, "correlation_haircut_enabled", True)),
        "correlation_haircut_factor": float(getattr(cfg, "correlation_haircut_factor", 0.7)),
        "time_window_min_mins": int(getattr(cfg, "auto_bet_min_mins_before_start", 0)),
        "time_window_max_hours": float(getattr(cfg, "auto_bet_max_hours_before_start", 0.0)),
    }
