import { useId, useState, type FormEvent } from 'react';
import { api } from '../../api/client';
import { Button } from '../ui/Button';
import { LogoMark } from '../ui/Logo';

interface LoginGateProps {
  onAuthenticated: () => void;
}

export function LoginGate({ onAuthenticated }: LoginGateProps) {
  const [password, setPassword] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inputId = useId();
  const errorId = useId();

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!password.trim()) {
      setError('Nhập mật khẩu dashboard.');
      return;
    }
    setLoading(true);
    setError(null);
    try {
      await api.login(password);
      setPassword('');
      onAuthenticated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Mật khẩu không đúng');
    } finally {
      setLoading(false);
    }
  };

  return (
    <main className="grid min-h-dvh place-items-center bg-bg p-4">
      <div className="cut-corner-lg w-full max-w-sm bg-panel p-7 max-sm:p-5">
        <div className="flex items-center gap-3">
          <LogoMark size={40} />
          <div>
            <h1 className="m-0 font-display text-[28px] font-extrabold italic leading-none">RAYBET</h1>
            <p className="m-0 text-[13px] text-muted">Quant Desk</p>
          </div>
        </div>

        <form onSubmit={submit} className="mt-7 grid gap-4" noValidate>
          <div className="grid gap-1.5">
            <label htmlFor={inputId} className="text-[14px] font-semibold">
              Mật khẩu dashboard
            </label>
            <input
              id={inputId}
              type="password"
              autoComplete="current-password"
              autoFocus
              value={password}
              aria-invalid={error ? true : undefined}
              aria-describedby={error ? errorId : undefined}
              onChange={(e) => setPassword(e.target.value)}
              className="min-h-11 border border-line-2 bg-bg px-3 text-[15px] text-fg"
            />
            {error && (
              <p id={errorId} role="alert" className="m-0 text-[13.5px] text-live-text">
                {error}
              </p>
            )}
          </div>
          <Button type="submit" variant="primary" size="lg" disabled={loading}>
            {loading ? 'Đang xác thực...' : 'Đăng nhập'}
          </Button>
        </form>

        <p className="m-0 mt-5 text-[12.5px] text-muted">
          Phiên được ký bằng Bearer token. Lệnh LIVE và thông tin ví Raybet chỉ chạy trên máy chủ.
        </p>
      </div>
    </main>
  );
}
