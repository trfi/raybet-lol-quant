import type { SignalItem } from '../../types/api';
import {
  formatK,
  formatOdds,
  formatPct,
  formatPlacedModesLabel,
  formatShortTime,
  formatSignedPct,
  formatUntil,
  tierTextClass,
} from '../../utils/format';
import { isOutright, roundSuffix, signalMatchLabel } from './signalTarget';

interface RowProps {
  signal: SignalItem;
  selected: boolean;
  onSelect: (signal: SignalItem) => void;
}

function Placed({ signal }: { signal: SignalItem }) {
  if (!signal.already_placed) return null;
  return (
    <span className="text-fg underline decoration-cobalt-text decoration-2 underline-offset-[3px]">
      {formatPlacedModesLabel(signal.placed_modes)}
    </span>
  );
}

function SteamBadge({ signal }: { signal: SignalItem }) {
  if (!signal.warnings.some((w) => w.toLowerCase().includes('sharp steam'))) return null;
  return <span className="text-[12px] font-semibold text-live-text">Steam ngược</span>;
}

export function FeaturedSignal({ signal, selected, onSelect }: RowProps) {
  const out = isOutright(signal);
  const a = Math.round(signal.win_prob * 100);
  return (
    <button
      type="button"
      aria-current={selected ? 'true' : undefined}
      onClick={() => onSelect(signal)}
      className="cut-corner-lg relative mb-3.5 grid w-full grid-cols-[1fr_auto_1fr] items-center bg-panel px-6 pb-5 pt-4 text-left transition hover:bg-raise aria-[current=true]:shadow-[inset_0_3px_0_var(--color-cobalt-text)] max-md:px-4"
    >
      <span className="col-span-3 mb-3 text-[13px] text-muted">
        Kèo tốt nhất · Tier {signal.tier} · {signal.tournament}
      </span>
      <span className="min-w-0 font-display text-[clamp(22px,6vw,84px)] font-extrabold leading-[0.95] [overflow-wrap:break-word]">{signal.team_a}</span>
      <span className="px-4 text-center max-md:px-2">
        <span className="block font-display text-[22px] italic text-muted">{out ? 'vô địch' : 'vs'}</span>
        <span className="num block text-[13px] text-muted">
          {formatShortTime(signal.start_time)} · {formatUntil(signal.start_time)}
        </span>
      </span>
      <span className="min-w-0 text-right font-display text-[clamp(22px,6vw,84px)] font-extrabold leading-[0.95] text-dim [overflow-wrap:break-word]">
        {out ? '' : signal.team_b}
      </span>
      <span className="col-span-3 mt-4 grid grid-cols-[auto_1fr] items-center gap-3 text-[13px] text-muted">
        <span>Win kèo này</span>
        <span aria-hidden="true" className="flex h-2.5 gap-1">
          <i className="block -skew-x-[20deg] bg-cobalt" style={{ width: `${a}%` }} />
          <i className="block flex-1 -skew-x-[20deg] bg-line-2" />
        </span>
      </span>
      <span className="col-span-3 mt-3 flex flex-wrap items-baseline gap-x-6 gap-y-1 text-[14px] text-muted">
        <span>
          {signal.market_name_vi}
          {roundSuffix(signal.round_label)}: <span className="text-fg">{signal.selection_name_vi}</span>
        </span>
        {[
          ['Odds', formatOdds(signal.decimal_odds)],
          ['Win', formatPct(signal.win_prob, 1)],
          ['EV', formatSignedPct(signal.ev_pct, 1)],
          ['Kelly', formatK(signal.kelly_stake_k)],
        ].map(([k, v]) => (
          <span key={k}>
            {k}
            <b className="num ml-1 font-display text-[22px] font-bold text-fg">{v}</b>
          </span>
        ))}
        <SteamBadge signal={signal} />
        <Placed signal={signal} />
      </span>
    </button>
  );
}

export function SignalStrip({ signal, selected, onSelect }: RowProps) {
  return (
    <button
      type="button"
      aria-current={selected ? 'true' : undefined}
      onClick={() => onSelect(signal)}
      className="grid w-full grid-cols-[30px_1fr_auto] items-center gap-x-3.5 gap-y-0.5 bg-panel py-3 pl-3 pr-4 text-left transition hover:bg-raise aria-[current=true]:shadow-[inset_3px_0_0_var(--color-cobalt-text)]"
    >
      <span className={`row-span-2 font-display text-[26px] font-extrabold italic ${tierTextClass(signal.tier)}`}>
        <span className="sr-only">Tier </span>
        {signal.tier}
      </span>
      <span className="truncate font-display text-lg font-bold leading-tight">{signalMatchLabel(signal)}</span>
      <span className="row-span-2 text-right">
        <span className="num block font-display text-[26px] font-bold leading-none">{formatOdds(signal.decimal_odds)}</span>
        <span className="num block text-[12.5px] text-muted">
          Win {formatPct(signal.win_prob, 0)} · EV {formatSignedPct(signal.ev_pct, 0)}
        </span>
      </span>
      <span className="text-[13px] text-muted">
        {signal.selection_name_vi} · {signal.market_name_vi}
        {roundSuffix(signal.round_label)} · {formatUntil(signal.start_time)}
        {signal.warnings.some((w) => w.toLowerCase().includes('sharp steam')) && (
          <>
            {' · '}
            <SteamBadge signal={signal} />
          </>
        )}
        {signal.already_placed && (
          <>
            {' · '}
            <Placed signal={signal} />
          </>
        )}
      </span>
    </button>
  );
}
