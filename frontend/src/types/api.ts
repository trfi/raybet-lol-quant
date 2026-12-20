export type ProviderStatus = 'healthy' | 'degraded' | 'offline' | 'unconfigured';
export type ProviderName = 'raybet' | 'lol_stats' | 'jev' | 'llm';
export type LlmProviderSlot = 'primary' | 'fallback';
export type BetMode = 'dry_run' | 'live';
export type SignalTier = 'S' | 'A' | 'B' | 'SKIP';
export type MarketCategory = 'main' | 'prop';
export type ReliabilityLabel = 'high' | 'medium' | 'low';

export interface ProviderHealth {
  status: ProviderStatus;
  latency_ms: number | null;
  message: string;
  last_check_at: string | null;
}

export interface AccountInfo {
  username: string;
  balance_k: number;
  currency: string;
  session_valid: boolean;
  token_expires_in_sec: number | null;
  last_synced_at: string | null;
}

export interface SchedulerStatus {
  enabled: boolean;
  running: boolean;
  interval_minutes: number;
  last_run_at: string | null;
  next_run_at: string | null;
  resume_at: string | null;
  auto_resume_before_match_enabled?: boolean;
  auto_resume_before_match_hours?: number;
  auto_pause_no_match_enabled?: boolean;
  auto_pause_no_match_hours?: number;
  next_upcoming_match_label?: string | null;
  next_upcoming_match_at?: string | null;
  current_stage: string;
  progress_pct: number;
  last_run_summary: string;
}

export interface SafetyConfig {
  dry_run_default: boolean;
  allow_live_execution: boolean;
  max_single_stake_k: number;
  max_odds_drift_pct: number;
}

export interface DashboardKpis {
  upcoming_matches: number;
  total_markets_analyzed: number;
  active_signals: number;
  tier_s_signals: number;
  avg_top_win_prob: number;
  avg_top_ev_pct: number;
}

export interface SystemStatusResponse {
  server_time: string;
  account: AccountInfo;
  providers: {
    raybet: ProviderHealth;
    lol_stats: ProviderHealth;
    jev: ProviderHealth;
    llm: ProviderHealth;
  };
  scheduler: SchedulerStatus;
  safety: SafetyConfig;
  kpis: DashboardKpis;
}

export interface PipelineEvent {
  run_id: string;
  stage: string;
  progress_pct: number;
  message: string;
  matches_found: number;
  signals_generated: number;
  timestamp: string;
}

export interface ProxyLastTest {
  ok: boolean;
  latency_ms: number | null;
  exit_ip: string | null;
  error: string;
  tested_at: string | null;
}

export interface ProxyPoolEntry {
  index: number;
  proxy: string;
  is_active: boolean;
  healthy: boolean;
  failure_count: number;
  cooldown_remaining_sec: number;
  last_error: string;
  last_error_at?: string | null;
  last_test?: ProxyLastTest | null;
}

export interface ProxyPoolResetResponse {
  status?: string;
  ok?: boolean;
  proxy_pool_status: ProxyPoolEntry[];
  message?: string;
}

export interface ProxyTestResponse {
  ok: boolean;
  index: number;
  proxy: string;
  latency_ms: number;
  exit_ip: string | null;
  message: string;
  proxy_pool_status: ProxyPoolEntry[];
}

export interface ProxySelectResponse {
  status: string;
  active_index: number;
  active_proxy: string;
  message: string;
  proxy_pool_status: ProxyPoolEntry[];
}

export interface LlmProviderTestResponse {
  ok: boolean;
  provider_slot: LlmProviderSlot;
  configured: boolean;
  model: string;
  resolved_model: string;
  latency_ms: number;
  status_code: number | null;
  message: string;
}

export interface SingleProviderCheckResponse {
  provider: ProviderName;
  health: ProviderHealth;
  account: AccountInfo | null;
  providers: SystemStatusResponse['providers'];
}

