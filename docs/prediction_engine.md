# Hybrid Pre-Match League of Legends Prediction & Bet Selection Engine

## Purpose and Architectural Rationale

The backend/engine/ subsystem converts raw Raybet bookmaker odds (backend/providers/raybet/) and historical League of Legends telemetry (backend/providers/lol_stats/) into calibrated win probabilities, cross-market coherent distributions, expected value metrics, and safety-capped Quarter-Kelly stake sizes in thousands of VND (K).

Pure statistical models fail on esports sportsbooks in two opposite scenarios:
1. Thin-sample, early-patch, and showmatch markets (such as Day-1 international events on a locked tournament patch, or caster cups) where domestic historical volume masks missing current-meta evidence.
2. High-vig derivative prop lines (7.5%-12% overround on Raybet) and correlated game-script markets where flat edge thresholds or naive independence assumptions over-bet negative real EV or correlated outcomes.

To solve both problems, backend/engine/ combines reliability-split log-odds pooling, duration-coupled objective and Beta-Binomial champion models, Bregman Iterative Proportional Fitting (IPF) series coherence, and vig-aware Quarter-Kelly sizing.

---

## Module Structure

Every module in backend/engine/ has a single responsibility and stays strictly under 200 lines:

- backend/engine/schemas.py & backend/engine/schemas_report.py: Input/context domain models (EngineMatchInput with is_outright, TeamQuantitativeStats, MatchQuantitativeContext with tournament_patch, tournament_stage, is_fearless_draft, prop_reliability, meta_maturity, league objective priors, and champion_meta) and output report/health schemas (SelectionPrediction, MarketEvaluation, MatchPredictionReport, ProviderHealthResult).
- backend/engine/adapters.py: Normalizers (coerce_match_input, coerce_quant_context, finalize_reliability) mapping provider payloads, detecting is_outright when bo_format is 0 or OUTRIGHT, and preserving patch, objective, champion-pool, region, and fatigue fields.
- backend/engine/meta_reliability.py: Hierarchical Empirical Bayes tournament priors, meta_maturity calculation, split main_reliability vs prop_reliability, new-patch glicko_rd inflation, and Vietnamese situational warnings.
- backend/engine/market_classifier.py: Vietnamese and English Raybet market classifier (classify_market, parse_selection, normalize_round) covering full-series, Chung cuộc / outright, per-map (R1..R5), objective, and champion markets.
- backend/engine/devig.py: Bookmaker margin removal (devig_shin, devig_power, devig_multiplicative, devig_market).
- backend/engine/series_models.py: Cross-region Elo + schedule fatigue + Glicko-2 map model with Blue/Red side transitions, Fearless Draft R3-R5 pool-depth drift, and exact state-space Bo1/Bo2/Bo3/Bo5 series solver (project_series).
- backend/engine/count_models.py: Empirical Bayes shrinkage and correlated bivariate Negative Binomial 2D kill grid (build_map_kill_distribution), Race-to-K stopping-time distribution (race_to_k_joint), 10-player order-statistic models (max_player_stat_over_prob), and Fearless Draft R4-R5 pace/variance scaling.
- backend/engine/objective_models.py & backend/engine/champion_models.py: Early-agency expected duration, duration-coupled Dragon/Soul/Baron/Tower/Inhibitor models, Beta-Binomial Champion Pick/Ban and Unique Champions O/U models, and safe Outright Tournament Winner handling.
- backend/engine/stats_models.py: Unified quantitative model facade (build_match_stat_bundle, evaluate_market_stat_probs) routing series, kill, objective, and champion markets.
- backend/engine/jev_client.py & backend/engine/jev_state.py: Batched TypeSafe AI System One client (JevClient.evaluate_match_markets) targeting https://api.typesafe.ai/v1/systemone (jev-latest), plus state builders (tournament patch, stage, Fearless Draft, prop reliability, pool depth, fatigue, top meta champions), quantized cache keys, and usage accounting.
- backend/engine/llm_models.py: Live /models catalog fetchers with USD pricing metadata and multi-proxy failover.
- backend/engine/llm_client.py, backend/engine/llm_prompts.py & backend/engine/llm_transport.py: OpenAI-compatible reasoning client (LlmClient.evaluate_match_context, disambiguate_team_name, check_health) with Secondary Provider #2 failover, prompt/payload builders, bounded LRU caches, and proxy-aware compatibility transport.
- backend/engine/usage_tracker.py: Token and USD cost accounting (AiUsageEvent, estimate_usage_cost, register_usage_sink, emit_usage_event).
- backend/engine/ensemble.py: Reliability-weighted log-odds pooling (combine_market_probabilities) and Bo3/Bo5 IPF series coherence (enforce_bo3_series_coherence, enforce_bo5_series_coherence).
- backend/engine/kelly.py: Expected value, Dynamic Vig Hurdle, Bo1 Heavy-Chalk guard, Game-Script correlation grouping, Quarter-Kelly sizing, and Tier S/A/B/SKIP assignment.
- backend/engine/report_builder.py & backend/engine/pipeline.py: End-to-end orchestrator routing main_reliability vs prop_reliability per market category.
- backend/engine/backtest.py & backend/engine/backtest_replay.py: Chronological walk-forward evaluator (run_walk_forward_backtest) and real-odds settled bet replay / scipy calibration weight optimizer (run_real_odds_replay_backtest, summarize_backtest).
- backend/engine/__init__.py: Package exports for PredictionEngine and primary schemas.

