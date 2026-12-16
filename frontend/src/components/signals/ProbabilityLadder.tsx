import type { SignalItem } from '../../types/api';
import { formatPct } from '../../utils/format';

interface ProbabilityLadderProps {
  signal: Pick<SignalItem, 'implied_prob_devig' | 'stat_prob' | 'jev_prob' | 'llm_prob' | 'win_prob'>;
}

export function ProbabilityLadder({ signal }: ProbabilityLadderProps) {
  const rows = [
    { key: 'book', label: 'Raybet (khử biên)', value: signal.implied_prob_devig },
    { key: 'stat', label: 'Quant', value: signal.stat_prob },
    { key: 'jev', label: 'Gemini Decision 2', value: signal.jev_prob },
    { key: 'llm', label: 'LLM', value: signal.llm_prob },
    { key: 'ens', label: 'Ensemble', value: signal.win_prob },
  ];

  return (
    <div className="grid gap-1.5">
      {rows.map((r) => {
        const pct = r.value != null ? Math.max(0, Math.min(100, r.value * 100)) : 0;
        const ens = r.key === 'ens';
        return (
          <div key={r.key} className={`grid grid-cols-[120px_1fr_54px] items-center gap-2.5 text-[13px] ${ens ? 'font-semibold text-fg' : 'text-muted'}`}>
            <span>{r.label}</span>
            <span className="relative h-2 bg-raise" aria-hidden="true">
              {r.value != null && (
                <i className={`absolute inset-y-0 left-0 transition-[width] duration-300 ${ens ? 'bg-cobalt' : 'bg-line-2'}`} style={{ width: `${pct}%` }} />
              )}
            </span>
            <span className="num text-right font-display text-base font-semibold text-fg">{r.value != null ? formatPct(r.value, 1) : 'N/A'}</span>
          </div>
        );
      })}
    </div>
  );
}
