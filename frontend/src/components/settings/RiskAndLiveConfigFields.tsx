import type { AppConfig } from '../../types/api';
import { FieldGrid, NumberField, SettingsBlock } from './fields';

interface RiskAndLiveConfigFieldsProps {
  config: AppConfig;
  onConfigPatch: (patch: Partial<AppConfig>) => void;
}

type NumericKey = 'bankroll_k' | 'kelly_fraction' | 'max_single_stake_k' | 'min_win_prob' | 'max_odds_drift_pct';

const NUMERIC_FIELDS: { label: string; key: NumericKey; min: number; max: number; step: number }[] = [
  { label: 'Bankroll tính Kelly (K)', key: 'bankroll_k', min: 10, max: 100000, step: 10 },
  { label: 'Hệ số Kelly (0.25 là Quarter Kelly)', key: 'kelly_fraction', min: 0.05, max: 1, step: 0.05 },
  { label: 'Trần stake mỗi đơn (K)', key: 'max_single_stake_k', min: 10, max: 10000, step: 10 },
  { label: 'Win tối thiểu cho signal (0.50 đến 0.90)', key: 'min_win_prob', min: 0.5, max: 0.9, step: 0.01 },
  { label: 'Lệch odds tối đa khi đặt (%)', key: 'max_odds_drift_pct', min: 0.5, max: 15, step: 0.5 },
];

export function RiskAndLiveConfigFields({ config, onConfigPatch }: RiskAndLiveConfigFieldsProps) {
  return (
    <SettingsBlock title="Vốn và LIVE" description="Áp dụng cho cả bet slip và Auto-Bet.">
      <FieldGrid>
        {NUMERIC_FIELDS.map((f) => (
          <NumberField
            key={f.key}
            label={f.label}
            min={f.min}
            max={f.max}
            step={f.step}
            value={config[f.key]}
            onChange={(v) => onConfigPatch({ [f.key]: v })}
          />
        ))}
      </FieldGrid>

      <label className="mt-5 flex min-h-11 items-start gap-3 border-l-2 border-live bg-live-deep px-4 py-3">
        <input
          type="checkbox"
          checked={config.allow_live_execution}
          onChange={(e) => onConfigPatch({ allow_live_execution: e.target.checked })}
          className="mt-0.5 h-5 w-5 shrink-0 accent-live"
        />
        <span>
          <span className="block font-semibold text-white">Cho phép backend gửi lệnh LIVE (tiền thật)</span>
          <span className="mt-0.5 block text-[13px] text-[#f1d6d6]">
            Mặc định tắt. Khi tắt, mọi đơn LIVE từ bet slip hoặc Auto-Bet đều bị backend từ chối. Thay đổi chỉ có hiệu lực sau khi bấm Lưu.
          </span>
        </span>
      </label>
    </SettingsBlock>
  );
}
