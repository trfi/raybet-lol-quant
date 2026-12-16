"""Report assembly and post-ensemble Bo3/Bo5 series coherence projection."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backend.engine.devig import DevigResult
from backend.engine.ensemble import (
    EnsembleOutcome,
    enforce_bo3_series_coherence,
    enforce_bo5_series_coherence,
    reliability_label,
)
from backend.engine.kelly import evaluate_bet_sizing
from backend.engine.llm_client import LlmBatchEvaluation, build_default_reasoning_vi
from backend.engine.market_classifier import ParsedMarketSpec, ParsedSelectionSpec
from backend.engine.schemas import (
    EngineMarketInput,
    EngineMatchInput,
    MarketEvaluation,
    MatchPredictionReport,
    MatchQuantitativeContext,
    SelectionPrediction,
)


@dataclass
class InterimMarket:
    raw: EngineMarketInput
    spec: ParsedMarketSpec
    sel_specs: list[ParsedSelectionSpec]
    devig: DevigResult
    stat_probs: list[float | None]
    jev_probs: list[float] | None = None
    outcomes: list[EnsembleOutcome] | None = None


def apply_series_coherence(interims: list[InterimMarket], base_exact: dict[str, float], bo_format: int) -> None:
    if bo_format not in {3, 5}:
        return
    win_a: float | None = None
    over_2_5: float | None = None
    exact_seed = dict(base_exact)

    for im in interims:
        if not im.outcomes or im.spec.round_index != 0:
            continue
        if im.spec.market_type == "match_winner":
            for ss, out in zip(im.sel_specs, im.outcomes):
                if ss.outcome_key == "A":
                    win_a = out.win_prob
        elif im.spec.market_type == "total_maps_ou" and bo_format == 3:
            for ss, out in zip(im.sel_specs, im.outcomes):
                if ss.outcome_key == "over" and ss.line is not None and abs(ss.line - 2.5) < 0.1:
                    over_2_5 = out.win_prob
        elif im.spec.market_type == "exact_map_score":
            for ss, out in zip(im.sel_specs, im.outcomes):
                if ss.outcome_key in exact_seed:
                    exact_seed[ss.outcome_key] = out.win_prob

    q_coh = enforce_bo3_series_coherence(exact_seed, win_a, over_2_5) if bo_format == 3 else enforce_bo5_series_coherence(exact_seed, win_a)
    win_a_coh = sum(v for k, v in q_coh.items() if int(k.split("-")[0]) > int(k.split("-")[1]))

    for im in interims:
        if not im.outcomes or im.spec.round_index != 0:
            continue
        updated: list[EnsembleOutcome] = []
        for ss, out in zip(im.sel_specs, im.outcomes):
            wp = out.win_prob
            if im.spec.market_type == "match_winner":
                wp = win_a_coh if ss.outcome_key == "A" else (1.0 - win_a_coh)
            elif im.spec.market_type == "exact_map_score" and ss.outcome_key in q_coh:
                wp = q_coh[ss.outcome_key]
            elif im.spec.market_type == "map_handicap" and ss.line is not None:
                wp = sum(
                    p for k, p in q_coh.items()
                    if (((int(k.split("-")[0]) - int(k.split("-")[1])) if ss.outcome_key == "A" else (int(k.split("-")[1]) - int(k.split("-")[0]))) + ss.line) > 0.0
                )
            elif im.spec.market_type == "total_maps_ou" and ss.line is not None:
                p_ov = sum(p for k, p in q_coh.items() if (int(k.split("-")[0]) + int(k.split("-")[1])) > ss.line)
                wp = p_ov if ss.outcome_key == "over" else (1.0 - p_ov)
            updated.append(EnsembleOutcome(wp, out.llm_prob, out.confidence, out.weights_used))
        im.outcomes = updated


def assemble_match_report(
    match: EngineMatchInput,
    ctx: MatchQuantitativeContext,
    rel: float,
    warnings: list[str],
    bundle: Any,
    interims: list[InterimMarket],
    llm_eval: LlmBatchEvaluation,
    bankroll_k: float,
    kelly_fraction: float,
    max_stake_k: float,
    *,
    prop_rel: float | None = None,
    llm_attempted: bool = False,
    llm_skipped_reason: str = "",
    llm_available: bool | None = None,
    decision_available: bool | None = None,
    decision_model: str = "",
    decision_reliability_confidence: float | None = None,
    decision_market_confidences: dict[str, float] | None = None,
    decision_risk: dict[str, Any] | None = None,
) -> MatchPredictionReport:
    eff_prop_rel = prop_rel if prop_rel is not None else rel
    bo_str = "OUTRIGHT" if (match.is_outright or match.bo_format == 0) else f"BO{match.bo_format}"
    market_evals: list[MarketEvaluation] = []
    all_sels: list[SelectionPrediction] = []

    for im in interims:
        mkt_rel = rel if (im.spec.market_category == "main" and not match.is_outright) else eff_prop_rel
        mkt_rel_lbl = reliability_label(mkt_rel)
        mkt_modelable = im.spec.is_modelable and all(p is not None for p in im.stat_probs)
        sel_preds: list[SelectionPrediction] = []
        for idx, (sel, s_spec, out) in enumerate(zip(im.raw.selections, im.sel_specs, im.outcomes or [])):
            sizing = evaluate_bet_sizing(
                win_prob=out.win_prob,
                implied_prob_devig=im.devig.true_probs[idx],
                decimal_odds=sel.decimal_odds,
                confidence=out.confidence,
                data_reliability=mkt_rel,
                bankroll_k=bankroll_k,
                kelly_fraction=kelly_fraction,
                max_stake_k=max_stake_k,
                min_stake_k=sel.min_stake_k,
                market_max_stake_k=sel.max_stake_k,
                is_modelable=mkt_modelable,
                is_suspended=im.raw.is_suspended or sel.is_suspended,
                overround_pct=im.devig.overround_pct,
                bo_format=match.bo_format,
                market_type=im.spec.market_type,
            )
            note = llm_eval.market_notes.get(sel.selection_id)
            jev_p = im.jev_probs[idx] if im.jev_probs and idx < len(im.jev_probs) else None
            reason = (note.reasoning_vi if note and note.reasoning_vi else "") or build_default_reasoning_vi(
                market_name_vi=im.raw.market_name, selection_name_vi=sel.name, round_label=im.spec.round_label,
                win_prob=out.win_prob, devig_prob=im.devig.true_probs[idx], ev_pct=sizing.ev_pct,
                stat_prob=im.stat_probs[idx], jev_prob=jev_p, data_reliability=mkt_rel,
                is_modelable=mkt_modelable, market_type=im.spec.market_type,
            )
            sel_warns = list(warnings) + ([] if mkt_modelable else ["NO_EDGE: Kèo nhiễu hoặc thiếu dữ liệu định lượng chuyên biệt."])
            sp = SelectionPrediction(
                signal_id=f"sig_{match.match_id}_{im.raw.market_id}_{sel.selection_id}",
                match_id=match.match_id, tournament=match.tournament, bo_format=bo_str,
                team_a=match.team_a, team_b=match.team_b, start_time=match.start_time,
                round_label=im.spec.round_label, market_id=im.raw.market_id, selection_id=sel.selection_id,
                market_type=im.spec.market_type, market_category=im.spec.market_category,
                market_name_vi=im.raw.market_name, selection_name_vi=sel.name, line=s_spec.line,
                decimal_odds=sel.decimal_odds, implied_prob_raw=round(im.devig.raw_implied[idx], 6),
                implied_prob_devig=round(im.devig.true_probs[idx], 6), overround_pct=im.devig.overround_pct,
                stat_prob=round(float(im.stat_probs[idx]), 6) if im.stat_probs[idx] is not None else None,
                jev_prob=round(float(jev_p), 6) if jev_p is not None else None,
                llm_prob=round(float(out.llm_prob), 6) if out.llm_prob is not None else None,
                win_prob=round(out.win_prob, 6), edge_pct=sizing.edge_pct, ev_pct=sizing.ev_pct,
                confidence=out.confidence, data_reliability=mkt_rel, data_reliability_label=mkt_rel_lbl,
                tier=sizing.tier, kelly_stake_k=sizing.recommended_stake_k,
                min_stake_k=sel.min_stake_k, max_stake_k=sel.max_stake_k,
                composite_score=sizing.composite_score, reasoning_vi=reason, warnings=sel_warns,
            )
            sel_preds.append(sp)
            all_sels.append(sp)

        market_evals.append(
            MarketEvaluation(
                market_id=im.raw.market_id, round_key=im.spec.round_key, round_label=im.spec.round_label,
                market_type=im.spec.market_type, market_category=im.spec.market_category,
                market_name_vi=im.raw.market_name, is_suspended=im.raw.is_suspended, is_modelable=mkt_modelable,
                overround_pct=im.devig.overround_pct, shin_z=im.devig.shin_z, selections=sel_preds,
            )
        )

    top_signals = sorted([s for s in all_sels if s.tier in {"S", "A", "B"}], key=lambda x: x.composite_score, reverse=True)
    hist = [] if match.is_outright else (bundle.map_kills[1].ui_histogram() if 1 in bundle.map_kills else [])
    series_sum = {} if match.is_outright else {"match_win_a": bundle.series.match_win_prob_a, "match_win_b": bundle.series.match_win_prob_b, **bundle.series.exact_scores}
    return MatchPredictionReport(
        match_id=match.match_id, tournament=match.tournament, bo_format=bo_str,
        team_a=match.team_a, team_b=match.team_b, data_reliability=rel, prop_reliability=eff_prop_rel,
        data_reliability_label=reliability_label(rel), tournament_patch=ctx.tournament_patch,
        tournament_stage=ctx.tournament_stage, is_low_data_warning=ctx.is_showmatch or rel < 0.40,
        llm_attempted=llm_attempted, llm_skipped_reason=llm_skipped_reason, llm_available=llm_available,
        decision_available=decision_available, decision_model=decision_model,
        decision_reliability_confidence=decision_reliability_confidence,
        decision_market_confidences=dict(decision_market_confidences or {}),
        decision_risk=decision_risk,
        series_summary=series_sum, kill_distribution=hist, markets=market_evals,
        top_signals=top_signals, warnings=warnings,
    )
