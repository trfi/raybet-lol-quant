import type { AppConfig } from '../../types/api';

interface RiskAndLiveConfigFieldsProps {
  config: AppConfig;
  onConfigPatch: (patch: Partial<AppConfig>) => void;
}

const NUMERIC_FIELDS: {
  label: string;
  key: keyof AppConfig;
  min: number;
  max: number;
  step: number;
}[] = [
  { label: 'Chu kỳ Auto-Scan (phút)', key: 'scan_interval_minutes', min: 1, max: 120, step: 1 },
  { label: 'Bankroll tính Kelly — VND (K)', key: 'bankroll_k', min: 10, max: 100000, step: 10 },
  { label: 'Hệ số Kelly (0.25 = Quarter Kelly)', key: 'kelly_fraction', min: 0.05, max: 1, step: 0.05 },
  { label: 'Trần cược tối đa / đơn — VND (K)', key: 'max_single_stake_k', min: 10, max: 10000, step: 10 },
  { label: 'Ngưỡng Winrate mặc định (0.50–0.90)', key: 'min_win_prob', min: 0.5, max: 0.9, step: 0.01 },
  { label: 'Sai lệch Odds tối đa cho phép (%)', key: 'max_odds_drift_pct', min: 0.5, max: 15, step: 0.5 },
];

export function RiskAndLiveConfigFields({ config, onConfigPatch }: RiskAndLiveConfigFieldsProps) {
  return (
    <>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        {NUMERIC_FIELDS.map((field) => (
          <label key={field.key} className="block space-y-1 text-xs">
            <span className="text-slate-400">{field.label}</span>
            <input
              type="number"
              min={field.min}
              max={field.max}
              step={field.step}
              value={config[field.key] as number}
              onChange={(e) => onConfigPatch({ [field.key]: Number(e.target.value) })}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono-num text-white"
            />
          </label>
        ))}
      </div>

      <div className="rounded-lg border border-rose-500/35 bg-rose-950/20 p-3">
        <label className="flex items-start gap-2.5 text-xs">
          <input
            type="checkbox"
            checked={config.allow_live_execution}
            onChange={(e) => onConfigPatch({ allow_live_execution: e.target.checked })}
            className="mt-0.5 accent-rose-500"
          />
          <div>
            <div className="font-bold text-rose-200">Cho phép Backend thực thi lệnh LIVE (Tiền Thật)</div>
            <p className="mt-0.5 text-[11px] text-rose-200/75">
              Mặc định TẮT để bảo vệ tài khoản. Chỉ bật khi bạn thực sự muốn gửi đơn thật từ hộp thoại xác nhận LIVE
              hoặc Auto-Bet LIVE.
            </p>
          </div>
        </label>
      </div>
    </>
  );
}
