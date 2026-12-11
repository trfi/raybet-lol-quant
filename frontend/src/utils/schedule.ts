export interface ResumePreset {
  label: string;
  hours: number;
}

export const RESUME_PRESETS: ResumePreset[] = [
  { label: '+1 giờ', hours: 1 },
  { label: '+3 giờ', hours: 3 },
  { label: '+6 giờ', hours: 6 },
];

export const MAX_CUSTOM_RESUME_HOURS = 720;
export const MIN_BEFORE_MATCH_HOURS = 0.25;
export const MAX_BEFORE_MATCH_HOURS = 48;
export const DEFAULT_BEFORE_MATCH_HOURS = 3;
export const MIN_NO_MATCH_PAUSE_HOURS = 0.5;
export const MAX_NO_MATCH_PAUSE_HOURS = 168;
export const DEFAULT_NO_MATCH_PAUSE_HOURS = 12;

export function formatLeadHoursShort(hours: number): string {
  if (!Number.isFinite(hours) || hours <= 0) return '3g';
  if (hours < 1) return `${Math.round(hours * 60)}p`;
  return `${Number(hours.toFixed(2))}g`;
}

export function formatLeadHoursVi(hours: number): string {
  if (!Number.isFinite(hours) || hours <= 0) return '3 giờ';
  if (hours < 1) return `${Math.round(hours * 60)} phút`;
  return `${Number(hours.toFixed(2))} giờ`;
}

function pad2(n: number): string {
  return String(n).padStart(2, '0');
}

function dateToLocalInput(dt: Date): string {
  return `${dt.getFullYear()}-${pad2(dt.getMonth() + 1)}-${pad2(dt.getDate())}T${pad2(dt.getHours())}:${pad2(dt.getMinutes())}`;
}

export function isoToLocalDateTimeInput(iso: string | null | undefined): string {
  if (!iso) return '';
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return '';
  return dateToLocalInput(dt);
}

export function localDateTimeInputToIso(localValue: string): string | null {
  const trimmed = localValue.trim();
  if (!trimmed) return null;
  const dt = new Date(trimmed);
  if (Number.isNaN(dt.getTime())) return null;
  dt.setSeconds(0, 0);
  return dt.toISOString().replace('.000Z', 'Z');
}

export function offsetHoursToDate(hours: number, nowMs: number = Date.now()): Date {
  const targetMs = Math.ceil((nowMs + hours * 3600_000) / 60_000) * 60_000;
  return new Date(targetMs);
}

export function offsetHoursToLocalInput(hours: number, nowMs: number = Date.now()): string {
  return dateToLocalInput(offsetHoursToDate(hours, nowMs));
}

export function offsetHoursToIso(hours: number, nowMs: number = Date.now()): string {
  return offsetHoursToDate(hours, nowMs).toISOString().replace('.000Z', 'Z');
}

export function minLocalDateTimeInput(nowMs: number = Date.now()): string {
  const minMs = Math.ceil((nowMs + 60_000) / 60_000) * 60_000;
  return dateToLocalInput(new Date(minMs));
}
