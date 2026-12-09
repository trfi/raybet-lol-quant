# Hybrid Pre-Match League of Legends Prediction & Bet Selection Engine

## Purpose and Architectural Rationale

The module under `backend/engine/` converts raw Raybet bookmaker odds (`backend/providers/raybet/`) and multi-source historical League of Legends team/player telemetry (`backend/providers/lol_stats/`) into calibrated win probabilities, cross-market coherent distributions, expected value metrics, and safety-capped Quarter-Kelly stake sizes in thousands of VND (`K`).

Pure statistical models fail on esports sportsbooks in two opposite scenarios:
1. **Thin-sample and showmatch tournaments** (such as `LOL Caster and Host Championship` or newly formed Tier-3 academy rosters) where zero or sparse historical games exist. Naive statistical priors around 50% would hallucinate massive edges against skewed market favorites.
2. **Vig-distorted multi-way and derivative prop lines** where bookmaker margin (~5.5% to ~8.5% overround on Raybet) hides favorite-longshot bias and prices correlated markets (Match Winner, Exact Map Score, Map Handicap, Total Maps) on slightly inconsistent curves.

To solve both problems, `backend/engine/` combines four layers in log-odds space weighted dynamically by historical data reliability, followed by Bregman Iterative Proportional Fitting (IPF) coherence projection and multi-cap Quarter-Kelly filtering optimized for high win-rate, positive-EV slips.

---

## Module Structure

Every file in `backend/engine/` has a single responsibility and stays under 200 lines:

- `backend/engine/schemas.py`: Domain models (`EngineMatchInput`, `MatchQuantitativeContext`, `SelectionPrediction`, `MarketEvaluation`, `MatchPredictionReport`, `ProviderHealthResult`).
- `backend/engine/adapters.py`: Normalizers (`coerce_match_input`, `coerce_quant_context`, `finalize_reliability`) mapping provider payloads and computing effective sample reliability and showmatch flags.
- `backend/engine/market_classifier.py`: Vietnamese and English Raybet market classifier (`classify_market`, `parse_selection`, `normalize_round`) handling full-series and per-map (`R1..R5`) props.
- `backend/engine/devig.py`: Bookmaker margin removal (`devig_shin`, `devig_power`, `devig_multiplicative`, `devig_market`).
- `backend/engine/series_models.py`: League-tier-adjusted Glicko-2 / Elo map model with Blue/Red side transitions and exact state-space Bo1/Bo2/Bo3/Bo5 series solver (`project_series`).
- `backend/engine/count_models.py`: Empirical Bayes shrinkage and correlated bivariate Gamma-Poisson (Negative Binomial) 2D kill grid (`build_map_kill_distribution`), Race-to-K stopping-time distribution (`race_to_k_joint`), and 10-player order-statistic models (`max_player_stat_over_prob`).
- `backend/engine/stats_models.py`: Unified quantitative model facade (`build_match_stat_bundle`, `evaluate_market_stat_probs`).
- `backend/engine/jev_client.py`: Batched TypeSafe AI System One client (`JevClient.evaluate_match_markets`) targeting `https://api.typesafe.ai/v1/systemone` (`jev-latest`).
- backend/engine/llm_models.py: Live /models catalog fetchers (list_available_llm_models and list_available_fallback_llm_models) enriched with per-1M-token USD pricing metadata, multi-proxy failover, and graceful fallback.
- backend/engine/llm_client.py: OpenAI-compatible reasoning client (LlmClient.evaluate_match_context, disambiguate_team_name, check_health) supporting primary provider (data/llm-api.txt) with automatic failover to Secondary LLM Provider #2 (data/llm-api-2.txt / LLM_FALLBACK_*), HTTP 400/422 compatibility retries (dropping reasoning_effort / response_format), multi-proxy failover, dynamic runtime model selection, and model/provider-scoped caching.
- `backend/engine/usage_tracker.py`: Token and USD cost accounting (`AiUsageEvent`, `estimate_usage_cost`, `register_usage_sink`, `emit_usage_event`) across all non-cached TypeSafe Jev and LLM calls.
- `backend/engine/ensemble.py`: Reliability-weighted log-odds pooling (`combine_market_probabilities`) and Bo3/Bo5 IPF series coherence (`enforce_bo3_series_coherence`, `enforce_bo5_series_coherence`).
- `backend/engine/kelly.py`: Expected value, Quarter-Kelly sizing, bankroll safety caps, and Tier `S`/`A`/`B`/`SKIP` assignment (`evaluate_bet_sizing`, `classify_signal_tier`).
- `backend/engine/report_builder.py` & `backend/engine/pipeline.py`: End-to-end orchestrator (`PredictionEngine.analyze_match_report`, `evaluate_match`).
- `backend/engine/backtest.py`: Chronological walk-forward Brier, log-loss, calibration bin, and simulated ROI evaluator (`run_walk_forward_backtest`).

