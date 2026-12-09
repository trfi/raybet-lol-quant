import { useCallback, useEffect, useState } from 'react';
import { CheckCircle2, Cpu, Globe, Save, Sliders } from 'lucide-react';
import { api } from '../../api/client';
import type {
  AiUsageResponse,
  AppConfig,
  AutoBetStatusResponse,
  LlmModelOption,
  SystemStatusResponse,
} from '../../types/api';
import { AiUsagePanel } from './AiUsagePanel';
import { AutoBetPanel } from './AutoBetPanel';
import { ProviderDiagnostics } from './ProviderDiagnostics';
import { SystemOpsPanel } from './SystemOpsPanel';
import { TelegramAndSessionPanel } from './TelegramAndSessionPanel';

interface SettingsTabProps {
  status: SystemStatusResponse | null;
  autoBetStatus: AutoBetStatusResponse | null;
  refreshTick: number;
  focusSection: string | null;
  onFocusHandled: () => void;
  onConfigSaved: () => void;
}

export function SettingsTab({
  status,
  autoBetStatus,
  refreshTick,
  focusSection,
  onFocusHandled,
  onConfigSaved,
}: SettingsTabProps) {
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [llmModels, setLlmModels] = useState<LlmModelOption[]>([]);
  const [usage, setUsage] = useState<AiUsageResponse | null>(null);
  const [loadingUsage, setLoadingUsage] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testingAuth, setTestingAuth] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadUsage = useCallback(() => {
    setLoadingUsage(true);
    api
      .getAiUsage()
      .then((res) => setUsage(res))
      .catch(() => {})
      .finally(() => setLoadingUsage(false));
  }, []);

  useEffect(() => {
    api
      .getConfig()
      .then((res) => setConfig(res))
      .catch((err) => setError(err instanceof Error ? err.message : 'Không thể tải cấu hình hệ thống'));
    api
      .getLlmModels()
      .then((res) => setLlmModels(res.available_models))
      .catch(() => {});
  }, []);

  useEffect(() => {
    loadUsage();
  }, [loadUsage, refreshTick]);

  useEffect(() => {
    if (!focusSection) return;
    const el = document.getElementById(focusSection);
    if (el) {
      el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      onFocusHandled();
    }
  }, [focusSection, config, onFocusHandled]);

  const patchLocalConfig = (patch: Partial<AppConfig>) => {
    setConfig((prev) => (prev ? { ...prev, ...patch } : prev));
  };

  const persistConfig = async (customNotice?: string) => {
    if (!config) return;
    setSaving(true);
    setNotice(null);
    setError(null);
    try {
      const updated = await api.updateConfig(config);
      setConfig(updated);
      if (customNotice) setNotice(customNotice);
      onConfigSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Lưu cấu hình thất bại');
      throw err;
    } finally {
      setSaving(false);
    }
  };

  const handleRefreshAuth = async () => {
    setTestingAuth(true);
    setNotice(null);
    setError(null);
    try {
      await api.refreshAuth();
      setNotice('Đã kiểm tra phiên đăng nhập Raybet và trạng thái tất cả nhà cung cấp.');
      onConfigSaved();
      loadUsage();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Kiểm tra kết nối thất bại');
    } finally {
      setTestingAuth(false);
    }
  };

  if (!config) {
    return (
      <div className="rounded-xl border border-slate-800 bg-[#0e1622] p-10 text-center text-xs text-slate-400">
        {error ? `Lỗi tải cấu hình: ${error}` : 'Đang tải cấu hình hệ thống...'}
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <AutoBetPanel
        config={config}
        autoBetStatus={autoBetStatus}
        onConfigPatch={patchLocalConfig}
        onSaveAutoBet={() => persistConfig()}
        onRefreshStatus={onConfigSaved}
      />

      <TelegramAndSessionPanel
        config={config}
        onConfigPatch={patchLocalConfig}
        onSaveTelegram={() => persistConfig()}
        onCredentialsUpdated={onConfigSaved}
      />

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[1.2fr_0.8fr]">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void persistConfig('Đã lưu cấu hình & model LLM thành công.').catch(() => {});
          }}
          className="space-y-4 rounded-xl border border-slate-800/90 bg-[#0e1622] p-5"
        >
          <div className="flex items-center justify-between border-b border-slate-800 pb-3">
            <div className="flex items-center gap-2">
              <Sliders className="h-4 w-4 text-cyan-400" />
              <h2 className="text-sm font-bold text-white">Cấu Hình LLM, Proxy, Vốn Kelly &amp; Ngưỡng Tín Hiệu</h2>
            </div>
            <button
              type="submit"
              disabled={saving}
              className="flex items-center gap-1.5 rounded-lg bg-cyan-500 px-4 py-1.5 text-xs font-bold text-slate-950 hover:bg-cyan-400 disabled:opacity-50"
            >
              <Save className="h-3.5 w-3.5" />
              <span>{saving ? 'Đang lưu...' : 'Lưu Cấu Hình'}</span>
            </button>
          </div>

          {notice && (
            <div className="flex items-center gap-2 rounded-lg border border-emerald-500/40 bg-emerald-950/30 px-3 py-2 text-xs text-emerald-200">
              <CheckCircle2 className="h-4 w-4 text-emerald-400" />
              <span>{notice}</span>
            </div>
          )}
          {error && (
            <div className="rounded-lg border border-rose-500/40 bg-rose-950/30 px-3 py-2 text-xs text-rose-200">
              {error}
            </div>
          )}

          <div className="space-y-2">
            <div className="flex items-center gap-2 text-xs font-semibold text-amber-300">
              <Cpu className="h-3.5 w-3.5" />
              <span>Chọn Model LLM Phân Tích</span>
            </div>
            <select
              aria-label="Chọn Model LLM"
              value={config.llm_model || ''}
              onChange={(e) => patchLocalConfig({ llm_model: e.target.value })}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono-num text-xs text-white focus:border-cyan-400 focus:outline-none"
            >
              {llmModels.length === 0 && (
                <option value={config.llm_model || ''}>{config.llm_model || 'Mặc định hệ thống'}</option>
              )}
              {llmModels.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.id} ({m.label}) — ${m.input_price_per_1m_usd}/1M in • ${m.output_price_per_1m_usd}/1M out
                  {m.is_default ? ' [Mặc định]' : ''}
                </option>
              ))}
            </select>
          </div>

          <div className="space-y-2">
            <div className="flex items-center gap-2 text-xs font-semibold text-cyan-300">
              <Globe className="h-3.5 w-3.5" />
              <span>Rotating Proxy (Tùy Chọn cho Raybet / LoL Data)</span>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-[1fr_auto]">
              <input
                type="text"
                value={config.proxy_url}
                onChange={(e) => patchLocalConfig({ proxy_url: e.target.value })}
                placeholder="http://user:pass@proxy-host:port hoặc socks5://..."
                className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono-num text-xs text-white focus:border-cyan-400 focus:outline-none"
              />
              <label className="flex items-center gap-2 rounded-lg border border-slate-800 bg-slate-950 px-3 py-2 text-xs text-slate-300">
                <input
                  type="checkbox"
                  checked={config.proxy_enabled}
                  onChange={(e) => patchLocalConfig({ proxy_enabled: e.target.checked })}
                  className="accent-cyan-400"
                />
                <span>Bật Proxy</span>
              </label>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {[
              { label: 'Chu kỳ Auto-Scan (phút)', key: 'scan_interval_minutes', min: 1, max: 120, step: 1 },
              { label: 'Bankroll tính Kelly — VND (K)', key: 'bankroll_k', min: 10, max: 100000, step: 10 },
              { label: 'Hệ số Kelly (0.25 = Quarter Kelly)', key: 'kelly_fraction', min: 0.05, max: 1, step: 0.05 },
              { label: 'Trần cược tối đa / đơn — VND (K)', key: 'max_single_stake_k', min: 10, max: 10000, step: 10 },
              { label: 'Ngưỡng Winrate mặc định (0.50–0.90)', key: 'min_win_prob', min: 0.5, max: 0.9, step: 0.01 },
              { label: 'Sai lệch Odds tối đa cho phép (%)', key: 'max_odds_drift_pct', min: 0.5, max: 15, step: 0.5 },
            ].map((field) => (
              <label key={field.key} className="block space-y-1 text-xs">
                <span className="text-slate-400">{field.label}</span>
                <input
                  type="number"
                  min={field.min}
                  max={field.max}
                  step={field.step}
                  value={config[field.key as keyof AppConfig] as number}
                  onChange={(e) => patchLocalConfig({ [field.key]: Number(e.target.value) })}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono-num text-white"
                />
              </label>
            ))}
          </div>

          <div className="rounded-lg border border-rose-500/35 bg-rose-950/20 p-3">
            <label className="flex items-start gap-2.5 text-xs">
              <input
                type="checkbox"
                checked={config.allow_live_execution}
                onChange={(e) => patchLocalConfig({ allow_live_execution: e.target.checked })}
                className="mt-0.5 accent-rose-500"
              />
              <div>
                <div className="font-bold text-rose-200">Cho phép Backend thực thi lệnh LIVE (Tiền Thật)</div>
                <p className="mt-0.5 text-[11px] text-rose-200/75">
                  Mặc định TẮT để bảo vệ tài khoản. Chỉ bật khi bạn thực sự muốn gửi đơn thật từ hộp thoại xác nhận LIVE
                  hoặc Auto-Bet LIVE.
                </p>
              </div>
            </label>
          </div>
        </form>

        <ProviderDiagnostics status={status} testingAuth={testingAuth} onRefreshAuth={handleRefreshAuth} />
      </div>

      <SystemOpsPanel
        config={config}
        saving={saving}
        onConfigPatch={patchLocalConfig}
        onSaveOps={() => persistConfig()}
      />

      <div id="ai-usage-panel">
        <AiUsagePanel usage={usage} loading={loadingUsage} onRefresh={loadUsage} />
      </div>
    </div>
  );
}
