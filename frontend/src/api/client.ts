import type {
  AiUsageResponse,
  AppConfig,
  AuthLoginResponse,
  AuthStatusResponse,
  AutoBetDecisionFilter,
  AutoBetDecisionsResponse,
  AutoBetStatusResponse,
  BacktestMode,
  BacktestResponse,
  BetBulkDeleteResponse,
  BetLedgerItem,
  BetLedgerResponse,
  BetPlaceRequest,
  BetPlaceResponse,
  BetPreviewRequest,
  BetPreviewResponse,
  ConfigImportResponse,
  ConfigPatch,
  DbBackupResponse,
  DbRestoreResponse,
  LlmModelsResponse,
  LlmProviderSlot,
  LlmProviderTestResponse,
  MatchDetailResponse,
  MatchResultSyncResponse,
  MatchesResponse,
  NewMatchWatcherCheckResponse,
  NewMatchWatcherStatus,
  PipelineEvent,
  ProviderName,
  ProxyPoolResetResponse,
  ProxySelectResponse,
  ProxyTestResponse,
  RaybetCredentialsRequest,
  RaybetCredentialsResponse,
  SignalsResponse,
  SingleProviderCheckResponse,
  SkippedAnalysisDays,
  SkippedAnalysisMode,
  SkippedAnalysisResponse,
  SkippedAnalysisResultFilter,
  SkippedAnalysisStakeMode,
  SkippedSyncResultsResponse,
  SystemStatusResponse,
  TelegramTestResponse,
} from '../types/api';

const TOKEN_STORAGE_KEY = 'raybet_dash_token';

type UnauthorizedListener = () => void;
const unauthorizedListeners = new Set<UnauthorizedListener>();

export function getAuthToken(): string | null {
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setAuthToken(token: string | null): void {
  try {
    if (token) window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
    else window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // Ignore storage errors
  }
}

export function onUnauthorized(listener: UnauthorizedListener): () => void {
  unauthorizedListeners.add(listener);
  return () => unauthorizedListeners.delete(listener);
}

export class ApiError extends Error {
  status: number;
  payload: unknown;

  constructor(message: string, status: number, payload: unknown) {
    super(message);
    this.status = status;
    this.payload = payload;
  }
}

async function requestJson<T>(url: string, init?: RequestInit, skipUnauthorizedHook = false): Promise<T> {
  const token = getAuthToken();
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...((init?.headers as Record<string, string> | undefined) ?? {}),
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  const res = await fetch(url, { ...init, headers });

  if (res.status === 401 && !skipUnauthorizedHook) {
    setAuthToken(null);
    unauthorizedListeners.forEach((fn) => fn());
  }

  const text = await res.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { detail: text };
    }
  }

  if (!res.ok) {
    const detail =
      typeof data === 'object' && data !== null && 'detail' in data
        ? String((data as { detail: unknown }).detail)
        : `HTTP ${res.status}`;
    throw new ApiError(detail, res.status, data);
  }

  return data as T;
}

async function downloadAuthenticatedFile(url: string, fallbackFilename: string): Promise<string> {
  const token = getAuthToken();
  const headers: Record<string, string> = {};
  if (token) headers.Authorization = `Bearer ${token}`;

  const res = await fetch(url, { headers });

  if (res.status === 401) {
    setAuthToken(null);
    unauthorizedListeners.forEach((fn) => fn());
  }

  if (!res.ok) {
    const text = await res.text().catch(() => '');
    let detail = text || `HTTP ${res.status}`;
    if (text) {
      try {
        const parsed = JSON.parse(text) as { detail?: unknown };
        if (parsed && typeof parsed === 'object' && 'detail' in parsed) {
          detail = String(parsed.detail);
        }
      } catch {
        // Use plain text fallback
      }
    }
    throw new ApiError(detail, res.status, text);
  }

  const blob = await res.blob();
  const disposition = res.headers.get('Content-Disposition') ?? '';
  const match = disposition.match(/filename="?([^";]+)"?/i);
  const filename = match?.[1] ?? fallbackFilename;

  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = objectUrl;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(objectUrl);
  return filename;
}

