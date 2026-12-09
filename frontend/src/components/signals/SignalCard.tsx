import { AlertTriangle, ArrowUpRight, CheckCircle2, Clock, ShieldCheck, Sparkles } from 'lucide-react';
import type { BetMode, BetTarget, SignalItem } from '../../types/api';
import {
  formatK,
  formatOdds,
  formatPct,
  formatPlacedModesLabel,
  formatSignedPct,
  formatTimeVi,
  reliabilityBadgeClass,
  reliabilityLabelVi,
  tierBadgeClass,
} from '../../utils/format';
import { ProbabilityBar } from './ProbabilityBar';

interface SignalCardProps {
  signal: SignalItem;
  betMode: BetMode;
  onSelectBet: (target: BetTarget) => void;
  onInspectMatch: (matchId: string) => void;
}

export function signalToBetTarget(s: SignalItem): BetTarget {
  return {
    match_id: s.match_id,
    match_label: `${s.team_a} vs ${s.team_b}`,
    tournament: s.tournament,
    round_label: s.round_label,
    market_id: s.market_id,
    market_name_vi: s.market_name_vi,
    selection_id: s.selection_id,
    selection_name_vi: s.selection_name_vi,
    decimal_odds: s.decimal_odds,
    win_prob: s.win_prob,
    ev_pct: s.ev_pct,
    kelly_stake_k: s.kelly_stake_k,
    min_stake_k: s.min_stake_k,
    max_stake_k: s.max_stake_k,
    signal_id: s.signal_id,
    tier: s.tier,
    warnings: s.warnings,
  };
}

export function SignalCard({ signal, betMode, onSelectBet, onInspectMatch }: SignalCardProps) {
  const isLive = betMode === 'live';
  const isOutright = signal.bo_format?.toUpperCase() === 'OUTRIGHT';

  return (
    <article className="group flex flex-col justify-between rounded-xl border border-slate-800/90 bg-[#0e1622] p-4 transition hover:border-cyan-500/40 hover:bg-[#111b2a]">
      <div>
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-1.5">
              <span
                className={`inline-flex items-center rounded border px-1.5 py-0.5 text-[11px] font-bold ${tierBadgeClass(signal.tier)}`}
              >
                Tier {signal.tier}
              </span>
              <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] font-semibold text-cyan-300">
                {signal.round_label}
              </span>
              <span className="rounded bg-slate-800/80 px-1.5 py-0.5 text-[10px] font-medium text-slate-300">
                {signal.market_category === 'main' ? 'Kèo Chính' : 'Kèo Phụ / Prop'}
              </span>
              <span
                className={`rounded px-1.5 py-0.5 text-[10px] font-mono-num ${
                  isOutright
                    ? 'border border-violet-500/45 bg-violet-500/15 font-bold text-violet-300'
                    : 'bg-slate-800/60 text-slate-400'
                }`}
              >
                {isOutright ? 'CHUNG CUỘC' : signal.bo_format}
              </span>
              {signal.already_placed && (
                <span className="inline-flex items-center gap-1 rounded-full border border-amber-400/50 bg-amber-500/15 px-2 py-0.5 text-[10px] font-bold text-amber-200">
                  <CheckCircle2 className="h-3 w-3 text-amber-300" />
                  <span>{formatPlacedModesLabel(signal.placed_modes)}</span>
                </span>
              )}
            </div>
            <button
              type="button"
              onClick={() => onInspectMatch(signal.match_id)}
              className="mt-2 flex items-center gap-1 text-left text-sm font-bold text-slate-100 hover:text-cyan-300"
            >
              <span className="truncate">
                {isOutright ? signal.team_a : `${signal.team_a} vs ${signal.team_b}`}
              </span>
              <ArrowUpRight className="h-3.5 w-3.5 shrink-0 opacity-60 group-hover:opacity-100" />
            </button>
            <div className="mt-0.5 flex items-center gap-2 text-[11px] text-slate-400">
              <span className="truncate">{signal.tournament}</span>
              <span>•</span>
              <span className="inline-flex shrink-0 items-center gap-1 font-mono-num">
                <Clock className="h-3 w-3" />
                {formatTimeVi(signal.start_time)}
              </span>
            </div>
          </div>

          <div className="shrink-0 rounded-lg border border-cyan-500/30 bg-cyan-950/30 px-2.5 py-1.5 text-right">
            <div className="text-[10px] uppercase text-cyan-300/80">Odds Raybet</div>
            <div className="font-mono-num text-lg font-black leading-tight text-cyan-300">
              @{formatOdds(signal.decimal_odds)}
            </div>
          </div>
        </div>

        <div className="mt-3 rounded-lg border border-slate-800 bg-[#0b121c] px-3 py-2">
          <div className="text-[11px] text-slate-400">{signal.market_name_vi}</div>
          <div className="mt-0.5 flex items-baseline justify-between gap-2">
            <span className="text-sm font-bold text-white">{signal.selection_name_vi}</span>
            <div className="flex items-center gap-3 font-mono-num text-xs">
              <span className="text-emerald-300 font-bold">Win {formatPct(signal.win_prob, 1)}</span>
              <span className="text-cyan-300 font-semibold">EV {formatSignedPct(signal.ev_pct, 1)}</span>
            </div>
          </div>
        </div>

        <div className="mt-3">
          <ProbabilityBar signal={signal} />
        </div>

        <div className="mt-3 rounded-lg border border-slate-800/70 bg-slate-950/60 p-2.5 text-xs leading-relaxed text-slate-300">
          <div className="mb-1 flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-cyan-300">
              <Sparkles className="h-3.5 w-3.5" />
              Nhận định AI &amp; Quant
            </span>
            <span
              className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium ${reliabilityBadgeClass(signal.data_reliability_label)}`}
            >
              <ShieldCheck className="h-3 w-3" />
              {reliabilityLabelVi(signal.data_reliability_label)} ({Math.round(signal.data_reliability * 100)}%)
            </span>
          </div>
          <p className="text-[11.5px] text-slate-300/95">{signal.reasoning_vi}</p>
          {signal.warnings.length > 0 && (
            <div className="mt-2 space-y-1">
              {signal.warnings.map((w, idx) => (
                <div
                  key={idx}
                  className="flex items-start gap-1.5 rounded bg-amber-500/10 px-2 py-1 text-[11px] text-amber-200"
                >
                  <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0 text-amber-400" />
                  <span>{w}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      <div className="mt-3.5 flex items-center justify-between gap-3 border-t border-slate-800/80 pt-3">
        <div>
          <div className="text-[10px] uppercase tracking-wide text-slate-400">Gợi ý vốn Kelly</div>
          <div className="font-mono-num text-sm font-bold text-amber-300">{formatK(signal.kelly_stake_k)}</div>
        </div>
        <button
          type="button"
          onClick={() => onSelectBet(signalToBetTarget(signal))}
          className={`flex items-center gap-1.5 rounded-lg px-4 py-2 text-xs font-bold transition ${
            isLive
              ? 'bg-rose-600 text-white shadow-md shadow-rose-600/25 hover:bg-rose-500'
              : 'bg-emerald-500 text-slate-950 shadow-md shadow-emerald-500/20 hover:bg-emerald-400'
          }`}
        >
          <span>{isLive ? 'Vào Đơn (LIVE)' : 'Vào Đơn (Dry-Run)'}</span>
        </button>
      </div>
    </article>
  );
}