---

## Layer 1: Bookmaker Margin Removal (backend/engine/devig.py)

Multiplicative de-vigging underestimates favorites and overestimates longshots on high-vig esports lines. devig_market defaults to Shin (1993) insider-trading de-vigging solved via Brent root-finding (scipy.optimize.brentq) across 2-way props and 4-way/6-way Exact Map Score markets, falling back deterministically to Power (devig_power) and multiplicative normalization when extreme vig prevents a valid Shin root.

---

## Layer 2: Meta Reliability, Series, Count, Objective & Champion Models

### Hierarchical Empirical Bayes Priors & Split Reliability (backend/engine/meta_reliability.py)
1. Why split main_reliability vs prop_reliability: Top organizations (such as T1 or BLG) enter Day 1 of an international event with > 50 domestic games, pushing overall data_reliability above 0.90 despite zero tournament-patch games. While domestic form still informs match winners (main_reliability), prop lines (total kills, objectives, champions) depend heavily on the locked tournament patch and local meta. meta_reliability.py computes meta_maturity in [0.42, 1.0] from effective tournament games and minimum team patch games, deriving prop_reliability = main_reliability * meta_maturity so early-tournament props shrink tightly toward de-vigged odds until the tournament meta matures. For tournament-scoped OUTRIGHT containers (is_outright=True, where 2-team sample counts are 0), reliability derives from effective tournament games instead of clamping on empty 2-team counts.
2. Dynamic Priors: Hierarchical Empirical Bayes blends tournament observations (N_eff) -> patch prior -> global baselines for league_avg_total_kills, league_blue_win_rate, league_pre_10m_kills, league_avg_duration_min, league_avg_dragons, league_avg_barons, and league_avg_towers, and slightly inflates glicko_rd when a team has 0 games on a known new tournament patch.
3. Situational Warnings: Emits concise Vietnamese alerts for early-patch meta uncertainty, schedule fatigue (rest_hours < 36 with maps_played_last_72h >= 4), Bo1 variance, and pre-draft prop sensitivity (meta_maturity < 0.60).

