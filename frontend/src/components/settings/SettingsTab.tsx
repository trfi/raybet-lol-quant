import { useCallback, useEffect, useMemo, useState } from 'react';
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
import { SETTINGS_SECTIONS, type SettingsSection } from '../../routing';
import { Button } from '../ui/Button';
import { StateView } from '../ui/StateView';
import { SettingsSkeleton } from './SettingsSkeleton';
import { AiUsagePanel } from './AiUsagePanel';
import { AutoBetAdvancedGuards } from './AutoBetAdvancedGuards';
import { AutoBetLocksGrid } from './AutoBetLocksGrid';
import { AutoBetPanel } from './AutoBetPanel';
import { DataSyncPanel } from './DataSyncPanel';
import { NoticeLine, type InlineNotice } from './fields';
import { LlmProvidersPanel } from './LlmProvidersPanel';
import { ProviderDiagnostics } from './ProviderDiagnostics';
import { ProxySettingsPanel } from './ProxySettingsPanel';
import { RiskAndLiveConfigFields } from './RiskAndLiveConfigFields';
import { SystemOpsPanel } from './SystemOpsPanel';
import { TelegramAndSessionPanel } from './TelegramAndSessionPanel';

interface SettingsTabProps {
  section: SettingsSection;
  status: SystemStatusResponse | null;
  autoBetStatus: AutoBetStatusResponse | null;
  refreshTick: number;
  onConfigSaved: () => void;
}

function writable(config: AppConfig): ConfigPatch {
  const {
    proxy_pool_status: _a,
    llm_fallback_configured: _b,
    llm_fallback_base_url: _c,
    proxy_url: _d,
    proxy_urls: _e,
    proxy_enabled: _f,
    ...rest
  } = config;
  void _a;
  void _b;
  void _c;
  void _d;
  void _e;
  void _f;
  return rest;
}

function changedKeys(draft: AppConfig, saved: AppConfig): string[] {
  const a = writable(draft) as Record<string, unknown>;
  const b = writable(saved) as Record<string, unknown>;
  return Object.keys(a).filter((k) => JSON.stringify(a[k]) !== JSON.stringify(b[k]));
}

const errText = (err: unknown, fallback: string) => (err instanceof Error ? err.message : fallback);

