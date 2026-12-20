import type { BetLedgerItem } from '../../types/api';
import { routeHref } from '../../routing';
import { formatClv, formatK, formatOdds, formatPct, formatSignedK, formatSignedPct, formatTimeVi, signedTextClass } from '../../utils/format';
import { Button } from '../ui/Button';

interface BetHistoryTableProps {
  items: BetLedgerItem[];
  busyBetId: string | null;
  selectMode?: boolean;
  selectedIds?: Set<string>;
  onToggleSelect?: (betId: string) => void;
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

export const isPendingBet = (bet: BetLedgerItem) => bet.status === 'pending' || bet.status === 'placed_dry_run';
export const canDeleteBet = (bet: BetLedgerItem) => !(bet.mode === 'live' && isPendingBet(bet));

export function BetHistoryTable({
  items,
  busyBetId,
  selectMode = false,
  selectedIds,
  onToggleSelect,
  onCancelBet,
  onSettleBet,
}: BetHistoryTableProps) {
  return (
    <ul className="m-0 grid list-none gap-1 p-0">
      {items.map((bet) => {
        const editable = !selectMode && isPendingBet(bet) && bet.mode === 'dry_run';
        const deletable = canDeleteBet(bet);
        const selected = selectMode && Boolean(selectedIds?.has(bet.bet_id));
        const busy = busyBetId === bet.bet_id;
        const st = STATUS[bet.status] ?? { label: bet.status, cls: 'text-muted' };
        const hasClv = bet.clv_pct != null;
        return (
          <li
            key={bet.bet_id}
            className={`grid grid-cols-1 gap-x-5 gap-y-2 px-4 py-3 md:items-center ${
              selectMode ? 'md:grid-cols-[auto_minmax(0,1fr)_auto_auto]' : 'md:grid-cols-[minmax(0,1fr)_auto_auto]'
            } ${selected ? 'bg-raise ring-1 ring-inset ring-cobalt-text/60' : 'bg-panel'} ${
              bet.mode === 'live' ? 'shadow-[inset_3px_0_0_var(--color-live)]' : ''
            }`}
          >
            {selectMode && (
              <label
                className={`-ml-2 inline-flex min-h-11 min-w-11 items-center justify-center ${
                  deletable ? 'cursor-pointer' : 'cursor-not-allowed opacity-40'
                }`}
                title={deletable ? undefined : 'Không thể xóa lệnh LIVE đang chờ kết quả'}
              >
                <input
                  type="checkbox"
                  checked={selected}
                  disabled={!deletable}
                  onChange={() => onToggleSelect?.(bet.bet_id)}
                  aria-label={
                    deletable
                      ? `Chọn lệnh ${bet.match_label}, ${bet.selection_name_vi}`
                      : `Không thể chọn lệnh LIVE đang chờ ${bet.match_label}`
                  }
                  className="h-4 w-4 accent-cobalt"
                />
              </label>
            )}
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
