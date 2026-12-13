import { useEffect, useRef, useState } from 'react';
import { api } from '../../api/client';
import type { MatchDetailResponse, MatchSummary } from '../../types/api';
import { navigate } from '../../routing';
import { formatOdds, formatPct, formatTimeVi, formatUntil, tierTextClass } from '../../utils/format';
import type { BetSelection } from '../betslip/BetDrawerContent';
import { Button } from '../ui/Button';
import { Segmented } from '../ui/Segmented';
import { StateView } from '../ui/StateView';
import { MatchDetailSkeleton, MatchListSkeleton } from './ExplorerSkeletons';
import { MatchListSidebar, type MatchScope } from './MatchListSidebar';
import { MatchMarketPanel } from './MatchMarketPanel';
import { MatchPlacedBetsPanel } from './MatchPlacedBetsPanel';
import { MatchStatsCharts } from './MatchStatsCharts';
import { formatRoundScores, hasScore, isCompletedMatch, matchStatusMeta } from './matchStatus';

interface MatchExplorerTabProps {
  matchId: string | null;
  refreshTick: number;
  selectedSelectionId: string | null;
  onSelectSelection: (selection: BetSelection) => void;
  onNotify?: (message: string) => void;
  onBetMutated?: () => void;
}

type SubView = 'markets' | 'stats';

const COMPLETED_PAGE_SIZE = 30;
const errText = (err: unknown, fallback: string) => (err instanceof Error ? err.message : fallback);

