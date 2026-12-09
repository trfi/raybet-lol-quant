import { useState } from 'react';
import { Check, CheckCircle2, Globe, Play, RotateCcw, Server, XCircle } from 'lucide-react';
import { api } from '../../api/client';
import type { AppConfig, ProxyPoolEntry, ProxyTestResponse } from '../../types/api';

interface ProxySettingsPanelProps {
  config: AppConfig;
  proxyText: string;
  onProxyTextChange: (next: string) => void;
  onConfigPatch: (patch: Partial<AppConfig>) => void;
  onPoolStatusUpdated: (entries: ProxyPoolEntry[]) => void;
}

export function buildProxyTextFromConfig(config: AppConfig): string {
  const list = Array.isArray(config.proxy_urls)
    ? config.proxy_urls.map((item) => item.trim()).filter((item) => item.length > 0)
    : [];
  if (list.length > 0) return list.join('\n');
  return config.proxy_url?.trim() ? config.proxy_url.trim() : '';
}

export function parseProxyLinesFromText(raw: string): string[] {
  return raw
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.length > 0 && !line.startsWith('#'));
}

export function ProxySettingsPanel({
  config,
  proxyText,
  onProxyTextChange,
  onConfigPatch,
  onPoolStatusUpdated,
}: ProxySettingsPanelProps) {
  const [resetting, setResetting] = useState(false);
  const [testingIndex, setTestingIndex] = useState<number | null>(null);
  const [selectingIndex, setSelectingIndex] = useState<number | null>(null);
  const [testResults, setTestResults] = useState<Record<number, ProxyTestResponse>>({});
  const [poolNotice, setPoolNotice] = useState<{ ok: boolean; text: string } | null>(null);

  const poolEntries = config.proxy_pool_status ?? [];

  const handleResetPool = async () => {
    setResetting(true);
    setPoolNotice(null);
    try {
      const res = await api.resetProxyPool();
      const nextEntries = Array.isArray(res)
        ? res
        : Array.isArray(res.proxy_pool_status)
          ? res.proxy_pool_status
          : null;
      if (nextEntries) {
        onPoolStatusUpdated(nextEntries);
      }
      setTestResults({});
      setPoolNotice({
        ok: true,
        text: res.message || 'Đã đặt lại trạng thái & bộ đếm lỗi của cụm Proxy.',
      });
    } catch (err) {
      setPoolNotice({
        ok: false,
        text: err instanceof Error ? err.message : 'Đặt lại trạng thái Proxy thất bại',
      });
    } finally {
      setResetting(false);
    }
  };

  const handleTestProxy = async (index: number) => {
    setTestingIndex(index);
    setPoolNotice(null);
    try {
      const res = await api.testProxy(index);
      setTestResults((prev) => ({ ...prev, [index]: res }));
      if (Array.isArray(res.proxy_pool_status)) {
        onPoolStatusUpdated(res.proxy_pool_status);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Kiểm tra proxy thất bại';
      setPoolNotice({ ok: false, text: msg });
    } finally {
      setTestingIndex(null);
    }
  };

  const handleSelectProxy = async (index: number) => {
    setSelectingIndex(index);
    setPoolNotice(null);
    try {
      const res = await api.selectProxy(index);
      if (Array.isArray(res.proxy_pool_status)) {
        onPoolStatusUpdated(res.proxy_pool_status);
      }
      setPoolNotice({ ok: true, text: res.message });
    } catch (err) {
      setPoolNotice({
        ok: false,
        text: err instanceof Error ? err.message : 'Không thể chuyển sang proxy đã chọn',
      });
    } finally {
      setSelectingIndex(null);
    }
  };

  return (
    <div className="space-y-3 rounded-xl border border-slate-800 bg-[#0a1019] p-3.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-xs font-semibold text-cyan-300">
          <Globe className="h-3.5 w-3.5" />
          <span>Proxy Mạng (Tĩnh / Xoay / Dự phòng)</span>
        </div>
        <label className="flex cursor-pointer items-center gap-2 rounded-lg border border-slate-800 bg-slate-950 px-3 py-1.5 text-xs text-slate-200">
          <input
            type="checkbox"
            checked={config.proxy_enabled}
            onChange={(e) => onConfigPatch({ proxy_enabled: e.target.checked })}
            className="accent-cyan-400"
          />
          <span>Bật Proxy</span>
        </label>
      </div>

      <div className="space-y-1.5">
        <label className="block text-[11px] font-medium text-slate-300">
          Danh sách Proxy (tự động chuyển dự phòng khi lỗi)
        </label>
        <textarea
          aria-label="Danh sách Proxy"
          rows={4}
          spellCheck={false}
          value={proxyText}
          onChange={(e) => onProxyTextChange(e.target.value)}
          placeholder={'192.0.2.10:8080:user:pass\nhttp://user:pass@192.0.2.11:8080\nsocks5://user:pass@192.0.2.12:1080'}
          className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono-num text-xs leading-relaxed text-white placeholder:text-slate-600 focus:border-cyan-400 focus:outline-none"
        />
        <p className="text-[11px] leading-relaxed text-slate-400">
          Mỗi dòng 1 proxy: <span className="text-slate-300">dòng 1 = proxy chính</span>,{' '}
          <span className="text-slate-300">dòng 2+ = proxy dự phòng</span>. Hỗ trợ định dạng:{' '}
          <code className="text-cyan-300/90">http://user:pass@host:port</code>,{' '}
          <code className="text-cyan-300/90">socks5://user:pass@host:port</code>,{' '}
          <code className="text-cyan-300/90">host:port:user:pass</code> (VD:{' '}
          <code className="text-slate-300">192.0.2.10:8080:user:pass</code>), hoặc{' '}
          <code className="text-cyan-300/90">host:port</code>. Các dòng giữ nguyên <code className="text-slate-300">****</code> sẽ không ghi đè mật khẩu đã lưu.
        </p>
      </div>

      <div className="space-y-2 border-t border-slate-800/80 pt-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 text-[11px] font-semibold text-slate-300">
            <Server className="h-3.5 w-3.5 text-slate-400" />
            <span>Trạng thái cụm Proxy</span>
            <span className="rounded bg-slate-900 px-1.5 py-0.5 font-mono-num text-[10px] text-slate-400">
              {poolEntries.length}
            </span>
          </div>
          <button
            type="button"
            onClick={handleResetPool}
            disabled={resetting}
            className="flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] font-semibold text-slate-200 transition hover:border-cyan-500/50 hover:bg-slate-800 disabled:opacity-50"
          >
            <RotateCcw className={`h-3 w-3 ${resetting ? 'animate-spin' : ''}`} />
            <span>{resetting ? 'Đang đặt lại...' : 'Đặt lại trạng thái Proxy'}</span>
          </button>
        </div>

        {poolNotice && (
          <div
            className={`flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[11px] ${
              poolNotice.ok
                ? 'border-emerald-500/35 bg-emerald-950/30 text-emerald-200'
                : 'border-rose-500/35 bg-rose-950/30 text-rose-200'
            }`}
          >
            {poolNotice.ok && <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-400" />}
            <span>{poolNotice.text}</span>
          </div>
        )}

        {poolEntries.length === 0 ? (
          <div className="rounded-lg border border-slate-800/80 bg-slate-950/60 px-3 py-2 text-[11px] text-slate-500">
            {config.proxy_enabled
              ? 'Chưa có proxy hợp lệ nào trong cụm hoạt động. Nhập danh sách proxy ở trên rồi nhấn Lưu Cấu Hình.'
              : 'Proxy đang tắt — hệ thống kết nối trực tiếp tới Raybet & nguồn dữ liệu LoL.'}
          </div>
        ) : (
          <div className="space-y-1.5">
            {poolEntries.map((entry) => {
              const inCooldown = !entry.healthy || entry.cooldown_remaining_sec > 0;
              const cooldownSec = Math.max(0, Math.ceil(entry.cooldown_remaining_sec));
              const isSevere = entry.failure_count >= 3;
              return (
                <div
                  key={`${entry.index}-${entry.proxy}`}
                  className="rounded-lg border border-slate-800 bg-slate-950/80 px-2.5 py-2 text-[11px]"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex min-w-0 items-center gap-2">
                      <span className="shrink-0 rounded bg-slate-800 px-1.5 py-0.5 font-mono-num text-[10px] font-bold text-slate-300">
                        #{entry.index + 1}
                      </span>
                      <span className="truncate font-mono-num text-slate-200" title={entry.proxy}>
                        {entry.proxy}
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {entry.is_active && (
                        <span className="rounded-full border border-emerald-500/35 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-bold text-emerald-300">
                          Đang dùng
                        </span>
                      )}
                      {inCooldown ? (
                        <span
                          className={`rounded-full border px-2 py-0.5 font-mono-num text-[10px] font-semibold ${
                            isSevere
                              ? 'border-rose-500/35 bg-rose-500/15 text-rose-300'
                              : 'border-amber-500/35 bg-amber-500/15 text-amber-300'
                          }`}
                        >
                          {cooldownSec > 0
                            ? `Tạm nghỉ ${cooldownSec}s (Lỗi ${entry.failure_count} lần)`
                            : `Lỗi (${entry.failure_count} lần)`}
                        </span>
                      ) : (
                        !entry.is_active && (
                          <span className="rounded-full border border-slate-700 bg-slate-900 px-2 py-0.5 text-[10px] font-semibold text-slate-300">
                            Dự phòng sẵn sàng
                          </span>
                        )
                      )}
                      {!entry.is_active && (
                        <button
                          type="button"
                          onClick={() => void handleSelectProxy(entry.index)}
                          disabled={selectingIndex !== null || testingIndex === entry.index}
                          className="inline-flex items-center gap-1 rounded-md border border-cyan-500/40 bg-cyan-500/10 px-2 py-0.5 text-[10px] font-semibold text-cyan-200 transition hover:bg-cyan-500/20 disabled:opacity-50"
                        >
                          <Check className="h-3 w-3" />
                          <span>{selectingIndex === entry.index ? 'Đang chọn...' : 'Dùng'}</span>
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => void handleTestProxy(entry.index)}
                        disabled={testingIndex !== null || selectingIndex === entry.index}
                        className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2 py-0.5 text-[10px] font-semibold text-slate-200 transition hover:border-cyan-500/50 hover:bg-slate-800 disabled:opacity-50"
                      >
                        <Play
                          className={`h-2.5 w-2.5 ${testingIndex === entry.index ? 'animate-pulse text-cyan-300' : ''}`}
                        />
                        <span>{testingIndex === entry.index ? 'Đang test...' : 'Test'}</span>
                      </button>
                    </div>
                  </div>
                  {testResults[entry.index] && (
                    <div
                      className={`mt-1.5 flex items-center gap-1.5 rounded border px-2 py-1 text-[10px] ${
                        testResults[entry.index].ok
                          ? 'border-emerald-500/30 bg-emerald-950/30 text-emerald-200'
                          : 'border-rose-500/30 bg-rose-950/30 text-rose-200'
                      }`}
                    >
                      {testResults[entry.index].ok ? (
                        <CheckCircle2 className="h-3 w-3 shrink-0 text-emerald-400" />
                      ) : (
                        <XCircle className="h-3 w-3 shrink-0 text-rose-400" />
                      )}
                      <span className="truncate font-mono-num" title={testResults[entry.index].message}>
                        {testResults[entry.index].message}
                      </span>
                    </div>
                  )}
                  {entry.last_error && (
                    <div className="mt-1 truncate text-[10px] text-rose-300/80" title={entry.last_error}>
                      Lỗi gần nhất: {entry.last_error}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
