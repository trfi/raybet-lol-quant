export function formatPct(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) return 'N/A';
  return `${(value * 100).toFixed(digits)}%`;
}

export function formatSignedPct(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) return 'N/A';
  const sign = value > 0 ? '+' : '';
  return `${sign}${value.toFixed(digits)}%`;
}

export function formatClv(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) return 'N/A';
  const sign = value > 0 ? '+' : '';
  return `${sign}${value.toFixed(digits)}%`;
}

export function clvTextClass(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return 'text-slate-400';
  if (value > 0) return 'text-emerald-300';
  if (value < 0) return 'text-rose-400';
  return 'text-slate-300';
}

export function formatPlacedModesLabel(modes?: string[]): string {
  if (!modes || modes.length === 0) return 'Đã vào lệnh';
  const hasLive = modes.includes('live');
  const hasDry = modes.includes('dry_run');
  if (hasLive && hasDry) return 'Đã vào (LIVE • DRY)';
  if (hasLive) return 'Đã vào (LIVE)';
  if (hasDry) return 'Đã vào (DRY)';
  return 'Đã vào lệnh';
}

export function formatK(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '0 K';
  const formatted = value.toLocaleString('vi-VN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
  return `${formatted} K`;
}

export function formatOdds(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return 'N/A';
  return value.toFixed(2);
}

export function formatUsd(value: number | null | undefined, digits = 4): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '$0.0000';
  return `$${value.toFixed(digits)}`;
}

export function formatTokens(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '0';
  return Math.round(value).toLocaleString('en-US');
}

export function formatTimeVi(iso: string | null | undefined): string {
  if (!iso) return 'N/A';
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleString('vi-VN', {
    hour: '2-digit',
    minute: '2-digit',
    day: '2-digit',
    month: '2-digit',
  });
}

export function formatShortTime(iso: string | null | undefined): string {
  if (!iso) return 'N/A';
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit' });
}

export function formatCountdown(totalSeconds: number | null | undefined): string {
  if (totalSeconds === null || totalSeconds === undefined || Number.isNaN(totalSeconds)) return '';
  const sec = Math.max(0, Math.floor(totalSeconds));
  const hrs = Math.floor(sec / 3600);
  const mins = Math.floor((sec % 3600) / 60);
  const secs = sec % 60;
  const mm = String(mins).padStart(2, '0');
  const ss = String(secs).padStart(2, '0');
  return hrs > 0 ? `${hrs}:${mm}:${ss}` : `${mm}:${ss}`;
}

export function tierBadgeClass(tier: string | null | undefined): string {
  switch (tier) {
    case 'S':
      return 'bg-emerald-500/15 text-emerald-300 border-emerald-400/40';
    case 'A':
      return 'bg-cyan-500/15 text-cyan-300 border-cyan-400/40';
    case 'B':
      return 'bg-amber-500/15 text-amber-300 border-amber-400/40';
    default:
      return 'bg-slate-700/40 text-slate-400 border-slate-600/40';
  }
}

export function reliabilityBadgeClass(label: string): string {
  switch (label) {
    case 'high':
      return 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30';
    case 'medium':
      return 'bg-amber-500/10 text-amber-300 border-amber-500/30';
    default:
      return 'bg-rose-500/15 text-rose-300 border-rose-500/35';
  }
}

export function reliabilityLabelVi(label: string): string {
  switch (label) {
    case 'high':
      return 'Độ tin cậy cao';
    case 'medium':
      return 'Dữ liệu trung bình';
    default:
      return 'Dữ liệu mỏng (Cảnh báo)';
  }
}

export function signedTextClass(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return 'text-dim';
  if (value < 0) return 'text-neg';
  if (value > 0) return 'text-fg';
  return 'text-muted';
}

export function tierTextClass(tier: string | null | undefined): string {
  switch (tier) {
    case 'S':
      return 'text-cobalt-text';
    case 'A':
      return 'text-fg';
    default:
      return 'text-dim';
  }
}

export function reliabilityTextClass(label: string): string {
  switch (label) {
    case 'high':
      return 'text-fg';
    case 'medium':
      return 'text-muted';
    default:
      return 'text-live-text';
  }
}

export function formatSignedK(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || Number.isNaN(value)) return 'N/A';
  if (value === 0) return formatK(0, digits);
  return `${value > 0 ? '+' : '−'}${formatK(Math.abs(value), digits)}`;
}

export function formatUntil(iso: string | null | undefined, nowMs: number = Date.now()): string {
  if (!iso) return '';
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return '';
  const mins = Math.round((t - nowMs) / 60000);
  if (mins < 0) return 'đã bắt đầu';
  if (mins < 60) return `còn ${mins}p`;
  const hrs = Math.floor(mins / 60);
  if (hrs >= 48) return `còn ${Math.floor(hrs / 24)} ngày`;
  return `còn ${hrs}g ${String(mins % 60).padStart(2, '0')}p`;
}
