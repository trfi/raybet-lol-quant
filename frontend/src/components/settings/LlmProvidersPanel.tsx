import { Cpu, ShieldCheck, ShieldOff } from 'lucide-react';
import type { AppConfig, LlmModelOption } from '../../types/api';

interface LlmProvidersPanelProps {
  config: AppConfig;
  primaryModels: LlmModelOption[];
  fallbackModels: LlmModelOption[];
  fallbackConfigured: boolean;
  fallbackBaseUrl: string;
  fallbackDefaultModel: string;
  onConfigPatch: (patch: Partial<AppConfig>) => void;
}

function formatModelLabel(m: LlmModelOption): string {
  const hasPrice = m.input_price_per_1m_usd > 0 || m.output_price_per_1m_usd > 0;
  const labelPart = m.label && m.label !== m.id ? ` (${m.label})` : '';
  const pricePart = hasPrice
    ? ` — $${m.input_price_per_1m_usd}/1M in • $${m.output_price_per_1m_usd}/1M out`
    : '';
  const defaultPart = m.is_default ? ' [Mặc định]' : '';
  return `${m.id}${labelPart}${pricePart}${defaultPart}`;
}

export function LlmProvidersPanel({
  config,
  primaryModels,
  fallbackModels,
  fallbackConfigured,
  fallbackBaseUrl,
  fallbackDefaultModel,
  onConfigPatch,
}: LlmProvidersPanelProps) {
  const currentPrimary = config.llm_model || '';
  const hasCurrentPrimaryInList = primaryModels.some((m) => m.id === currentPrimary);

  const fallbackEnabled = config.llm_fallback_enabled ?? true;
  const currentFallback = config.llm_fallback_model ?? '';
  const hasCurrentFallbackInList =
    currentFallback !== '' && fallbackModels.some((m) => m.id === currentFallback);

  return (
    <div className="space-y-3">
      <div className="space-y-2">
        <div className="flex items-center gap-2 text-xs font-semibold text-amber-300">
          <Cpu className="h-3.5 w-3.5" />
          <span>Model LLM Chính (Provider #1)</span>
        </div>
        <select
          aria-label="Chọn Model LLM"
          value={currentPrimary}
          onChange={(e) => onConfigPatch({ llm_model: e.target.value })}
          className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono-num text-xs text-white focus:border-cyan-400 focus:outline-none"
        >
          {primaryModels.length === 0 && (
            <option value={currentPrimary}>{currentPrimary || 'Mặc định hệ thống'}</option>
          )}
          {primaryModels.length > 0 && currentPrimary && !hasCurrentPrimaryInList && (
            <option value={currentPrimary}>{currentPrimary} (Đang chọn)</option>
          )}
          {primaryModels.map((m) => (
            <option key={m.id} value={m.id}>
              {formatModelLabel(m)}
            </option>
          ))}
        </select>
      </div>

      <div className="space-y-3 rounded-xl border border-slate-800 bg-[#0a1019] p-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs font-semibold text-cyan-300">
            <Cpu className="h-3.5 w-3.5" />
            <span>Provider LLM #2 (Dự phòng tự động khi Provider #1 lỗi)</span>
          </div>
          {fallbackConfigured ? (
            <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/35 bg-emerald-500/15 px-2.5 py-0.5 text-[10px] font-bold text-emerald-300">
              <ShieldCheck className="h-3 w-3" />
              <span>Đã cấu hình (data/llm-api-2.txt)</span>
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 rounded-full border border-slate-700 bg-slate-900 px-2.5 py-0.5 text-[10px] font-semibold text-slate-400">
              <ShieldOff className="h-3 w-3" />
              <span>Chưa cấu hình</span>
            </span>
          )}
        </div>

        {fallbackConfigured && fallbackBaseUrl && (
          <div className="flex items-center gap-1.5 text-[11px] text-slate-400">
            <span>Endpoint #2:</span>
            <code className="rounded bg-slate-950 px-1.5 py-0.5 font-mono-num text-[11px] text-emerald-300">
              {fallbackBaseUrl}
            </code>
          </div>
        )}

        <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-200">
          <input
            type="checkbox"
            checked={fallbackEnabled}
            onChange={(e) => onConfigPatch({ llm_fallback_enabled: e.target.checked })}
            className="accent-cyan-400"
          />
          <span>Tự động chuyển sang Provider #2 khi Provider #1 lỗi</span>
        </label>

        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
          <label className="block space-y-1 text-[11px]">
            <span className="text-slate-400">Chọn từ danh sách Provider #2</span>
            <select
              aria-label="Chọn Model LLM dự phòng"
              value={hasCurrentFallbackInList ? currentFallback : ''}
              disabled={!fallbackEnabled || fallbackModels.length === 0}
              onChange={(e) => onConfigPatch({ llm_fallback_model: e.target.value })}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 font-mono-num text-xs text-white focus:border-cyan-400 focus:outline-none disabled:cursor-not-allowed disabled:opacity-50"
            >
              <option value="">
                {fallbackModels.length === 0
                  ? 'Không tải được danh sách — nhập tay bên cạnh'
                  : fallbackDefaultModel
                    ? `Mặc định Provider #2 (${fallbackDefaultModel})`
                    : 'Mặc định theo cấu hình Provider #2'}
              </option>
              {fallbackModels.map((m) => (
                <option key={m.id} value={m.id}>
                  {formatModelLabel(m)}
                </option>
              ))}
            </select>
          </label>

          <label className="block space-y-1 text-[11px]">
            <span className="text-slate-400">Model ID tùy chỉnh (Provider #2)</span>
            <input
              type="text"
              aria-label="Model ID dự phòng tùy chỉnh"
              value={currentFallback}
              disabled={!fallbackEnabled}
              onChange={(e) => onConfigPatch({ llm_fallback_model: e.target.value })}
              placeholder={fallbackDefaultModel || 'VD: gpt-4o-mini, deepseek-chat...'}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 font-mono-num text-xs text-white placeholder:text-slate-600 focus:border-cyan-400 focus:outline-none disabled:cursor-not-allowed disabled:opacity-50"
            />
          </label>
        </div>

        {!fallbackConfigured && (
          <p className="text-[11px] leading-relaxed text-slate-500">
            Tạo file <code className="text-slate-300">data/llm-api-2.txt</code> (hoặc đặt biến môi trường{' '}
            <code className="text-slate-300">LLM_FALLBACK_BASE_URL</code> /{' '}
            <code className="text-slate-300">LLM_FALLBACK_API_KEY</code>) trên máy chủ để kích hoạt tự động dự phòng.
          </p>
        )}
      </div>
    </div>
  );
}
