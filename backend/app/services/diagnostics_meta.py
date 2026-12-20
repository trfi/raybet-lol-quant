from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, desc, func, not_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.models import BetLedgerRecord, MarketSnapshotRecord, MatchRecord, PredictionRecord
from backend.db.repository import _as_utc
from backend.providers.raybet.client import get_cached_i18n_vi
from backend.providers.raybet.i18n_catalog import _PROP_MARKET_TYPES, is_mapped_i18n_template

_MAIN_EN = {"Winner", "Correct Map Score", "Match Handicap", "Total Maps"}
_MAIN_TYPES = {"match_winner", "map_winner", "map_handicap", "exact_map_score", "total_maps_ou"}
_OBJ_TYPES = {"game_duration_ou", "first_dragon", "total_dragons_ou", "dragon_soul", "dragon_handicap", "elder_dragon_prop", "first_herald", "first_baron", "total_barons_ou", "first_tower", "tower_handicap", "total_towers_ou", "first_inhibitor", "total_inhibitors_ou"}
_CHAMP_PREFIXES = ("champion_", "most_picked", "most_banned", "unique_champions")
_EXOTIC_TAGS = {"o.select", "o.mselect", "moutright", "select", "mselect", "ab", "abn"}
_NON_ACTIONABLE_UNMODELED_TYPES = (
    "kills_odd_even",
    "dragon_attribute_rng",
    "baron_form_rng",
    "baron_buff_prop",
    "baron_stolen_prop",
    "dragon_stolen_prop",
    "atakhan_form_rng",
    "atakhan_location_rng",
    "atakhan_slain_time_prop",
    "fastest_atakhan_map_prop",
    "elder_dragon_prop",
    "elemental_dragon_prop",
    "second_herald",
    "first_herald_location_prop",
    "first_dragon_time_prop",
    "first_tower_location_prop",
    "first_tower_time_prop",
    "first_high_ground_tower_location_prop",
    "first_inhibitor_location_prop",
    "first_scuttler_location_prop",
    "inhibitor_respawn_prop",
    "last_killed_role_prop",
    "last_killed_role_baron_prop",
    "group_winner_prop",
    "summoner_spells_prop",
    "role_champion_used_prop",
    "both_teams_first_2_towers",
    "both_teams_first_2_dragons",
    "both_teams_rift_herald",
    "first_blood_role_prop",
    "first_blood_assists_prop",
    "triple_kill_occur",
)
_SIDE_GATED_FIRST_OBJ_TYPES = ("first_dragon", "first_blood", "first_herald", "first_baron", "first_tower", "first_inhibitor")
_BLUE_RED_SIDE_LABELS = ("Blue Side", "Red Side", "Bên xanh", "Bên đỏ", "Đội xanh", "Đội đỏ", "蓝方", "红方")
_NON_LOL_I18N_RE = re.compile(
    r"(?:\b(?:hero|heroes|dire|radiant|safelane|safe lane|offlane|off lane|farm lane|clash lane|"
    r"primary attribute|strength|agility|intelligence|roshan|aegis|barracks|buyback|courier|"
    r"tormentor|wisdom rune|aghanim|tyrant|overlord|tempest dragon|storm dragon|abyssal dragons?|dark dragons?|"
    r"within 5 minutes 30 seconds|daytime|nighttime)\b|"
    r"\bpos(?:ition)?\s*[1-5]\b|ban ngày|ban đêm|anh hùng|thuộc tính chính)",
    re.I,
)
_LOL_EN_I18N_RE = re.compile(
    r"\b(?:champions?|picks?|picked|bans?|banned|banning|dragons?|drakes?|soul|baron|"
    r"herald|atakhan|void\w*|grubs?|elder|towers?|turrets?|inhibitors?|nexus|penta\w*|outright)\b",
    re.I,
)
_LOL_VI_I18N_RE = re.compile(
    r"(?:^|[^\w])(?:tướng|rồng|trụ|cấm|chọn|vô địch|nhà lính|nhà chính|sâu hư không|sứ giả)(?=[^\w]|$)",
    re.I,
)


