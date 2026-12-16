"""Tri-state Gemini Decision 2 team-name disambiguation with bounded LRU cache."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import json
import time
from typing import Literal

from backend.engine.jev_state import record_jev_usage
from backend.engine.jev_transport import post_decisions

_DISAMBIG_CACHE: OrderedDict[tuple[str, str, tuple[str, ...]], tuple[float, "DisambiguationResult"]] = OrderedDict()
_DISAMBIG_CACHE_TTL_SEC = 86_400.0
_DISAMBIG_CACHE_MAXSIZE = 1024

_MIN_TOP_PROB = 0.65
_MIN_MARGIN_OVER_SECOND = 0.20
_NONE_KEY = "__NONE__"


@dataclass(frozen=True)
class DisambiguationResult:
    status: Literal["matched", "no_match", "unavailable"]
    matched: str | None = None
    confidence: float = 0.0


def clear_disambiguation_cache() -> None:
    _DISAMBIG_CACHE.clear()


def _cache_get(key: tuple[str, str, tuple[str, ...]]) -> DisambiguationResult | None:
    entry = _DISAMBIG_CACHE.get(key)
    if entry is None:
        return None
    if (time.time() - entry[0]) >= _DISAMBIG_CACHE_TTL_SEC:
        _DISAMBIG_CACHE.pop(key, None)
        return None
    _DISAMBIG_CACHE.move_to_end(key)
    return entry[1]


def _cache_set(key: tuple[str, str, tuple[str, ...]], val: DisambiguationResult) -> None:
    if val.status == "unavailable":
        return
    now = time.time()
    for k in [k for k, (ts, _) in _DISAMBIG_CACHE.items() if (now - ts) >= _DISAMBIG_CACHE_TTL_SEC]:
        _DISAMBIG_CACHE.pop(k, None)
    _DISAMBIG_CACHE[key] = (now, val)
    _DISAMBIG_CACHE.move_to_end(key)
    while len(_DISAMBIG_CACHE) > _DISAMBIG_CACHE_MAXSIZE:
        _DISAMBIG_CACHE.popitem(last=False)


async def disambiguate_team_with_decision(
    *,
    raw_name: str,
    tournament: str,
    candidates: list[str],
    api_key: str,
    base_url: str,
    model: str,
    timeout_sec: float = 12.0,
    allow_custom_host: bool = False,
) -> DisambiguationResult:
    clean_raw = (raw_name or "").strip()
    clean_tourn = (tournament or "").strip()
    clean_cands = [c.strip() for c in dict.fromkeys(candidates or []) if c and c.strip()][:8]
    if not api_key or not clean_raw or not clean_cands:
        return DisambiguationResult(status="unavailable")

    cache_key = (clean_raw.lower(), clean_tourn.lower(), tuple(clean_cands))
    if (cached := _cache_get(cache_key)) is not None:
        return cached

    criteria: dict[str, str] = {f"o{i}": f"Canonical LoL esports team '{c}'" for i, c in enumerate(clean_cands)}
    criteria[_NONE_KEY] = "None of the listed candidates refer to the same team"
    input_text = json.dumps(
        {"raw_team": clean_raw, "tournament": clean_tourn or "Unknown", "candidates": clean_cands},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    questions = {
        "matched_team": {
            "type": "choice",
            "instructions": (
                "Select the single option index matching the canonical League of Legends team for raw_team "
                "in this tournament, or __NONE__ if none of the candidates refer to the same team."
            ),
            "criteria": criteria,
        }
    }

    try:
        resp, ms = await post_decisions(
            base_url=base_url,
            api_key=api_key,
            model=model,
            input_text=input_text,
            questions=questions,
            timeout_sec=min(15.0, timeout_sec),
            allow_custom_host=allow_custom_host,
        )
        if resp.status_code != 200:
            return DisambiguationResult(status="unavailable")
        body = resp.json()
    except Exception:
        return DisambiguationResult(status="unavailable")

    ans = (body.get("answers") or {}).get("matched_team")
    if not isinstance(ans, dict) or not isinstance(ans.get("probabilities"), dict):
        return DisambiguationResult(status="unavailable")

    probs_map = ans["probabilities"]
    expected_keys = set(criteria.keys())
    if not expected_keys.issubset(set(probs_map.keys())):
        return DisambiguationResult(status="unavailable")

    scored = sorted(((k, float(probs_map[k])) for k in expected_keys), key=lambda kv: kv[1], reverse=True)
    top_key, top_prob = scored[0]
    second_prob = scored[1][1] if len(scored) > 1 else 0.0
    margin = top_prob - second_prob

    if top_key == _NONE_KEY:
        if top_prob >= _MIN_TOP_PROB and margin >= _MIN_MARGIN_OVER_SECOND:
            res = DisambiguationResult(status="no_match", matched=None, confidence=round(top_prob, 4))
            _cache_set(cache_key, res)
        else:
            res = DisambiguationResult(status="unavailable", matched=None, confidence=round(top_prob, 4))
    elif top_key.startswith("o") and top_key[1:].isdigit():
        idx = int(top_key[1:])
        if 0 <= idx < len(clean_cands) and top_prob >= _MIN_TOP_PROB and margin >= _MIN_MARGIN_OVER_SECOND:
            res = DisambiguationResult(status="matched", matched=clean_cands[idx], confidence=round(top_prob, 4))
            _cache_set(cache_key, res)
        else:
            res = DisambiguationResult(status="unavailable", matched=None, confidence=round(top_prob, 4))
    else:
        res = DisambiguationResult(status="unavailable")

    try:
        resolved_model = str(body.get("model") or model)
        await record_jev_usage(body, resp.headers, resolved_model, "disambiguate", "", 1, ms)
    except Exception:
        pass
    return res


__all__ = [
    "DisambiguationResult",
    "_DISAMBIG_CACHE",
    "clear_disambiguation_cache",
    "disambiguate_team_with_decision",
]
