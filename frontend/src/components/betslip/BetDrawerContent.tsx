import type { BetLedgerItem, BetMode, BetPlaceResponse, BetTarget, SelectionOutcome, SignalItem } from '../../types/api';
import {
  formatClv,
  formatK,
  formatOdds,
  formatPct,
  formatSignedK,
  formatSignedPct,
  formatTimeVi,
  formatUntil,
  reliabilityLabelVi,
  reliabilityTextClass,
  signedTextClass,
} from '../../utils/format';
import { matchStatusMeta, outcomeMeta } from '../explorer/matchStatus';
import { ProbabilityLadder } from '../signals/ProbabilityLadder';
import { isOutright, roundSuffix } from '../signals/signalTarget';
import { Stat } from '../ui/Stat';
import { BetSlip } from './BetSlip';

export interface SelectionAnalysis {
  implied_prob_devig: number;
  stat_prob: number | null;
  jev_prob: number | null;
  llm_prob: number | null;
  win_prob: number | null;
  edge_pct: number | null;
  reasoning_vi: string | null;
  data_reliability?: number;
  start_time?: string | null;
  placed_bets?: BetLedgerItem[];
}

export interface BetSelection {
  target: BetTarget;
  signal?: SignalItem;
  readOnly?: boolean;
  matchStatus?: string;
  outcome?: SelectionOutcome | null;
  analysis?: SelectionAnalysis;
}

interface BetDrawerContentProps {
  selection: BetSelection;
  betMode: BetMode;
  maxOddsDriftPct: number;
  onPlaced: (result: BetPlaceResponse) => void;
  onBusyChange: (busy: boolean) => void;
  onDone: () => void;
}

function Warnings({ items }: { items: string[] }) {
  if (items.length === 0) return null;
  return (
    <ul className="m-0 mt-2.5 grid list-none gap-1 p-0 text-[13.5px]">
      {items.map((w) => {
        const isSteam = w.toLowerCase().includes('sharp steam');
        return (
          <li key={w} className={`relative pl-4 ${isSteam ? 'font-medium text-live-text' : ''}`}>
            <i aria-hidden="true" className={`absolute left-0 top-[0.5em] h-[7px] w-[7px] rotate-45 ${isSteam ? 'bg-live' : 'bg-fg'}`} />
            {w}
          </li>
        );
      })}
    </ul>
  );
}

const BET_STATUS_LABEL: Record<BetLedgerItem['status'], string> = {
  won: 'Thắng',
  lost: 'Thua',
  void: 'Hoàn',
  cancelled: 'Đã hủy',
  pending: 'Chờ kết quả',
  placed_dry_run: 'Chờ kết quả',
};