export function MatchExplorerTab({
  matchId,
  refreshTick,
  selectedSelectionId,
  onSelectSelection,
  onNotify,
  onBetMutated,
}: MatchExplorerTabProps) {
  const [scope, setScope] = useState<MatchScope>('upcoming');
  const [searchInput, setSearchInput] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [hasBetsOnly, setHasBetsOnly] = useState(false);

  const [matches, setMatches] = useState<MatchSummary[]>([]);
  const [totalMatches, setTotalMatches] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [loadingList, setLoadingList] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [listError, setListError] = useState<string | null>(null);

  const [detail, setDetail] = useState<MatchDetailResponse | null>(null);
  const [subView, setSubView] = useState<SubView>('markets');
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [syncingResult, setSyncingResult] = useState(false);
  const [retryTick, setRetryTick] = useState(0);
  const lastDeepLinkedIdRef = useRef<string | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(searchInput.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  useEffect(() => {
    let active = true;
    setLoadingList(true);
    setListError(null);
    const params =
      scope === 'completed'
        ? {
            status: 'completed' as const,
            search: debouncedSearch || undefined,
            has_bets: hasBetsOnly || undefined,
            limit: COMPLETED_PAGE_SIZE,
            offset: 0,
          }
        : { status: 'pre_match' as const };

    api
      .getMatches(params)
      .then((res) => {
        if (!active) return;
        setMatches(res.items);
        setTotalMatches(res.total ?? res.items.length);
        setHasMore(Boolean(res.has_more));
      })
      .catch((err) => {
        if (active) setListError(errText(err, 'Không tải được danh sách trận'));
      })
      .finally(() => {
        if (active) setLoadingList(false);
      });
    return () => {
      active = false;
    };
  }, [scope, debouncedSearch, hasBetsOnly, refreshTick, retryTick]);

  const selectedMatchId =
    matchId && matches.some((m) => m.match_id === matchId) ? matchId : matchId ?? (matches[0]?.match_id ?? null);

  const selectMatch = (id: string) => navigate({ page: 'matches', matchId: id });

  const handleScopeChange = (next: MatchScope) => {
    if (next === scope) return;
    setScope(next);
    setMatches([]);
    setTotalMatches(0);
    setHasMore(false);
    setDetail(null);
    if (matchId) {
      navigate({ page: 'matches', matchId: null });
    }
  };

  const handleLoadMore = async () => {
    if (loadingMore || !hasMore || scope !== 'completed') return;
    setLoadingMore(true);
    try {
      const res = await api.getMatches({
        status: 'completed',
        search: debouncedSearch || undefined,
        has_bets: hasBetsOnly || undefined,
        limit: COMPLETED_PAGE_SIZE,
        offset: matches.length,
      });
      setMatches((prev) => {
        const seen = new Set(prev.map((x) => x.match_id));
        return [...prev, ...res.items.filter((x) => !seen.has(x.match_id))];
      });
      setTotalMatches(res.total ?? matches.length + res.items.length);
      setHasMore(Boolean(res.has_more));
    } catch (err) {
      onNotify?.(errText(err, 'Không tải thêm được danh sách trận'));
    } finally {
      setLoadingMore(false);
    }
  };

  useEffect(() => {
    if (!selectedMatchId) {
      setDetail(null);
      return;
    }
    let active = true;
    setLoadingDetail(true);
    setDetailError(null);
    api
      .getMatchDetail(selectedMatchId)
      .then((res) => {
        if (!active) return;
        setDetail(res);
        if (matchId && lastDeepLinkedIdRef.current !== matchId) {
          lastDeepLinkedIdRef.current = matchId;
          const targetScope: MatchScope = isCompletedMatch(res.match.status) ? 'completed' : 'upcoming';
          setScope((curr) => (curr === targetScope ? curr : targetScope));
        }
      })
      .catch((err) => {
        if (active) setDetailError(errText(err, 'Không tải được chi tiết trận'));
      })
      .finally(() => {
        if (active) setLoadingDetail(false);
      });
    return () => {
      active = false;
    };
  }, [selectedMatchId, matchId, refreshTick, retryTick]);

  const handleSyncResult = async () => {
    if (!detail || syncingResult) return;
    setSyncingResult(true);
    try {
      const res = await api.syncMatchResult(detail.match.match_id);
      setDetail(res.detail);
      setMatches((prev) => prev.map((item) => (item.match_id === res.detail.match.match_id ? res.detail.match : item)));
      const settledCount = res.settled_bets_count ?? 0;
      onNotify?.(settledCount > 0 ? `${res.message} · Đã tất toán ${settledCount} đơn` : res.message);
      if (settledCount > 0) {
        onBetMutated?.();
      }
    } catch (err) {
      onNotify?.(errText(err, 'Không cập nhật được kết quả từ Raybet'));
    } finally {
      setSyncingResult(false);
    }
  };

  const retry = () => setRetryTick((t) => t + 1);
  const m = detail?.match;
  const outright = m?.bo_format?.toUpperCase() === 'OUTRIGHT';
  const completed = isCompletedMatch(m?.status);
  const stMeta = matchStatusMeta(m?.status);
  const scored = Boolean(m && !outright && hasScore(m));
  const roundScoreChips = formatRoundScores(m?.round_scores);
  const predSummary = m?.prediction_summary ?? null;
  const placedBets = detail?.placed_bets ?? [];
  const lowData = detail && (detail.match.is_low_data_warning || detail.historical_stats.warnings.length > 0);

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-[296px_minmax(0,1fr)]">
      <div className="lg:sticky lg:top-0 lg:max-h-[calc(100dvh-140px)] lg:self-start lg:overflow-y-auto">
        {loadingList && matches.length === 0 ? (
          <MatchListSkeleton />
        ) : listError ? (
          <StateView kind="error" title="Không tải được danh sách trận" detail={listError} onRetry={retry} compact />
        ) : (
          <div className={loadingList ? 'opacity-60 transition-opacity' : ''}>
            <MatchListSidebar
              scope={scope}
              matches={matches}
              total={totalMatches}
              hasMore={hasMore}
              loadingMore={loadingMore}
              search={searchInput}
              hasBetsOnly={hasBetsOnly}
              selectedMatchId={selectedMatchId}
              onScopeChange={handleScopeChange}
              onSearchChange={setSearchInput}
              onToggleHasBets={() => setHasBetsOnly((v) => !v)}
              onLoadMore={() => void handleLoadMore()}
              onSelectMatch={selectMatch}
            />
          </div>
        )}
      </div>

      <div className="min-w-0">
        {detailError ? (
          <StateView kind="error" title="Không tải được chi tiết trận" detail={detailError} onRetry={retry} />
        ) : !detail || !m ? (
          loadingDetail ? (
            <MatchDetailSkeleton />
          ) : (
            <StateView
              kind="empty"
              title="Chưa chọn trận"
              detail={
                scope === 'completed'
                  ? 'Chọn một trận đã xong trong danh sách để xem tỷ số, kết quả kèo và đối chiếu dự đoán.'
                  : 'Chọn một trận trong danh sách để xem toàn bộ kèo theo vòng và thống kê.'
              }
            />
          )
        ) : (
          <article aria-busy={loadingDetail} aria-labelledby="match-h" className={loadingDetail ? 'opacity-60' : ''}>
            <header className="cut-corner-lg mb-4 bg-panel px-6 pb-4 pt-5 max-md:px-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="num m-0 text-[13px] text-muted">
                  {m.tournament} · {outright ? 'Chung cuộc' : m.bo_format} · {formatTimeVi(m.start_time)}
                  {completed ? (
                    <>
                      {' · '}
                      <span className={`font-semibold ${stMeta.cls}`}>{stMeta.label}</span>
                    </>
                  ) : (
                    <> · {formatUntil(m.start_time)}</>
                  )}
                </p>
                {completed && (
                  <Button size="sm" variant="outline" disabled={syncingResult} onClick={() => void handleSyncResult()}>
                    {syncingResult ? 'Đang cập nhật...' : 'Cập nhật kết quả'}
                  </Button>
                )}
              </div>

              <h1 id="match-h" className="m-0 mt-1 grid grid-cols-[1fr_auto_1fr] items-end gap-3 font-display font-extrabold leading-[0.95]">
                <span className="truncate text-[clamp(28px,4.2vw,52px)]">{m.team_a.name}</span>
                {!outright && (
                  <>
                    {scored ? (
                      <span className="num pb-0.5 text-[clamp(28px,4vw,46px)] font-extrabold tracking-tight text-fg">
                        <span className={(m.home_score ?? 0) > (m.away_score ?? 0) ? 'text-pos' : 'text-dim'}>{m.home_score}</span>
                        <span className="mx-1.5 text-muted">-</span>
                        <span className={(m.away_score ?? 0) > (m.home_score ?? 0) ? 'text-pos' : 'text-dim'}>{m.away_score}</span>
                      </span>
                    ) : (
                      <span className="pb-1 text-xl italic text-muted">vs</span>
                    )}
                    <span className="truncate text-right text-[clamp(28px,4.2vw,52px)] text-dim">{m.team_b.name}</span>
                  </>
                )}
              </h1>

              {!outright && (
                <div className="num mt-1 flex flex-wrap items-center justify-between gap-2 font-display text-lg font-semibold">
                  <span>{formatOdds(m.team_a.match_odds)}</span>
                  {roundScoreChips.length > 0 && (
                    <span className="font-sans text-[12.5px] font-normal text-muted">{roundScoreChips.join(' · ')}</span>
                  )}
                  <span className="text-muted">{formatOdds(m.team_b.match_odds)}</span>
                </div>
              )}

              {completed && predSummary && (
                <div className="num mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-line pt-2.5 text-[13px] text-muted">
                  <span>
                    Dự đoán S/A/B:{' '}
                    {predSummary.decided > 0 ? (
                      <>
                        <b className="font-display text-base text-fg">
                          {predSummary.won}/{predSummary.decided} đúng
                        </b>{' '}
                        <span className={(predSummary.hit_rate ?? 0) >= 0.55 ? 'text-pos' : 'text-neg'}>
                          ({formatPct(predSummary.hit_rate, 0)})
                        </span>
                        {predSummary.void > 0 && ` · ${predSummary.void} hoàn`}
                      </>
                    ) : (
                      <span>{predSummary.total_signals} tín hiệu (chờ kết quả kèo)</span>
                    )}
                  </span>
                  {predSummary.by_tier &&
                    (['S', 'A', 'B'] as const)
                      .filter((t) => predSummary.by_tier?.[t])
                      .map((t) => {
                        const row = predSummary.by_tier![t];
                        const dec = row.won + row.lost;
                        return (
                          <span key={t}>
                            <b className={`font-display ${tierTextClass(t)}`}>Tier {t}</b>{' '}
                            {dec > 0 ? `${row.won}/${dec}` : `${row.total} kèo`}
                          </span>
                        );
                      })}
                </div>
              )}

              {lowData && (
                <p className="m-0 mt-3 border-l-2 border-fg pl-3 text-[13.5px]">
                  Độ tin cậy dữ liệu {Math.round(detail.historical_stats.data_reliability * 100)}%.{' '}
                  {detail.historical_stats.warnings.join(' · ') ||
                    'Đội có ít dữ liệu chuyên nghiệp, mô hình đã kéo xác suất về sát odds khử biên của Raybet.'}
                </p>
              )}

              <Segmented
                className="mt-3"
                ariaLabel="Chế độ xem trận"
                value={subView}
                onChange={setSubView}
                options={[
                  { value: 'markets', label: `Kèo (${m.market_count})` },
                  { value: 'stats', label: 'Thống kê' },
                ]}
              />
            </header>

            {placedBets.length > 0 && <MatchPlacedBetsPanel bets={placedBets} />}

            {subView === 'markets' ? (
              <MatchMarketPanel
                key={m.match_id}
                detail={detail}
                selectedSelectionId={selectedSelectionId}
                onSelectSelection={onSelectSelection}
              />
            ) : (
              <MatchStatsCharts detail={detail} />
            )}
          </article>
        )}
      </div>
    </div>
  );
}
