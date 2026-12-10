import type { AutoBetStatusResponse } from '../../types/api';
import { formatK, formatSignedK, signedTextClass } from '../../utils/format';
import { SegmentBar } from '../ui/SegmentBar';

interface AutoBetSummaryProps {
  status: AutoBetStatusResponse | null;
}

function stateLabel(ab: AutoBetStatusResponse): { text: string; alert: boolean } {
  if (!ab.enabled) return { text: 'Đang tắt', alert: false };
  if (ab.active_locks.stop_loss_tripped) return { text: 'Dừng: chạm stop-loss', alert: true };
  if (ab.active_locks.daily_cap_reached) return { text: 'Dừng: hết hạn mức', alert: true };
  if (ab.paused_reason) return { text: 'Tạm dừng', alert: true };
  return { text: ab.mode === 'live' ? 'Đang chạy LIVE' : 'Đang chạy Dry-Run', alert: ab.mode === 'live' };
}

export function AutoBetSummary({ status }: AutoBetSummaryProps) {
  if (!status) {
    return (
      <section aria-label="Auto-Bet" className="cut-corner mx-3 bg-panel p-3.5 text-[13px] text-muted">
        Đang tải trạng thái Auto-Bet...
      </section>
    );
  }
  const l = status.active_locks;
  const st = stateLabel(status);
  const capRatio = l.daily_max_stake_k > 0 ? l.today_staked_k / l.daily_max_stake_k : 0;

  return (
    <section aria-labelledby="ab-summary-h" className="cut-corner mx-3 grid gap-2.5 bg-panel p-3.5">
      <div className="flex items-center justify-between gap-2">
        <h2 id="ab-summary-h" className="m-0 font-display text-lg font-bold">
          Auto-Bet
        </h2>
        <span className={`inline-flex items-center gap-1.5 text-[12.5px] ${st.alert ? 'text-live-text' : 'text-fg'}`}>
          <i
            aria-hidden="true"
            className={`h-2 w-2 rounded-full ${!status.enabled ? 'bg-dim' : st.alert ? 'bg-live-text' : 'bg-cobalt-text'}`}
          />
          {st.text}
        </span>
      </div>
      <div>
        <div className={`num font-display text-[30px] font-extrabold leading-none ${signedTextClass(l.today_realized_pnl_k)}`}>
          {formatSignedK(l.today_realized_pnl_k, 1)}
        </div>
        <p className="m-0 mt-1 text-[12.5px] text-muted">
          Hôm nay · {status.today_auto_bets_count} lệnh · stop-loss −{formatK(l.daily_stop_loss_k)}
        </p>
      </div>
      <div className="grid gap-1">
        <SegmentBar
          ratio={capRatio}
          label={`Đã dùng ${formatK(l.today_staked_k)} trên ${formatK(l.daily_max_stake_k)} hạn mức ngày`}
          tone={l.daily_cap_reached ? 'neg' : 'fg'}
        />
        <span className="num text-[12.5px] text-muted">
          Hạn mức {formatK(l.today_staked_k)} / {formatK(l.daily_max_stake_k)}
        </span>
      </div>
      <a href="#/autobet" className="text-[13.5px] font-semibold text-fg underline-offset-4 hover:underline">
        Mở Auto-Bet
      </a>
    </section>
  );
}
