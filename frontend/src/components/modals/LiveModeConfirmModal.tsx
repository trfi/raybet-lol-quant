import { useState } from 'react';
import { formatK } from '../../utils/format';
import { Button } from '../ui/Button';
import { Modal } from '../ui/Modal';

interface LiveModeConfirmModalProps {
  open: boolean;
  balanceK: number;
  maxSingleStakeK: number;
  backendAllowsLive: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}

export function LiveModeConfirmModal({
  open,
  balanceK,
  maxSingleStakeK,
  backendAllowsLive,
  onCancel,
  onConfirm,
}: LiveModeConfirmModalProps) {
  const [confirmText, setConfirmText] = useState('');
  const canArm = confirmText.trim().toUpperCase() === 'LIVE';

  const cancel = () => {
    setConfirmText('');
    onCancel();
  };

  return (
    <Modal
      open={open}
      title="Bật đặt cược thật (LIVE)?"
      tone="live"
      onClose={cancel}
      footer={
        <>
          <Button variant="ghost" onClick={cancel}>
            Giữ DRY-RUN
          </Button>
          <Button
            variant="danger"
            disabled={!canArm}
            onClick={() => {
              setConfirmText('');
              onConfirm();
            }}
          >
            Mở khóa LIVE
          </Button>
        </>
      }
    >
      <div className="grid gap-3 text-[14px] text-[#f1d6d6]">
        <p className="m-0">
          Ở chế độ LIVE, bước xác nhận trong bet slip gửi lệnh thật lên Raybet và trừ thẳng vào số dư{' '}
          <strong className="num text-white">{formatK(balanceK)}</strong>.
        </p>
        <p className="m-0 flex justify-between border-t border-live/50 pt-2 text-[13.5px]">
          <span>Trần stake mỗi đơn</span>
          <strong className="num text-white">{formatK(maxSingleStakeK)}</strong>
        </p>
        {!backendAllowsLive && (
          <p className="m-0 border-l-2 border-live-text pl-3 text-[13.5px]">
            Backend đang khóa <code>allow_live_execution</code>. Đơn LIVE vẫn bị chặn cho tới khi bạn bật nó trong{' '}
            <a href="#/settings/autobet" onClick={cancel} className="font-semibold text-white underline underline-offset-4">
              Settings, Khóa vốn Auto-Bet
            </a>
            .
          </p>
        )}
        <label htmlFor="live-confirm-input" className="mt-1 text-[14px] text-white">
          Gõ <strong>LIVE</strong> để xác nhận
        </label>
        <input
          id="live-confirm-input"
          type="text"
          autoComplete="off"
          value={confirmText}
          onChange={(e) => setConfirmText(e.target.value)}
          className="min-h-11 border border-live/70 bg-bg px-3 font-display text-lg font-bold tracking-wide text-white"
        />
      </div>
    </Modal>
  );
}
