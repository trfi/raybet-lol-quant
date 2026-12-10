import { useState } from 'react';
import { api } from '../../api/client';
import type { AppConfig } from '../../types/api';
import { Button } from '../ui/Button';
import { CheckRow, FieldGrid, NoticeLine, NumberField, SettingsBlock, type InlineNotice } from './fields';

interface SystemOpsPanelProps {
  config: AppConfig;
  onConfigPatch: (patch: Partial<AppConfig>) => void;
}

export function SystemOpsPanel({ config, onConfigPatch }: SystemOpsPanelProps) {
  const [backingUp, setBackingUp] = useState(false);
  const [notice, setNotice] = useState<InlineNotice | null>(null);
  const autoSync = config.auto_sync_bankroll ?? false;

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