export function SettingsTab({ section, status, autoBetStatus, refreshTick, onConfigSaved }: SettingsTabProps) {
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [saved, setSaved] = useState<AppConfig | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [llmModelsMeta, setLlmModelsMeta] = useState<LlmModelsResponse | null>(null);
  const [usage, setUsage] = useState<AiUsageResponse | null>(null);
  const [loadingUsage, setLoadingUsage] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saveNotice, setSaveNotice] = useState<InlineNotice | null>(null);
  const [diagNotice, setDiagNotice] = useState<InlineNotice | null>(null);
  const [testingAuth, setTestingAuth] = useState(false);
  const [checkingProvider, setCheckingProvider] = useState<ProviderName | null>(null);

  const loadUsage = useCallback(() => {
    setLoadingUsage(true);
    api
      .getAiUsage()
      .then(setUsage)
      .catch(() => {})
      .finally(() => setLoadingUsage(false));
  }, []);

  const loadLlmModels = useCallback(() => {
    api.getLlmModels().then(setLlmModelsMeta).catch(() => {});
  }, []);

  const adoptSaved = useCallback((next: AppConfig) => {
    setConfig(next);
    setSaved(next);
  }, []);

  const loadConfig = useCallback(() => {
    setLoadError(null);
    api
      .getConfig()
      .then(adoptSaved)
      .catch((err) => setLoadError(errText(err, 'Không tải được cấu hình')));
  }, [adoptSaved]);

  useEffect(() => {
    loadConfig();
    loadLlmModels();
  }, [loadConfig, loadLlmModels]);

  useEffect(() => {
    loadUsage();
  }, [loadUsage, refreshTick]);

  useEffect(() => {
    setDiagNotice(null);
  }, [section]);

  const liveSchedulerEnabled = status?.scheduler.enabled;
  const liveSchedulerResumeAt = status?.scheduler.resume_at ?? null;
  const liveBeforeMatchEnabled = status?.scheduler.auto_resume_before_match_enabled;
  const liveBeforeMatchHours = status?.scheduler.auto_resume_before_match_hours;
  const liveNoMatchPauseEnabled = status?.scheduler.auto_pause_no_match_enabled;
  const liveNoMatchPauseHours = status?.scheduler.auto_pause_no_match_hours;
  useEffect(() => {
    if (liveSchedulerEnabled === undefined || !saved) return;
    const nextBeforeEnabled = liveBeforeMatchEnabled ?? saved.scheduler_auto_resume_before_match_enabled;
    const nextBeforeHours = liveBeforeMatchHours ?? saved.scheduler_auto_resume_before_match_hours;
    const nextNoMatchEnabled = liveNoMatchPauseEnabled ?? saved.scheduler_auto_pause_no_match_enabled;
    const nextNoMatchHours = liveNoMatchPauseHours ?? saved.scheduler_auto_pause_no_match_hours;
    if (
      saved.scheduler_enabled === liveSchedulerEnabled &&
      (saved.scheduler_resume_at ?? null) === liveSchedulerResumeAt &&
      saved.scheduler_auto_resume_before_match_enabled === nextBeforeEnabled &&
      saved.scheduler_auto_resume_before_match_hours === nextBeforeHours &&
      saved.scheduler_auto_pause_no_match_enabled === nextNoMatchEnabled &&
      saved.scheduler_auto_pause_no_match_hours === nextNoMatchHours
    ) {
      return;
    }
    const prevEnabled = saved.scheduler_enabled;
    const prevResume = saved.scheduler_resume_at ?? null;
    const prevBeforeEnabled = saved.scheduler_auto_resume_before_match_enabled;
    const prevBeforeHours = saved.scheduler_auto_resume_before_match_hours;
    const prevNoMatchEnabled = saved.scheduler_auto_pause_no_match_enabled;
    const prevNoMatchHours = saved.scheduler_auto_pause_no_match_hours;
    setSaved({
      ...saved,
      scheduler_enabled: liveSchedulerEnabled,
      scheduler_resume_at: liveSchedulerResumeAt,
      scheduler_auto_resume_before_match_enabled: nextBeforeEnabled,
      scheduler_auto_resume_before_match_hours: nextBeforeHours,
      scheduler_auto_pause_no_match_enabled: nextNoMatchEnabled,
      scheduler_auto_pause_no_match_hours: nextNoMatchHours,
    });
    setConfig((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        scheduler_enabled: prev.scheduler_enabled === prevEnabled ? liveSchedulerEnabled : prev.scheduler_enabled,
        scheduler_resume_at:
          (prev.scheduler_resume_at ?? null) === prevResume ? liveSchedulerResumeAt : prev.scheduler_resume_at,
        scheduler_auto_resume_before_match_enabled:
          prev.scheduler_auto_resume_before_match_enabled === prevBeforeEnabled
            ? nextBeforeEnabled
            : prev.scheduler_auto_resume_before_match_enabled,
        scheduler_auto_resume_before_match_hours:
          prev.scheduler_auto_resume_before_match_hours === prevBeforeHours
            ? nextBeforeHours
            : prev.scheduler_auto_resume_before_match_hours,
        scheduler_auto_pause_no_match_enabled:
          prev.scheduler_auto_pause_no_match_enabled === prevNoMatchEnabled
            ? nextNoMatchEnabled
            : prev.scheduler_auto_pause_no_match_enabled,
        scheduler_auto_pause_no_match_hours:
          prev.scheduler_auto_pause_no_match_hours === prevNoMatchHours
            ? nextNoMatchHours
            : prev.scheduler_auto_pause_no_match_hours,
      };
    });
  }, [
    liveSchedulerEnabled,
    liveSchedulerResumeAt,
    liveBeforeMatchEnabled,
    liveBeforeMatchHours,
    liveNoMatchPauseEnabled,
    liveNoMatchPauseHours,
    saved,
  ]);

  const dirtyKeys = useMemo(() => (config && saved ? changedKeys(config, saved) : []), [config, saved]);
  const dirtyCount = dirtyKeys.length;

  const patchLocalConfig = (patch: Partial<AppConfig>) => {
    setSaveNotice(null);
    setConfig((prev) => (prev ? { ...prev, ...patch } : prev));
  };

  const mergeRuntime = (patch: Partial<AppConfig>) => {
    setConfig((prev) => (prev ? { ...prev, ...patch } : prev));
    setSaved((prev) => (prev ? { ...prev, ...patch } : prev));
  };

  const handlePoolStatusUpdated = (entries: ProxyPoolEntry[]) => mergeRuntime({ proxy_pool_status: entries });

  const handleProxyConfigSynced = (updated: AppConfig) => {
    mergeRuntime({
      proxy_enabled: updated.proxy_enabled,
      proxy_url: updated.proxy_url,
      proxy_urls: updated.proxy_urls,
      proxy_pool_status: updated.proxy_pool_status,
    });
    onConfigSaved();
  };

  const refreshRuntimeFields = () => {
    api
      .getConfig()
      .then((latest) =>
        mergeRuntime({
          proxy_pool_status: latest.proxy_pool_status,
          llm_fallback_configured: latest.llm_fallback_configured,
          llm_fallback_base_url: latest.llm_fallback_base_url,
        }),
      )
      .catch(() => {});
  };

  const handleDataSynced = (updated: AppConfig) => {
    adoptSaved(updated);
    onConfigSaved();
    loadLlmModels();
    loadUsage();
  };

  const save = async () => {
    if (!config) return;
    setSaving(true);
    setSaveNotice(null);
    try {
      const updated = await api.updateConfig(writable(config));
      adoptSaved(updated);
      setSaveNotice({ ok: true, text: 'Đã lưu cấu hình.' });
      onConfigSaved();
      loadLlmModels();
    } catch (err) {
      setSaveNotice({ ok: false, text: errText(err, 'Lưu cấu hình thất bại') });
    } finally {
      setSaving(false);
    }
  };

  const discard = () => {
    if (!saved) return;
    setConfig(saved);
    setSaveNotice(null);
  };

  const handleRefreshAuth = async () => {
    setTestingAuth(true);
    setDiagNotice(null);
    try {
      await api.refreshAuth();
      setDiagNotice({ ok: true, text: 'Đã kiểm tra phiên Raybet và mọi kết nối.' });
      refreshRuntimeFields();
      onConfigSaved();
      loadUsage();
      loadLlmModels();
    } catch (err) {
      setDiagNotice({ ok: false, text: errText(err, 'Kiểm tra kết nối thất bại') });
    } finally {
      setTestingAuth(false);
    }
  };

  const handleCheckProvider = async (provider: ProviderName) => {
    setCheckingProvider(provider);
    setDiagNotice(null);
    try {
      const res = await api.checkSingleProvider(provider);
      setDiagNotice({ ok: res.health.status === 'healthy', text: `${provider.toUpperCase()}: ${res.health.message}` });
      if (provider === 'raybet' || provider === 'lol_stats') refreshRuntimeFields();
      onConfigSaved();
      if (provider === 'jev' || provider === 'llm') loadUsage();
      if (provider === 'llm') loadLlmModels();
    } catch (err) {
      setDiagNotice({ ok: false, text: errText(err, `Kiểm tra ${provider.toUpperCase()} thất bại`) });
    } finally {
      setCheckingProvider(null);
    }
  };

  const title = SETTINGS_SECTIONS.find((s) => s.id === section)?.label ?? 'Cài đặt';

  if (!config) {
    return loadError ? (
      <StateView kind="error" title="Không tải được cấu hình" detail={loadError} onRetry={loadConfig} />
    ) : (
      <SettingsSkeleton title={title} />
    );
  }

  return (
    <div className="grid grid-cols-1 gap-4 pb-4">
      <header>
        <p className="m-0 text-[13px] text-muted">Cài đặt</p>
        <h1 className="m-0 font-display text-[34px] font-extrabold italic leading-none">{title}</h1>
      </header>

      {section === 'autobet' && (
        <>
          <AutoBetPanel config={config} autoBetStatus={autoBetStatus} onConfigPatch={patchLocalConfig} />
          <AutoBetLocksGrid config={config} status={autoBetStatus} onChange={patchLocalConfig} />
          <AutoBetAdvancedGuards config={config} onChange={patchLocalConfig} />
          <RiskAndLiveConfigFields config={config} onConfigPatch={patchLocalConfig} />
        </>
      )}

      {section === 'llm' && (
        <>
          <LlmProvidersPanel
            config={config}
            primaryModels={llmModelsMeta?.available_models ?? []}
            fallbackModels={llmModelsMeta?.fallback_available_models ?? []}
            fallbackConfigured={Boolean(config.llm_fallback_configured ?? llmModelsMeta?.fallback_configured ?? false)}
            fallbackBaseUrl={config.llm_fallback_base_url || llmModelsMeta?.fallback_base_url || ''}
            fallbackDefaultModel={llmModelsMeta?.fallback_current_model || ''}
            onConfigPatch={patchLocalConfig}
            onProviderTested={loadUsage}
          />
          <AiUsagePanel usage={usage} loading={loadingUsage} onRefresh={loadUsage} />
        </>
      )}

      {section === 'proxy' && (
        <ProxySettingsPanel
          config={config}
          onProxyConfigSynced={handleProxyConfigSynced}
          onPoolStatusUpdated={handlePoolStatusUpdated}
        />
      )}

      {section === 'telegram' && (
        <TelegramAndSessionPanel
          config={config}
          watcherRefreshKey={
            saved
              ? `${saved.telegram_enabled}:${saved.telegram_notify_new_matches}:${saved.new_match_scan_interval_minutes}`
              : ''
          }
          onConfigPatch={patchLocalConfig}
          onCredentialsUpdated={onConfigSaved}
        />
      )}

      {section === 'system' && (
        <>
          <div>
            <NoticeLine notice={diagNotice} />
            <ProviderDiagnostics
              status={status}
              testingAuth={testingAuth}
              checkingProvider={checkingProvider}
              onRefreshAuth={handleRefreshAuth}
              onCheckProvider={(p) => void handleCheckProvider(p)}
            />
          </div>
          <SystemOpsPanel config={config} onConfigPatch={patchLocalConfig} />
          <DataSyncPanel onSynced={handleDataSynced} />
        </>
      )}

      {(dirtyCount > 0 || saveNotice) && (
        <div
          role="region"
          aria-label="Lưu cấu hình"
          className="sticky bottom-0 z-10 -mx-1 flex flex-wrap items-center justify-between gap-3 border-t border-line-2 bg-raise px-4 py-3 shadow-[0_-8px_24px_rgba(0,0,0,0.5)]"
        >
          <div className="min-w-0 text-[14px]">
            {dirtyCount > 0 ? (
              <p className="m-0">
                <b className="num">{dirtyCount}</b> thay đổi chưa lưu.{' '}
                <span className="text-muted">Lưu sẽ ghi mọi mục Settings, không riêng trang này.</span>
              </p>
            ) : (
              saveNotice && (
                <p role={saveNotice.ok ? 'status' : 'alert'} className={`m-0 ${saveNotice.ok ? 'text-pos' : 'text-live-text'}`}>
                  {saveNotice.text}
                </p>
              )
            )}
            {dirtyCount > 0 && saveNotice && !saveNotice.ok && (
              <p role="alert" className="m-0 text-live-text">
                {saveNotice.text}
              </p>
            )}
          </div>
          {dirtyCount > 0 && (
            <div className="flex gap-2">
              <Button disabled={saving} onClick={discard}>
                Hoàn tác
              </Button>
              <Button variant="primary" disabled={saving} onClick={save}>
                {saving ? 'Đang lưu...' : 'Lưu thay đổi'}
              </Button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