export const api = {
  getAuthStatus: () => requestJson<AuthStatusResponse>('/api/auth/status', undefined, true),

  login: async (password: string) => {
    const res = await requestJson<AuthLoginResponse>(
      '/api/auth/login',
      { method: 'POST', body: JSON.stringify({ password }) },
      true,
    );
    setAuthToken(res.token);
    return res;
  },

  logout: () => {
    setAuthToken(null);
  },

  getSystemStatus: () => requestJson<SystemStatusResponse>('/api/system/status'),

  refreshAuth: () =>
    requestJson<{ account: SystemStatusResponse['account']; providers: SystemStatusResponse['providers'] }>(
      '/api/system/refresh-auth',
      { method: 'POST' },
    ),

  updateRaybetCredentials: (body: RaybetCredentialsRequest) =>
    requestJson<RaybetCredentialsResponse>('/api/system/credentials/raybet', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  triggerDbBackup: () =>
    requestJson<DbBackupResponse>('/api/system/backup', {
      method: 'POST',
    }),

  downloadSqliteBackup: () =>
    downloadAuthenticatedFile(
      '/api/system/backup/download',
      `raybet_backup_${new Date().toISOString().slice(0, 10)}.sqlite3`,
    ),

  restoreSqliteBackup: async (file: File, safeMode = true): Promise<DbRestoreResponse> => {
    const token = getAuthToken();
    const headers: Record<string, string> = {
      'Content-Type': 'application/octet-stream',
    };
    if (token) headers.Authorization = `Bearer ${token}`;

    const q = new URLSearchParams({ safe_mode: safeMode ? 'true' : 'false' });
    const res = await fetch(`/api/system/backup/restore?${q.toString()}`, {
      method: 'POST',
      headers,
      body: file,
    });

    if (res.status === 401) {
      setAuthToken(null);
      unauthorizedListeners.forEach((fn) => fn());
    }

    const text = await res.text();
    let data: unknown = null;
    if (text) {
      try {
        data = JSON.parse(text);
      } catch {
        data = { detail: text };
      }
    }

    if (!res.ok) {
      const detail =
        typeof data === 'object' && data !== null && 'detail' in data
          ? String((data as { detail: unknown }).detail)
          : `HTTP ${res.status}`;
      throw new ApiError(detail, res.status, data);
    }

    return data as DbRestoreResponse;
  },

  downloadConfigJson: () =>
    downloadAuthenticatedFile(
      '/api/system/config/export',
      `raybet_config_${new Date().toISOString().slice(0, 10)}.json`,
    ),

  importConfigJson: (settings: Record<string, unknown>, safeMode = true) =>
    requestJson<ConfigImportResponse>('/api/system/config/import', {
      method: 'POST',
      body: JSON.stringify({ settings, safe_mode: safeMode }),
    }),

  resetProxyPool: () =>
    requestJson<ProxyPoolResetResponse>('/api/system/proxies/reset', {
      method: 'POST',
    }),

  testProxy: (index: number) =>
    requestJson<ProxyTestResponse>(`/api/system/proxies/${index}/test`, {
      method: 'POST',
    }),

  selectProxy: (index: number) =>
    requestJson<ProxySelectResponse>(`/api/system/proxies/${index}/select`, {
      method: 'POST',
    }),

  testLlmProvider: (provider: LlmProviderSlot, model?: string) =>
    requestJson<LlmProviderTestResponse>('/api/system/llm/test', {
      method: 'POST',
      body: JSON.stringify({ provider, model: model?.trim() || null }),
    }),

  checkSingleProvider: (provider: ProviderName) =>
    requestJson<SingleProviderCheckResponse>(`/api/system/providers/${encodeURIComponent(provider)}/check`, {
      method: 'POST',
    }),

  runPipeline: (forceRefreshStats = false) =>
    requestJson<{ run_id: string; status: string; started_at: string; message: string }>('/api/pipeline/run', {
      method: 'POST',
      body: JSON.stringify({ force_refresh_stats: forceRefreshStats, include_props: true }),
    }),

  subscribePipelineEvents: (onEvent: (event: PipelineEvent) => void): (() => void) => {
    const token = getAuthToken();
    const url = token ? `/api/pipeline/events?token=${encodeURIComponent(token)}` : '/api/pipeline/events';
    const source = new EventSource(url);
    source.onmessage = (evt) => {
      try {
        onEvent(JSON.parse(evt.data) as PipelineEvent);
      } catch {
        // Ignore non-JSON heartbeat chunks
      }
    };
    source.onerror = () => {};
    return () => source.close();
  },

  getConfig: () => requestJson<AppConfig>('/api/config'),

  updateConfig: (patch: ConfigPatch) =>
    requestJson<AppConfig>('/api/config', {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),

  getLlmModels: () => requestJson<LlmModelsResponse>('/api/config/llm-models'),

  getAiUsage: () => requestJson<AiUsageResponse>('/api/usage/ai'),

  getAutoBetStatus: () => requestJson<AutoBetStatusResponse>('/api/autobet/status'),

  getAutoBetDecisions: (params?: { page?: number; page_size?: number; outcome?: AutoBetDecisionFilter }) => {
    const q = new URLSearchParams();
    if (params?.page !== undefined) q.set('page', String(params.page));
    if (params?.page_size !== undefined) q.set('page_size', String(params.page_size));
    if (params?.outcome) q.set('outcome', params.outcome);
    const qs = q.toString();
    return requestJson<AutoBetDecisionsResponse>(qs ? `/api/autobet/decisions?${qs}` : '/api/autobet/decisions');
  },

  runAutoBet: () => requestJson<AutoBetStatusResponse>('/api/autobet/run', { method: 'POST' }),

  getAutoBetSkippedAnalysis: (params?: {
    days?: SkippedAnalysisDays;
    mode?: SkippedAnalysisMode;
    stake_mode?: SkippedAnalysisStakeMode;
    reason?: string;
    result?: SkippedAnalysisResultFilter;
    page?: number;
    page_size?: number;
  }) => {
    const q = new URLSearchParams();
    if (params?.days) q.set('days', params.days);
    if (params?.mode) q.set('mode', params.mode);
    if (params?.stake_mode) q.set('stake_mode', params.stake_mode);
    if (params?.reason) q.set('reason', params.reason);
    if (params?.result) q.set('result', params.result);
    if (params?.page !== undefined) q.set('page', String(params.page));
    if (params?.page_size !== undefined) q.set('page_size', String(params.page_size));
    const qs = q.toString();
    return requestJson<SkippedAnalysisResponse>(
      qs ? `/api/autobet/skipped-analysis?${qs}` : '/api/autobet/skipped-analysis',
    );
  },

  syncAutoBetSkippedResults: (days: SkippedAnalysisDays = 'all') =>
    requestJson<SkippedSyncResultsResponse>(
      `/api/autobet/skipped-analysis/sync-results?days=${encodeURIComponent(days)}`,
      { method: 'POST' },
    ),

  testTelegram: () => requestJson<TelegramTestResponse>('/api/notifications/telegram/test', { method: 'POST' }),

  getNewMatchWatcherStatus: () => requestJson<NewMatchWatcherStatus>('/api/notifications/new-matches/status'),

  checkNewMatchesNow: () =>
    requestJson<NewMatchWatcherCheckResponse>('/api/notifications/new-matches/check', { method: 'POST' }),

  getSignals: (params: {
    min_win_prob?: number;
    min_ev_pct?: number;
    market_category?: 'all' | 'main' | 'prop';
    tiers?: string[];
    sort_by?: string;
    search?: string;
    tournament?: string;
    hide_low_data?: boolean;
  }) => {
    const q = new URLSearchParams();
    if (params.min_win_prob !== undefined) q.set('min_win_prob', String(params.min_win_prob));
    if (params.min_ev_pct !== undefined) q.set('min_ev_pct', String(params.min_ev_pct));
    if (params.market_category) q.set('market_category', params.market_category);
    if (params.tiers && params.tiers.length > 0) q.set('tiers', params.tiers.join(','));
    if (params.sort_by) q.set('sort_by', params.sort_by);
    if (params.search && params.search.trim()) q.set('search', params.search.trim());
    if (params.tournament && params.tournament.trim()) q.set('tournament', params.tournament.trim());
    if (params.hide_low_data) q.set('hide_low_data', 'true');
    return requestJson<SignalsResponse>(`/api/signals?${q.toString()}`);
  },

  getMatches: (params?: {
    status?: 'pre_match' | 'completed' | 'all' | string;
    search?: string;
    has_bets?: boolean;
    limit?: number;
    offset?: number;
  }) => {
    const q = new URLSearchParams();
    if (params?.status) q.set('status', params.status);
    if (params?.search && params.search.trim()) q.set('search', params.search.trim());
    if (params?.has_bets) q.set('has_bets', 'true');
    if (params?.limit !== undefined) q.set('limit', String(params.limit));
    if (params?.offset !== undefined && params.offset > 0) q.set('offset', String(params.offset));
    const qs = q.toString();
    return requestJson<MatchesResponse>(qs ? `/api/matches?${qs}` : '/api/matches');
  },

  getMatchDetail: (matchId: string) =>
    requestJson<MatchDetailResponse>(`/api/matches/${encodeURIComponent(matchId)}`),

  syncMatchResult: (matchId: string) =>
    requestJson<MatchResultSyncResponse>(`/api/matches/${encodeURIComponent(matchId)}/sync-result`, {
      method: 'POST',
    }),

  previewBet: (body: BetPreviewRequest) =>
    requestJson<BetPreviewResponse>('/api/bets/preview', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  placeBet: (body: BetPlaceRequest) =>
    requestJson<BetPlaceResponse>('/api/bets/place', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  cancelBet: (betId: string) =>
    requestJson<BetLedgerItem>(`/api/bets/${encodeURIComponent(betId)}/cancel`, {
      method: 'POST',
    }),

  settleBet: (betId: string, status: 'won' | 'lost' | 'void') =>
    requestJson<BetLedgerItem>(`/api/bets/${encodeURIComponent(betId)}/settle`, {
      method: 'POST',
      body: JSON.stringify({ status }),
    }),

  deleteBetsBulk: (betIds: string[]) =>
    requestJson<BetBulkDeleteResponse>('/api/bets/bulk-delete', {
      method: 'POST',
      body: JSON.stringify({ bet_ids: betIds }),
    }),

  getBetLedger: (mode: 'all' | 'dry_run' | 'live' = 'all', status = 'all') =>
    requestJson<BetLedgerResponse>(`/api/bets?mode=${mode}&status=${status}`),

  downloadBetsCsv: async (mode: 'all' | 'dry_run' | 'live' = 'all', status = 'all'): Promise<void> => {
    const q = new URLSearchParams({ mode, status });
    await downloadAuthenticatedFile(
      `/api/bets/export.csv?${q.toString()}`,
      `raybet-bets-${mode}-${new Date().toISOString().slice(0, 10)}.csv`,
    );
  },

  getLatestBacktest: () => requestJson<BacktestResponse>('/api/backtest/latest'),

  runBacktest: (mode: BacktestMode = 'walk_forward', betMode?: 'all' | 'dry_run' | 'live') =>
    requestJson<BacktestResponse>('/api/backtest/run', {
      method: 'POST',
      body: JSON.stringify(mode === 'replay' && betMode ? { mode, bet_mode: betMode } : { mode }),
    }),
};
