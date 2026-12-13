"""Read-only Raybet match score and selection-outcome fetcher for completed/started matches."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from backend.providers.raybet.credentials import DEFAULT_DATA_DIR
from backend.providers.raybet.market_normalizer import parse_teams
from backend.providers.raybet.models import RaybetMatchListType, RaybetMatchStatus

_VN_TZ = timezone(timedelta(hours=7))


def clean_selection_id(raw_sid: Any) -> str:
    return str(raw_sid or "").replace("sel_", "").strip()


def _resolve_selection_outcome(item: dict[str, Any], match_status: int) -> str | None:
    if match_status == int(RaybetMatchStatus.CANCELLED):
        return "void"
    sel_status = int(item.get("status") if item.get("status") is not None else 0)
    win_code = int(item.get("win") if item.get("win") is not None else -1)
    if sel_status == 99 or win_code in (2, 99):
        return "void"
    if win_code == 1:
        return "won"
    if win_code == 0 and (sel_status == 5 or match_status == int(RaybetMatchStatus.FINISHED)):
        return "lost"
    return None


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

    outcomes: dict[str, str] = {}
    odds_list = raw_match.get("odds") if isinstance(raw_match.get("odds"), list) else []
    for item in odds_list:
        if not isinstance(item, dict):
            continue
        sid = clean_selection_id(item.get("odds_id") or item.get("id"))
        if not sid:
            continue
        verdict = _resolve_selection_outcome(item, raw_status)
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
        sem = asyncio.Semaphore(5)

        async def _fetch_one(mid: str) -> tuple[str, dict[str, Any] | None]:
            async with sem:
                try:
                    return mid, await client.get_raw_match_odds(mid)
                except Exception:
                    return mid, None

        fetched = dict(await asyncio.gather(*(_fetch_one(m) for m in clean_ids)))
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
                        m_str = str(item.get("id") or "").strip()
                        if m_str in missing:
                            fetched[m_str] = item
                            missing.discard(m_str)
                except Exception:
                    continue

        for mid, raw_match in fetched.items():
            if isinstance(raw_match, dict):
                results[mid] = parse_raw_match_result(raw_match)

    return results
