import { useEffect, useState } from 'react';
import { AlertTriangle, BarChart3, Layers, RefreshCw } from 'lucide-react';
import { api } from '../../api/client';
import type { BetTarget, MatchDetailResponse, MatchSummary } from '../../types/api';
import { formatTimeVi } from '../../utils/format';
import { MatchListSidebar } from './MatchListSidebar';
import { MatchMarketPanel } from './MatchMarketPanel';
import { MatchStatsCharts } from './MatchStatsCharts';

interface MatchExplorerTabProps {
  initialMatchId: string | null;
  refreshTick: number;
  onSelectBet: (target: BetTarget) => void;
}

export function MatchExplorerTab({ initialMatchId, refreshTick, onSelectBet }: MatchExplorerTabProps) {
  const [matches, setMatches] = useState<MatchSummary[]>([]);
  const [selectedMatchId, setSelectedMatchId] = useState<string | null>(initialMatchId);
  const [detail, setDetail] = useState<MatchDetailResponse | null>(null);
  const [subView, setSubView] = useState<'markets' | 'stats'>('markets');
  const [loadingList, setLoadingList] = useState(true);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (initialMatchId) setSelectedMatchId(initialMatchId);
  }, [initialMatchId]);

  useEffect(() => {
    let active = true;
    setLoadingList(true);
    api
      .getMatches()
      .then((res) => {
        if (!active) return;
        setMatches(res.items);
        setSelectedMatchId((prev) => {
          if (prev && res.items.some((m) => m.match_id === prev)) return prev;
          return res.items[0]?.match_id ?? null;
        });
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : 'Không thể tải danh sách trận đấu');
      })
      .finally(() => {
        if (active) setLoadingList(false);
      });
    return () => {
      active = false;
    };
  }, [refreshTick]);

  useEffect(() => {
    if (!selectedMatchId) {
      setDetail(null);
      return;
    }
    let active = true;
    setLoadingDetail(true);
    setError(null);
    api
      .getMatchDetail(selectedMatchId)
      .then((res) => {
        if (active) setDetail(res);
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : 'Không thể tải chi tiết trận đấu');
      })
      .finally(() => {
        if (active) setLoadingDetail(false);
      });
    return () => {
      active = false;
    };
  }, [selectedMatchId, refreshTick]);

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-[310px_1fr]">
      <div>
        {loadingList ? (
          <div className="flex items-center justify-center gap-2 rounded-xl border border-slate-800 bg-[#0e1622] py-10 text-xs text-slate-400">
            <RefreshCw className="h-4 w-4 animate-spin text-cyan-400" />
            <span>Đang tải trận LOL...</span>
          </div>
        ) : (
          <MatchListSidebar
            matches={matches}
            selectedMatchId={selectedMatchId}
            onSelectMatch={(id) => setSelectedMatchId(id)}
          />
        )}
      </div>

      <div className="min-w-0 space-y-4">
        {error && (
          <div className="rounded-xl border border-rose-500/40 bg-rose-950/30 p-3 text-xs text-rose-200">{error}</div>
        )}

        {loadingDetail ? (
          <div className="flex items-center justify-center gap-2 rounded-xl border border-slate-800 bg-[#0e1622] py-20 text-sm text-slate-400">
            <RefreshCw className="h-4 w-4 animate-spin text-cyan-400" />
            <span>Đang tải toàn bộ kèo &amp; dữ liệu lịch sử...</span>
          </div>
        ) : !detail ? (
          <div className="rounded-xl border border-slate-800 bg-[#0e1622] p-12 text-center text-xs text-slate-400">
            Chọn một trận đấu bên trái để xem tất cả vòng đấu (Toàn trận, R1..R5) và biểu đồ phân tích.
          </div>
        ) : (
          <>
            <div className="rounded-xl border border-slate-800/90 bg-[#0e1622] p-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <div className="flex items-center gap-2 text-xs text-slate-400">
                    <span className="font-semibold text-cyan-300">{detail.match.tournament}</span>
                    <span>•</span>
                    {detail.match.bo_format?.toUpperCase() === 'OUTRIGHT' ? (
                      <span className="rounded border border-violet-500/45 bg-violet-500/15 px-1.5 py-0.5 font-mono-num text-[10px] font-bold text-violet-300">
                        OUTRIGHT • CHUNG CUỘC
                      </span>
                    ) : (
                      <span className="font-mono-num">{detail.match.bo_format}</span>
                    )}
                    <span>•</span>
                    <span className="font-mono-num">{formatTimeVi(detail.match.start_time)}</span>
                  </div>
                  <h2 className="mt-1 text-lg font-black text-white">
                    {detail.match.bo_format?.toUpperCase() === 'OUTRIGHT' ? (
                      detail.match.team_a.name
                    ) : (
                      <>
                        {detail.match.team_a.name}{' '}
                        <span className="px-1.5 text-sm font-normal text-slate-500">VS</span>{' '}
                        {detail.match.team_b.name}
                      </>
                    )}
                  </h2>
                </div>

                <div className="flex rounded-lg border border-slate-800 bg-slate-950 p-1 text-xs">
                  <button
                    type="button"
                    onClick={() => setSubView('markets')}
                    className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 font-semibold transition ${
                      subView === 'markets' ? 'bg-cyan-500 text-slate-950' : 'text-slate-400 hover:text-white'
                    }`}
                  >
                    <Layers className="h-3.5 w-3.5" />
                    <span>Toàn Bộ Kèo ({detail.match.market_count})</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setSubView('stats')}
                    className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 font-semibold transition ${
                      subView === 'stats' ? 'bg-cyan-500 text-slate-950' : 'text-slate-400 hover:text-white'
                    }`}
                  >
                    <BarChart3 className="h-3.5 w-3.5" />
                    <span>Thống Kê &amp; Biểu Đồ</span>
                  </button>
                </div>
              </div>

              {(detail.match.is_low_data_warning || detail.historical_stats.warnings.length > 0) && (
                <div className="mt-3 flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 p-2.5 text-xs text-amber-200">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                  <div>
                    <div className="font-semibold">
                      Cảnh báo độ tin cậy dữ liệu ({Math.round(detail.historical_stats.data_reliability * 100)}%)
                    </div>
                    <p className="mt-0.5 text-[11px] text-amber-200/85">
                      {detail.historical_stats.warnings.join(' • ') ||
                        'Đội tuyển có ít dữ liệu lịch sử chuyên nghiệp; mô hình đã tự động co xác suất về sát odds khử biên của Raybet.'}
                    </p>
                  </div>
                </div>
              )}
            </div>

            <div className="rounded-xl border border-slate-800/90 bg-[#0e1622] p-4">
              {subView === 'markets' ? (
                <MatchMarketPanel key={detail.match.match_id} detail={detail} onSelectBet={onSelectBet} />
              ) : (
                <MatchStatsCharts detail={detail} />
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
