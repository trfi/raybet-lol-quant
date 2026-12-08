from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.providers.raybet.models import DEFAULT_VND_K_EXRATE, RAYBET_IMAGE_CDN

_RAYBET_TZ = timezone(timedelta(hours=8))
_VN_TZ = timezone(timedelta(hours=7))

FALLBACK_VI_NAMES: dict[str, str] = {
    "Winner": "Đội thắng",
    "Correct Map Score": "Tỷ số bản đồ chính xác",
    "Match Handicap": "Điểm chấp bản đồ",
    "Total Maps": "Tổng số bản đồ lớn nhỏ",
    "Kill Handicap": "Điểm chấp số mạng giết địch",
    "Total Kills": "Giết địch tổng số",
    "Total Kills Within 10 Minutes": "Giết địch tổng số trước phút 10:00",
    "$T1 Total Kills": "$T1 Giết địch tổng số",
    "$T2 Total Kills": "$T2 Giết địch tổng số",
    "First Team to Get 5 Kills": "Đội nào giết được 5 mạng trước",
    "First Team to Get 10 Kills": "Đội nào giết được 10 mạng trước",
    "Kill Handicap When First Team Get 5 Kills": "Điểm chấp số mạng giết khi đội đầu tiên giết được 5 mạng",
    "Total Kills  When First Team Get 5 Kills": "Tổng số mạng giết lớn nhỏ khi đội đầu tiên giết được 5 mạng",
    "Kill Handicap When First Team Get 10 Kills": "Điểm chấp số mạng khi đội đầu tiên đạt 10 kills",
    "Total Kills  When First Team Get 10 Kills": "Tổng số mạng giết lớn nhỏ khi đội đầu tiên giết được 10 mạng",
    "Individual Highest Total Kills When First Team Get 5 Kills": "Khi đội đầu tiên giết 5 mạng thì chỉ số giết địch của cá nhân cao nhất",
    "Individual Highest Total Kills When First Team Get 10 Kills": "Khi đội đầu tiên giết 10 mạng thì chỉ số giết địch của cá nhân cao nhất",
    "Individual Highest Total Kills": "Cá nhân giết địch tổng số nhiều nhất",
    "Support Role Total Kills": "Vị trí hỗ trợ giết địch tổng số",
    "Individual Highest Total Deaths": "Chỉ số chết cá nhân cao nhất",
    "Champions Survived When Nexus Destroyed": "Tổng số tướng còn sống khi phá hủy nhà chính",
    "Total Kills Odd/Even": "Giết địch tổng số chẵn lẻ",
    "Duration (Minutes)": "Thời gian",
    "Draw First Blood": "Giết mạng đầu tiên",
    "Slain the First Dragon": "Giết rồng nguyên tố đầu tiên",
    "Total Dragons Slain": "Tổng số rồng nguyên tố bị giết",
    "Obtain Dragon Soul": "Nhận được Long hồn",
    "Slain the First Baron": "Giết Baron Nashor đầu tiên",
    "Total Barons Slain": "Giết Baron Nashor tổng số",
    "Tower Destroyed Handicap": "Điểm chấp phá hủy trụ",
    "Total Towers Destroyed": "Tổng số trụ bị phá hủy",
    "Total Inhibitors Destroy": "Tổng số nhà lính bị phá hủy",
}

_PROP_MARKET_TYPES: dict[str, str] = {
    "Kill Handicap": "kill_handicap",
    "Total Kills": "total_kills_ou",
    "Total Kills Within 10 Minutes": "pre_10m_kills_ou",
    "$T1 Total Kills": "team_total_kills_ou",
    "$T2 Total Kills": "team_total_kills_ou",
    "First Team to Get 5 Kills": "race_to_5_kills_winner",
    "First Team to Get 10 Kills": "race_to_10_kills_winner",
    "Kill Handicap When First Team Get 5 Kills": "race_to_5_kills_handicap",
    "Kill Handicap When First Team Get 10 Kills": "race_to_10_kills_handicap",
    "Total Kills  When First Team Get 5 Kills": "race_to_5_kills_total_ou",
    "Total Kills  When First Team Get 10 Kills": "race_to_10_kills_total_ou",
    "Individual Highest Total Kills When First Team Get 5 Kills": "race_5_max_player_kills_ou",
    "Individual Highest Total Kills When First Team Get 10 Kills": "race_10_max_player_kills_ou",
    "Individual Highest Total Kills": "max_player_kills_ou",
    "Support Role Total Kills": "support_total_kills_ou",
    "Individual Highest Total Deaths": "max_player_deaths_ou",
    "Champions Survived When Nexus Destroyed": "surviving_champions_ou",
    "Total Kills Odd/Even": "kills_odd_even",
}


