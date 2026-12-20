from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from backend.providers.raybet.i18n_catalog import (
    FALLBACK_VI_NAMES,
    calc_stake_limits_k,
    format_logo_url,
    map_stage_to_round,
    parse_bo_format,
    parse_raybet_time,
    resolve_market_type_and_category,
)
from backend.providers.raybet.models import (
    DEFAULT_VND_K_EXRATE,
    LOL_GAME_ID,
    RaybetMarket,
    RaybetMatchDetail,
    RaybetSelection,
    RaybetTeam,
)

_NUM_RE = re.compile(r"([+-]?\d+(?:\.\d+)?)")
_STATUS_MAP = {0: "unopened", 1: "pre_match", 2: "live", 3: "finished", 4: "delayed", 5: "cancelled"}


def _is_outright_event(raw: dict[str, Any], teams: list[RaybetTeam]) -> bool:
    try:
        if int(raw.get("match_type") or 0) == 5:
            return True
    except (TypeError, ValueError):
        pass
    if str(raw.get("round") or "").strip().upper() == "OUTRIGHT":
        return True
    raw_odds = raw.get("odds") or []
    if any(
        isinstance(o, dict) and str(o.get("tag") or "").strip().lower() in {"o.select", "o.mselect", "moutright"}
        for o in raw_odds
    ):
        return True
    return len(teams) != 2


def normalize_match_detail(
    raw: dict[str, Any],
    i18n_vi: dict[str, str] | None = None,
    exrate: float = DEFAULT_VND_K_EXRATE,
    include_props: bool = True,
    include_settled: bool = False,
) -> RaybetMatchDetail:
    i18n = i18n_vi or {}
    teams = parse_teams(raw.get("team") or [])
    is_outright = _is_outright_event(raw, teams)
    raw_status = int(raw.get("status") if raw.get("status") is not None else 1)
    t_name = str(raw.get("tournament_short_name") or raw.get("tournament_name") or "").strip()

    if is_outright:
        event_title = str(
            t_name
            or raw.get("match_short_name")
            or raw.get("match_name")
            or (teams[0].name if teams else "")
            or "Giải đấu LOL"
        ).strip()
        logo = (
            teams[0].logo_url
            if teams and teams[0].logo_url
            else format_logo_url(raw.get("tournament_logo") or raw.get("logo"))
        )
        team_a = RaybetTeam(team_id=0, pos=1, name=event_title, raw_name=event_title, logo_url=logo)
        team_b = RaybetTeam(team_id=0, pos=2, name="Chung cuộc", raw_name="Chung cuộc")
        bo_int, bo_str = 0, "OUTRIGHT"
    else:
        team_a = next((t for t in teams if t.pos == 1), teams[0])
        team_b = next((t for t in teams if t.pos == 2), teams[1])
        bo_int, bo_str = parse_bo_format(raw.get("round"))

    team_by_id = {t.team_id: t for t in teams if t.team_id}
    if not is_outright:
        if team_a.team_id:
            team_by_id[team_a.team_id] = team_a
        if team_b.team_id:
            team_by_id[team_b.team_id] = team_b

    markets = _normalize_markets(
        raw.get("odds") or [],
        team_a,
        team_b,
        team_by_id,
        i18n,
        exrate,
        raw_status == 2,
        include_props,
        include_settled,
        is_outright=is_outright,
    )
    return RaybetMatchDetail(
        match_id=str(raw.get("id") or raw.get("match_id") or ""),
        game_id=int(raw.get("game_id") or LOL_GAME_ID),
        tournament_id=str(raw.get("tournament_id") or ""),
        tournament_name=t_name,
        tournament=t_name,
        bo_type=bo_int,
        bo_format=bo_str,
        status=_STATUS_MAP.get(raw_status, "pre_match"),
        raw_status=raw_status,
        enable_parlay=bool(raw.get("enable_parlay")),
        start_time=parse_raybet_time(raw.get("start_time")),
        end_time=parse_raybet_time(raw.get("end_time")),
        team_a=team_a.name,
        team_b=team_b.name,
        team_home=team_a.name,
        team_away=team_b.name,
        team_home_logo=team_a.logo_url,
        team_away_logo=team_b.logo_url,
        home_team_info=team_a,
        away_team_info=team_b,
        market_count=len(markets),
        markets=markets,
    )


