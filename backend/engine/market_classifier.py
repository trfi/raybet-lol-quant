"""Canonical Raybet Vietnamese & English LOL market classifier and selection parser."""
from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata


@dataclass(frozen=True)
class ParsedSelectionSpec:
    outcome_key: str
    line: float | None
    score_tuple: tuple[int, int] | None = None
    target_team: str = ""


@dataclass(frozen=True)
class ParsedMarketSpec:
    round_key: str
    round_label: str
    round_index: int
    market_type: str
    market_category: str
    is_modelable: bool
    race_target: int | None = None
    target_team: str = ""


_NUM_RE = re.compile(r"([+-]?\d+(?:\.\d+)?)")
_SCORE_RE = re.compile(r"(\d)\s*[-:]\s*(\d)")
_RACE_RE = re.compile(r"(?:đạt|được|first\s+to|race\s+to)\s*(\d+)\s*(?:mạng|kills?)", re.IGNORECASE)


def _fold(text: str) -> str:
    norm = unicodedata.normalize("NFD", text.lower().strip())
    norm = norm.replace("đ", "d")
    return "".join(ch for ch in norm if unicodedata.category(ch) != "Mn")


def normalize_round(round_label: str) -> tuple[str, str, int]:
    raw = (round_label or "Toàn trận").strip()
    folded = _fold(raw)
    m = re.search(r"(?:^|\b)(?:r|map|van|game|round)\s*([1-5])(?:\b|$)", folded)
    if m:
        idx = int(m.group(1))
        return f"r{idx}", f"R{idx}", idx
    if raw.upper() in {"R1", "R2", "R3", "R4", "R5"}:
        idx = int(raw[1])
        return f"r{idx}", f"R{idx}", idx
    return "full", "Toàn trận", 0


def classify_market(
    market_name: str,
    round_label: str,
    team_a: str,
    team_b: str,
    raw_market_type: str = "",
) -> ParsedMarketSpec:
    r_key, r_lbl, r_idx = normalize_round(round_label)
    f = _fold(market_name)
    rt = _fold(raw_market_type)

    if any(k in f or k in rt for k in ("chan le", "odd/even", "odd_even", "oddeven")):
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "kills_odd_even", "prop", False)

    if "ty so ban do" in f or "exact" in rt or "correct_score" in rt:
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "exact_map_score", "main", True)

    if "diem chap ban do" in f or "map_handicap" in rt:
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "map_handicap", "main", True)

    if "tong so ban do" in f or "total_maps" in rt:
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "total_maps_ou", "main", True)

    if f in {"doi thang", "winner", "match winner", "map winner"} or rt in {"match_winner", "map_winner"}:
        mtype = "match_winner" if r_idx == 0 else "map_winner"
        return ParsedMarketSpec(r_key, r_lbl, r_idx, mtype, "main", True)

    race_m = _RACE_RE.search(market_name) or re.search(r"(\d+)\s*(?:mang|kills?)", f)
    if "doi dau tien" in f or "doi nao giet duoc" in f or "first to" in f or "race" in rt:
        k_val = int(race_m.group(1)) if race_m else (10 if "10" in f else 5)
        if "ca nhan cao nhat" in f or "max_player" in rt:
            return ParsedMarketSpec(r_key, r_lbl, r_idx, "race_max_player_kills_ou", "prop", True, k_val)
        if "diem chap" in f or "handicap" in rt:
            return ParsedMarketSpec(r_key, r_lbl, r_idx, "race_to_kills_handicap", "prop", True, k_val)
        if "tong so" in f or "lon nho" in f or "total" in rt:
            return ParsedMarketSpec(r_key, r_lbl, r_idx, "race_to_kills_total_ou", "prop", True, k_val)
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "race_to_kills_winner", "prop", True, k_val)

    if ("thoi gian" in f or "duration" in rt) and "baron" not in f and "baron" not in rt:
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "game_duration_ou", "prop", True)

    if (f == "giet mang dau tien" or rt == "draw_first_blood") and "tro cong" not in f and "vi tri" not in f:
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

    if "diem chap" in f and ("mang" in f or "kill" in f or "giet" in f) or "kill_handicap" in rt:
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "kill_handicap", "prop", True)

    if "giet dich tong so" in f or "tong so mang" in f or "kills" in rt:
        t_side = _match_team_prefix(market_name, team_a, team_b)
        if t_side:
            return ParsedMarketSpec(r_key, r_lbl, r_idx, "team_total_kills_ou", "prop", True, target_team=t_side)
        return ParsedMarketSpec(r_key, r_lbl, r_idx, "total_kills_ou", "prop", True)

    if "doi thang" in f:
        mtype = "match_winner" if r_idx == 0 else "map_winner"
        return ParsedMarketSpec(r_key, r_lbl, r_idx, mtype, "main", True)

    return ParsedMarketSpec(r_key, r_lbl, r_idx, rt or "unknown_prop", "prop", False)