---

## Layer 1: Bookmaker Margin Removal (`backend/engine/devig.py`)

Multiplicative de-vigging assumes bookmakers shade all outcomes proportionally, underestimating favorite win rates and overestimating longshots on high-vig esports props. `devig_market` defaults to **Shin (1993) insider-trading de-vigging** solved via Brent root-finding (`scipy.optimize.brentq`) for insider parameter `z` in `[0, 0.995)` so extracted probabilities sum to `1.0` to machine precision across both 2-way props and 4-way/6-way Exact Map Score markets. When extreme vig prevents a valid Shin root, `devig_shin` falls back deterministically to the **Power method** (`devig_power`, solving `sum(pi_i^k) = 1`) and then multiplicative normalization.

---

## Layer 2: Quantitative Series & Overdispersed Count Models

### Bo3/Bo5 Series State-Transition Coherence (`backend/engine/series_models.py`)
1. **Glicko-2 Uncertainty Damping & Empirical Bayes Form**: Elo differential (adjusted for cross-tier matchups only) is damped by combined Glicko rating deviation `g(phi)` and blended in log-odds space with Empirical Bayes shrunk recent win rate and H2H map win rate.
2. **Side Selection Dynamics**: Professional League of Legends exhibits a structural Blue-side advantage (~52.5% baseline) and loser-picks-side drafting between maps. `project_series` solves the exact finite state tree `(wins_a, wins_b, last_loser)` rather than noisy Monte Carlo sampling, guaranteeing exact probability identities:
   - `P(2-0) + P(2-1) == P(Match Win A)`
   - `P(2-1) + P(1-2) == P(Over 2.5 Maps)`
   - `P(A -1.5) == P(2-0)` and `P(A +1.5) == 1 - P(0-2)`
   - Equivalent 6-outcome identities (`3-0` through `0-3`) for Bo5 playoffs.

### Correlated Bivariate Negative Binomial & Stopping-Time Props (`backend/engine/count_models.py`)
Kill counts in League of Legends violate independent Poisson assumptions for two reasons: variance substantially exceeds the mean (bloody skirmish metas vs slow macro games), and kill differential `K_A - K_B` is strongly bimodal depending on which team destroys the Nexus.
- `build_map_kill_distribution` shrinks team kill offense and defense toward league priors (`eb_shrink` with prior pseudo-count `12.0`), conditions expected winner/loser kill swing on map win probability `p_map`, and integrates over a shared Gamma game-tempo factor `G` to construct a coherent `61 x 61` joint PMF `P(K_A = a, K_B = b)`. `Total Kills O/U`, `Team Total Kills O/U`, `Kill Handicap`, and UI histogram buckets are all integrated from this single joint PMF.
- **Race to 5 / 10 Kills (`race_to_k_joint`)**: Evaluates the exact Negative Binomial stopping-time distribution when the first team reaches `K` kills. Crucially, Raybet prices `"Tổng số mạng giết lớn nhỏ khi đội đầu tiên giết được 5 mạng"` with line `2.5` (`< k_target`), which measures the trailing team's kill count `min(K_A, K_B)` at the stopping time rather than `K_A + K_B >= 5`. `evaluate_market_stat_probs` branches on `line < k_target` vs `line >= k_target` so `>2.5 / <2.5` is never misclassified as a guaranteed Over.
- **Individual Max Kills/Deaths & Support Kills**: max_player_stat_over_prob evaluates the 10-player order statistic P(max_j X_j > L) = 1 - E_G[prod_j F_j(floor(L) | G)] using each team's Empirical-Bayes shrunk role_kill_shares and role_death_shares ([TOP, JGL, MID, BOT, SUP], falling back to league priors when unavailable), preserving both intra-game bloodiness correlation and team carry concentration.
- **Pure-Noise Rejection**: Markets such as `Giết địch tổng số chẵn lẻ` (`kills_odd_even`) are explicitly marked `is_modelable = False` in `classify_market`, yielding `stat_prob = None`, `tier = "SKIP"`, and `kelly_stake_k = 0.0`.

