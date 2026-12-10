import { useId, useState } from 'react';
import { api } from '../../api/client';
import type { AppConfig, ProxyPoolEntry, ProxyTestResponse } from '../../types/api';
import { Button } from '../ui/Button';
import { CheckRow, inputCls, NoticeLine, SettingsBlock, type InlineNotice } from './fields';

interface ProxySettingsPanelProps {
  config: AppConfig;
  proxyText: string;
  onProxyTextChange: (next: string) => void;
  onConfigPatch: (patch: Partial<AppConfig>) => void;
  onPoolStatusUpdated: (entries: ProxyPoolEntry[]) => void;
}

export function buildProxyTextFromConfig(config: AppConfig): string {
  const list = Array.isArray(config.proxy_urls) ? config.proxy_urls.map((i) => i.trim()).filter((i) => i.length > 0) : [];
  if (list.length > 0) return list.join('\n');
  return config.proxy_url?.trim() ? config.proxy_url.trim() : '';
}

export function parseProxyLinesFromText(raw: string): string[] {
  return raw
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.length > 0 && !line.startsWith('#'));
}

const errText = (err: unknown, fallback: string) => (err instanceof Error ? err.message : fallback);

function entryState(e: ProxyPoolEntry): { text: string; cls: string } {
  const cooldown = Math.max(0, Math.ceil(e.cooldown_remaining_sec));
  if (!e.healthy || cooldown > 0) {
    return {
      text: cooldown > 0 ? `Tạm nghỉ ${cooldown}s, lỗi ${e.failure_count} lần` : `Lỗi ${e.failure_count} lần`,
      cls: e.failure_count >= 3 ? 'text-neg' : 'text-muted',
    };
  }
  return e.is_active ? { text: 'Đang dùng', cls: 'text-pos' } : { text: 'Dự phòng sẵn sàng', cls: 'text-muted' };
}

