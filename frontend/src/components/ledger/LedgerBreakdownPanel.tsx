import { useState } from 'react';
import { BarChart3 } from 'lucide-react';
import type { BetLedgerBreakdowns, LedgerBreakdownRow } from '../../types/api';
import { clvTextClass, formatClv, formatK, formatPct, formatSignedPct } from '../../utils/format';

interface LedgerBreakdownPanelProps {
  breakdowns: BetLedgerBreakdowns | undefined;
}

type BreakdownTabKey = keyof BetLedgerBreakdowns;

const BREAKDOWN_TABS: { key: BreakdownTabKey; label: string }[] = [
  { key: 'by_tier', label: 'Tier' },
  { key: 'by_category', label: 'Nhóm Kèo (Chính/Phụ)' },
  { key: 'by_market_type', label: 'Loại Kèo' },
  { key: 'by_tournament', label: 'Giải Đấu' },
  { key: 'by_source', label: 'Nguồn (Auto-Bet / 1-Click)' },
];

export function LedgerBreakdownPanel({ breakdowns }: LedgerBreakdownPanelProps) {
  const [activeTab, setActiveTab] = useState<BreakdownTabKey>('by_tier');

  const rows: LedgerBreakdownRow[] = breakdowns?.[activeTab] ?? [];

  return (
    <section className="rounded-xl border border-slate-800/90 bg-[#0e1622] p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-slate-200">
          <BarChart3 className="h-4 w-4 text-cyan-400" />
          <span>Phân Tích Hiệu Suất Theo Chiều Dữ Liệu</span>
        </div>

        <div className="flex flex-wrap rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-[11px]">
          {BREAKDOWN_TABS.map((tab) => (
            <button
              key={tab.key}
              type="button"
              onClick={() => setActiveTab(tab.key)}
              className={`rounded-md px-2.5 py-1 font-semibold transition ${
                activeTab === tab.key ? 'bg-cyan-500 text-slate-950' : 'text-slate-400 hover:text-white'
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </div>

      {rows.length === 0 ? (
        <div className="rounded-lg border border-slate-800/80 bg-[#0a1019] py-6 text-center text-xs text-slate-500">
          Chưa có dữ liệu phân tích cho nhóm này.
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[680px] text-left text-xs">
            <thead>
              <tr className="border-b border-slate-800 text-[11px] uppercase text-slate-400">
                <th className="py-2">Phân Loại</th>
                <th className="py-2 text-right">Tổng Đơn</th>
                <th className="py-2 text-right">W / L</th>
                <th className="py-2 text-right">Hit Rate</th>
                <th className="py-2 text-right">Tổng Vốn</th>
                <th className="py-2 text-right">Lãi / Lỗ</th>
                <th className="py-2 text-right">ROI%</th>
                <th className="py-2 text-right">CLV TB%</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 font-mono-num">
              {rows.map((row) => (
                <tr key={row.key} className="hover:bg-slate-900/50">
                  <td className="py-2 font-sans font-semibold text-slate-100">{row.label || row.key}</td>
                  <td className="py-2 text-right text-slate-200">{row.bets}</td>
                  <td className="py-2 text-right text-slate-300">
                    {row.won}W / {row.lost}L
                  </td>
                  <td className="py-2 text-right font-semibold text-emerald-300">{formatPct(row.hit_rate, 1)}</td>
                  <td className="py-2 text-right text-amber-300">{formatK(row.staked_k)}</td>
                  <td
                    className={`py-2 text-right font-bold ${
                      row.profit_k > 0 ? 'text-emerald-300' : row.profit_k < 0 ? 'text-rose-400' : 'text-slate-400'
                    }`}
                  >
                    {row.profit_k > 0 ? '+' : ''}
                    {formatK(row.profit_k, 1)}
                  </td>
                  <td
                    className={`py-2 text-right font-semibold ${
                      row.roi_pct > 0 ? 'text-cyan-300' : row.roi_pct < 0 ? 'text-rose-400' : 'text-slate-400'
                    }`}
                  >
                    {formatSignedPct(row.roi_pct, 1)}
                  </td>
                  <td className={`py-2 text-right font-semibold ${clvTextClass(row.avg_clv_pct)}`}>
                    {formatClv(row.avg_clv_pct)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