---

## Layer 3: TypeSafe Jev, Dynamic LLM Selection, Cost Control & AI Usage Accounting

- **TypeSafe Jev (backend/engine/jev_client.py)**: Sends one batched POST https://api.typesafe.ai/v1/systemone request (model = "jev-latest", resolving to jev-1.14.0) per match containing the quantitative match state and up to 20 priority market questions (noul for binary markets, choice for Exact Map Score, and score with list criteria for edge reliability auditing).
  - Bounded LRU & quantized cache keys: Responses live in a bounded OrderedDict LRU cache (maxsize=512, TTL 600s). Cache keys quantize devig_p and stat_p to 0.02 steps (while sending exact unquantized floats upstream) so minor odds jitter does not bust the cache on every 5-minute scan.
  - Healthcheck throttling: check_health(force_ping=False) reuses recent successful match/health calls within 30 minutes (_LAST_SUCCESS_AT) so scheduled scans avoid burning billed healthcheck pings; explicit refresh calls pass force_ping=True.
- **Dynamic Reasoning LLM & Secondary Provider #2 Failover (backend/engine/llm_client.py, backend/engine/llm_models.py)**: LlmClient.model dynamically reads get_settings().llm_model on every call (defaulting to primary credentials model or gpt-6.2-astra) without mutating state during health probes. Responses use a bounded OrderedDict LRU cache (maxsize=512, TTL 600s) with quantized cache keys (0.05 odds, 0.02 probabilities) scoped by primary and fallback provider/model identity.
  - Automatic Provider #2 Failover: When llm_fallback_enabled is true and secondary credentials are configured in data/llm-api-2.txt (or LLM_FALLBACK_BASE_URL / LLM_FALLBACK_API_KEY / LLM_FALLBACK_MODEL), any complete primary failure (non-200 HTTP, timeout, connection error, or invalid JSON) in evaluate_match_context or disambiguate_team_name automatically fails over to Provider #2 using LlmClient.fallback_model. Compatibility retries drop reasoning_effort (and then response_format) on HTTP 400/422 for non-reasoning OpenAI-compatible providers, and usage is recorded under the resolved model ID. check_health probes both providers concurrently and reports combined status (healthy when primary is online, degraded when primary fails while fallback is ready).
  - Selective invocation (backend/engine/pipeline.py): evaluate_match_context is skipped automatically when data_reliability < 0.25 (showmatches/thin samples where log_odds_delta is forced to 0.0) or when no modelable selection has ev_est > 0.005 and pre-ensemble win_prob >= 0.54; deterministic build_default_reasoning_vi explanations always populate.
  - Team disambiguation: disambiguate_team_name(raw_name, tournament, candidates) provides low-token JSON disambiguation backed by a 24-hour bounded LRU cache with automatic Provider #2 failover, wired into LolStatsService via backend/scheduler/adapters.py.
- **Token & USD Cost Tracking (backend/engine/usage_tracker.py)**: Every non-cached HTTP 200 response from Jev and the LLM emits a typed AiUsageEvent to registered persistence sinks (register_usage_sink). estimate_usage_cost uses API-reported dollar cost when present (cost_source = "api"), or computes estimated USD spend (cost_source = "estimated") using TypeSafe Jev pricing ($0.042 / 1M input tokens, $0.00 output) and per-model LLM input/output rates (including 75% cached-prompt discount).
- **Graceful Degradation**: If either external AI service times out or is unconfigured, PredictionEngine continues seamlessly using the quantitative + market prior ensemble and deterministic Vietnamese explanations without leaking credentials.