export function ProxySettingsPanel({ config, proxyText, onProxyTextChange, onConfigPatch, onPoolStatusUpdated }: ProxySettingsPanelProps) {
  const [resetting, setResetting] = useState(false);
  const [testingIndex, setTestingIndex] = useState<number | null>(null);
  const [selectingIndex, setSelectingIndex] = useState<number | null>(null);
  const [testResults, setTestResults] = useState<Record<number, ProxyTestResponse>>({});
  const [notice, setNotice] = useState<InlineNotice | null>(null);
  const listId = useId();
  const pool = config.proxy_pool_status ?? [];

  const resetPool = async () => {
    setResetting(true);
    setNotice(null);
    try {
      const res = await api.resetProxyPool();
      const next = Array.isArray(res) ? res : Array.isArray(res.proxy_pool_status) ? res.proxy_pool_status : null;
      if (next) onPoolStatusUpdated(next);
      setTestResults({});
      setNotice({ ok: true, text: (!Array.isArray(res) && res.message) || 'Đã đặt lại trạng thái và bộ đếm lỗi của cụm proxy.' });
    } catch (err) {
      setNotice({ ok: false, text: errText(err, 'Đặt lại trạng thái proxy thất bại') });
    } finally {
      setResetting(false);
    }
  };

  const testProxy = async (index: number) => {
    setTestingIndex(index);
    setNotice(null);
    try {
      const res = await api.testProxy(index);
      setTestResults((p) => ({ ...p, [index]: res }));
      if (Array.isArray(res.proxy_pool_status)) onPoolStatusUpdated(res.proxy_pool_status);
    } catch (err) {
      setNotice({ ok: false, text: errText(err, 'Kiểm tra proxy thất bại') });
    } finally {
      setTestingIndex(null);
    }
  };

  const selectProxy = async (index: number) => {
    setSelectingIndex(index);
    setNotice(null);
    try {
      const res = await api.selectProxy(index);
      if (Array.isArray(res.proxy_pool_status)) onPoolStatusUpdated(res.proxy_pool_status);
      setNotice({ ok: true, text: res.message });
    } catch (err) {
      setNotice({ ok: false, text: errText(err, 'Không chuyển được sang proxy đã chọn') });
    } finally {
      setSelectingIndex(null);
    }
  };

  return (
    <>
      <SettingsBlock title="Danh sách proxy" description="Dòng đầu là proxy chính, các dòng sau là dự phòng khi proxy chính lỗi. Lưu để áp dụng.">
        <CheckRow label="Bật proxy" checked={config.proxy_enabled} onChange={(v) => onConfigPatch({ proxy_enabled: v })} />
        <div className="mt-2 grid gap-1.5">
          <label htmlFor={listId} className="text-[13.5px] text-muted">
            Mỗi dòng một proxy
          </label>
          <textarea
            id={listId}
            rows={5}
            spellCheck={false}
            value={proxyText}
            onChange={(e) => onProxyTextChange(e.target.value)}
            placeholder={'192.0.2.10:8080:user:pass\nhttp://user:pass@192.0.2.11:8080\nsocks5://user:pass@192.0.2.12:1080'}
            className={`${inputCls} py-2 font-mono text-[13px] leading-relaxed`}
          />
          <p className="m-0 text-[12.5px] text-dim">
            Định dạng: http://user:pass@host:port, socks5://user:pass@host:port, host:port:user:pass hoặc host:port. Dòng còn **** giữ nguyên mật khẩu đã lưu. Dòng bắt đầu bằng # bị bỏ qua.
          </p>
        </div>
      </SettingsBlock>

      <SettingsBlock
        title={`Cụm proxy đang chạy (${pool.length})`}
        description="Trạng thái theo cấu hình đã lưu."
        actions={
          <Button variant="outline" size="sm" disabled={resetting} onClick={resetPool}>
            {resetting ? 'Đang đặt lại...' : 'Đặt lại trạng thái'}
          </Button>
        }
      >
        <NoticeLine notice={notice} />
        {pool.length === 0 ? (
          <p className="m-0 text-[13.5px] text-muted">
            {config.proxy_enabled
              ? 'Chưa có proxy hợp lệ. Nhập danh sách ở trên rồi bấm Lưu.'
              : 'Proxy đang tắt, hệ thống kết nối thẳng tới Raybet và nguồn dữ liệu LoL.'}
          </p>
        ) : (
          <ul className="m-0 grid list-none gap-1 p-0">
            {pool.map((e) => {
              const st = entryState(e);
              const res = testResults[e.index];
              return (
                <li key={`${e.index}-${e.proxy}`} className="bg-raise px-3 py-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
                    <div className="min-w-0">
                      <span className="num mr-2 text-muted">#{e.index + 1}</span>
                      <span className="break-all font-mono text-[13px]">{e.proxy}</span>
                      <span className={`ml-2 text-[13px] font-semibold ${st.cls}`}>{st.text}</span>
                    </div>
                    <div className="flex gap-1">
                      {!e.is_active && (
                        <Button size="sm" disabled={selectingIndex !== null || testingIndex === e.index} onClick={() => void selectProxy(e.index)}>
                          {selectingIndex === e.index ? 'Đang chọn...' : 'Dùng'}
                        </Button>
                      )}
                      <Button size="sm" variant="outline" disabled={testingIndex !== null || selectingIndex === e.index} onClick={() => void testProxy(e.index)}>
                        {testingIndex === e.index ? 'Đang test...' : 'Test'}
                      </Button>
                    </div>
                  </div>
                  {res && (
                    <p className={`num m-0 mt-1.5 break-words text-[13px] ${res.ok ? 'text-pos' : 'text-live-text'}`}>
                      {res.ok ? 'OK' : 'Lỗi'}: {res.message}
                    </p>
                  )}
                  {e.last_error && <p className="m-0 mt-1 break-words text-[12.5px] text-muted">Lỗi gần nhất: {e.last_error}</p>}
                </li>
              );
            })}
          </ul>
        )}
      </SettingsBlock>
    </>
  );
}
