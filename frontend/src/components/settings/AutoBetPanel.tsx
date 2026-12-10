import type { AppConfig, AutoBetStatusResponse } from '../../types/api';
import { CheckRow, SettingsBlock } from './fields';

interface AutoBetPanelProps {
  config: AppConfig;
  autoBetStatus: AutoBetStatusResponse | null;
  onConfigPatch: (patch: Partial<AppConfig>) => void;
}

const modeBtn =
  'slant min-h-11 px-5 font-display text-base font-bold transition disabled:opacity-40 aria-pressed:text-white';

export function AutoBetPanel({ config, autoBetStatus, onConfigPatch }: AutoBetPanelProps) {
  const liveLocked = !config.allow_live_execution;
  return (
    <SettingsBlock
      title="Auto-Bet 24/7"
      description="Sau mỗi lượt quét, Auto-Bet chấm các signal qua ba lớp khóa vốn bên dưới rồi tự đặt đơn."
      actions={
        <a href="#/autobet" className="inline-flex min-h-11 items-center text-[14px] font-semibold underline decoration-cobalt-text decoration-2 underline-offset-4">
          Xem trạng thái và nhật ký
        </a>
      }
    >
      {autoBetStatus?.paused_reason && (
        <p role="alert" className="m-0 mb-3 border-l-2 border-live-text pl-3 text-[14px] text-live-text">
          Đang tạm dừng: {autoBetStatus.paused_reason}
        </p>
      )}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <CheckRow
          label="Bật Auto-Bet"
          checked={config.auto_bet_enabled}
          onChange={(v) => onConfigPatch({ auto_bet_enabled: v })}
        />
        <div role="group" aria-label="Chế độ Auto-Bet" className="flex gap-1">
          <button
            type="button"
            aria-pressed={config.auto_bet_mode === 'dry_run'}
            onClick={() => onConfigPatch({ auto_bet_mode: 'dry_run' })}
            className={`${modeBtn} bg-raise text-muted aria-pressed:bg-cobalt`}
          >
            DRY-RUN
          </button>
          <button
            type="button"
            aria-pressed={config.auto_bet_mode === 'live'}
            aria-describedby={liveLocked ? 'ab-live-locked' : undefined}
            disabled={liveLocked}
            onClick={() => onConfigPatch({ auto_bet_mode: 'live' })}
            className={`${modeBtn} bg-raise text-muted aria-pressed:bg-live`}
          >
            LIVE
          </button>
        </div>
      </div>
      {liveLocked && (
        <p id="ab-live-locked" className="m-0 mt-2 text-[13px] text-muted">
          LIVE bị khóa cho tới khi bật "Cho phép backend gửi lệnh LIVE" ở mục Vốn và LIVE bên dưới.
        </p>
      )}
    </SettingsBlock>
  );
}