export interface AppConfig {
  proxy_url: string;
  proxy_urls: string[];
  proxy_enabled: boolean;
  proxy_pool_status?: ProxyPoolEntry[];
  scan_interval_minutes: number;
  scheduler_enabled: boolean;
  scheduler_resume_at: string | null;
  scheduler_auto_resume_before_match_enabled: boolean;
  scheduler_auto_resume_before_match_hours: number;
  scheduler_auto_pause_no_match_enabled: boolean;
  scheduler_auto_pause_no_match_hours: number;
  bankroll_k: number;
  kelly_fraction: number;
  max_single_stake_k: number;
  min_win_prob: number;
  min_ev_pct: number;
  max_odds_drift_pct: number;
  allow_live_execution: boolean;
  llm_model: string;
  llm_fallback_enabled: boolean;
  llm_fallback_model: string;
  llm_fallback_configured?: boolean;
  llm_fallback_base_url?: string;
  auto_bet_enabled: boolean;
  auto_bet_mode: BetMode;
  daily_max_stake_k: number;
  daily_stop_loss_k: number;
  auto_bet_allowed_tiers: ('S' | 'A' | 'B')[];
  auto_bet_skip_low_reliability: boolean;
  auto_bet_min_reliability: number;
  auto_bet_min_win_prob: number;
  auto_bet_min_ev_pct: number;
  telegram_enabled: boolean;
  telegram_bot_token: string;
  telegram_chat_id: string;
  telegram_notify_on_bet: boolean;
  telegram_notify_on_expiry: boolean;
  telegram_notify_on_risk: boolean;
  telegram_notify_new_matches: boolean;
  new_match_scan_interval_minutes: number;
  telegram_daily_digest_enabled: boolean;
  telegram_commands_enabled: boolean;
  correlation_haircut_enabled: boolean;
  correlation_haircut_factor: number;
  auto_bet_min_mins_before_start: number;
  auto_bet_max_hours_before_start: number;
  auto_sync_bankroll: boolean;
  bankroll_min_floor_k: number;
  bankroll_max_cap_k: number;
  steam_move_threshold_pct: number;
  steam_move_window_min: number;
  steam_block_adverse_autobet: boolean;
  socketcluster_enabled: boolean;
  snapshot_retention_days: number;
}

export type RuntimeConfig = AppConfig;
export type ConfigPatch = Partial<
  Omit<AppConfig, 'proxy_pool_status' | 'llm_fallback_configured' | 'llm_fallback_base_url'>
>;

export interface DbBackupResponse {
  ok?: boolean;
  backup_path?: string;
  filename?: string;
  size_bytes?: number;
  pruned_count?: number;
  message?: string;
}

export interface ConfigExportBundle {
  schema_version: number;
  exported_at: string;
  source: string;
  secrets_masked: boolean;
  settings: Record<string, unknown>;
}

export interface ConfigImportResponse {
  ok: boolean;
  safe_mode: boolean;
  applied_keys: string[];
  ignored_keys: string[];
  safe_overrides_applied: string[];
  skipped_masked_secrets: string[];
  config: AppConfig;
  message: string;
}

export interface DbRestoreResponse {
  ok: boolean;
  safe_mode: boolean;
  pre_restore_backup: string | null;
  restored_size_bytes: number;
  safe_overrides_applied: string[];
  tables_restored: Record<string, number>;
  config: AppConfig;
  message: string;
}

export interface AuthStatusResponse {
  auth_required: boolean;
  authenticated: boolean;
}

export interface AuthLoginResponse {
  token: string;
  expires_in_sec: number;
}

export interface AutoBetDecision {
  timestamp: string;
  match_id?: string;
  market_id?: string;
  selection_id?: string;
  match_name: string;
  selection_label: string;
  tier: string;
  odds: number;
  stake_k: number;
  win_prob?: number | null;
  ev_pct?: number | null;
  mode: BetMode;
  outcome: 'placed' | 'skipped' | 'blocked';
  reason_code?: string;
  reason_vi: string;
  correlation_group?: string;
}

export type AutoBetDecisionFilter = 'all' | AutoBetDecision['outcome'];