def _is_lol_i18n_template(en_key: str, vi_value: str) -> bool:
    combined = f"{en_key} {vi_value}"
    if _NON_LOL_I18N_RE.search(combined):
        return False
    return bool(_LOL_EN_I18N_RE.search(en_key or "") or _LOL_VI_I18N_RE.search(vi_value or ""))


def _iso_utc(dt: datetime | None) -> str | None:
    aware = _as_utc(dt)
    return aware.isoformat().replace("+00:00", "Z") if aware is not None else None


def _loads_json(raw: str | None, default: Any) -> Any:
    try:
        val = json.loads(raw or "")
        return val if isinstance(val, type(default)) else default
    except Exception:
        return default


async def aggregate_actionable_unmodeled_markets(session: AsyncSession) -> list[dict[str, Any]]:
    stmt = (
        select(PredictionRecord.market_type, PredictionRecord.market_name_vi, func.count(PredictionRecord.signal_id).label("cnt"))
        .where(
            PredictionRecord.stat_prob.is_(None),
            PredictionRecord.market_type.notin_(_NON_ACTIONABLE_UNMODELED_TYPES),
            not_(
                and_(
                    PredictionRecord.market_type.in_(_SIDE_GATED_FIRST_OBJ_TYPES),
                    PredictionRecord.selection_name_vi.in_(_BLUE_RED_SIDE_LABELS),
                )
            ),
        )
        .group_by(PredictionRecord.market_type, PredictionRecord.market_name_vi)
        .order_by(desc(func.count(PredictionRecord.signal_id)), PredictionRecord.market_type.asc(), PredictionRecord.market_name_vi.asc())
        .limit(20)
    )
    return [{"market_type": str(mt or ""), "market_name_vi": str(vi or ""), "count": int(cnt or 0)} for mt, vi, cnt in (await session.execute(stmt)).all()]


async def aggregate_active_meta_radar(session: AsyncSession) -> dict[str, Any]:
    rows = list((await session.execute(select(MatchRecord).where(MatchRecord.status == "pre_match"))).scalars().all())
    outright = locked = unknown = 0
    stages: dict[str, int] = {}
    main_rels, prop_rels, cold_starts = [], [], []
    unknown_tourns: set[str] = set()
    for m in rows:
        ctx = _loads_json(m.historical_context_json, {})
        tm = ctx.get("tournament_meta") if isinstance(ctx.get("tournament_meta"), dict) else {}
        patch = str(tm.get("patch_version") or "").strip()
        stage = str(tm.get("stage") or "unknown").strip() or "unknown"
        outright += int(m.bo_type == 0)
        if patch and patch.lower() != "unknown":
            locked += 1
        else:
            unknown += 1
            if (m.tournament_name or "").strip():
                unknown_tourns.add(m.tournament_name.strip())
        stages[stage] = stages.get(stage, 0) + 1
        m_rel = float(m.data_reliability or 0.0)
        p_rel = float(ctx["prop_reliability"]) if ctx.get("prop_reliability") is not None else m_rel
        main_rels.append(m_rel)
        prop_rels.append(p_rel)
        if m_rel >= 0.50 and p_rel < 0.45 and len(cold_starts) < 10:
            cold_starts.append({"match_id": m.match_id, "tournament_name": m.tournament_name, "match_label": f"{m.team_home} vs {m.team_away}".strip(), "main_reliability": round(m_rel, 4), "prop_reliability": round(p_rel, 4)})
    return {
        "total_active_matches": len(rows), "outright_count": outright, "locked_patch_count": locked, "unknown_patch_count": unknown, "stage_counts": stages,
        "avg_main_reliability": round(sum(main_rels) / len(main_rels), 4) if main_rels else 0.0,
        "avg_prop_reliability": round(sum(prop_rels) / len(prop_rels), 4) if prop_rels else 0.0,
        "unknown_patch_tournaments": sorted(unknown_tourns)[:10], "cold_start_matches": cold_starts,
    }