---

## Layer 4: Reliability-Shrunk Bayesian Ensemble & Quarter-Kelly Sizing

### Thin-Data Showmatch Protection (`backend/engine/ensemble.py`)
Let `r` in `[0.02, 0.98]` denote `data_reliability`. When historical pro sample size is near zero or the tournament matches showmatch/caster-cup patterns (`r < 0.22`), non-market weight shrinks quadratically (`(r^2) / 0.22 <= 0.065`), anchoring `win_prob` >93.5% to `implied_prob_devig`. Against Raybet's ~6% vig, expected value remains strictly negative (`EV < 0`), preventing false signals on unverified teams.

After per-market log-odds pooling, `apply_series_coherence` projects full-series Bo3/Bo5 ensemble probabilities onto a single joint exact-score posterior via Bregman IPF so `Match Winner`, `Exact Map Score`, `Map Handicap`, and `Total Maps O/U` satisfy exact probability additivity even when Raybet prices those markets inconsistently.

combine_market_probabilities also accepts optional weights_override and temperature parameters (defaulting to 1.0 and reliability-derived weights) to support calibrated replay overrides.

### High-Winrate Tiering, Integer Quarter-Kelly & Option 1 Correlation Haircut (backend/engine/kelly.py)
evaluate_bet_sizing optimizes specifically for high-hit-rate, positive-EV slips:
- Rejects any selection with EV <= 0, win_prob < 0.55, ev_pct < 1.5%, edge_pct < 1.0%, data_reliability < 0.25, is_modelable == False, or suspended status (tier = "SKIP", kelly_stake_k = 0.0).
- **Tier S**: win_prob >= 65%, ev_pct >= 5.0%, data_reliability >= 0.60, confidence >= 0.55.
- **Tier A**: win_prob >= 60%, ev_pct >= 2.5%, data_reliability >= 0.42, confidence >= 0.42.
- **Tier B**: win_prob >= 55%, ev_pct >= 1.5%, data_reliability >= 0.28.
- **Integer Stake & Safety Caps**: Applies fractional Quarter-Kelly (kelly_fraction = 0.25) damped by reliability, bounded by min(max_stake_k, market_max_stake_k, bankroll_k * max_bankroll_pct), and floored to an integer VND(K) value matching Raybet wire rules (clamping 0 < stake < ceil(min_stake_k) up to ceil(min_stake_k) only for Tier S/A when <= hard_cap_k, else SKIP).
- **Option 1 Correlation Helpers**: classify_correlation_group clusters same-direction match/map side bets (match_winner, map_winner, map_handicap, exact_map_score, kill_handicap) into side:A / side:B while assigning every prop family (total kills, pre-10m, race, max player kills/deaths, support kills, duration, surviving champions, first blood) its own independent group per round. apply_correlation_haircut scales 2nd+ same-group stakes by factor ** prior_count (floored to integer and clamped >= ceil(min_stake_k), never blocking bets). apply_portfolio_kelly_scaling proportionally scales concurrent slips when total exposure exceeds max_concurrent_exposure_pct.

---

## Layer 5: Walk-Forward & Real-Odds Replay Backtesting (backend/engine/backtest.py)

- **Walk-Forward Simulation (run_walk_forward_backtest)**: Sorts historical GameRecord entries from LolStatsService.get_historical_games_for_backtest chronologically by date_utc. Each game is scored strictly out-of-sample using rolling team Elo, side win rates, and kill distributions accumulated prior to kick-off before updating state, producing Brier score, log-loss, max drawdown percentage, tier_breakdown, and calibration_bins.
- **Real-Odds Replay Backtest (run_real_odds_replay_backtest)**: Evaluates actual settled Raybet/Dry-Run ledger bets combined with closing-line snapshots, returning real Brier score, log-loss, hit-rate, ROI, max drawdown, avg_clv_pct, tier_breakdown, calibration_bins, and scipy-optimized suggested_calibration (temperature scaling plus Nelder-Mead regularized simplex weights w_mkt, w_stat, w_jev, w_llm when >= 15 decided bets exist).
