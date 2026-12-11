import { useEffect, useId, useState } from 'react';
import type { ConfigPatch, SchedulerStatus } from '../../types/api';
import { formatShortTime, formatTimeVi, formatUntil } from '../../utils/format';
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
  offsetHoursToLocalInput,
  RESUME_PRESETS,
} from '../../utils/schedule';
import { inputCls } from '../settings/fields';
import { Button } from '../ui/Button';
import { Modal } from '../ui/Modal';

interface AutoScanModalProps {
  open: boolean;
  scheduler: SchedulerStatus | null;
  busy: boolean;
  onClose: () => void;
  onUpdate: (patch: ConfigPatch, toastMsg: string) => Promise<void>;
}

export function AutoScanModal({ open, scheduler, busy, onClose, onUpdate }: AutoScanModalProps) {
  const inputId = useId();
  const customHoursId = useId();
  const beforeMatchHoursId = useId();
  const noMatchPauseHoursId = useId();
  const [dateTimeValue, setDateTimeValue] = useState('');
  const [activePreset, setActivePreset] = useState<number | null>(null);
  const [customHours, setCustomHours] = useState('');
  const [beforeMatchEnabled, setBeforeMatchEnabled] = useState(false);
  const [beforeMatchHoursInput, setBeforeMatchHoursInput] = useState(String(DEFAULT_BEFORE_MATCH_HOURS));
  const [noMatchPauseEnabled, setNoMatchPauseEnabled] = useState(false);
  const [noMatchPauseHoursInput, setNoMatchPauseHoursInput] = useState(String(DEFAULT_NO_MATCH_PAUSE_HOURS));
  const [error, setError] = useState<string | null>(null);

  const isEnabled = scheduler?.enabled ?? false;
  const activeResumeAt = scheduler?.resume_at ?? null;
  const savedBeforeMatchEnabled = Boolean(scheduler?.auto_resume_before_match_enabled);
  const savedBeforeMatchHours = scheduler?.auto_resume_before_match_hours ?? DEFAULT_BEFORE_MATCH_HOURS;
  const savedNoMatchPauseEnabled = Boolean(scheduler?.auto_pause_no_match_enabled);
  const savedNoMatchPauseHours = scheduler?.auto_pause_no_match_hours ?? DEFAULT_NO_MATCH_PAUSE_HOURS;
  const nextUpcomingLabel = scheduler?.next_upcoming_match_label ?? null;
  const nextUpcomingAt = scheduler?.next_upcoming_match_at ?? null;

  useEffect(() => {
    if (!open) return;
    setDateTimeValue(isoToLocalDateTimeInput(activeResumeAt));
    setActivePreset(null);
    setCustomHours('');
    setBeforeMatchEnabled(savedBeforeMatchEnabled);
    setBeforeMatchHoursInput(String(savedBeforeMatchHours));
    setNoMatchPauseEnabled(savedNoMatchPauseEnabled);
    setNoMatchPauseHoursInput(String(savedNoMatchPauseHours));
    setError(null);
  }, [
    open,
    activeResumeAt,
    savedBeforeMatchEnabled,
    savedBeforeMatchHours,
    savedNoMatchPauseEnabled,
    savedNoMatchPauseHours,
  ]);

  const parsedIso = localDateTimeInputToIso(dateTimeValue);
  const minInput = minLocalDateTimeInput();
  const customHoursNum = Number(customHours);
  const customActive = customHours.trim() !== '' && Number.isFinite(customHoursNum) && customHoursNum > 0;
  const parsedBeforeMatchHours = Number(beforeMatchHoursInput);
  const parsedNoMatchPauseHours = Number(noMatchPauseHoursInput);

  const dateTimeDirty = dateTimeValue !== isoToLocalDateTimeInput(activeResumeAt);
  const beforeMatchDirty =
    beforeMatchEnabled !== savedBeforeMatchEnabled ||
    (beforeMatchEnabled && parsedBeforeMatchHours !== savedBeforeMatchHours);
  const noMatchPauseDirty =
    noMatchPauseEnabled !== savedNoMatchPauseEnabled ||
    (noMatchPauseEnabled && parsedNoMatchPauseHours !== savedNoMatchPauseHours);
  const canSave = Boolean(dateTimeValue) || beforeMatchDirty || noMatchPauseDirty;

  const applyPreset = (hours: number) => {
    setDateTimeValue(offsetHoursToLocalInput(hours));
    setActivePreset(hours);
    setCustomHours('');
    setError(null);
  };

  const handleCustomHoursChange = (raw: string) => {
    setCustomHours(raw);
    setActivePreset(null);
    setError(null);
    const trimmed = raw.trim();
    if (!trimmed) return;
    const hours = Number(trimmed);
    if (!Number.isFinite(hours) || hours <= 0) return;
    if (hours > MAX_CUSTOM_RESUME_HOURS) {
      setError(`Số giờ tùy chỉnh tối đa ${MAX_CUSTOM_RESUME_HOURS} giờ.`);
      return;
    }
    setDateTimeValue(offsetHoursToLocalInput(hours));
  };

  const runAction = async (patch: ConfigPatch, toastMsg: string) => {
    setError(null);
    try {
      await onUpdate(patch, toastMsg);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không thể cập nhật trạng thái Auto-Scan.');
    }
  };

  const handleResumeNow = () => {
    void runAction({ scheduler_enabled: true, scheduler_resume_at: null }, 'Đã bật Auto-Scan định kỳ.');
  };

  const handlePauseIndefinitely = () => {
    void runAction({ scheduler_enabled: false, scheduler_resume_at: null }, 'Đã tạm dừng Auto-Scan.');
  };

  const handleClearTimer = () => {
    void runAction({ scheduler_resume_at: null }, 'Đã hủy hẹn giờ cố định.');
  };

  const handleSave = () => {
    const patch: ConfigPatch = {};
    const notices: string[] = [];

    if (dateTimeValue && (dateTimeDirty || (!beforeMatchDirty && !noMatchPauseDirty))) {
      if (!parsedIso) {
        setError('Vui lòng chọn thời điểm tự bật lại hợp lệ.');
        return;
      }
      if (Date.parse(parsedIso) <= Date.now()) {
        setError('Thời điểm hẹn bật phải ở tương lai.');
        return;
      }
      patch.scheduler_enabled = false;
      patch.scheduler_resume_at = parsedIso;
      notices.push(`hẹn bật lúc ${formatTimeVi(parsedIso)}`);
    } else if (!dateTimeValue && dateTimeDirty) {
      patch.scheduler_resume_at = null;
      notices.push('đã xóa hẹn giờ cố định');
    }

    if (beforeMatchDirty) {
      if (beforeMatchEnabled) {
        if (
          !Number.isFinite(parsedBeforeMatchHours) ||
          parsedBeforeMatchHours < MIN_BEFORE_MATCH_HOURS ||
          parsedBeforeMatchHours > MAX_BEFORE_MATCH_HOURS
        ) {
          setError(`Số giờ bật trước trận phải từ ${MIN_BEFORE_MATCH_HOURS} đến ${MAX_BEFORE_MATCH_HOURS} giờ.`);
          return;
        }
        patch.scheduler_auto_resume_before_match_enabled = true;
        patch.scheduler_auto_resume_before_match_hours = parsedBeforeMatchHours;
        notices.push(`tự bật trước trận ${formatLeadHoursVi(parsedBeforeMatchHours)}`);
      } else {
        patch.scheduler_auto_resume_before_match_enabled = false;
        notices.push('đã tắt tự bật trước trận');
      }
    }

    if (noMatchPauseDirty) {
      if (noMatchPauseEnabled) {
        if (
          !Number.isFinite(parsedNoMatchPauseHours) ||
          parsedNoMatchPauseHours < MIN_NO_MATCH_PAUSE_HOURS ||
          parsedNoMatchPauseHours > MAX_NO_MATCH_PAUSE_HOURS
        ) {
          setError(`Số giờ trống lịch để tự tắt phải từ ${MIN_NO_MATCH_PAUSE_HOURS} đến ${MAX_NO_MATCH_PAUSE_HOURS} giờ.`);
          return;
        }
        patch.scheduler_auto_pause_no_match_enabled = true;
        patch.scheduler_auto_pause_no_match_hours = parsedNoMatchPauseHours;
        notices.push(`tự tắt nếu trống lịch ${formatLeadHoursVi(parsedNoMatchPauseHours)}`);
      } else {
        patch.scheduler_auto_pause_no_match_enabled = false;
        notices.push('đã tắt tự dừng khi trống lịch');
      }
    }

    if (Object.keys(patch).length === 0) {
      onClose();
      return;
    }

    const toastMsg =
      notices.length > 0 ? `Đã lưu Auto-Scan: ${notices.join(', ')}.` : 'Đã cập nhật lịch hẹn Auto-Scan.';
    void runAction(patch, toastMsg);
  };

  return (
    <Modal
      open={open}
      title="Auto-scan"
      autoFocusInput={false}
      onClose={onClose}
      footer={
        <>
          {activeResumeAt && !isEnabled && (
            <Button variant="outline" disabled={busy} onClick={handleClearTimer}>
              Hủy hẹn giờ
            </Button>
          )}
          <Button variant="ghost" disabled={busy} onClick={onClose}>
            Đóng
          </Button>
          <Button variant="primary" disabled={busy || !canSave} onClick={handleSave}>
            {busy ? 'Đang lưu...' : dateTimeDirty && dateTimeValue ? 'Đặt hẹn giờ' : 'Lưu cài đặt'}
          </Button>
        </>
      }
    >
      <div className="grid max-h-[68vh] gap-4 overflow-y-auto pr-0.5 text-[14px]">
        <div className="border border-line bg-bg px-3.5 py-3">
          {isEnabled ? (
            <p className="m-0 text-fg">
              Đang bật, quét mỗi <strong className="num">{scheduler?.interval_minutes ?? 5}</strong> phút.
              {scheduler?.next_run_at && (
                <>
                  {' '}
                  Lần tới lúc <strong className="num">{formatShortTime(scheduler.next_run_at)}</strong>.
                </>
              )}
            </p>
          ) : (
            <div className="grid gap-1">
              {activeResumeAt ? (
                <p className="m-0 text-fg">
                  Đang tạm dừng. Tự bật lúc{' '}
                  <strong className="num text-cobalt-text">{formatTimeVi(activeResumeAt)}</strong>{' '}
                  <span className="num text-muted">({formatUntil(activeResumeAt)})</span>.
                </p>
              ) : savedBeforeMatchEnabled ? (
                <p className="m-0 text-fg">
                  Đang tạm dừng. Tự bật trước trận{' '}
                  <strong className="num text-cobalt-text">{formatLeadHoursVi(savedBeforeMatchHours)}</strong>.
                </p>
              ) : (
                <p className="m-0 text-fg">Đang tạm dừng, chưa bật chế độ tự bật lại.</p>
              )}
              {savedBeforeMatchEnabled && activeResumeAt && (
                <p className="m-0 text-[13px] text-muted">
                  Hoặc tự bật trước trận <strong className="num text-fg">{formatLeadHoursVi(savedBeforeMatchHours)}</strong>.
                </p>
              )}
              {savedBeforeMatchEnabled && nextUpcomingLabel && nextUpcomingAt && (
                <p className="m-0 text-[12.5px] text-muted">
                  Trận gần nhất: <span className="text-fg">{nextUpcomingLabel}</span> lúc{' '}
                  <span className="num text-fg">{formatTimeVi(nextUpcomingAt)}</span> ({formatUntil(nextUpcomingAt)}).
                </p>
              )}
            </div>
          )}

          <div className="mt-3">
            {isEnabled ? (
              <Button variant="outline" size="sm" className="w-full" disabled={busy} onClick={handlePauseIndefinitely}>
                Tạm dừng hẳn
              </Button>
            ) : (
              <Button variant="light" size="sm" className="w-full" disabled={busy} onClick={handleResumeNow}>
                Bật auto-scan ngay
              </Button>
            )}
          </div>
        </div>

        <div className="grid gap-3">
          <div>
            <p className="m-0 font-display text-lg font-bold leading-tight">Hẹn giờ tự bật lại</p>
            <p className="m-0 mt-0.5 text-[13px] text-muted">
              Tự bật lại auto-scan và chạy một lượt quét ngay khi tới giờ.
            </p>
          </div>

          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4" role="group" aria-label="Mốc hẹn nhanh">
            {RESUME_PRESETS.map((preset) => {
              const selected = activePreset === preset.hours;
              return (
                <button
                  key={preset.hours}
                  type="button"
                  disabled={busy}
                  aria-pressed={selected}
                  onClick={() => applyPreset(preset.hours)}
                  className={`num min-h-11 border px-2 text-[14px] font-medium transition sm:min-h-9 ${
                    selected
                      ? 'border-cobalt-text bg-raise text-cobalt-text'
                      : 'border-line-2 bg-bg text-fg hover:border-cobalt-text hover:bg-raise active:bg-line'
                  }`}
                >
                  {preset.label}
                </button>
              );
            })}
            <label
              htmlFor={customHoursId}
              className={`flex min-h-11 items-center gap-1 border px-2 transition focus-within:outline focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-cobalt-text sm:min-h-9 ${
                customActive
                  ? 'border-cobalt-text bg-raise text-cobalt-text'
                  : 'border-line-2 bg-bg text-fg hover:border-cobalt-text'
              } ${busy ? 'opacity-50' : ''}`}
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
                disabled={busy}
                placeholder="Khác"
                aria-label="Nhập số giờ tùy chỉnh"
                value={customHours}
                onChange={(e) => handleCustomHoursChange(e.target.value)}
                className="num w-full min-w-0 bg-transparent text-center text-[14px] font-medium text-fg placeholder:text-dim focus:outline-none [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
              />
              <span className="shrink-0 text-[12.5px] text-muted">giờ</span>
            </label>
          </div>

          <div className="grid gap-1.5">
            <label htmlFor={inputId} className="text-[13.5px] text-muted">
              Thời điểm tự bật lại
            </label>
            <input
              id={inputId}
              type="datetime-local"
              min={minInput}
              disabled={busy}
              value={dateTimeValue}
              onChange={(e) => {
                setDateTimeValue(e.target.value);
                setActivePreset(null);
                setCustomHours('');
                setError(null);
              }}
              className={`num ${inputCls} [color-scheme:dark]`}
            />
            {parsedIso && Date.parse(parsedIso) > Date.now() && (
              <p className="m-0 text-[12.5px] text-muted">
                Sẽ tự bật và quét ngay lúc <strong className="num text-fg">{formatTimeVi(parsedIso)}</strong> (
                {formatUntil(parsedIso)}).
              </p>
            )}
          </div>
        </div>

        <div className="grid gap-2">
          <div className="flex items-center justify-between gap-3 border border-line bg-bg px-3 py-2">
            <label className="flex min-h-9 min-w-0 flex-1 items-center gap-2.5 max-md:min-h-11">
              <input
                type="checkbox"
                checked={beforeMatchEnabled}
                disabled={busy}
                onChange={(e) => {
                  setBeforeMatchEnabled(e.target.checked);
                  setError(null);
                }}
                className="h-4 w-4 shrink-0 accent-cobalt-text"
              />
              <span className="min-w-0">
                <span className="block text-[14px] font-medium leading-tight text-fg">Tự bật trước trận</span>
                <span className="mt-0.5 block text-[12px] leading-snug text-muted">
                  Quét lịch công khai mỗi 5 phút, bỏ qua showmatch
                </span>
              </span>
            </label>
            <label
              htmlFor={beforeMatchHoursId}
              className={`flex min-h-9 w-[86px] shrink-0 items-center gap-1 border border-line-2 bg-panel px-2 transition focus-within:outline focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-cobalt-text max-md:min-h-11 ${
                busy || !beforeMatchEnabled ? 'opacity-50' : 'hover:border-cobalt-text'
              }`}
            >
              <input
                id={beforeMatchHoursId}
                type="number"
                inputMode="decimal"
                min={MIN_BEFORE_MATCH_HOURS}
                max={MAX_BEFORE_MATCH_HOURS}
                step={0.5}
                disabled={busy || !beforeMatchEnabled}
                aria-label="Bật trước giờ đấu (giờ)"
                value={beforeMatchHoursInput}
                onChange={(e) => {
                  setBeforeMatchHoursInput(e.target.value);
                  setError(null);
                }}
                className="num w-full min-w-0 bg-transparent text-center text-[14px] font-medium text-fg focus:outline-none [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
              />
              <span className="shrink-0 text-[12px] text-muted">giờ</span>
            </label>
          </div>

          <div className="flex items-center justify-between gap-3 border border-line bg-bg px-3 py-2">
            <label className="flex min-h-9 min-w-0 flex-1 items-center gap-2.5 max-md:min-h-11">
              <input
                type="checkbox"
                checked={noMatchPauseEnabled}
                disabled={busy}
                onChange={(e) => {
                  setNoMatchPauseEnabled(e.target.checked);
                  setError(null);
                }}
                className="h-4 w-4 shrink-0 accent-cobalt-text"
              />
              <span className="min-w-0">
                <span className="block text-[14px] font-medium leading-tight text-fg">Tự tắt khi trống lịch</span>
                <span className="mt-0.5 block text-[12px] leading-snug text-muted">
                  Tự dừng sau lượt quét định kỳ nếu không có trận
                </span>
              </span>
            </label>
            <label
              htmlFor={noMatchPauseHoursId}
              className={`flex min-h-9 w-[86px] shrink-0 items-center gap-1 border border-line-2 bg-panel px-2 transition focus-within:outline focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-cobalt-text max-md:min-h-11 ${
                busy || !noMatchPauseEnabled ? 'opacity-50' : 'hover:border-cobalt-text'
              }`}
            >
              <input
                id={noMatchPauseHoursId}
                type="number"
                inputMode="decimal"
                min={MIN_NO_MATCH_PAUSE_HOURS}
                max={MAX_NO_MATCH_PAUSE_HOURS}
                step={1}
                disabled={busy || !noMatchPauseEnabled}
                aria-label="Tắt nếu trống lịch (giờ)"
                value={noMatchPauseHoursInput}
                onChange={(e) => {
                  setNoMatchPauseHoursInput(e.target.value);
                  setError(null);
                }}
                className="num w-full min-w-0 bg-transparent text-center text-[14px] font-medium text-fg focus:outline-none [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
              />
              <span className="shrink-0 text-[12px] text-muted">giờ</span>
            </label>
          </div>
        </div>

        {error && (
          <p role="alert" className="m-0 text-[13.5px] text-live-text">
            {error}
          </p>
        )}
      </div>
    </Modal>
  );
}