def parse_selection(
    selection_name: str,
    spec: ParsedMarketSpec,
    team_a: str,
    team_b: str,
    explicit_line: float | None = None,
    selection_index: int = 0,
) -> ParsedSelectionSpec:
    raw = selection_name.strip()
    f = _fold(raw)

    if spec.market_type == "kills_odd_even":
        key = "odd" if ("odd" in f or "le" in f) else "even"
        return ParsedSelectionSpec(outcome_key=key, line=None)

    if spec.market_type == "exact_map_score":
        sm = _SCORE_RE.search(raw)
        if sm:
            s1, s2 = int(sm.group(1)), int(sm.group(2))
            fa, fb = _fold(team_a), _fold(team_b)
            pos_a = f.find(fa) if fa else -1
            pos_b = f.find(fb) if fb else -1
            if pos_b != -1 and (pos_a == -1 or pos_b < pos_a):
                s1, s2 = s2, s1
            return ParsedSelectionSpec(outcome_key=f"{s1}-{s2}", line=None, score_tuple=(s1, s2))

    if spec.market_type.endswith("_ou"):
        line = explicit_line if explicit_line is not None else _extract_float(raw)
        if raw.startswith(">") or "over" in f or "tai" in f or "lon" in f:
            return ParsedSelectionSpec(outcome_key="over", line=line, target_team=spec.target_team)
        if raw.startswith("<") or "under" in f or "xiu" in f or "nho" in f:
            return ParsedSelectionSpec(outcome_key="under", line=line, target_team=spec.target_team)
        key = "over" if selection_index == 0 else "under"
        return ParsedSelectionSpec(outcome_key=key, line=line, target_team=spec.target_team)

    side = _identify_team(raw, team_a, team_b, selection_index)
    line = explicit_line if explicit_line is not None else _extract_signed_handicap(raw)
    return ParsedSelectionSpec(outcome_key=side, line=line, target_team=side)


def _match_team_prefix(text: str, team_a: str, team_b: str) -> str:
    ft = _fold(text)
    fa, fb = _fold(team_a), _fold(team_b)
    if fa and (ft.startswith(fa + " ") or f" {fa} " in ft):
        return "A"
    if fb and (ft.startswith(fb + " ") or f" {fb} " in ft):
        return "B"
    return ""


def _identify_team(text: str, team_a: str, team_b: str, idx: int) -> str:
    ft = _fold(text)
    fa, fb = _fold(team_a), _fold(team_b)
    if fa and fa in ft and (not fb or fb not in ft or ft.find(fa) <= ft.find(fb)):
        return "A"
    if fb and fb in ft:
        return "B"
    return "A" if idx == 0 else "B"


def _extract_float(text: str) -> float | None:
    m = _NUM_RE.search(text)
    return abs(float(m.group(1))) if m else None


def _extract_signed_handicap(text: str) -> float | None:
    matches = _NUM_RE.findall(text)
    if not matches:
        return None
    return float(matches[-1])
