import { useCallback, useEffect, useRef, useState } from 'react';
import { BarChart2, Flame, History, Settings } from 'lucide-react';
import { api, onUnauthorized } from './api/client';
import { LoginGate } from './components/auth/LoginGate';
import { TopBar } from './components/layout/TopBar';
import { SignalsTab } from './components/signals/SignalsTab';
import { MatchExplorerTab } from './components/explorer/MatchExplorerTab';
import { LedgerTab } from './components/ledger/LedgerTab';
import { SettingsTab } from './components/settings/SettingsTab';
import { BetConfirmModal } from './components/modals/BetConfirmModal';
import { LiveModeConfirmModal } from './components/modals/LiveModeConfirmModal';
import type {
  AutoBetStatusResponse,
  BetMode,
  BetTarget,
  PipelineEvent,
  SignalsFilterState,
  SystemStatusResponse,
} from './types/api';

type TabId = 'signals' | 'explorer' | 'ledger' | 'settings';

const FILTERS_STORAGE_KEY = 'raybet_signals_filters_v1';

const DEFAULT_FILTERS: SignalsFilterState = {
  minWinProb: 0.6,
  minEvPct: 1.0,
  category: 'all',
  tiers: ['S', 'A', 'B'],
  viewMode: 'cards',
  sortBy: 'score',
  search: '',
  tournament: '',
  hideLowData: false,
};

const VALID_SORT_BY = new Set(['score', 'win_prob', 'ev_pct', 'start_time']);

function loadSavedFilters(): SignalsFilterState {
  try {
    const raw = window.localStorage.getItem(FILTERS_STORAGE_KEY);
    if (!raw) return DEFAULT_FILTERS;
    const parsed = JSON.parse(raw) as Partial<SignalsFilterState>;
    const sortBy =
      typeof parsed.sortBy === 'string' && VALID_SORT_BY.has(parsed.sortBy)
        ? (parsed.sortBy as SignalsFilterState['sortBy'])
        : DEFAULT_FILTERS.sortBy;
    return {
      minWinProb: typeof parsed.minWinProb === 'number' ? parsed.minWinProb : DEFAULT_FILTERS.minWinProb,
      minEvPct: typeof parsed.minEvPct === 'number' ? parsed.minEvPct : DEFAULT_FILTERS.minEvPct,
      category: parsed.category === 'main' || parsed.category === 'prop' ? parsed.category : 'all',
      tiers: Array.isArray(parsed.tiers) && parsed.tiers.length > 0 ? parsed.tiers : DEFAULT_FILTERS.tiers,
      viewMode: parsed.viewMode === 'table' ? 'table' : 'cards',
      sortBy,
      search: '',
      tournament: '',
      hideLowData: typeof parsed.hideLowData === 'boolean' ? parsed.hideLowData : DEFAULT_FILTERS.hideLowData,
    };
  } catch {
    return DEFAULT_FILTERS;
  }
}

const TABS: { id: TabId; label: string; icon: typeof Flame }[] = [
  { id: 'signals', label: 'Đơn Cược Tỉ Lệ Thắng Cao', icon: Flame },
  { id: 'explorer', label: 'Chi Tiết Trận Đấu & Toàn Bộ Kèo', icon: BarChart2 },
  { id: 'ledger', label: 'Lịch Sử Đơn & Hiệu Suất Backtest', icon: History },
  { id: 'settings', label: 'Cấu Hình, Auto-Bet & Kết Nối', icon: Settings },
];

