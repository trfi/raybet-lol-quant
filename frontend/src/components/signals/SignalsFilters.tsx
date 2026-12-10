import { useId, useState } from 'react';
import type { SignalSortBy, SignalsFilterState } from '../../types/api';
import { ChevronDownIcon, CloseIcon, SearchIcon } from '../ui/icons';
import { Segmented } from '../ui/Segmented';

interface SignalsFiltersProps {
  filters: SignalsFilterState;
  tournaments: string[];
  onChange: (next: SignalsFilterState) => void;
}

const SORT_OPTIONS: { value: SignalSortBy; label: string }[] = [
  { value: 'score', label: 'Điểm tổng hợp' },
  { value: 'win_prob', label: 'Win cao nhất' },
  { value: 'ev_pct', label: 'EV cao nhất' },
  { value: 'start_time', label: 'Sắp thi đấu' },
];

const fieldCls = 'min-h-10 border border-line-2 bg-bg px-3 text-[14px] text-fg max-md:min-h-11';

export function SignalsFilters({ filters, tournaments, onChange }: SignalsFiltersProps) {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const set = (patch: Partial<SignalsFilterState>) => onChange({ ...filters, ...patch });

  const toggleTier = (t: string) => {
    const has = filters.tiers.includes(t);
    if (has && filters.tiers.length === 1) return;
    set({ tiers: has ? filters.tiers.filter((x) => x !== t) : [...filters.tiers, t] });
  };

  const advancedCount =
    (filters.search ? 1 : 0) + (filters.tournament ? 1 : 0) + (filters.hideLowData ? 1 : 0) + (filters.sortBy !== 'score' ? 1 : 0);

  return (
    <div className="mb-4">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
        <Segmented
          ariaLabel="Lọc tier"
          value={filters.tiers as ('S' | 'A' | 'B')[]}
          onChange={toggleTier}
          options={[
            { value: 'S', label: 'Tier S' },
            { value: 'A', label: 'Tier A' },
            { value: 'B', label: 'Tier B' },
          ]}
        />
        <Segmented
          ariaLabel="Lọc loại kèo"
          value={filters.category}
          onChange={(category) => set({ category })}
          options={[
            { value: 'all', label: 'Tất cả' },
            { value: 'main', label: 'Kèo chính' },
            { value: 'prop', label: 'Kèo phụ' },
          ]}
        />
        <button
          type="button"
          aria-expanded={open}
          aria-controls={panelId}
          onClick={() => setOpen((v) => !v)}
          className="inline-flex min-h-9 items-center gap-1.5 px-2 font-display text-base font-semibold text-muted transition hover:text-fg aria-expanded:text-fg max-md:min-h-11"
        >
          Bộ lọc khác{advancedCount > 0 ? ` (${advancedCount})` : ''}
          <ChevronDownIcon size={15} className={`transition-transform ${open ? 'rotate-180' : ''}`} />
        </button>
      </div>

      <div id={panelId} hidden={!open} className="mt-3 bg-panel p-4">
        <div className="grid grid-cols-[repeat(auto-fit,minmax(200px,1fr))] gap-x-5 gap-y-4">
          <label className="grid gap-1.5 text-[13.5px] text-muted">
            <span>
              Win tối thiểu <b className="num text-fg">{Math.round(filters.minWinProb * 100)}%</b>
            </span>
            <input
              type="range"
              min={50}
              max={85}
              step={1}
              value={Math.round(filters.minWinProb * 100)}
              onChange={(e) => set({ minWinProb: Number(e.target.value) / 100 })}
              className="min-h-10 accent-cobalt-text"
            />
          </label>
          <label className="grid gap-1.5 text-[13.5px] text-muted">
            EV tối thiểu (%)
            <input
              type="number"
              step={0.5}
              min={-5}
              max={50}
              value={filters.minEvPct}
              onChange={(e) => set({ minEvPct: Number(e.target.value) })}
              className={`num ${fieldCls}`}
            />
          </label>
          <label className="grid gap-1.5 text-[13.5px] text-muted">
            Sắp xếp
            <select value={filters.sortBy} onChange={(e) => set({ sortBy: e.target.value as SignalSortBy })} className={fieldCls}>
              {SORT_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </label>
          <label className="grid gap-1.5 text-[13.5px] text-muted">
            Giải đấu
            <select value={filters.tournament} onChange={(e) => set({ tournament: e.target.value })} className={fieldCls}>
              <option value="">Tất cả giải</option>
              {tournaments.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
          </label>
          <label className="grid gap-1.5 text-[13.5px] text-muted">
            Tìm đội, kèo, giải
            <span className="relative">
              <SearchIcon size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-dim" />
              <input
                type="search"
                value={filters.search}
                onChange={(e) => set({ search: e.target.value })}
                className={`w-full pl-9 pr-10 ${fieldCls}`}
              />
              {filters.search && (
                <button
                  type="button"
                  onClick={() => set({ search: '' })}
                  aria-label="Xóa từ khóa"
                  className="absolute right-0 top-0 grid h-full w-10 place-items-center text-muted hover:text-fg"
                >
                  <CloseIcon size={14} />
                </button>
              )}
            </span>
          </label>
          <label className="flex min-h-10 items-center gap-2.5 self-end text-[14px]">
            <input
              type="checkbox"
              checked={filters.hideLowData}
              onChange={(e) => set({ hideLowData: e.target.checked })}
              className="h-5 w-5 accent-cobalt-text"
            />
            Ẩn kèo dữ liệu mỏng
          </label>
        </div>
      </div>
    </div>
  );
}
