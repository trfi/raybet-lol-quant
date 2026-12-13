"""Read-only Raybet match score and selection-outcome fetcher for completed/started matches."""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from backend.providers.raybet.credentials import DEFAULT_DATA_DIR
from backend.providers.raybet.market_normalizer import parse_teams
from backend.providers.raybet.models import RaybetMatchListType, RaybetMatchStatus

_VN_TZ = timezone(timedelta(hours=7))
_ROUND_NUM_RE = re.compile(r"^r([1-9]\d*)$", re.IGNORECASE)


def clean_selection_id(raw_sid: Any) -> str:
    return str(raw_sid or "").replace("sel_", "").strip()


def parse_round_number(stage_or_label: Any) -> int | None:
    text = str(stage_or_label or "").strip()
    m = _ROUND_NUM_RE.fullmatch(text)
    return int(m.group(1)) if m else None


def compute_played_rounds(
    home_score: int | None,
    away_score: int | None,
    round_scores: dict[str, list[int]],
    odds_list: list[Any] | None = None,
) -> int | None:
    max_from_rounds = 0
    for rk, val in round_scores.items():
        rn = parse_round_number(rk)
        if rn is None:
            continue
        if isinstance(val, (list, tuple)) and sum(int(x) for x in val) <= 0:
            continue
        if rn > max_from_rounds:
            max_from_rounds = rn

    score_total = 0
    if home_score is not None and away_score is not None:
        score_total = max(0, int(home_score) + int(away_score))

    max_from_decided_odds = 0
    for item in odds_list or []:
        if not isinstance(item, dict):
            continue
        win_code = int(item.get("win") if item.get("win") is not None else -1)
        if win_code not in (0, 1):
            continue
        rn = parse_round_number(item.get("match_stage"))
        if rn is not None and rn > max_from_decided_odds:
            max_from_decided_odds = rn

    played = max(max_from_rounds, score_total, max_from_decided_odds)
    return played if played > 0 else None


def infer_played_rounds(raw_match: dict[str, Any]) -> int | None:
    home_score, away_score, round_scores = _extract_scores(raw_match)
    odds_list = raw_match.get("odds") if isinstance(raw_match.get("odds"), list) else None
    return compute_played_rounds(home_score, away_score, round_scores, odds_list=odds_list)


def resolve_selection_outcome(
    item: dict[str, Any] | None,
    match_status: int,
    *,
    max_played_round: int | None = None,
    round_hint: Any = None,
) -> tuple[str, str] | None:
    if match_status == int(RaybetMatchStatus.CANCELLED):
        return "void", "match_cancelled"

    is_finished = match_status == int(RaybetMatchStatus.FINISHED)
    if isinstance(item, dict):
        sel_status = int(item.get("status") if item.get("status") is not None else 0)
        win_code = int(item.get("win") if item.get("win") is not None else -1)
        if sel_status == 99 or win_code in (2, 99):
            return "void", "selection_void"
        if win_code == 1:
            return "won", "win"
        if win_code == 0 and (sel_status == 5 or is_finished):
            return "lost", "lost"
        if is_finished and win_code == -1 and max_played_round is not None:
            raw_stage = str(item.get("match_stage") or "").strip()
            round_num = parse_round_number(raw_stage) if raw_stage else parse_round_number(round_hint)
            if round_num is not None and round_num > max_played_round:
                return "void", "unplayed_round"
        return None

    if is_finished and max_played_round is not None:
        round_num = parse_round_number(round_hint)
        if round_num is not None and round_num > max_played_round:
            return "void", "unplayed_round"
    return None


def _resolve_selection_outcome(
    item: dict[str, Any],
    match_status: int,
    *,
    max_played_round: int | None = None,
) -> str | None:
    resolved = resolve_selection_outcome(item, match_status, max_played_round=max_played_round)
    return resolved[0] if resolved is not None else None


def _extract_scores(raw_match: dict[str, Any]) -> tuple[int | None, int | None, dict[str, list[int]]]:
    raw_teams = raw_match.get("team") if isinstance(raw_match.get("team"), list) else []
    if not raw_teams:
        return None, None, {}
    teams = parse_teams(raw_teams)
    if len(teams) < 2:
        return None, None, {}

    home = next((t for t in teams if t.pos == 1), teams[0])
    away = next((t for t in teams if t.pos == 2), teams[1])
    home_score = home.total_score
    away_score = away.total_score

    if home_score is None or away_score is None:
        raw_home = next((t for t in raw_teams if int(t.get("pos") or 0) == 1), raw_teams[0])
        raw_away = next((t for t in raw_teams if int(t.get("pos") or 0) == 2), raw_teams[1])
        if home_score is None and isinstance(raw_home.get("score"), (int, float)):
            home_score = int(raw_home["score"])
        if away_score is None and isinstance(raw_away.get("score"), (int, float)):
            away_score = int(raw_away["score"])

    round_keys = sorted(
        set(home.round_scores.keys()) | set(away.round_scores.keys()),
        key=lambda k: int(k[1:]) if k[1:].isdigit() else 99,
    )
    round_scores: dict[str, list[int]] = {}
    for rk in round_keys:
        if rk in home.round_scores and rk in away.round_scores:
            round_scores[rk] = [int(home.round_scores[rk]), int(away.round_scores[rk])]

    return home_score, away_score, round_scores


