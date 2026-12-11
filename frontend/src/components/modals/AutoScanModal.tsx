import { useEffect, useId, useState } from 'react';
import type { ConfigPatch, SchedulerStatus } from '../../types/api';
import { formatShortTime, formatTimeVi, formatUntil } from '../../utils/format';
import {
  isoToLocalDateTimeInput,
  localDateTimeInputToIso,
  MAX_CUSTOM_RESUME_HOURS,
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
  const [dateTimeValue, setDateTimeValue] = useState('');
  const [activePreset, setActivePreset] = useState<number | null>(null);
  const [customHours, setCustomHours] = useState('');
  const [error, setError] = useState<string | null>(null);

  const isEnabled = scheduler?.enabled ?? false;
  const activeResumeAt = scheduler?.resume_at ?? null;

  useEffect(() => {
    if (!open) return;
    setDateTimeValue(isoToLocalDateTimeInput(activeResumeAt));
    setActivePreset(null);
    setCustomHours('');
    setError(null);
  }, [open, activeResumeAt]);

  const parsedIso = localDateTimeInputToIso(dateTimeValue);
  const minInput = minLocalDateTimeInput();
  const customHoursNum = Number(customHours);
  const customActive = customHours.trim() !== '' && Number.isFinite(customHoursNum) && customHoursNum > 0;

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
    void runAction({ scheduler_resume_at: null }, 'Đã hủy hẹn giờ tự bật Auto-Scan.');
  };

  const handleSaveTimer = () => {
    if (!parsedIso) {
      setError('Vui lòng chọn thời điểm tự bật lại.');
      return;
    }
    if (Date.parse(parsedIso) <= Date.now()) {
      setError('Thời điểm hẹn bật phải ở tương lai.');
      return;
    }
    const label = formatTimeVi(parsedIso);
    void runAction(
      { scheduler_enabled: false, scheduler_resume_at: parsedIso },
      `Đã hẹn tự bật Auto-Scan lúc ${label}.`,
    );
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
          <Button variant="primary" disabled={busy || !dateTimeValue} onClick={handleSaveTimer}>
            {busy ? 'Đang lưu...' : isEnabled ? 'Tạm dừng và hẹn giờ' : 'Đặt hẹn giờ'}
          </Button>
        </>
      }
    >
      <div className="grid gap-4 text-[14px]">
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
          ) : activeResumeAt ? (
            <p className="m-0 text-fg">
              Đang tạm dừng. Tự bật lại lúc{' '}
              <strong className="num text-cobalt-text">{formatTimeVi(activeResumeAt)}</strong>{' '}
              <span className="num text-muted">({formatUntil(activeResumeAt)})</span>.
            </p>
          ) : (
            <p className="m-0 text-fg">Đang tạm dừng, chưa hẹn giờ tự bật lại.</p>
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
            <p className="m-0 mt-1 text-[13px] text-muted">
              {isEnabled
                ? 'Tạm dừng ngay và tự bật lại vào thời điểm đã chọn. Hệ thống sẽ quét một lượt ngay khi tới giờ.'
                : 'Hệ thống sẽ tự bật lại auto-scan và chạy một lượt quét ngay khi tới giờ.'}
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

          {error && (
            <p role="alert" className="m-0 text-[13.5px] text-live-text">
              {error}
            </p>
          )}
        </div>
      </div>
    </Modal>
  );
}
