import { useEffect, useState } from 'react';
import { api } from '../../api/client';
import type { BetTarget, MatchDetailResponse, MatchSummary } from '../../types/api';
import { navigate } from '../../routing';
import { formatOdds, formatTimeVi, formatUntil } from '../../utils/format';
import { Segmented } from '../ui/Segmented';
import { StateView } from '../ui/StateView';
import { MatchListSidebar } from './MatchListSidebar';
import { MatchMarketPanel } from './MatchMarketPanel';
import { MatchStatsCharts } from './MatchStatsCharts';

interface MatchExplorerTabProps {
  matchId: string | null;
  refreshTick: number;
  selectedSelectionId: string | null;
  onSelectBet: (target: BetTarget) => void;
}

type SubView = 'markets' | 'stats';

const errText = (err: unknown, fallback: string) => (err instanceof Error ? err.message : fallback);

export function MatchExplorerTab({ matchId, refreshTick, selectedSelectionId, onSelectBet }: MatchExplorerTabProps) {
  const [matches, setMatches] = useState<MatchSummary[]>([]);
  const [detail, setDetail] = useState<MatchDetailResponse | null>(null);
  const [subView, setSubView] = useState<SubView>('markets');
  const [loadingList, setLoadingList] = useState(true);
  const [listError, setListError] = useState<string | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [retryTick, setRetryTick] = useState(0);

  const selectedMatchId = matchId && matches.some((m) => m.match_id === matchId) ? matchId : (matches[0]?.match_id ?? matchId);
  const selectMatch = (id: string) => navigate({ page: 'matches', matchId: id });

  useEffect(() => {
    let active = true;
    setLoadingList(true);
    setListError(null);
    api
      .getMatches()
      .then((res) => {
        if (active) setMatches(res.items);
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
  }, [refreshTick, retryTick]);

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
        if (active) setDetail(res);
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
  }, [selectedMatchId, refreshTick, retryTick]);

  const retry = () => setRetryTick((t) => t + 1);
  const m = detail?.match;
  const outright = m?.bo_format?.toUpperCase() === 'OUTRIGHT';
  const lowData = detail && (detail.match.is_low_data_warning || detail.historical_stats.warnings.length > 0);

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-[280px_minmax(0,1fr)]">
      <div className="lg:sticky lg:top-0 lg:max-h-[calc(100dvh-140px)] lg:self-start lg:overflow-y-auto">
        {loadingList && matches.length === 0 ? (
          <StateView kind="loading" title="Đang tải trận..." compact />
        ) : listError ? (
          <StateView kind="error" title="Không tải được danh sách trận" detail={listError} onRetry={retry} compact />
        ) : (
          <MatchListSidebar matches={matches} selectedMatchId={selectedMatchId} onSelectMatch={selectMatch} />
        )}
      </div>

      <div className="min-w-0">
        {detailError ? (
          <StateView kind="error" title="Không tải được chi tiết trận" detail={detailError} onRetry={retry} />
        ) : !detail || !m ? (
          loadingDetail ? (
            <StateView kind="loading" title="Đang tải kèo và dữ liệu lịch sử..." />
          ) : (
            <StateView kind="empty" title="Chưa chọn trận" detail="Chọn một trận trong danh sách để xem toàn bộ kèo theo vòng và thống kê." />
          )
        ) : (
          <article aria-busy={loadingDetail} aria-labelledby="match-h" className={loadingDetail ? 'opacity-60' : ''}>
            <header className="cut-corner-lg mb-4 bg-panel px-6 pb-4 pt-5 max-md:px-4">
              <p className="num m-0 text-[13px] text-muted">
                {m.tournament} · {outright ? 'Chung cuộc' : m.bo_format} · {formatTimeVi(m.start_time)} · {formatUntil(m.start_time)}
              </p>
              <h1 id="match-h" className="m-0 mt-1 grid grid-cols-[1fr_auto_1fr] items-end gap-3 font-display font-extrabold leading-[0.95]">
                <span className="truncate text-[clamp(30px,4.5vw,56px)]">{m.team_a.name}</span>
                {!outright && (
                  <>
                    <span className="pb-1 text-xl italic text-muted">vs</span>
                    <span className="truncate text-right text-[clamp(30px,4.5vw,56px)] text-dim">{m.team_b.name}</span>
                  </>
                )}
              </h1>
              {!outright && (
                <p className="num m-0 mt-1 flex justify-between font-display text-lg font-semibold">
                  <span>{formatOdds(m.team_a.match_odds)}</span>
                  <span className="text-muted">{formatOdds(m.team_b.match_odds)}</span>
                </p>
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
            {subView === 'markets' ? (
              <MatchMarketPanel key={m.match_id} detail={detail} selectedSelectionId={selectedSelectionId} onSelectBet={onSelectBet} />
            ) : (
              <MatchStatsCharts detail={detail} />
            )}
          </article>
        )}
      </div>
    </div>
  );
}
