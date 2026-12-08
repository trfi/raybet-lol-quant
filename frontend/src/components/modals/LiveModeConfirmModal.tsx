import { useEffect, useState } from 'react';
import { AlertTriangle, ShieldAlert, X } from 'lucide-react';
import { formatK } from '../../utils/format';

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

  const handleCancel = () => {
    setConfirmText('');
    onCancel();
  };

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setConfirmText('');
        onCancel();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, onCancel]);

  if (!open) return null;

  const canArm = confirmText.trim().toUpperCase() === 'LIVE';

  return (
    <div
      role="dialog"
      aria-modal="true"
      onClick={handleCancel}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-md rounded-xl border border-rose-500/50 bg-[#120c12] p-5 shadow-2xl shadow-rose-950/50"
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5 text-rose-400">
            <div className="rounded-lg bg-rose-500/15 p-2">
              <ShieldAlert className="h-5 w-5" />
            </div>
            <div>
              <h3 className="text-base font-bold text-rose-100">Kích hoạt chế độ ĐẶT CƯỢC THẬT (LIVE)?</h3>
              <p className="text-xs text-rose-300/80">Xác nhận an toàn trước khi mở khóa lệnh thật</p>
            </div>
          </div>
          <button
            type="button"
            onClick={handleCancel}
            aria-label="Đóng hộp thoại"
            className="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-4 space-y-2.5 rounded-lg border border-rose-500/30 bg-rose-950/30 p-3 text-xs text-rose-100/90">
          <div className="flex items-start gap-2">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
            <p>
              Khi ở chế độ <strong>LIVE</strong>, nút xác nhận trong hộp thoại Vào Đơn sẽ gửi lệnh đặt cược thật lên
              Raybet và trừ trực tiếp vào số dư hiện tại (<strong>{formatK(balanceK)}</strong>).
            </p>
          </div>
          <div className="flex justify-between border-t border-rose-500/20 pt-2 text-[11px] text-rose-200/80">
            <span>Giới hạn tiền cược tối đa mỗi đơn:</span>
            <span className="font-mono-num font-bold text-rose-200">{formatK(maxSingleStakeK)}</span>
          </div>
          {!backendAllowsLive && (
            <p className="rounded border border-amber-500/40 bg-amber-500/10 p-2 text-[11px] text-amber-200">
              Lưu ý: Backend hiện đang khóa <code>allow_live_execution=false</code>. Bạn có thể bật thêm trong tab Cấu
              Hình &amp; Kết Nối nếu thực sự muốn gửi đơn thật.
            </p>
          )}
        </div>

        <div className="mt-4">
          <label className="block text-xs font-medium text-slate-300">
            Nhập <span className="font-mono-num font-bold text-rose-400">LIVE</span> để xác nhận mở khóa:
          </label>
          <input
            type="text"
            value={confirmText}
            onChange={(e) => setConfirmText(e.target.value)}
            placeholder="Nhập LIVE"
            className="mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono-num text-sm text-white focus:border-rose-500 focus:outline-none"
          />
        </div>

        <div className="mt-5 flex justify-end gap-2">
          <button
            type="button"
            onClick={handleCancel}
            className="rounded-lg border border-slate-700 bg-slate-900 px-3.5 py-2 text-xs font-semibold text-slate-300 hover:bg-slate-800"
          >
            Giữ chế độ DRY-RUN
          </button>
          <button
            type="button"
            disabled={!canArm}
            onClick={() => {
              setConfirmText('');
              onConfirm();
            }}
            className="rounded-lg bg-rose-600 px-4 py-2 text-xs font-bold text-white transition hover:bg-rose-500 disabled:cursor-not-allowed disabled:opacity-40"
          >
            Mở Khóa LIVE
          </button>
        </div>
      </div>
    </div>
  );
}
