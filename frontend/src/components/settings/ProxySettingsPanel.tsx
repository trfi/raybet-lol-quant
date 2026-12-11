import { useEffect, useRef, useState } from 'react';
import { api } from '../../api/client';
import type { AppConfig, ProxyPoolEntry } from '../../types/api';
import { formatShortTime, formatTimeVi } from '../../utils/format';
import { parseProxyDisplay } from '../../utils/proxy';
import { Button } from '../ui/Button';
import { CheckRow, NoticeLine, SettingsBlock, type InlineNotice } from './fields';
import { ProxyDeleteModal, ProxyEditModal, ProxyImportModal } from './ProxyModals';

interface ProxySettingsPanelProps {
  config: AppConfig;
  onProxyConfigSynced: (updated: AppConfig) => void;
  onPoolStatusUpdated: (entries: ProxyPoolEntry[]) => void;
}

const errText = (err: unknown, fallback: string) => (err instanceof Error ? err.message : fallback);

function entryState(e: ProxyPoolEntry): { text: string; cls: string } {
  const cooldown = Math.max(0, Math.ceil(e.cooldown_remaining_sec));
  if (!e.healthy || cooldown > 0) {
    return {
      text: cooldown > 0 ? `Tạm nghỉ ${cooldown}s · lỗi ${e.failure_count}` : `Lỗi (${e.failure_count})`,
      cls: 'text-neg',
    };
  }
  if (e.is_active) {
    return { text: 'Đang dùng', cls: 'text-pos' };
  }
  if (e.failure_count > 0 || e.last_error) {
    const count = Math.max(1, e.failure_count);
    return { text: `Dự phòng · từng lỗi (${count})`, cls: 'text-live-text' };
  }
  return { text: 'Dự phòng', cls: 'text-muted' };
}

