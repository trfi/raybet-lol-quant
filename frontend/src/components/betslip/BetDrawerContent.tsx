import type { BetMode, BetPlaceResponse, BetTarget, SignalItem } from '../../types/api';
import {
  formatTimeVi,
  formatK,
  formatOdds,
  formatPct,
  formatSignedPct,
  formatUntil,
  reliabilityLabelVi,
  reliabilityTextClass,
} from '../../utils/format';
import { ProbabilityLadder } from '../signals/ProbabilityLadder';
import { isOutright, roundSuffix } from '../signals/signalTarget';
import { Stat } from '../ui/Stat';
import { BetSlip } from './BetSlip';

export interface BetSelection {
  target: BetTarget;
  signal?: SignalItem;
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
      {items.map((w) => (
        <li key={w} className="relative pl-4">
          <i aria-hidden="true" className="absolute left-0 top-[0.5em] h-[7px] w-[7px] rotate-45 bg-fg" />
          {w}
        </li>
      ))}
    </ul>
  );
}

export function BetDrawerContent({ selection, betMode, maxOddsDriftPct, onPlaced, onBusyChange, onDone }: BetDrawerContentProps) {
  const { target, signal } = selection;
  const meta = signal
    ? `${signal.tournament} · ${isOutright(signal) ? 'Chung cuộc' : signal.bo_format}${roundSuffix(signal.round_label)}`
    : `${target.tournament}${roundSuffix(target.round_label)}`;

  return (
    <div className="grid grid-cols-1 gap-5 px-5 pb-8 pt-5 max-md:px-4">
      <header className="pr-12">
        <p className="m-0 text-[13px] text-muted">{meta}</p>
        <h2 tabIndex={-1} data-drawer-focus className="m-0 mt-0.5 font-display text-[32px] font-extrabold italic leading-none outline-none">
          {target.match_label}
        </h2>
        {signal && (
          <p className="num m-0 mt-1 text-[13px] text-muted">
            {formatTimeVi(signal.start_time)} · {formatUntil(signal.start_time)}
          </p>
        )}
      </header>

      <div className="flex items-end justify-between gap-3 border-b border-line-2 pb-3">
        <div className="min-w-0">
          <span className="text-[13px] text-muted">
            {target.market_name_vi} · Tier {target.tier}
          </span>
          <b className="block font-display text-[22px] font-bold leading-tight">{target.selection_name_vi}</b>
        </div>
        <span className="num font-display text-[44px] font-extrabold leading-[0.9] text-cobalt-text">{formatOdds(target.decimal_odds)}</span>
      </div>

      <dl className="m-0 grid grid-cols-4 gap-3 max-sm:grid-cols-2 [&>div+div]:border-l [&>div+div]:border-line [&>div+div]:pl-3 max-sm:[&>div+div]:border-l-0 max-sm:[&>div+div]:pl-0">
        <Stat label="Win" value={formatPct(target.win_prob, 1)} />
        <Stat label="EV" value={formatSignedPct(target.ev_pct, 1)} />
        <Stat label="Edge" value={signal ? formatSignedPct(signal.edge_pct, 1) : 'N/A'} />
        <Stat label="Kelly" value={formatK(target.kelly_stake_k)} />
      </dl>

      {signal && (
        <section aria-labelledby="drawer-prob-h">
          <h3 id="drawer-prob-h" className="m-0 mb-2.5 font-display text-lg font-bold">
            Các nguồn xác suất
          </h3>
          <ProbabilityLadder signal={signal} />
        </section>
      )}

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
        <Warnings items={target.warnings} />
      )}

      <BetSlip
        target={target}
        betMode={betMode}
        maxOddsDriftPct={maxOddsDriftPct}
        onPlaced={onPlaced}
        onBusyChange={onBusyChange}
        onDone={onDone}
      />
    </div>
  );
}
