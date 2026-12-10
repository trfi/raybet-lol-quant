import type { ProviderName, ProviderStatus, SystemStatusResponse } from '../../types/api';
import { Button } from '../ui/Button';
import { SettingsBlock } from './fields';

interface ProviderDiagnosticsProps {
  status: SystemStatusResponse | null;
  testingAuth: boolean;
  checkingProvider: ProviderName | null;
  onRefreshAuth: () => void;
  onCheckProvider: (provider: ProviderName) => void;
}

const STATUS: Record<ProviderStatus, { label: string; cls: string }> = {
  healthy: { label: 'Ổn', cls: 'text-fg' },
  degraded: { label: 'Chập chờn', cls: 'text-muted' },
  offline: { label: 'Mất kết nối', cls: 'text-neg' },
  unconfigured: { label: 'Chưa cấu hình', cls: 'text-dim' },
};

export function ProviderDiagnostics({ status, testingAuth, checkingProvider, onRefreshAuth, onCheckProvider }: ProviderDiagnosticsProps) {
  const busy = testingAuth || checkingProvider !== null;
  const providers = status ? (Object.entries(status.providers) as [ProviderName, SystemStatusResponse['providers']['raybet']][]) : [];

  return (
    <SettingsBlock
      title="Kết nối"
      description="JWT Raybet, mật khẩu và API key chỉ nằm trên máy chủ, không bao giờ gửi ra trình duyệt."
      actions={
        <Button variant="outline" size="sm" disabled={busy} onClick={onRefreshAuth}>
          {testingAuth ? 'Đang kiểm tra...' : 'Kiểm tra tất cả'}
        </Button>
      }
    >
      {providers.length === 0 ? (
        <p className="m-0 text-[13.5px] text-muted">Đang tải trạng thái kết nối...</p>
      ) : (
        <ul className="m-0 grid list-none gap-1 p-0">
          {providers.map(([name, info]) => (
            <li key={name} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 bg-raise px-3 py-2.5">
              <div className="min-w-0 flex-1">
                <p className="m-0 flex items-baseline gap-2">
                  <b className="font-display text-[17px] uppercase">{name}</b>
                  <span className={`text-[13.5px] font-semibold ${STATUS[info.status]?.cls ?? 'text-muted'}`}>{STATUS[info.status]?.label ?? info.status}</span>
                  {info.latency_ms != null && <span className="num text-[12.5px] text-muted">{info.latency_ms} ms</span>}
                </p>
                <p className="m-0 break-words text-[13px] text-muted">{info.message}</p>
              </div>
              <Button size="sm" disabled={busy} onClick={() => onCheckProvider(name)}>
                {checkingProvider === name ? 'Đang kiểm tra...' : 'Kiểm tra'}
              </Button>
            </li>
          ))}
        </ul>
      )}
    </SettingsBlock>
  );
}