export function ProxySettingsPanel({ config, onProxyConfigSynced, onPoolStatusUpdated }: ProxySettingsPanelProps) {
  const [toggling, setToggling] = useState(false);
  const [mutating, setMutating] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [testingIndex, setTestingIndex] = useState<number | null>(null);
  const [selectingIndex, setSelectingIndex] = useState<number | null>(null);
  const [flashedTest, setFlashedTest] = useState<{ index: number; ok: boolean; seq: number } | null>(null);
  const flashTimerRef = useRef<number | null>(null);
  const flashSeqRef = useRef(0);
  const [notice, setNotice] = useState<InlineNotice | null>(null);

  useEffect(() => {
    return () => {
      if (flashTimerRef.current !== null) window.clearTimeout(flashTimerRef.current);
    };
  }, []);

  const [importOpen, setImportOpen] = useState(false);
  const [editTarget, setEditTarget] = useState<{ index: number; proxy: string } | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<{ index: number; proxy: string } | null>(null);

  const pool = config.proxy_pool_status ?? [];
  const currentProxies = pool.length > 0 ? pool.map((e) => e.proxy) : (config.proxy_urls ?? []);
  const rowBusy = mutating || resetting || selectingIndex !== null;

  const toggleProxyEnabled = async (nextEnabled: boolean) => {
    setToggling(true);
    setNotice(null);
    try {
      const updated = await api.updateConfig({ proxy_enabled: nextEnabled });
      onProxyConfigSynced(updated);
      setNotice({
        ok: true,
        text: nextEnabled ? 'Đã bật proxy cho các kết nối ra ngoài.' : 'Đã tắt proxy, hệ thống kết nối trực tiếp.',
      });
    } catch (err) {
      setNotice({ ok: false, text: errText(err, 'Cập nhật trạng thái bật/tắt proxy thất bại') });
    } finally {
      setToggling(false);
    }
  };

  const persistProxyList = async (nextList: string[], successMessage: string) => {
    setMutating(true);
    setNotice(null);
    try {
      const updated = await api.updateConfig({
        proxy_url: nextList[0] ?? '',
        proxy_urls: nextList,
      });
      onProxyConfigSynced(updated);
      setNotice({ ok: true, text: successMessage });
    } finally {
      setMutating(false);
    }
  };

  const handleImport = async (added: string[]) => {
    const nextList = [...currentProxies, ...added];
    await persistProxyList(nextList, `Đã thêm ${added.length} proxy vào danh sách.`);
  };

  const handleEditSave = async (index: number, nextProxy: string) => {
    const nextList = currentProxies.map((p, i) => (i === index ? nextProxy : p));
    await persistProxyList(nextList, `Đã cập nhật proxy #${index + 1}.`);
  };

  const handleDeleteConfirm = async (index: number) => {
    const nextList = currentProxies.filter((_, i) => i !== index);
    await persistProxyList(nextList, `Đã xóa proxy #${index + 1}.`);
  };

  const resetPool = async () => {
    setResetting(true);
    setNotice(null);
    try {
      const res = await api.resetProxyPool();
      const next = Array.isArray(res) ? res : Array.isArray(res.proxy_pool_status) ? res.proxy_pool_status : null;
      if (next) onPoolStatusUpdated(next);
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
      if (Array.isArray(res.proxy_pool_status)) onPoolStatusUpdated(res.proxy_pool_status);
      flashSeqRef.current += 1;
      setFlashedTest({ index, ok: res.ok, seq: flashSeqRef.current });
      if (flashTimerRef.current !== null) window.clearTimeout(flashTimerRef.current);
      flashTimerRef.current = window.setTimeout(() => {
        setFlashedTest(null);
        flashTimerRef.current = null;
      }, 1200);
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
      <SettingsBlock
        title={`Danh sách proxy (${pool.length})`}
        description="Proxy đang chọn dùng làm kết nối chính, các proxy còn lại tự động dự phòng khi lỗi. Thay đổi được lưu ngay."
        actions={
          <>
            {pool.length > 0 && (
              <Button variant="outline" size="sm" disabled={resetting || mutating} onClick={() => void resetPool()}>
                {resetting ? 'Đang đặt lại...' : 'Đặt lại trạng thái'}
              </Button>
            )}
            <Button variant="primary" size="sm" disabled={mutating} onClick={() => setImportOpen(true)}>
              Thêm proxy
            </Button>
          </>
        }
      >
        <div className="mb-3">
          <CheckRow
            label="Bật proxy"
            hint={
              config.proxy_enabled
                ? 'Đang định tuyến kết nối Raybet, LoL Stats và Telegram qua cụm proxy bên dưới.'
                : 'Proxy đang tắt, hệ thống kết nối thẳng tới Raybet và nguồn dữ liệu LoL.'
            }
            checked={config.proxy_enabled}
            disabled={toggling}
            onChange={(v) => void toggleProxyEnabled(v)}
          />
        </div>

        <NoticeLine notice={notice} />

        {pool.length === 0 ? (
          <div className="border border-line bg-bg px-4 py-5">
            <p className="m-0 text-[14px] text-muted">
              Chưa có proxy nào trong danh sách. Bấm <strong>Thêm proxy</strong> để nhập một hoặc nhiều proxy cùng lúc.
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto border border-line bg-bg">
            <table className="w-full min-w-[820px] border-collapse text-left text-[13.5px]">
              <thead>
                <tr className="border-b border-line bg-panel text-[12.5px] font-medium text-dim">
                  <th scope="col" className="w-12 px-3 py-2.5">
                    #
                  </th>
                  <th scope="col" className="w-20 px-3 py-2.5">
                    Loại
                  </th>
                  <th scope="col" className="px-3 py-2.5">
                    Host &amp; Port
                  </th>
                  <th scope="col" className="w-56 px-3 py-2.5">
                    Trạng thái
                  </th>
                  <th scope="col" className="px-3 py-2.5">
                    Kết quả test
                  </th>
                  <th scope="col" className="w-56 px-3 py-2.5 text-right">
                    Thao tác
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {pool.map((e) => {
                  const st = entryState(e);
                  const parts = parseProxyDisplay(e.proxy);
                  const lt = e.last_test ?? null;
                  const isTesting = testingIndex === e.index;
                  const isSelecting = selectingIndex === e.index;
                  const isFlashed = flashedTest?.index === e.index;
                  const flashCls = isFlashed
                    ? flashedTest.ok
                      ? 'animate-flash-ok'
                      : 'animate-flash-err'
                    : '';
                  return (
                    <tr key={`${e.index}-${e.proxy}`} className="bg-bg transition hover:bg-raise">
                      <td className="num px-3 py-2.5 text-dim">#{e.index + 1}</td>
                      <td className="px-3 py-2.5 font-display text-[15px] font-bold tracking-wide text-fg">
                        {parts.type}
                      </td>
                      <td className="px-3 py-2.5" title={e.proxy}>
                        <span className="num font-mono text-[13.5px] text-fg">{parts.hostPort}</span>
                      </td>
                      <td
                        className="px-3 py-2.5"
                        title={
                          e.last_error
                            ? [e.last_error_at ? `Lúc ${formatTimeVi(e.last_error_at)}` : null, e.last_error]
                                .filter(Boolean)
                                .join(' · ')
                            : undefined
                        }
                      >
                        <span className={`block font-semibold ${st.cls}`}>{st.text}</span>
                        {e.last_error && (
                          <span className="mt-0.5 block max-w-[220px] truncate text-[12.5px] text-muted">
                            {e.last_error_at ? `${formatShortTime(e.last_error_at)} · ` : ''}
                            {e.last_error}
                          </span>
                        )}
                      </td>
                      <td
                        key={isFlashed ? `flash-${flashedTest.seq}` : 'idle'}
                        className={`px-3 py-2.5 transition-opacity ${isTesting ? 'opacity-50' : ''} ${flashCls}`}
                        title={
                          lt
                            ? [
                                lt.tested_at ? `Lúc ${formatTimeVi(lt.tested_at)}` : null,
                                lt.error ? `Lỗi: ${lt.error}` : null,
                              ]
                                .filter(Boolean)
                                .join(' · ')
                            : undefined
                        }
                      >
                        {lt ? (
                          lt.ok ? (
                            <span
                              className={`inline-flex flex-wrap items-baseline gap-x-2.5 gap-y-0.5 ${isFlashed ? 'animate-fade-in' : ''}`}
                            >
                              <span className="font-semibold text-pos">OK</span>
                              {lt.latency_ms !== null && <span className="num text-fg">{lt.latency_ms} ms</span>}
                              {lt.exit_ip && <span className="num font-mono text-[13px] text-muted">{lt.exit_ip}</span>}
                            </span>
                          ) : (
                            <span
                              className={`inline-flex max-w-[260px] flex-wrap items-baseline gap-x-2 gap-y-0.5 ${isFlashed ? 'animate-fade-in' : ''}`}
                            >
                              <span className="font-semibold text-live-text">Lỗi</span>
                              {lt.latency_ms !== null && <span className="num text-muted">{lt.latency_ms} ms</span>}
                              {lt.error && <span className="truncate text-[13px] text-muted">{lt.error}</span>}
                            </span>
                          )
                        ) : (
                          <span className="text-dim">Chưa test</span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-right">
                        <div className="inline-flex items-center justify-end gap-1.5 whitespace-nowrap">
                          {!e.is_active && (
                            <Button
                              size="sm"
                              variant="ghost"
                              aria-busy={isSelecting || undefined}
                              disabled={rowBusy || testingIndex !== null}
                              onClick={() => void selectProxy(e.index)}
                            >
                              Dùng
                            </Button>
                          )}
                          <Button
                            size="sm"
                            variant="outline"
                            aria-busy={isTesting || undefined}
                            disabled={rowBusy || testingIndex !== null}
                            onClick={() => void testProxy(e.index)}
                          >
                            Test
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            disabled={rowBusy || testingIndex !== null}
                            onClick={() => setEditTarget({ index: e.index, proxy: e.proxy })}
                          >
                            Sửa
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={rowBusy || testingIndex !== null}
                            onClick={() => setDeleteTarget({ index: e.index, proxy: e.proxy })}
                            className="text-live-text hover:border-live-text"
                          >
                            Xóa
                          </Button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </SettingsBlock>

      <ProxyImportModal
        open={importOpen}
        existingProxies={currentProxies}
        busy={mutating}
        onClose={() => setImportOpen(false)}
        onImport={handleImport}
      />

      <ProxyEditModal
        open={editTarget !== null}
        index={editTarget?.index ?? null}
        currentProxy={editTarget?.proxy ?? ''}
        busy={mutating}
        onClose={() => setEditTarget(null)}
        onSave={handleEditSave}
      />

      <ProxyDeleteModal
        open={deleteTarget !== null}
        index={deleteTarget?.index ?? null}
        proxy={deleteTarget?.proxy ?? ''}
        busy={mutating}
        onClose={() => setDeleteTarget(null)}
        onConfirm={handleDeleteConfirm}
      />
    </>
  );
}