def parse_teams(raw_teams: list[dict[str, Any]]) -> list[RaybetTeam]:
    out: list[RaybetTeam] = []
    for idx, t in enumerate(raw_teams):
        short = str(t.get("team_short_name") or t.get("team_name") or f"Team {idx + 1}").strip()
        score_obj = t.get("score") if isinstance(t.get("score"), dict) else {}
        r_scores = {k: int(v) for k, v in score_obj.items() if re.fullmatch(r"r[1-7]", str(k)) and isinstance(v, (int, float))}
        tot = int(score_obj["total"]) if isinstance(score_obj.get("total"), (int, float)) else None
        logo = format_logo_url(t.get("team_logo_dark") or t.get("team_logo") or t.get("team_logo_light"))
        out.append(
            RaybetTeam(
                team_id=int(t.get("team_id") or 0),
                pos=int(t.get("pos") or (idx + 1)),
                name=short,
                raw_name=str(t.get("team_name") or short),
                logo_url=logo,
                total_score=tot,
                round_scores=r_scores,
            )
        )
    return out


def _normalize_markets(
    raw_odds: list[dict[str, Any]],
    team_a: RaybetTeam,
    team_b: RaybetTeam,
    team_by_id: dict[int, RaybetTeam],
    i18n: dict[str, str],
    exrate: float,
    is_live: bool,
    include_props: bool,
    include_settled: bool,
    *,
    is_outright: bool = False,
) -> list[RaybetMarket]:
    allowed_statuses = {1, 2, 5} if include_settled else {1, 2}
    grouped: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for o in raw_odds:
        if int(o.get("status") or 0) in allowed_statuses:
            grouped[(str(o.get("match_stage") or "final"), int(o.get("odds_group_id") or o.get("group_id") or 0))].append(o)

    markets: list[RaybetMarket] = []
    for (stage, ogid), items in grouped.items():
        first = items[0]
        tag = str(first.get("tag") or "").strip()
        market_is_outright = is_outright or tag.lower() in {"o.select", "o.mselect", "moutright"}
        r_key, r_label = map_stage_to_round(stage, is_outright=market_is_outright)
        en_tpl = str(first.get("group_short_name") or first.get("group_name") or "").strip()
        mtype, mcat = resolve_market_type_and_category(en_tpl, r_key, tag)
        if not include_props and mcat != "main":
            continue
        vi_tpl = i18n.get(en_tpl) or FALLBACK_VI_NAMES.get(en_tpl) or en_tpl
        vi_name = vi_tpl.replace("$T1", team_a.name).replace("$T2", team_b.name).strip()
        en_name = en_tpl.replace("$T1", team_a.name).replace("$T2", team_b.name).strip()

        for sub_suffix, sub_items in _split_multiline_group(items, tag):
            sels = _build_selections(sub_items, tag, team_a, team_b, team_by_id, exrate, is_live)
            if not sels:
                continue
            inv_sum = sum(s.implied_prob_raw for s in sels)
            overround = round((inv_sum - 1.0) * 100.0, 2) if inv_sum > 0 else 0.0
            for s in sels:
                s.implied_prob_devig = round(s.implied_prob_raw / inv_sum, 6) if inv_sum > 0 else s.implied_prob_raw
            markets.append(
                RaybetMarket(
                    market_id=f"mkt_{r_key}_{ogid}_{sub_suffix}" if sub_suffix else f"mkt_{r_key}_{ogid}",
                    odds_group_id=ogid,
                    round_key=r_key,
                    round_label=r_label,
                    market_type=mtype,
                    raw_market_type=mtype,
                    market_category=mcat,
                    market_name_vi=vi_name,
                    market_name_en=en_name,
                    tag=tag,
                    sort_index=int(first.get("sort_index") or 0),
                    is_suspended=all(s.is_suspended for s in sels),
                    overround_pct=overround,
                    selections=sels,
                )
            )
    round_rank = {"outright": 0, "full": 0, "r1": 1, "r2": 2, "r3": 3, "r4": 4, "r5": 5}
    markets.sort(key=lambda m: (round_rank.get(m.round_key, 9), -m.sort_index, m.odds_group_id))
    return markets