async def aggregate_settlement_health(session: AsyncSession, now: datetime) -> dict[str, Any]:
    pending = list((await session.execute(select(BetLedgerRecord).where(BetLedgerRecord.status == "pending"))).scalars().all())
    mids = {b.match_id for b in pending if b.match_id}
    match_map = {str(mid): (st, int(bo if bo is not None else 3)) for mid, st, bo in ((await session.execute(select(MatchRecord.match_id, MatchRecord.start_time, MatchRecord.bo_type).where(MatchRecord.match_id.in_(mids)))).all() if mids else [])}
    outright_cnt, stale_items = 0, []
    for b in pending:
        st_dt, bo_type = match_map.get(b.match_id, (None, 3))
        mt = (b.market_type or "").strip().lower()
        if (b.round_label or "").strip() == "Chung cuộc" or mt.startswith("outright") or bo_type == 0:
            outright_cnt += 1
            continue
        placed_utc, start_utc = _as_utc(b.placed_at), _as_utc(st_dt)
        hours = round(max(0.0, (now - placed_utc).total_seconds() / 3600.0), 2) if placed_utc else 0.0
        is_stale = (
            (now - start_utc) > timedelta(hours=12)
            if start_utc is not None
            else (placed_utc is not None and (now - placed_utc) > timedelta(hours=18))
        )
        if is_stale:
            stale_items.append({
                "bet_id": b.bet_id, "match_label": b.match_label, "market_name_vi": b.market_name_vi,
                "mode": b.mode, "placed_at": _iso_utc(b.placed_at), "start_time": _iso_utc(st_dt), "hours_pending": hours,
            })
    stale_items.sort(key=lambda x: -x["hours_pending"])
    return {"total_pending_count": len(pending), "outright_pending_count": outright_cnt, "stale_regular_pending_count": len(stale_items), "stale_regular_pending_items": stale_items[:10]}


def _fin_bucket(b: dict[str, Any]) -> dict[str, Any]:
    decided, clvs, briers = b["won"] + b["lost"], b["clvs"], b["briers"]
    return {
        "decided": decided, "won": b["won"], "lost": b["lost"], "hit_rate": round(b["won"] / decided, 4) if decided else None,
        "staked_k": round(b["staked"], 2), "profit_k": round(b["profit"], 2),
        "roi_pct": round((b["profit"] / b["staked"]) * 100.0, 2) if b["staked"] > 0 else None,
        "avg_clv_pct": round(sum(clvs) / len(clvs), 2) if clvs else None, "clv_samples": len(clvs),
        "brier_score": round(sum(briers) / len(briers), 4) if briers else None,
    }


