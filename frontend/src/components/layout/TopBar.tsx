import { useEffect, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Bot,
  Coins,
  Cpu,
  Database,
  KeyRound,
  LogOut,
  Play,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Wallet,
} from 'lucide-react';
import type { AutoBetStatusResponse, BetMode, PipelineEvent, ProviderHealth, SystemStatusResponse } from '../../types/api';
import { formatCountdown, formatK, formatShortTime, formatUsd } from '../../utils/format';

interface TopBarProps {
  status: SystemStatusResponse | null;
  autoBetStatus: AutoBetStatusResponse | null;
  betMode: BetMode;
  pipelineEvent: PipelineEvent | null;
  scanning: boolean;
  aiTotalCostUsd: number | null;
  authRequired: boolean;
  onOpenAiUsage: () => void;
  onOpenAutoBet: () => void;
  onOpenSessionUpdater: () => void;
  onLogout: () => void;
  onRequestModeSwitch: (nextMode: BetMode) => void;
  onToggleScheduler: () => void;
  onManualScan: () => void;
}

const PROVIDER_META: { key: keyof SystemStatusResponse['providers']; label: string; icon: typeof Activity }[] = [
  { key: 'raybet', label: 'Raybet', icon: Activity },
  { key: 'lol_stats', label: 'LoL Stats', icon: Database },
  { key: 'jev', label: 'Jev', icon: Cpu },
  { key: 'llm', label: 'LLM', icon: Sparkles },
];

function providerDotClass(health: ProviderHealth | undefined): string {
  switch (health?.status) {
    case 'healthy':
      return 'bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,0.75)]';
    case 'degraded':
      return 'bg-amber-400 shadow-[0_0_8px_rgba(251,191,36,0.75)]';
    case 'offline':
      return 'bg-rose-500 shadow-[0_0_8px_rgba(244,63,94,0.75)]';
    default:
      return 'bg-slate-500';
  }
}

function autoBetBadge(ab: AutoBetStatusResponse | null): { label: string; cls: string } {
  if (!ab || !ab.enabled) {
    return { label: 'AUTO: TẮT', cls: 'border-slate-700 bg-slate-900 text-slate-400 hover:border-slate-600' };
  }
  if (ab.active_locks.stop_loss_tripped) {
    return { label: 'STOP-LOSS DỪNG', cls: 'border-rose-500/70 bg-rose-600/25 text-rose-200 hover:bg-rose-600/35' };
  }
  if (ab.mode === 'live') {
    return { label: 'AUTO: LIVE', cls: 'border-rose-500/60 bg-rose-950/60 text-rose-200 hover:bg-rose-900/60' };
  }
  return { label: 'AUTO: DRY-RUN', cls: 'border-emerald-500/50 bg-emerald-950/50 text-emerald-300 hover:bg-emerald-900/50' };
}

