import { useRef } from 'react';
import { routeHref } from '../../routing';
import type {
  SkippedAnalysisActualResult,
  SkippedAnalysisItem,
  SkippedAnalysisResultCounts,
  SkippedAnalysisResultFilter,
  SkippedReasonBreakdown,
} from '../../types/api';
import {
  formatK,
  formatOdds,
  formatPct,
  formatSignedK,
  formatSignedPct,
  formatTimeVi,
  signedTextClass,
  tierTextClass,
} from '../../utils/format';
import { Button } from '../ui/Button';
import { Segmented } from '../ui/Segmented';

const WIDE_COLS =
  '2xl:grid-cols-[88px_minmax(0,1fr)_minmax(0,1.15fr)_minmax(0,1.2fr)_80px_76px_112px] 2xl:gap-x-4';

const PAGE_SIZE_OPTIONS = [25, 50, 100] as const;

const RESULT_META: Record<SkippedAnalysisActualResult, { label: string; cls: string }> = {
  won: { label: 'Thắng', cls: 'text-pos' },
  lost: { label: 'Thua', cls: 'text-neg' },
  void: { label: 'Hòa / Hoàn', cls: 'text-muted' },
  pending: { label: 'Chờ KQ', cls: 'text-dim' },
};

type PageItem = number | 'ellipsis-left' | 'ellipsis-right';

function buildPageNumbers(current: number, total: number): PageItem[] {
  if (total <= 7) {
    return Array.from({ length: total }, (_, i) => i + 1);
  }
  const items: PageItem[] = [1];
  let start = Math.max(2, current - 1);
  let end = Math.min(total - 1, current + 1);
  if (current <= 3) {
    start = 2;
    end = 4;
  } else if (current >= total - 2) {
    start = total - 3;
    end = total - 1;
  }
  if (start > 2) items.push('ellipsis-left');
  for (let p = start; p <= end; p++) items.push(p);
  if (end < total - 1) items.push('ellipsis-right');
  items.push(total);
  return items;
}

interface SkippedDecisionListProps {
  items: SkippedAnalysisItem[];
  reasons: SkippedReasonBreakdown[];
  selectedReason: string;
  onReasonChange: (reason: string) => void;
  resultFilter: SkippedAnalysisResultFilter;
  onResultFilterChange: (result: SkippedAnalysisResultFilter) => void;
  resultCounts: SkippedAnalysisResultCounts;
  page: number;
  pageSize: number;
  total: number;
  totalPages: number;
  loading: boolean;
  onPageChange: (page: number) => void;
  onPageSizeChange: (pageSize: number) => void;
}

