import { useId, useState } from 'react';
import { api } from '../../api/client';
import type { AppConfig } from '../../types/api';
import { formatTimeVi, formatUntil } from '../../utils/format';
import {
  DEFAULT_BEFORE_MATCH_HOURS,
  DEFAULT_NO_MATCH_PAUSE_HOURS,
  formatLeadHoursVi,
  isoToLocalDateTimeInput,
  localDateTimeInputToIso,
  MAX_BEFORE_MATCH_HOURS,
  MAX_CUSTOM_RESUME_HOURS,
  MAX_NO_MATCH_PAUSE_HOURS,
  MIN_BEFORE_MATCH_HOURS,
  MIN_NO_MATCH_PAUSE_HOURS,
  minLocalDateTimeInput,
  offsetHoursToIso,
  RESUME_PRESETS,
} from '../../utils/schedule';
import { Button } from '../ui/Button';
import { CheckRow, FieldGrid, inputCls, NoticeLine, NumberField, SettingsBlock, type InlineNotice } from './fields';

interface SystemOpsPanelProps {
  config: AppConfig;
  onConfigPatch: (patch: Partial<AppConfig>) => void;
}

export function SystemOpsPanel({ config, onConfigPatch }: SystemOpsPanelProps) {
  const resumeInputId = useId();
  const customHoursId = useId();
  const [backingUp, setBackingUp] = useState(false);
  const [notice, setNotice] = useState<InlineNotice | null>(null);
  const [customHours, setCustomHours] = useState('');
  const [customError, setCustomError] = useState<string | null>(null);
  const autoSync = config.auto_sync_bankroll ?? false;
  const beforeMatchEnabled = config.scheduler_auto_resume_before_match_enabled ?? false;
  const beforeMatchHours = config.scheduler_auto_resume_before_match_hours ?? DEFAULT_BEFORE_MATCH_HOURS;
  const noMatchPauseEnabled = config.scheduler_auto_pause_no_match_enabled ?? false;
  const noMatchPauseHours = config.scheduler_auto_pause_no_match_hours ?? DEFAULT_NO_MATCH_PAUSE_HOURS;
  const overlapWarning =
    beforeMatchEnabled &&
    noMatchPauseEnabled &&
    Number.isFinite(beforeMatchHours) &&
    Number.isFinite(noMatchPauseHours) &&
    noMatchPauseHours <= beforeMatchHours;
  const resumeAt = config.scheduler_resume_at ?? null;
  const resumeInputValue = isoToLocalDateTimeInput(resumeAt);
  const resumeMs = resumeAt ? Date.parse(resumeAt) : Number.NaN;
  const resumeInPast = Number.isFinite(resumeMs) && resumeMs <= Date.now();
  const customHoursNum = Number(customHours);
  const customActive = Boolean(resumeAt) && customHours.trim() !== '' && Number.isFinite(customHoursNum) && customHoursNum > 0;

  const handleCustomHoursChange = (raw: string) => {
    setCustomHours(raw);
    setCustomError(null);
    const trimmed = raw.trim();
    if (!trimmed) return;
    const hours = Number(trimmed);
    if (!Number.isFinite(hours) || hours <= 0) return;
    if (hours > MAX_CUSTOM_RESUME_HOURS) {
      setCustomError(`Số giờ tùy chỉnh tối đa ${MAX_CUSTOM_RESUME_HOURS} giờ.`);
      return;
    }
    onConfigPatch({
      scheduler_enabled: false,
      scheduler_resume_at: offsetHoursToIso(hours),
    });
  };

  const backupNow = async () => {
    setBackingUp(true);
    setNotice(null);
    try {
      const res = await api.triggerDbBackup();
      setNotice({ ok: true, text: res.message || `Đã sao lưu SQLite (${res.filename || res.backup_path || 'backups/'}).` });
    } catch (err) {
      setNotice({ ok: false, text: err instanceof Error ? err.message : 'Sao lưu SQLite thất bại' });
    } finally {
      setBackingUp(false);
    }
  };

  return (
    <>
      <SettingsBlock title="Lịch quét và vận hành">
        <FieldGrid>
          <NumberField
            label="Chu kỳ auto-scan (phút)"
            min={1}
            max={120}
            step={1}
            value={config.scan_interval_minutes}
            onChange={(v) => onConfigPatch({ scan_interval_minutes: v })}
          />
          <NumberField
            label="Giữ snapshot odds (ngày)"
            hint="Dọn lúc 03:30. Giá mở cửa và giá đóng cửa (CLV) luôn được giữ."
            min={1}
            max={365}
            step={1}
            value={config.snapshot_retention_days ?? 21}
            onChange={(v) => onConfigPatch({ snapshot_retention_days: Math.max(1, Math.round(v)) })}
          />
        </FieldGrid>
        <div className="mt-3">
          <CheckRow
            label="Bật auto-scan định kỳ"
            hint={
              config.scheduler_enabled
                ? 'Tự động quét kèo và phân tích theo chu kỳ phía trên.'
                : resumeAt && !resumeInPast
                  ? `Đang tạm dừng. Tự bật lại và quét ngay lúc ${formatTimeVi(resumeAt)}.`
                  : beforeMatchEnabled
                    ? `Đang tạm dừng. Tự bật lại trước trận ${formatLeadHoursVi(beforeMatchHours)}.`
                    : 'Đang tạm dừng. Có thể hẹn giờ tự bật lại bên dưới.'
            }
            checked={config.scheduler_enabled}
            onChange={(v) => {
              if (v) {
                setCustomHours('');
                setCustomError(null);
                onConfigPatch({ scheduler_enabled: true, scheduler_resume_at: null });
              } else {
                onConfigPatch({ scheduler_enabled: false });
              }
            }}
          />

          <div className="mt-2 border border-line bg-bg p-4 max-md:p-3.5">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0 max-w-2xl">
                <p className="m-0 text-[14.5px] font-medium text-fg">Hẹn giờ tự bật lại auto-scan</p>
                <p className="m-0 mt-0.5 text-[13px] text-muted">
                  {config.scheduler_enabled
                    ? 'Chọn thời điểm bên dưới sẽ tạm dừng auto-scan khi lưu và tự bật lại (kèm quét ngay) lúc tới giờ.'
                    : 'Hệ thống tự bật lại auto-scan và chạy một lượt quét ngay khi tới thời điểm đã hẹn.'}
                </p>
              </div>
              {resumeAt && (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    setCustomHours('');
                    setCustomError(null);
                    onConfigPatch({ scheduler_resume_at: null });
                  }}
                >
                  Xóa hẹn giờ
                </Button>
              )}
            </div>

            <div className="mt-3 flex flex-wrap items-end gap-3">
              <div className="grid min-w-[210px] max-w-xs flex-1 content-start gap-1.5">
                <label htmlFor={resumeInputId} className="text-[13px] text-muted">
                  Thời điểm tự bật lại
                </label>
                <input
                  id={resumeInputId}
                  type="datetime-local"
                  min={minLocalDateTimeInput()}
                  value={resumeInputValue}
                  onChange={(e) => {
                    setCustomHours('');
                    setCustomError(null);
                    const raw = e.target.value;
                    if (!raw) {
                      onConfigPatch({ scheduler_resume_at: null });
                      return;
                    }
                    const iso = localDateTimeInputToIso(raw);
                    if (iso) {
                      onConfigPatch({ scheduler_enabled: false, scheduler_resume_at: iso });
                    }
                  }}
                  className={`num ${inputCls} [color-scheme:dark]`}
                />
              </div>

              <div className="grid grid-cols-2 gap-2 sm:grid-cols-4" role="group" aria-label="Mốc hẹn nhanh">
                {RESUME_PRESETS.map((preset) => (
                  <button
                    key={preset.hours}
                    type="button"
                    onClick={() => {
                      setCustomHours('');
                      setCustomError(null);
                      onConfigPatch({
                        scheduler_enabled: false,
                        scheduler_resume_at: offsetHoursToIso(preset.hours),
                      });
                    }}
                    className="num min-h-11 border border-line-2 bg-panel px-3 text-[13.5px] font-medium text-fg transition hover:border-cobalt-text hover:bg-raise active:bg-line"
                  >
                    {preset.label}
                  </button>
                ))}
                <label
                  htmlFor={customHoursId}
                  className={`flex min-h-11 w-full min-w-[104px] items-center gap-1 border px-2.5 transition focus-within:outline focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-cobalt-text ${
                    customActive
                      ? 'border-cobalt-text bg-raise text-cobalt-text'
                      : 'border-line-2 bg-panel text-fg hover:border-cobalt-text'
                  }`}
                >
                  <span aria-hidden="true" className="shrink-0 text-[13px] text-muted">
                    +
                  </span>
                  <input
                    id={customHoursId}
                    type="number"
                    inputMode="decimal"
                    min={0.25}
                    max={MAX_CUSTOM_RESUME_HOURS}
                    step="any"
                    placeholder="Khác"
                    aria-label="Nhập số giờ tùy chỉnh"
                    value={customHours}
                    onChange={(e) => handleCustomHoursChange(e.target.value)}
                    className="num w-full min-w-0 bg-transparent text-center text-[13.5px] font-medium text-fg placeholder:text-dim focus:outline-none [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
                  />
                  <span className="shrink-0 text-[12.5px] text-muted">giờ</span>
                </label>
              </div>
            </div>

            {customError && (
              <p role="alert" className="m-0 mt-2 text-[13px] text-live-text">
                {customError}
              </p>
            )}

            {resumeAt && Number.isFinite(resumeMs) && (
              <p
                role={resumeInPast ? 'alert' : undefined}
                className={`m-0 mt-2.5 text-[13px] ${resumeInPast ? 'text-live-text' : 'text-cobalt-text'}`}
              >
                {resumeInPast ? (
                  'Thời điểm đã chọn nằm ở quá khứ. Hãy chọn giờ mới ở tương lai trước khi lưu.'
                ) : (
                  <>
                    Sẽ tự bật và quét ngay lúc <strong className="num">{formatTimeVi(resumeAt)}</strong> (
                    {formatUntil(resumeAt)}).
                  </>
                )}
              </p>
            )}

            <div className="mt-4 grid grid-cols-1 gap-5 border-t border-line pt-3 md:grid-cols-2">
              <div className="grid content-start gap-2">
                <CheckRow
                  label="Tự bật lại khi có trận sắp diễn ra"
                  hint="Khi đang tạm dừng, kiểm tra danh sách trận LOL công khai mỗi 5 phút (không tốn AI) và tự bật lại kèm quét ngay. Bỏ qua showmatch và kèo chung cuộc."
                  checked={beforeMatchEnabled}
                  onChange={(v) => onConfigPatch({ scheduler_auto_resume_before_match_enabled: v })}
                />
                <NumberField
                  label="Bật trước giờ đấu (giờ)"
                  hint="Mặc định 3 giờ (0.25 đến 48 giờ). Dùng chung được với hẹn giờ cố định."
                  min={MIN_BEFORE_MATCH_HOURS}
                  max={MAX_BEFORE_MATCH_HOURS}
                  step={0.5}
                  disabled={!beforeMatchEnabled}
                  value={beforeMatchHours}
                  onChange={(v) => onConfigPatch({ scheduler_auto_resume_before_match_hours: v })}
                />
              </div>

              <div className="grid content-start gap-2">
                <CheckRow
                  label="Tự tắt khi không có trận sắp diễn ra"
                  hint="Sau mỗi lượt quét định kỳ thành công, tự tạm dừng auto-scan nếu không có trận LOL chuyên nghiệp nào trong khoảng giờ tới."
                  checked={noMatchPauseEnabled}
                  onChange={(v) => onConfigPatch({ scheduler_auto_pause_no_match_enabled: v })}
                />
                <NumberField
                  label="Tắt nếu trống lịch trong (giờ)"
                  hint="Mặc định 12 giờ (0.5 đến 168 giờ). Không tự tắt khi Raybet lỗi hoặc khi bấm Quét ngay."
                  min={MIN_NO_MATCH_PAUSE_HOURS}
                  max={MAX_NO_MATCH_PAUSE_HOURS}
                  step={1}
                  disabled={!noMatchPauseEnabled}
                  value={noMatchPauseHours}
                  onChange={(v) => onConfigPatch({ scheduler_auto_pause_no_match_hours: v })}
                />
              </div>
            </div>

            {overlapWarning && (
              <p role="alert" className="m-0 mt-3 text-[13px] text-live-text">
                Ngưỡng tự tắt ({formatLeadHoursVi(noMatchPauseHours)}) nên lớn hơn ngưỡng tự bật (
                {formatLeadHoursVi(beforeMatchHours)}) để tránh bật tắt lặp lại. Hệ thống sẽ tự giữ ngưỡng tắt tối thiểu bằng ngưỡng bật.
              </p>
            )}
          </div>
        </div>

        <div className="mt-3">
          <CheckRow
            label="Nghe tất toán tức thì qua WebSocket Raybet (SocketCluster)"
            hint="Nhận guess.win và guess.refund để cập nhật P&L và stop-loss ngay."
            checked={config.socketcluster_enabled ?? false}
            onChange={(v) => onConfigPatch({ socketcluster_enabled: v })}
          />
        </div>
      </SettingsBlock>

      <SettingsBlock title="Đồng bộ bankroll" description="Cập nhật bankroll tính Kelly theo số dư thật trên Raybet, kẹp trong khoảng sàn và trần.">
        <CheckRow label="Tự đồng bộ bankroll" checked={autoSync} onChange={(v) => onConfigPatch({ auto_sync_bankroll: v })} />
        <div className="mt-2">
          <FieldGrid>
            <NumberField
              label="Sàn (K)"
              min={10}
              step={10}
              disabled={!autoSync}
              value={config.bankroll_min_floor_k ?? 50}
              onChange={(v) => onConfigPatch({ bankroll_min_floor_k: Math.max(10, v) })}
            />
            <NumberField
              label="Trần (K)"
              min={10}
              step={50}
              disabled={!autoSync}
              value={config.bankroll_max_cap_k ?? 2000}
              onChange={(v) => onConfigPatch({ bankroll_max_cap_k: Math.max(10, v) })}
            />
          </FieldGrid>
        </div>
      </SettingsBlock>

      <SettingsBlock
        title="Sao lưu trên máy chủ"
        description="Tạo bản sao SQLite trong thư mục backups/ của máy chủ."
        actions={
          <Button variant="outline" size="sm" disabled={backingUp} onClick={backupNow}>
            {backingUp ? 'Đang sao lưu...' : 'Sao lưu ngay'}
          </Button>
        }
      >
        <NoticeLine notice={notice} />
      </SettingsBlock>
    </>
  );
}
