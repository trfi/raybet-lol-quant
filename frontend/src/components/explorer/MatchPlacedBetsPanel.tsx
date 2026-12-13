import { useState } from 'react';
import type { BetLedgerItem } from '../../types/api';
import { formatClv, formatK, formatOdds, formatSignedK, formatTimeVi, signedTextClass } from '../../utils/format';

interface MatchPlacedBetsPanelProps {
  bets: BetLedgerItem[];
}

const BET_STATUS: Record<BetLedgerItem['status'], { label: string; cls: string }> = {
  won: { label: 'Thắng', cls: 'text-pos' },
  lost: { label: 'Thua', cls: 'text-neg' },
  void: { label: 'Hoàn tiền', cls: 'text-muted' },
  cancelled: { label: 'Đã hủy', cls: 'text-muted' },
  pending: { label: 'Chờ kết quả', cls: 'text-cobalt-text' },
  placed_dry_run: { label: 'Chờ kết quả', cls: 'text-cobalt-text' },
};

const COLLAPSE_THRESHOLD = 4;

export function MatchPlacedBetsPanel({ bets }: MatchPlacedBetsPanelProps) {
  const [expanded, setExpanded] = useState(false);

  if (bets.length === 0) return null;

  const activeBets = bets.filter((b) => b.status !== 'cancelled');
  const liveBets = activeBets.filter((b) => b.mode === 'live');
  const dryBets = activeBets.filter((b) => b.mode !== 'live');
  const summarize = (list: BetLedgerItem[]) => {
    const settled = list.filter((b) => b.status === 'won' || b.status === 'lost' || b.status === 'void');
    return {
      count: list.length,
      stake: list.reduce((acc, b) => acc + b.stake_k, 0),
      hasSettled: settled.length > 0,
      profit: settled.reduce((acc, b) => acc + b.profit_k, 0),
    };
  };
  const liveStats = summarize(liveBets);
  const dryStats = summarize(dryBets);
  const hasBothModes = liveStats.count > 0 && dryStats.count > 0;
  const visible = expanded || bets.length <= COLLAPSE_THRESHOLD ? bets : bets.slice(0, COLLAPSE_THRESHOLD);

  const renderSummaryChunk = (label: string | null, stats: ReturnType<typeof summarize>, isLive: boolean) => (
    <span>
      {label && (
        <span className={`font-semibold ${isLive ? 'text-live-text' : 'text-fg'}`}>{label}</span>
      )}
      {label ? ': ' : ''}
      Stake <span className="text-fg">{formatK(stats.stake, 0)}</span>
      {stats.hasSettled && (
        <>
          {' · '}
          Lời/lỗ{' '}
          <b className={`font-display text-base ${signedTextClass(stats.profit)}`}>
            {formatSignedK(stats.profit, 1)}
          </b>
        </>
      )}
    </span>
  );

  return (
    <section aria-labelledby="match-bets-h" className="mb-4 bg-panel p-4 max-md:p-3">
      <div className="mb-2.5 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 id="match-bets-h" className="m-0 font-display text-lg font-bold">
          Lệnh đã đặt trong trận <span className="num text-muted">({bets.length})</span>
        </h2>
        {activeBets.length > 0 && (
          <p className="num m-0 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-[13px] text-muted">
            {hasBothModes ? (
              <>
                {renderSummaryChunk(`LIVE (${liveStats.count})`, liveStats, true)}
                <span aria-hidden="true" className="text-dim">|</span>
                {renderSummaryChunk(`Dry-Run (${dryStats.count})`, dryStats, false)}
              </>
            ) : liveStats.count > 0 ? (
              renderSummaryChunk('LIVE', liveStats, true)
            ) : (
              renderSummaryChunk(null, dryStats, false)
            )}
          </p>
        )}
      </div>

      <ul className="m-0 grid list-none gap-1.5 p-0">
        {visible.map((bet) => {
          const st = BET_STATUS[bet.status] ?? { label: bet.status, cls: 'text-muted' };
          return (
            <li
              key={bet.bet_id}
              className={`grid grid-cols-1 gap-x-4 gap-y-1.5 bg-raise px-3 py-2.5 md:grid-cols-[minmax(0,1fr)_auto_auto] md:items-center ${
                bet.mode === 'live' ? 'shadow-[inset_3px_0_0_var(--color-live)]' : ''
              }`}
            >
              <div className="min-w-0">
                <p className="num m-0 text-[12.5px] text-muted">
                  <span className={bet.mode === 'live' ? 'font-semibold text-live-text' : ''}>
                    {bet.mode === 'live' ? 'LIVE' : 'Dry-Run'}
                  </span>
                  {' · '}
                  {bet.source === 'auto_bet' ? 'Auto-Bet' : '1-click'}
                  {bet.round_label ? ` · ${bet.round_label}` : ''} · Tier {bet.tier} · {formatTimeVi(bet.placed_at)}
                </p>
                <p className="m-0 text-[13.5px] text-muted">
                  {bet.market_name_vi}: <span className="font-semibold text-fg">{bet.selection_name_vi}</span>
                </p>
              </div>

              <div className="num flex flex-wrap gap-x-4 gap-y-0.5 text-[13px] text-muted md:text-right">
                <span>
                  Odds <b className="font-display text-base text-fg">{formatOdds(bet.executed_odds)}</b>
                </span>
                <span>
                  Stake <b className="font-display text-base text-fg">{formatK(bet.stake_k, 0)}</b>
                </span>
                <span>
                  CLV{' '}
                  <b className={`font-display text-base ${bet.clv_pct != null ? signedTextClass(bet.clv_pct) : 'text-dim'}`}>
                    {bet.clv_pct != null ? formatClv(bet.clv_pct) : 'N/A'}
                  </b>
                </span>
              </div>

              <div className="flex items-baseline justify-between gap-3 md:block md:min-w-[88px] md:text-right">
                <span className={`num block font-display text-lg font-extrabold leading-none ${signedTextClass(bet.profit_k)}`}>
                  {bet.status === 'pending' || bet.status === 'placed_dry_run' ? formatK(bet.potential_payout_k, 0) : formatSignedK(bet.profit_k, 1)}
                </span>
                <span className={`text-[12.5px] font-semibold ${st.cls}`}>{st.label}</span>
              </div>
            </li>
          );
        })}
      </ul>

      {bets.length > COLLAPSE_THRESHOLD && (
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          className="mt-2 inline-flex min-h-9 items-center text-[13px] font-semibold text-cobalt-text hover:underline max-md:min-h-11"
        >
          {expanded ? 'Thu gọn' : `Xem thêm ${bets.length - COLLAPSE_THRESHOLD} lệnh`}
        </button>
      )}
    </section>
  );
}
