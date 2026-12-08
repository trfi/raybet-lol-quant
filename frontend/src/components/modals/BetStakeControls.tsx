import { formatK } from '../../utils/format';

interface BetStakeControlsProps {
  stakeK: number;
  minStakeK: number;
  maxStakeK: number;
  kellyQuick: number;
  payoutK: number;
  profitK: number;
  onStakeChange: (value: number) => void;
}

export function BetStakeControls({
  stakeK,
  minStakeK,
  maxStakeK,
  kellyQuick,
  payoutK,
  profitK,
  onStakeChange,
}: BetStakeControlsProps) {
  return (
    <>
      <div className="mt-4">
        <div className="flex items-center justify-between text-xs">
          <label className="font-semibold text-slate-200">Tiền cược — VND (K)</label>
          <span className="font-mono-num text-[11px] text-slate-400">
            Min {formatK(minStakeK)} • Max {formatK(maxStakeK)}
          </span>
        </div>

        <div className="mt-1.5 flex items-center gap-2">
          <input
            type="number"
            min={1}
            step={1}
            value={stakeK}
            onChange={(e) => onStakeChange(Math.max(0, Number(e.target.value)))}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono-num text-base font-bold text-white focus:border-cyan-400 focus:outline-none"
          />
          <span className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono-num text-sm font-bold text-amber-300">
            K
          </span>
        </div>

        <div className="mt-2 grid grid-cols-4 gap-2">
          {[
            { label: '34 K', value: 34 },
            { label: '50 K', value: 50 },
            { label: '100 K', value: 100 },
            { label: `Kelly (${kellyQuick}K)`, value: kellyQuick },
          ].map((btn) => (
            <button
              key={btn.label}
              type="button"
              onClick={() => onStakeChange(btn.value)}
              className={`rounded-md border py-1.5 font-mono-num text-xs font-semibold transition ${
                stakeK === btn.value
                  ? 'border-cyan-400 bg-cyan-500/20 text-cyan-200'
                  : 'border-slate-700/80 bg-slate-900 text-slate-300 hover:border-slate-600'
              }`}
            >
              {btn.label}
            </button>
          ))}
        </div>
      </div>

      <div className="mt-3.5 flex items-center justify-between rounded-lg border border-slate-800 bg-slate-950/70 px-3 py-2.5 text-xs">
        <div>
          <div className="text-slate-400">Ước tính nhận về</div>
          <div className="font-mono-num text-sm font-bold text-white">{formatK(payoutK, 2)}</div>
        </div>
        <div className="text-right">
          <div className="text-slate-400">Lợi nhuận ròng dự kiến</div>
          <div className="font-mono-num text-sm font-bold text-emerald-300">+{formatK(profitK, 2)}</div>
        </div>
      </div>
    </>
  );
}
