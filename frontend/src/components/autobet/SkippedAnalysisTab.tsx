import { useEffect, useState } from 'react';
import { api } from '../../api/client';
import type {
  SkippedAnalysisDays,
  SkippedAnalysisMode,
  SkippedAnalysisResponse,
  SkippedAnalysisResultFilter,
  SkippedAnalysisStakeMode,
} from '../../types/api';
import { formatK, formatOdds, formatPct, formatSignedK, formatSignedPct, signedTextClass } from '../../utils/format';
import { Button } from '../ui/Button';
import { Segmented } from '../ui/Segmented';
import { Stat } from '../ui/Stat';
import { StateView } from '../ui/StateView';
import { SkippedAnalysisSkeleton } from './SkippedAnalysisSkeleton';
import { SkippedDecisionList } from './SkippedDecisionList';
import { SkippedReasonTable } from './SkippedReasonTable';
import { SkippedThresholdTables } from './SkippedThresholdTables';

interface SkippedAnalysisTabProps {
  refreshSignal: string;
}

export function SkippedAnalysisTab({ refreshSignal }: SkippedAnalysisTabProps) {
  const [days, setDays] = useState<SkippedAnalysisDays>('30');
  const [mode, setMode] = useState<SkippedAnalysisMode>('all');
  const [stakeMode, setStakeMode] = useState<SkippedAnalysisStakeMode>('kelly');
  const [reason, setReason] = useState<string>('all');
  const [resultFilter, setResultFilter] = useState<SkippedAnalysisResultFilter>('all');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<number>(25);

  const [data, setData] = useState<SkippedAnalysisResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [retryTick, setRetryTick] = useState(0);
  const [syncing, setSyncing] = useState(false);
  const [syncNotice, setSyncNotice] = useState<{ text: string; error: boolean } | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    api
      .getAutoBetSkippedAnalysis({
        days,
        mode,
        stake_mode: stakeMode,
        reason,
        result: resultFilter,
        page,
        page_size: pageSize,
      })
      .then((res) => {
        if (cancelled) return;
        setData(res);
        setError(null);
        if (res.page !== page) setPage(res.page);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : 'Không tải được phân tích kèo bỏ qua');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [days, mode, stakeMode, reason, resultFilter, page, pageSize, refreshSignal, retryTick]);

  const handleDaysChange = (next: SkippedAnalysisDays) => {
    setDays(next);
    setReason('all');
    setPage(1);
  };

  const handleModeChange = (next: SkippedAnalysisMode) => {
    setMode(next);
    setReason('all');
    setPage(1);
  };

  const handleStakeModeChange = (next: SkippedAnalysisStakeMode) => {
    setStakeMode(next);
  };

  const handleReasonChange = (next: string) => {
    setReason(next);
    setPage(1);
  };

  const handleResultFilterChange = (next: SkippedAnalysisResultFilter) => {
    setResultFilter(next);
    setPage(1);
  };

  const handlePageSizeChange = (nextSize: number) => {
    setPageSize(nextSize);
    setPage(1);
  };

  const handleSyncResults = async () => {
    setSyncing(true);
    setSyncNotice(null);
    try {
      const res = await api.syncAutoBetSkippedResults(days);
      setSyncNotice({ text: res.message, error: !res.ok });
      setRetryTick((t) => t + 1);
    } catch (err) {
      setSyncNotice({
        text: err instanceof Error ? err.message : 'Đồng bộ kết quả thất bại',
        error: true,
      });
    } finally {
      setSyncing(false);
    }
  };

  const s = data?.summary;
  const unresolvedCount = s?.unresolved_matches_count ?? 0;

  return (
    <div className="grid grid-cols-1 gap-5">
      <div className="flex flex-wrap items-center justify-between gap-x-5 gap-y-3 bg-panel px-4 py-3">
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2.5">
          <Segmented
            ariaLabel="Khoảng thời gian phân tích"
            value={days}
            onChange={handleDaysChange}
            options={[
              { value: '7', label: '7N' },
              { value: '30', label: '30N' },
              { value: 'all', label: 'Tất cả' },
            ]}
          />
          <Segmented
            ariaLabel="Lọc theo chế độ Auto-Bet"
            value={mode}
            onChange={handleModeChange}
            options={[
              { value: 'all', label: 'Tất cả' },
              { value: 'dry_run', label: 'Dry-Run' },
              { value: 'live', label: 'LIVE' },
            ]}
          />
          <Segmented
            ariaLabel="Chế độ tiền cược giả định"
            variant="solid"
            value={stakeMode}
            onChange={handleStakeModeChange}
            options={[
              { value: 'kelly', label: 'Kelly' },
              { value: 'flat', label: 'Đều 100K' },
            ]}
          />
        </div>

        <Button
          size="sm"
          variant="outline"
          disabled={syncing}
          onClick={() => void handleSyncResults()}
        >
          {syncing
            ? 'Đang đồng bộ...'
            : unresolvedCount > 0
              ? `Đồng bộ KQ (${unresolvedCount})`
              : 'Đồng bộ KQ'}
        </Button>
      </div>

      {syncNotice && (
        <p
          role={syncNotice.error ? 'alert' : 'status'}
          className={`m-0 text-[14px] ${syncNotice.error ? 'text-live-text' : 'text-pos'}`}
        >
          {syncNotice.text}
        </p>
      )}

      {!data && loading ? (
        <SkippedAnalysisSkeleton />
      ) : !data && error ? (
        <StateView
          kind="error"
          title="Không tải được phân tích kèo bỏ qua"
          detail={error}
          onRetry={() => setRetryTick((t) => t + 1)}
          compact
        />
      ) : data && s ? (
        <div className={`grid grid-cols-1 gap-5 transition-opacity ${loading ? 'opacity-65' : ''}`}>
          {error && (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-3 border-l-2 border-live-text bg-live-deep px-4 py-2.5 text-[13.5px]"
            >
              <span>Không cập nhật được dữ liệu mới: {error}</span>
              <Button size="sm" variant="outline" onClick={() => setRetryTick((t) => t + 1)}>
                Thử lại
              </Button>
            </div>
          )}

          {s.total_decisions === 0 ? (
            <StateView
              kind="empty"
              title="Chưa có kèo Auto-Bet bỏ qua trong khoảng thời gian này"
              detail="Các kèo bị bỏ qua (ngoại trừ kèo trùng hoặc đã đặt thành công sau đó) sẽ hiển thị tại đây cùng kết quả thắng/thua thực tế sau khi trận đấu kết thúc."
              compact
            />
          ) : (
            <>
              <section aria-label="Tổng quan kèo bỏ qua giả định" className="cut-corner-lg bg-panel p-6 max-md:p-4">
                <dl className="m-0 grid grid-cols-[1.35fr_repeat(4,1fr)] gap-5 max-xl:grid-cols-3 max-sm:grid-cols-2">
                  <div>
                    <dt className="text-[13px] text-muted">Lãi/lỗ giả định</dt>
                    <dd
                      className={`num m-0 font-display text-[44px] font-extrabold leading-none ${
                        s.decided_count > 0 ? signedTextClass(s.net_profit_k) : 'text-dim'
                      }`}
                    >
                      {s.decided_count > 0 ? formatSignedK(s.net_profit_k, 1) : 'N/A'}
                    </dd>
                    <dd className="m-0 mt-1 text-[12.5px] text-muted">
                      {stakeMode === 'flat' ? 'Cược đều 100 K / kèo' : 'Theo stake Kelly thực tế'}
                    </dd>
                  </div>

                  <Stat
                    label="ROI giả định"
                    value={s.roi_pct !== null ? formatSignedPct(s.roi_pct, 1) : 'N/A'}
                    valueClass={s.roi_pct !== null ? signedTextClass(s.roi_pct) : 'text-dim'}
                    hint={s.decided_count > 0 ? `n=${s.decided_count} kèo đã chốt` : 'Chưa có kèo chốt'}
                    size="lg"
                  />

                  <Stat
                    label="Tỉ lệ thắng"
                    value={s.hit_rate !== null ? formatPct(s.hit_rate, 1) : 'N/A'}
                    valueClass={s.hit_rate !== null ? 'text-fg' : 'text-dim'}
                    hint={`${s.won_count} thắng · ${s.lost_count} thua${s.void_count > 0 ? ` · ${s.void_count} hòa` : ''}`}
                    size="lg"
                  />

                  <Stat
                    label="Tổng stake đã chốt"
                    value={formatK(s.total_staked_k)}
                    hint={`Odds TB ${formatOdds(s.avg_odds)}`}
                    size="lg"
                  />

                  <Stat
                    label="Kèo bỏ qua"
                    value={s.total_decisions}
                    hint={`${s.settled_count} đã chốt · ${s.pending_count} chờ KQ`}
                    size="lg"
                  />
                </dl>
              </section>

              <SkippedReasonTable
                rows={data.by_reason}
                selectedReason={reason}
                onToggleReason={handleReasonChange}
              />

              <SkippedThresholdTables
                thresholds={data.thresholds}
                winProbBuckets={data.win_prob_buckets}
                evBuckets={data.ev_buckets}
              />

              <SkippedDecisionList
                items={data.items}
                reasons={data.by_reason}
                selectedReason={reason}
                onReasonChange={handleReasonChange}
                resultFilter={resultFilter}
                onResultFilterChange={handleResultFilterChange}
                resultCounts={data.result_counts}
                page={data.page}
                pageSize={data.page_size}
                total={data.total}
                totalPages={data.total_pages}
                loading={loading}
                onPageChange={setPage}
                onPageSizeChange={handlePageSizeChange}
              />
            </>
          )}
        </div>
      ) : null}
    </div>
  );
}
