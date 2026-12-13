import { useCallback, useEffect, useRef, useState } from 'react';
import { api, ApiError, onUnauthorized } from './api/client';
import { LoginGate } from './components/auth/LoginGate';
import { Sidebar } from './components/layout/Sidebar';
import { StatusBanners } from './components/layout/StatusBanners';
import { TopBar } from './components/layout/TopBar';
import { StateView } from './components/ui/StateView';
import { Toast } from './components/ui/Toast';
import { useHashRoute } from './routing';
import { SignalsTab } from './components/signals/SignalsTab';
import { MatchExplorerTab } from './components/explorer/MatchExplorerTab';
import { LedgerTab } from './components/ledger/LedgerTab';
import { SettingsTab } from './components/settings/SettingsTab';
import { AutoBetPage } from './components/autobet/AutoBetPage';
import { BetDrawerContent, type BetSelection } from './components/betslip/BetDrawerContent';
import { signalToBetTarget } from './components/signals/signalTarget';
import { Drawer } from './components/ui/Drawer';
import { AutoScanModal } from './components/modals/AutoScanModal';
import { LiveModeConfirmModal } from './components/modals/LiveModeConfirmModal';
import type {
  AutoBetStatusResponse,
  BetMode,
  ConfigPatch,
  SignalItem,
  PipelineEvent,
  SignalsFilterState,
  SystemStatusResponse,
} from './types/api';


const FILTERS_STORAGE_KEY = 'raybet_signals_filters_v1';

const DEFAULT_FILTERS: SignalsFilterState = {
  minWinProb: 0.6,
  minEvPct: 1.0,
  category: 'all',
  tiers: ['S', 'A', 'B'],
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
      sortBy,
      search: '',
      tournament: '',
      hideLowData: typeof parsed.hideLowData === 'boolean' ? parsed.hideLowData : DEFAULT_FILTERS.hideLowData,
    };
  } catch {
    return DEFAULT_FILTERS;
  }
}


