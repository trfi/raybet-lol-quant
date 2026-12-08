import type { SignalItem } from '../../types/api';
import { formatPct } from '../../utils/format';

interface ProbabilityBarProps {
  signal: Pick<SignalItem, 'implied_prob_devig' | 'stat_prob' | 'jev_prob' | 'llm_prob' | 'win_prob'>;
}

export function ProbabilityBar({ signal }: ProbabilityBarProps) {
  const rows = [
    { label: 'Raybet Khử Biên', value: signal.implied_prob_devig, bar: 'bg-slate-500', text: 'text-slate-300' },
    { label: 'Quant Thống Kê', value: signal.stat_prob, bar: 'bg-sky-400', text: 'text-sky-300' },
    { label: 'TypeSafe Jev', value: signal.jev_prob, bar: 'bg-violet-400', text: 'text-violet-300' },
    { label: 'LLM Ngữ Cảnh', value: signal.llm_prob, bar: 'bg-amber-400', text: 'text-amber-300' },
    { label: 'Ensemble Tổng', value: signal.win_prob, bar: 'bg-emerald-400', text: 'text-emerald-300 font-bold' },
  ];

  return (
    <div className="space-y-1.5 rounded-lg border border-slate-800/80 bg-[#0a1019] p-2.5">
      <div className="flex items-center justify-between text-[10px] font-semibold uppercase tracking-wider text-slate-400">
        <span>So sánh xác suất mô hình</span>
        <span className="font-mono-num text-emerald-300">Edge +{((signal.win_prob - signal.implied_prob_devig) * 100).toFixed(1)}%</span>
      </div>
      {rows.map((row) => {
        const pct = row.value != null ? Math.max(0, Math.min(100, row.value * 100)) : 0;
        return (
          <div key={row.label} className="grid grid-cols-[105px_1fr_44px] items-center gap-2 text-[11px]">
            <span className="truncate text-slate-400">{row.label}</span>
            <div className="h-2 overflow-hidden rounded-full bg-slate-800/90">
              {row.value != null && (
                <div
                  className={`h-full rounded-full transition-all duration-300 ${row.bar}`}
                  style={{ width: `${pct}%` }}
                />
              )}
            </div>
            <span className={`font-mono-num text-right ${row.text}`}>
              {row.value != null ? formatPct(row.value, 1) : 'N/A'}
            </span>
          </div>
        );
      })}
    </div>
  );
}
