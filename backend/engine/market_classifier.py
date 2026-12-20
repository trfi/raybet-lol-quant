"""Canonical Raybet Vietnamese & English LOL market classifier."""
from __future__ import annotations

import re

from backend.engine.market_selection_parser import (
    ParsedMarketSpec,
    ParsedSelectionSpec,
    _fold,
    _identify_team,
    _match_team_prefix,
    parse_selection,
)

_RACE_RE = re.compile(r"(?:đạt|được|first\s+to|race\s+to)\s*(\d+)\s*(?:mạng|kills?)", re.IGNORECASE)
_BARON_BUFF_TOKS = ("bua loi", "hand of baron", "hand_of_baron", "baron buff", "baron_buff", "members to gain", "members_to_gain", "nguoi nhan")


def normalize_round(round_label: str) -> tuple[str, str, int]:
    raw = (round_label or "Toàn trận").strip()
    folded = _fold(raw)
    if folded in {"outright", "chung cuoc", "giai dau", "toan giai", "champion", "tournament", "special"} or "chung cuoc" in folded or "outright" in folded:
        return "outright", "Chung cuộc", 0
    if m := re.search(r"(?:^|\b)(?:r|map|van|game|round)\s*([1-5])(?:\b|$)", folded):
        idx = int(m.group(1))
        return f"r{idx}", f"R{idx}", idx
    if raw.upper() in {"R1", "R2", "R3", "R4", "R5"}:
        idx = int(raw[1])
        return f"r{idx}", f"R{idx}", idx
    return "full", "Toàn trận", 0


