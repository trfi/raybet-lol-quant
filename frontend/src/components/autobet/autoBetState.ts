import type { AutoBetDecision, AutoBetStatusResponse } from '../../types/api';

export interface AutoBetState {
  text: string;
  alert: boolean;
  running: boolean;
  dot: string;
}

export function autoBetState(ab: AutoBetStatusResponse): AutoBetState {
  if (!ab.enabled) return { text: 'Đang tắt', alert: false, running: false, dot: 'bg-dim' };
  if (ab.active_locks.stop_loss_tripped) return { text: 'Dừng: chạm stop-loss', alert: true, running: false, dot: 'bg-live-text' };
  if (ab.active_locks.daily_cap_reached) return { text: 'Dừng: hết hạn mức', alert: true, running: false, dot: 'bg-live-text' };
  if (ab.paused_reason) return { text: 'Tạm dừng', alert: true, running: false, dot: 'bg-live-text' };
  if (ab.mode === 'live') return { text: 'Đang chạy LIVE', alert: true, running: true, dot: 'bg-live-text' };
  return { text: 'Đang chạy Dry-Run', alert: false, running: true, dot: 'bg-pos' };
}

export const OUTCOME_LABEL: Record<AutoBetDecision['outcome'], string> = {
  placed: 'Đã đặt',
  skipped: 'Bỏ qua',
  blocked: 'Bị chặn',
};

const ANTI_DUPLICATE_LABEL: Record<string, string> = {
  strict_selection_and_market: 'Chặn trùng kèo & cửa đặt',
};

export function formatAntiDuplicate(value: string): string {
  return ANTI_DUPLICATE_LABEL[value.trim()] ?? value;
}