export default function App() {
  const [authChecked, setAuthChecked] = useState(false);
  const [authRequired, setAuthRequired] = useState(false);
  const [authenticated, setAuthenticated] = useState(true);
  const [activeTab, setActiveTab] = useState<TabId>('signals');
  const [settingsFocus, setSettingsFocus] = useState<string | null>(null);
  const [selectedMatchId, setSelectedMatchId] = useState<string | null>(null);
  const [signalsFilters, setSignalsFilters] = useState<SignalsFilterState>(loadSavedFilters);
  const [betMode, setBetMode] = useState<BetMode>('dry_run');
  const [showLiveConfirm, setShowLiveConfirm] = useState(false);
  const [betTarget, setBetTarget] = useState<BetTarget | null>(null);
  const [status, setStatus] = useState<SystemStatusResponse | null>(null);
  const [autoBetStatus, setAutoBetStatus] = useState<AutoBetStatusResponse | null>(null);
  const [aiTotalCostUsd, setAiTotalCostUsd] = useState<number | null>(null);
  const [pipelineEvent, setPipelineEvent] = useState<PipelineEvent | null>(null);
  const [scanning, setScanning] = useState(false);
  const [refreshTick, setRefreshTick] = useState(0);
  const [toast, setToast] = useState<string | null>(null);
  const lastCompletedRunRef = useRef<string | null>(null);
  const sawRunningEventRef = useRef(false);
  const scanFallbackTimerRef = useRef<number | null>(null);

  const clearScanFallbackTimer = useCallback(() => {
    if (scanFallbackTimerRef.current !== null) {
      window.clearTimeout(scanFallbackTimerRef.current);
      scanFallbackTimerRef.current = null;
    }
  }, []);

  const checkAuth = useCallback(() => {
    api
      .getAuthStatus()
      .then((res) => {
        setAuthRequired(res.auth_required);
        setAuthenticated(!res.auth_required || res.authenticated);
      })
      .catch(() => {
        setAuthRequired(false);
        setAuthenticated(true);
      })
      .finally(() => setAuthChecked(true));
  }, []);

  useEffect(() => {
    checkAuth();
    return onUnauthorized(() => {
      setAuthRequired(true);
      setAuthenticated(false);
    });
  }, [checkAuth]);

  const handleFiltersChange = useCallback((next: SignalsFilterState) => {
    setSignalsFilters(next);
    try {
      const persisted = {
        minWinProb: next.minWinProb,
        minEvPct: next.minEvPct,
        category: next.category,
        tiers: next.tiers,
        viewMode: next.viewMode,
        sortBy: next.sortBy,
        hideLowData: next.hideLowData,
      };
      window.localStorage.setItem(FILTERS_STORAGE_KEY, JSON.stringify(persisted));
    } catch {
      // Ignore storage quota errors
    }
  }, []);

  const loadStatus = useCallback(() => {
    if (!authenticated) return;
    api.getSystemStatus().then(setStatus).catch(() => {});
    api.getAiUsage().then((res) => setAiTotalCostUsd(res.total_cost_usd)).catch(() => {});
    api.getAutoBetStatus().then(setAutoBetStatus).catch(() => {});
  }, [authenticated]);

  useEffect(() => {
    if (!authChecked || !authenticated) return;
    loadStatus();
    const timer = window.setInterval(loadStatus, 15000);
    const unsub = api.subscribePipelineEvents((evt) => {
      if (evt.message === 'heartbeat') return;
      setPipelineEvent(evt);
      const isDone = evt.stage === 'idle' || evt.stage === 'error' || evt.progress_pct >= 100;
      if (!isDone) {
        sawRunningEventRef.current = true;
        setScanning(true);
        return;
      }
      clearScanFallbackTimer();
      setScanning(false);
      const runKey = evt.run_id || evt.timestamp || '';
      if (sawRunningEventRef.current && runKey && lastCompletedRunRef.current !== runKey) {
        lastCompletedRunRef.current = runKey;
        sawRunningEventRef.current = false;
        loadStatus();
        setRefreshTick((t) => t + 1);
      }
    });
    return () => {
      clearScanFallbackTimer();
      window.clearInterval(timer);
      unsub();
    };
  }, [authChecked, authenticated, loadStatus, clearScanFallbackTimer]);

  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(null), 4500);
    return () => window.clearTimeout(t);
  }, [toast]);

  if (!authChecked) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#080d14] text-xs text-slate-400">
        Đang kiểm tra phiên kết nối...
      </div>
    );
  }

  if (authRequired && !authenticated) {
    return (
      <LoginGate
        onAuthenticated={() => {
          setAuthenticated(true);
          setRefreshTick((t) => t + 1);
        }}
      />
    );
  }

  const jumpToSettings = (sectionId: string) => {
    setSettingsFocus(sectionId);
    setActiveTab('settings');
  };

  const handleRequestModeSwitch = (nextMode: BetMode) => {
    if (nextMode === betMode) return;
    if (nextMode === 'live') setShowLiveConfirm(true);
    else {
      setBetMode('dry_run');
      setToast('Đã chuyển về chế độ DRY-RUN (An Toàn).');
    }
  };

  const handleToggleScheduler = async () => {
    if (!status) return;
    try {
      await api.updateConfig({ scheduler_enabled: !status.scheduler.enabled });
      loadStatus();
      setToast(!status.scheduler.enabled ? 'Đã bật Auto-Scan định kỳ.' : 'Đã tạm dừng Auto-Scan.');
    } catch {
      setToast('Không thể cập nhật trạng thái Auto-Scan.');
    }
  };

  const handleManualScan = async () => {
    clearScanFallbackTimer();
    sawRunningEventRef.current = true;
    setScanning(true);
    try {
      const res = await api.runPipeline(false);
      setToast(res.message);
      scanFallbackTimerRef.current = window.setTimeout(() => {
        setScanning(false);
        loadStatus();
        setRefreshTick((t) => t + 1);
        scanFallbackTimerRef.current = null;
      }, 90000);
    } catch (err) {
      clearScanFallbackTimer();
      sawRunningEventRef.current = false;
      setScanning(false);
      setToast(err instanceof Error ? err.message : 'Không thể khởi chạy quét kèo');
    }
  };

  return (
    <div className="min-h-screen bg-[#080d14] text-slate-100">
      <TopBar
        status={status}
        autoBetStatus={autoBetStatus}
        betMode={betMode}
        pipelineEvent={pipelineEvent}
        scanning={scanning}
        aiTotalCostUsd={aiTotalCostUsd}
        authRequired={authRequired}
        onOpenAiUsage={() => jumpToSettings('ai-usage-panel')}
        onOpenAutoBet={() => jumpToSettings('autobet-panel')}
        onOpenSessionUpdater={() => jumpToSettings('session-updater-panel')}
        onLogout={() => {
          api.logout();
          setAuthenticated(false);
        }}
        onRequestModeSwitch={handleRequestModeSwitch}
        onToggleScheduler={handleToggleScheduler}
        onManualScan={handleManualScan}
      />

      <div className="mx-auto max-w-[1640px] px-4 py-4">
        <nav className="mb-4 flex flex-wrap items-center gap-1.5 border-b border-slate-800/90 pb-3">
          {TABS.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              type="button"
              onClick={() => setActiveTab(id)}
              className={`flex items-center gap-2 rounded-lg px-3.5 py-2 text-xs font-bold transition ${
                activeTab === id
                  ? 'bg-cyan-500/15 text-cyan-300 ring-1 ring-cyan-500/40'
                  : 'text-slate-400 hover:bg-slate-900 hover:text-slate-200'
              }`}
            >
              <Icon className="h-4 w-4" />
              <span>{label}</span>
            </button>
          ))}
        </nav>

        {toast && (
          <div className="mb-4 rounded-lg border border-cyan-500/40 bg-cyan-950/40 px-3.5 py-2 text-xs font-medium text-cyan-200">
            {toast}
          </div>
        )}

        <main>
          {activeTab === 'signals' && (
            <SignalsTab
              betMode={betMode}
              kpis={status?.kpis}
              refreshTick={refreshTick}
              filters={signalsFilters}
              onFiltersChange={handleFiltersChange}
              onSelectBet={setBetTarget}
              onInspectMatch={(matchId) => {
                setSelectedMatchId(matchId);
                setActiveTab('explorer');
              }}
            />
          )}
          {activeTab === 'explorer' && (
            <MatchExplorerTab
              initialMatchId={selectedMatchId}
              refreshTick={refreshTick}
              onSelectBet={setBetTarget}
            />
          )}
          {activeTab === 'ledger' && <LedgerTab refreshTick={refreshTick} onBetMutated={loadStatus} />}
          {activeTab === 'settings' && (
            <SettingsTab
              status={status}
              autoBetStatus={autoBetStatus}
              refreshTick={refreshTick}
              focusSection={settingsFocus}
              onFocusHandled={() => setSettingsFocus(null)}
              onConfigSaved={() => {
                loadStatus();
                setRefreshTick((t) => t + 1);
              }}
            />
          )}
        </main>
      </div>

      <BetConfirmModal
        target={betTarget}
        betMode={betMode}
        balanceK={status?.account.balance_k ?? 0}
        maxOddsDriftPct={status?.safety.max_odds_drift_pct ?? 3.0}
        onClose={() => setBetTarget(null)}
        onPlaced={(res) => {
          setToast(res.message);
          loadStatus();
          setRefreshTick((t) => t + 1);
        }}
      />

      <LiveModeConfirmModal
        open={showLiveConfirm}
        balanceK={status?.account.balance_k ?? 0}
        maxSingleStakeK={status?.safety.max_single_stake_k ?? 50}
        backendAllowsLive={status?.safety.allow_live_execution ?? false}
        onCancel={() => setShowLiveConfirm(false)}
        onConfirm={() => {
          setShowLiveConfirm(false);
          setBetMode('live');
          setToast('Đã bật chế độ ĐẶT CƯỢC THẬT (LIVE). Hãy kiểm tra kỹ trước khi xác nhận đơn!');
        }}
      />
    </div>
  );
}
