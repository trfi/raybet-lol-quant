import { useEffect, useId, useMemo, useState } from 'react';
import {
  detectProxyProtocol,
  normalizeProxyInput,
  parseProxyBatch,
  PROXY_PROTOCOL_OPTIONS,
  type ProxyProtocol,
} from '../../utils/proxy';
import { Button } from '../ui/Button';
import { Modal } from '../ui/Modal';
import { inputCls } from './fields';

interface ProxyImportModalProps {
  open: boolean;
  existingProxies: string[];
  busy: boolean;
  onClose: () => void;
  onImport: (proxies: string[]) => Promise<void>;
}

export function ProxyImportModal({ open, existingProxies, busy, onClose, onImport }: ProxyImportModalProps) {
  const protocolId = useId();
  const textareaId = useId();
  const [protocol, setProtocol] = useState<ProxyProtocol>('socks5');
  const [rawText, setRawText] = useState('');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setRawText('');
    setError(null);
  }, [open]);

  const parsed = useMemo(
    () => parseProxyBatch(rawText, protocol, existingProxies),
    [rawText, protocol, existingProxies],
  );

  const submit = async () => {
    setError(null);
    if (parsed.invalidLines.length > 0) {
      const sample = parsed.invalidLines
        .slice(0, 3)
        .map((it) => `dòng ${it.lineNumber}`)
        .join(', ');
      setError(`Có ${parsed.invalidLines.length} dòng sai định dạng (${sample}). Hãy sửa hoặc xóa dòng lỗi trước khi thêm.`);
      return;
    }
    if (parsed.valid.length === 0) {
      setError(
        parsed.duplicateCount > 0
          ? 'Tất cả proxy đã nhập đều trùng với danh sách hiện tại.'
          : 'Vui lòng nhập ít nhất một proxy hợp lệ.',
      );
      return;
    }
    try {
      await onImport(parsed.valid);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Thêm proxy thất bại.');
    }
  };

  return (
    <Modal
      open={open}
      title="Thêm proxy hàng loạt"
      size="lg"
      autoFocusInput={false}
      onClose={onClose}
      footer={
        <>
          <Button variant="ghost" disabled={busy} onClick={onClose}>
            Hủy
          </Button>
          <Button variant="primary" disabled={busy || parsed.valid.length === 0 || parsed.invalidLines.length > 0} onClick={() => void submit()}>
            {busy ? 'Đang thêm...' : parsed.valid.length > 0 ? `Thêm ${parsed.valid.length} proxy` : 'Thêm proxy'}
          </Button>
        </>
      }
    >
      <div className="grid gap-4 text-[14px]">
        <div className="grid gap-1.5">
          <label htmlFor={protocolId} className="text-[13.5px] text-muted">
            Giao thức mặc định
          </label>
          <select
            id={protocolId}
            disabled={busy}
            value={protocol}
            onChange={(e) => {
              setProtocol(e.target.value as ProxyProtocol);
              setError(null);
            }}
            className={`${inputCls} [color-scheme:dark]`}
          >
            {PROXY_PROTOCOL_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>

        <div className="grid gap-1.5">
          <label htmlFor={textareaId} className="text-[13.5px] text-muted">
            Danh sách proxy (mỗi dòng một proxy)
          </label>
          <textarea
            id={textareaId}
            rows={6}
            spellCheck={false}
            disabled={busy}
            value={rawText}
            onChange={(e) => {
              setRawText(e.target.value);
              setError(null);
            }}
            placeholder={
              'http://user:pass@192.0.2.10:8080\nsocks5://user:pass@192.0.2.11:1080\n192.0.2.12:8080:user:pass\n192.0.2.13:8080'
            }
            className={`${inputCls} py-2 font-mono text-[13px] leading-relaxed`}
          />
          <p className="m-0 text-[12.5px] text-dim">
            Hỗ trợ http://user:pass@host:port, socks5://user:pass@host:port, host:port:user:pass hoặc host:port. Dòng bắt đầu bằng # bị bỏ qua.
          </p>
        </div>

        {rawText.trim().length > 0 && (
          <div className="text-[13px]">
            {parsed.invalidLines.length > 0 ? (
              <p role="alert" className="m-0 text-live-text">
                {parsed.invalidLines.length} dòng chưa đúng định dạng (
                {parsed.invalidLines
                  .slice(0, 3)
                  .map((it) => `dòng ${it.lineNumber}`)
                  .join(', ')}
                {parsed.invalidLines.length > 3 ? '...' : ''}).
              </p>
            ) : (
              <p className="m-0 text-muted">
                Sẵn sàng thêm <strong className="num text-pos">{parsed.valid.length}</strong> proxy
                {parsed.duplicateCount > 0 ? (
                  <>
                    {' '}
                    (bỏ qua <span className="num">{parsed.duplicateCount}</span> dòng trùng)
                  </>
                ) : null}
                .
              </p>
            )}
          </div>
        )}

        {error && (
          <p role="alert" className="m-0 text-[13.5px] text-live-text">
            {error}
          </p>
        )}
      </div>
    </Modal>
  );
}

