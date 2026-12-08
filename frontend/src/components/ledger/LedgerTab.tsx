import { useCallback, useEffect, useState } from 'react';
import { CheckCircle2, Play, RefreshCw } from 'lucide-react';
import { api, ApiError } from '../../api/client';
import type { BacktestResponse, BetLedgerItem, BetLedgerResponse } from '../../types/api';
import { formatK, formatOdds, formatPct, formatSignedPct } from '../../utils/format';
import { BacktestTierTable } from './BacktestTierTable';
import { BetHistoryTable } from './BetHistoryTable';
import { LedgerCharts } from './LedgerCharts';

interface LedgerTabProps {
  refreshTick: number;
  onBetMutated?: () => void;
}

export function LedgerTab({ refreshTick, onBetMutated }: LedgerTabProps) {
  const [modeFilter, setModeFilter] = useState<'all' | 'dry_run' | 'live'>('all');
  const [ledger, setLedger] = useState<BetLedgerResponse | null>(null);
  const [backtest, setBacktest] = useState<BacktestResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [runningBt, setRunningBt] = useState(false);
  const [busyBetId, setBusyBetId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [led, bt] = await Promise.all([api.getBetLedger(modeFilter), api.getLatestBacktest().catch(() => null)]);
      setLedger(led);
      setBacktest(bt);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể tải lịch sử đơn cược');
    } finally {
      setLoading(false);
    }
  }, [modeFilter]);

  useEffect(() => {
    void loadData();
  }, [loadData, refreshTick]);

  const handleRunBacktest = async () => {
    setRunningBt(true);
    setError(null);
    try {
      setBacktest(await api.runBacktest());
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Chạy backtest thất bại');
    } finally {
      setRunningBt(false);
    }
  };

  const handleCancelBet = async (bet: BetLedgerItem) => {
    setBusyBetId(bet.bet_id);
    setError(null);
    setNotice(null);
    try {
      await api.cancelBet(bet.bet_id);
      setNotice(`Đã hủy lệnh cược ${bet.bet_id} (${bet.match_label} — ${bet.selection_name_vi}).`);
      await loadData();
      onBetMutated?.();
    } catch (err) {
      setError(err instanceof ApiError || err instanceof Error ? err.message : 'Không thể hủy lệnh cược');
    } finally {
      setBusyBetId(null);
    }
  };

  const handleSettleBet = async (bet: BetLedgerItem, status: 'won' | 'lost') => {
    setBusyBetId(bet.bet_id);
    setError(null);
    setNotice(null);
    try {
      const updated = await api.settleBet(bet.bet_id, status);
      const label = status === 'won' ? 'Thắng' : 'Thua';
      setNotice(
        `Đã chốt Dry-Run ${label} cho đơn ${bet.bet_id} (Lãi/Lỗ: ${updated.profit_k >= 0 ? '+' : ''}${formatK(updated.profit_k, 1)}).`,
      );
      await loadData();
      onBetMutated?.();
    } catch (err) {
      setError(err instanceof ApiError || err instanceof Error ? err.message : 'Không thể chốt đơn Dry-Run');
    } finally {
      setBusyBetId(null);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-xs">
          {(
            [
              { id: 'all', label: 'Tất Cả Đơn' },
              { id: 'dry_run', label: 'Đơn Dry-Run (Paper)' },
              { id: 'live', label: 'Đơn LIVE (Tiền Thật)' },
            ] as const
          ).map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setModeFilter(tab.id)}
              className={`rounded-md px-3 py-1.5 font-semibold transition ${
                modeFilter === tab.id ? 'bg-cyan-500 text-slate-950' : 'text-slate-400 hover:text-white'
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>

        <button
          type="button"
          onClick={handleRunBacktest}
          disabled={runningBt}
          className="flex items-center gap-1.5 rounded-lg border border-cyan-500/40 bg-cyan-500/15 px-3.5 py-2 text-xs font-semibold text-cyan-200 transition hover:bg-cyan-500/25 disabled:opacity-50"
        >
          {runningBt ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
          <span>{runningBt ? 'Đang chạy Backtest...' : 'Chạy Backtest Walk-Forward'}</span>
        </button>
      </div>

      {notice && (
        <div className="flex items-center gap-2 rounded-xl border border-emerald-500/40 bg-emerald-950/30 p-3 text-xs text-emerald-200">
          <CheckCircle2 className="h-4 w-4 text-emerald-400" />
          <span>{notice}</span>
        </div>
      )}

      {error && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-950/30 p-3 text-xs text-rose-200">{error}</div>
      )}

      {ledger && (
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
          <div className="rounded-xl border border-slate-800 bg-[#0e1622] p-3">
            <div className="text-[11px] text-slate-400">Tổng Số Đơn</div>
            <div className="mt-1 font-mono-num text-xl font-bold text-white">{ledger.summary.total_bets}</div>
            <div className="text-[11px] text-slate-400">
              {ledger.summary.won_bets}W / {ledger.summary.lost_bets}L • {ledger.summary.pending_bets} chờ
            </div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-[#0e1622] p-3">
            <div className="text-[11px] text-slate-400">Tỉ Lệ Thắng Thực Tế</div>
            <div className="mt-1 font-mono-num text-xl font-bold text-emerald-300">
              {formatPct(ledger.summary.hit_rate, 1)}
            </div>
            <div className="text-[11px] text-slate-400">Odds TB @{formatOdds(ledger.summary.avg_odds)}</div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-[#0e1622] p-3">
            <div className="text-[11px] text-slate-400">Tổng Vốn Đã Vào</div>
            <div className="mt-1 font-mono-num text-xl font-bold text-amber-300">
              {formatK(ledger.summary.total_staked_k)}
            </div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-[#0e1622] p-3">
            <div className="text-[11px] text-slate-400">Lợi Nhuận Ròng</div>
            <div
              className={`mt-1 font-mono-num text-xl font-bold ${
                ledger.summary.net_profit_k >= 0 ? 'text-emerald-300' : 'text-rose-400'
              }`}
            >
              {ledger.summary.net_profit_k >= 0 ? '+' : ''}
              {formatK(ledger.summary.net_profit_k, 1)}
            </div>
          </div>
          <div className="rounded-xl border border-slate-800 bg-[#0e1622] p-3">
            <div className="text-[11px] text-slate-400">ROI Thực Tế</div>
            <div
              className={`mt-1 font-mono-num text-xl font-bold ${
                ledger.summary.roi_pct >= 0 ? 'text-cyan-300' : 'text-rose-400'
              }`}
            >
              {formatSignedPct(ledger.summary.roi_pct, 1)}
            </div>
          </div>
        </div>
      )}

      <LedgerCharts ledger={ledger} backtest={backtest} />
      {backtest && <BacktestTierTable backtest={backtest} />}
      <BetHistoryTable
        items={ledger?.items ?? []}
        loading={loading}
        busyBetId={busyBetId}
        onCancelBet={handleCancelBet}
        onSettleBet={handleSettleBet}
      />
    </div>
  );
}
