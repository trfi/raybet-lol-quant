import type { AutoBetDecision, AutoBetStatusResponse } from '../../types/api';

export interface AutoBetState {
  text: string;
  alert: boolean;
  running: boolean;
}

export function autoBetState(ab: AutoBetStatusResponse): AutoBetState {
  if (!ab.enabled) return { text: 'Đang tắt', alert: false, running: false };
  if (ab.active_locks.stop_loss_tripped) return { text: 'Dừng: chạm stop-loss', alert: true, running: false };
  if (ab.active_locks.daily_cap_reached) return { text: 'Dừng: hết hạn mức', alert: true, running: false };
  if (ab.paused_reason) return { text: 'Tạm dừng', alert: true, running: false };
  return { text: ab.mode === 'live' ? 'Đang chạy LIVE' : 'Đang chạy Dry-Run', alert: ab.mode === 'live', running: true };
}

export const OUTCOME_LABEL: Record<AutoBetDecision['outcome'], string> = {
  placed: 'Đã đặt',
  skipped: 'Bỏ qua',
  blocked: 'Bị chặn',
};