interface ProxyEditModalProps {
  open: boolean;
  index: number | null;
  currentProxy: string;
  busy: boolean;
  onClose: () => void;
  onSave: (index: number, nextProxy: string) => Promise<void>;
}

export function ProxyEditModal({ open, index, currentProxy, busy, onClose, onSave }: ProxyEditModalProps) {
  const protocolId = useId();
  const inputId = useId();
  const [protocol, setProtocol] = useState<ProxyProtocol>('socks5');
  const [value, setValue] = useState('');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setProtocol(detectProxyProtocol(currentProxy));
    setValue(currentProxy);
    setError(null);
  }, [open, currentProxy]);

  const submit = async () => {
    if (index === null) return;
    setError(null);
    const trimmed = value.trim();
    if (!trimmed) {
      setError('Vui lòng nhập chuỗi proxy.');
      return;
    }
    if (trimmed === currentProxy.trim()) {
      onClose();
      return;
    }
    if (trimmed.includes('****')) {
      setError('Mật khẩu cũ đang bị ẩn (****). Hãy nhập đầy đủ mật khẩu mới khi sửa proxy.');
      return;
    }
    const normalized = normalizeProxyInput(trimmed, protocol);
    if (!normalized) {
      setError('Định dạng proxy không hợp lệ. Hỗ trợ http://user:pass@host:port, socks5://user:pass@host:port, host:port:user:pass hoặc host:port.');
      return;
    }
    try {
      await onSave(index, normalized);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Cập nhật proxy thất bại.');
    }
  };

  return (
    <Modal
      open={open}
      title={index !== null ? `Sửa proxy #${index + 1}` : 'Sửa proxy'}
      size="lg"
      autoFocusInput={false}
      onClose={onClose}
      footer={
        <>
          <Button variant="ghost" disabled={busy} onClick={onClose}>
            Hủy
          </Button>
          <Button variant="primary" disabled={busy} onClick={() => void submit()}>
            {busy ? 'Đang lưu...' : 'Lưu proxy'}
          </Button>
        </>
      }
    >
      <div className="grid gap-4 text-[14px]">
        <div className="grid gap-1.5">
          <label htmlFor={protocolId} className="text-[13.5px] text-muted">
            Giao thức mặc định
          </label>
          <select
            id={protocolId}
            disabled={busy}
            value={protocol}
            onChange={(e) => {
              setProtocol(e.target.value as ProxyProtocol);
              setError(null);
            }}
            className={`${inputCls} [color-scheme:dark]`}
          >
            {PROXY_PROTOCOL_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>

        <div className="grid gap-1.5">
          <label htmlFor={inputId} className="text-[13.5px] text-muted">
            Chuỗi proxy
          </label>
          <input
            id={inputId}
            type="text"
            autoComplete="off"
            spellCheck={false}
            disabled={busy}
            value={value}
            onChange={(e) => {
              setValue(e.target.value);
              setError(null);
            }}
            placeholder="socks5://user:pass@192.0.2.10:1080"
            className={`${inputCls} font-mono text-[13px]`}
          />
          <p className="m-0 text-[12.5px] text-dim">
            Mật khẩu đã lưu hiển thị dạng ****. Nếu thay đổi, hãy nhập đầy đủ proxy mới (hỗ trợ http://, https://, socks5://, host:port:user:pass hoặc host:port).
          </p>
        </div>

        {error && (
          <p role="alert" className="m-0 text-[13.5px] text-live-text">
            {error}
          </p>
        )}
      </div>
    </Modal>
  );
}

interface ProxyDeleteModalProps {
  open: boolean;
  index: number | null;
  proxy: string;
  busy: boolean;
  onClose: () => void;
  onConfirm: (index: number) => Promise<void>;
}

export function ProxyDeleteModal({ open, index, proxy, busy, onClose, onConfirm }: ProxyDeleteModalProps) {
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
  }, [open]);

  const confirm = async () => {
    if (index === null) return;
    setError(null);
    try {
      await onConfirm(index);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Xóa proxy thất bại.');
    }
  };

  return (
    <Modal
      open={open}
      title={index !== null ? `Xóa proxy #${index + 1}?` : 'Xóa proxy?'}
      autoFocusInput={false}
      onClose={onClose}
      footer={
        <>
          <Button variant="ghost" disabled={busy} onClick={onClose}>
            Hủy
          </Button>
          <Button variant="outline" disabled={busy} onClick={() => void confirm()} className="border-live-text/70 text-live-text hover:border-live-text">
            {busy ? 'Đang xóa...' : 'Xóa proxy'}
          </Button>
        </>
      }
    >
      <div className="grid gap-3 text-[14px]">
        <p className="m-0 text-muted">Proxy này sẽ bị gỡ khỏi danh sách ngay lập tức:</p>
        <p className="m-0 break-all border border-line bg-bg px-3 py-2 font-mono text-[13px] text-fg">{proxy}</p>
        {error && (
          <p role="alert" className="m-0 text-[13.5px] text-live-text">
            {error}
          </p>
        )}
      </div>
    </Modal>
  );
}
