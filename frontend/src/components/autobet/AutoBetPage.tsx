import { useState } from 'react';
import { api } from '../../api/client';
import { routeHref, type AutoBetTab } from '../../routing';
import type { AutoBetStatusResponse } from '../../types/api';
import { formatK, formatSignedK, signedTextClass } from '../../utils/format';
import { Button } from '../ui/Button';
import { Modal } from '../ui/Modal';
import { SegmentBar } from '../ui/SegmentBar';
import { StateView } from '../ui/StateView';
import { AutoBetSkeleton } from './AutoBetSkeleton';
import { Stat } from '../ui/Stat';
import { autoBetState, formatAntiDuplicate } from './autoBetState';
import { DecisionLog } from './DecisionLog';
import { SkippedAnalysisTab } from './SkippedAnalysisTab';

interface AutoBetPageProps {
  tab: AutoBetTab;
  status: AutoBetStatusResponse | null;
  error: string | null;
  onRefresh: () => void;
}

export function AutoBetPage({ tab, status, error, onRefresh }: AutoBetPageProps) {
  const [running, setRunning] = useState(false);
  const [confirmLive, setConfirmLive] = useState(false);
  const [msg, setMsg] = useState<{ text: string; error: boolean } | null>(null);
  const [decisionsRefreshTick, setDecisionsRefreshTick] = useState(0);

  if (!status) {
    return error ? (
      <StateView kind="error" title="Không tải được trạng thái Auto-Bet" detail={error} onRetry={onRefresh} />
    ) : (
      <AutoBetSkeleton />
    );
  }

  const l = status.active_locks;
  const st = autoBetState(status);
  const live = status.enabled && status.mode === 'live';
  const capRatio = l.daily_max_stake_k > 0 ? l.today_staked_k / l.daily_max_stake_k : 0;
  const lossRoom = l.daily_stop_loss_k + Math.min(0, l.today_realized_pnl_k);

  const run = async () => {
    setConfirmLive(false);
    setRunning(true);
    setMsg(null);
    try {
      const res = await api.runAutoBet();
      setDecisionsRefreshTick((t) => t + 1);
      onRefresh();
      const totalDecisions = res.decisions_total ?? res.recent_decisions.length;
      setMsg({
        text: res.paused_reason
          ? `Auto-Bet đang tạm dừng: ${res.paused_reason}`
          : `Đã chạy xong một lượt, tổng ${totalDecisions} quyết định đã lưu.`,
        error: Boolean(res.paused_reason),
      });
    } catch (err) {
      setMsg({ text: err instanceof Error ? err.message : 'Chạy Auto-Bet thất bại', error: true });
    } finally {
      setRunning(false);
    }
  };

  const timeWindow =
    l.time_window_min_mins != null || l.time_window_max_hours != null
      ? `${l.time_window_min_mins ?? 0} phút đến ${l.time_window_max_hours ?? 'N/A'} giờ trước trận`
      : 'Không giới hạn';
  const locks: [string, string][] = [
    ['Chống trùng', formatAntiDuplicate(l.anti_duplicate)],
    ['Tier được đặt', l.allowed_tiers.length ? l.allowed_tiers.join(', ') : 'Không tier nào'],
    ['Độ tin cậy dữ liệu', l.skip_low_reliability ? `Bỏ kèo dưới ${Math.round(l.min_reliability * 100)}%` : 'Không lọc'],
    ['Cửa sổ thời gian', timeWindow],
    [
      'Kèo tương quan',
      l.correlation_haircut_enabled ? `Giảm stake còn ${Math.round((l.correlation_haircut_factor ?? 1) * 100)}%` : 'Không giảm',
    ],
  ];
  const refreshSignal = `${decisionsRefreshTick}:${status.decisions_total ?? status.recent_decisions.length}:${status.today_auto_bets_count}:${status.recent_decisions[0]?.timestamp ?? ''}`;

  return (
    <div className="grid grid-cols-1 gap-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="m-0 font-display text-[34px] font-extrabold italic leading-none">Auto-Bet</h1>
          <p className={`m-0 mt-1.5 flex items-center gap-2 text-[15px] ${st.alert ? 'text-live-text' : 'text-fg'}`}>
            <i aria-hidden="true" className={`h-2.5 w-2.5 rounded-full ${st.dot}`} />
            {st.text} · ngày {status.today_date_vn}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <a
            href="#/settings/autobet"
            className="inline-flex min-h-11 items-center bg-raise px-4 font-display text-base font-bold transition hover:bg-line-2"
          >
            Chỉnh khóa vốn
          </a>
          <Button variant={live ? 'danger' : 'primary'} disabled={running} onClick={() => (live ? setConfirmLive(true) : run())}>
            {running ? 'Đang chạy...' : live ? 'Chạy ngay (LIVE)' : 'Chạy ngay'}
          </Button>
        </div>
      </header>

      <nav aria-label="Mục con Auto-Bet" className="flex flex-wrap gap-1 border-b border-line">
        <a
          href={routeHref({ page: 'autobet', tab: 'overview' })}
          aria-current={tab === 'overview' ? 'page' : undefined}
          className="inline-flex min-h-10 items-center border-b-2 border-transparent px-3.5 font-display text-[17px] font-bold text-muted no-underline transition hover:text-fg aria-[current=page]:border-cobalt-text aria-[current=page]:text-fg max-md:min-h-11"
        >
          Tổng quan &amp; Quyết định
        </a>
        <a
          href={routeHref({ page: 'autobet', tab: 'skipped' })}
          aria-current={tab === 'skipped' ? 'page' : undefined}
          className="inline-flex min-h-10 items-center border-b-2 border-transparent px-3.5 font-display text-[17px] font-bold text-muted no-underline transition hover:text-fg aria-[current=page]:border-cobalt-text aria-[current=page]:text-fg max-md:min-h-11"
        >
          Phân tích kèo bỏ qua
        </a>
      </nav>

      {status.paused_reason && (
        <p role="alert" className="m-0 border-l-2 border-live-text bg-live-deep px-4 py-3 text-[14px]">
          Đang tạm dừng: {status.paused_reason}
        </p>
      )}
      {msg && (
        <p role="status" className={`m-0 text-[14px] ${msg.error ? 'text-live-text' : 'text-pos'}`}>
          {msg.text}
        </p>
      )}

      {tab === 'skipped' ? (
        <SkippedAnalysisTab refreshSignal={refreshSignal} />
      ) : (
        <>
          <section aria-label="Hôm nay" className="cut-corner-lg grid gap-5 bg-panel p-6 max-md:p-4">
            <dl className="m-0 grid grid-cols-4 gap-5 max-lg:grid-cols-2">
              <div>
                <dt className="text-[13px] text-muted">P&amp;L hôm nay</dt>
                <dd className={`num m-0 font-display text-[44px] font-extrabold leading-none ${signedTextClass(l.today_realized_pnl_k)}`}>
                  {formatSignedK(l.today_realized_pnl_k, 1)}
                </dd>
              </div>
              <Stat label="Lệnh tự động" value={status.today_auto_bets_count} size="lg" />
              <Stat
                label="Còn trước stop-loss"
                value={formatK(Math.max(0, lossRoom))}
                hint={`Ngưỡng −${formatK(l.daily_stop_loss_k)}`}
                size="lg"
                tone={l.stop_loss_tripped ? 'neg' : 'default'}
              />
              <Stat
                label="Hạn mức còn lại"
                value={formatK(l.daily_cap_remaining_k)}
                hint={`Đã dùng ${formatK(l.today_staked_k)} / ${formatK(l.daily_max_stake_k)}`}
                size="lg"
                tone={l.daily_cap_reached ? 'neg' : 'default'}
              />
            </dl>
            <SegmentBar
              segments={20}
              ratio={capRatio}
              label={`Đã dùng ${formatK(l.today_staked_k)} trên ${formatK(l.daily_max_stake_k)} hạn mức ngày`}
              tone={l.daily_cap_reached ? 'neg' : 'fg'}
            />
          </section>

          <section aria-labelledby="ab-locks-h">
            <h2 id="ab-locks-h" className="m-0 mb-3 font-display text-xl font-bold">
              Khóa đang áp dụng
            </h2>
            <dl className="m-0 grid grid-cols-[repeat(auto-fit,minmax(220px,1fr))] gap-1">
              {locks.map(([k, v]) => (
                <div key={k} className="bg-panel px-4 py-3">
                  <dt className="text-[13px] text-muted">{k}</dt>
                  <dd className="m-0 mt-0.5 font-semibold">{v}</dd>
                </div>
              ))}
            </dl>
          </section>

          <DecisionLog refreshSignal={refreshSignal} />
        </>
      )}

      <Modal
        open={confirmLive}
        tone="live"
        title="Chạy Auto-Bet LIVE ngay?"
        onClose={() => setConfirmLive(false)}
        footer={
          <>
            <Button onClick={() => setConfirmLive(false)}>Hủy</Button>
            <Button variant="danger" onClick={run}>
              Chạy LIVE
            </Button>
          </>
        }
      >
        <p className="m-0 text-[14px] text-[#f1d6d6]">
          Auto-Bet đang ở chế độ LIVE. Lượt chạy này có thể đặt lệnh thật trên Raybet, trong giới hạn hạn mức còn{' '}
          <strong className="num text-white">{formatK(l.daily_cap_remaining_k)}</strong> và các khóa ở trên.
        </p>
      </Modal>
    </div>
  );
}
