import { Target, TrendingUp, Zap } from 'lucide-react';
import type { DashboardKpis } from '../../types/api';
import { formatPct, formatSignedPct } from '../../utils/format';

interface KpiStripProps {
  kpis: DashboardKpis | undefined;
  fallbackCount: number;
}

export function KpiStrip({ kpis, fallbackCount }: KpiStripProps) {
  return (
    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
      <div className="rounded-xl border border-slate-800/90 bg-[#0e1622] p-3.5">
        <div className="flex items-center justify-between text-xs text-slate-400">
          <span>Trận LOL Sắp Diễn Ra</span>
          <Zap className="h-4 w-4 text-cyan-400" />
        </div>
        <div className="mt-1 font-mono-num text-2xl font-bold text-white">{kpis?.upcoming_matches ?? 0}</div>
        <div className="mt-0.5 text-[11px] text-slate-400">
          {kpis?.total_markets_analyzed ?? 0} kèo chính &amp; phụ đã phân tích
        </div>
      </div>

      <div className="rounded-xl border border-slate-800/90 bg-[#0e1622] p-3.5">
        <div className="flex items-center justify-between text-xs text-slate-400">
          <span>Tín Hiệu Đạt Chuẩn</span>
          <Target className="h-4 w-4 text-emerald-400" />
        </div>
        <div className="mt-1 font-mono-num text-2xl font-bold text-emerald-300">
          {kpis?.active_signals ?? fallbackCount}
        </div>
        <div className="mt-0.5 text-[11px] text-emerald-300/80">
          {kpis?.tier_s_signals ?? 0} đơn Tier S ưu tiên cao
        </div>
      </div>

      <div className="rounded-xl border border-slate-800/90 bg-[#0e1622] p-3.5">
        <div className="flex items-center justify-between text-xs text-slate-400">
          <span>Tỉ Lệ Thắng TB Top Signals</span>
          <TrendingUp className="h-4 w-4 text-sky-400" />
        </div>
        <div className="mt-1 font-mono-num text-2xl font-bold text-sky-300">
          {formatPct(kpis?.avg_top_win_prob ?? null, 1)}
        </div>
        <div className="mt-0.5 text-[11px] text-slate-400">Tổ hợp Quant + TypeSafe Jev + LLM</div>
      </div>

      <div className="rounded-xl border border-slate-800/90 bg-[#0e1622] p-3.5">
        <div className="flex items-center justify-between text-xs text-slate-400">
          <span>Lợi Thế EV Trung Bình</span>
          <TrendingUp className="h-4 w-4 text-amber-400" />
        </div>
        <div className="mt-1 font-mono-num text-2xl font-bold text-amber-300">
          {formatSignedPct(kpis?.avg_top_ev_pct ?? null, 1)}
        </div>
        <div className="mt-0.5 text-[11px] text-slate-400">Đã khử biên lợi nhuận nhà cái (De-vig)</div>
      </div>
    </div>
  );
}
