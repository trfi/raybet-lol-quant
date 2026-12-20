import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../../api/client';
import type { BacktestMode, BacktestResponse, BetLedgerItem, BetLedgerResponse } from '../../types/api';
import { formatClv, formatK, formatOdds, formatPct, formatSignedK, formatSignedPct, signedTextClass } from '../../utils/format';
import { Button } from '../ui/Button';
import { Modal } from '../ui/Modal';
import { Segmented } from '../ui/Segmented';
import { Stat } from '../ui/Stat';
import { StateView } from '../ui/StateView';
import { LedgerSkeleton } from './LedgerSkeleton';
import { BacktestTierTable } from './BacktestTierTable';
import { BetHistoryTable, canDeleteBet, isPendingBet } from './BetHistoryTable';
import { LedgerBreakdownPanel } from './LedgerBreakdownPanel';
import { LedgerCharts } from './LedgerCharts';

interface LedgerTabProps {
  refreshTick: number;
  onBetMutated?: () => void;
}

type ModeFilter = 'all' | 'dry_run' | 'live';
type Notice = { text: string; error: boolean } | null;

const errText = (err: unknown, fallback: string) => (err instanceof Error ? err.message : fallback);

export function LedgerTab({ refreshTick, onBetMutated }: LedgerTabProps) {
  const [modeFilter, setModeFilter] = useState<ModeFilter>('live');
  const modeInitializedRef = useRef(false);
  const [backtestMode, setBacktestMode] = useState<BacktestMode>('walk_forward');
  const [ledger, setLedger] = useState<BetLedgerResponse | null>(null);
  const [backtest, setBacktest] = useState<BacktestResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [runningBt, setRunningBt] = useState(false);
  const [exportingCsv, setExportingCsv] = useState(false);
  const [busyBetId, setBusyBetId] = useState<string | null>(null);
  const [cancelTarget, setCancelTarget] = useState<BetLedgerItem | null>(null);
  const [selectMode, setSelectMode] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set());
  const [bulkDeleteOpen, setBulkDeleteOpen] = useState(false);
  const [deletingBulk, setDeletingBulk] = useState(false);
  const [notice, setNotice] = useState<Notice>(null);

  const handleModeChange = (nextMode: ModeFilter) => {
    modeInitializedRef.current = true;
    setSelectMode(false);
    setSelectedIds(new Set());
    setBulkDeleteOpen(false);
    setModeFilter(nextMode);
  };

  const loadData = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const [led, bt] = await Promise.all([api.getBetLedger(modeFilter), api.getLatestBacktest().catch(() => null)]);
      if (!modeInitializedRef.current) {
        modeInitializedRef.current = true;
        const liveCount = led.mode_counts?.live ?? led.items.length;
        const dryCount = led.mode_counts?.dry_run ?? 0;
        if (modeFilter === 'live' && liveCount === 0 && dryCount > 0) {
          setModeFilter('dry_run');
          return;
        }
      }
      setLedger(led);
      setBacktest(bt);
    } catch (err) {
      setLoadError(errText(err, 'Không tải được sổ lệnh'));
    } finally {
      setLoading(false);
    }
  }, [modeFilter]);

  useEffect(() => {
    void loadData();
  }, [loadData, refreshTick]);

  const runBacktest = async () => {
    setRunningBt(true);
    setNotice(null);
    try {
      setBacktest(await api.runBacktest(backtestMode, backtestMode === 'replay' ? modeFilter : undefined));
    } catch (err) {
      setNotice({ text: errText(err, 'Chạy backtest thất bại'), error: true });
    } finally {
      setRunningBt(false);
    }
  };

  const exportCsv = async () => {
    setExportingCsv(true);
    setNotice(null);
    try {
      await api.downloadBetsCsv(modeFilter, 'all');
      setNotice({ text: 'Đã tải file CSV sổ lệnh.', error: false });
    } catch (err) {
      setNotice({ text: errText(err, 'Xuất CSV thất bại'), error: true });
    } finally {
      setExportingCsv(false);
    }
  };

  const mutateBet = async (bet: BetLedgerItem, action: () => Promise<string>, fallback: string) => {
    setBusyBetId(bet.bet_id);
    setNotice(null);
    try {
      setNotice({ text: await action(), error: false });
      await loadData();
      onBetMutated?.();
    } catch (err) {
      setNotice({ text: errText(err, fallback), error: true });
    } finally {
      setBusyBetId(null);
    }
  };

  const confirmCancel = () => {
    const bet = cancelTarget;
    setCancelTarget(null);
    if (!bet) return;
    void mutateBet(
      bet,
      async () => {
        await api.cancelBet(bet.bet_id);
        return `Đã hủy đơn ${bet.bet_id}: ${bet.match_label}, ${bet.selection_name_vi}.`;
      },
      'Không hủy được đơn',
    );
  };

  const settleBet = (bet: BetLedgerItem, status: 'won' | 'lost') =>
    void mutateBet(
      bet,
      async () => {
        const updated = await api.settleBet(bet.bet_id, status);
        return `Đã chốt ${status === 'won' ? 'thắng' : 'thua'} đơn Dry-Run ${bet.bet_id}, lãi/lỗ ${formatSignedK(updated.profit_k, 1)}.`;
      },
      'Không chốt được đơn Dry-Run',
    );

  const s = ledger?.summary;
  const clvSamples = s?.clv_sample_count ?? 0;
  const isMixedAll =
    modeFilter === 'all' &&
    (ledger?.mode_counts ? ledger.mode_counts.live > 0 && ledger.mode_counts.dry_run > 0 : false);

  const deletableItems = useMemo(
    () => (ledger?.items ?? []).filter((b) => canDeleteBet(b)),
    [ledger],
  );

  const selectedBets = useMemo(
    () => deletableItems.filter((b) => selectedIds.has(b.bet_id)),
    [deletableItems, selectedIds],
  );

  const allDeletableSelected =
    deletableItems.length > 0 && selectedBets.length === deletableItems.length;

  const toggleSelectMode = () => {
    setSelectMode((prev) => {
      if (prev) {
        setSelectedIds(new Set());
        setBulkDeleteOpen(false);
      }
      return !prev;
    });
  };

  const toggleBetSelection = (betId: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(betId)) {
        next.delete(betId);
      } else {
        next.add(betId);
      }
      return next;
    });
  };

  const toggleSelectAll = () => {
    if (allDeletableSelected) {
      setSelectedIds(new Set());
    } else {
      setSelectedIds(new Set(deletableItems.map((b) => b.bet_id)));
    }
  };

  const confirmBulkDelete = async () => {
    const ids = selectedBets.map((b) => b.bet_id);
    if (ids.length === 0) return;
    setDeletingBulk(true);
    setNotice(null);
    try {
      const res = await api.deleteBetsBulk(ids);
      setBulkDeleteOpen(false);
      setSelectMode(false);
      setSelectedIds(new Set());
      const decNote =
        res.deleted_decisions_count > 0
          ? ` và ${res.deleted_decisions_count} log Auto-Bet liên quan`
          : '';
      setNotice({
        text: `Đã xóa ${res.deleted_count} lệnh khỏi sổ lệnh${decNote}.`,
        error: false,
      });
      await loadData();
      onBetMutated?.();
    } catch (err) {
      setBulkDeleteOpen(false);
      setNotice({ text: errText(err, 'Không xóa được các lệnh đã chọn'), error: true });
    } finally {
      setDeletingBulk(false);
    }
  };

  const selectedLiveCount = selectedBets.filter((b) => b.mode === 'live').length;
  const selectedDryCount = selectedBets.length - selectedLiveCount;
  const selectedPendingCount = selectedBets.filter((b) => isPendingBet(b)).length;
  const selectedTotalStakeK = selectedBets.reduce((acc, b) => acc + b.stake_k, 0);
  const selectedTotalProfitK = selectedBets.reduce((acc, b) => acc + b.profit_k, 0);

  return (
    <div className="grid grid-cols-1 gap-5">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div className="grid gap-2">
          <h1 className="m-0 font-display text-[34px] font-extrabold italic leading-none">Sổ lệnh</h1>
          <div className="flex flex-wrap items-center gap-3">
            <Segmented
              ariaLabel="Lọc theo chế độ"
              value={modeFilter}
              onChange={handleModeChange}
              options={[
                { value: 'live', label: 'LIVE' },
                { value: 'dry_run', label: 'Dry-Run' },
                { value: 'all', label: 'Tất cả' },
              ]}
            />
            {isMixedAll && (
              <span className="text-[12.5px] text-muted">
                Đang gộp LIVE và Dry-Run — chọn riêng từng chế độ để xem lãi/lỗ thực tế.
              </span>
            )}
          </div>
        </div>
        <Button variant="outline" disabled={exportingCsv} onClick={exportCsv}>
          {exportingCsv ? 'Đang xuất...' : 'Xuất CSV'}
        </Button>
      </header>

      {notice && (
        <p role={notice.error ? 'alert' : 'status'} className={`m-0 text-[14px] ${notice.error ? 'text-live-text' : 'text-pos'}`}>
          {notice.text}
        </p>
      )}

      {loadError ? (
        <StateView kind="error" title="Không tải được sổ lệnh" detail={loadError} onRetry={() => void loadData()} />
      ) : !ledger ? (
        <LedgerSkeleton />
      ) : (
        <>
          {s && (
            <section aria-label="Tổng kết" className="cut-corner-lg bg-panel p-6 max-md:p-4">
              <dl className="m-0 grid grid-cols-[1.4fr_repeat(5,1fr)] gap-5 max-xl:grid-cols-3 max-sm:grid-cols-2">
                <div>
                  <dt className="text-[13px] text-muted">Lãi ròng</dt>
                  <dd className={`num m-0 font-display text-[44px] font-extrabold leading-none ${signedTextClass(s.net_profit_k)}`}>
                    {formatSignedK(s.net_profit_k, 1)}
                  </dd>
                </div>
                <Stat label="ROI" value={formatSignedPct(s.roi_pct, 1)} valueClass={signedTextClass(s.roi_pct)} size="lg" />
                <Stat label="Hit rate" value={formatPct(s.hit_rate, 1)} hint={`Odds TB ${formatOdds(s.avg_odds)}`} size="lg" />
                <Stat label="Số đơn" value={s.total_bets} hint={`${s.won_bets} thắng · ${s.lost_bets} thua · ${s.pending_bets} chờ`} size="lg" />
                <Stat label="Tổng stake" value={formatK(s.total_staked_k)} size="lg" />
                <Stat
                  label="CLV TB"
                  value={clvSamples > 0 ? formatClv(s.avg_clv_pct) : 'N/A'}
                  hint={`${clvSamples} đơn có giá đóng cửa`}
                  valueClass={clvSamples > 0 ? signedTextClass(s.avg_clv_pct) : 'text-dim'}
                  size="lg"
                />
              </dl>
            </section>
          )}

          <LedgerCharts ledger={ledger} backtest={backtest} />

          <section aria-labelledby="history-h" aria-busy={loading}>
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <h2 id="history-h" className="m-0 font-display text-xl font-bold">
                Lịch sử đơn <span className="num text-muted">({ledger.items.length})</span>
              </h2>
              {deletableItems.length > 0 && !selectMode && (
                <Button variant="outline" size="sm" onClick={toggleSelectMode}>
                  Chọn xóa
                </Button>
              )}
            </div>
            {selectMode && ledger.items.length > 0 && (
              <div
                role="region"
                aria-label="Thanh chọn xóa hàng loạt"
                className="mb-2 flex flex-wrap items-center justify-between gap-3 border border-line-2 bg-raise px-4 py-2.5"
              >
                <div className="flex flex-wrap items-center gap-4">
                  <label className="inline-flex min-h-9 cursor-pointer items-center gap-2.5 text-[13.5px] font-semibold text-fg max-md:min-h-11">
                    <input
                      type="checkbox"
                      checked={allDeletableSelected}
                      disabled={deletableItems.length === 0}
                      onChange={toggleSelectAll}
                      className="h-4 w-4 accent-cobalt"
                    />
                    <span>
                      Chọn tất cả <span className="num text-muted">({deletableItems.length})</span>
                    </span>
                  </label>
                  <span className="num text-[13px] text-muted">
                    Đã chọn <b className="text-fg">{selectedBets.length}</b> lệnh
                    {ledger.items.length > deletableItems.length && (
                      <span className="ml-2 text-dim">
                        ({ledger.items.length - deletableItems.length} lệnh LIVE đang chờ bị khóa)
                      </span>
                    )}
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Button variant="ghost" size="sm" disabled={deletingBulk} onClick={toggleSelectMode}>
                    Hủy chọn
                  </Button>
                  <Button
                    variant="danger"
                    size="sm"
                    disabled={selectedBets.length === 0 || deletingBulk}
                    onClick={() => setBulkDeleteOpen(true)}
                  >
                    {deletingBulk ? 'Đang xóa...' : `Xóa ${selectedBets.length} lệnh`}
                  </Button>
                </div>
              </div>
            )}
            {ledger.items.length === 0 ? (
              <p className="m-0 bg-panel p-5 text-[13.5px] text-muted">
                Chưa có đơn nào. Mở một signal và đặt đơn Dry-Run để bắt đầu ghi sổ.
              </p>
            ) : (
              <BetHistoryTable
                items={ledger.items}
                busyBetId={busyBetId}
                selectMode={selectMode}
                selectedIds={selectedIds}
                onToggleSelect={toggleBetSelection}
                onCancelBet={setCancelTarget}
                onSettleBet={settleBet}
              />
            )}
          </section>

          <LedgerBreakdownPanel breakdowns={ledger.breakdowns} />

          <section aria-labelledby="bt-h" className="bg-panel p-4 max-md:p-3">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
              <h2 id="bt-h" className="m-0 font-display text-lg font-bold">
                Backtest
              </h2>
              <div className="flex flex-wrap items-center gap-2">
                <Segmented
                  ariaLabel="Kiểu backtest"
                  value={backtestMode}
                  onChange={setBacktestMode}
                  options={[
                    { value: 'walk_forward', label: 'Walk-forward' },
                    { value: 'replay', label: 'Replay odds Raybet' },
                  ]}
                />
                <Button variant="primary" size="sm" disabled={runningBt} onClick={runBacktest}>
                  {runningBt ? 'Đang chạy...' : 'Chạy backtest'}
                </Button>
              </div>
            </div>
            {backtest ? (
              <BacktestTierTable backtest={backtest} />
            ) : (
              <p className="m-0 text-[13.5px] text-muted">Chưa có kết quả backtest.</p>
            )}
          </section>
        </>
      )}

      <Modal
        open={cancelTarget != null}
        title="Hủy đơn Dry-Run này?"
        onClose={() => setCancelTarget(null)}
        footer={
          <>
            <Button onClick={() => setCancelTarget(null)}>Giữ đơn</Button>
            <Button variant="light" onClick={confirmCancel}>
              Hủy đơn
            </Button>
          </>
        }
      >
        {cancelTarget && (
          <p className="m-0 text-[14px]">
            {cancelTarget.match_label}: {cancelTarget.selection_name_vi}, {formatK(cancelTarget.stake_k)} @ {formatOdds(cancelTarget.executed_odds)}. Đơn sẽ chuyển sang trạng thái Đã hủy và không khôi phục được.
          </p>
        )}
      </Modal>

      <Modal
        open={bulkDeleteOpen && selectedBets.length > 0}
        title={`Xóa ${selectedBets.length} lệnh đã chọn?`}
        onClose={() => {
          if (!deletingBulk) setBulkDeleteOpen(false);
        }}
        footer={
          <>
            <Button disabled={deletingBulk} onClick={() => setBulkDeleteOpen(false)}>
              Giữ lại
            </Button>
            <Button variant="danger" disabled={deletingBulk} onClick={() => void confirmBulkDelete()}>
              {deletingBulk ? 'Đang xóa...' : 'Xóa vĩnh viễn'}
            </Button>
          </>
        }
      >
        <div className="grid gap-3 text-[14px]">
          <p className="num m-0">
            Sắp xóa{' '}
            <b>
              {[
                selectedDryCount > 0 ? `${selectedDryCount} lệnh Dry-Run` : null,
                selectedLiveCount > 0 ? `${selectedLiveCount} lệnh LIVE` : null,
              ]
                .filter(Boolean)
                .join(' và ')}
            </b>
            {' · '}Tổng stake <b className="text-fg">{formatK(selectedTotalStakeK)}</b>
            {selectedTotalProfitK !== 0 && (
              <>
                {' · '}Lãi/lỗ{' '}
                <b className={signedTextClass(selectedTotalProfitK)}>
                  {formatSignedK(selectedTotalProfitK, 1)}
                </b>
              </>
            )}
            .
          </p>
          <p className="m-0 text-[13.5px] text-muted">
            Thao tác không thể hoàn tác. Lãi ròng, ROI, CLV, biểu đồ và log đặt lệnh Auto-Bet tương ứng sẽ được cập nhật.
          </p>
          {selectedPendingCount > 0 && (
            <p className="m-0 text-[13.5px] text-muted">
              Có {selectedPendingCount} lệnh Dry-Run đang chờ kết quả: sau khi xóa sẽ ngừng theo dõi settlement, và Auto-Bet có thể đặt lại kèo này nếu trận chưa bắt đầu.
            </p>
          )}
          {selectedLiveCount > 0 && (
            <p className="m-0 border border-live/40 bg-live-deep px-3 py-2 text-[13px] text-live-text">
              Lệnh LIVE chỉ bị xóa khỏi sổ nội bộ, không hủy vé hay hoàn tiền trên Raybet.
            </p>
          )}
        </div>
      </Modal>
    </div>
  );
}