def parse_raybet_time(raw: str | None) -> datetime | None:
    if not raw or not str(raw).strip():
        return None
    text = str(raw).strip().replace(" ", "T")
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_RAYBET_TZ)
        return dt.astimezone(_VN_TZ)
    except ValueError:
        return None


def format_logo_url(raw_path: str | None) -> str:
    if not raw_path:
        return ""
    s = str(raw_path).strip()
    if not s:
        return ""
    if s.startswith("http://") or s.startswith("https://"):
        return s
    return f"{RAYBET_IMAGE_CDN}{s if s.startswith('/') else '/' + s}"


def parse_bo_format(round_raw: Any) -> tuple[int, str]:
    s = str(round_raw or "bo3").strip().upper()
    m = re.search(r"([12357])", s)
    bo = int(m.group(1)) if m else 3
    return bo, f"BO{bo}"


def map_stage_to_round(stage: str | None) -> tuple[str, str]:
    st = str(stage or "final").strip().lower()
    if st in {"", "final", "full", "match"}:
        return "full", "Toàn trận"
    if re.fullmatch(r"r[1-7]", st):
        return st, st.upper()
    return st, st.upper()


def calc_stake_limits_k(
    bet_limit: list[Any] | tuple[Any, ...] | None,
    exrate: float = DEFAULT_VND_K_EXRATE,
    decimal_odds: float = 1.0,
    is_live: bool = False,
    user_max_stake_pct: float = 0.0,
    user_max_bonus_k: float = 0.0,
) -> tuple[float, float, tuple[int, int]]:
    raw_min = int(bet_limit[0]) if bet_limit and len(bet_limit) >= 1 else 10
    raw_max = int(bet_limit[1]) if bet_limit and len(bet_limit) >= 2 else 1000
    rate = exrate if exrate > 0 else DEFAULT_VND_K_EXRATE
    min_k = float(math.ceil(raw_min / rate))
    base_max = math.floor(raw_max / rate)
    risk_cap = _calc_live_risk_cap(base_max, decimal_odds) if is_live else base_max
    stake_cap = math.floor(base_max * user_max_stake_pct * 0.01) if user_max_stake_pct > 0 else base_max
    bonus_cap = math.floor(user_max_bonus_k / decimal_odds) if (user_max_bonus_k > 0 and decimal_odds > 0) else base_max
    max_k = float(max(min_k, min(base_max, risk_cap, stake_cap, bonus_cap)))
    return min_k, max_k, (raw_min, raw_max)


def _calc_live_risk_cap(max_k: int, odds: float) -> int:
    for threshold, factor in ((7.0, 0.6), (5.0, 0.7), (4.0, 0.8), (3.0, 0.9)):
        if odds > threshold:
            return math.floor(max_k * factor)
    return max_k


def resolve_market_type_and_category(en_template: str, round_key: str, tag: str) -> tuple[str, str]:
    en = (en_template or "").strip()
    is_full = round_key == "full"
    if en == "Winner" and tag == "win":
        return ("match_winner" if is_full else "map_winner"), "main"
    if en == "Correct Map Score" or tag == "crs":
        return "exact_map_score", "main"
    if en == "Match Handicap":
        return "map_handicap", "main"
    if en == "Total Maps":
        return "total_maps_ou", "main"
    slug = _PROP_MARKET_TYPES.get(en) or re.sub(r"[^a-z0-9]+", "_", en.lower()).strip("_") or "other_prop"
    return slug, "prop"
