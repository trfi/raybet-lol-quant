import { RefreshCw, Shield } from 'lucide-react';
import type { ProviderName, SystemStatusResponse } from '../../types/api';

interface ProviderDiagnosticsProps {
  status: SystemStatusResponse | null;
  testingAuth: boolean;
  checkingProvider: ProviderName | null;
  onRefreshAuth: () => void;
  onCheckProvider: (provider: ProviderName) => void;
}

export function ProviderDiagnostics({
  status,
  testingAuth,
  checkingProvider,
  onRefreshAuth,
  onCheckProvider,
}: ProviderDiagnosticsProps) {
  return (
    <section className="space-y-4 rounded-xl border border-slate-800/90 bg-[#0e1622] p-5">
      <div className="flex items-center justify-between gap-2 border-b border-slate-800 pb-3">
        <div className="flex items-center gap-2">
          <Shield className="h-4 w-4 text-emerald-400" />
          <h2 className="text-sm font-bold text-white">Chẩn Đoán Kết Nối &amp; Phiên Raybet</h2>
        </div>
        <button
          type="button"
          onClick={onRefreshAuth}
          disabled={testingAuth || checkingProvider !== null}
          className="flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-semibold text-slate-200 hover:bg-slate-800 disabled:opacity-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${testingAuth ? 'animate-spin' : ''}`} />
          <span>Kiểm Tra &amp; Làm Mới Token</span>
        </button>
      </div>

      <div className="space-y-2.5 text-xs">
        {status &&
          (Object.entries(status.providers) as [ProviderName, SystemStatusResponse['providers']['raybet']][]).map(
            ([name, info]) => {
              const isChecking = checkingProvider === name;
              return (
                <div
                  key={name}
                  className="flex items-center justify-between gap-3 rounded-lg border border-slate-800 bg-[#0a1019] px-3 py-2.5"
                >
                  <div className="min-w-0 flex-1">
                    <div className="font-bold uppercase text-slate-200">{name}</div>
                    <div className="mt-0.5 break-words text-[11px] text-slate-400">{info.message}</div>
                  </div>
                  <div className="flex shrink-0 items-center gap-2.5">
                    <div className="text-right">
                      <span
                        className={`inline-block rounded px-2 py-0.5 text-[10px] font-bold uppercase ${
                          info.status === 'healthy'
                            ? 'bg-emerald-500/15 text-emerald-300'
                            : info.status === 'degraded'
                              ? 'bg-amber-500/15 text-amber-300'
                              : 'bg-rose-500/15 text-rose-300'
                        }`}
                      >
                        {info.status}
                      </span>
                      {info.latency_ms != null && (
                        <div className="mt-0.5 font-mono-num text-[10px] text-slate-500">{info.latency_ms} ms</div>
                      )}
                    </div>
                    <button
                      type="button"
                      onClick={() => onCheckProvider(name)}
                      disabled={testingAuth || checkingProvider !== null}
                      title={`Kiểm tra riêng ${name.toUpperCase()}`}
                      className="inline-flex items-center gap-1 rounded-md border border-slate-700 bg-slate-900 px-2 py-1 text-[10px] font-semibold text-slate-200 transition hover:border-cyan-500/50 hover:bg-slate-800 disabled:opacity-50"
                    >
                      <RefreshCw className={`h-3 w-3 ${isChecking ? 'animate-spin text-cyan-300' : ''}`} />
                      <span>{isChecking ? 'Đang KT...' : 'Kiểm tra'}</span>
                    </button>
                  </div>
                </div>
              );
            },
          )}
      </div>

      <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-[11px] text-slate-400">
        <p className="font-semibold text-slate-200">Bảo mật thông tin đăng nhập</p>
        <p className="mt-1">
          Toàn bộ JWT Raybet, mật khẩu, TypeSafe Jev API key và LLM API key chỉ lưu cục bộ trên máy chủ Python và
          không bao giờ gửi ra trình duyệt.
        </p>
      </div>
    </section>
  );
}
