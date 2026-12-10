import { useCallback, useEffect, useState } from 'react';
import { CheckCircle2, Save, Sliders } from 'lucide-react';
import { api } from '../../api/client';
import type {
  AiUsageResponse,
  AppConfig,
  AutoBetStatusResponse,
  ConfigPatch,
  LlmModelsResponse,
  ProviderName,
  ProxyPoolEntry,
  SystemStatusResponse,
} from '../../types/api';
import { AiUsagePanel } from './AiUsagePanel';
import { AutoBetPanel } from './AutoBetPanel';
import { DataSyncPanel } from './DataSyncPanel';
import { LlmProvidersPanel } from './LlmProvidersPanel';
import { ProviderDiagnostics } from './ProviderDiagnostics';
import {
  buildProxyTextFromConfig,
  parseProxyLinesFromText,
  ProxySettingsPanel,
} from './ProxySettingsPanel';
import { RiskAndLiveConfigFields } from './RiskAndLiveConfigFields';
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
  const [proxyText, setProxyText] = useState('');
  const [llmModelsMeta, setLlmModelsMeta] = useState<LlmModelsResponse | null>(null);
  const [usage, setUsage] = useState<AiUsageResponse | null>(null);
  const [loadingUsage, setLoadingUsage] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testingAuth, setTestingAuth] = useState(false);
  const [checkingProvider, setCheckingProvider] = useState<ProviderName | null>(null);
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

  const loadLlmModels = useCallback(() => {
    api
      .getLlmModels()
      .then((res) => setLlmModelsMeta(res))
      .catch(() => {});
  }, []);

  useEffect(() => {
    api
      .getConfig()
      .then((res) => {
        setConfig(res);
        setProxyText(buildProxyTextFromConfig(res));
      })
      .catch((err) => setError(err instanceof Error ? err.message : 'Không thể tải cấu hình hệ thống'));
    loadLlmModels();
  }, [loadLlmModels]);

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

  const handlePoolStatusUpdated = (entries: ProxyPoolEntry[]) => {
    setConfig((prev) => (prev ? { ...prev, proxy_pool_status: entries } : prev));
  };

  const handleDataSynced = (updated: AppConfig) => {
    setConfig(updated);
    setProxyText(buildProxyTextFromConfig(updated));
    onConfigSaved();
    loadLlmModels();
    loadUsage();
  };

  const persistConfig = async (customNotice?: string) => {
    if (!config) return;
    setSaving(true);
    setNotice(null);
    setError(null);
    try {
      const proxyLines = parseProxyLinesFromText(proxyText);
      const {
        proxy_pool_status: _poolStatus,
        llm_fallback_configured: _fallbackConfigured,
        llm_fallback_base_url: _fallbackBaseUrl,
        ...writableFields
      } = config;
      void _poolStatus;
      void _fallbackConfigured;
      void _fallbackBaseUrl;

      const payload: ConfigPatch = {
        ...writableFields,
        proxy_url: proxyLines[0] ?? '',
        proxy_urls: proxyLines,
      };
      const updated = await api.updateConfig(payload);
      setConfig(updated);
      setProxyText(buildProxyTextFromConfig(updated));
      if (customNotice) setNotice(customNotice);
      onConfigSaved();
      loadLlmModels();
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
      api
        .getConfig()
        .then((latest) => {
          setConfig((prev) =>
            prev
              ? {
                  ...prev,
                  proxy_pool_status: latest.proxy_pool_status,
                  llm_fallback_configured: latest.llm_fallback_configured,
                  llm_fallback_base_url: latest.llm_fallback_base_url,
                }
              : latest,
          );
        })
        .catch(() => {});
      onConfigSaved();
      loadUsage();
      loadLlmModels();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Kiểm tra kết nối thất bại');
    } finally {
      setTestingAuth(false);
    }
  };

  const handleCheckProvider = async (provider: ProviderName) => {
    setCheckingProvider(provider);
    setNotice(null);
    setError(null);
    try {
      const res = await api.checkSingleProvider(provider);
      setNotice(
        `Đã kiểm tra ${provider.toUpperCase()}: ${res.health.status.toUpperCase()} — ${res.health.message}`,
      );
      if (provider === 'raybet' || provider === 'lol_stats') {
        api
          .getConfig()
          .then((latest) => {
            setConfig((prev) =>
              prev ? { ...prev, proxy_pool_status: latest.proxy_pool_status } : latest,
            );
          })
          .catch(() => {});
      }
      onConfigSaved();
      if (provider === 'jev' || provider === 'llm') {
        loadUsage();
      }
      if (provider === 'llm') {
        loadLlmModels();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : `Kiểm tra ${provider.toUpperCase()} thất bại`);
    } finally {
      setCheckingProvider(null);
    }
  };

  if (!config) {
    return (
      <div className="rounded-xl border border-slate-800 bg-[#0e1622] p-10 text-center text-xs text-slate-400">
        {error ? `Lỗi tải cấu hình: ${error}` : 'Đang tải cấu hình hệ thống...'}
      </div>
    );
  }

  const primaryModels = llmModelsMeta?.available_models ?? [];
  const fallbackModels = llmModelsMeta?.fallback_available_models ?? [];
  const fallbackConfigured = Boolean(
    config.llm_fallback_configured ?? llmModelsMeta?.fallback_configured ?? false,
  );
  const fallbackBaseUrl = config.llm_fallback_base_url || llmModelsMeta?.fallback_base_url || '';
  const fallbackDefaultModel = llmModelsMeta?.fallback_current_model || '';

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
            void persistConfig('Đã lưu cấu hình LLM, Proxy & quản lý vốn thành công.').catch(() => {});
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

          <LlmProvidersPanel
            config={config}
            primaryModels={primaryModels}
            fallbackModels={fallbackModels}
            fallbackConfigured={fallbackConfigured}
            fallbackBaseUrl={fallbackBaseUrl}
            fallbackDefaultModel={fallbackDefaultModel}
            onConfigPatch={patchLocalConfig}
            onProviderTested={loadUsage}
          />

          <ProxySettingsPanel
            config={config}
            proxyText={proxyText}
            onProxyTextChange={setProxyText}
            onConfigPatch={patchLocalConfig}
            onPoolStatusUpdated={handlePoolStatusUpdated}
          />

          <RiskAndLiveConfigFields config={config} onConfigPatch={patchLocalConfig} />
        </form>

        <ProviderDiagnostics
          status={status}
          testingAuth={testingAuth}
          checkingProvider={checkingProvider}
          onRefreshAuth={handleRefreshAuth}
          onCheckProvider={(p) => void handleCheckProvider(p)}
        />
      </div>

      <SystemOpsPanel
        config={config}
        saving={saving}
        onConfigPatch={patchLocalConfig}
        onSaveOps={() => persistConfig()}
      />

      <DataSyncPanel onSynced={handleDataSynced} />

      <div id="ai-usage-panel">
        <AiUsagePanel usage={usage} loading={loadingUsage} onRefresh={loadUsage} />
      </div>
    </div>
  );
}