export interface AutoBetDecisionCounts {
  all: number;
  placed: number;
  skipped: number;
  blocked: number;
}

export interface AutoBetDecisionsResponse {
  page: number;
  page_size: number;
  total: number;
  total_pages: number;
  outcome: AutoBetDecisionFilter;
  counts: AutoBetDecisionCounts;
  items: AutoBetDecision[];
}

export type SkippedAnalysisDays = '7' | '30' | 'all';
export type SkippedAnalysisMode = 'all' | 'dry_run' | 'live';
export type SkippedAnalysisStakeMode = 'kelly' | 'flat';
export type SkippedAnalysisActualResult = 'won' | 'lost' | 'void' | 'pending';
export type SkippedAnalysisResultFilter = 'all' | 'settled' | SkippedAnalysisActualResult;

export interface SkippedAnalysisSummary {
  total_decisions: number;
  settled_count: number;
  decided_count: number;
  pending_count: number;
  won_count: number;
  lost_count: number;
  void_count: number;
  hit_rate: number | null;
  total_staked_k: number;
  net_profit_k: number;
  roi_pct: number | null;
  avg_odds: number;
  unresolved_matches_count: number;
}

export interface SkippedAnalysisThresholds {
  min_win_prob: number;
  min_ev_pct: number;
  min_reliability: number;
  allowed_tiers: ('S' | 'A' | 'B')[];
  time_window_min_mins: number;
  time_window_max_hours: number;
}

export interface SkippedReasonBreakdown {
  reason_code: string;
  label: string;
  total: number;
  settled: number;
  decided: number;
  pending: number;
  won: number;
  lost: number;
  void: number;
  hit_rate: number | null;
  staked_k: number;
  profit_k: number;
  roi_pct: number | null;
}

export interface SkippedThresholdBucket {
  key: string;
  label: string;
  below_threshold: boolean;
  crosses_threshold: boolean;
  total: number;
  settled: number;
  decided: number;
  pending: number;
  won: number;
  lost: number;
  void: number;
  hit_rate: number | null;
  staked_k: number;
  profit_k: number;
  roi_pct: number | null;
}

export interface SkippedAnalysisItem {
  timestamp: string;
  match_id: string;
  selection_id: string;
  match_name: string;
  match_status: string;
  selection_label: string;
  tier: string;
  odds: number;
  kelly_stake_k: number;
  effective_stake_k: number;
  win_prob: number | null;
  ev_pct: number | null;
  mode: BetMode;
  outcome: 'skipped' | 'blocked';
  reason_code: string;
  reason_label: string;
  reason_vi: string;
  actual_result: SkippedAnalysisActualResult;
  hypothetical_profit_k: number | null;
}

export interface SkippedAnalysisResultCounts {
  all: number;
  settled: number;
  won: number;
  lost: number;
  void: number;
  pending: number;
}

export interface SkippedAnalysisResponse {
  filters: {
    days: SkippedAnalysisDays;
    mode: SkippedAnalysisMode;
    stake_mode: SkippedAnalysisStakeMode;
    flat_stake_k: number;
    reason: string;
    result: SkippedAnalysisResultFilter;
  };
  thresholds: SkippedAnalysisThresholds;
  summary: SkippedAnalysisSummary;
  by_reason: SkippedReasonBreakdown[];
  win_prob_buckets: SkippedThresholdBucket[];
  ev_buckets: SkippedThresholdBucket[];
  result_counts: SkippedAnalysisResultCounts;
  page: number;
  page_size: number;
  total: number;
  total_pages: number;
  items: SkippedAnalysisItem[];
}

export interface SkippedSyncResultsResponse {
  ok: boolean;
  checked: number;
  updated: number;
  finished: number;
  message: string;
}

