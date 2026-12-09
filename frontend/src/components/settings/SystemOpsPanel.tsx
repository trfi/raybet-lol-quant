import { useState } from 'react';
import { CheckCircle2, Database, HardDriveDownload, RefreshCw, Save, Radio, Wallet } from 'lucide-react';
import { api } from '../../api/client';
import type { AppConfig } from '../../types/api';

interface SystemOpsPanelProps {
  config: AppConfig;
  saving: boolean;
  onConfigPatch: (patch: Partial<AppConfig>) => void;
  onSaveOps: () => Promise<void>;
}

export function SystemOpsPanel({ config, saving, onConfigPatch, onSaveOps }: SystemOpsPanelProps) {
  const [backingUp, setBackingUp] = useState(false);
  const [opsNotice, setOpsNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const autoSyncBankroll = config.auto_sync_bankroll ?? false;
  const minFloorK = config.bankroll_min_floor_k ?? 50;
  const maxCapK = config.bankroll_max_cap_k ?? 2000;
  const socketClusterEnabled = config.socketcluster_enabled ?? false;
  const retentionDays = config.snapshot_retention_days ?? 21;

  const handleBackupNow = async () => {
    setBackingUp(true);
    setOpsNotice(null);
    try {
      const res = await api.triggerDbBackup();
      const target = res.filename || res.backup_path || 'backups/';
      setOpsNotice({
        ok: true,
        text: res.message || `Đã sao lưu cơ sở dữ liệu SQLite thành công (${target}).`,
      });
    } catch (err) {
      setOpsNotice({
        ok: false,
        text: err instanceof Error ? err.message : 'Sao lưu SQLite thất bại',
      });
    } finally {
      setBackingUp(false);
    }
  };

  const handleSave = async () => {
    setOpsNotice(null);
    try {
      await onSaveOps();
      setOpsNotice({ ok: true, text: 'Đã lưu cấu hình đồng bộ Bankroll, SocketCluster & Lưu trữ.' });
    } catch (err) {
      setOpsNotice({ ok: false, text: err instanceof Error ? err.message : 'Lưu cấu hình thất bại' });
    }
  };

  return (
    <section className="space-y-4 rounded-xl border border-slate-800/90 bg-[#0e1622] p-5">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
        <div className="flex items-center gap-2">
          <Database className="h-4 w-4 text-cyan-400" />
          <h2 className="text-sm font-bold text-white">Đồng Bộ Bankroll, WebSocket &amp; Sao Lưu SQLite</h2>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={handleBackupNow}
            disabled={backingUp}
            className="flex items-center gap-1.5 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3 py-1.5 text-xs font-semibold text-emerald-200 transition hover:bg-emerald-500/25 disabled:opacity-50"
          >
            {backingUp ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <HardDriveDownload className="h-3.5 w-3.5" />}
            <span>{backingUp ? 'Đang sao lưu...' : 'Sao lưu SQLite ngay'}</span>
          </button>
          <button
            type="button"
            onClick={handleSave}
            disabled={saving}
            className="flex items-center gap-1.5 rounded-lg bg-cyan-500 px-3.5 py-1.5 text-xs font-bold text-slate-950 hover:bg-cyan-400 disabled:opacity-50"
          >
            <Save className="h-3.5 w-3.5" />
            <span>{saving ? 'Đang lưu...' : 'Lưu Vận Hành'}</span>
          </button>
        </div>
      </div>

      {opsNotice && (
        <div
          className={`flex items-center gap-2 rounded-lg border px-3 py-2 text-xs ${
            opsNotice.ok
              ? 'border-emerald-500/40 bg-emerald-950/30 text-emerald-200'
              : 'border-rose-500/40 bg-rose-950/30 text-rose-200'
          }`}
        >
          {opsNotice.ok && <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />}
          <span>{opsNotice.text}</span>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="space-y-2.5 rounded-xl border border-slate-800 bg-[#0a1019] p-3.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 text-xs font-bold text-amber-300">
              <Wallet className="h-3.5 w-3.5" />
              <span>Đồng Bộ Bankroll Tự Động</span>
            </div>
            <label className="flex cursor-pointer items-center gap-1.5 text-[11px] font-semibold text-slate-200">
              <input
                type="checkbox"
                checked={autoSyncBankroll}
                onChange={(e) => onConfigPatch({ auto_sync_bankroll: e.target.checked })}
                className="accent-amber-400"
              />
              <span>{autoSyncBankroll ? 'BẬT' : 'TẮT'}</span>
            </label>
          </div>
          <p className="text-[11px] leading-relaxed text-slate-400">
            Tự động cập nhật Bankroll tính Kelly theo số dư thật trên Raybet, kẹp an toàn trong khoảng sàn/trần.
          </p>
          <div className="grid grid-cols-2 gap-2 text-[11px]">
            <label className="space-y-1">
              <span className="text-slate-400">Sàn Bankroll (K)</span>
              <input
                type="number"
                min={10}
                step={10}
                value={minFloorK}
                onChange={(e) => onConfigPatch({ bankroll_min_floor_k: Math.max(10, Number(e.target.value)) })}
                className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono-num text-xs text-white"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">Trần Bankroll (K)</span>
              <input
                type="number"
                min={10}
                step={50}
                value={maxCapK}
                onChange={(e) => onConfigPatch({ bankroll_max_cap_k: Math.max(10, Number(e.target.value)) })}
                className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono-num text-xs text-white"
              />
            </label>
          </div>
        </div>

        <div className="space-y-2.5 rounded-xl border border-slate-800 bg-[#0a1019] p-3.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 text-xs font-bold text-cyan-300">
              <Radio className="h-3.5 w-3.5" />
              <span>SocketCluster WebSocket</span>
            </div>
            <label className="flex cursor-pointer items-center gap-1.5 text-[11px] font-semibold text-slate-200">
              <input
                type="checkbox"
                checked={socketClusterEnabled}
                onChange={(e) => onConfigPatch({ socketcluster_enabled: e.target.checked })}
                className="accent-cyan-400"
              />
              <span>{socketClusterEnabled ? 'BẬT' : 'TẮT'}</span>
            </label>
          </div>
          <p className="text-[11px] leading-relaxed text-slate-400">
            Lắng nghe sự kiện tất toán tức thì (<code className="text-slate-300">guess.win</code> /{' '}
            <code className="text-slate-300">guess.refund</code>) qua WebSocket Raybet để cập nhật P&amp;L &amp;
            Stop-Loss ngay lập tức.
          </p>
        </div>

        <div className="space-y-2.5 rounded-xl border border-slate-800 bg-[#0a1019] p-3.5">
          <div className="flex items-center gap-1.5 text-xs font-bold text-emerald-300">
            <Database className="h-3.5 w-3.5" />
            <span>Lưu Trữ Snapshot &amp; Dọn Dẹp</span>
          </div>
          <p className="text-[11px] leading-relaxed text-slate-400">
            Tự động dọn snapshot biến động odds trung gian cũ hơn số ngày dưới đây lúc 03:30 (luôn giữ lại giá mở cửa
            &amp; giá đóng cửa CLV).
          </p>
          <label className="flex items-center justify-between gap-2 text-[11px]">
            <span className="text-slate-300">Snapshot Retention (ngày)</span>
            <input
              type="number"
              min={1}
              max={365}
              step={1}
              value={retentionDays}
              onChange={(e) =>
                onConfigPatch({ snapshot_retention_days: Math.max(1, Math.round(Number(e.target.value))) })
              }
              className="w-20 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-right font-mono-num text-xs text-white"
            />
          </label>
        </div>
      </div>
    </section>
  );
}