### Cross-Region Elo, Fatigue & Fearless Draft Series Coherence (backend/engine/series_models.py)
1. Cross-Region Elo & Fatigue: Uses hierarchical region_elo_offset (falling back to _TIER_ELO_OFFSET only when region data is absent) so dominant domestic records in weaker regions do not overrate teams against LCK/LPL baselines, plus a modest log-odds fatigue penalty when one side enters on < 36h rest after heavy series volume.
2. Fearless Draft R3-R5 Depth Advantage: Because Fearless Draft locks out previously played champions across maps in a series, shallow pools are exposed from Map 3 onward. In project_series, when is_fearless_draft is True and map index m_idx >= 3, map win log-odds shift by +0.12 * (m_idx - 2) * (depth_a - depth_b).
3. Exact Side-Transition Identities: Solves the finite state tree (wins_a, wins_b, last_loser) with Blue-side advantage so Match Winner, Exact Map Score, Map Handicap, and Total Maps O/U obey exact probability additivity.

### Correlated Count & Fearless R4-R5 Pace Models (backend/engine/count_models.py, stats_models.py)
- Bivariate Negative Binomial Grid: build_map_kill_distribution shrinks team kill offense/defense toward hierarchical league priors, conditions winner/loser kill swing on p_map, and integrates over a shared Gamma tempo factor G to produce a coherent 61 x 61 joint PMF for Total Kills O/U, Team Total Kills O/U, Kill Handicap, and histogram buckets.
- Fearless Draft R4-R5 Volatility: For maps R4 and R5 under is_fearless_draft=True, depleted comfort pools force riskier skirmish drafts; expected total kills scale up (+4% in R4, +7% in R5) and Negative Binomial dispersion r decreases slightly to widen tail variance.
- Stopping-Time & Order Statistics: race_to_k_joint evaluates Race to 5/10 Kills (branching on line < k_target for trailing team kills vs line >= k_target); max_player_stat_over_prob evaluates 10-player order statistics; support_total_kills_over_prob scales by team support_kill_aggression.
- Pure-Noise Rejection: kills_odd_even remains is_modelable = False, yielding stat_prob = None and tier = "SKIP".

### Early-Agency Duration, Duration-Coupled Objectives & Champion Props (backend/engine/objective_models.py, champion_models.py)
- Early-Agency Expected Duration: Instead of averaging both teams' durations 50/50, the team with higher early_agency_score steers expected duration (0.50 + 0.25 * agency_diff), shrunk toward league_avg_duration_min.
- Duration-Coupled Objectives:
  - Total Dragons O/U & Dragon Soul: Dragon spawns are physically capped by ~5-minute respawn clocks; rapid 23-minute stomps rarely reach Soul or 5+ dragons. Models integrate over expected map duration and series closeness (1 - |2*p_map_a - 1|).
  - First Dragon & First Baron: first_dragon blends shrunk first_dragon_rate, early_agency_score, and p_map_a; first_baron couples strongly to p_map_a and late-game win probability.
  - Total Barons O/U, Total Towers O/U, Tower Handicap & Total Inhibitors O/U: Modeled via Negative Binomial / bivariate rates conditioned on (p_map_a, expected_duration_min) for duration > 21m windows.
- Champion Pick/Ban & Outright Handling: Evaluates champion_pick_ou, champion_ban_ou, unique_champions_ou, most_picked_champion, and most_banned_champion via Beta-Binomial posteriors from ChampionMeta plus active rosters' top_champions boost (returning None -> SKIP when champion data is absent). Outright futures (is_outright / outright_winner) return None unless explicit ratings exist so no fake outright edge is generated.

---

## Layer 3: TypeSafe Jev, Reasoning LLM & Cost Accounting