export function BetDrawerContent({ selection, betMode, maxOddsDriftPct, onPlaced, onBusyChange, onDone }: BetDrawerContentProps) {
  const { target, signal, readOnly, matchStatus, outcome, analysis } = selection;
  const meta = signal
    ? `${signal.tournament} · ${isOutright(signal) ? 'Chung cuộc' : signal.bo_format}${roundSuffix(signal.round_label)}`
    : `${target.tournament}${roundSuffix(target.round_label)}`;

  const ladderSource = signal
    ? signal
    : analysis && analysis.win_prob != null
      ? {
          implied_prob_devig: analysis.implied_prob_devig,
          stat_prob: analysis.stat_prob,
          jev_prob: analysis.jev_prob,
          llm_prob: analysis.llm_prob,
          win_prob: analysis.win_prob,
        }
      : null;

  const edgePct = signal ? signal.edge_pct : analysis?.edge_pct ?? null;
  const reasoning = signal?.reasoning_vi || analysis?.reasoning_vi || null;
  const outInfo = outcomeMeta(outcome);
  const statusInfo = readOnly ? matchStatusMeta(matchStatus) : null;
  const selBets = analysis?.placed_bets ?? [];

  return (
    <div className="grid grid-cols-1 gap-5 px-5 pb-8 pt-5 max-md:px-4">
      <header className="pr-12">
        <p className="m-0 text-[13px] text-muted">
          {meta}
          {statusInfo && (
            <>
              {' · '}
              <span className={`font-semibold ${statusInfo.cls}`}>{statusInfo.label}</span>
            </>
          )}
        </p>
        <h2 tabIndex={-1} data-drawer-focus className="m-0 mt-0.5 font-display text-[32px] font-extrabold italic leading-none outline-none">
          {target.match_label}
        </h2>
        {signal ? (
          <p className="num m-0 mt-1 text-[13px] text-muted">
            {formatTimeVi(signal.start_time)} · {formatUntil(signal.start_time)}
          </p>
        ) : analysis?.start_time ? (
          <p className="num m-0 mt-1 text-[13px] text-muted">{formatTimeVi(analysis.start_time)}</p>
        ) : null}
      </header>

      <div className="flex items-end justify-between gap-3 border-b border-line-2 pb-3">
        <div className="min-w-0">
          <span className="text-[13px] text-muted">
            {target.market_name_vi}
            {target.tier !== 'SKIP' ? ` · Tier ${target.tier}` : ''}
          </span>
          <b className="block font-display text-[22px] font-bold leading-tight">{target.selection_name_vi}</b>
          {readOnly && (
            <span className={`mt-1 inline-block text-[13px] font-semibold ${outInfo ? outInfo.cls : 'text-dim'}`}>
              {outInfo ? `Kết quả thực tế: ${outInfo.label}` : 'Chưa có kết quả quyết toán từ Raybet'}
            </span>
          )}
        </div>
        <span className="num font-display text-[44px] font-extrabold leading-[0.9] text-cobalt-text">{formatOdds(target.decimal_odds)}</span>
      </div>

      <dl className="m-0 grid grid-cols-4 gap-3 max-sm:grid-cols-2 [&>div+div]:border-l [&>div+div]:border-line [&>div+div]:pl-3 max-sm:[&>div+div]:border-l-0 max-sm:[&>div+div]:pl-0">
        <Stat label="Win" value={formatPct(target.win_prob, 1)} />
        <Stat label="EV" value={formatSignedPct(target.ev_pct, 1)} />
        <Stat label="Edge" value={edgePct != null ? formatSignedPct(edgePct, 1) : 'N/A'} />
        <Stat label="Kelly" value={formatK(target.kelly_stake_k)} />
      </dl>

      {ladderSource ? (
        <section aria-labelledby="drawer-prob-h">
          <h3 id="drawer-prob-h" className="m-0 mb-2.5 font-display text-lg font-bold">
            Các nguồn xác suất
          </h3>
          <ProbabilityLadder signal={ladderSource} />
        </section>
      ) : readOnly ? (
        <p className="m-0 bg-panel px-3.5 py-2.5 text-[13px] text-muted">
          Không có bản lưu dự đoán pre-match cho lựa chọn này (chỉ có odds đóng cửa từ Raybet).
        </p>
      ) : null}

      {signal ? (
        <section aria-labelledby="drawer-reason-h">
          <h3 id="drawer-reason-h" className="m-0 mb-1.5 font-display text-lg font-bold">
            Nhận định
          </h3>
          <p className="m-0 text-[#dcdce4]">{signal.reasoning_vi}</p>
          <p className={`m-0 mt-2 text-[13px] ${reliabilityTextClass(signal.data_reliability_label)}`}>
            {reliabilityLabelVi(signal.data_reliability_label)} ({Math.round(signal.data_reliability * 100)}%)
          </p>
          <Warnings items={signal.warnings} />
          <a
            href={`#/matches/${encodeURIComponent(signal.match_id)}`}
            className="mt-3 inline-flex min-h-11 items-center text-[14px] font-semibold text-fg underline decoration-cobalt-text decoration-2 underline-offset-4"
          >
            Xem toàn bộ kèo của trận
          </a>
        </section>
      ) : (
        <>
          {reasoning && (
            <section aria-labelledby="drawer-reason-h">
              <h3 id="drawer-reason-h" className="m-0 mb-1.5 font-display text-lg font-bold">
                Nhận định pre-match
              </h3>
              <p className="m-0 text-[#dcdce4]">{reasoning}</p>
            </section>
          )}
          <Warnings items={target.warnings} />
        </>
      )}

      {readOnly && selBets.length > 0 && (
        <section aria-labelledby="drawer-placed-h" className="border-t border-line pt-4">
          <h3 id="drawer-placed-h" className="m-0 mb-2 font-display text-lg font-bold">
            Lệnh đã đặt trên kèo này ({selBets.length})
          </h3>
          <ul className="m-0 grid list-none gap-1.5 p-0">
            {selBets.map((bet) => (
              <li
                key={bet.bet_id}
                className={`bg-panel px-3 py-2.5 text-[13px] ${
                  bet.mode === 'live' ? 'shadow-[inset_3px_0_0_var(--color-live)]' : ''
                }`}
              >
                <div className="flex items-baseline justify-between gap-2">
                  <span className="text-muted">
                    <span className={bet.mode === 'live' ? 'font-semibold text-live-text' : ''}>
                      {bet.mode === 'live' ? 'LIVE' : 'Dry-Run'}
                    </span>
                    {' · '}
                    {bet.source === 'auto_bet' ? 'Auto-Bet' : '1-click'} · {BET_STATUS_LABEL[bet.status] ?? bet.status}
                  </span>
                  <b className={`num font-display text-base ${signedTextClass(bet.profit_k)}`}>
                    {formatSignedK(bet.profit_k, 1)}
                  </b>
                </div>
                <p className="num m-0 mt-1 text-muted">
                  Stake {formatK(bet.stake_k, 0)} · Odds {formatOdds(bet.executed_odds)}
                  {bet.closing_odds != null && ` · Đóng ${formatOdds(bet.closing_odds)}`}
                  {bet.clv_pct != null && (
                    <>
                      {' · CLV '}
                      <span className={signedTextClass(bet.clv_pct)}>{formatClv(bet.clv_pct)}</span>
                    </>
                  )}
                </p>
              </li>
            ))}
          </ul>
        </section>
      )}

      {readOnly ? (
        <p className="m-0 border-t border-line pt-3 text-[13px] text-dim">
          Chế độ xem lại chỉ đọc. Trận đã rời giai đoạn pre-match nên form đặt cược đã được tắt.
        </p>
      ) : (
        <BetSlip
          target={target}
          betMode={betMode}
          maxOddsDriftPct={maxOddsDriftPct}
          onPlaced={onPlaced}
          onBusyChange={onBusyChange}
          onDone={onDone}
        />
      )}
    </div>
  );
}
