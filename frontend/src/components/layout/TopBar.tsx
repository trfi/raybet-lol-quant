import { useEffect, useState } from 'react';
import type { BetMode, PipelineEvent, ProviderHealth, SystemStatusResponse } from '../../types/api';
import { formatCountdown, formatK, formatShortTime, formatUsd } from '../../utils/format';
import { LogOutIcon, MenuIcon, RefreshIcon } from '../ui/icons';

interface TopBarProps {
  status: SystemStatusResponse | null;
  betMode: BetMode;
  pipelineEvent: PipelineEvent | null;
  scanning: boolean;
  aiTotalCostUsd: number | null;
  authRequired: boolean;
  navOpen: boolean;
  onToggleNav: () => void;
  onLogout: () => void;
  onRequestModeSwitch: (nextMode: BetMode) => void;
  onToggleScheduler: () => void;
  onManualScan: () => void;
}

const PROVIDERS: { key: keyof SystemStatusResponse['providers']; label: string }[] = [
  { key: 'raybet', label: 'Raybet' },
  { key: 'lol_stats', label: 'LoL Stats' },
  { key: 'jev', label: 'Jev' },
  { key: 'llm', label: 'LLM' },
];

const STATUS_VI: Record<string, string> = { healthy: 'hoạt động', degraded: 'chậm hoặc lỗi một phần', offline: 'mất kết nối' };

function providerMarkClass(health: ProviderHealth | undefined): string {
  switch (health?.status) {
    case 'healthy':
      return 'bg-fg';
    case 'degraded':
      return 'outline outline-[1.5px] outline-live-text';
    case 'offline':
      return 'bg-live-text';
    default:
      return 'bg-line-2';
  }
}

function useScanCountdown(status: SystemStatusResponse | null, isRunning: boolean): string {
  const enabled = status?.scheduler.enabled ?? false;
  const nextRunAt = status?.scheduler.next_run_at ?? null;
  const serverTime = status?.server_time ?? null;
  const [clock, setClock] = useState({ nowMs: Date.now(), offsetMs: 0 });

  useEffect(() => {
    const now = Date.now();
    const parsed = serverTime ? Date.parse(serverTime) : Number.NaN;
    setClock({ nowMs: now, offsetMs: Number.isFinite(parsed) ? parsed - now : 0 });
  }, [serverTime, nextRunAt]);

  useEffect(() => {
    if (!enabled || isRunning || !nextRunAt) return;
    const id = window.setInterval(() => setClock((prev) => ({ ...prev, nowMs: Date.now() })), 1000);
    return () => window.clearInterval(id);
  }, [enabled, isRunning, nextRunAt]);

  const nextMs = nextRunAt ? Date.parse(nextRunAt) : Number.NaN;
  if (!enabled || isRunning || !Number.isFinite(nextMs)) return '';
  return formatCountdown(Math.max(0, Math.ceil((nextMs - (clock.nowMs + clock.offsetMs)) / 1000)));
}

const cell = 'flex items-center px-4 max-md:px-2.5';

