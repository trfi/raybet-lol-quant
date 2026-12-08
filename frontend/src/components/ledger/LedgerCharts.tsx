import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import type { BacktestResponse, BetLedgerResponse } from '../../types/api';

interface LedgerChartsProps {
  ledger: BetLedgerResponse | null;
  backtest: BacktestResponse | null;
}

export function LedgerCharts({ ledger, backtest }: LedgerChartsProps) {
  const calibData = (backtest?.calibration_bins ?? []).map((b) => ({
    bin: b.bin_label,
    predicted: Number((b.predicted_avg * 100).toFixed(1)),
    actual: Number((b.actual_win_rate * 100).toFixed(1)),
  }));

  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
      <div className="rounded-xl border border-slate-800/90 bg-[#0e1622] p-4">
        <div className="mb-2 flex items-center justify-between">
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-300">
            Đường Lợi Nhuận Lũy Kế (VND K)
          </h3>
          <span className="font-mono-num text-xs text-emerald-300">
            ROI: {ledger ? `${ledger.summary.roi_pct.toFixed(1)}%` : '—'}
          </span>
        </div>
        {(ledger?.equity_curve?.length ?? 0) > 0 ? (
          <div className="h-52">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={ledger?.equity_curve} margin={{ top: 8, right: 12, left: -16, bottom: 0 }}>
                <defs>
                  <linearGradient id="pnlGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#10b981" stopOpacity={0.35} />
                    <stop offset="95%" stopColor="#10b981" stopOpacity={0.02} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                <XAxis dataKey="date" stroke="#94a3b8" fontSize={11} />
                <YAxis stroke="#94a3b8" fontSize={11} />
                <Tooltip
                  contentStyle={{ backgroundColor: '#0f172a', border: '1px solid #334155', fontSize: 12 }}
                />
                <Area
                  type="monotone"
                  dataKey="cumulative_profit_k"
                  name="Lãi/Lỗ lũy kế (K)"
                  stroke="#10b981"
                  strokeWidth={2}
                  fill="url(#pnlGrad)"
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        ) : (
          <div className="flex h-52 items-center justify-center text-xs text-slate-500">
            Chưa có dữ liệu đường vốn. Hãy đặt đơn Dry-Run hoặc chạy Backtest.
          </div>
        )}
      </div>

      <div className="rounded-xl border border-slate-800/90 bg-[#0e1622] p-4">
        <div className="mb-2 flex items-center justify-between">
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-300">
            Độ Chuẩn Xác Hiệu Chỉnh (Calibration — Dự Báo vs Thực Tế)
          </h3>
          {backtest && (
            <span className="font-mono-num text-xs text-cyan-300">
              Brier {backtest.brier_score.toFixed(3)} • LogLoss {backtest.log_loss.toFixed(3)}
            </span>
          )}
        </div>
        {calibData.length > 0 ? (
          <div className="h-52">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={calibData} margin={{ top: 8, right: 12, left: -16, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                <XAxis dataKey="bin" stroke="#94a3b8" fontSize={11} />
                <YAxis stroke="#94a3b8" fontSize={11} unit="%" />
                <Tooltip
                  contentStyle={{ backgroundColor: '#0f172a', border: '1px solid #334155', fontSize: 12 }}
                />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Bar dataKey="predicted" name="Xác suất dự báo (%)" fill="#38bdf8" radius={[3, 3, 0, 0]} />
                <Bar dataKey="actual" name="Tỉ lệ thắng thực tế (%)" fill="#10b981" radius={[3, 3, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        ) : (
          <div className="flex h-52 items-center justify-center text-xs text-slate-500">
            Chưa có kết quả Backtest. Nhấn &quot;Chạy Backtest Walk-Forward&quot;.
          </div>
        )}
      </div>
    </div>
  );
}