export interface AutoBetStatusResponse {
  enabled: boolean;
  mode: BetMode;
  active_locks: {
    anti_duplicate: string;
    daily_max_stake_k: number;
    today_staked_k: number;
    daily_cap_remaining_k: number;
    daily_cap_reached: boolean;
    daily_stop_loss_k: number;
    today_realized_pnl_k: number;
    stop_loss_tripped: boolean;
    allowed_tiers: ('S' | 'A' | 'B')[];
    skip_low_reliability: boolean;
    min_reliability: number;
    correlation_haircut_enabled?: boolean;
    correlation_haircut_factor?: number;
    time_window_min_mins?: number;
    time_window_max_hours?: number;
  };
  paused_reason: string | null;
  today_date_vn: string;
  today_auto_bets_count: number;
  decisions_total?: number;
  recent_decisions: AutoBetDecision[];
}

export interface TelegramTestResponse {
  ok: boolean;
  message: string;
}

export interface NewMatchWatcherStatus {
  enabled: boolean;
  telegram_enabled: boolean;
  watcher_enabled: boolean;
  running: boolean;
  interval_minutes: number;
  last_checked_at: string | null;
  next_run_at: string | null;
  known_matches_count: number;
  last_new_count: number;
  last_filtered_count: number;
  last_status: string;
  last_message: string;
  last_error: string;
}

export interface NewMatchWatcherMatchItem {
  match_id: string;
  tournament_name: string;
  bo_format: string;
  team_home: string;
  team_away: string;
  start_time: string | null;
  home_odds: number | null;
  away_odds: number | null;
}

export interface NewMatchWatcherCheckResponse {
  ok: boolean;
  status: string;
  baseline_initialized: boolean;
  notified: boolean;
  new_matches_count: number;
  filtered_showmatch_count: number;
  new_matches: NewMatchWatcherMatchItem[];
  message: string;
  watcher: NewMatchWatcherStatus;
}

export interface RaybetCredentialsRequest {
  local_storage_json?: string;
  user_token?: string;
  jwt?: string;
  device_id?: string;
}

export interface RaybetCredentialsResponse {
  ok: boolean;
  username: string;
  balance_k: number;
  session_valid: boolean;
  message: string;
}

export interface LlmModelOption {
  id: string;
  label: string;
  input_price_per_1m_usd: number;
  output_price_per_1m_usd: number;
  is_default: boolean;
}

export interface LlmModelsResponse {
  current_model: string;
  available_models: LlmModelOption[];
  fallback_enabled?: boolean;
  fallback_configured?: boolean;
  fallback_base_url?: string;
  fallback_current_model?: string;
  fallback_available_models?: LlmModelOption[];
}

export interface ProviderUsageSummary {
  calls: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  question_count?: number;
  cost_usd: number;
}

export interface ModelUsageSummary {
  provider: 'llm' | 'jev' | string;
  model: string;
  calls: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  question_count: number;
  cost_usd: number;
}

export interface AiUsageLogItem {
  id: number;
  created_at: string;
  provider: 'llm' | 'jev' | string;
  model: string;
  call_type: string;
  match_id: string | null;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  question_count: number;
  cost_usd: number;
  cost_source: 'api' | 'estimated' | string;
  latency_ms: number | null;
}

export interface AiUsageResponse {
  total_cost_usd: number;
  total_tokens: number;
  total_calls: number;
  last_24h_cost_usd: number;
  by_provider: {
    llm: ProviderUsageSummary;
    jev: ProviderUsageSummary;
  };
  by_model: ModelUsageSummary[];
  recent_logs: AiUsageLogItem[];
}

export type SignalSortBy = 'score' | 'win_prob' | 'ev_pct' | 'start_time';
export type BacktestMode = 'walk_forward' | 'replay';

export interface SignalsFilterState {
  minWinProb: number;
  minEvPct: number;
  category: 'all' | 'main' | 'prop';
  tiers: string[];
  sortBy: SignalSortBy;
  search: string;
  tournament: string;
  hideLowData: boolean;
}