export function TopBar({
  status,
  betMode,
  pipelineEvent,
  scanning,
  aiTotalCostUsd,
  authRequired,
  navOpen,
  onToggleNav,
  onLogout,
  onRequestModeSwitch,
  onToggleScheduler,
  onManualScan,
}: TopBarProps) {
  const isLive = betMode === 'live';
  const schedulerEnabled = status?.scheduler.enabled ?? false;
  const isRunning = scanning || status?.scheduler.running || false;
  const countdown = useScanCountdown(status, isRunning);
  const progress = isRunning && pipelineEvent && pipelineEvent.stage !== 'idle' ? pipelineEvent.progress_pct : null;

  const schedulerTitle = schedulerEnabled
    ? [
        'Bấm để tạm dừng quét tự động',
        status?.scheduler.next_run_at ? `Lần tới ${formatShortTime(status.scheduler.next_run_at)}` : null,
        status?.scheduler.last_run_at ? `Lần cuối ${formatShortTime(status.scheduler.last_run_at)}` : null,
      ]
        .filter(Boolean)
        .join(' · ')
    : 'Bấm để bật quét tự động';

  return (
    <header className="relative flex min-h-[58px] shrink-0 items-stretch border-b border-line bg-bg [&>*+*]:border-l [&>*+*]:border-line">
      <div className={`${cell} lg:hidden`}>
        <button
          type="button"
          onClick={onToggleNav}
          aria-controls="app-nav"
          aria-expanded={navOpen}
          aria-label={navOpen ? 'Đóng menu' : 'Mở menu'}
          className="grid h-11 w-11 place-items-center text-fg hover:bg-panel"
        >
          <MenuIcon size={20} />
        </button>
      </div>

      <ul className={`${cell} m-0 hidden list-none gap-3.5 text-[12.5px] text-muted xl:flex`} aria-label="Trạng thái kết nối">
        {PROVIDERS.map(({ key, label }) => {
          const h = status?.providers[key];
          const detail = h ? `${STATUS_VI[h.status] ?? h.status}${h.message ? `: ${h.message}` : ''}` : 'chưa có dữ liệu';
          return (
            <li key={key} title={`${label}: ${detail}`} className="inline-flex items-center gap-1.5">
              <i aria-hidden="true" className={`h-1.5 w-1.5 rotate-45 ${providerMarkClass(h)}`} />
              <span>{label}</span>
              <span className="sr-only">{detail}</span>
            </li>
          );
        })}
      </ul>

      <div className="flex-1 !border-l-0" />

      <div className={`${cell} gap-3`}>
        <button
          type="button"
          onClick={onToggleScheduler}
          title={schedulerTitle}
          aria-pressed={schedulerEnabled}
          className="hidden min-h-11 flex-col items-start justify-center px-1 text-left leading-tight hover:bg-panel md:flex"
        >
          <span className="text-xs text-muted">{schedulerEnabled ? 'Auto-scan sau' : 'Auto-scan'}</span>
          <span className="num font-display text-[22px] font-bold leading-none">
            {isRunning ? 'Đang quét' : schedulerEnabled ? countdown || '...' : 'Tắt'}
          </span>
        </button>
        <button
          type="button"
          onClick={onManualScan}
          disabled={isRunning}
          className={`slant relative inline-flex min-h-10 items-center gap-1.5 overflow-hidden px-4 font-display text-base font-bold transition disabled:opacity-100 max-md:min-h-11 ${
            isRunning ? 'bg-raise text-fg' : 'bg-fg text-bg hover:bg-[#d8d8e0]'
          }`}
        >
          {progress !== null && (
            <span aria-hidden="true" className="absolute inset-y-0 left-0 bg-cobalt transition-[width]" style={{ width: `${progress}%` }} />
          )}
          <span className="relative inline-flex items-center gap-1.5">
            {isRunning && <RefreshIcon size={15} className="animate-spin" />}
            {isRunning ? `Đang quét${progress !== null ? ` ${progress}%` : ''}` : 'Quét ngay'}
          </span>
        </button>
        <span className="sr-only" aria-live="polite">
          {isRunning && pipelineEvent ? pipelineEvent.message : ''}
        </span>
      </div>

      <div className={`${cell} hidden flex-col !items-end justify-center leading-tight md:flex`}>
        <a href="#/settings/llm" className="text-xs text-muted no-underline hover:text-fg" title="Chi phí AI hôm nay, mở cài đặt LLM">
          Số dư · AI <span className="num">{formatUsd(aiTotalCostUsd ?? 0, 2)}</span>
        </a>
        <span className="num font-display text-xl font-bold">{status ? formatK(status.account.balance_k) : '...'}</span>
      </div>

      <div className={`${cell} gap-1`} role="group" aria-label="Chế độ đặt cược">
        <button
          type="button"
          aria-pressed={!isLive}
          onClick={() => onRequestModeSwitch('dry_run')}
          className="slant min-h-10 bg-panel px-3.5 font-display text-base font-bold text-muted transition hover:text-fg aria-pressed:bg-fg aria-pressed:text-bg max-md:min-h-11 max-md:px-2.5"
        >
          DRY-RUN
        </button>
        <button
          type="button"
          aria-pressed={isLive}
          onClick={() => onRequestModeSwitch('live')}
          className="slant min-h-10 bg-panel px-3.5 font-display text-base font-bold text-muted transition hover:text-fg aria-pressed:bg-live aria-pressed:text-white max-md:min-h-11 max-md:px-2.5"
        >
          LIVE
        </button>
      </div>

      {authRequired && (
        <div className={`${cell} max-md:hidden`}>
          <button
            type="button"
            onClick={onLogout}
            aria-label="Đăng xuất"
            title="Đăng xuất"
            className="grid h-10 w-10 place-items-center text-muted transition hover:bg-panel hover:text-fg"
          >
            <LogOutIcon size={18} />
          </button>
        </div>
      )}
    </header>
  );
}
