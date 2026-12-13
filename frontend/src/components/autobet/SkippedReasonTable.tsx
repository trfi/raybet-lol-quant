import type { SkippedReasonBreakdown } from '../../types/api';
import { formatK, formatPct, formatSignedK, formatSignedPct, signedTextClass } from '../../utils/format';

interface SkippedReasonTableProps {
  rows: SkippedReasonBreakdown[];
  selectedReason: string;
  onToggleReason: (reasonCode: string) => void;
}

export function SkippedReasonTable({ rows, selectedReason, onToggleReason }: SkippedReasonTableProps) {
  return (
    <section aria-labelledby="ab-skipped-reason-h" className="grid gap-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="ab-skipped-reason-h" className="m-0 font-display text-xl font-bold">
          Phân rã theo lý do bỏ qua
        </h2>
        <span className="text-[13px] text-muted">
          Nhấn vào một lý do để lọc danh sách kèo bên dưới
        </span>
      </div>

      {rows.length === 0 ? (
        <p className="m-0 bg-panel p-5 text-[13.5px] text-muted">
          Chưa có kèo bỏ qua nào trong khoảng lọc này.
        </p>
      ) : (
        <div className="grid gap-1">
          <div
            aria-hidden="true"
            className="hidden grid-cols-[minmax(0,1.5fr)_96px_96px_84px_100px_110px_84px] gap-x-4 px-4 pb-1 text-[12.5px] text-dim md:grid"
          >
            <span>Lý do</span>
            <span className="text-right">Đã chốt</span>
            <span className="text-right">Thắng / Thua</span>
            <span className="text-right">Hit rate</span>
            <span className="text-right">Stake</span>
            <span className="text-right">P&amp;L giả định</span>
            <span className="text-right">ROI</span>
          </div>

          {rows.map((row) => {
            const active = selectedReason === row.reason_code;
            const hasDecided = row.decided > 0;
            return (
              <button
                key={row.reason_code}
                type="button"
                aria-pressed={active}
                onClick={() => onToggleReason(active ? 'all' : row.reason_code)}
                className={`grid w-full min-h-11 grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-4 gap-y-1 px-4 py-2.5 text-left transition md:grid-cols-[minmax(0,1.5fr)_96px_96px_84px_100px_110px_84px] ${
                  active
                    ? 'border-l-2 border-cobalt-text bg-raise text-fg'
                    : 'bg-panel text-fg hover:bg-raise'
                }`}
              >
                <span className="min-w-0">
                  <span className="block truncate font-display text-[16px] font-bold">
                    {row.label}
                  </span>
                  <span className="num text-[12.5px] text-muted md:hidden">
                    n={row.decided} / {row.total} · {row.won}T / {row.lost}B ·{' '}
                    {hasDecided ? formatPct(row.hit_rate, 1) : 'N/A'}
                  </span>
                </span>

                <span className="num hidden text-right text-[13.5px] text-muted md:block">
                  n={row.decided}
                  {row.pending > 0 ? <span className="text-dim"> / {row.total}</span> : null}
                </span>

                <span className="num hidden text-right text-[13.5px] md:block">
                  <span className="text-pos">{row.won}</span>
                  <span className="text-dim"> / </span>
                  <span className="text-neg">{row.lost}</span>
                  {row.void > 0 ? <span className="text-dim"> · {row.void}H</span> : null}
                </span>

                <span className="num hidden text-right text-[14px] font-semibold md:block">
                  {hasDecided ? formatPct(row.hit_rate, 1) : <span className="text-dim">N/A</span>}
                </span>

                <span className="num hidden text-right text-[13.5px] text-muted md:block">
                  {hasDecided ? formatK(row.staked_k) : <span className="text-dim">0 K</span>}
                </span>

                <span className="num text-right text-[14.5px] font-bold">
                  {hasDecided ? (
                    <span className={signedTextClass(row.profit_k)}>{formatSignedK(row.profit_k, 1)}</span>
                  ) : (
                    <span className="font-normal text-dim">Chờ KQ</span>
                  )}
                  <span className="block text-[12.5px] font-normal md:hidden">
                    {hasDecided ? (
                      <span className={signedTextClass(row.roi_pct)}>ROI {formatSignedPct(row.roi_pct, 1)}</span>
                    ) : null}
                  </span>
                </span>

                <span
                  className={`num hidden text-right text-[14px] font-semibold md:block ${
                    hasDecided ? signedTextClass(row.roi_pct) : 'text-dim'
                  }`}
                >
                  {hasDecided ? formatSignedPct(row.roi_pct, 1) : 'N/A'}
                </span>
              </button>
            );
          })}
        </div>
      )}
    </section>
  );
}