async def aggregate_quant_family_clv(session: AsyncSession, cutoff_bets: datetime) -> dict[str, Any]:
    bets = list((await session.execute(select(BetLedgerRecord).where(BetLedgerRecord.placed_at >= cutoff_bets, BetLedgerRecord.status != "cancelled"))).scalars().all())
    sids, mids = {b.signal_id for b in bets if b.signal_id}, {b.match_id for b in bets if b.match_id}
    pred_map = {str(sid): (ovr, bof) for sid, ovr, bof in ((await session.execute(select(PredictionRecord.signal_id, PredictionRecord.overround_pct, PredictionRecord.bo_format).where(PredictionRecord.signal_id.in_(sids)))).all() if sids else [])}
    match_bo = {str(mid): int(bo if bo is not None else 3) for mid, bo in ((await session.execute(select(MatchRecord.match_id, MatchRecord.bo_type).where(MatchRecord.match_id.in_(mids)))).all() if mids else [])}
    missing_snap_keys = {
        (b.match_id, b.selection_id)
        for b in bets
        if b.overround_pct_at_bet is None and pred_map.get(b.signal_id, (None, None))[0] is None and b.match_id and b.selection_id
    }
    snap_overrounds: dict[tuple[str, str], list[tuple[datetime | None, float]]] = {}
    if missing_snap_keys:
        snap_mids = {k[0] for k in missing_snap_keys}
        snap_sels = {k[1] for k in missing_snap_keys}
        snap_rows = (
            await session.execute(
                select(
                    MarketSnapshotRecord.match_id,
                    MarketSnapshotRecord.selection_id,
                    MarketSnapshotRecord.overround,
                    MarketSnapshotRecord.captured_at,
                ).where(
                    MarketSnapshotRecord.match_id.in_(snap_mids),
                    MarketSnapshotRecord.selection_id.in_(snap_sels),
                    MarketSnapshotRecord.overround > 0.0,
                )
            )
        ).all()
        for mid, sel_id, snap_ovr, cap_at in snap_rows:
            k = (str(mid), str(sel_id))
            if k in missing_snap_keys and snap_ovr is not None:
                snap_overrounds.setdefault(k, []).append((_as_utc(cap_at), float(snap_ovr)))
    mk = lambda keys: {k: {"won": 0, "lost": 0, "staked": 0.0, "profit": 0.0, "clvs": [], "briers": []} for k in keys}
    groups = {
        "by_family": mk(("main_series", "kill_player_props", "duration_objectives", "champion_outright")),
        "by_round_band": mk(("full_series", "early_maps_r1_r2", "fearless_late_r3_r5", "outright")),
        "by_vig_band": mk(("normal_vig_le_7_5", "high_vig_gt_7_5", "unknown_vig")),
        "by_bo_format": mk(("bo1", "bo3_bo5", "outright")),
    }
    for b in bets:
        mt, rl = (b.market_type or "").strip().lower(), (b.round_label or "").strip()
        pred_ovr, bof = pred_map.get(b.signal_id, (None, None))
        ovr = b.overround_pct_at_bet if b.overround_pct_at_bet is not None else pred_ovr
        if ovr is None and (cand := snap_overrounds.get((b.match_id, b.selection_id))):
            placed_utc = _as_utc(b.placed_at)
            if placed_utc is not None:
                _, ovr = min(cand, key=lambda item: abs((item[0] - placed_utc).total_seconds()) if item[0] is not None else float("inf"))
            else:
                _, ovr = max(cand, key=lambda item: item[0].timestamp() if item[0] is not None else 0.0)
        bo_type = match_bo.get(b.match_id)
        is_out = rl == "Chung cuộc" or mt.startswith("outright") or (bof or "").upper() == "OUTRIGHT" or bo_type == 0
        fam = "champion_outright" if (is_out or mt.startswith(_CHAMP_PREFIXES)) else ("duration_objectives" if mt in _OBJ_TYPES else ("main_series" if (mt in _MAIN_TYPES or b.market_category == "main") else "kill_player_props"))
        rband = "outright" if is_out else ("early_maps_r1_r2" if rl.upper() in {"R1", "R2"} else ("fearless_late_r3_r5" if rl.upper() in {"R3", "R4", "R5"} else "full_series"))
        vband = "unknown_vig" if ovr is None else ("high_vig_gt_7_5" if float(ovr) > 7.5 else "normal_vig_le_7_5")
        bfmt = "outright" if is_out else ("bo1" if ((bof or "").upper() == "BO1" or bo_type == 1) else "bo3_bo5")
        for g_key, b_key in (("by_family", fam), ("by_round_band", rband), ("by_vig_band", vband), ("by_bo_format", bfmt)):
            bk = groups[g_key][b_key]
            if b.clv_pct is not None:
                bk["clvs"].append(float(b.clv_pct))
            if b.status in {"won", "lost"}:
                bk["won" if b.status == "won" else "lost"] += 1
                bk["staked"] += float(b.stake_k or 0.0)
                bk["profit"] += float(b.profit_k or 0.0)
                if b.win_prob_at_bet and b.win_prob_at_bet > 0:
                    bk["briers"].append((float(b.win_prob_at_bet) - (1.0 if b.status == "won" else 0.0)) ** 2)
    return {g: {k: _fin_bucket(v) for k, v in buckets.items()} for g, buckets in groups.items()}


