import { ArrowUpRight, CheckCircle2 } from 'lucide-react';
import type { BetMode, BetTarget, SignalItem } from '../../types/api';
import {
  formatK,
  formatOdds,
  formatPct,
  formatPlacedModesLabel,
  formatSignedPct,
  formatTimeVi,
  tierBadgeClass,
} from '../../utils/format';
import { signalToBetTarget } from './SignalCard';

interface SignalsTableProps {
  signals: SignalItem[];
  betMode: BetMode;
  onSelectBet: (target: BetTarget) => void;
  onInspectMatch: (matchId: string) => void;
}

export function SignalsTable({ signals, betMode, onSelectBet, onInspectMatch }: SignalsTableProps) {
  const isLive = betMode === 'live';

  return (
    <div className="overflow-x-auto rounded-xl border border-slate-800/90 bg-[#0e1622]">
      <table className="w-full min-w-[920px] border-collapse text-left text-xs">
        <thead>
          <tr className="border-b border-slate-800 bg-[#0b111b] text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            <th className="px-3 py-2.5">Tier</th>
            <th className="px-3 py-2.5">Trận Đấu / Giải</th>
            <th className="px-3 py-2.5">Vòng &amp; Kèo</th>
            <th className="px-3 py-2.5 text-right">Odds</th>
            <th className="px-3 py-2.5 text-right">Raybet De-vig</th>
            <th className="px-3 py-2.5 text-right">Quant / Jev / LLM</th>
            <th className="px-3 py-2.5 text-right">Win Prob</th>
            <th className="px-3 py-2.5 text-right">EV%</th>
            <th className="px-3 py-2.5 text-right">Kelly</th>
            <th className="px-3 py-2.5 text-right">Hành động</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-800/70">
          {signals.map((s) => (
            <tr key={s.signal_id} className="transition hover:bg-slate-900/60">
              <td className="px-3 py-2.5">
                <span className={`inline-flex rounded border px-1.5 py-0.5 text-[11px] font-bold ${tierBadgeClass(s.tier)}`}>
                  {s.tier}
                </span>
              </td>
              <td className="px-3 py-2.5">
                <button
                  type="button"
                  onClick={() => onInspectMatch(s.match_id)}
                  className="flex items-center gap-1 font-semibold text-slate-100 hover:text-cyan-300"
                >
                  <span>
                    {s.team_a} vs {s.team_b}
                  </span>
                  <ArrowUpRight className="h-3 w-3 opacity-60" />
                </button>
                <div className="text-[11px] text-slate-400">
                  {s.tournament} • {formatTimeVi(s.start_time)}
                </div>
              </td>
              <td className="px-3 py-2.5">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] font-semibold text-cyan-300">
                    {s.round_label}
                  </span>
                  <span className="font-semibold text-white">{s.selection_name_vi}</span>
                  {s.already_placed && (
                    <span className="inline-flex items-center gap-1 rounded-full border border-amber-400/50 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-bold text-amber-200">
                      <CheckCircle2 className="h-2.5 w-2.5 text-amber-300" />
                      <span>{formatPlacedModesLabel(s.placed_modes)}</span>
                    </span>
                  )}
                </div>
                <div className="mt-0.5 text-[11px] text-slate-400">{s.market_name_vi}</div>
              </td>
              <td className="px-3 py-2.5 text-right font-mono-num font-bold text-cyan-300">@{formatOdds(s.decimal_odds)}</td>
              <td className="px-3 py-2.5 text-right font-mono-num text-slate-300">{formatPct(s.implied_prob_devig, 1)}</td>
              <td className="px-3 py-2.5 text-right font-mono-num text-[11px] text-slate-400">
                {formatPct(s.stat_prob, 0)} / {formatPct(s.jev_prob, 0)} / {formatPct(s.llm_prob, 0)}
              </td>
              <td className="px-3 py-2.5 text-right font-mono-num font-bold text-emerald-300">{formatPct(s.win_prob, 1)}</td>
              <td className="px-3 py-2.5 text-right font-mono-num font-semibold text-cyan-300">
                {formatSignedPct(s.ev_pct, 1)}
              </td>
              <td className="px-3 py-2.5 text-right font-mono-num font-semibold text-amber-300">
                {formatK(s.kelly_stake_k)}
              </td>
              <td className="px-3 py-2.5 text-right">
                <button
                  type="button"
                  onClick={() => onSelectBet(signalToBetTarget(s))}
                  className={`rounded-md px-2.5 py-1.5 text-[11px] font-bold transition ${
                    isLive
                      ? 'bg-rose-600 text-white hover:bg-rose-500'
                      : 'bg-emerald-500 text-slate-950 hover:bg-emerald-400'
                  }`}
                >
                  Vào Đơn
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
