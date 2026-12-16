"""Canonical Auto-Bet decision reason taxonomy and legacy reason_vi parser."""
from __future__ import annotations

import re

REASON_ORDER: tuple[str, ...] = (
    "low_win_prob",
    "low_ev",
    "low_reliability",
    "decision_risk",
    "tier_disallowed",
    "time_window",
    "adverse_steam",
    "blocked_risk",
    "blocked_execution",
    "outright",
    "other",
)

REASON_LABELS: dict[str, str] = {
    "low_win_prob": "Tỉ lệ thắng thấp",
    "low_ev": "EV thấp",
    "low_reliability": "Độ tin cậy thấp",
    "decision_risk": "Cảnh báo rủi ro AI",
    "tier_disallowed": "Tier không cho phép",
    "time_window": "Cửa sổ thời gian",
    "adverse_steam": "Steam ngược chiều",
    "blocked_risk": "Chặn vốn / Stop-Loss",
    "blocked_execution": "Chặn thực thi / Odds",
    "outright": "Chung cuộc / Outright",
    "duplicate": "Chống trùng",
    "placed": "Đã đặt",
    "other": "Lý do khác",
}

_WIN_PROB_RE = re.compile(r"Tỉ lệ thắng\s+(\d+(?:\.\d+)?)%", re.IGNORECASE)
_EV_PCT_RE = re.compile(r"EV\s+([+-]?\d+(?:\.\d+)?)%", re.IGNORECASE)


def classify_reason_code(
    reason_vi: str | None,
    *,
    outcome: str = "skipped",
    explicit_code: str | None = None,
) -> str:
    code = str(explicit_code or "").strip().lower()
    if code and code in REASON_LABELS:
        return code

    out = str(outcome or "").strip().lower()
    if out == "placed":
        return "placed"

    text = str(reason_vi or "").strip().lower()
    if not text:
        return "blocked_execution" if out == "blocked" else "other"

    if "khóa chống vào trùng" in text or "đã vào kèo/lựa chọn này trước đó" in text:
        return "duplicate"
    if "tỉ lệ thắng" in text and "thấp hơn ngưỡng" in text:
        return "low_win_prob"
    if text.startswith("ev ") and "thấp hơn ngưỡng" in text:
        return "low_ev"
    if "độ tin cậy dữ liệu thấp" in text:
        return "low_reliability"
    if "rủi ro biến động trận đấu" in text or "cảnh báo rủi ro ai" in text:
        return "decision_risk"
    if "không nằm trong danh sách cho phép" in text and "tier" in text:
        return "tier_disallowed"
    if (
        "còn quá sớm trước giờ thi đấu" in text
        or "quá sát giờ thi đấu" in text
        or "cửa sổ thời gian" in text
    ):
        return "time_window"
    if "steam move" in text:
        return "adverse_steam"
    if "chung cuộc/đặc biệt" in text or "chung cuộc" in text and "outright" in text:
        return "outright"
    if "stop-loss" in text or "cắt lỗ ngày" in text or "vượt trần vốn ngày" in text:
        return "blocked_risk"
    if out == "blocked" or "odds biến động" in text or "tạm khóa trên raybet" in text:
        return "blocked_execution"
    return "other"


def reason_label(reason_code: str) -> str:
    return REASON_LABELS.get(reason_code, REASON_LABELS["other"])


def extract_metrics_from_reason(reason_vi: str | None) -> tuple[float | None, float | None]:
    text = str(reason_vi or "")
    win_prob: float | None = None
    ev_pct: float | None = None

    m_wp = _WIN_PROB_RE.search(text)
    if m_wp:
        try:
            win_prob = round(float(m_wp.group(1)) / 100.0, 4)
        except ValueError:
            win_prob = None

    m_ev = _EV_PCT_RE.search(text)
    if m_ev:
        try:
            ev_pct = round(float(m_ev.group(1)), 2)
        except ValueError:
            ev_pct = None

    return win_prob, ev_pct