async def aggregate_raybet_schema_discovery(session: AsyncSession, scrub_fn: Callable[[str | None], str]) -> dict[str, Any]:
    matches = list((await session.execute(select(MatchRecord).where(MatchRecord.status == "pre_match"))).scalars().all())
    mids = {m.match_id for m in matches}
    stat_ok: dict[tuple[str, str], bool] = {}
    if mids:
        for mid, mkt_id, sp in (await session.execute(select(PredictionRecord.match_id, PredictionRecord.market_id, PredictionRecord.stat_prob).where(PredictionRecord.match_id.in_(mids)))).all():
            k = (str(mid), str(mkt_id or ""))
            stat_ok[k] = stat_ok.get(k, False) or (sp is not None)
    wire, champs = [], []
    seen_w, seen_c = set(), set()
    for m in matches:
        for mk in _loads_json(m.raw_markets_json, []):
            if not isinstance(mk, dict):
                continue
            tag, en = str(mk.get("tag") or "").strip(), str(mk.get("market_name_en") or "").strip()
            vi, mtype = str(mk.get("market_name_vi") or "").strip(), str(mk.get("market_type") or mk.get("raw_market_type") or "").strip()
            has_sp = stat_ok.get((m.match_id, str(mk.get("market_id") or "")), False)
            sels = mk.get("selections") if isinstance(mk.get("selections"), list) else []
            if len(wire) < 15 and (m.bo_type == 0 or tag.lower() in _EXOTIC_TAGS or (en and en not in _PROP_MARKET_TYPES and en not in _MAIN_EN) or mtype == "unknown_prop"):
                wk = (tag.lower(), en)
                if wk not in seen_w:
                    seen_w.add(wk)
                    wire.append({
                        "match_id": m.match_id, "tournament_name": scrub_fn(m.tournament_name), "bo_type": m.bo_type, "odds_group_id": int(mk.get("odds_group_id") or 0),
                        "tag": scrub_fn(tag), "round_key": scrub_fn(str(mk.get("round_key") or "")), "round_label": scrub_fn(str(mk.get("round_label") or "")),
                        "market_name_en": scrub_fn(en), "market_name_vi": scrub_fn(vi), "resolved_market_type": scrub_fn(mtype), "has_stat_prob": has_sp, "selection_count": len(sels),
                        "sample_selections": [{"raw_name": scrub_fn(str(s.get("raw_name") or "")), "raw_value": scrub_fn(str(s.get("raw_value") or "")), "name_vi": scrub_fn(str(s.get("name_vi") or s.get("name") or "")), "line": s.get("line"), "side": scrub_fn(str(s.get("side") or "")), "team_id": int(s.get("team_id") or 0), "decimal_odds": float(s.get("decimal_odds") or 0.0)} for s in sels[:5] if isinstance(s, dict)],
                    })
            if len(champs) < 20 and mtype.startswith(_CHAMP_PREFIXES) and not has_sp:
                for s in sels:
                    if not isinstance(s, dict) or len(champs) >= 20:
                        break
                    rn, nv = str(s.get("raw_name") or ""), str(s.get("name_vi") or s.get("name") or "")
                    ck = (m.tournament_name, en, rn or nv)
                    if ck not in seen_c:
                        seen_c.add(ck)
                        champs.append({"tournament_name": scrub_fn(m.tournament_name), "market_name_en": scrub_fn(en), "market_type": scrub_fn(mtype), "raw_name": scrub_fn(rn), "name_vi": scrub_fn(nv)})
    seen_i18n: set[str] = set()
    unmapped: list[dict[str, str]] = []
    for k, v in sorted(get_cached_i18n_vi().items(), key=lambda kv: kv[0].strip()):
        k_clean = k.strip()
        if not k_clean or k_clean in seen_i18n or k_clean in _MAIN_EN or is_mapped_i18n_template(k_clean) or not _is_lol_i18n_template(k_clean, v):
            continue
        seen_i18n.add(k_clean)
        unmapped.append({"en_key": scrub_fn(k_clean), "vi_value": scrub_fn(v)})
        if len(unmapped) >= 30:
            break
    return {"exotic_and_outright_wire_samples": wire, "unresolved_champion_selections": champs, "unmapped_i18n_lol_templates": unmapped}
