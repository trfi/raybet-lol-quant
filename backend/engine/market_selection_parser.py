"""Selection parser and text normalization helpers for Raybet LoL markets."""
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
_YES_WORD_RE = re.compile(r"\b(?:yes|co|true)\b")
_NO_WORD_RE = re.compile(r"\b(?:no|khong|false)\b")
_MULTIWAY_RAW_OUTCOME = frozenset({"most_picked_champion", "most_banned_champion", "outright_winner"})


def _fold(text: str) -> str:
    norm = unicodedata.normalize("NFD", (text or "").lower().strip()).replace("đ", "d")
    return "".join(ch for ch in norm if unicodedata.category(ch) != "Mn")


def _match_team_prefix(text: str, team_a: str, team_b: str) -> str:
    ft, fa, fb = _fold(text), _fold(team_a), _fold(team_b)
    if fa and (ft.startswith(fa + " ") or f" {fa} " in ft):
        return "A"
    return "B" if (fb and (ft.startswith(fb + " ") or f" {fb} " in ft)) else ""


def _identify_team(text: str, team_a: str, team_b: str, idx: int) -> str:
    ft, fa, fb = _fold(text), _fold(team_a), _fold(team_b)
    if fa and fa in ft and (not fb or fb not in ft or ft.find(fa) <= ft.find(fb)):
        return "A"
    return "B" if (fb and fb in ft) else ("A" if idx == 0 else "B")


def _parse_yes_no(f: str, fa: str = "", fb: str = "") -> str | None:
    if (fa and fa in f) or (fb and fb in f):
        return None
    if f in {"yes", "co", "true", "nhan duoc", "co long hon", "xuat hien", "bi giet"} or f.startswith("co "):
        return "yes"
    if f in {"no", "khong", "false", "khong co", "khong xuat hien"} or f.startswith("khong "):
        return "no"
    if _NO_WORD_RE.search(f):
        return "no"
    if _YES_WORD_RE.search(f):
        return "yes"
    return None


def parse_selection(
    selection_name: str, spec: ParsedMarketSpec, team_a: str, team_b: str,
    explicit_line: float | None = None, selection_index: int = 0,
) -> ParsedSelectionSpec:
    raw = (selection_name or "").strip()
    f, fa, fb = _fold(raw), _fold(team_a), _fold(team_b)
    if spec.market_type == "kills_odd_even":
        return ParsedSelectionSpec(outcome_key="odd" if ("odd" in f or "le" in f) else "even", line=None)
    if spec.market_type in _MULTIWAY_RAW_OUTCOME:
        return ParsedSelectionSpec(outcome_key=raw, line=None)
    if spec.market_type == "dragon_soul":
        if (yn := _parse_yes_no(f, fa, fb)) is not None:
            return ParsedSelectionSpec(outcome_key=yn, line=None)
    if spec.market_type == "elder_dragon_prop":
        if (yn := _parse_yes_no(f, fa, fb)) is not None:
            return ParsedSelectionSpec(outcome_key=yn, line=None)
        line = explicit_line if explicit_line is not None else (abs(float(m.group(1))) if (m := _NUM_RE.search(raw)) else None)
        if raw.startswith(">") or "over" in f or "tai" in f or "lon" in f:
            return ParsedSelectionSpec(outcome_key="over", line=line)
        if raw.startswith("<") or "under" in f or "xiu" in f or "nho" in f:
            return ParsedSelectionSpec(outcome_key="under", line=line)
    if spec.market_type == "exact_map_score" and (sm := _SCORE_RE.search(raw)):
        s1, s2 = int(sm.group(1)), int(sm.group(2))
        pos_a, pos_b = (f.find(fa) if fa else -1), (f.find(fb) if fb else -1)
        if pos_b != -1 and (pos_a == -1 or pos_b < pos_a):
            s1, s2 = s2, s1
        return ParsedSelectionSpec(outcome_key=f"{s1}-{s2}", line=None, score_tuple=(s1, s2))
    if spec.market_type.endswith("_ou"):
        line = explicit_line if explicit_line is not None else (abs(float(m.group(1))) if (m := _NUM_RE.search(raw)) else None)
        if raw.startswith(">") or "over" in f or "tai" in f or "lon" in f:
            return ParsedSelectionSpec(outcome_key="over", line=line, target_team=spec.target_team)
        if raw.startswith("<") or "under" in f or "xiu" in f or "nho" in f:
            return ParsedSelectionSpec(outcome_key="under", line=line, target_team=spec.target_team)
        return ParsedSelectionSpec(outcome_key="over" if selection_index == 0 else "under", line=line, target_team=spec.target_team)

    matches = _NUM_RE.findall(raw)
    line = explicit_line if explicit_line is not None else (float(matches[-1]) if matches else None)
    if f not in {fa, fb}:
        if "蓝方" in raw or f in {"blue", "blue side", "ben xanh", "doi xanh"} or any(k in f for k in ("blue side", "ben xanh", "doi xanh")):
            return ParsedSelectionSpec(outcome_key="blue", line=line, target_team="blue")
        if "红方" in raw or f in {"red", "red side", "ben do", "doi do"} or any(k in f for k in ("red side", "ben do", "doi do")):
            return ParsedSelectionSpec(outcome_key="red", line=line, target_team="red")

    side = _identify_team(raw, team_a, team_b, selection_index)
    return ParsedSelectionSpec(outcome_key=side, line=line, target_team=side)
