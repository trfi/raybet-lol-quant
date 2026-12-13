import type { BetLedgerItem } from '../../types/api';
import { routeHref } from '../../routing';
import { formatClv, formatK, formatOdds, formatPct, formatSignedK, formatSignedPct, formatTimeVi, signedTextClass } from '../../utils/format';
import { Button } from '../ui/Button';

interface BetHistoryTableProps {
  items: BetLedgerItem[];
  busyBetId: string | null;
  onCancelBet: (bet: BetLedgerItem) => void;
  onSettleBet: (bet: BetLedgerItem, status: 'won' | 'lost') => void;
}

const STATUS: Record<BetLedgerItem['status'], { label: string; cls: string }> = {
  won: { label: 'Thắng', cls: 'text-pos' },
  lost: { label: 'Thua', cls: 'text-neg' },
  cancelled: { label: 'Đã hủy', cls: 'text-muted' },
  void: { label: 'Hoàn tiền', cls: 'text-muted' },
  pending: { label: 'Chờ kết quả', cls: 'text-cobalt-text' },
  placed_dry_run: { label: 'Chờ kết quả', cls: 'text-cobalt-text' },
};

const isPendingBet = (bet: BetLedgerItem) => bet.status === 'pending' || bet.status === 'placed_dry_run';

export function BetHistoryTable({ items, busyBetId, onCancelBet, onSettleBet }: BetHistoryTableProps) {
  return (
    <ul className="m-0 grid list-none gap-1 p-0">
      {items.map((bet) => {
        const editable = isPendingBet(bet) && bet.mode === 'dry_run';
        const busy = busyBetId === bet.bet_id;
        const st = STATUS[bet.status] ?? { label: bet.status, cls: 'text-muted' };
        const hasClv = bet.clv_pct != null;
        return (
          <li
            key={bet.bet_id}
            className={`grid grid-cols-1 gap-x-5 gap-y-2 bg-panel px-4 py-3 md:grid-cols-[minmax(0,1fr)_auto_auto] md:items-center ${
              bet.mode === 'live' ? 'shadow-[inset_3px_0_0_var(--color-live)]' : ''
            }`}
          >
            <div className="min-w-0">
              <p className="num m-0 text-[12.5px] text-muted">
                <span className={bet.mode === 'live' ? 'font-semibold text-live-text' : ''}>{bet.mode === 'live' ? 'LIVE' : 'Dry-Run'}</span>
                {' · '}
                {bet.source === 'auto_bet' ? 'Auto-Bet' : '1-click'} · {formatTimeVi(bet.placed_at)} · Tier {bet.tier}
              </p>
              <b className="block truncate font-display text-[17px] font-bold">
                {bet.match_id ? (
                  <a
                    href={routeHref({ page: 'matches', matchId: bet.match_id })}
                    className="text-fg no-underline hover:underline hover:decoration-cobalt-text hover:decoration-2 hover:underline-offset-4"
                  >
                    {bet.match_label}
                  </a>
                ) : (
                  bet.match_label
                )}
                {bet.round_label && <span className="ml-1.5 font-normal text-muted">{bet.round_label}</span>}
              </b>
              <span className="text-[13.5px] text-muted">
                {bet.market_name_vi}: <span className="text-fg">{bet.selection_name_vi}</span>
              </span>
            </div>

            <dl className="num m-0 grid grid-cols-4 gap-x-4 text-[13.5px] md:text-right">
              <div>
                <dt className="text-[12px] text-muted">Odds</dt>
                <dd className="m-0 font-display text-[17px] font-bold">{formatOdds(bet.executed_odds)}</dd>
              </div>
              <div>
                <dt className="text-[12px] text-muted">Stake</dt>
                <dd className="m-0 font-display text-[17px] font-bold">{formatK(bet.stake_k)}</dd>
              </div>
              <div>
                <dt className="text-[12px] text-muted">Win / EV</dt>
                <dd className="m-0">
                  {formatPct(bet.win_prob_at_bet, 0)} / {formatSignedPct(bet.ev_pct_at_bet, 0)}
                </dd>
              </div>
              <div>
                <dt className="text-[12px] text-muted">CLV</dt>
                <dd className={`m-0 ${hasClv ? signedTextClass(bet.clv_pct) : 'text-dim'}`}>
                  {hasClv ? formatClv(bet.clv_pct) : 'N/A'}
                  {bet.closing_odds ? <span className="sr-only"> , odds đóng cửa {formatOdds(bet.closing_odds)}</span> : null}
                </dd>
              </div>
            </dl>

            <div className="flex flex-wrap items-center gap-x-4 gap-y-2 md:justify-end">
              <div className="min-w-[96px] md:text-right">
                <span className={`num block font-display text-[22px] font-extrabold leading-none ${signedTextClass(bet.profit_k)}`}>
                  {formatSignedK(bet.profit_k, 1)}
                </span>
                <span className={`text-[13px] font-semibold ${st.cls}`}>{st.label}</span>
              </div>
              {editable && (
                <div className="flex gap-1">
                  <Button size="sm" disabled={busy} onClick={() => onSettleBet(bet, 'won')} aria-label={`Chốt thắng đơn ${bet.bet_id}`}>
                    Thắng
                  </Button>
                  <Button size="sm" disabled={busy} onClick={() => onSettleBet(bet, 'lost')} aria-label={`Chốt thua đơn ${bet.bet_id}`}>
                    Thua
                  </Button>
                  <Button size="sm" variant="outline" disabled={busy} onClick={() => onCancelBet(bet)}>
                    Hủy lệnh
                  </Button>
                </div>
              )}
            </div>
          </li>
        );
      })}
    </ul>
  );
}
