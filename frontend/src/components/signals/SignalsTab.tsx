import { useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { api } from '../../api/client';
import type { BetMode, BetTarget, DashboardKpis, SignalItem, SignalsFilterState } from '../../types/api';
import { KpiStrip } from './KpiStrip';
import { SignalCard } from './SignalCard';
import { SignalsFilterBar } from './SignalsFilterBar';
import { SignalsTable } from './SignalsTable';

interface SignalsTabProps {
  betMode: BetMode;
  kpis: DashboardKpis | undefined;
  refreshTick: number;
  filters: SignalsFilterState;
  onFiltersChange: (next: SignalsFilterState) => void;
  onSelectBet: (target: BetTarget) => void;
  onInspectMatch: (matchId: string) => void;
}

export function SignalsTab({
  betMode,
  kpis,
  refreshTick,
  filters,
  onFiltersChange,
  onSelectBet,
  onInspectMatch,
}: SignalsTabProps) {
  const [signals, setSignals] = useState<SignalItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    api
      .getSignals({
        min_win_prob: filters.minWinProb,
        min_ev_pct: filters.minEvPct,
        market_category: filters.category,
        tiers: filters.tiers,
        sort_by: 'score',
      })
      .then((res) => {
        if (active) setSignals(res.items);
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : 'Không thể tải danh sách tín hiệu');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [filters.minWinProb, filters.minEvPct, filters.category, filters.tiers, refreshTick]);

  const toggleTier = (t: string) => {
    const nextTiers = filters.tiers.includes(t)
      ? filters.tiers.length > 1
        ? filters.tiers.filter((x) => x !== t)
        : filters.tiers
      : [...filters.tiers, t];
    onFiltersChange({ ...filters, tiers: nextTiers });
  };

  return (
    <div className="space-y-4">
      <KpiStrip kpis={kpis} fallbackCount={signals.length} />

      <SignalsFilterBar
        minWinProb={filters.minWinProb}
        minEvPct={filters.minEvPct}
        category={filters.category}
        tiers={filters.tiers}
        viewMode={filters.viewMode}
        onMinWinProbChange={(minWinProb) => onFiltersChange({ ...filters, minWinProb })}
        onMinEvPctChange={(minEvPct) => onFiltersChange({ ...filters, minEvPct })}
        onCategoryChange={(category) => onFiltersChange({ ...filters, category })}
        onToggleTier={toggleTier}
        onViewModeChange={(viewMode) => onFiltersChange({ ...filters, viewMode })}
      />

      {error && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-950/30 p-4 text-xs text-rose-200">
          Lỗi tải tín hiệu: {error}
        </div>
      )}

      {loading ? (
        <div className="flex items-center justify-center gap-2 rounded-xl border border-slate-800 bg-[#0e1622] py-16 text-sm text-slate-400">
          <RefreshCw className="h-4 w-4 animate-spin text-cyan-400" />
          <span>Đang tải danh sách đơn cược tỉ lệ thắng cao...</span>
        </div>
      ) : signals.length === 0 ? (
        <div className="rounded-xl border border-slate-800 bg-[#0e1622] px-6 py-14 text-center">
          <p className="text-sm font-semibold text-slate-200">Chưa có kèo đạt bộ lọc hiện tại</p>
          <p className="mt-1 text-xs text-slate-400">
            Thử hạ ngưỡng Min Winrate / Min EV% hoặc bấm &quot;Quét &amp; Phân Tích Ngay&quot; để cập nhật kèo mới từ Raybet.
          </p>
        </div>
      ) : filters.viewMode === 'cards' ? (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2 2xl:grid-cols-3">
          {signals.map((sig) => (
            <SignalCard
              key={sig.signal_id}
              signal={sig}
              betMode={betMode}
              onSelectBet={onSelectBet}
              onInspectMatch={onInspectMatch}
            />
          ))}
        </div>
      ) : (
        <SignalsTable signals={signals} betMode={betMode} onSelectBet={onSelectBet} onInspectMatch={onInspectMatch} />
      )}
    </div>
  );
}