export interface SignalItem {
  signal_id: string;
  match_id: string;
  tournament: string;
  bo_format: string;
  team_a: string;
  team_b: string;
  start_time: string;
  round_label: string;
  market_id: string;
  selection_id: string;
  market_type: string;
  market_category: MarketCategory;
  market_name_vi: string;
  selection_name_vi: string;
  line: number | null;
  decimal_odds: number;
  odds_updated_at: string;
  win_prob: number;
  implied_prob_raw: number;
  implied_prob_devig: number;
  overround_pct: number;
  edge_pct: number;
  ev_pct: number;
  tier: SignalTier;
  kelly_stake_k: number;
  min_stake_k: number;
  max_stake_k: number;
  stat_prob: number | null;
  jev_prob: number | null;
  llm_prob: number | null;
  data_reliability: number;
  data_reliability_label: ReliabilityLabel;
  reasoning_vi: string;
  warnings: string[];
  already_placed?: boolean;
  placed_modes?: string[];
}

export interface SignalsResponse {
  generated_at: string;
  total: number;
  items: SignalItem[];
}

export interface MatchTeamSummary {
  name: string;
  logo_url: string | null;
  resolved_name: string | null;
  elo: number | null;
  recent_win_rate: number | null;
  match_odds: number | null;
}

export type SelectionOutcome = 'won' | 'lost' | 'void';

export interface MatchPredictionTierStats {
  total: number;
  won: number;
  lost: number;
  void: number;
}

export interface MatchPredictionSummary {
  total_signals: number;
  decided: number;
  won: number;
  lost: number;
  void: number;
  hit_rate: number | null;
  by_tier?: Record<string, MatchPredictionTierStats>;
}

export interface MatchSummary {
  match_id: string;
  tournament: string;
  bo_format: string;
  status: string;
  start_time: string;
  team_a: MatchTeamSummary;
  team_b: MatchTeamSummary;
  market_count: number;
  signal_count: number;
  best_tier: SignalTier | null;
  best_win_prob: number | null;
  data_reliability: number;
  is_low_data_warning: boolean;
  tournament_patch?: string;
  tournament_stage?: string;
  home_score?: number | null;
  away_score?: number | null;
  round_scores?: Record<string, [number, number]>;
  result_synced_at?: string | null;
  bet_count?: number;
  bet_profit_k?: number | null;
  live_bet_count?: number;
  dry_run_bet_count?: number;
  live_bet_profit_k?: number | null;
  dry_run_bet_profit_k?: number | null;
  prediction_summary?: MatchPredictionSummary | null;
}

export interface MatchesResponse {
  updated_at: string;
  total?: number;
  has_more?: boolean;
  items: MatchSummary[];
}

export interface MarketSelectionDetail {
  selection_id: string;
  name_vi: string;
  line: number | null;
  decimal_odds: number;
  implied_prob_devig: number;
  win_prob: number | null;
  ev_pct: number | null;
  edge_pct: number | null;
  tier: SignalTier;
  kelly_stake_k: number;
  signal_id: string | null;
  stat_prob: number | null;
  jev_prob: number | null;
  llm_prob: number | null;
  reasoning_vi: string | null;
  warnings: string[];
  outcome?: SelectionOutcome | null;
}

export interface MarketDetail {
  market_id: string;
  market_type: string;
  market_category: MarketCategory;
  market_name_vi: string;
  is_suspended: boolean;
  overround_pct: number;
  selections: MarketSelectionDetail[];
}

export interface MatchRoundMarkets {
  round_key: string;
  round_label: string;
  markets: MarketDetail[];
}

export interface OddsMovementPoint {
  timestamp: string;
  team_a_odds: number;
  team_b_odds: number;
  total_kills_line: number | null;
  total_kills_under_odds: number | null;
}

export interface TeamMetrics {
  win_rate_last_10: number;
  blue_side_wr: number;
  red_side_wr: number;
  avg_kills_for: number;
  avg_kills_against: number;
  avg_total_kills: number;
  pre_10m_kills: number;
  first_to_5_kills_rate: number;
  first_to_10_kills_rate: number;
  avg_game_duration_min: number;
  support_avg_kills: number;
  max_player_kills_avg: number;
  max_player_deaths_avg: number;
  roster_continuity?: number;
  patch_version?: string;
  patch_games_count?: number;
  in_tournament_games?: number;
  region_code?: string;
  region_elo_offset?: number;
  champion_pool_depth?: number;
  support_kill_aggression?: number;
  early_agency_score?: number;
  avg_dragons_for?: number;
  avg_dragons_against?: number;
  first_dragon_rate?: number;
  avg_barons_for?: number;
  avg_barons_against?: number;
  first_baron_rate?: number;
  avg_towers_for?: number;
  avg_towers_against?: number;
  first_tower_rate?: number;
  rest_hours?: number | null;
  maps_played_last_72h?: number;
  is_marquee_brand?: boolean;
  top_champions?: string[];
}