- TypeSafe Jev (backend/engine/jev_client.py, jev_state.py): Sends one batched POST to https://api.typesafe.ai/v1/systemone (jev-latest) per match with up to 20 market questions and enriched state (tournament_patch, tournament_stage, is_fearless_draft, prop_reliability, per-market category/eff_reliability, champion_pool_depth, rest_hours, top meta champions), cached in a 512-entry 600s quantized LRU cache. Market prompts explicitly instruct Jev to anchor conservatively between devig_p and stat_p without double-counting team stats already priced into stat_p, and calibrate_jev_market_probs applies a smooth tanh log-odds envelope damper (scaled by eff_reliability, max +/-0.12 log-odds outside [min(devig_p, stat_p), max(devig_p, stat_p)]) so raw Jev responses act as a calibrated auditor rather than extrapolating past both priors.
- Reasoning LLM & Failover (backend/engine/llm_client.py, llm_models.py, llm_prompts.py, llm_transport.py): Reads get_settings().llm_model dynamically, includes full patch/stage/pool/fatigue/champion context in payload_summary, skips low-reliability or sub-threshold markets (data_reliability < 0.25 or no selection with ev_est > 0.005 and win_prob >= 0.54), and fails over automatically to Secondary Provider #2 on primary failure. MatchPredictionReport records llm_attempted, llm_skipped_reason, and llm_available so scheduler adapters keep providers.llm healthy on intentional skips and flag degraded only when an attempted call fails/falls back.
- Usage Tracking (backend/engine/usage_tracker.py): Emits typed AiUsageEvent records with API-reported or estimated USD costs for every non-cached HTTP 200 AI response.

---

## Layer 4: Reliability-Routed Ensemble, Vig Hurdle, Bo1 Guard & Quarter-Kelly

### Category-Routed Pooling & Series IPF (pipeline.py, report_builder.py, ensemble.py)
pipeline.py and report_builder.py pass main_reliability for non-outright main markets and prop_reliability for prop and outright markets into combine_market_probabilities, evaluate_bet_sizing, and SelectionPrediction.data_reliability. When reliability < 0.22 (showmatches/thin samples), non-market weight shrinks quadratically ((r^2)/0.22 <= 0.065), anchoring > 93.5% to implied_prob_devig. apply_series_coherence projects full-series Bo3/Bo5 markets onto a single exact-score posterior via Bregman IPF.

### Vig Hurdle, Bo1 Chalk Guard & Game-Script Correlation (backend/engine/kelly.py)
- Baseline Thresholds & Tiering: Rejects selections with EV <= 0, win_prob < 0.55, data_reliability < 0.25, is_modelable == False, or suspended status. Assigns Tier S (win_prob >= 65%, ev_pct >= 5.0%, rel >= 0.60, conf >= 0.55), Tier A (win_prob >= 60%, ev_pct >= 2.5%, rel >= 0.42, conf >= 0.42), or Tier B (win_prob >= 55%, ev_pct >= 1.5%, rel >= 0.28), floored to integer VND(K) Quarter-Kelly stakes.
- Dynamic Vig Hurdle (overround_pct > 7.5%): Because high-vig props (7.5%-12% overround) carry wider de-vig estimation error, thresholds scale dynamically when overround_pct > 7.5: min_edge_pct = 1.0 + 0.35 * (overround_pct - 7.5) and min_ev_pct = 1.5 + 0.40 * (overround_pct - 7.5).
- Bo1 Heavy-Chalk Guard (odds < 1.38): Single-map Bo1 upsets from Level-1 flips or volatile drafts make low-odds favorites poor risk-adjusted plays. When bo_format == 1, market_type in {"match_winner", "map_winner"}, and decimal_odds < 1.38, Kelly stake receives a 0.55x haircut and tier is capped at A (never Tier S).
- Game-Script Correlation Groups: classify_correlation_group clusters match/map/kill/tower side bets into side:A / side:B and clusters duration-coupled game-script props (game_duration_ou, total_dragons_ou, dragon_soul, total_barons_ou) into tempo_long:<round> for Over/Yes outcomes and tempo_short:<round> for Under/No outcomes so correlated game-script slips receive correlation haircuts via apply_correlation_haircut.

---

## Layer 5: Walk-Forward & Real-Odds Replay Backtesting (backend/engine/backtest.py, backtest_replay.py)

run_walk_forward_backtest scores chronological GameRecord history strictly out-of-sample, while run_real_odds_replay_backtest evaluates settled ledger bets with closing-line CLV and scipy-optimized temperature and simplex ensemble weights.
