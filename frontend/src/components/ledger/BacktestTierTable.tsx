import { FlaskConical } from 'lucide-react';
import type { BacktestResponse } from '../../types/api';
import { formatK, formatOdds, formatPct, formatSignedPct, tierBadgeClass } from '../../utils/format';

interface BacktestTierTableProps {
  backtest: BacktestResponse;
}

export function BacktestTierTable({ backtest }: BacktestTierTableProps) {
  if (backtest.tier_breakdown.length === 0) return null;

  return (
    <div className="rounded-xl border border-slate-800/90 bg-[#0e1622] p-4">
      <div className="mb-3 flex items-center justify-between">
        <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-slate-200">
          <FlaskConical className="h-4 w-4 text-cyan-400" />
          <span>
            Phân Tích Backtest Theo Tier ({backtest.sample_matches} trận • {backtest.sample_bets} đơn)
          </span>
        </div>
        <span className="font-mono-num text-xs text-slate-400">
          Max Drawdown: {backtest.max_drawdown_pct.toFixed(1)}%
        </span>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs">
          <thead>
            <tr className="border-b border-slate-800 text-[11px] text-slate-400">
              <th className="py-2">Tier</th>
              <th className="py-2 text-right">Số Đơn</th>
              <th className="py-2 text-right">Tỉ Lệ Thắng</th>
              <th className="py-2 text-right">Odds TB</th>
              <th className="py-2 text-right">ROI%</th>
              <th className="py-2 text-right">Lợi Nhuận Mô Phỏng</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/70 font-mono-num">
            {backtest.tier_breakdown.map((row) => (
              <tr key={row.tier}>
                <td className="py-2">
                  <span className={`rounded border px-2 py-0.5 text-[11px] font-bold ${tierBadgeClass(row.tier)}`}>
                    Tier {row.tier}
                  </span>
                </td>
                <td className="py-2 text-right text-slate-200">{row.bets}</td>
                <td className="py-2 text-right font-bold text-emerald-300">{formatPct(row.hit_rate, 1)}</td>
                <td className="py-2 text-right text-cyan-300">@{formatOdds(row.avg_odds)}</td>
                <td className="py-2 text-right font-semibold text-cyan-300">{formatSignedPct(row.roi_pct, 1)}</td>
                <td className="py-2 text-right font-semibold text-emerald-300">+{formatK(row.profit_k, 1)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
