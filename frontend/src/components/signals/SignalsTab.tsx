import { useEffect, useMemo, useState } from 'react';
import { api } from '../../api/client';
import type { DashboardKpis, SignalItem, SignalsFilterState } from '../../types/api';
import { formatPct, formatSignedPct } from '../../utils/format';
import { StateView } from '../ui/StateView';
import { SignalsSkeleton } from './SignalsSkeleton';
import { FeaturedSignal, SignalStrip } from './SignalRows';
import { SignalsFilters } from './SignalsFilters';

interface SignalsTabProps {
  kpis: DashboardKpis | undefined;
  refreshTick: number;
  filters: SignalsFilterState;
  selectedSignalId: string | null;
  onFiltersChange: (next: SignalsFilterState) => void;
  onSelectSignal: (signal: SignalItem) => void;
}

export function SignalsTab({ kpis, refreshTick, filters, selectedSignalId, onFiltersChange, onSelectSignal }: SignalsTabProps) {
  const [signals, setSignals] = useState<SignalItem[]>([]);
  const [knownTournaments, setKnownTournaments] = useState<string[]>([]);
  const [debouncedSearch, setDebouncedSearch] = useState(filters.search);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [retryTick, setRetryTick] = useState(0);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(filters.search), 250);
    return () => window.clearTimeout(timer);
  }, [filters.search]);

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
        sort_by: filters.sortBy,
        search: debouncedSearch,
        tournament: filters.tournament,
        hide_low_data: filters.hideLowData,
      })
      .then((res) => {
        if (!active) return;
        setSignals(res.items);
        if (!filters.tournament) {
          setKnownTournaments(
            Array.from(new Set(res.items.map((i) => i.tournament).filter((t): t is string => Boolean(t)))).sort((a, b) =>
              a.localeCompare(b),
            ),
          );
        }
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : 'Không tải được danh sách signal');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [
    filters.minWinProb,
    filters.minEvPct,
    filters.category,
    filters.tiers,
    filters.sortBy,
    debouncedSearch,
    filters.tournament,
    filters.hideLowData,
    refreshTick,
    retryTick,
  ]);

  const tournaments = useMemo(() => {
    const merged = new Set(knownTournaments);
    for (const s of signals) if (s.tournament) merged.add(s.tournament);
    if (filters.tournament) merged.add(filters.tournament);
    return Array.from(merged).sort((a, b) => a.localeCompare(b));
  }, [knownTournaments, signals, filters.tournament]);

  const [top, ...rest] = signals;

  return (
    <section aria-labelledby="signals-h">
      <div className="mb-3 flex flex-wrap items-baseline gap-x-5 gap-y-1">
        <h1 id="signals-h" className="m-0 font-display text-[34px] font-extrabold italic leading-none">
          Tín hiệu
        </h1>
        {kpis && (
          <p className="num m-0 text-[13.5px] text-muted">
            {kpis.upcoming_matches} trận sắp tới · {kpis.total_markets_analyzed} kèo đã phân tích · {kpis.tier_s_signals} Tier S · Win TB{' '}
            {formatPct(kpis.avg_top_win_prob, 1)} · EV TB {formatSignedPct(kpis.avg_top_ev_pct, 1)}
          </p>
        )}
      </div>

      <SignalsFilters filters={filters} tournaments={tournaments} onChange={onFiltersChange} />

      {loading && signals.length === 0 ? (
        <SignalsSkeleton />
      ) : error ? (
        <StateView kind="error" title="Không tải được signal" detail={error} onRetry={() => setRetryTick((t) => t + 1)} />
      ) : !top ? (
        <StateView
          kind="empty"
          title="Chưa có kèo nào đạt bộ lọc"
          detail="Hạ Win hoặc EV tối thiểu trong Bộ lọc khác, bật thêm tier, hoặc bấm Quét ngay để lấy kèo mới từ Raybet."
        />
      ) : (
        <div aria-busy={loading} className={loading ? 'opacity-60 transition-opacity' : 'transition-opacity'}>
          <FeaturedSignal signal={top} selected={selectedSignalId === top.signal_id} onSelect={onSelectSignal} />
          {rest.length > 0 && (
            <ul className="m-0 grid list-none grid-cols-1 gap-2.5 p-0 2xl:grid-cols-2">
              {rest.map((s) => (
                <li key={s.signal_id}>
                  <SignalStrip signal={s} selected={selectedSignalId === s.signal_id} onSelect={onSelectSignal} />
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}
