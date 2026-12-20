import { useMemo, useState } from 'react';
import type { BetLedgerItem, MarketDetail, MarketSelectionDetail, MatchDetailResponse } from '../../types/api';
import { formatOdds, formatPct, formatSignedPct, tierTextClass } from '../../utils/format';
import type { BetSelection } from '../betslip/BetDrawerContent';
import { Segmented } from '../ui/Segmented';
import { cleanSelectionKey, isCompletedMatch, outcomeMeta } from './matchStatus';

interface MatchMarketPanelProps {
  detail: MatchDetailResponse;
  selectedSelectionId: string | null;
  onSelectSelection: (selection: BetSelection) => void;
}

type Category = 'all' | 'main' | 'prop';

export function MatchMarketPanel({ detail, selectedSelectionId, onSelectSelection }: MatchMarketPanelProps) {
  const [activeRoundKey, setActiveRoundKey] = useState<string>(detail.rounds[0]?.round_key ?? 'full');
  const [catFilter, setCatFilter] = useState<Category>('all');
  const { match } = detail;
  const outright = match.bo_format?.toUpperCase() === 'OUTRIGHT';
  const completed = isCompletedMatch(match.status);

  const betsBySelection = useMemo(() => {
    const map = new Map<string, BetLedgerItem[]>();
    for (const bet of detail.placed_bets ?? []) {
      const key = cleanSelectionKey(bet.selection_id);
      if (!key) continue;
      const list = map.get(key) ?? [];
      list.push(bet);
      map.set(key, list);
    }
    return map;
  }, [detail.placed_bets]);

  const activeRound = detail.rounds.find((r) => r.round_key === activeRoundKey) ?? detail.rounds[0];
  const markets = (activeRound?.markets ?? []).filter((m) => catFilter === 'all' || m.market_category === catFilter);

  const openSelection = (market: MarketDetail, sel: MarketSelectionDetail) => {
    const matchingBets = betsBySelection.get(cleanSelectionKey(sel.selection_id)) ?? [];
    onSelectSelection({
      target: {
        match_id: match.match_id,
        match_label: outright ? match.team_a.name : `${match.team_a.name} vs ${match.team_b.name}`,
        tournament: match.tournament,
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
      },
      readOnly: completed,
      matchStatus: match.status,
      outcome: sel.outcome ?? null,
      analysis: {
        implied_prob_devig: sel.implied_prob_devig,
        stat_prob: sel.stat_prob,
        jev_prob: sel.jev_prob,
        llm_prob: sel.llm_prob,
        win_prob: sel.win_prob,
        edge_pct: sel.edge_pct,
        reasoning_vi: sel.reasoning_vi,
        data_reliability: match.data_reliability,
        start_time: match.start_time,
        placed_bets: matchingBets,
      },
    });
  };

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-x-5 gap-y-2 border-b border-line pb-2">
        <Segmented
          ariaLabel="Chọn vòng"
          value={activeRound?.round_key ?? ''}
          onChange={setActiveRoundKey}
          options={detail.rounds.map((r) => ({ value: r.round_key, label: `${r.round_label} (${r.markets.length})` }))}
        />
        <Segmented
          ariaLabel="Lọc loại kèo"
          value={catFilter}
          onChange={setCatFilter}
          options={[
            { value: 'all', label: 'Tất cả' },
            { value: 'main', label: 'Kèo chính' },
            { value: 'prop', label: 'Kèo phụ' },
          ]}
        />
      </div>

      {markets.length === 0 ? (
        <p className="m-0 bg-panel p-5 text-[13.5px] text-muted">Không có kèo phù hợp trong {activeRound?.round_label ?? 'vòng này'}.</p>
      ) : (
        <div className="grid grid-cols-1 gap-3">
          {markets.map((market) => (
            <section key={market.market_id} aria-label={market.market_name_vi} className="bg-panel p-4 max-md:p-3">
              <div className="mb-2.5 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
                <h3 className="m-0 font-display text-lg font-bold">
                  {market.market_name_vi}
                  <span className="ml-2 text-[13px] font-normal text-muted">{market.market_category === 'main' ? 'Kèo chính' : 'Kèo phụ'}</span>
                  {!completed && market.is_suspended && (
                    <span className="ml-2 text-[13px] font-semibold text-live-text">Tạm khóa</span>
                  )}
                </h3>
                <span className="num text-[12.5px] text-muted">Vig {market.overround_pct.toFixed(2)}%</span>
              </div>
              <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                {market.selections.map((sel) => {
                  const edge = sel.tier !== 'SKIP' && (sel.ev_pct ?? 0) > 0;
                  const outInfo = completed ? outcomeMeta(sel.outcome) : null;
                  const placedCount = betsBySelection.get(cleanSelectionKey(sel.selection_id))?.length ?? 0;
                  const hasAdverseSteam = sel.warnings.some((w) => w.toLowerCase().includes('sharp steam'));
                  const accentClass =
                    outInfo && sel.outcome === 'won'
                      ? 'shadow-[inset_3px_0_0_var(--color-pos)]'
                      : outInfo && sel.outcome === 'lost'
                        ? 'shadow-[inset_3px_0_0_var(--color-neg)]'
                        : !completed && hasAdverseSteam
                          ? 'shadow-[inset_3px_0_0_var(--color-live)]'
                          : edge
                            ? 'shadow-[inset_3px_0_0_var(--color-cobalt-text)]'
                            : '';
                  return (
                    <button
                      key={sel.selection_id}
                      type="button"
                      disabled={!completed && market.is_suspended}
                      aria-current={sel.selection_id === selectedSelectionId ? 'true' : undefined}
                      onClick={() => openSelection(market, sel)}
                      className={`grid min-h-14 grid-cols-[1fr_auto] items-center gap-x-3 bg-raise px-3 py-2 text-left transition hover:bg-line-2 disabled:opacity-50 aria-[current=true]:shadow-[inset_0_0_0_2px_var(--color-cobalt-text)] ${accentClass}`}
                    >
                      <span className="min-w-0">
                        <span className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                          <span className="min-w-0 font-semibold [overflow-wrap:anywhere]">{sel.name_vi}</span>
                          {sel.tier !== 'SKIP' && (
                            <b className={`font-display text-[15px] ${tierTextClass(sel.tier)}`}>
                              <span className="sr-only">Tier </span>
                              {sel.tier}
                            </b>
                          )}
                          {hasAdverseSteam && (
                            <span className="text-[12px] font-semibold text-live-text">Steam ngược</span>
                          )}
                          {outInfo && (
                            <span className={`text-[12.5px] font-semibold ${outInfo.cls}`}>{outInfo.label}</span>
                          )}
                          {placedCount > 0 && (
                            <span className="text-[12px] font-semibold text-cobalt-text">
                              Đã đặt{placedCount > 1 ? ` (${placedCount})` : ''}
                            </span>
                          )}
                        </span>
                        <span className="num block text-[12.5px] text-muted">
                          Book {formatPct(sel.implied_prob_devig, 1)}
                          {sel.win_prob != null && <> · Model {formatPct(sel.win_prob, 1)}</>}
                          {sel.ev_pct != null && <> · EV {formatSignedPct(sel.ev_pct, 1)}</>}
                        </span>
                      </span>
                      <span className="num font-display text-[22px] font-bold">{formatOdds(sel.decimal_odds)}</span>
                    </button>
                  );
                })}
              </div>
            </section>
          ))}
        </div>
      )}
    </div>
  );
}