export default function App() {
  const [authChecked, setAuthChecked] = useState(false);
  const [authRequired, setAuthRequired] = useState(false);
  const [authError, setAuthError] = useState<string | null>(null);
  const [authenticated, setAuthenticated] = useState(true);
  const route = useHashRoute();
  const [navOpen, setNavOpen] = useState(false);
  const mainRef = useRef<HTMLElement>(null);
  const [signalsFilters, setSignalsFilters] = useState<SignalsFilterState>(loadSavedFilters);
  const [betMode, setBetMode] = useState<BetMode>('dry_run');
  const [showLiveConfirm, setShowLiveConfirm] = useState(false);
  const [showAutoScanModal, setShowAutoScanModal] = useState(false);
  const [updatingAutoScan, setUpdatingAutoScan] = useState(false);
  const [selection, setSelection] = useState<BetSelection | null>(null);
  const slipBusyRef = useRef(false);
  const [status, setStatus] = useState<SystemStatusResponse | null>(null);
  const [autoBetStatus, setAutoBetStatus] = useState<AutoBetStatusResponse | null>(null);
  const [autoBetError, setAutoBetError] = useState<string | null>(null);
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
    setAuthError(null);
    setAuthChecked(false);
    api
      .getAuthStatus()
      .then((res) => {
        setAuthRequired(res.auth_required);
        setAuthenticated(!res.auth_required || res.authenticated);
      })
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) {
          setAuthRequired(true);
          setAuthenticated(false);
        } else {
          setAuthError(err instanceof Error ? err.message : 'Không kết nối được backend');
        }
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
    api
      .getAutoBetStatus()
      .then((res) => {
        setAutoBetStatus(res);
        setAutoBetError(null);
      })
      .catch((err) => setAutoBetError(err instanceof Error ? err.message : 'Không tải được trạng thái Auto-Bet'));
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

  useEffect(() => {
    setNavOpen(false);
    mainRef.current?.scrollTo({ top: 0 });
    window.scrollTo({ top: 0 });
    if (route.page !== 'signals' && route.page !== 'matches' && !slipBusyRef.current) setSelection(null);
  }, [route]);

  useEffect(() => {
    if (!navOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      setNavOpen(false);
      document.querySelector<HTMLElement>('[aria-controls="app-nav"]')?.focus();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [navOpen]);

  if (!authChecked) {
    return (
      <div className="flex min-h-screen items-center justify-center">
        <StateView kind="loading" title="Đang kiểm tra phiên đăng nhập..." compact />
      </div>
    );
  }

  if (authError) {
    return (
      <main className="grid min-h-dvh place-items-center p-4">
        <StateView kind="error" title="Không kết nối được backend" detail={authError} onRetry={checkAuth} />
      </main>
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

  const openSignal = (signal: SignalItem) => setSelection({ target: signalToBetTarget(signal), signal });
  const closeSelection = () => {
    if (slipBusyRef.current) return;
    setSelection(null);
  };

  const handleLogout = () => {
    api.logout();
    setAuthenticated(false);
  };

  const handleRequestModeSwitch = (nextMode: BetMode) => {
    if (nextMode === betMode) return;
    if (nextMode === 'live') setShowLiveConfirm(true);
    else {
      setBetMode('dry_run');
      setToast('Đã chuyển về chế độ DRY-RUN (An Toàn).');
    }
  };

  const handleUpdateAutoScan = async (patch: ConfigPatch, toastMsg: string) => {
    setUpdatingAutoScan(true);
    try {
      await api.updateConfig(patch);
      loadStatus();
      setToast(toastMsg);
    } finally {
      setUpdatingAutoScan(false);
    }
  };

  const handlePauseScheduler = async () => {
    if (!status || updatingAutoScan) return;
    try {
      await handleUpdateAutoScan({ scheduler_enabled: false, scheduler_resume_at: null }, 'Đã tạm dừng Auto-Scan.');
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

  const isLive = betMode === 'live';

  return (
    <div className="lg:flex">
      <a
        href="#main"
        onClick={(e) => {
          e.preventDefault();
          mainRef.current?.focus();
        }}
        className="fixed left-2 top-[-60px] z-[70] bg-fg px-3 py-2 font-semibold text-bg focus:top-2"
      >
        Bỏ qua tới nội dung
      </a>
      <Sidebar
        route={route}
        open={navOpen}
        signalCount={status?.kpis.active_signals ?? null}
        autoBetStatus={autoBetStatus}
        authRequired={authRequired}
        onNavigate={() => setNavOpen(false)}
        onLogout={handleLogout}
      />
      {navOpen && (
        <button
          type="button"
          aria-label="Đóng menu"
          onClick={() => setNavOpen(false)}
          className="fixed inset-0 z-[45] bg-black/55 lg:hidden"
        />
      )}

      <div className="flex min-w-0 flex-1 flex-col lg:h-screen">
        <div className="sticky top-0 z-30 lg:static">
          <TopBar
            status={status}
            betMode={betMode}
            pipelineEvent={pipelineEvent}
            scanning={scanning}
            aiTotalCostUsd={aiTotalCostUsd}
            authRequired={authRequired}
            navOpen={navOpen}
            onToggleNav={() => setNavOpen((v) => !v)}
            onLogout={handleLogout}
            onRequestModeSwitch={handleRequestModeSwitch}
            onPauseScheduler={() => void handlePauseScheduler()}
            onOpenAutoScanModal={() => setShowAutoScanModal(true)}
            onManualScan={handleManualScan}
          />
          <StatusBanners isLive={isLive} sessionExpired={status !== null && status.account.session_valid === false} />
        </div>

        <div className="flex min-h-0 flex-1">
          <main
            id="main"
            ref={mainRef}
            tabIndex={-1}
            className="min-w-0 flex-1 px-6 pb-12 pt-5 outline-none max-md:px-3 lg:overflow-y-auto"
          >
            {route.page === 'signals' && (
              <SignalsTab
                kpis={status?.kpis}
                refreshTick={refreshTick}
                filters={signalsFilters}
                selectedSignalId={selection?.signal?.signal_id ?? null}
                onFiltersChange={handleFiltersChange}
                onSelectSignal={openSignal}
              />
            )}
            {route.page === 'matches' && (
              <MatchExplorerTab
                matchId={route.matchId}
                refreshTick={refreshTick}
                selectedSelectionId={selection?.target.selection_id ?? null}
                onSelectSelection={setSelection}
                onNotify={setToast}
                onBetMutated={loadStatus}
              />
            )}
            {route.page === 'autobet' && (
              <AutoBetPage tab={route.tab} status={autoBetStatus} error={autoBetError} onRefresh={loadStatus} />
            )}
            {route.page === 'ledger' && <LedgerTab refreshTick={refreshTick} onBetMutated={loadStatus} />}
            {route.page === 'settings' && (
              <SettingsTab
                section={route.section}
                status={status}
                autoBetStatus={autoBetStatus}
                refreshTick={refreshTick}
                onConfigSaved={() => {
                  loadStatus();
                  setRefreshTick((t) => t + 1);
                }}
              />
            )}
          </main>
          {selection && (
            <div className="contents lg:block lg:w-[440px] lg:shrink-0 lg:overflow-hidden">
              <Drawer
                key={`${selection.target.market_id}:${selection.target.selection_id}:${selection.readOnly ? 'ro' : 'bet'}`}
                open
                label={selection.readOnly ? 'Chi tiết phân tích kèo (chỉ đọc)' : 'Chi tiết kèo và bet slip'}
                live={isLive && !selection.readOnly}
                onClose={closeSelection}
              >
                <BetDrawerContent
                  selection={selection}
                  betMode={betMode}
                  maxOddsDriftPct={status?.safety.max_odds_drift_pct ?? 3.0}
                  onBusyChange={(busy) => {
                    slipBusyRef.current = busy;
                  }}
                  onPlaced={(res) => {
                    setToast(res.message);
                    loadStatus();
                    setRefreshTick((t) => t + 1);
                  }}
                  onDone={closeSelection}
                />
              </Drawer>
            </div>
          )}
        </div>
      </div>

      <Toast message={toast} />

      <AutoScanModal
        open={showAutoScanModal}
        scheduler={status?.scheduler ?? null}
        busy={updatingAutoScan}
        onClose={() => setShowAutoScanModal(false)}
        onUpdate={handleUpdateAutoScan}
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
