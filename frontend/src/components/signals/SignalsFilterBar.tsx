import { ArrowUpDown, Filter, LayoutGrid, List, Search, ShieldOff, X } from 'lucide-react';
import type { SignalSortBy } from '../../types/api';

interface SignalsFilterBarProps {
  minWinProb: number;
  minEvPct: number;
  category: 'all' | 'main' | 'prop';
  tiers: string[];
  viewMode: 'cards' | 'table';
  sortBy: SignalSortBy;
  search: string;
  tournament: string;
  tournaments: string[];
  hideLowData: boolean;
  onMinWinProbChange: (val: number) => void;
  onMinEvPctChange: (val: number) => void;
  onCategoryChange: (val: 'all' | 'main' | 'prop') => void;
  onToggleTier: (tier: string) => void;
  onViewModeChange: (val: 'cards' | 'table') => void;
  onSortByChange: (val: SignalSortBy) => void;
  onSearchChange: (val: string) => void;
  onTournamentChange: (val: string) => void;
  onHideLowDataChange: (val: boolean) => void;
}

export function SignalsFilterBar({
  minWinProb,
  minEvPct,
  category,
  tiers,
  viewMode,
  sortBy,
  search,
  tournament,
  tournaments,
  hideLowData,
  onMinWinProbChange,
  onMinEvPctChange,
  onCategoryChange,
  onToggleTier,
  onViewModeChange,
  onSortByChange,
  onSearchChange,
  onTournamentChange,
  onHideLowDataChange,
}: SignalsFilterBarProps) {
  return (
    <section className="space-y-3 rounded-xl border border-slate-800/90 bg-[#0e1622] p-3.5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3.5">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-200">
            <Filter className="h-4 w-4 text-cyan-400" />
            <span>Bộ Lọc Tín Hiệu</span>
          </div>

          <label className="flex items-center gap-2 text-xs text-slate-300">
            <span>Min Winrate:</span>
            <input
              type="range"
              min={50}
              max={85}
              step={1}
              value={Math.round(minWinProb * 100)}
              onChange={(e) => onMinWinProbChange(Number(e.target.value) / 100)}
              className="w-24 accent-cyan-400"
            />
            <span className="font-mono-num w-10 font-bold text-emerald-300">{Math.round(minWinProb * 100)}%</span>
          </label>

          <label className="flex items-center gap-2 text-xs text-slate-300">
            <span>Min EV%:</span>
            <input
              type="number"
              step={0.5}
              min={-5}
              max={50}
              value={minEvPct}
              onChange={(e) => onMinEvPctChange(Number(e.target.value))}
              className="w-16 rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono-num text-xs text-white"
            />
          </label>

          <div className="flex rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-xs">
            {(
              [
                { id: 'all', label: 'Tất cả' },
                { id: 'main', label: 'Kèo Chính' },
                { id: 'prop', label: 'Kèo Phụ / Prop' },
              ] as const
            ).map((opt) => (
              <button
                key={opt.id}
                type="button"
                onClick={() => onCategoryChange(opt.id)}
                className={`rounded-md px-2.5 py-1 font-medium transition ${
                  category === opt.id ? 'bg-cyan-500 text-slate-950' : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-1">
            {(['S', 'A', 'B'] as const).map((tier) => {
              const active = tiers.includes(tier);
              return (
                <button
                  key={tier}
                  type="button"
                  onClick={() => onToggleTier(tier)}
                  className={`rounded-md border px-2 py-1 text-xs font-bold transition ${
                    active
                      ? 'border-cyan-400/60 bg-cyan-500/20 text-cyan-200'
                      : 'border-slate-700 bg-slate-900 text-slate-500 hover:text-slate-300'
                  }`}
                >
                  Tier {tier}
                </button>
              );
            })}
          </div>
        </div>

        <div className="flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-950 p-0.5">
          <button
            type="button"
            onClick={() => onViewModeChange('cards')}
            className={`rounded-md p-1.5 transition ${
              viewMode === 'cards' ? 'bg-slate-800 text-cyan-300' : 'text-slate-400 hover:text-white'
            }`}
            title="Dạng thẻ phân tích"
          >
            <LayoutGrid className="h-4 w-4" />
          </button>
          <button
            type="button"
            onClick={() => onViewModeChange('table')}
            className={`rounded-md p-1.5 transition ${
              viewMode === 'table' ? 'bg-slate-800 text-cyan-300' : 'text-slate-400 hover:text-white'
            }`}
            title="Dạng bảng rút gọn"
          >
            <List className="h-4 w-4" />
          </button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-3 border-t border-slate-800/80 pt-2.5">
        <div className="relative min-w-[220px] flex-1 max-w-sm">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
          <input
            type="text"
            value={search}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="Tìm tên đội, kèo, giải đấu..."
            className="w-full rounded-lg border border-slate-700 bg-slate-950 py-1.5 pl-8 pr-7 text-xs text-white placeholder:text-slate-500 focus:border-cyan-400 focus:outline-none"
          />
          {search && (
            <button
              type="button"
              onClick={() => onSearchChange('')}
              aria-label="Xóa từ khóa tìm kiếm"
              className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-500 hover:text-slate-200"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        <label className="flex items-center gap-1.5 text-xs text-slate-300">
          <span className="text-slate-400">Giải đấu:</span>
          <select
            aria-label="Lọc theo giải đấu"
            value={tournament}
            onChange={(e) => onTournamentChange(e.target.value)}
            className="max-w-[200px] rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white focus:border-cyan-400 focus:outline-none"
          >
            <option value="">Tất cả giải đấu</option>
            {tournaments.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </label>

        <label className="flex items-center gap-1.5 text-xs text-slate-300">
          <ArrowUpDown className="h-3.5 w-3.5 text-cyan-400" />
          <span className="text-slate-400">Sắp xếp:</span>
          <select
            aria-label="Sắp xếp tín hiệu"
            value={sortBy}
            onChange={(e) => onSortByChange(e.target.value as SignalSortBy)}
            className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-white focus:border-cyan-400 focus:outline-none"
          >
            <option value="score">Điểm tổng hợp</option>
            <option value="win_prob">Tỉ lệ thắng cao nhất</option>
            <option value="ev_pct">EV cao nhất</option>
            <option value="start_time">Sắp thi đấu</option>
          </select>
        </label>

        <button
          type="button"
          onClick={() => onHideLowDataChange(!hideLowData)}
          className={`flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition ${
            hideLowData
              ? 'border-amber-400/60 bg-amber-500/20 text-amber-200'
              : 'border-slate-700 bg-slate-950 text-slate-400 hover:text-slate-200'
          }`}
        >
          <ShieldOff className="h-3.5 w-3.5" />
          <span>Ẩn dữ liệu mỏng</span>
        </button>
      </div>
    </section>
  );
}
