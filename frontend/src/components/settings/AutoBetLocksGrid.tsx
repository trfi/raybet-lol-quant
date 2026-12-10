import type { AppConfig, AutoBetStatusResponse } from '../../types/api';
import { formatK, formatSignedK, signedTextClass } from '../../utils/format';
import { Segmented } from '../ui/Segmented';
import { SegmentBar } from '../ui/SegmentBar';
import { CheckRow, FieldGrid, NumberField, SettingsBlock } from './fields';

interface AutoBetLocksGridProps {
  config: AppConfig;
  status: AutoBetStatusResponse | null;
  onChange: (patch: Partial<AppConfig>) => void;
}

type Tier = 'S' | 'A' | 'B';

export function AutoBetLocksGrid({ config, status, onChange }: AutoBetLocksGridProps) {
  const locks = status?.active_locks;
  const staked = locks?.today_staked_k ?? 0;
  const pnl = locks?.today_realized_pnl_k ?? 0;
  const tiers = config.auto_bet_allowed_tiers ?? ['S', 'A'];

  const toggleTier = (t: Tier) => {
    const has = tiers.includes(t);
    if (has && tiers.length === 1) return;
    onChange({ auto_bet_allowed_tiers: has ? tiers.filter((x) => x !== t) : [...tiers, t] });
  };

  return (
    <>
      <SettingsBlock
        title="Khóa 1: Chống trùng"
        description="Luôn bật. Không đặt lại cùng một lựa chọn trong ngày. Không giới hạn số đơn mỗi trận; kèo cùng nhóm thắng thua được giảm stake ở mục Bảo vệ nâng cao."
      >
        <p className="num m-0 text-[14px]">
          Hôm nay ({status?.today_date_vn ?? 'UTC+7'}): <b>{status?.today_auto_bets_count ?? 0}</b> đơn Auto-Bet.
        </p>
      </SettingsBlock>

      <SettingsBlock
        title="Khóa 2: Trần vốn và stop-loss ngày"
        description="Auto-Bet dừng trong ngày khi tổng stake chạm trần hoặc lỗ đã chốt chạm stop-loss."
      >
        <FieldGrid>
          <NumberField
            label="Trần tổng stake mỗi ngày (K)"
            min={0}
            step={10}
            value={config.daily_max_stake_k}
            onChange={(v) => onChange({ daily_max_stake_k: Math.max(0, v) })}
          />
          <NumberField
            label="Stop-loss mỗi ngày (K)"
            min={0}
            step={10}
            value={config.daily_stop_loss_k}
            onChange={(v) => onChange({ daily_stop_loss_k: Math.max(0, v) })}
          />
        </FieldGrid>
        <div className="mt-4 grid gap-3 sm:grid-cols-2">
          <div className="grid gap-1.5">
            <p className="num m-0 flex justify-between text-[13.5px]">
              <span className="text-muted">Đã stake hôm nay</span>
              <span>
                {formatK(staked, 1)} / {formatK(config.daily_max_stake_k)}
              </span>
            </p>
            <SegmentBar
              ratio={config.daily_max_stake_k > 0 ? staked / config.daily_max_stake_k : 0}
              label={`Đã stake ${formatK(staked, 1)} trên trần ${formatK(config.daily_max_stake_k)}`}
              tone={locks?.daily_cap_reached ? 'neg' : 'fg'}
            />
          </div>
          <div className="grid gap-1.5">
            <p className="num m-0 flex justify-between text-[13.5px]">
              <span className="text-muted">Lãi lỗ đã chốt</span>
              <span className={signedTextClass(pnl)}>
                {formatSignedK(pnl, 1)} / −{formatK(config.daily_stop_loss_k)}
              </span>
            </p>
            <SegmentBar
              ratio={config.daily_stop_loss_k > 0 ? Math.max(0, -pnl) / config.daily_stop_loss_k : 0}
              label={`Đã lỗ ${formatK(Math.max(0, -pnl), 1)} trên stop-loss ${formatK(config.daily_stop_loss_k)}`}
              tone="neg"
            />
          </div>
        </div>
        {locks?.stop_loss_tripped && <p className="m-0 mt-3 font-semibold text-live-text">Đã chạm stop-loss, Auto-Bet dừng tới hết ngày.</p>}
      </SettingsBlock>

      <SettingsBlock title="Khóa 3: Chất lượng kèo" description="Chỉ đặt signal thuộc tier đã chọn và vượt các ngưỡng dưới đây.">
        <Segmented
          className="mb-4"
          variant="solid"
          ariaLabel="Tier được Auto-Bet"
          value={tiers}
          onChange={toggleTier}
          options={[
            { value: 'S', label: 'Tier S' },
            { value: 'A', label: 'Tier A' },
            { value: 'B', label: 'Tier B' },
          ]}
        />
        <FieldGrid>
          <NumberField
            label="Win tối thiểu (0.50 đến 0.95)"
            min={0.5}
            max={0.95}
            step={0.01}
            value={config.auto_bet_min_win_prob}
            onChange={(v) => onChange({ auto_bet_min_win_prob: v })}
          />
          <NumberField
            label="EV tối thiểu (%)"
            min={0}
            max={50}
            step={0.5}
            value={config.auto_bet_min_ev_pct}
            onChange={(v) => onChange({ auto_bet_min_ev_pct: v })}
          />
          <NumberField
            label="Độ tin cậy dữ liệu tối thiểu (0 đến 1)"
            min={0}
            max={1}
            step={0.05}
            disabled={!config.auto_bet_skip_low_reliability}
            value={config.auto_bet_min_reliability}
            onChange={(v) => onChange({ auto_bet_min_reliability: v })}
          />
        </FieldGrid>
        <CheckRow
          label="Bỏ qua trận dữ liệu mỏng"
          hint="Dùng ngưỡng độ tin cậy ở trên."
          checked={config.auto_bet_skip_low_reliability}
          onChange={(v) => onChange({ auto_bet_skip_low_reliability: v })}
        />
      </SettingsBlock>
    </>
  );
}