export function TopBar({
  status,
  autoBetStatus,
  betMode,
  pipelineEvent,
  scanning,
  aiTotalCostUsd,
  authRequired,
  onOpenAiUsage,
  onOpenAutoBet,
  onOpenSessionUpdater,
  onLogout,
  onRequestModeSwitch,
  onToggleScheduler,
  onManualScan,
}: TopBarProps) {
  const isLive = betMode === 'live';
  const schedulerEnabled = status?.scheduler.enabled ?? false;
  const isRunning = scanning || status?.scheduler.running || false;
  const sessionExpired = status !== null && status.account.session_valid === false;
  const abPill = autoBetBadge(autoBetStatus);

  const nextRunAt = status?.scheduler.next_run_at ?? null;
  const serverTime = status?.server_time ?? null;
  const [clockSync, setClockSync] = useState<{ nowMs: number; offsetMs: number }>({ nowMs: Date.now(), offsetMs: 0 });

  useEffect(() => {
    const now = Date.now();
    const parsedServer = serverTime ? Date.parse(serverTime) : Number.NaN;
    setClockSync({
      nowMs: now,
      offsetMs: Number.isFinite(parsedServer) ? parsedServer - now : 0,
    });
  }, [serverTime, nextRunAt]);

  useEffect(() => {
    if (!schedulerEnabled || isRunning || !nextRunAt) return;
    const id = window.setInterval(() => {
      setClockSync((prev) => ({ ...prev, nowMs: Date.now() }));
    }, 1000);
    return () => window.clearInterval(id);
  }, [schedulerEnabled, isRunning, nextRunAt]);

  const nextRunMs = nextRunAt ? Date.parse(nextRunAt) : Number.NaN;
  const remainingSec =
    schedulerEnabled && !isRunning && Number.isFinite(nextRunMs)
      ? Math.max(0, Math.ceil((nextRunMs - (clockSync.nowMs + clockSync.offsetMs)) / 1000))
      : null;
  const countdownText = remainingSec !== null ? formatCountdown(remainingSec) : '';
  const scanTooltip = schedulerEnabled
    ? [
        'Bật/tắt tự động quét kèo theo lịch',
        nextRunAt ? `Lần tới: ${formatShortTime(nextRunAt)}${countdownText ? ` (còn ${countdownText})` : ''}` : null,
        status?.scheduler.last_run_at ? `Lần cuối: ${formatShortTime(status.scheduler.last_run_at)}` : null,
      ]
        .filter(Boolean)
        .join(' • ')
    : 'Bật/tắt tự động quét kèo theo lịch (đang tắt)';

  return (
    <header
      className={`sticky top-0 z-30 border-b backdrop-blur-md transition-colors ${
        isLive
          ? 'border-rose-500/50 bg-[#140b10]/95 shadow-[0_4px_24px_rgba(244,63,94,0.16)]'
          : 'border-slate-800/90 bg-[#0b121c]/95'
      }`}
    >
      <div className="mx-auto flex max-w-[1640px] flex-wrap items-center justify-between gap-2 px-4 py-2 xl:flex-nowrap">
        <div className="flex min-w-0 items-center gap-2.5">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-cyan-400 to-teal-600 font-black text-slate-950 shadow-lg shadow-cyan-500/20">
            RB
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-1.5">
              <span className="truncate text-sm font-bold tracking-wide text-slate-100">RAYBET QUANT DESK</span>
              <span className="hidden shrink-0 rounded bg-cyan-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-cyan-300 2xl:inline">
                LOL Pre-Match
              </span>
            </div>
            <p className="max-w-[260px] truncate text-[11px] text-slate-400">
              {pipelineEvent?.stage && pipelineEvent.stage !== 'idle'
                ? `${pipelineEvent.message} (${pipelineEvent.progress_pct}%)`
                : status?.scheduler.last_run_summary || 'Chờ kết nối backend FastAPI...'}
            </p>
          </div>
        </div>

        <div className="hidden shrink-0 items-center gap-1 2xl:flex">
          {PROVIDER_META.map(({ key, label, icon: Icon }) => {
            const health = status?.providers[key];
            return (
              <div
                key={key}
                title={health ? `${label}: ${health.status} — ${health.message}` : `${label}: chưa kết nối`}
                className="flex items-center gap-1 rounded-full border border-slate-800 bg-slate-900/80 px-2 py-1 text-[11px] text-slate-300"
              >
                <span className={`h-1.5 w-1.5 rounded-full ${providerDotClass(health)}`} />
                <Icon className="h-3 w-3 text-slate-400" />
                <span className="font-medium">{label}</span>
              </div>
            );
          })}
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={onOpenAutoBet}
            title="Mở cấu hình Auto-Bet 24/7 & 3 khóa an toàn vốn"
            className={`flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-[11px] font-bold transition ${abPill.cls}`}
          >
            <Bot className="h-3.5 w-3.5" />
            <span>{abPill.label}</span>
          </button>

          <button
            type="button"
            onClick={onOpenAiUsage}
            title="Xem chi tiết Token & Chi phí AI (LLM + Jev)"
            className="flex items-center gap-1 rounded-lg border border-amber-500/30 bg-amber-950/25 px-2 py-1.5 text-[11px] font-semibold text-amber-200 transition hover:bg-amber-950/45"
          >
            <Coins className="h-3.5 w-3.5 text-amber-400" />
            <span className="font-mono-num">AI: {formatUsd(aiTotalCostUsd ?? 0, 4)}</span>
          </button>

          <div className="flex items-center gap-1.5 rounded-lg border border-slate-800 bg-slate-900/90 px-2.5 py-1">
            <Wallet className="h-3.5 w-3.5 text-amber-400" />
            <div className="leading-tight">
              <div className="text-[10px] font-medium text-slate-400">{status?.account.username ?? 'truongfiu'}</div>
              <div className="font-mono-num text-xs font-bold text-amber-300">
                {formatK(status?.account.balance_k ?? 0)}
              </div>
            </div>
          </div>

          <button
            type="button"
            onClick={onToggleScheduler}
            className={`flex items-center gap-1 rounded-lg border px-2 py-1.5 text-[11px] font-medium transition ${
              schedulerEnabled
                ? 'border-cyan-500/40 bg-cyan-500/10 text-cyan-200 hover:bg-cyan-500/20'
                : 'border-slate-700 bg-slate-900 text-slate-400 hover:border-slate-600'
            }`}
            title={scanTooltip}
          >
            <span
              className={`h-1.5 w-1.5 rounded-full ${schedulerEnabled ? 'animate-pulse bg-cyan-400' : 'bg-slate-600'}`}
            />
            <span>Scan {schedulerEnabled ? `${status?.scheduler.interval_minutes ?? 5}p` : 'Tắt'}</span>
            {countdownText && (
              <>
                <span className="text-cyan-400/50">•</span>
                <span className="font-mono-num text-cyan-100">{countdownText}</span>
              </>
            )}
          </button>

          <button
            type="button"
            onClick={onManualScan}
            disabled={isRunning}
            className="flex items-center gap-1 rounded-lg bg-cyan-500 px-2.5 py-1.5 text-[11px] font-semibold text-slate-950 shadow-sm shadow-cyan-500/30 transition hover:bg-cyan-400 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {isRunning ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
            <span>{isRunning ? 'Đang quét...' : 'Quét Ngay'}</span>
          </button>

          <div
            className={`flex items-center rounded-lg border p-0.5 ${
              isLive ? 'border-rose-500/70 bg-rose-950/60' : 'border-emerald-500/40 bg-emerald-950/40'
            }`}
          >
            <button
              type="button"
              onClick={() => onRequestModeSwitch('dry_run')}
              className={`flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-bold transition ${
                !isLive ? 'bg-emerald-500 text-slate-950 shadow-sm' : 'text-slate-300 hover:text-white'
              }`}
            >
              <ShieldCheck className="h-3 w-3" />
              <span>DRY-RUN</span>
            </button>
            <button
              type="button"
              onClick={() => onRequestModeSwitch('live')}
              className={`flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-bold transition ${
                isLive ? 'bg-rose-500 text-white shadow-sm' : 'text-rose-300/80 hover:text-rose-200'
              }`}
            >
              <ShieldAlert className="h-3 w-3" />
              <span>LIVE</span>
            </button>
          </div>

          {authRequired && (
            <button
              type="button"
              onClick={onLogout}
              title="Đăng xuất phiên quản trị"
              className="rounded-lg border border-slate-700 bg-slate-900 p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
            >
              <LogOut className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>

      {sessionExpired && (
        <div className="flex flex-wrap items-center justify-center gap-3 border-t border-rose-500/60 bg-rose-700/30 px-4 py-1.5 text-xs font-semibold text-rose-100">
          <div className="flex items-center gap-1.5">
            <AlertTriangle className="h-4 w-4 text-rose-300" />
            <span>
              PHIÊN RAYBET ĐÃ HẾT HẠN HOẶC CẦN XÁC THỰC LẠI — Hệ thống tạm dừng quét/đặt lệnh thật cho tới khi cập nhật
              token mới.
            </span>
          </div>
          <button
            type="button"
            onClick={onOpenSessionUpdater}
            className="inline-flex items-center gap-1 rounded-md bg-rose-500 px-2.5 py-1 text-[11px] font-bold text-white hover:bg-rose-400"
          >
            <KeyRound className="h-3.5 w-3.5" />
            <span>Cập Nhật Token Ngay</span>
          </button>
        </div>
      )}

      {isLive && (
        <div className="flex items-center justify-center gap-2 border-t border-rose-500/40 bg-rose-600/20 px-4 py-1 text-xs font-semibold text-rose-200">
          <AlertTriangle className="h-3.5 w-3.5 text-rose-400" />
          <span>
            CẢNH BÁO: CHẾ ĐỘ ĐẶT CƯỢC THẬT (LIVE) ĐANG BẬT — Mọi đơn xác nhận sẽ gửi lệnh thật lên Raybet và trừ số dư
            VND (K).
          </span>
        </div>
      )}
    </header>
  );
}
