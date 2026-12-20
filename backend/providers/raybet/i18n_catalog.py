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
    "Destroy First Tower": "Phá hủy trụ đầu tiên",
    "Destroyed the First Tower": "Phá hủy trụ đầu tiên",
    "Destroyed the First Tower (Fight for Side)": "Phá hủy trụ đầu tiên (tranh chấp phe)",
    "Destroyed the First Inhibitor": "Phá hủy nhà lính đầu tiên",
    "Destroy First Barrack": "Phá hủy nhà lính đầu tiên",
    "Dragons Slain Handicap": "Điểm chấp số rồng bị giết",
    "1st Elemental Dragon Attribute": "Thuộc tính rồng nguyên tố đầu tiên là",
    "First Elemental Dragon Attribute": "Thuộc tính rồng nguyên tố đầu tiên là",
    "2nd Elemental Dragon Attribute": "Thuộc tính rồng nguyên tố thứ 2 là",
    "3rd Elemental Dragon Attribute": "Thuộc tính rồng nguyên tố thứ 3 là",
    "First Dragon Slain Time (Minutes)": "Thời gian giết rồng đầu tiên (phút)",
    "First dragon Slain time (minute)": "Thời gian giết rồng nguyên tố đầu tiên",
    "Elemental Dragon": "Rồng nguyên tố",
    "Kill the First Rift Herald": "Giết sứ giả khe nứt đầu tiên",
    "Kill the Second Rift Herald": "Giết sứ giả khe nứt thứ 2",
    "First Rift Herald Summoned Location": "Vị trí triệu hồi sứ giả khe nứt đầu tiên",
    "First Tower Destroy Location": "Vị trí phá hủy trụ đầu tiên",
    "First Tower Destroyed Location": "Vị trí phá hủy trụ đầu tiên",
    "First Tower Destroyed Time (Minutes)": "Thời gian phá hủy trụ đầu tiên (phút)",
    "First Tower Destroyed Within 13 Minutes": "Phá hủy trụ đầu tiên trước phút 13",
    "First Tier 3 Tower Destroy Location": "Vị trí phá hủy trụ bậc 3 đầu tiên",
    "First Voidborn Scuttler Spawn Location": "Vị trí xuất hiện Cua kì cục hư không đầu tiên",
    "Inhibitor Respawn Occur": "Xuất hiện phục hồi nhà lính",
    "Last Killed Champion Role": "Vị trí tướng bị giết cuối cùng",
    "Last Killed Champion Role upon Slaying the First Baron": "Vị trí tướng bị giết cuối cùng khi giết Baron đầu tiên",
    "Map With Fastest Atakhan Slain": "Bản đồ giết Atakhan nhanh nhất",
    "Group Alpha Winner": "Đội thắng Nhóm Alpha",
    "Group Omega Winner": "Đội thắng Nhóm Omega",
    "Blue Side Support Role Brought Summoner Skills": "Vị trí hỗ trợ bên xanh mang phép bổ trợ",
    "Elder Dragon Spawned": "Rồng Ngàn Tuổi xuất hiện",
    "Elder Dragon To Be Slayed": "Rồng Ngàn Tuổi bị giết",
    "Drake to Be Stolen": "Rồng bị cướp",
    "First Baron's Form": "Hình thái Baron đầu tiên",
    "Atakhan's Form": "Hình thái Atakhan",
    "Atakhan Spawn Location": "Vị trí xuất hiện Atakhan",
    "Atakhan Slain Time (minutes)": "Thời gian giết Atakhan (phút)",
    "First High Ground Tower Destroy Location": "Vị trí phá hủy trụ nhà lính đầu tiên",
    "First High GRound Tower Destroy Location": "Vị trí phá hủy trụ nhà lính đầu tiên",
    "First Inhibitor Destroy Location": "Vị trí phá hủy nhà lính đầu tiên",
    "Total Members to Gain Hand of Baron Buff upon Slaying the First Baron": "Tổng số người nhận được bùa lợi Baron Nashor đầu tiên",
    "Nexus Destroyed within Baron Buff Duration": "Phá hủy nhà chính khi đang có Buff của Baron",
    "Baron Nashor to Be Stolen": "Baron Nashor bị cướp",
    "Baron Nashor NashorNashorNashor to Be Stolen": "Baron Nashor bị cướp",
    "Both Team Destroyed First 2 Tower": "Cả hai đội phá hủy 2 trụ đầu tiên",
    "Both Team Killed First 2 Dragon": "Cả hai đội giết 2 rồng đầu tiên",
    "Both Team Kills the Rift Herald": "Cả hai đội giết Sứ giả khe nứt",
    "Which Role to Draw First Blood": "Vị trí nào giết được mạng đầu tiên",
    "Which Role Will be Killed First": "Vị trí nào bị giết mạng đầu tiên",
    "First Blood Total Assists": "Tổng số trợ công Giết mạng đầu tiên",
    "TRIPLE KILL! Occur": "Xuất hiện giết 3 mạng liên tiếp TRIPLE KILL!",
    "Most Picked Champion": "Tướng được chọn nhiều nhất",
    "Most Banned Champion": "Tướng bị cấm nhiều nhất",
    "Champion Picks": "Tổng số lần tướng được chọn",
    "Champion Total Picks": "Tổng số lần tướng được chọn",
    "Champion Bans": "Tổng số lần tướng bị cấm",
    "Champion Total Bans": "Tổng số lần tướng bị cấm",
    "Unique Champions Picked": "Tổng số tướng độc nhất được chọn",
    "Total Unique Champions": "Tổng số tướng độc nhất được chọn",
    "Tournament Winner": "Đội vô địch giải đấu",
    "Outright Winner": "Đội vô địch chung cuộc",
    "Champion": "Đội vô địch",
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
    "Slain the First Dragon": "first_dragon",
    "Total Dragons Slain": "total_dragons_ou",
    "Obtain Dragon Soul": "dragon_soul",
    "Slain the First Baron": "first_baron",
    "Total Barons Slain": "total_barons_ou",
    "Tower Destroyed Handicap": "tower_handicap",
    "Total Towers Destroyed": "total_towers_ou",
    "Total Inhibitors Destroy": "total_inhibitors_ou",
    "Destroy First Tower": "first_tower",
    "Destroyed the First Tower": "first_tower",
    "Destroyed the First Tower (Fight for Side)": "first_tower",
    "Destroyed the First Inhibitor": "first_inhibitor",
    "Destroy First Barrack": "first_inhibitor",
    "Dragons Slain Handicap": "dragon_handicap",
    "Duration (Minutes)": "game_duration_ou",
    "Draw First Blood": "first_blood",
    "1st Elemental Dragon Attribute": "dragon_attribute_rng",
    "First Elemental Dragon Attribute": "dragon_attribute_rng",
    "2nd Elemental Dragon Attribute": "dragon_attribute_rng",
    "3rd Elemental Dragon Attribute": "dragon_attribute_rng",
    "First Dragon Slain Time (Minutes)": "first_dragon_time_prop",
    "First dragon Slain time (minute)": "first_dragon_time_prop",
    "Elemental Dragon": "elemental_dragon_prop",
    "Kill the First Rift Herald": "first_herald",
    "Kill the Second Rift Herald": "second_herald",
    "First Rift Herald Summoned Location": "first_herald_location_prop",
    "First Tower Destroy Location": "first_tower_location_prop",
    "First Tower Destroyed Location": "first_tower_location_prop",
    "First Tower Destroyed Time (Minutes)": "first_tower_time_prop",
    "First Tower Destroyed Within 13 Minutes": "first_tower_time_prop",
    "First Tier 3 Tower Destroy Location": "first_high_ground_tower_location_prop",
    "First Voidborn Scuttler Spawn Location": "first_scuttler_location_prop",
    "Inhibitor Respawn Occur": "inhibitor_respawn_prop",
    "Last Killed Champion Role": "last_killed_role_prop",
    "Last Killed Champion Role upon Slaying the First Baron": "last_killed_role_baron_prop",
    "Map With Fastest Atakhan Slain": "fastest_atakhan_map_prop",
    "Group Alpha Winner": "group_winner_prop",
    "Group Omega Winner": "group_winner_prop",
    "Blue Side Support Role Brought Summoner Skills": "summoner_spells_prop",
    "Elder Dragon Spawned": "elder_dragon_prop",
    "Elder Dragon To Be Slayed": "elder_dragon_prop",
    "Drake to Be Stolen": "dragon_stolen_prop",
    "First Baron's Form": "baron_form_rng",
    "Atakhan's Form": "atakhan_form_rng",
    "Atakhan Spawn Location": "atakhan_location_rng",
    "Atakhan Slain Time (minutes)": "atakhan_slain_time_prop",
    "First High Ground Tower Destroy Location": "first_high_ground_tower_location_prop",
    "First High GRound Tower Destroy Location": "first_high_ground_tower_location_prop",
    "First Inhibitor Destroy Location": "first_inhibitor_location_prop",
    "Total Members to Gain Hand of Baron Buff upon Slaying the First Baron": "baron_buff_prop",
    "Nexus Destroyed within Baron Buff Duration": "baron_buff_prop",
    "Baron Nashor to Be Stolen": "baron_stolen_prop",
    "Baron Nashor NashorNashorNashor to Be Stolen": "baron_stolen_prop",
    "Both Team Destroyed First 2 Tower": "both_teams_first_2_towers",
    "Both Team Killed First 2 Dragon": "both_teams_first_2_dragons",
    "Both Team Kills the Rift Herald": "both_teams_rift_herald",
    "Which Role to Draw First Blood": "first_blood_role_prop",
    "Which Role Will be Killed First": "first_blood_role_prop",
    "First Blood Total Assists": "first_blood_assists_prop",
    "TRIPLE KILL! Occur": "triple_kill_occur",
    "Most Picked Champion": "most_picked_champion",
    "Tướng được chọn nhiều nhất": "most_picked_champion",
    "Most Banned Champion": "most_banned_champion",
    "Tướng bị cấm nhiều nhất": "most_banned_champion",
    "Champion Picks": "champion_pick_ou",
    "Champion Total Picks": "champion_pick_ou",
    "Tổng số lần tướng được chọn": "champion_pick_ou",
    "Champion Bans": "champion_ban_ou",
    "Champion Total Bans": "champion_ban_ou",
    "Tổng số lần tướng bị cấm": "champion_ban_ou",
    "Unique Champions Picked": "unique_champions_ou",
    "Total Unique Champions": "unique_champions_ou",
    "Tổng số tướng độc nhất được chọn": "unique_champions_ou",
    "Tournament Winner": "outright_winner",
    "Outright Winner": "outright_winner",
    "Champion": "outright_winner",
    "Đội vô địch": "outright_winner",
    "Đội vô địch giải đấu": "outright_winner",
    "Đội vô địch chung cuộc": "outright_winner",
}
_PROP_MARKET_TYPES_LOWER: dict[str, str] = {k.strip().lower(): v for k, v in _PROP_MARKET_TYPES.items()}
_ROLE_CHAMP_USED_RE = re.compile(r"\brole\s+champion\s+used\b", re.I)


