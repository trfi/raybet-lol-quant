"""End-to-end Hybrid Quant + Gemini Decision 2 + LLM match evaluation orchestrator."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from backend.config import get_settings
from backend.engine.adapters import coerce_match_input, coerce_quant_context
from backend.engine.devig import devig_market
from backend.engine.ensemble import combine_market_probabilities
from backend.engine.jev_client import JevBatchEvaluation, JevClient
from backend.engine.llm_client import LlmBatchEvaluation, LlmClient
from backend.engine.market_classifier import ParsedMarketSpec
from backend.engine.report_builder import InterimMarket, apply_series_coherence, assemble_match_report
from backend.engine.schemas import EngineMatchInput, MatchPredictionReport, ProviderHealthResult
from backend.engine.stats_models import build_match_stat_bundle, evaluate_market_stat_probs


def _reliability_for_market(
    spec: ParsedMarketSpec, match: EngineMatchInput, main_rel: float, prop_rel: float,
) -> float:
    return main_rel if (spec.market_category == "main" and not match.is_outright) else prop_rel


def _apply_decision_adjustments(
    jev_eval: JevBatchEvaluation, main_rel: float, prop_rel: float, warnings: list[str],
) -> tuple[float, float, dict[str, Any] | None]:
    rel_reduced = False
    if jev_eval.reliability_score is not None and jev_eval.reliability_score < main_rel:
        ratio = prop_rel / max(1e-6, main_rel)
        rc = max(0.0, min(1.0, float(jev_eval.reliability_confidence))) if jev_eval.reliability_confidence is not None else 0.5
        alpha = 0.15 + 0.20 * rc
        main_rel = round((1.0 - alpha) * main_rel + alpha * jev_eval.reliability_score, 4)
        prop_rel = round(max(0.02, min(main_rel, main_rel * ratio)), 4)
        rel_reduced = True

    if jev_eval.reliability_confidence is not None and jev_eval.reliability_confidence < 0.45:
        msg = "Độ bất định phân kỳ cao (Gemini Decision spread-aware confidence thấp): thận trọng với kèo phụ."
        if msg not in warnings:
            warnings.append(msg)
        if not rel_reduced:
            prop_rel = round(max(0.02, min(main_rel, prop_rel * 0.92)), 4)

    decision_risk: dict[str, Any] | None = None
    if jev_eval.available:
        now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        if jev_eval.volatility_risk is not None:
            vp, vc = jev_eval.volatility_risk
            decision_risk = {"p": round(vp, 4), "conf": round(vc, 4), "blocked": False, "reason_vi": "", "evaluated_at": now_iso}
            if vp >= 0.70:
                warn_msg = f"Cảnh báo biến động ngữ cảnh (Gemini Decision 2): rủi ro bất thường về động lực/phong độ ({vp:.0%})."
                if warn_msg not in warnings:
                    warnings.append(warn_msg)
                pre_main = main_rel
                mult = max(0.85, 1.0 - 0.15 * vp)
                adj_main = round(main_rel * mult, 4)
                main_rel = max(0.40, adj_main) if pre_main >= 0.40 else adj_main
                prop_rel = round(max(0.02, min(main_rel, prop_rel * mult)), 4)
            if vp >= 0.85:
                decision_risk["blocked"] = True
                decision_risk["reason_vi"] = f"Bỏ qua do rủi ro biến động trận đấu rất cao theo Gemini Decision 2 ({vp:.0%})"
        else:
            decision_risk = {"p": 0.0, "conf": 0.0, "blocked": False, "reason_vi": "", "evaluated_at": now_iso}
    return main_rel, prop_rel, decision_risk


class PredictionEngine:
    def __init__(self, jev_client: JevClient | None = None, llm_client: LlmClient | None = None) -> None:
        self.jev = jev_client or JevClient()
        self.llm = llm_client or LlmClient()

    async def check_health(self, force_ai_ping: bool = False) -> dict[str, ProviderHealthResult]:
        return {
            "jev": await self.jev.check_health(force_ping=force_ai_ping),
            "llm": await self.llm.check_health(force_ping=force_ai_ping),
        }

    async def analyze_match_report(
        self, raw_match: Any, raw_ctx: Any = None, *,
        bankroll_k: float = 206.0, kelly_fraction: float = 0.25, max_stake_k: float = 50.0, use_ai: bool = True,
    ) -> MatchPredictionReport:
        match = coerce_match_input(raw_match)
        ctx = coerce_quant_context(raw_ctx, match)
        main_rel = float(ctx.data_reliability or 0.1)
        prop_rel = float(ctx.prop_reliability if ctx.prop_reliability is not None else main_rel)
        warnings = list(ctx.warnings)
        bundle = build_match_stat_bundle(match, ctx)

        interims: list[InterimMarket] = []
        jev_candidates: list[dict[str, Any]] = []
        for mkt in match.markets:
            if len(mkt.selections) < 2:
                continue
            dv = devig_market([s.decimal_odds for s in mkt.selections], method="shin")
            spec, sel_specs, stat_p = evaluate_market_stat_probs(mkt, match, ctx, bundle)
            interims.append(InterimMarket(raw=mkt, spec=spec, sel_specs=sel_specs, devig=dv, stat_probs=stat_p))
            if spec.is_modelable and all(p is not None for p in stat_p):
                max_edge = max(abs(float(sp) - dp) for sp, dp in zip(stat_p, dv.true_probs))  # type: ignore[arg-type]
                priority = (0.20 if spec.market_category == "main" else 0.0) + max_edge
                jev_candidates.append({
                    "priority": priority, "market_id": mkt.market_id, "market_type": spec.market_type,
                    "market_category": spec.market_category,
                    "eff_reliability": round(_reliability_for_market(spec, match, main_rel, prop_rel), 3),
                    "round_label": spec.round_label, "market_name": mkt.market_name,
                    "labels": [s.name for s in mkt.selections],
                    "devig_probs": dv.true_probs, "stat_probs": [float(x) for x in stat_p],  # type: ignore[arg-type]
                })

        jev_candidates.sort(key=lambda x: x["priority"], reverse=True)
        jev_eval = await self.jev.evaluate_match_markets(match, ctx, jev_candidates) if (use_ai and jev_candidates) else JevBatchEvaluation()
        main_rel, prop_rel, decision_risk = _apply_decision_adjustments(jev_eval, main_rel, prop_rel, warnings)
        conf_weight_on = bool(getattr(get_settings(), "decision_confidence_weighting_enabled", False))

        llm_candidates: list[dict[str, Any]] = []
        has_actionable_candidate = False
        for im in interims:
            im.jev_probs = jev_eval.market_probs.get(im.raw.market_id)
            mkt_rel = _reliability_for_market(im.spec, match, main_rel, prop_rel)
            pre_ens = combine_market_probabilities(
                im.devig.true_probs, im.stat_probs, im.jev_probs, None, mkt_rel, im.spec.is_modelable,
                jev_confidence=jev_eval.reliability_confidence,
                apply_jev_confidence_weighting=conf_weight_on,
            )
            im.outcomes = pre_ens
            if im.spec.is_modelable and all(p is not None for p in im.stat_probs):
                for idx, sel in enumerate(im.raw.selections):
                    ev_est = pre_ens[idx].win_prob * sel.decimal_odds - 1.0
                    if ev_est > 0.005 and pre_ens[idx].win_prob >= 0.54 and mkt_rel >= 0.25:
                        has_actionable_candidate = True
                    if ev_est > 0.005 or im.spec.market_type == "match_winner":
                        llm_candidates.append({
                            "selection_id": sel.selection_id, "round": im.spec.round_label, "market": im.raw.market_name,
                            "selection": sel.name, "odds": sel.decimal_odds,
                            "devig_prob": round(im.devig.true_probs[idx], 4),
                            "pre_ensemble_prob": round(pre_ens[idx].win_prob, 4),
                        })

        llm_candidates.sort(key=lambda x: x["pre_ensemble_prob"] * x["odds"], reverse=True)
        if not use_ai:
            llm_attempted, llm_skipped_reason = False, "use_ai_disabled"
        elif main_rel < 0.25:
            llm_attempted, llm_skipped_reason = False, "low_reliability"
        elif not llm_candidates:
            llm_attempted, llm_skipped_reason = False, "no_candidates"
        elif not has_actionable_candidate:
            llm_attempted, llm_skipped_reason = False, "no_actionable_candidate"
        else:
            llm_attempted, llm_skipped_reason = True, ""
        llm_eval = await self.llm.evaluate_match_context(match, ctx, llm_candidates) if llm_attempted else LlmBatchEvaluation()
        if llm_eval.is_anomaly and llm_eval.anomaly_warning_vi and llm_eval.anomaly_warning_vi not in warnings:
            warnings.append(llm_eval.anomaly_warning_vi)

        for im in interims:
            mkt_rel = _reliability_for_market(im.spec, match, main_rel, prop_rel)
            deltas = [llm_eval.market_notes[s.selection_id].log_odds_delta if s.selection_id in llm_eval.market_notes else 0.0 for s in im.raw.selections]
            has_any_llm = any(s.selection_id in llm_eval.market_notes for s in im.raw.selections)
            im.outcomes = combine_market_probabilities(
                im.devig.true_probs, im.stat_probs, im.jev_probs, deltas if has_any_llm else None, mkt_rel, im.spec.is_modelable,
                jev_confidence=jev_eval.reliability_confidence,
                apply_jev_confidence_weighting=conf_weight_on,
            )

        if not match.is_outright:
            apply_series_coherence(interims, bundle.series.exact_scores, match.bo_format)
        return assemble_match_report(
            match, ctx, main_rel, warnings, bundle, interims, llm_eval, bankroll_k, kelly_fraction, max_stake_k,
            prop_rel=prop_rel, llm_attempted=llm_attempted, llm_skipped_reason=llm_skipped_reason,
            llm_available=llm_eval.available if llm_attempted else None,
            decision_available=None if (not use_ai or not jev_candidates or jev_eval.skipped) else jev_eval.available,
            decision_model=jev_eval.model_version,
            decision_reliability_confidence=jev_eval.reliability_confidence,
            decision_market_confidences=jev_eval.market_confidences,
            decision_risk=decision_risk,
        )