def classify_market(
    market_name: str, round_label: str, team_a: str, team_b: str, raw_market_type: str = "",
) -> ParsedMarketSpec:
    r_key, r_lbl, r_idx = normalize_round(round_label)
    f, rt = _fold(market_name), _fold(raw_market_type)
    champ_cat = "outright" if r_key == "outright" else "prop"

    if any(k in f or k in rt for k in ("chan le", "odd/even", "odd_even", "oddeven")):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "kills_odd_even", "prop", False)
    if ("thuoc tinh" in f or "attribute" in f or "attribute" in rt) and ("rong" in f or "dragon" in f or "dragon" in rt):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "dragon_attribute_rng", "prop", False)
    if rt == "atakhan_form_rng" or ("atakhan" in f and any(k in f for k in ("form", "hinh thai"))):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "atakhan_form_rng", "prop", False)
    if rt == "atakhan_location_rng" or ("atakhan" in f and any(k in f for k in ("location", "spawn", "vi tri", "xuat hien"))):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "atakhan_location_rng", "prop", False)
    if rt == "fastest_atakhan_map_prop" or ("atakhan" in f and any(k in f for k in ("fastest", "nhanh nhat"))):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "fastest_atakhan_map_prop", "prop", False)
    if rt == "atakhan_slain_time_prop" or ("atakhan" in f and any(k in f for k in ("time", "thoi gian", "minute", "phut", "slain"))):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "atakhan_slain_time_prop", "prop", False)
    if "hinh thai" in f or "baron's form" in f or "baron form" in f or "barons form" in f or "baron_s_form" in rt or "baron_form" in rt:
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "baron_form_rng", "prop", False)
    if any(k in f or k in rt for k in _BARON_BUFF_TOKS):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "baron_buff_prop", "prop", False)
    if rt == "baron_stolen_prop" or ("baron" in f and any(k in f for k in ("stolen", "steal", "cuop"))):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "baron_stolen_prop", "prop", False)
    if rt == "dragon_stolen_prop" or (("drake" in f or "dragon" in f or "rong" in f) and any(k in f for k in ("stolen", "steal", "cuop"))):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "dragon_stolen_prop", "prop", False)
    if rt == "elder_dragon_prop" or "elder dragon" in f or "rong ngan tuoi" in f:
        is_spawned = "spawn" in f or "xuat hien" in f
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "elder_dragon_prop", "prop", not is_spawned)
    if rt == "first_dragon_time_prop" or (("dragon" in f or "drake" in f or "rong" in f) and any(k in f for k in ("time", "thoi gian", "minute", "phut"))):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "first_dragon_time_prop", "prop", False)
    if rt == "elemental_dragon_prop" or f in {"elemental dragon", "rong nguyen to"}:
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "elemental_dragon_prop", "prop", False)
    if rt == "first_tower_time_prop" or (("tower" in f or "turret" in f or "tru" in f) and any(k in f for k in ("time", "thoi gian", "minute", "phut", "within 13", "truoc phut 13"))):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "first_tower_time_prop", "prop", False)
    if rt == "first_tower_location_prop" or (
        ("tower" in f or "turret" in f or "tru" in f)
        and any(k in f for k in ("location", "vi tri"))
        and not any(k in f for k in ("high ground", "tier 3", "tru nha linh", "tru cao", "tru bac 3"))
    ):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "first_tower_location_prop", "prop", False)
    if rt == "first_high_ground_tower_location_prop" or (("high ground" in f or "tier 3" in f or "tru nha linh" in f or "tru cao" in f or "tru bac 3" in f or "tru" in f or "tower" in f or "turret" in f) and any(k in f for k in ("location", "vi tri"))):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "first_high_ground_tower_location_prop", "prop", False)
    if rt == "first_inhibitor_location_prop" or (("nha linh" in f or "inhibitor" in f or "barrack" in f) and any(k in f for k in ("location", "vi tri"))):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "first_inhibitor_location_prop", "prop", False)
    if rt == "first_herald_location_prop" or (("herald" in f or "su gia" in f) and any(k in f for k in ("location", "vi tri", "summon", "trieu hoi"))):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "first_herald_location_prop", "prop", False)
    if rt == "first_scuttler_location_prop" or (("scuttler" in f or "cua ky cuc" in f or "cua ki cuc" in f) and any(k in f for k in ("location", "vi tri", "spawn", "xuat hien"))):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "first_scuttler_location_prop", "prop", False)
    if rt == "inhibitor_respawn_prop" or (("inhibitor" in f or "nha linh" in f) and any(k in f for k in ("respawn", "hoi sinh", "phuc hoi"))):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "inhibitor_respawn_prop", "prop", False)
    if rt == "last_killed_role_baron_prop" or (("last killed" in f or "bi ha guc cuoi cung" in f or "bi giet cuoi cung" in f) and "baron" in f):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "last_killed_role_baron_prop", "prop", False)
    if rt == "last_killed_role_prop" or any(k in f for k in ("last killed champion role", "bi ha guc cuoi cung", "bi giet cuoi cung")):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "last_killed_role_prop", "prop", False)
    if rt == "group_winner_prop" or (any(k in f for k in ("group alpha", "group omega", "bang alpha", "bang omega", "nhom alpha", "nhom omega")) and ("winner" in f or "thang" in f)):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "group_winner_prop", "prop", False)
    if rt == "summoner_spells_prop" or any(k in f for k in ("summoner skill", "summoner spell", "phep bo tro")):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "summoner_spells_prop", "prop", False)
    if rt == "role_champion_used_prop" or any(k in f for k in ("role champion used", "tuong su dung", "su dung tuong")):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "role_champion_used_prop", "prop", False)
    if rt == "second_herald" or (("herald" in f or "su gia" in f) and any(k in f for k in ("second", "2nd", "thu 2", "thu hai"))):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "second_herald", "prop", False)
    if rt == "both_teams_first_2_towers" or (("both team" in f or "ca hai doi" in f or "ca 2 doi" in f) and ("tru" in f or "tower" in f or "turret" in f)):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "both_teams_first_2_towers", "prop", False)
    if rt == "both_teams_first_2_dragons" or (("both team" in f or "ca hai doi" in f or "ca 2 doi" in f) and ("rong" in f or "dragon" in f)):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "both_teams_first_2_dragons", "prop", False)
    if rt == "both_teams_rift_herald" or (("both team" in f or "ca hai doi" in f or "ca 2 doi" in f) and ("herald" in f or "su gia" in f)):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "both_teams_rift_herald", "prop", False)
    if rt == "first_blood_role_prop" or (("which role" in f or "vi tri nao" in f) and ("first blood" in f or "mang dau tien" in f or "killed first" in f or "bi giet" in f)):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "first_blood_role_prop", "prop", False)
    if rt == "first_blood_assists_prop" or (("first blood" in f or "mang dau tien" in f) and ("assist" in f or "tro cong" in f)):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "first_blood_assists_prop", "prop", False)
    if rt == "triple_kill_occur" or "triple kill" in f or "giet 3 mang lien tiep" in f:
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "triple_kill_occur", "prop", False)

    if rt == "most_picked_champion" or (("tuong" in f or "champion" in f) and ("chon nhieu nhat" in f or "most picked" in f)):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "most_picked_champion", champ_cat, True)
    if rt == "most_banned_champion" or (("tuong" in f or "champion" in f) and ("cam nhieu nhat" in f or "most banned" in f)):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "most_banned_champion", champ_cat, True)
    if rt == "unique_champions_ou" or (("con song" not in f and "surviving" not in f) and any(k in f for k in ("unique champion", "tuong doc nhat", "tuong khac nhau"))):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "unique_champions_ou", champ_cat, True)
    if rt == "champion_pick_ou" or any(k in f for k in ("so lan tuong duoc chon", "so lan duoc chon", "champion pick", "champion total pick", "times picked")):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "champion_pick_ou", champ_cat, True)
    if rt == "champion_ban_ou" or any(k in f for k in ("so lan tuong bi cam", "so lan bi cam", "champion ban", "champion total ban", "times banned")):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "champion_ban_ou", champ_cat, True)

    if rt == "outright_winner" or any(k in f for k in ("vo dich", "outright winner", "tournament winner", "chung cuoc")) or (r_key == "outright" and (f in {"doi thang", "winner", "champion"} or rt in {"", "match_winner", "winner"})):
        return ParsedMarketSpec("outright" if r_key == "outright" else r_key, "Chung cuộc" if r_key == "outright" else r_lbl, 0, "outright_winner", "outright", True)

    if "ty so ban do" in f or "exact" in rt or "correct_score" in rt:
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "exact_map_score", "main", True)
    if "diem chap ban do" in f or "map_handicap" in rt:
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "map_handicap", "main", True)
    if "tong so ban do" in f or "total_maps" in rt:
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "total_maps_ou", "main", True)
    if f in {"doi thang", "winner", "match winner", "map winner"} or rt in {"match_winner", "map_winner"}:
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "match_winner" if r_idx == 0 else "map_winner", "main", True)

    if rt == "dragon_soul" or "long hon" in f or "dragon soul" in f:
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "dragon_soul", "prop", True)
    if rt == "dragon_handicap" or (("rong" in f or "dragon" in f) and ("diem chap" in f or "handicap" in f)):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "dragon_handicap", "prop", True)
    if rt == "first_dragon" or (("rong" in f or "dragon" in f) and ("dau tien" in f or "first" in f)):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "first_dragon", "prop", True)
    if rt == "total_dragons_ou" or (("rong" in f or "dragon" in f) and any(k in f for k in ("tong so", "total", "lon nho", "bi giet", "slain"))):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "total_dragons_ou", "prop", True)
    if rt == "first_baron" or ("baron" in f and ("dau tien" in f or "first" in f)):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "first_baron", "prop", True)
    if rt == "first_herald" or (("herald" in f or "su gia" in f) and ("dau tien" in f or "first" in f)):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "first_herald", "prop", True)
    if rt == "total_barons_ou" or ("baron" in f and any(k in f for k in ("tong so", "total", "lon nho", "slain"))):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "total_barons_ou", "prop", True)
    if rt == "tower_handicap" or (("tru" in f or "tower" in f or "turret" in f) and ("diem chap" in f or "handicap" in f)):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "tower_handicap", "prop", True)
    if rt == "first_tower" or (("tru" in f or "tower" in f or "turret" in f) and ("dau tien" in f or "first" in f)):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "first_tower", "prop", True)
    if rt == "total_towers_ou" or (("tru" in f or "tower" in f or "turret" in f) and any(k in f for k in ("tong so", "total", "pha huy", "destroyed", "lon nho"))):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "total_towers_ou", "prop", True)
    if rt == "first_inhibitor" or (("nha linh" in f or "inhibitor" in f or "barrack" in f) and ("dau tien" in f or "first" in f)):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "first_inhibitor", "prop", True)
    if rt == "total_inhibitors_ou" or (("nha linh" in f or "inhibitor" in f) and any(k in f for k in ("tong so", "total", "pha huy", "destroy", "lon nho"))):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "total_inhibitors_ou", "prop", True)

    race_m = _RACE_RE.search(market_name) or re.search(r"(\d+)\s*(?:mang|kills?)", f) or re.search(r"race_(?:to_)?(\d+)", rt)
    if "doi dau tien" in f or "doi nao giet duoc" in f or "first to" in f or "race" in rt:
        k_val = int(race_m.group(1)) if race_m else (10 if "10" in f or "10" in rt else 5)
        if "ca nhan cao nhat" in f or "max_player" in rt:
            return ParsedMarketSpec(r_key, r_lbl, r_idx, "race_max_player_kills_ou", "prop", True, k_val)
        if "diem chap" in f or "handicap" in rt:
            return ParsedMarketSpec(r_key, r_lbl, r_idx, "race_to_kills_handicap", "prop", True, k_val)
        if "tong so" in f or "lon nho" in f or "total" in rt:
            return ParsedMarketSpec(r_key, r_lbl, r_idx, "race_to_kills_total_ou", "prop", True, k_val)
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "race_to_kills_winner", "prop", True, k_val)

    if ("thoi gian" in f or "duration" in rt) and not any(k in f or k in rt for k in ("baron", "atakhan", "dragon", "drake", "rong")):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "game_duration_ou", "prop", True)
    if (f == "giet mang dau tien" or rt in {"draw_first_blood", "first_blood"} or "first blood" in f) and "tro cong" not in f and "vi tri" not in f:
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "first_blood", "prop", True)
    if "truoc phut 10" in f or "10:00" in f or "pre_10" in rt:
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "pre_10m_kills_ou", "prop", True)
    if "ho tro" in f or "support" in f or "support" in rt:
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "support_total_kills_ou", "prop", True)
    if "ca nhan" in f and ("chet" in f or "death" in rt):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "max_player_deaths_ou", "prop", True)
    if "ca nhan" in f and ("giet" in f or "kill" in rt):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "max_player_kills_ou", "prop", True)
    if "tuong con song" in f or "surviving" in f or "surviving" in rt:
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "surviving_champions_ou", "prop", True)
    if ("diem chap" in f and ("mang" in f or "kill" in f or "giet" in f)) or "kill_handicap" in rt:
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "kill_handicap", "prop", True)
    if "giet dich tong so" in f or "tong so mang" in f or "kills" in rt:
        if t_side := _match_team_prefix(market_name, team_a, team_b):
            return ParsedMarketSpec(r_key, r_lbl, r_idx, "team_total_kills_ou", "prop", True, target_team=t_side)
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "total_kills_ou", "prop", True)
    if "doi thang" in f:
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "match_winner" if r_idx == 0 else "map_winner", "main", True)
    return ParsedMarketSpec(r_key, r_lbl, r_idx, rt or "unknown_prop", "prop", False)


__all__ = [
    "ParsedMarketSpec", "ParsedSelectionSpec", "_fold", "_identify_team",
    "_match_team_prefix", "classify_market", "normalize_round", "parse_selection",
]
