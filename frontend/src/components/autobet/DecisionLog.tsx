import { useEffect, useRef, useState } from 'react';
import { api } from '../../api/client';
import { routeHref } from '../../routing';
import type { AutoBetDecision, AutoBetDecisionFilter, AutoBetDecisionsResponse } from '../../types/api';
import { formatK, formatOdds, formatTimeVi, tierTextClass } from '../../utils/format';
import { Button } from '../ui/Button';
import { Segmented } from '../ui/Segmented';
import { Bone, SkeletonRegion } from '../ui/Skeleton';
import { StateView } from '../ui/StateView';
import { OUTCOME_LABEL } from './autoBetState';

const WIDE_COLS =
  '2xl:grid-cols-[88px_minmax(0,1fr)_minmax(0,1.2fr)_minmax(0,1.2fr)_84px_72px_72px] 2xl:gap-x-5';

const PAGE_SIZE_OPTIONS = [25, 50, 100] as const;

const OUTCOME_CLASS: Record<AutoBetDecision['outcome'], string> = {
  placed: 'text-fg shadow-[inset_0_-2px_0_var(--color-cobalt-text)]',
  skipped: 'text-muted',
  blocked: 'text-neg',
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

export function DecisionLog({ refreshSignal }: { refreshSignal: string }) {
  const [filter, setFilter] = useState<AutoBetDecisionFilter>('all');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<number>(25);
  const [data, setData] = useState<AutoBetDecisionsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [retryTick, setRetryTick] = useState(0);
  const sectionRef = useRef<HTMLElement>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    api
      .getAutoBetDecisions({ page, page_size: pageSize, outcome: filter })
      .then((res) => {
        if (cancelled) return;
        setData(res);
        setError(null);
        if (res.page !== page) setPage(res.page);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : 'Không tải được lịch sử quyết định');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [page, pageSize, filter, refreshSignal, retryTick]);

  const handleFilterChange = (next: AutoBetDecisionFilter) => {
    setFilter(next);
    setPage(1);
  };

  const handlePageSizeChange = (nextSize: number) => {
    setPageSize(nextSize);
    setPage(1);
  };

  const goToPage = (nextPage: number) => {
    setPage(nextPage);
    sectionRef.current?.scrollIntoView({ block: 'nearest' });
  };

  const counts = data?.counts ?? { all: 0, placed: 0, skipped: 0, blocked: 0 };
  const rows = data?.items ?? [];
  const currentPage = data?.page ?? page;
  const totalPages = data?.total_pages ?? 1;
  const totalFiltered = data?.total ?? 0;
  const startIdx = totalFiltered === 0 ? 0 : (currentPage - 1) * (data?.page_size ?? pageSize) + 1;
  const endIdx = Math.min(totalFiltered, startIdx + rows.length - 1);
  const pageItems = buildPageNumbers(currentPage, totalPages);

  return (
    <section ref={sectionRef} aria-labelledby="ab-log-h">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-5 gap-y-2">
        <h2 id="ab-log-h" className="m-0 font-display text-xl font-bold">
          Quyết định gần đây <span className="num text-muted">({counts.all})</span>
        </h2>
        <Segmented
          ariaLabel="Lọc theo kết quả"
          value={filter}
          onChange={handleFilterChange}
          options={[
            { value: 'all', label: 'Tất cả' },
            { value: 'placed', label: `Đã đặt (${counts.placed})` },
            { value: 'skipped', label: `Bỏ qua (${counts.skipped})` },
            { value: 'blocked', label: `Bị chặn (${counts.blocked})` },
          ]}
        />
      </div>

      {!data && loading ? (
        <SkeletonRegion label="Đang tải danh sách quyết định Auto-Bet..." className="grid gap-1">
          {Array.from({ length: 6 }, (_, i) => (
            <div key={i} className="grid grid-cols-[80px_1fr_auto] items-center gap-4 bg-panel px-4 py-3">
              <Bone className="h-3 w-16" />
              <div className="grid gap-2">
                <Bone className="h-4 w-3/5" />
                <Bone className="h-3 w-2/5" />
              </div>
              <Bone className="h-5 w-14" />
            </div>
          ))}
        </SkeletonRegion>
      ) : !data && error ? (
        <StateView
          kind="error"
          title="Không tải được lịch sử quyết định"
          detail={error}
          onRetry={() => setRetryTick((t) => t + 1)}
          compact
        />
      ) : (
        <>
          {error && (
            <div role="alert" className="mb-2 flex flex-wrap items-center justify-between gap-3 border-l-2 border-live-text bg-live-deep px-4 py-2.5 text-[13.5px]">
              <span>Không cập nhật được trang quyết định: {error}</span>
              <Button size="sm" variant="outline" onClick={() => setRetryTick((t) => t + 1)}>
                Thử lại
              </Button>
            </div>
          )}

          {rows.length === 0 ? (
            <p className="m-0 bg-panel p-5 text-[13.5px] text-muted">
              {counts.all === 0
                ? 'Chưa có quyết định nào. Auto-Bet chấm kèo sau mỗi lượt quét khi đang bật.'
                : 'Không có quyết định nào thuộc nhóm này.'}
            </p>
          ) : (
            <ul className={`m-0 grid list-none gap-1 p-0 transition-opacity ${loading ? 'opacity-60' : ''}`}>
              <li aria-hidden="true" className={`hidden px-4 pb-1 text-[12.5px] text-dim 2xl:grid ${WIDE_COLS}`}>
                <span>Thời gian</span>
                <span>Trận</span>
                <span>Kèo</span>
                <span>Lý do</span>
                <span className="text-right">Odds</span>
                <span className="text-right">Stake</span>
                <span className="text-right">Kết quả</span>
              </li>
              {rows.map((d, idx) => (
                <li
                  key={`${d.timestamp}-${currentPage}-${idx}`}
                  className={`grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 gap-y-1 bg-panel px-4 py-3 md:grid-cols-[110px_minmax(0,1fr)_150px_110px] 2xl:items-baseline 2xl:py-2.5 ${WIDE_COLS}`}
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
                    <span className="text-[13.5px] text-muted 2xl:min-w-0 2xl:break-words">{d.selection_label}</span>
                    <span className="mt-0.5 block text-[13.5px] text-[#dcdce4] 2xl:mt-0 2xl:min-w-0 2xl:break-words">{d.reason_vi}</span>
                  </span>
                  <span className="num text-right text-[14px] 2xl:contents">
                    <span className="block 2xl:text-right">
                      <b className={`font-display text-[17px] ${tierTextClass(d.tier)}`}>{d.tier}</b> @{formatOdds(d.odds)}
                    </span>
                    <span className="block text-muted 2xl:text-right">
                      {formatK(d.stake_k)}
                      {d.mode === 'live' ? ' · LIVE' : ''}
                    </span>
                  </span>
                  <span className="max-md:col-span-2 md:text-right">
                    <span className={`inline-block font-display text-[15px] font-bold ${OUTCOME_CLASS[d.outcome]}`}>{OUTCOME_LABEL[d.outcome]}</span>
                  </span>
                </li>
              ))}
            </ul>
          )}

          {data && data.total > 0 && (
            <div className="mt-3 flex flex-wrap items-center justify-between gap-3 bg-panel px-4 py-2.5">
              <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
                <span className="num text-[13px] text-muted">
                  Hiển thị {startIdx}-{endIdx} / {data.total} quyết định
                </span>
                <label htmlFor="ab-decision-page-size" className="inline-flex items-center gap-2 text-[13px] text-muted">
                  <span>Mỗi trang</span>
                  <select
                    id="ab-decision-page-size"
                    value={pageSize}
                    onChange={(e) => handlePageSizeChange(Number(e.target.value))}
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
                <nav aria-label="Phân trang quyết định" className="flex flex-wrap items-center gap-1">
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={currentPage <= 1 || loading}
                    onClick={() => goToPage(currentPage - 1)}
                  >
                    Trước
                  </Button>
                  <div className="hidden items-center gap-1 sm:inline-flex">
                    {pageItems.map((item) =>
                      typeof item === 'number' ? (
                        <button
                          key={item}
                          type="button"
                          aria-current={item === currentPage ? 'page' : undefined}
                          disabled={loading}
                          onClick={() => goToPage(item)}
                          className={`num min-h-9 min-w-9 px-2.5 font-display text-[15px] font-bold transition disabled:opacity-50 ${
                            item === currentPage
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
                    Trang {currentPage} / {totalPages}
                  </span>
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={currentPage >= totalPages || loading}
                    onClick={() => goToPage(currentPage + 1)}
                  >
                    Sau
                  </Button>
                </nav>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}