export type TeamComparisonStats = TeamMetrics;

export interface TournamentMetaSnapshot {
  tournament_name?: string;
  patch_version?: string;
  patch_source?: string;
  stage?: string;
  is_fearless_draft?: boolean;
  games_played?: number;
  effective_stage_games?: number;
  meta_maturity?: number;
  blue_side_wr?: number;
  avg_total_kills?: number;
  avg_duration_min?: number;
  avg_total_dragons?: number;
  avg_total_barons?: number;
  avg_total_towers?: number;
}

export interface ChampionPresenceItem {
  champion: string;
  picks: number;
  bans: number;
  wins?: number;
  pick_rate: number;
  ban_rate: number;
  presence_rate: number;
  posterior_pick_prob?: number;
  posterior_ban_prob?: number;
}

export interface ChampionMetaSummary {
  sample_games: number;
  top_picks: ChampionPresenceItem[];
  top_bans: ChampionPresenceItem[];
  unique_champions_picked?: number;
}

export interface H2HResult {
  date: string;
  tournament: string;
  score: string;
  winner: string;
  avg_kills: number;
}

export interface PlayerPropStat {
  team: string;
  player_name: string;
  role: string;
  avg_kills: number;
  avg_deaths: number;
  kill_share_pct: number;
}

export interface HistoricalStats {
  data_reliability: number;
  prop_reliability?: number | null;
  sample_games_a: number;
  sample_games_b: number;
  warnings: string[];
  tournament_meta?: TournamentMetaSnapshot | null;
  champion_meta?: ChampionMetaSummary | null;
  h2h: {
    total_matches: number;
    team_a_wins: number;
    team_b_wins: number;
    avg_total_kills: number;
    recent_results: H2HResult[];
  };
  team_comparison: {
    team_a: TeamMetrics;
    team_b: TeamMetrics;
  };
  kill_distribution: { bucket: string; prob_pct: number }[];
  player_props: PlayerPropStat[];
}

export interface MatchDetailResponse {
  match: MatchSummary;
  rounds: MatchRoundMarkets[];
  odds_movement: OddsMovementPoint[];
  historical_stats: HistoricalStats;
  placed_bets?: BetLedgerItem[];
}

export interface MatchResultSyncResponse {
  ok: boolean;
  updated: boolean;
  status: string;
  home_score?: number | null;
  away_score?: number | null;
  settled_bets_count?: number;
  message: string;
  detail: MatchDetailResponse;
}

export interface BetTarget {
  match_id: string;
  match_label: string;
  tournament: string;
  round_label: string;
  market_id: string;
  market_name_vi: string;
  selection_id: string;
  selection_name_vi: string;
  decimal_odds: number;
  win_prob: number | null;
  ev_pct: number | null;
  kelly_stake_k: number;
  min_stake_k: number;
  max_stake_k: number;
  signal_id: string | null;
  tier: SignalTier;
  warnings: string[];
}

export interface BetPreviewRequest {
  match_id: string;
  market_id: string;
  selection_id: string;
  expected_odds: number;
  stake_k: number;
  signal_id: string | null;
}

export interface BetPreviewResponse {
  match_id: string;
  market_id: string;
  selection_id: string;
  market_name_vi: string;
  selection_name_vi: string;
  round_label: string;
  expected_odds: number;
  live_odds: number;
  odds_drift_pct: number;
  odds_changed: boolean;
  is_suspended: boolean;
  min_stake_k: number;
  max_stake_k: number;
  account_balance_k: number;
  stake_k: number;
  potential_payout_k: number;
  potential_profit_k: number;
  updated_ev_pct: number | null;
  can_place: boolean;
  warnings: string[];
}