def _split_multiline_group(items: list[dict[str, Any]], tag: str) -> list[tuple[str, list[dict[str, Any]]]]:
    if tag not in {"ou", "hdp", "ahdp"} or len(items) <= 2:
        return [("", items)]
    by_abs_line: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for it in items:
        m = _NUM_RE.search(str(it.get("value") or ""))
        key = f"{abs(float(m.group(1))):g}".replace(".", "p") if m else "0"
        by_abs_line[key].append(it)
    if len(by_abs_line) <= 1:
        return [("", items)]
    return sorted(by_abs_line.items(), key=lambda kv: float(kv[0].replace("p", ".")))


def _build_selections(
    items: list[dict[str, Any]],
    tag: str,
    team_a: RaybetTeam,
    team_b: RaybetTeam,
    team_by_id: dict[int, RaybetTeam],
    exrate: float,
    is_live: bool,
) -> list[RaybetSelection]:
    sels: list[RaybetSelection] = []
    for o in items:
        odds_val = float(o.get("odds") or 0.0)
        if odds_val <= 1.0:
            continue
        oid = int(o.get("odds_id") or o.get("id") or 0)
        tid = int(o.get("team_id") or 0)
        val = str(o.get("value") or "").strip()
        raw_name = str(o.get("name") or "").strip()
        label, line, side = format_selection_label(tag, val, raw_name, tid, team_a, team_b, team_by_id)
        min_k, max_k, raw_lim = calc_stake_limits_k(o.get("bet_limit"), exrate=exrate, decimal_odds=odds_val, is_live=is_live)
        st = int(o.get("status") or 1)
        sels.append(
            RaybetSelection(
                selection_id=str(oid),
                odds_id=oid,
                name_vi=label,
                name=label,
                raw_name=raw_name,
                raw_value=val,
                line=line,
                side=side,
                team_id=tid,
                decimal_odds=odds_val,
                implied_prob_raw=round(1.0 / odds_val, 6),
                implied_prob_devig=round(1.0 / odds_val, 6),
                min_stake_k=min_k,
                max_stake_k=max_k,
                bet_limit_raw=raw_lim,
                is_suspended=(st != 1),
                raw_status=st,
                win_result=int(o.get("win") if o.get("win") is not None else -1),
                enable_parlay=bool(o.get("enable_parlay")),
                last_update=int(o["last_update"]) if str(o.get("last_update") or "").isdigit() else None,
            )
        )
    order_map = {"A": 0, "B": 1, "over": 0, "under": 1, "odd": 0, "even": 1}
    sels.sort(key=lambda s: (order_map.get(s.side, 2), s.odds_id))
    return sels


def format_selection_label(
    tag: str,
    val: str,
    raw_name: str,
    tid: int,
    team_a: RaybetTeam,
    team_b: RaybetTeam,
    team_by_id: dict[int, RaybetTeam],
) -> tuple[str, float | None, str]:
    t_obj = team_by_id.get(tid)
    t_side = "A" if tid == team_a.team_id and tid else ("B" if tid == team_b.team_id and tid else "")
    if tag == "crs":
        return f"{team_a.name} {val} {team_b.name}".strip(), None, ""
    if tag == "ou":
        m = _NUM_RE.search(val)
        side = "over" if val.startswith(">") else ("under" if val.startswith("<") else "")
        return val or raw_name, (abs(float(m.group(1))) if m else None), side
    if tag in {"hdp", "ahdp"}:
        m = _NUM_RE.search(val)
        return f"{t_obj.name if t_obj else raw_name} {val}".strip(), (float(m.group(1)) if m else None), t_side
    if tag == "oe":
        return val or raw_name, None, ("odd" if val.lower() == "odd" else "even")
    if tag in {"ab", "abn", "select", "mselect", "o.select", "o.mselect", "moutright"}:
        lbl = t_obj.name if t_obj else (val or raw_name)
        low_v = val.lower()
        ab_side = (
            "blue" if (raw_name == "蓝方" or low_v in {"blue", "blue side"})
            else ("red" if (raw_name == "红方" or low_v in {"red", "red side"}) else "")
        )
        return lbl, None, ab_side
    return (t_obj.name if t_obj else (val or raw_name)), None, t_side
