import { useRef, useState } from 'react';
import { api } from '../../api/client';
import type { AppConfig } from '../../types/api';
import { Button } from '../ui/Button';
import { Modal } from '../ui/Modal';
import { CheckRow, NoticeLine, SettingsBlock, type InlineNotice } from './fields';

interface DataSyncPanelProps {
  onSynced: (updatedConfig: AppConfig) => void;
}

type Action = 'export_json' | 'import_json' | 'export_db' | 'import_db';

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

const errText = (err: unknown, fallback: string) => (err instanceof Error ? err.message : fallback);

export function DataSyncPanel({ onSynced }: DataSyncPanelProps) {
  const [safeMode, setSafeMode] = useState(true);
  const [busy, setBusy] = useState<Action | null>(null);
  const [pendingDbFile, setPendingDbFile] = useState<File | null>(null);
  const [notice, setNotice] = useState<InlineNotice | null>(null);
  const jsonInputRef = useRef<HTMLInputElement | null>(null);
  const dbInputRef = useRef<HTMLInputElement | null>(null);

  const run = async (action: Action, work: () => Promise<InlineNotice>, fallback: string) => {
    setBusy(action);
    setNotice(null);
    try {
      setNotice(await work());
    } catch (err) {
      setNotice({ ok: false, text: errText(err, fallback) });
    } finally {
      setBusy(null);
    }
  };

  const exportJson = () =>
    run(
      'export_json',
      async () => ({
        ok: true,
        text: `Đã xuất file cấu hình (${await api.downloadConfigJson()}).`,
        detail: 'Token Telegram và mật khẩu proxy được che bằng **** trong file.',
      }),
      'Xuất cấu hình JSON thất bại',
    );

  const importJson = (file: File | null) => {
    if (!file) return;
    void run(
      'import_json',
      async () => {
        let parsed: unknown;
        try {
          parsed = JSON.parse(await file.text());
        } catch {
          throw new Error('File không phải JSON hợp lệ.');
        }
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('Nội dung JSON phải là một object cấu hình.');
        const record = parsed as Record<string, unknown>;
        const settings =
          record.settings && typeof record.settings === 'object' && !Array.isArray(record.settings)
            ? (record.settings as Record<string, unknown>)
            : record;
        const res = await api.importConfigJson(settings, safeMode);
        onSynced(res.config);
        const details: string[] = [];
        if (res.skipped_masked_secrets.length > 0) details.push(`Giữ secret hiện tại (${res.skipped_masked_secrets.join(', ')})`);
        if (res.ignored_keys.length > 0) details.push(`Bỏ qua ${res.ignored_keys.length} khóa không hỗ trợ`);
        return { ok: true, text: res.message, detail: details.join(' · ') || undefined };
      },
      'Nhập cấu hình JSON thất bại',
    ).finally(() => {
      if (jsonInputRef.current) jsonInputRef.current.value = '';
    });
  };

  const exportDb = () =>
    run(
      'export_db',
      async () => ({
        ok: true,
        text: `Đã tải bản sao lưu SQLite (${await api.downloadSqliteBackup()}).`,
        detail: 'Gồm cài đặt, sổ lệnh, signal, biến động odds và log chi phí AI.',
      }),
      'Tải bản sao lưu SQLite thất bại',
    );

  const clearPendingDb = () => {
    setPendingDbFile(null);
    if (dbInputRef.current) dbInputRef.current.value = '';
  };

  const restoreDb = () => {
    const file = pendingDbFile;
    if (!file) return;
    setPendingDbFile(null);
    void run(
      'import_db',
      async () => {
        const res = await api.restoreSqliteBackup(file, safeMode);
        onSynced(res.config);
        const tables = Object.entries(res.tables_restored)
          .map(([k, v]) => `${k}: ${v}`)
          .join(', ');
        const parts = [res.pre_restore_backup && `Đã sao lưu DB cũ: ${res.pre_restore_backup}`, tables && `Bảng khôi phục: ${tables}`].filter(Boolean);
        return { ok: true, text: res.message, detail: parts.join(' · ') || undefined };
      },
      'Khôi phục SQLite thất bại',
    ).finally(() => {
      if (dbInputRef.current) dbInputRef.current.value = '';
    });
  };

  const isBusy = busy !== null;

  return (
    <SettingsBlock
      title="Xuất và nhập dữ liệu"
      description="Đồng bộ giữa VPS và máy local. API key và phiên Raybet nằm riêng trong .env và data/, không đi theo các file này."
    >
      <CheckRow
        label="Import an toàn (khuyến nghị)"
        hint="Sau khi nhập, tự tắt Auto-Bet, quyền gửi lệnh LIVE, Telegram polling, SocketCluster và chuyển về DRY-RUN để máy này không đặt trùng với VPS."
        checked={safeMode}
        onChange={setSafeMode}
      />
      <div className="mt-3">
        <NoticeLine notice={notice} />
      </div>

      <div className="mt-2 grid gap-4 lg:grid-cols-2">
        <div className="bg-raise p-4">
          <h3 className="m-0 font-display text-lg font-bold">Cấu hình (.json)</h3>
          <p className="m-0 mt-1 text-[13.5px] text-muted">Chỉ các thiết lập (Auto-Bet, Kelly, Telegram, LLM, lưu trữ), không đụng tới sổ lệnh hay dữ liệu trận.</p>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button variant="outline" size="sm" disabled={isBusy} onClick={() => void exportJson()}>
              {busy === 'export_json' ? 'Đang xuất...' : 'Xuất'}
            </Button>
            <Button variant="outline" size="sm" disabled={isBusy} onClick={() => jsonInputRef.current?.click()}>
              {busy === 'import_json' ? 'Đang nhập...' : 'Nhập từ file'}
            </Button>
            <input
              ref={jsonInputRef}
              type="file"
              accept=".json,application/json"
              className="hidden"
              tabIndex={-1}
              aria-hidden="true"
              onChange={(e) => importJson(e.target.files?.[0] ?? null)}
            />
          </div>
        </div>

        <div className="bg-raise p-4">
          <h3 className="m-0 font-display text-lg font-bold">Toàn bộ SQLite (.sqlite3)</h3>
          <p className="m-0 mt-1 text-[13.5px] text-muted">Trọn gói cài đặt, sổ lệnh, signal, odds CLV và log chi phí AI trong một file.</p>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button variant="outline" size="sm" disabled={isBusy} onClick={() => void exportDb()}>
              {busy === 'export_db' ? 'Đang tạo...' : 'Tải bản sao lưu'}
            </Button>
            <Button variant="outline" size="sm" disabled={isBusy} onClick={() => dbInputRef.current?.click()}>
              {busy === 'import_db' ? 'Đang khôi phục...' : 'Khôi phục từ file'}
            </Button>
            <input
              ref={dbInputRef}
              type="file"
              accept=".sqlite3,.db,.sqlite"
              className="hidden"
              tabIndex={-1}
              aria-hidden="true"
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

      <Modal
        open={pendingDbFile != null}
        title="Ghi đè toàn bộ SQLite?"
        onClose={clearPendingDb}
        footer={
          <>
            <Button onClick={clearPendingDb}>Hủy</Button>
            <Button variant="light" onClick={restoreDb}>
              Khôi phục
            </Button>
          </>
        }
      >
        {pendingDbFile && (
          <div className="grid gap-2 text-[14px]">
            <p className="m-0">
              File <b className="break-all">{pendingDbFile.name}</b> ({formatFileSize(pendingDbFile.size)}).
            </p>
            <p className="m-0">
              {safeMode
                ? 'Import an toàn đang bật: Auto-Bet và LIVE sẽ bị tắt sau khi khôi phục.'
                : 'Import an toàn đang tắt: giữ nguyên trạng thái Auto-Bet và LIVE trong file, kể cả khi file bật LIVE.'}
            </p>
            <p className="m-0 text-muted">DB hiện tại được tự sao lưu trước khi ghi đè.</p>
          </div>
        )}
      </Modal>
    </SettingsBlock>
  );
}