export interface BetPlaceRequest {
  match_id: string;
  market_id: string;
  selection_id: string;
  signal_id: string | null;
  stake_k: number;
  expected_odds: number;
  max_odds_drift_pct: number;
  mode: BetMode;
  dry_run: boolean;
  confirm_live: boolean;
}

export interface BetPlaceResponse {
  bet_id: string;
  raybet_order_id: string | null;
  mode: BetMode;
  status: string;
  match_label: string;
  round_label: string;
  market_name_vi: string;
  selection_name_vi: string;
  stake_k: number;
  executed_odds: number;
  potential_payout_k: number;
  win_prob_at_bet: number | null;
  ev_pct_at_bet: number | null;
  placed_at: string;
  message: string;
}

export interface BetBulkDeleteResponse {
  ok: boolean;
  deleted_count: number;
  deleted_bet_ids: string[];
  deleted_decisions_count: number;
  not_found_ids: string[];
}

export interface BetLedgerItem {
  bet_id: string;
  raybet_order_id: string | null;
  mode: BetMode;
  status: 'pending' | 'won' | 'lost' | 'void' | 'cancelled' | 'placed_dry_run';
  match_id: string;
  market_id?: string;
  selection_id?: string;
  match_label: string;
  tournament: string;
  round_label: string;
  market_name_vi: string;
  selection_name_vi: string;
  stake_k: number;
  executed_odds: number;
  potential_payout_k: number;
  profit_k: number;
  win_prob_at_bet: number | null;
  ev_pct_at_bet: number | null;
  tier: SignalTier;
  placed_at: string;
  settled_at: string | null;
  closing_odds?: number | null;
  closing_devig_prob?: number | null;
  clv_pct?: number | null;
  market_type?: string;
  market_category?: string;
  source?: string;
}

export interface LedgerBreakdownRow {
  key: string;
  label: string;
  bets: number;
  won: number;
  lost: number;
  hit_rate: number;
  staked_k: number;
  profit_k: number;
  roi_pct: number;
  avg_clv_pct: number | null;
}

export interface BetLedgerBreakdowns {
  by_tier: LedgerBreakdownRow[];
  by_category: LedgerBreakdownRow[];
  by_market_type: LedgerBreakdownRow[];
  by_tournament: LedgerBreakdownRow[];
  by_source: LedgerBreakdownRow[];
}

export interface BetLedgerResponse {
  mode_counts?: {
    all: number;
    live: number;
    dry_run: number;
  };
  summary: {
    total_bets: number;
    pending_bets: number;
    won_bets: number;
    lost_bets: number;
    void_bets: number;
    hit_rate: number;
    total_staked_k: number;
    net_profit_k: number;
    roi_pct: number;
    avg_odds: number;
    avg_clv_pct?: number | null;
    clv_sample_count?: number;
  };
  equity_curve: {
    date: string;
    cumulative_profit_k: number;
    cumulative_roi_pct: number;
    bets_count: number;
  }[];
  breakdowns?: BetLedgerBreakdowns;
  items: BetLedgerItem[];
}

export interface BacktestResponse {
  run_id: string;
  mode?: BacktestMode | string;
  bet_mode?: 'all' | 'live' | 'dry_run' | null;
  created_at: string;
  sample_matches: number;
  sample_bets: number;
  brier_score: number;
  log_loss: number;
  overall_hit_rate: number;
  overall_roi_pct: number;
  max_drawdown_pct: number;
  avg_clv_pct?: number | null;
  suggested_temperature?: number | null;
  suggested_weights?: Record<string, number> | null;
  tier_breakdown: {
    tier: SignalTier;
    bets: number;
    hit_rate: number;
    avg_odds: number;
    roi_pct: number;
    profit_k: number;
  }[];
  calibration_bins: {
    bin_label: string;
    predicted_avg: number;
    actual_win_rate: number;
    count: number;
  }[];
}
