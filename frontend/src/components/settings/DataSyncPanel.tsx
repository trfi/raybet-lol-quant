import { useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeftRight,
  CheckCircle2,
  Database,
  Download,
  FileJson,
  RefreshCw,
  ShieldCheck,
  Upload,
} from 'lucide-react';
import { api } from '../../api/client';
import type { AppConfig } from '../../types/api';

interface DataSyncPanelProps {
  onSynced: (updatedConfig: AppConfig) => void;
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function DataSyncPanel({ onSynced }: DataSyncPanelProps) {
  const [safeMode, setSafeMode] = useState(true);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [pendingDbFile, setPendingDbFile] = useState<File | null>(null);
  const [notice, setNotice] = useState<{ ok: boolean; title: string; detail?: string } | null>(null);

  const jsonInputRef = useRef<HTMLInputElement | null>(null);
  const dbInputRef = useRef<HTMLInputElement | null>(null);

  const isBusy = busyAction !== null;

  const handleExportJson = async () => {
    setBusyAction('export_json');
    setNotice(null);
    try {
      const filename = await api.downloadConfigJson();
      setNotice({
        ok: true,
        title: `Đã xuất file cấu hình (${filename}).`,
        detail: 'Token Telegram và mật khẩu proxy đã được ẩn (****) để bảo mật.',
      });
    } catch (err) {
      setNotice({
        ok: false,
        title: err instanceof Error ? err.message : 'Xuất cấu hình JSON thất bại',
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleJsonFileSelected = async (file: File | null) => {
    if (!file) return;
    setBusyAction('import_json');
    setNotice(null);
    try {
      const rawText = await file.text();
      let parsed: unknown;
      try {
        parsed = JSON.parse(rawText);
      } catch {
        throw new Error('File không đúng định dạng JSON hợp lệ.');
      }
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new Error('Nội dung JSON phải là một đối tượng cấu hình.');
      }
      const record = parsed as Record<string, unknown>;
      const settingsObj =
        record.settings && typeof record.settings === 'object' && !Array.isArray(record.settings)
          ? (record.settings as Record<string, unknown>)
          : record;

      const res = await api.importConfigJson(settingsObj, safeMode);
      onSynced(res.config);

      const details: string[] = [];
      if (res.skipped_masked_secrets.length > 0) {
        details.push(`Giữ nguyên secret máy hiện tại (${res.skipped_masked_secrets.join(', ')})`);
      }
      if (res.ignored_keys.length > 0) {
        details.push(`Bỏ qua ${res.ignored_keys.length} khóa không hỗ trợ`);
      }
      setNotice({
        ok: true,
        title: res.message,
        detail: details.length > 0 ? details.join(' · ') : undefined,
      });
    } catch (err) {
      setNotice({
        ok: false,
        title: err instanceof Error ? err.message : 'Nhập cấu hình JSON thất bại',
      });
    } finally {
      setBusyAction(null);
      if (jsonInputRef.current) jsonInputRef.current.value = '';
    }
  };

  const handleDownloadSqlite = async () => {
    setBusyAction('export_db');
    setNotice(null);
    try {
      const filename = await api.downloadSqliteBackup();
      setNotice({
        ok: true,
        title: `Đã tạo và tải bản sao lưu SQLite (${filename}).`,
        detail: 'Chứa đầy đủ cài đặt UI, lịch sử cược, tín hiệu, biến động odds và log chi phí AI.',
      });
    } catch (err) {
      setNotice({
        ok: false,
        title: err instanceof Error ? err.message : 'Tải bản sao lưu SQLite thất bại',
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleConfirmRestoreSqlite = async () => {
    if (!pendingDbFile) return;
    setBusyAction('import_db');
    setNotice(null);
    try {
      const res = await api.restoreSqliteBackup(pendingDbFile, safeMode);
      onSynced(res.config);
      setPendingDbFile(null);

      const tableSummary = Object.entries(res.tables_restored)
        .map(([k, v]) => `${k}: ${v}`)
        .join(', ');
      const detailParts: string[] = [];
      if (res.pre_restore_backup) detailParts.push(`Đã sao lưu DB cũ: ${res.pre_restore_backup}`);
      if (tableSummary) detailParts.push(`Bảng khôi phục (${tableSummary})`);

      setNotice({
        ok: true,
        title: res.message,
        detail: detailParts.join(' · '),
      });
    } catch (err) {
      setNotice({
        ok: false,
        title: err instanceof Error ? err.message : 'Khôi phục SQLite thất bại',
      });
    } finally {
      setBusyAction(null);
      if (dbInputRef.current) dbInputRef.current.value = '';
    }
  };

  return (
    <section className="space-y-4 rounded-xl border border-slate-800/90 bg-[#0e1622] p-5">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
        <div className="flex items-center gap-2">
          <ArrowLeftRight className="h-4 w-4 text-emerald-400" />
          <h2 className="text-sm font-bold text-white">Xuất / Nhập Dữ Liệu &amp; Đồng Bộ VPS ↔ Local</h2>
        </div>
        <span className="rounded-md border border-slate-700/80 bg-slate-900/80 px-2.5 py-1 text-[11px] text-slate-400">
          API keys &amp; phiên Raybet nằm riêng trong <code className="text-slate-300">.env</code> /{' '}
          <code className="text-slate-300">data/</code>
        </span>
      </div>

      <label className="flex cursor-pointer items-start gap-2.5 rounded-xl border border-emerald-500/25 bg-emerald-950/20 px-3.5 py-2.5">
        <input
          type="checkbox"
          checked={safeMode}
          onChange={(e) => setSafeMode(e.target.checked)}
          className="mt-0.5 accent-emerald-400"
        />
        <div className="space-y-0.5">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-emerald-200">
            <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
            <span>Import an toàn (khuyến nghị khi đồng bộ từ VPS về Local)</span>
          </div>
          <p className="text-[11px] leading-relaxed text-slate-400">
            Khi bật, hệ thống tự động tắt <code className="text-slate-300">Auto-Bet</code>,{' '}
            <code className="text-slate-300">Cho phép cược LIVE</code>,{' '}
            <code className="text-slate-300">Telegram Polling</code>,{' '}
            <code className="text-slate-300">SocketCluster</code> và chuyển về{' '}
            <code className="text-slate-300">DRY-RUN</code> để tránh đặt cược trùng hoặc xung đột bot với VPS.
          </p>
        </div>
      </label>

      {notice && (
        <div
          className={`flex items-start gap-2 rounded-lg border px-3 py-2 text-xs ${
            notice.ok
              ? 'border-emerald-500/40 bg-emerald-950/30 text-emerald-200'
              : 'border-rose-500/40 bg-rose-950/30 text-rose-200'
          }`}
        >
          {notice.ok ? (
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
          ) : (
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
          )}
          <div className="space-y-0.5">
            <div className="font-medium">{notice.title}</div>
            {notice.detail && <div className="text-[11px] opacity-85">{notice.detail}</div>}
          </div>
        </div>
      )}

      {pendingDbFile && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-500/40 bg-amber-950/25 px-3.5 py-3">
          <div className="space-y-0.5 text-xs">
            <div className="flex items-center gap-1.5 font-semibold text-amber-200">
              <AlertTriangle className="h-4 w-4 shrink-0 text-amber-400" />
              <span>Xác nhận khôi phục toàn bộ SQLite?</span>
            </div>
            <p className="text-[11px] text-amber-100/80">
              File: <code className="font-mono-num text-amber-200">{pendingDbFile.name}</code> (
              {formatFileSize(pendingDbFile.size)}) · Chế độ:{' '}
              <strong>{safeMode ? 'Import an toàn (khóa Live/Auto-Bet)' : 'Giữ nguyên trạng thái từ file'}</strong>. DB
              hiện tại sẽ được sao lưu dự phòng tự động trước khi ghi đè.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={isBusy}
              onClick={() => {
                setPendingDbFile(null);
                if (dbInputRef.current) dbInputRef.current.value = '';
              }}
              className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-800 disabled:opacity-50"
            >
              Hủy
            </button>
            <button
              type="button"
              disabled={isBusy}
              onClick={() => void handleConfirmRestoreSqlite()}
              className="flex items-center gap-1.5 rounded-lg bg-amber-500 px-3.5 py-1.5 text-xs font-bold text-slate-950 hover:bg-amber-400 disabled:opacity-50"
            >
              {busyAction === 'import_db' ? (
                <RefreshCw className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Upload className="h-3.5 w-3.5" />
              )}
              <span>{busyAction === 'import_db' ? 'Đang khôi phục...' : 'Xác nhận Khôi Phục'}</span>
            </button>
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="flex flex-col justify-between gap-3 rounded-xl border border-slate-800 bg-[#0a1019] p-4">
          <div className="space-y-1.5">
            <div className="flex items-center gap-1.5 text-xs font-bold text-cyan-300">
              <FileJson className="h-4 w-4" />
              <span>Cấu Hình Cài Đặt (.json)</span>
            </div>
            <p className="text-[11px] leading-relaxed text-slate-400">
              Xuất hoặc nhập nhanh các thiết lập UI (Auto-Bet, Kelly, Steam Guard, Telegram, LLM, Snapshot Retention) mà
              không đụng tới lịch sử cược hay dữ liệu trận đấu.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={isBusy}
              onClick={() => void handleExportJson()}
              className="flex items-center gap-1.5 rounded-lg border border-cyan-500/40 bg-cyan-500/15 px-3 py-1.5 text-xs font-semibold text-cyan-200 transition hover:bg-cyan-500/25 disabled:opacity-50"
            >
              {busyAction === 'export_json' ? (
                <RefreshCw className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Download className="h-3.5 w-3.5" />
              )}
              <span>Xuất Cấu Hình (.json)</span>
            </button>
            <button
              type="button"
              disabled={isBusy}
              onClick={() => jsonInputRef.current?.click()}
              className="flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-semibold text-slate-200 transition hover:border-slate-600 hover:bg-slate-800 disabled:opacity-50"
            >
              {busyAction === 'import_json' ? (
                <RefreshCw className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Upload className="h-3.5 w-3.5" />
              )}
              <span>Nhập Cấu Hình (.json)</span>
            </button>
            <input
              ref={jsonInputRef}
              type="file"
              accept=".json,application/json"
              className="hidden"
              onChange={(e) => void handleJsonFileSelected(e.target.files?.[0] ?? null)}
            />
          </div>
        </div>

        <div className="flex flex-col justify-between gap-3 rounded-xl border border-slate-800 bg-[#0a1019] p-4">
          <div className="space-y-1.5">
            <div className="flex items-center gap-1.5 text-xs font-bold text-emerald-300">
              <Database className="h-4 w-4" />
              <span>Toàn Bộ Cơ Sở Dữ Liệu SQLite (.sqlite3)</span>
            </div>
            <p className="text-[11px] leading-relaxed text-slate-400">
              Đồng bộ trọn gói từ VPS về Local: toàn bộ cài đặt, sổ lệnh cược, tín hiệu, biến động odds CLV và log chi
              phí AI trong 1 file duy nhất.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={isBusy}
              onClick={() => void handleDownloadSqlite()}
              className="flex items-center gap-1.5 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3 py-1.5 text-xs font-semibold text-emerald-200 transition hover:bg-emerald-500/25 disabled:opacity-50"
            >
              {busyAction === 'export_db' ? (
                <RefreshCw className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Download className="h-3.5 w-3.5" />
              )}
              <span>Tải Backup SQLite (.sqlite3)</span>
            </button>
            <button
              type="button"
              disabled={isBusy}
              onClick={() => dbInputRef.current?.click()}
              className="flex items-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-xs font-semibold text-amber-200 transition hover:bg-amber-500/20 disabled:opacity-50"
            >
              <Upload className="h-3.5 w-3.5" />
              <span>Khôi Phục SQLite (.sqlite3)</span>
            </button>
            <input
              ref={dbInputRef}
              type="file"
              accept=".sqlite3,.db,.sqlite"
              className="hidden"
              onChange={(e) => {
                const picked = e.target.files?.[0] ?? null;
                if (picked) {
                  setNotice(null);
                  setPendingDbFile(picked);
                }
              }}
            />
          </div>
        </div>
      </div>
    </section>
  );
}
