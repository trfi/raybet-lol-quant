import { useCallback, useEffect, useId, useState, type FormEvent } from 'react';
import { api } from '../../api/client';
import type { AppConfig, NewMatchWatcherStatus } from '../../types/api';
import { formatShortTime, formatTimeVi } from '../../utils/format';
import { Button } from '../ui/Button';
import {
  CheckRow,
  FieldGrid,
  inputCls,
  NoticeLine,
  NumberField,
  SettingsBlock,
  TextField,
  type InlineNotice,
} from './fields';

interface TelegramAndSessionPanelProps {
  config: AppConfig;
  watcherRefreshKey?: string;
  onConfigPatch: (patch: Partial<AppConfig>) => void;
  onCredentialsUpdated: () => void;
}

const errText = (err: unknown, fallback: string) => (err instanceof Error ? err.message : fallback);

export function TelegramAndSessionPanel({
  config,
  watcherRefreshKey = '',
  onConfigPatch,
  onCredentialsUpdated,
}: TelegramAndSessionPanelProps) {
  const [testingTg, setTestingTg] = useState(false);
  const [tgNotice, setTgNotice] = useState<InlineNotice | null>(null);
  const [watcherStatus, setWatcherStatus] = useState<NewMatchWatcherStatus | null>(null);
  const [checkingMatches, setCheckingMatches] = useState(false);
  const [watcherNotice, setWatcherNotice] = useState<InlineNotice | null>(null);
  const [rawJson, setRawJson] = useState('');
  const [userToken, setUserToken] = useState('');
  const [updatingCreds, setUpdatingCreds] = useState(false);
  const [credNotice, setCredNotice] = useState<InlineNotice | null>(null);
  const jsonId = useId();

  const loadWatcherStatus = useCallback(() => {
    api
      .getNewMatchWatcherStatus()
      .then(setWatcherStatus)
      .catch(() => {});
  }, []);

  useEffect(() => {
    loadWatcherStatus();
  }, [loadWatcherStatus, watcherRefreshKey]);

  const testTelegram = async () => {
    setTestingTg(true);
    setTgNotice(null);
    try {
      const res = await api.testTelegram();
      setTgNotice({ ok: res.ok, text: res.message });
    } catch (err) {
      setTgNotice({ ok: false, text: errText(err, 'Gửi thử Telegram thất bại') });
    } finally {
      setTestingTg(false);
    }
  };

  const checkNewMatchesNow = async () => {
    setCheckingMatches(true);
    setWatcherNotice(null);
    try {
      const res = await api.checkNewMatchesNow();
      setWatcherStatus(res.watcher);
      setWatcherNotice({
        ok: res.ok,
        text: res.message,
        detail:
          res.filtered_showmatch_count > 0
            ? `Đã bỏ qua ${res.filtered_showmatch_count} trận showmatch/amateur.`
            : undefined,
      });
    } catch (err) {
      setWatcherNotice({ ok: false, text: errText(err, 'Quét thử trận LOL mới thất bại') });
    } finally {
      setCheckingMatches(false);
    }
  };

  const updateCreds = async (e: FormEvent) => {
    e.preventDefault();
    if (!rawJson.trim() && !userToken.trim()) {
      setCredNotice({ ok: false, text: 'Dán nội dung localStorage.json hoặc nhập userToken mới.' });
      return;
    }
    setUpdatingCreds(true);
    setCredNotice(null);
    try {
      const res = await api.updateRaybetCredentials({
        local_storage_json: rawJson.trim() || undefined,
        user_token: userToken.trim() || undefined,
      });
      setCredNotice({ ok: res.ok, text: res.message });
      if (res.ok) {
        setRawJson('');
        setUserToken('');
        onCredentialsUpdated();
      }
    } catch (err) {
      setCredNotice({ ok: false, text: errText(err, 'Cập nhật phiên Raybet thất bại') });
    } finally {
      setUpdatingCreds(false);
    }
  };

  const notify: { key: keyof AppConfig; label: string; hint?: string; fallback: boolean }[] = [
    { key: 'telegram_notify_on_expiry', label: 'Khi phiên Raybet hết hạn hoặc dính CAPTCHA', fallback: false },
    { key: 'telegram_notify_on_bet', label: 'Mỗi khi Auto-Bet đặt đơn (Dry-Run hoặc LIVE)', fallback: false },
    { key: 'telegram_notify_on_risk', label: 'Khi chạm stop-loss hoặc trần vốn ngày', fallback: false },
    { key: 'telegram_daily_digest_enabled', label: 'Tổng kết ngày lúc 23:55 (P&L, hit rate, CLV, chi phí AI)', fallback: true },
    {
      key: 'telegram_commands_enabled',
      label: 'Bật điều khiển 2 chiều qua lệnh Telegram (tự đăng ký menu /)',
      hint: 'Hỗ trợ /help, /status, /signals, /matches, /bets, /pnl, /health, /checknew, /watch, /scan, /autoscan, /pause, /resume.',
      fallback: false,
    },
  ];

  const watcherInterval = Number(config.new_match_scan_interval_minutes ?? 10);
  const watcherEnabled = Boolean(config.telegram_notify_new_matches ?? false);
  const watcherStateLabel = watcherStatus
    ? watcherStatus.enabled
      ? `Đang chạy mỗi ${watcherStatus.interval_minutes} phút`
      : watcherStatus.watcher_enabled && !watcherStatus.telegram_enabled
        ? 'Chờ bật công tắc tổng Telegram'
        : 'Đang tắt'
    : 'Đang tải trạng thái...';

  return (
    <>
      <SettingsBlock
        title="Cảnh báo Telegram"
        actions={
          <Button variant="outline" size="sm" disabled={testingTg} onClick={testTelegram}>
            {testingTg ? 'Đang gửi...' : 'Gửi tin thử'}
          </Button>
        }
        description="Gửi tin thử dùng cấu hình đã lưu, không dùng bản nháp chưa lưu."
      >
        <NoticeLine notice={tgNotice} />
        <CheckRow label="Bật thông báo Telegram" checked={config.telegram_enabled} onChange={(v) => onConfigPatch({ telegram_enabled: v })} />
        <div className="mt-2">
          <FieldGrid>
            <TextField
              label="Bot token"
              type="password"
              placeholder="123456:ABC-DEF..."
              value={config.telegram_bot_token}
              onChange={(v) => onConfigPatch({ telegram_bot_token: v })}
            />
            <TextField
              label="Chat ID"
              placeholder="-100123456789"
              value={config.telegram_chat_id}
              onChange={(v) => onConfigPatch({ telegram_chat_id: v })}
            />
          </FieldGrid>
        </div>
        <fieldset className="m-0 mt-4 border-0 p-0">
          <legend className="mb-1 text-[15px] font-semibold">Báo khi</legend>
          {notify.map((n) => (
            <CheckRow
              key={n.key}
              label={n.label}
              hint={n.hint}
              checked={Boolean(config[n.key] ?? n.fallback)}
              onChange={(v) => onConfigPatch({ [n.key]: v })}
            />
          ))}
        </fieldset>

        <div className="mt-5 border-t border-line pt-4">
          <div className="mb-2 flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0 max-w-2xl">
              <h3 className="m-0 text-[15px] font-semibold">Quét trận LOL mới (độc lập với Auto-Scan)</h3>
              <p className="m-0 mt-1 text-[13px] text-muted">
                Bộ quét nhẹ riêng biệt chỉ gọi danh sách trận sắp đấu trên Raybet, tự lọc bỏ showmatch/amateur và vẫn chạy khi Auto-Scan tạm dừng.
              </p>
            </div>
            <Button variant="outline" size="sm" disabled={checkingMatches || watcherStatus?.running} onClick={checkNewMatchesNow}>
              {checkingMatches || watcherStatus?.running ? 'Đang quét...' : 'Quét thử ngay'}
            </Button>
          </div>

          <NoticeLine notice={watcherNotice} />

          <CheckRow
            label="Báo Telegram khi phát hiện trận LOL mới"
            hint="Phụ thuộc công tắc tổng Bật thông báo Telegram ở trên. Lần chạy đầu chỉ ghi nhận mốc, không gửi trận cũ."
            checked={watcherEnabled}
            onChange={(v) => onConfigPatch({ telegram_notify_new_matches: v })}
          />

          <div className="mt-2 max-w-xs">
            <NumberField
              label="Chu kỳ quét trận mới (phút)"
              value={watcherInterval}
              min={1}
              max={120}
              step={1}
              hint="Mặc định 10 phút (từ 1 đến 120 phút)."
              onChange={(v) => {
                if (Number.isFinite(v)) {
                  onConfigPatch({ new_match_scan_interval_minutes: Math.max(1, Math.min(120, Math.round(v))) });
                }
              }}
            />
          </div>

          <div className="mt-3 border border-line bg-bg px-3.5 py-3 text-[13.5px]">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
              <span>
                Trạng thái:{' '}
                <strong className={watcherStatus?.enabled ? 'text-pos' : 'text-fg'}>{watcherStateLabel}</strong>
              </span>
              {watcherStatus && (
                <>
                  <span>
                    Đã ghi nhớ: <strong className="num text-fg">{watcherStatus.known_matches_count}</strong> trận
                  </span>
                  {watcherStatus.last_checked_at && (
                    <span className="text-muted">
                      Quét gần nhất: <strong className="num text-fg">{formatTimeVi(watcherStatus.last_checked_at)}</strong>
                    </span>
                  )}
                  {watcherStatus.enabled && watcherStatus.next_run_at && (
                    <span className="text-muted">
                      Lần tới: <strong className="num text-cobalt-text">{formatShortTime(watcherStatus.next_run_at)}</strong>
                    </span>
                  )}
                </>
              )}
            </div>
            {watcherStatus?.last_message && (
              <p className={`m-0 mt-1.5 text-[13px] ${watcherStatus.last_status === 'error' ? 'text-live-text' : 'text-muted'}`}>
                {watcherStatus.last_message}
              </p>
            )}
          </div>
        </div>
      </SettingsBlock>

      <SettingsBlock
        title="Cập nhật phiên Raybet"
        description="Khi userToken hết hạn, mở Raybet trên trình duyệt, copy JSON trong localStorage (hoặc chỉ userToken) và dán vào đây. Không cần SSH hay khởi động lại container. Mục này lưu riêng, không qua nút Lưu chung."
      >
        <form onSubmit={updateCreds} className="grid gap-4">
          <NoticeLine notice={credNotice} />
          <div className="grid gap-1.5">
            <label htmlFor={jsonId} className="text-[13.5px] text-muted">
              JSON từ localStorage (khuyến nghị)
            </label>
            <textarea
              id={jsonId}
              rows={4}
              spellCheck={false}
              value={rawJson}
              onChange={(e) => setRawJson(e.target.value)}
              placeholder='{"userToken": "...", "JWT": "...", "deviceId": "..."}'
              className={`${inputCls} py-2 font-mono text-[13px]`}
            />
          </div>
          <TextField label="Hoặc chỉ userToken mới" type="password" value={userToken} onChange={setUserToken} />
          <div>
            <Button type="submit" variant="primary" disabled={updatingCreds}>
              {updatingCreds ? 'Đang xác thực...' : 'Xác thực và lưu phiên'}
            </Button>
          </div>
        </form>
      </SettingsBlock>
    </>
  );
}