def parse_raw_match_result(raw_match: dict[str, Any]) -> dict[str, Any]:
    raw_status = int(raw_match.get("status") if raw_match.get("status") is not None else 1)
    if raw_status == int(RaybetMatchStatus.FINISHED):
        status = "finished"
    elif raw_status == int(RaybetMatchStatus.CANCELLED):
        status = "cancelled"
    elif raw_status == int(RaybetMatchStatus.LIVE):
        status = "started"
    elif raw_status == int(RaybetMatchStatus.PRE_MATCH):
        status = "pre_match"
    else:
        status = "started"

    home_score, away_score, round_scores = _extract_scores(raw_match)
    odds_list = raw_match.get("odds") if isinstance(raw_match.get("odds"), list) else []
    max_played_round = compute_played_rounds(
        home_score, away_score, round_scores, odds_list=odds_list
    )

    outcomes: dict[str, str] = {}
    for item in odds_list:
        if not isinstance(item, dict):
            continue
        sid = clean_selection_id(item.get("odds_id") or item.get("id"))
        if not sid:
            continue
        verdict = _resolve_selection_outcome(item, raw_status, max_played_round=max_played_round)
        if verdict is not None:
            outcomes[sid] = verdict

    return {
        "status": status,
        "raw_status": raw_status,
        "home_score": home_score,
        "away_score": away_score,
        "round_scores": round_scores,
        "selection_outcomes": outcomes,
    }


async def fetch_raw_matches_with_finished_fallback(
    client: Any,
    match_ids: list[str],
    *,
    date_hints: dict[str, str] | None = None,
) -> dict[str, dict[str, Any] | None]:
    clean_ids = [str(mid).strip() for mid in match_ids if str(mid or "").strip()]
    if not clean_ids:
        return {}

    sem = asyncio.Semaphore(5)

    async def _fetch_one(mid: str) -> tuple[str, dict[str, Any] | None]:
        async with sem:
            try:
                return mid, await client.get_raw_match_odds(mid)
            except Exception:
                return mid, None

    fetched: dict[str, dict[str, Any] | None] = dict(
        await asyncio.gather(*(_fetch_one(m) for m in clean_ids))
    )
    missing = {m for m, payload in fetched.items() if payload is None}

    if missing:
        dates_to_check: list[str] = []
        now_vn = datetime.now(_VN_TZ)
        for d in (now_vn.strftime("%Y-%m-%d"), (now_vn - timedelta(days=1)).strftime("%Y-%m-%d")):
            if d not in dates_to_check:
                dates_to_check.append(d)
        for mid in missing:
            hint = (date_hints or {}).get(mid)
            if hint and hint not in dates_to_check:
                dates_to_check.append(hint)

        for d_str in dates_to_check[:5]:
            if not missing:
                break
            try:
                fin_raw = await client.get_matches(
                    RaybetMatchListType.FINISHED, date_str=d_str, game_id=None
                )
                for item in fin_raw:
                    if not isinstance(item, dict):
                        continue
                    m_str = str(item.get("id") or "").strip()
                    if m_str in missing:
                        fetched[m_str] = item
                        missing.discard(m_str)
            except Exception:
                continue

    return fetched


async def fetch_match_results(
    match_ids: list[str],
    *,
    date_hints: dict[str, str] | None = None,
    proxy_url: str | None = None,
    data_dir: Path = DEFAULT_DATA_DIR,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, dict[str, Any]]:
    """Fetch scores and settled selection outcomes for matches via public Raybet /v2/odds."""
    clean_ids = [str(mid).strip() for mid in match_ids if str(mid or "").strip()]
    if not clean_ids:
        return {}

    from backend.providers.raybet.client import RaybetClient

    results: dict[str, dict[str, Any]] = {}
    async with RaybetClient(proxy_url=proxy_url, data_dir=data_dir, http_client=http_client) as client:
        fetched = await fetch_raw_matches_with_finished_fallback(
            client, clean_ids, date_hints=date_hints
        )
        for mid, raw_match in fetched.items():
            if isinstance(raw_match, dict):
                results[mid] = parse_raw_match_result(raw_match)

    return results
