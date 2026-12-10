import { useId, useState, type FormEvent } from 'react';
import { api } from '../../api/client';
import type { AppConfig } from '../../types/api';
import { Button } from '../ui/Button';
import { CheckRow, FieldGrid, inputCls, NoticeLine, SettingsBlock, TextField, type InlineNotice } from './fields';

interface TelegramAndSessionPanelProps {
  config: AppConfig;
  onConfigPatch: (patch: Partial<AppConfig>) => void;
  onCredentialsUpdated: () => void;
}

const errText = (err: unknown, fallback: string) => (err instanceof Error ? err.message : fallback);

export function TelegramAndSessionPanel({ config, onConfigPatch, onCredentialsUpdated }: TelegramAndSessionPanelProps) {
  const [testingTg, setTestingTg] = useState(false);
  const [tgNotice, setTgNotice] = useState<InlineNotice | null>(null);
  const [rawJson, setRawJson] = useState('');
  const [userToken, setUserToken] = useState('');
  const [updatingCreds, setUpdatingCreds] = useState(false);
  const [credNotice, setCredNotice] = useState<InlineNotice | null>(null);
  const jsonId = useId();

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

  const notify: { key: keyof AppConfig; label: string; fallback: boolean }[] = [
    { key: 'telegram_notify_on_expiry', label: 'Khi phiên Raybet hết hạn hoặc dính CAPTCHA', fallback: false },
    { key: 'telegram_notify_on_bet', label: 'Mỗi khi Auto-Bet đặt đơn (Dry-Run hoặc LIVE)', fallback: false },
    { key: 'telegram_notify_on_risk', label: 'Khi chạm stop-loss hoặc trần vốn ngày', fallback: false },
    { key: 'telegram_daily_digest_enabled', label: 'Tổng kết ngày lúc 23:55 (P&L, hit rate, CLV, chi phí AI)', fallback: true },
    { key: 'telegram_commands_enabled', label: 'Nhận lệnh /status, /pnl, /bets, /pause, /resume', fallback: false },
  ];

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
              checked={Boolean(config[n.key] ?? n.fallback)}
              onChange={(v) => onConfigPatch({ [n.key]: v })}
            />
          ))}
        </fieldset>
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
