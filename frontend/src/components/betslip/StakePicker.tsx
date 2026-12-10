import { useId } from 'react';
import { formatK } from '../../utils/format';

interface StakePickerProps {
  stakeK: number;
  quickStakes: number[];
  kellyK: number;
  minK: number;
  maxK: number;
  onChange: (value: number) => void;
}

export function StakePicker({ stakeK, quickStakes, kellyK, minK, maxK, onChange }: StakePickerProps) {
  const inputId = useId();
  const chips = [...quickStakes.map((v) => ({ value: v, label: formatK(v) })), { value: kellyK, label: `Kelly ${formatK(kellyK)}` }];

  return (
    <div className="grid gap-2">
      <div className="flex items-baseline justify-between gap-2">
        <label htmlFor={inputId} className="text-[14px] font-semibold">
          Stake (K)
        </label>
        <span className="num text-[12.5px] text-muted">
          {formatK(minK)} đến {formatK(maxK)}
        </span>
      </div>
      <input
        id={inputId}
        type="number"
        inputMode="numeric"
        min={minK}
        max={maxK}
        step={1}
        value={Number.isFinite(stakeK) ? stakeK : ''}
        onChange={(e) => onChange(Math.max(0, Number(e.target.value)))}
        className="num min-h-11 border border-line-2 bg-panel px-3 font-display text-xl font-bold text-fg"
      />
      <div role="group" aria-label="Stake nhanh" className="grid grid-cols-4 gap-1">
        {chips.map((c, i) => (
          <button
            key={`${c.label}-${i}`}
            type="button"
            aria-pressed={stakeK === c.value}
            onClick={() => onChange(c.value)}
            className="num min-h-11 bg-raise px-1 font-display text-[15px] font-semibold transition hover:bg-line-2 aria-pressed:bg-fg aria-pressed:text-bg"
          >
            {c.label}
          </button>
        ))}
      </div>
    </div>
  );
}
