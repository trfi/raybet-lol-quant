import type { SkippedAnalysisThresholds, SkippedThresholdBucket } from '../../types/api';
import { formatPct, formatSignedK, formatSignedPct, signedTextClass } from '../../utils/format';

interface SkippedThresholdTablesProps {
  thresholds: SkippedAnalysisThresholds;
  winProbBuckets: SkippedThresholdBucket[];
  evBuckets: SkippedThresholdBucket[];
}

interface BucketTableProps {
  id: string;
  title: string;
  thresholdLabel: string;
  buckets: SkippedThresholdBucket[];
}

function BucketTable({ id, title, thresholdLabel, buckets }: BucketTableProps) {
  const hasAny = buckets.some((b) => b.total > 0);

  return (
    <section aria-labelledby={id} className="grid content-start gap-2.5 bg-panel p-4 max-md:p-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line pb-2">
        <h3 id={id} className="m-0 font-display text-lg font-bold">
          {title}
        </h3>
        <span className="num text-[12.5px] font-semibold text-cobalt-text">
          Ngưỡng khóa: {thresholdLabel}
        </span>
      </div>

      {!hasAny ? (
        <p className="m-0 py-3 text-[13px] text-muted">
          Chưa có dữ liệu định lượng cho nhóm này.
        </p>
      ) : (
        <div className="grid gap-1">
          <div
            aria-hidden="true"
            className="hidden grid-cols-[minmax(0,1.25fr)_76px_76px_92px_72px] gap-x-3 px-2.5 pb-1 text-[12.5px] text-dim sm:grid"
          >
            <span>Khoảng</span>
            <span className="text-right">Mẫu chốt</span>
            <span className="text-right">Hit rate</span>
            <span className="text-right">P&amp;L</span>
            <span className="text-right">ROI</span>
          </div>

          {buckets.map((b) => {
            const hasDecided = b.decided > 0;
            const lowSample = b.decided > 0 && b.decided < 5;
            const zoneTag = b.crosses_threshold
              ? 'Chứa ngưỡng'
              : b.below_threshold
                ? 'Dưới ngưỡng'
                : null;

            return (
              <div
                key={b.key}
                className={`grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-3 gap-y-0.5 px-2.5 py-2 sm:grid-cols-[minmax(0,1.25fr)_76px_76px_92px_72px] ${
                  b.below_threshold ? 'border-l-2 border-cobalt-text bg-raise' : 'bg-bg/50'
                }`}
              >
                <span className="min-w-0">
                  <span className="num font-display text-[15px] font-bold text-fg">{b.label}</span>
                  {zoneTag && (
                    <span className="ml-2 text-[11.5px] font-semibold text-cobalt-text">{zoneTag}</span>
                  )}
                  <span className="num block text-[12px] text-muted sm:hidden">
                    n={b.decided}
                    {b.pending > 0 ? ` / ${b.total}` : ''} ·{' '}
                    {hasDecided ? `${b.won}T/${b.lost}B (${formatPct(b.hit_rate, 1)})` : 'Chờ KQ'}
                    {lowSample ? ' · mẫu nhỏ' : ''}
                  </span>
                </span>

                <span className="num hidden text-right text-[13px] text-muted sm:block">
                  n={b.decided}
                  {b.pending > 0 ? <span className="text-dim"> / {b.total}</span> : null}
                  {lowSample ? <span className="block text-[11px] text-dim">mẫu nhỏ</span> : null}
                </span>

                <span className="num hidden text-right text-[13.5px] font-semibold sm:block">
                  {hasDecided ? (
                    <span className={lowSample ? 'text-muted' : 'text-fg'}>{formatPct(b.hit_rate, 1)}</span>
                  ) : (
                    <span className="font-normal text-dim">N/A</span>
                  )}
                </span>

                <span className="num text-right text-[13.5px] font-bold">
                  {hasDecided ? (
                    <span className={signedTextClass(b.profit_k)}>{formatSignedK(b.profit_k, 1)}</span>
                  ) : (
                    <span className="font-normal text-dim">N/A</span>
                  )}
                  <span className="block text-[12px] font-normal sm:hidden">
                    {hasDecided ? (
                      <span className={signedTextClass(b.roi_pct)}>ROI {formatSignedPct(b.roi_pct, 1)}</span>
                    ) : null}
                  </span>
                </span>

                <span
                  className={`num hidden text-right text-[13.5px] font-semibold sm:block ${
                    hasDecided ? signedTextClass(b.roi_pct) : 'text-dim'
                  }`}
                >
                  {hasDecided ? formatSignedPct(b.roi_pct, 1) : 'N/A'}
                </span>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}

export function SkippedThresholdTables({
  thresholds,
  winProbBuckets,
  evBuckets,
}: SkippedThresholdTablesProps) {
  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
      <BucketTable
        id="ab-skipped-wp-h"
        title="Phân rã theo tỉ lệ thắng dự báo"
        thresholdLabel={`${(thresholds.min_win_prob * 100).toFixed(1)}%`}
        buckets={winProbBuckets}
      />
      <BucketTable
        id="ab-skipped-ev-h"
        title="Phân rã theo EV dự báo"
        thresholdLabel={formatSignedPct(thresholds.min_ev_pct, 2)}
        buckets={evBuckets}
      />
    </div>
  );
}
