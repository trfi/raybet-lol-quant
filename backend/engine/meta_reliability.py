"""Hierarchical Empirical Bayes tournament priors, split main/prop reliability, and situational warnings."""
from __future__ import annotations

import re
from typing import Any

from backend.engine.schemas import MatchQuantitativeContext

_SHOWMATCH_PAT = re.compile(
    r"(caster|host|showmatch|all[- ]?star|charity|streamer|celebrity|influencer|fun\s*cup)",
    re.IGNORECASE,
)


def _try_num(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _blend_prior(
    tourn_val: float | None, patch_val: float | None, global_val: float,
    n_tourn: float, n_patch: float, *, k0: float = 16.0, kp: float = 0.15,
) -> float:
    num, den = k0 * float(global_val), k0
    if tourn_val is not None and tourn_val > 0 and n_tourn > 0:
        num += n_tourn * float(tourn_val)
        den += n_tourn
    if patch_val is not None and patch_val > 0 and n_patch > 0:
        wp = kp * min(16.0, float(n_patch))
        num += wp * float(patch_val)
        den += wp
    return round(num / den, 4)


def compute_meta_maturity(eff_tourn_games: float, patch_games_a: int, patch_games_b: int) -> float:
    t_norm = min(1.0, max(0.0, float(eff_tourn_games)) / 42.0)
    p_norm = min(1.0, max(0.0, float(min(patch_games_a, patch_games_b))) / 12.0)
    return round(min(1.0, max(0.42, 0.42 + 0.58 * (0.60 * t_norm + 0.40 * p_norm))), 4)


def compute_hierarchical_priors(
    ctx: MatchQuantitativeContext, eff_tourn_games: float, has_known_patch: bool,
) -> dict[str, float]:
    tm = ctx.tournament_meta or {}
    ta, tb = ctx.team_a, ctx.team_b
    n_t = max(0.0, float(eff_tourn_games))
    n_p = float(ta.patch_games_count + tb.patch_games_count) if has_known_patch else 0.0

    kills = _blend_prior(_try_num(tm.get("avg_total_kills")), 0.5 * (ta.avg_total_kills + tb.avg_total_kills), ctx.league_avg_total_kills, n_t, n_p)
    blue_wr = _blend_prior(_try_num(tm.get("blue_side_wr")), 0.5 * (ta.blue_side_win_rate + tb.blue_side_win_rate), ctx.league_blue_win_rate, n_t, n_p, k0=20.0)
    dur = _blend_prior(_try_num(tm.get("avg_duration_min")), 0.5 * (ta.avg_game_duration_min + tb.avg_game_duration_min), ctx.league_avg_duration_min, n_t, n_p)
    drg = _blend_prior(_try_num(tm.get("avg_total_dragons")), 0.5 * (ta.avg_dragons_for + ta.avg_dragons_against + tb.avg_dragons_for + tb.avg_dragons_against), ctx.league_avg_dragons, n_t, n_p)
    bar = _blend_prior(_try_num(tm.get("avg_total_barons")), 0.5 * (ta.avg_barons_for + ta.avg_barons_against + tb.avg_barons_for + tb.avg_barons_against), ctx.league_avg_barons, n_t, n_p)
    twr = _blend_prior(_try_num(tm.get("avg_total_towers")), 0.5 * (ta.avg_towers_for + ta.avg_towers_against + tb.avg_towers_for + tb.avg_towers_against), ctx.league_avg_towers, n_t, n_p)
    p10_in = _try_num(tm.get("pre_10m_kills"))
    if p10_in is not None and n_t > 0:
        pre10 = _blend_prior(p10_in, 0.5 * (ta.pre_10m_kills_avg + tb.pre_10m_kills_avg), ctx.league_pre_10m_kills, n_t, n_p)
    else:
        pre10 = round(ctx.league_pre_10m_kills * (0.5 + 0.5 * (kills / max(10.0, ctx.league_avg_total_kills))), 4)
    return {
        "league_avg_total_kills": kills, "league_blue_win_rate": blue_wr, "league_avg_duration_min": dur,
        "league_avg_dragons": drg, "league_avg_barons": bar, "league_avg_towers": twr, "league_pre_10m_kills": pre10,
    }


def _append_unique(warnings: list[str], msg: str, token: str) -> None:
    low_tok = token.lower()
    if not any(low_tok in w.lower() for w in warnings):
        warnings.append(msg)


def finalize_reliability(
    ctx: MatchQuantitativeContext, tournament: str = "", *, bo_format: int = 3, is_outright: bool = False,
) -> MatchQuantitativeContext:
    ta, tb = ctx.team_a, ctx.team_b
    na = ta.effective_sample_size or float(ta.sample_games)
    nb = tb.effective_sample_size or float(tb.sample_games)
    is_caster_or_showmatch = bool(_SHOWMATCH_PAT.search(tournament))
    showmatch_flag = ctx.is_showmatch or is_caster_or_showmatch

    tm = dict(ctx.tournament_meta or {})
    t_patch = str(tm.get("patch_version") or ctx.tournament_patch or "").strip()
    t_stage = str(tm.get("stage") or ctx.tournament_stage or "").strip()
    is_fearless = bool(tm["is_fearless_draft"]) if tm.get("is_fearless_draft") is not None else bool(ctx.is_fearless_draft)
    t_games = int(tm["games_played"]) if tm.get("games_played") is not None else int(ctx.tournament_games_played)
    cm_games = int((ctx.champion_meta or {}).get("sample_games") or 0)
    eff_games = float(tm["effective_stage_games"]) if _try_num(tm.get("effective_stage_games")) is not None else float(t_games)
    if is_outright and eff_games <= 0.0 and cm_games > 0:
        eff_games = float(cm_games)

    warnings = list(ctx.warnings)
    if is_outright:
        computed = max(0.0, eff_games) / (max(0.0, eff_games) + 18.0)
        rel = ctx.data_reliability if ctx.data_reliability is not None else computed
        if eff_games < 4.0:
            rel = min(rel, 0.12)
        if is_caster_or_showmatch or (showmatch_flag and eff_games < 5.0):
            rel = min(rel, 0.16)
    else:
        computed = (min(na, nb) / (min(na, nb) + 14.0)) * 0.7 + ((na + nb) / (na + nb + 28.0)) * 0.3
        rel = ctx.data_reliability if ctx.data_reliability is not None else computed
        if min(na, nb) == 0 and (na + nb) < 4:
            rel = min(rel, 0.12)
        if is_caster_or_showmatch or (showmatch_flag and min(na, nb) < 5):
            rel = min(rel, 0.16)
        for is_a, team in ((True, ta), (False, tb)):
            if team.roster_continuity < 0.70:
                has_warn = any("đội hình" in w.lower() and (team.team_name.lower() in w.lower() or "biến động lớn" in w.lower()) for w in warnings)
                if not has_warn:
                    rel *= max(0.55, 0.55 + 0.45 * (team.roster_continuity / 0.70))
                    warnings.append(f"{team.team_name}: Đội hình có biến động lớn gần đây (độ ổn định đội hình {team.roster_continuity:.0%}), giảm độ tin cậy mô hình.")
                    inflated_rd = round(min(260.0, team.glicko_rd * (1.0 + (0.70 - team.roster_continuity) * 1.5)), 1)
                    ta, tb = (team.model_copy(update={"glicko_rd": inflated_rd}), tb) if is_a else (ta, team.model_copy(update={"glicko_rd": inflated_rd}))
        if t_patch and not showmatch_flag:
            if ta.patch_games_count == 0:
                ta = ta.model_copy(update={"glicko_rd": round(min(260.0, ta.glicko_rd * 1.15), 1)})
            if tb.patch_games_count == 0:
                tb = tb.model_copy(update={"glicko_rd": round(min(260.0, tb.glicko_rd * 1.15), 1)})

    has_meta_signal = bool(
        is_outright or tm or t_patch or t_stage or t_games > 0 or ta.patch_version or tb.patch_version
        or ta.patch_games_count > 0 or tb.patch_games_count > 0 or ctx.meta_maturity < 1.0
    )
    if _try_num(tm.get("meta_maturity")) is not None:
        maturity = round(min(1.0, max(0.42, float(tm["meta_maturity"]))), 4)
    elif is_outright:
        maturity = round(min(1.0, max(0.42, 0.42 + 0.58 * min(1.0, max(0.0, eff_games) / 42.0))), 4)
    elif has_meta_signal:
        maturity = compute_meta_maturity(eff_games, ta.patch_games_count, tb.patch_games_count)
    else:
        maturity = compute_meta_maturity(na + nb, int(na), int(nb))

    main_rel = round(max(0.02, min(0.98, rel)), 4)
    prop_rel = round(max(0.02, min(main_rel, float(ctx.prop_reliability) if ctx.prop_reliability is not None else main_rel * maturity)), 4)
    priors = compute_hierarchical_priors(ctx.model_copy(update={"team_a": ta, "team_b": tb}), eff_games, bool(t_patch and not is_outright))

    if showmatch_flag or main_rel < 0.25:
        _append_unique(warnings, "Giải showmatch / thiếu lịch sử thi đấu chuyên nghiệp: mô hình tự động co xác suất về tỷ lệ khử biên thị trường.", "showmatch")
    thin_patch = (eff_games < 8.0) if is_outright else (min(ta.patch_games_count, tb.patch_games_count) < 3 or eff_games < 8.0)
    if t_patch and not showmatch_flag and thin_patch:
        _append_unique(warnings, f"Đầu phiên bản giải {t_patch}: mẫu thực chiến trên patch khóa còn mỏng, biên dao động meta cao.", f"phiên bản giải {t_patch}")
    if has_meta_signal and maturity < 0.60 and not showmatch_flag:
        _append_unique(warnings, f"Độ chín meta thấp ({maturity:.0%}): kèo phụ nhạy cảm với Cấm/Chọn trước trận, hạ độ tin cậy kèo phụ ({prop_rel:.0%}).", "độ chín meta thấp")
    if not is_outright:
        for team in (ta, tb):
            if team.rest_hours is not None and team.rest_hours < 36.0 and team.maps_played_last_72h >= 4:
                _append_unique(warnings, f"{team.team_name}: Lịch đấu dày ({team.maps_played_last_72h} ván/72h, nghỉ {team.rest_hours:.0f}h < 36h), lưu ý thể lực.", f"{team.team_name}: lịch đấu dày")
        if bo_format == 1:
            _append_unique(warnings, "Thể thức Bo1 phương sai cao: rủi ro biến số cấp 1 & Cấm/Chọn lớn, giảm tỷ trọng cửa trên sâu.", "thể thức bo1")

    return ctx.model_copy(
        update={
            "team_a": ta, "team_b": tb, "data_reliability": main_rel, "prop_reliability": prop_rel,
            "tournament_patch": t_patch, "tournament_stage": t_stage, "is_fearless_draft": is_fearless,
            "tournament_games_played": t_games, "meta_maturity": maturity, "is_showmatch": showmatch_flag,
            "warnings": warnings, **priors,
        }
    )
