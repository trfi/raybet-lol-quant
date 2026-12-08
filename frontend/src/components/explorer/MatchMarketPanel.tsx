import { useState } from 'react';
import { Lock } from 'lucide-react';
import type { BetTarget, MarketDetail, MarketSelectionDetail, MatchDetailResponse } from '../../types/api';
import { formatOdds, formatPct, formatSignedPct, tierBadgeClass } from '../../utils/format';

interface MatchMarketPanelProps {
  detail: MatchDetailResponse;
  onSelectBet: (target: BetTarget) => void;
}

export function MatchMarketPanel({ detail, onSelectBet }: MatchMarketPanelProps) {
  const [activeRoundKey, setActiveRoundKey] = useState<string>(detail.rounds[0]?.round_key ?? 'full');
  const [catFilter, setCatFilter] = useState<'all' | 'main' | 'prop'>('all');

  const activeRound = detail.rounds.find((r) => r.round_key === activeRoundKey) ?? detail.rounds[0];

  const filteredMarkets = (activeRound?.markets ?? []).filter((mkt) =>
    catFilter === 'all' ? true : mkt.market_category === catFilter,
  );

  const openSlip = (market: MarketDetail, sel: MarketSelectionDetail) => {
    if (market.is_suspended) return;
    onSelectBet({
      match_id: detail.match.match_id,
      match_label: `${detail.match.team_a.name} vs ${detail.match.team_b.name}`,
      tournament: detail.match.tournament,
      round_label: activeRound?.round_label ?? 'Toàn trận',
      market_id: market.market_id,
      market_name_vi: market.market_name_vi,
      selection_id: sel.selection_id,
      selection_name_vi: sel.name_vi,
      decimal_odds: sel.decimal_odds,
      win_prob: sel.win_prob,
      ev_pct: sel.ev_pct,
      kelly_stake_k: sel.kelly_stake_k || 34,
      min_stake_k: 10,
      max_stake_k: 3333,
      signal_id: sel.signal_id,
      tier: sel.tier,
      warnings: sel.warnings,
    });
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          {detail.rounds.map((r) => {
            const active = r.round_key === activeRound?.round_key;
            return (
              <button
                key={r.round_key}
                type="button"
                onClick={() => setActiveRoundKey(r.round_key)}
                className={`rounded-lg px-3 py-1.5 text-xs font-bold transition ${
                  active
                    ? 'bg-cyan-500 text-slate-950 shadow-sm shadow-cyan-500/30'
                    : 'bg-slate-900 text-slate-300 hover:bg-slate-800 hover:text-white'
                }`}
              >
                {r.round_label}
                <span className={`ml-1.5 text-[10px] ${active ? 'text-slate-900' : 'text-slate-500'}`}>
                  ({r.markets.length})
                </span>
              </button>
            );
          })}
        </div>

        <div className="flex rounded-lg border border-slate-800 bg-slate-950 p-0.5 text-[11px]">
          {(
            [
              { id: 'all', label: 'Tất cả kèo' },
              { id: 'main', label: 'Kèo Chính' },
              { id: 'prop', label: 'Kèo Phụ / Prop' },
            ] as const
          ).map((f) => (
            <button
              key={f.id}
              type="button"
              onClick={() => setCatFilter(f.id)}
              className={`rounded px-2.5 py-1 font-medium ${
                catFilter === f.id ? 'bg-slate-800 text-cyan-300' : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              {f.label}
            </button>
          ))}
        </div>
      </div>

      {filteredMarkets.length === 0 ? (
        <div className="rounded-xl border border-slate-800 bg-[#0b121c] p-8 text-center text-xs text-slate-400">
          Không có kèo phù hợp trong vòng {activeRound?.round_label ?? ''}.
        </div>
      ) : (
        <div className="space-y-3">
          {filteredMarkets.map((market) => (
            <div key={market.market_id} className="rounded-xl border border-slate-800/90 bg-[#0b121c] p-3">
              <div className="mb-2.5 flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <h4 className="text-xs font-bold text-slate-100">{market.market_name_vi}</h4>
                  <span className="rounded bg-slate-800/80 px-1.5 py-0.5 text-[10px] text-slate-400">
                    {market.market_category === 'main' ? 'Chính' : 'Prop'}
                  </span>
                  {market.is_suspended && (
                    <span className="inline-flex items-center gap-1 rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-amber-300">
                      <Lock className="h-3 w-3" /> Tạm khóa
                    </span>
                  )}
                </div>
                <span className="font-mono-num text-[11px] text-slate-500">
                  Biên (Vig): {market.overround_pct.toFixed(2)}%
                </span>
              </div>

              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                {market.selections.map((sel) => {
                  const isEdge = sel.tier !== 'SKIP' && (sel.ev_pct ?? 0) > 0;
                  return (
                    <button
                      key={sel.selection_id}
                      type="button"
                      disabled={market.is_suspended}
                      onClick={() => openSlip(market, sel)}
                      className={`flex items-center justify-between gap-3 rounded-lg border px-3 py-2.5 text-left transition disabled:cursor-not-allowed disabled:opacity-50 ${
                        isEdge
                          ? 'border-emerald-500/45 bg-emerald-950/20 hover:border-emerald-400 hover:bg-emerald-950/35'
                          : 'border-slate-800 bg-[#101927] hover:border-cyan-500/40 hover:bg-[#142032]'
                      }`}
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5">
                          <span className="truncate text-xs font-bold text-white">{sel.name_vi}</span>
                          {sel.tier !== 'SKIP' && (
                            <span
                              className={`rounded border px-1 py-0.2 text-[10px] font-bold ${tierBadgeClass(sel.tier)}`}
                            >
                              {sel.tier}
                            </span>
                          )}
                        </div>
                        <div className="mt-1 flex flex-wrap items-center gap-2 font-mono-num text-[10.5px] text-slate-400">
                          <span>De-vig {formatPct(sel.implied_prob_devig, 1)}</span>
                          {sel.win_prob != null && (
                            <span className={isEdge ? 'font-bold text-emerald-300' : 'text-slate-300'}>
                              Model {formatPct(sel.win_prob, 1)}
                            </span>
                          )}
                          {sel.ev_pct != null && (
                            <span className={sel.ev_pct > 0 ? 'font-bold text-cyan-300' : 'text-slate-500'}>
                              EV {formatSignedPct(sel.ev_pct, 1)}
                            </span>
                          )}
                        </div>
                      </div>

                      <div className="shrink-0 font-mono-num text-sm font-black text-cyan-300">
                        @{formatOdds(sel.decimal_odds)}
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
