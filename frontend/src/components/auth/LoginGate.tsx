import { useState } from 'react';
import { Lock, LogIn, ShieldCheck } from 'lucide-react';
import { api, ApiError } from '../../api/client';

interface LoginGateProps {
  onAuthenticated: () => void;
}

export function LoginGate({ onAuthenticated }: LoginGateProps) {
  const [password, setPassword] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!password.trim()) {
      setError('Vui lòng nhập mật khẩu quản trị.');
      return;
    }
    setLoading(true);
    setError(null);
    try {
      await api.login(password);
      setPassword('');
      onAuthenticated();
    } catch (err) {
      setError(err instanceof ApiError || err instanceof Error ? err.message : 'Mật khẩu không đúng');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#080d14] p-4">
      <div className="w-full max-w-md rounded-2xl border border-slate-800/90 bg-[#0e1622] p-6 shadow-2xl shadow-cyan-950/30">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-cyan-400 to-teal-600 font-black text-slate-950 shadow-lg shadow-cyan-500/20">
            RB
          </div>
          <div>
            <h1 className="text-base font-bold tracking-wide text-white">RAYBET QUANT DESK</h1>
            <p className="text-xs text-slate-400">Đăng nhập quản trị 24/7 VPS</p>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="mt-6 space-y-4">
          <label className="block space-y-1.5 text-xs">
            <span className="flex items-center gap-1.5 font-semibold text-slate-300">
              <Lock className="h-3.5 w-3.5 text-cyan-400" />
              <span>Mật khẩu Dashboard (DASHBOARD_PASSWORD)</span>
            </span>
            <input
              type="password"
              autoFocus
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Nhập mật khẩu bảo vệ..."
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3.5 py-2.5 text-sm text-white focus:border-cyan-400 focus:outline-none"
            />
          </label>

          {error && (
            <div className="rounded-lg border border-rose-500/40 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="flex w-full items-center justify-center gap-2 rounded-lg bg-cyan-500 px-4 py-2.5 text-sm font-bold text-slate-950 shadow-md shadow-cyan-500/20 transition hover:bg-cyan-400 disabled:opacity-60"
          >
            <LogIn className="h-4 w-4" />
            <span>{loading ? 'Đang xác thực...' : 'Mở Khóa Dashboard'}</span>
          </button>
        </form>

        <div className="mt-5 flex items-start gap-2 rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-[11px] text-slate-400">
          <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
          <span>
            Phiên đăng nhập được ký bảo mật bằng Bearer Token. Mọi lệnh Live và thông tin ví Raybet chỉ chạy phía máy chủ.
          </span>
        </div>
      </div>
    </div>
  );
}
