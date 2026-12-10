import type { AppConfig } from '../../types/api';
import { CheckRow, FieldGrid, NumberField, SettingsBlock } from './fields';

interface AutoBetAdvancedGuardsProps {
  config: AppConfig;
  onChange: (patch: Partial<AppConfig>) => void;
}

export function AutoBetAdvancedGuards({ config, onChange }: AutoBetAdvancedGuardsProps) {
  const haircutEnabled = config.correlation_haircut_enabled ?? true;
  const steamBlock = config.steam_block_adverse_autobet ?? true;

  return (
    <SettingsBlock title="Bảo vệ nâng cao" description="Các lớp lọc thêm cho Auto-Bet. Đặt 0 ở cửa sổ thời gian để bỏ giới hạn.">
      <div className="grid gap-6">
        <div>
          <CheckRow
            label="Giảm stake kèo tương quan"
            hint="Khi đã có đơn cùng nhóm thắng thua trong trận, các đơn sau nhân stake với hệ số này."
            checked={haircutEnabled}
            onChange={(v) => onChange({ correlation_haircut_enabled: v })}
          />
          <div className="mt-2 max-w-[240px]">
            <NumberField
              label="Hệ số giảm (0.20 đến 1.00)"
              min={0.2}
              max={1}
              step={0.05}
              disabled={!haircutEnabled}
              value={config.correlation_haircut_factor ?? 0.7}
              onChange={(v) => onChange({ correlation_haircut_factor: Math.min(1, Math.max(0.2, v)) })}
            />
          </div>
        </div>

        <div>
          <h3 className="m-0 mb-2 text-[15px] font-semibold">Cửa sổ thời gian trước trận</h3>
          <FieldGrid>
            <NumberField
              label="Sớm nhất (phút trước trận)"
              min={0}
              max={1440}
              step={5}
              value={config.auto_bet_min_mins_before_start ?? 0}
              onChange={(v) => onChange({ auto_bet_min_mins_before_start: Math.max(0, Math.round(v)) })}
            />
            <NumberField
              label="Muộn nhất (giờ trước trận)"
              min={0}
              max={168}
              step={0.5}
              value={config.auto_bet_max_hours_before_start ?? 0}
              onChange={(v) => onChange({ auto_bet_max_hours_before_start: Math.max(0, v) })}
            />
          </FieldGrid>
        </div>

        <div>
          <CheckRow
            label="Chặn khi odds chạy mạnh ngược dự báo (steam move)"
            checked={steamBlock}
            onChange={(v) => onChange({ steam_block_adverse_autobet: v })}
          />
          <div className="mt-2">
            <FieldGrid>
              <NumberField
                label="Ngưỡng biến động (%)"
                min={1}
                max={30}
                step={0.5}
                disabled={!steamBlock}
                value={config.steam_move_threshold_pct ?? 5}
                onChange={(v) => onChange({ steam_move_threshold_pct: Math.max(0.5, v) })}
              />
              <NumberField
                label="Trong khoảng (phút)"
                min={5}
                max={180}
                step={5}
                disabled={!steamBlock}
                value={config.steam_move_window_min ?? 30}
                onChange={(v) => onChange({ steam_move_window_min: Math.max(5, Math.round(v)) })}
              />
            </FieldGrid>
          </div>
        </div>
      </div>
    </SettingsBlock>
  );
}
