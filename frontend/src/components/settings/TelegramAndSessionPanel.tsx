import { useState } from 'react';
import { Bell, CheckCircle2, KeyRound, Save, Send } from 'lucide-react';
import { api, ApiError } from '../../api/client';
import type { AppConfig } from '../../types/api';

interface TelegramAndSessionPanelProps {
  config: AppConfig;
  onConfigPatch: (patch: Partial<AppConfig>) => void;
  onSaveTelegram: () => Promise<void>;
  onCredentialsUpdated: () => void;
}

export function TelegramAndSessionPanel({
  config,
  onConfigPatch,
  onSaveTelegram,
  onCredentialsUpdated,
}: TelegramAndSessionPanelProps) {
  const [testingTg, setTestingTg] = useState(false);
  const [savingTg, setSavingTg] = useState(false);
  const [tgNotice, setTgNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const [rawJson, setRawJson] = useState('');
  const [userToken, setUserToken] = useState('');
  const [updatingCreds, setUpdatingCreds] = useState(false);
  const [credNotice, setCredNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const handleSaveTg = async () => {
    setSavingTg(true);
    setTgNotice(null);
    try {
      await onSaveTelegram();
      setTgNotice({ ok: true, text: 'Đã lưu cấu hình cảnh báo Telegram.' });
    } catch (err) {
      setTgNotice({ ok: false, text: err instanceof Error ? err.message : 'Lưu Telegram thất bại' });
    } finally {
      setSavingTg(false);
    }
  };

  const handleTestTg = async () => {
    setTestingTg(true);
    setTgNotice(null);
    try {
      const res = await api.testTelegram();
      setTgNotice({ ok: res.ok, text: res.message });
    } catch (err) {
      setTgNotice({
        ok: false,
        text: err instanceof ApiError || err instanceof Error ? err.message : 'Gửi thử Telegram thất bại',
      });
    } finally {
      setTestingTg(false);
    }
  };

  const handleUpdateCreds = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!rawJson.trim() && !userToken.trim()) {
      setCredNotice({ ok: false, text: 'Vui lòng dán nội dung localStorage.json hoặc nhập userToken mới.' });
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
      setCredNotice({
        ok: false,
        text: err instanceof ApiError || err instanceof Error ? err.message : 'Cập nhật phiên Raybet thất bại',
      });
    } finally {
      setUpdatingCreds(false);
    }
  };

  return (
    <div id="session-updater-panel" className="grid grid-cols-1 gap-4 xl:grid-cols-2">
      <section className="space-y-3.5 rounded-xl border border-slate-800/90 bg-[#0e1622] p-5">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
          <div className="flex items-center gap-2">
            <Bell className="h-4 w-4 text-sky-400" />
            <h2 className="text-sm font-bold text-white">Cảnh Báo Telegram Bot (24/7)</h2>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleTestTg}
              disabled={testingTg}
              className="flex items-center gap-1 rounded-lg border border-sky-500/40 bg-sky-500/15 px-3 py-1.5 text-xs font-semibold text-sky-200 hover:bg-sky-500/25 disabled:opacity-50"
            >
              <Send className="h-3.5 w-3.5" />
              <span>{testingTg ? 'Đang gửi...' : 'Gửi Tin Nhắn Thử'}</span>
            </button>
            <button
              type="button"
              onClick={handleSaveTg}
              disabled={savingTg}
              className="flex items-center gap-1 rounded-lg bg-cyan-500 px-3 py-1.5 text-xs font-bold text-slate-950 hover:bg-cyan-400 disabled:opacity-50"
            >
              <Save className="h-3.5 w-3.5" />
              <span>Lưu</span>
            </button>
          </div>
        </div>

        {tgNotice && (
          <div
            className={`flex items-center gap-2 rounded-lg border px-3 py-2 text-xs ${
              tgNotice.ok
                ? 'border-emerald-500/40 bg-emerald-950/30 text-emerald-200'
                : 'border-rose-500/40 bg-rose-950/30 text-rose-200'
            }`}
          >
            {tgNotice.ok && <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />}
            <span>{tgNotice.text}</span>
          </div>
        )}

        <label className="flex items-center gap-2 text-xs font-semibold text-slate-200">
          <input
            type="checkbox"
            checked={config.telegram_enabled}
            onChange={(e) => onConfigPatch({ telegram_enabled: e.target.checked })}
            className="accent-sky-400"
          />
          <span>Bật thông báo Telegram tự động</span>
        </label>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <label className="space-y-1 text-xs">
            <span className="text-slate-400">Telegram Bot Token</span>
            <input
              type="password"
              value={config.telegram_bot_token}
              onChange={(e) => onConfigPatch({ telegram_bot_token: e.target.value })}
              placeholder="123456:ABC-DEF..."
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono-num text-xs text-white focus:border-sky-400 focus:outline-none"
            />
          </label>
          <label className="space-y-1 text-xs">
            <span className="text-slate-400">Telegram Chat ID</span>
            <input
              type="text"
              value={config.telegram_chat_id}
              onChange={(e) => onConfigPatch({ telegram_chat_id: e.target.value })}
              placeholder="-100123456789 hoặc 612345678"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono-num text-xs text-white focus:border-sky-400 focus:outline-none"
            />
          </label>
        </div>

        <div className="space-y-2 rounded-lg border border-slate-800 bg-[#0a1019] p-3 text-xs text-slate-300">
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={config.telegram_notify_on_expiry}
              onChange={(e) => onConfigPatch({ telegram_notify_on_expiry: e.target.checked })}
              className="accent-sky-400"
            />
            <span>Báo ngay khi hết hạn phiên Raybet / dính CAPTCHA</span>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={config.telegram_notify_on_bet}
              onChange={(e) => onConfigPatch({ telegram_notify_on_bet: e.target.checked })}
              className="accent-sky-400"
            />
            <span>Báo mỗi khi Auto-Bet tự vào lệnh (Dry-Run / Live)</span>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={config.telegram_notify_on_risk}
              onChange={(e) => onConfigPatch({ telegram_notify_on_risk: e.target.checked })}
              className="accent-sky-400"
            />
            <span>Báo khi chạm Daily Stop-Loss hoặc trần vốn ngày</span>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={config.telegram_daily_digest_enabled ?? true}
              onChange={(e) => onConfigPatch({ telegram_daily_digest_enabled: e.target.checked })}
              className="accent-sky-400"
            />
            <span>Báo cáo tổng kết ngày 23:55 UTC+7 (P&amp;L, Hit Rate, CLV, chi phí AI)</span>
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={config.telegram_commands_enabled ?? false}
              onChange={(e) => onConfigPatch({ telegram_commands_enabled: e.target.checked })}
              className="accent-sky-400"
            />
            <span>
              Bật lệnh điều khiển 2 chiều (<code>/status</code>, <code>/pnl</code>, <code>/bets</code>,{' '}
              <code>/pause</code>, <code>/resume</code>)
            </span>
          </label>
        </div>
      </section>

      <form onSubmit={handleUpdateCreds} className="space-y-3.5 rounded-xl border border-slate-800/90 bg-[#0e1622] p-5">
        <div className="flex items-center justify-between border-b border-slate-800 pb-3">
          <div className="flex items-center gap-2">
            <KeyRound className="h-4 w-4 text-amber-400" />
            <h2 className="text-sm font-bold text-white">Cập Nhật Nhanh Phiên Raybet (24/7 VPS)</h2>
          </div>
          <button
            type="submit"
            disabled={updatingCreds}
            className="flex items-center gap-1.5 rounded-lg bg-amber-500 px-3.5 py-1.5 text-xs font-bold text-slate-950 hover:bg-amber-400 disabled:opacity-50"
          >
            <KeyRound className="h-3.5 w-3.5" />
            <span>{updatingCreds ? 'Đang xác thực...' : 'Xác Thực & Lưu Token'}</span>
          </button>
        </div>

        <p className="text-[11px] leading-relaxed text-slate-400">
          Khi <code>userToken</code> hết hạn sau nhiều ngày chạy trên Dokploy VPS, chỉ cần mở Raybet trên trình duyệt,
          copy toàn bộ JSON từ <code>localStorage</code> (hoặc nhập <code>userToken</code> mới) và dán vào đây — không
          cần SSH hay khởi động lại container.
        </p>

        {credNotice && (
          <div
            className={`rounded-lg border px-3 py-2 text-xs ${
              credNotice.ok
                ? 'border-emerald-500/40 bg-emerald-950/30 text-emerald-200'
                : 'border-rose-500/40 bg-rose-950/30 text-rose-200'
            }`}
          >
            {credNotice.text}
          </div>
        )}

        <label className="block space-y-1 text-xs">
          <span className="text-slate-400">Dán JSON từ localStorage.json (Khuyến nghị)</span>
          <textarea
            rows={4}
            value={rawJson}
            onChange={(e) => setRawJson(e.target.value)}
            placeholder='{"userToken": "...", "JWT": "...", "deviceId": "..."}'
            className="w-full rounded-lg border border-slate-700 bg-slate-950 p-2.5 font-mono-num text-[11px] text-white focus:border-amber-400 focus:outline-none"
          />
        </label>

        <label className="block space-y-1 text-xs">
          <span className="text-slate-400">Hoặc chỉ nhập userToken mới (Tùy chọn)</span>
          <input
            type="password"
            value={userToken}
            onChange={(e) => setUserToken(e.target.value)}
            placeholder="Dán userToken mới..."
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono-num text-xs text-white focus:border-amber-400 focus:outline-none"
          />
        </label>
      </form>
    </div>
  );
}