export function SkippedDecisionList({
  items,
  reasons,
  selectedReason,
  onReasonChange,
  resultFilter,
  onResultFilterChange,
  resultCounts,
  page,
  pageSize,
  total,
  totalPages,
  loading,
  onPageChange,
  onPageSizeChange,
}: SkippedDecisionListProps) {
  const sectionRef = useRef<HTMLElement>(null);
  const startIdx = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const endIdx = Math.min(total, startIdx + items.length - 1);
  const pageItems = buildPageNumbers(page, totalPages);
  const allReasonsTotal = reasons.reduce((sum, r) => sum + r.total, 0);

  const goToPage = (nextPage: number) => {
    onPageChange(nextPage);
    sectionRef.current?.scrollIntoView({ block: 'nearest' });
  };

  return (
    <section ref={sectionRef} aria-labelledby="ab-skipped-list-h" className="grid gap-3">
      <div className="flex flex-wrap items-end justify-between gap-x-5 gap-y-3">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <h2 id="ab-skipped-list-h" className="m-0 font-display text-xl font-bold">
            Chi tiết kèo bỏ qua <span className="num text-muted">({total})</span>
          </h2>

          <label htmlFor="ab-skipped-reason-select" className="inline-flex items-center gap-2 text-[13px] text-muted">
            <span>Nhóm lý do</span>
            <select
              id="ab-skipped-reason-select"
              value={selectedReason}
              onChange={(e) => onReasonChange(e.target.value)}
              className="min-h-9 border border-line-2 bg-raise px-2.5 text-[13.5px] text-fg transition hover:border-muted max-md:min-h-11"
            >
              <option value="all">Tất cả lý do ({allReasonsTotal})</option>
              {reasons.map((r) => (
                <option key={r.reason_code} value={r.reason_code}>
                  {r.label} ({r.total})
                </option>
              ))}
            </select>
          </label>

          {selectedReason !== 'all' && (
            <Button size="sm" variant="ghost" onClick={() => onReasonChange('all')}>
              Bỏ lọc lý do
            </Button>
          )}
        </div>

        <Segmented
          ariaLabel="Lọc theo kết quả thực tế"
          value={resultFilter}
          onChange={onResultFilterChange}
          options={[
            { value: 'all', label: `Tất cả (${resultCounts.all})` },
            { value: 'settled', label: `Đã chốt (${resultCounts.settled})` },
            { value: 'won', label: `Thắng (${resultCounts.won})` },
            { value: 'lost', label: `Thua (${resultCounts.lost})` },
            { value: 'void', label: `Hòa (${resultCounts.void})` },
            { value: 'pending', label: `Chờ KQ (${resultCounts.pending})` },
          ]}
        />
      </div>

      {items.length === 0 ? (
        <p className="m-0 bg-panel p-5 text-[13.5px] text-muted">
          Không có kèo bỏ qua nào khớp bộ lọc kết quả và lý do đang chọn.
        </p>
      ) : (
        <ul className={`m-0 grid list-none gap-1 p-0 transition-opacity ${loading ? 'opacity-60' : ''}`}>
          <li aria-hidden="true" className={`hidden px-4 pb-1 text-[12.5px] text-dim 2xl:grid ${WIDE_COLS}`}>
            <span>Thời gian</span>
            <span>Trận</span>
            <span>Kèo</span>
            <span>Lý do &amp; dự báo</span>
            <span className="text-right">Odds</span>
            <span className="text-right">Stake</span>
            <span className="text-right">KQ &amp; P&amp;L</span>
          </li>

          {items.map((d, idx) => {
            const meta = RESULT_META[d.actual_result];
            const hasMetrics = d.win_prob !== null || d.ev_pct !== null;
            return (
              <li
                key={`${d.match_id}-${d.selection_id || d.selection_label}-${d.timestamp}-${idx}`}
                className={`grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 gap-y-1 bg-panel px-4 py-3 md:grid-cols-[106px_minmax(0,1fr)_136px_118px] 2xl:items-baseline 2xl:py-2.5 ${WIDE_COLS}`}
              >
                <span className="num text-[13px] text-muted max-md:col-span-2">{formatTimeVi(d.timestamp)}</span>

                <span className="min-w-0 2xl:contents">
                  <b title={d.match_name} className="block truncate font-display text-[17px] font-bold 2xl:text-[16px]">
                    {d.match_id ? (
                      <a
                        href={routeHref({ page: 'matches', matchId: d.match_id })}
                        className="text-fg no-underline hover:underline hover:decoration-cobalt-text hover:decoration-2 hover:underline-offset-4"
                      >
                        {d.match_name}
                      </a>
                    ) : (
                      d.match_name
                    )}
                  </b>

                  <span className="block text-[13.5px] text-muted 2xl:min-w-0 2xl:break-words">
                    {d.selection_label}
                  </span>

                  <span className="mt-0.5 block text-[13.5px] text-[#dcdce4] 2xl:mt-0 2xl:min-w-0 2xl:break-words">
                    {d.reason_vi}
                    {hasMetrics && (
                      <span className="num mt-0.5 block text-[12px] text-muted">
                        {d.win_prob !== null ? `WR ${formatPct(d.win_prob, 1)}` : null}
                        {d.win_prob !== null && d.ev_pct !== null ? ' · ' : null}
                        {d.ev_pct !== null ? `EV ${formatSignedPct(d.ev_pct, 2)}` : null}
                        {d.outcome === 'blocked' ? ' · Bị chặn' : null}
                      </span>
                    )}
                  </span>
                </span>

                <span className="num text-right text-[14px] 2xl:contents">
                  <span className="block 2xl:text-right">
                    <b className={`font-display text-[17px] ${tierTextClass(d.tier)}`}>{d.tier}</b> @{formatOdds(d.odds)}
                  </span>
                  <span className="block text-muted 2xl:text-right">
                    {formatK(d.effective_stake_k)}
                    {d.mode === 'live' ? ' · LIVE' : ''}
                  </span>
                </span>

                <span className="num max-md:col-span-2 md:text-right">
                  <span className={`font-display text-[15px] font-bold ${meta.cls}`}>{meta.label}</span>
                  {d.hypothetical_profit_k !== null && (
                    <span className={`ml-2 text-[13.5px] font-semibold md:ml-0 md:block ${signedTextClass(d.hypothetical_profit_k)}`}>
                      {formatSignedK(d.hypothetical_profit_k, 1)}
                    </span>
                  )}
                </span>
              </li>
            );
          })}
        </ul>
      )}

      {total > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-3 bg-panel px-4 py-2.5">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <span className="num text-[13px] text-muted">
              Hiển thị {startIdx}–{endIdx} / {total} kèo bỏ qua
            </span>
            <label htmlFor="ab-skipped-page-size" className="inline-flex items-center gap-2 text-[13px] text-muted">
              <span>Mỗi trang</span>
              <select
                id="ab-skipped-page-size"
                value={pageSize}
                onChange={(e) => onPageSizeChange(Number(e.target.value))}
                className="num min-h-9 border border-line-2 bg-raise px-2.5 text-[13.5px] text-fg transition hover:border-muted max-md:min-h-11"
              >
                {PAGE_SIZE_OPTIONS.map((opt) => (
                  <option key={opt} value={opt}>
                    {opt}
                  </option>
                ))}
              </select>
            </label>
          </div>

          {totalPages > 1 && (
            <nav aria-label="Phân trang kèo bỏ qua" className="flex flex-wrap items-center gap-1">
              <Button size="sm" variant="ghost" disabled={page <= 1 || loading} onClick={() => goToPage(page - 1)}>
                Trước
              </Button>
              <div className="hidden items-center gap-1 sm:inline-flex">
                {pageItems.map((item) =>
                  typeof item === 'number' ? (
                    <button
                      key={item}
                      type="button"
                      aria-current={item === page ? 'page' : undefined}
                      disabled={loading}
                      onClick={() => goToPage(item)}
                      className={`num min-h-9 min-w-9 px-2.5 font-display text-[15px] font-bold transition disabled:opacity-50 ${
                        item === page
                          ? 'bg-cobalt text-white'
                          : 'bg-raise text-fg hover:bg-line-2 active:bg-line'
                      }`}
                    >
                      {item}
                    </button>
                  ) : (
                    <span key={item} aria-hidden="true" className="px-1.5 text-muted">
                      ...
                    </span>
                  ),
                )}
              </div>
              <span className="num px-2 text-[13.5px] text-muted sm:hidden">
                Trang {page} / {totalPages}
              </span>
              <Button
                size="sm"
                variant="ghost"
                disabled={page >= totalPages || loading}
                onClick={() => goToPage(page + 1)}
              >
                Sau
              </Button>
            </nav>
          )}
        </div>
      )}
    </section>
  );
}
