import { Filter, LayoutGrid, List } from 'lucide-react';

interface SignalsFilterBarProps {
  minWinProb: number;
  minEvPct: number;
  category: 'all' | 'main' | 'prop';
  tiers: string[];
  viewMode: 'cards' | 'table';
  onMinWinProbChange: (val: number) => void;
  onMinEvPctChange: (val: number) => void;
  onCategoryChange: (val: 'all' | 'main' | 'prop') => void;
  onToggleTier: (tier: string) => void;
  onViewModeChange: (val: 'cards' | 'table') => void;
}

export function SignalsFilterBar({
  minWinProb,
  minEvPct,
  category,
  tiers,
  viewMode,
  onMinWinProbChange,
  onMinEvPctChange,
  onCategoryChange,
  onToggleTier,
  onViewModeChange,
}: SignalsFilterBarProps) {
  return (
    <section className="rounded-xl border border-slate-800/90 bg-[#0e1622] p-3.5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex flex-wrap items-center gap-4">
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
              className="w-28 accent-cyan-400"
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
    </section>
  );
}
