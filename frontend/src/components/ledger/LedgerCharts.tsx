import type { ReactNode } from 'react';
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Legend, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { BacktestResponse, BetLedgerResponse } from '../../types/api';
import { CHART, chartAxis, chartLegend, chartTooltip } from '../charts/chartTheme';

interface LedgerChartsProps {
  ledger: BetLedgerResponse | null;
  backtest: BacktestResponse | null;
}

function ChartBlock({ title, aside, empty, children }: { title: string; aside?: ReactNode; empty: string | null; children: ReactNode }) {
  return (
    <section className="bg-panel p-4 max-md:p-3">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-3">
        <h2 className="m-0 font-display text-lg font-bold">{title}</h2>
        {aside && <span className="num text-[12.5px] text-muted">{aside}</span>}
      </div>
      {empty ? <p className="m-0 flex h-52 items-center text-[13.5px] text-muted">{empty}</p> : <div className="h-52">{children}</div>}
    </section>
  );
}

export function LedgerCharts({ ledger, backtest }: LedgerChartsProps) {
  const equity = ledger?.equity_curve ?? [];
  const values = equity.map((p) => p.cumulative_profit_k);
  const hi = Math.max(...values);
  const lo = Math.min(...values);
  const zeroAt = hi > 0 && lo < 0 ? hi / (hi - lo) : lo >= 0 ? 1 : 0;
  const calibData = (backtest?.calibration_bins ?? []).map((b) => ({
    bin: b.bin_label,
    predicted: Number((b.predicted_avg * 100).toFixed(1)),
    actual: Number((b.actual_win_rate * 100).toFixed(1)),
  }));

  return (
    <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
      <ChartBlock title="Lãi lũy kế (K)" empty={equity.length === 0 ? 'Chưa có dữ liệu. Đặt vài đơn Dry-Run hoặc chạy backtest.' : null}>
        <ResponsiveContainer width="100%" height="100%">
          <AreaChart data={equity} margin={{ top: 4, right: 8, left: -14, bottom: 0 }}>
            <defs>
              <linearGradient id="pnlStroke" x1="0" y1="0" x2="0" y2="1">
                <stop offset={zeroAt} stopColor={CHART.pos} />
                <stop offset={zeroAt} stopColor={CHART.neg} />
              </linearGradient>
              <linearGradient id="pnlFill" x1="0" y1="0" x2="0" y2="1">
                <stop offset={0} stopColor={CHART.pos} stopOpacity={0.28} />
                <stop offset={zeroAt} stopColor={CHART.pos} stopOpacity={0.04} />
                <stop offset={zeroAt} stopColor={CHART.neg} stopOpacity={0.04} />
                <stop offset={1} stopColor={CHART.neg} stopOpacity={0.28} />
              </linearGradient>
            </defs>
            <CartesianGrid stroke={CHART.grid} vertical={false} />
            <XAxis dataKey="date" {...chartAxis} />
            <YAxis {...chartAxis} />
            <ReferenceLine y={0} stroke={CHART.axis} />
            <Tooltip {...chartTooltip} />
            <Area
              type="monotone"
              dataKey="cumulative_profit_k"
              name="Lãi lũy kế (K)"
              stroke={zeroAt === 1 ? CHART.pos : zeroAt === 0 ? CHART.neg : 'url(#pnlStroke)'}
              strokeWidth={2}
              fill="url(#pnlFill)"
            />
          </AreaChart>
        </ResponsiveContainer>
      </ChartBlock>

      <ChartBlock
        title="Calibration: dự báo so với thực tế"
        aside={backtest ? `Brier ${backtest.brier_score.toFixed(3)} · LogLoss ${backtest.log_loss.toFixed(3)}` : undefined}
        empty={calibData.length === 0 ? 'Chưa có kết quả backtest. Chạy backtest ở mục bên dưới.' : null}
      >
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={calibData} margin={{ top: 4, right: 8, left: -14, bottom: 0 }}>
            <CartesianGrid stroke={CHART.grid} vertical={false} />
            <XAxis dataKey="bin" {...chartAxis} />
            <YAxis {...chartAxis} unit="%" />
            <Tooltip {...chartTooltip} />
            <Legend {...chartLegend} />
            <Bar dataKey="predicted" name="Dự báo (%)" fill={CHART.secondary} />
            <Bar dataKey="actual" name="Thực tế (%)" fill={CHART.primary} />
          </BarChart>
        </ResponsiveContainer>
      </ChartBlock>
    </div>
  );
}
