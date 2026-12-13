import type { BacktestResponse } from '../../types/api';
import { formatOdds, formatPct, formatSignedK, formatSignedPct, signedTextClass, tierTextClass } from '../../utils/format';

const th = 'py-2 font-normal text-muted';
const td = 'num py-2 text-right';

const REPLAY_SCOPE_LABEL: Record<string, string> = {
  live: 'Replay · LIVE',
  dry_run: 'Replay · Dry-Run',
  all: 'Replay · Tất cả (khử trùng kèo)',
};

export function BacktestTierTable({ backtest }: { backtest: BacktestResponse }) {
  if (backtest.tier_breakdown.length === 0) {
    return <p className="m-0 text-[13.5px] text-muted">Backtest không có đơn nào đạt tier để thống kê.</p>;
  }
  const scopeLabel =
    backtest.mode === 'replay' ? REPLAY_SCOPE_LABEL[backtest.bet_mode ?? 'all'] ?? 'Replay' : 'Walk-forward';
  return (
    <div className="overflow-x-auto">
      <p className="num m-0 mb-2 text-[13px] text-muted">
        {scopeLabel} · {backtest.sample_matches} trận · {backtest.sample_bets} đơn · max drawdown {backtest.max_drawdown_pct.toFixed(1)}%
      </p>
      <table className="w-full min-w-[520px] text-left text-[14px]">
        <thead>
          <tr className="border-b border-line-2">
            <th className={th}>Tier</th>
            <th className={`${th} text-right`}>Đơn</th>
            <th className={`${th} text-right`}>Hit rate</th>
            <th className={`${th} text-right`}>Odds TB</th>
            <th className={`${th} text-right`}>ROI</th>
            <th className={`${th} text-right`}>Lãi mô phỏng</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {backtest.tier_breakdown.map((r) => (
            <tr key={r.tier}>
              <td className={`py-2 font-display text-lg font-bold ${tierTextClass(r.tier)}`}>{r.tier}</td>
              <td className={td}>{r.bets}</td>
              <td className={td}>{formatPct(r.hit_rate, 1)}</td>
              <td className={td}>{formatOdds(r.avg_odds)}</td>
              <td className={`${td} ${signedTextClass(r.roi_pct)}`}>{formatSignedPct(r.roi_pct, 1)}</td>
              <td className={`${td} font-semibold ${signedTextClass(r.profit_k)}`}>
                {formatSignedK(r.profit_k, 1)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