def is_mapped_i18n_template(en_template: str) -> bool:
    en = (en_template or "").strip()
    if not en:
        return False
    return en in _PROP_MARKET_TYPES or en.lower() in _PROP_MARKET_TYPES_LOWER or bool(_ROLE_CHAMP_USED_RE.search(en))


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
    s = str(round_raw if round_raw is not None else "bo3").strip().upper()
    if s in {"0", "OUTRIGHT"}:
        return 0, "OUTRIGHT"
    m = re.search(r"([12357])", s)
    bo = int(m.group(1)) if m else 3
    return bo, f"BO{bo}"


def map_stage_to_round(stage: str | None, *, is_outright: bool = False) -> tuple[str, str]:
    st = str(stage or "final").strip().lower()
    if is_outright or st in {"outright", "champion", "tournament", "special", "chung cuộc"}:
        return "outright", "Chung cuộc"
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
    tag_low = (tag or "").strip().lower()
    is_full = round_key == "full"
    is_outright = round_key == "outright" or tag_low in {"o.select", "o.mselect", "moutright"}

    if not is_outright:
        if en == "Winner" and tag_low == "win":
            return ("match_winner" if is_full else "map_winner"), "main"
        if en == "Correct Map Score" or tag_low == "crs":
            return "exact_map_score", "main"
        if en == "Match Handicap":
            return "map_handicap", "main"
        if en == "Total Maps":
            return "total_maps_ou", "main"

    if en in _PROP_MARKET_TYPES:
        return _PROP_MARKET_TYPES[en], "prop"

    low = en.lower()
    if low in _PROP_MARKET_TYPES_LOWER:
        return _PROP_MARKET_TYPES_LOWER[low], "prop"
    if _ROLE_CHAMP_USED_RE.search(low):
        return "role_champion_used_prop", "prop"
    if ("most picked" in low and "champion" in low) or ("tướng" in low and "chọn nhiều nhất" in low):
        return "most_picked_champion", "prop"
    if ("most banned" in low and "champion" in low) or ("tướng" in low and "cấm nhiều nhất" in low):
        return "most_banned_champion", "prop"
    if "unique champion" in low or "tướng độc nhất" in low or "tướng khác nhau" in low:
        return "unique_champions_ou", "prop"
    if (("champion" in low and "pick" in low) or ("tướng" in low and "chọn" in low)) and (
        tag_low == "ou" or "total" in low or "tổng" in low or "picks" in low
    ):
        return "champion_pick_ou", "prop"
    if (("champion" in low and "ban" in low) or ("tướng" in low and "cấm" in low)) and (
        tag_low == "ou" or "total" in low or "tổng" in low or "bans" in low
    ):
        return "champion_ban_ou", "prop"
    if is_outright or "outright" in low or "tournament winner" in low or "vô địch" in low or "chung cuộc" in low:
        return "outright_winner", "prop"

    slug = re.sub(r"[^a-z0-9]+", "_", low).strip("_") or "other_prop"
    return slug, "prop"
