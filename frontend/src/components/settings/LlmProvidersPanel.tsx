import { useId, useState } from 'react';
import { api } from '../../api/client';
import type { AppConfig, LlmModelOption, LlmProviderSlot, LlmProviderTestResponse } from '../../types/api';
import { Button } from '../ui/Button';
import { CheckRow, FieldGrid, inputCls, SettingsBlock, TextField } from './fields';

interface LlmProvidersPanelProps {
  config: AppConfig;
  primaryModels: LlmModelOption[];
  fallbackModels: LlmModelOption[];
  fallbackConfigured: boolean;
  fallbackBaseUrl: string;
  fallbackDefaultModel: string;
  onConfigPatch: (patch: Partial<AppConfig>) => void;
  onProviderTested?: () => void;
}

function modelLabel(m: LlmModelOption): string {
  const hasPrice = m.input_price_per_1m_usd > 0 || m.output_price_per_1m_usd > 0;
  const name = m.label && m.label !== m.id ? ` (${m.label})` : '';
  const price = hasPrice ? ` · $${m.input_price_per_1m_usd} in / $${m.output_price_per_1m_usd} out mỗi 1M` : '';
  return `${m.id}${name}${price}${m.is_default ? ' · mặc định' : ''}`;
}

function TestResult({ res }: { res?: LlmProviderTestResponse }) {
  if (!res) return null;
  return (
    <p role={res.ok ? 'status' : 'alert'} className={`num m-0 mt-2 break-words text-[13.5px] ${res.ok ? 'text-pos' : 'text-live-text'}`}>
      {res.ok ? 'OK' : 'Lỗi'}: {res.message}
    </p>
  );
}

export function LlmProvidersPanel({
  config,
  primaryModels,
  fallbackModels,
  fallbackConfigured,
  fallbackBaseUrl,
  fallbackDefaultModel,
  onConfigPatch,
  onProviderTested,
}: LlmProvidersPanelProps) {
  const [testingSlot, setTestingSlot] = useState<LlmProviderSlot | null>(null);
  const [results, setResults] = useState<Partial<Record<LlmProviderSlot, LlmProviderTestResponse>>>({});
  const primaryId = useId();
  const fallbackId = useId();

  const primary = config.llm_model || '';
  const primaryInList = primaryModels.some((m) => m.id === primary);
  const fallbackEnabled = config.llm_fallback_enabled ?? true;
  const fallback = config.llm_fallback_model ?? '';
  const fallbackInList = fallback !== '' && fallbackModels.some((m) => m.id === fallback);

  const test = async (slot: LlmProviderSlot) => {
    setTestingSlot(slot);
    try {
      const model = slot === 'primary' ? primary || undefined : fallback || fallbackDefaultModel || undefined;
      const res = await api.testLlmProvider(slot, model);
      setResults((p) => ({ ...p, [slot]: res }));
      onProviderTested?.();
    } catch (err) {
      setResults((p) => ({
        ...p,
        [slot]: {
          ok: false,
          provider_slot: slot,
          configured: slot === 'primary' ? true : fallbackConfigured,
          model: slot === 'primary' ? primary : fallback,
          resolved_model: '',
          latency_ms: 0,
          status_code: null,
          message: err instanceof Error ? err.message : 'Kiểm tra provider thất bại',
        },
      }));
    } finally {
      setTestingSlot(null);
    }
  };

  const testBtn = (slot: LlmProviderSlot, disabled = false) => (
    <Button variant="outline" size="sm" disabled={disabled || testingSlot !== null} onClick={() => void test(slot)}>
      {testingSlot === slot ? 'Đang test...' : 'Test (tốn phí)'}
    </Button>
  );

  return (
    <>
      <SettingsBlock title="LLM chính" description="Model dùng để viết nhận định và chấm xác suất. Lưu để áp dụng." actions={testBtn('primary')}>
        <div className="grid gap-1.5">
          <label htmlFor={primaryId} className="text-[13.5px] text-muted">
            Model
          </label>
          <select id={primaryId} value={primary} onChange={(e) => onConfigPatch({ llm_model: e.target.value })} className={inputCls}>
            {primaryModels.length === 0 && <option value={primary}>{primary || 'Mặc định hệ thống'}</option>}
            {primaryModels.length > 0 && primary && !primaryInList && <option value={primary}>{primary} (đang chọn)</option>}
            {primaryModels.map((m) => (
              <option key={m.id} value={m.id}>
                {modelLabel(m)}
              </option>
            ))}
          </select>
        </div>
        <TestResult res={results.primary} />
      </SettingsBlock>

      <SettingsBlock
        title="LLM dự phòng"
        description={
          fallbackConfigured
            ? `Đã cấu hình${fallbackBaseUrl ? ` tại ${fallbackBaseUrl}` : ''}. Tự chuyển sang khi LLM chính lỗi.`
            : 'Chưa cấu hình. Tạo data/llm-api-2.txt hoặc đặt LLM_FALLBACK_BASE_URL và LLM_FALLBACK_API_KEY trên máy chủ để bật.'
        }
        actions={testBtn('fallback', !fallbackConfigured)}
      >
        <CheckRow
          label="Tự chuyển sang LLM dự phòng khi LLM chính lỗi"
          checked={fallbackEnabled}
          onChange={(v) => onConfigPatch({ llm_fallback_enabled: v })}
        />
        <div className="mt-2">
          <FieldGrid>
            <div className="grid content-start gap-1.5">
              <label htmlFor={fallbackId} className="text-[13.5px] text-muted">
                Chọn model dự phòng
              </label>
              <select
                id={fallbackId}
                value={fallbackInList ? fallback : ''}
                disabled={!fallbackEnabled || fallbackModels.length === 0}
                onChange={(e) => onConfigPatch({ llm_fallback_model: e.target.value })}
                className={inputCls}
              >
                <option value="">
                  {fallbackModels.length === 0
                    ? 'Không tải được danh sách, nhập tay bên cạnh'
                    : `Mặc định${fallbackDefaultModel ? ` (${fallbackDefaultModel})` : ''}`}
                </option>
                {fallbackModels.map((m) => (
                  <option key={m.id} value={m.id}>
                    {modelLabel(m)}
                  </option>
                ))}
              </select>
            </div>
            <TextField
              label="Hoặc nhập model ID"
              placeholder={fallbackDefaultModel || 'VD: gpt-4o-mini'}
              disabled={!fallbackEnabled}
              value={fallback}
              onChange={(v) => onConfigPatch({ llm_fallback_model: v })}
            />
          </FieldGrid>
        </div>
        <TestResult res={results.fallback} />
      </SettingsBlock>
    </>
  );
}
