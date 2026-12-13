import type { MatchSummary } from '../../types/api';
import {
  formatOdds,
  formatPct,
  formatShortTime,
  formatSignedK,
  formatTimeVi,
  formatUntil,
  signedTextClass,
  tierTextClass,
} from '../../utils/format';
import { Button } from '../ui/Button';
import { Segmented } from '../ui/Segmented';
import { hasScore, matchStatusMeta } from './matchStatus';

export type MatchScope = 'upcoming' | 'completed';

interface MatchListSidebarProps {
  scope: MatchScope;
  matches: MatchSummary[];
  total: number;
  hasMore: boolean;
  loadingMore: boolean;
  search: string;
  hasBetsOnly: boolean;
  selectedMatchId: string | null;
  onScopeChange: (scope: MatchScope) => void;
  onSearchChange: (value: string) => void;
  onToggleHasBets: () => void;
  onLoadMore: () => void;
  onSelectMatch: (matchId: string) => void;
}

export function MatchListSidebar({
  scope,
  matches,
  total,
  hasMore,
  loadingMore,
  search,
  hasBetsOnly,
  selectedMatchId,
  onScopeChange,
  onSearchChange,
  onToggleHasBets,
  onLoadMore,
  onSelectMatch,
}: MatchListSidebarProps) {
  const isCompletedView = scope === 'completed';

  return (
    <nav aria-label="Danh sách trận">
      <div className="mb-2.5 flex items-center justify-between gap-2">
        <Segmented
          ariaLabel="Phạm vi danh sách trận"
          value={scope}
          onChange={onScopeChange}
          options={[
            { value: 'upcoming', label: 'Sắp đấu' },
            { value: 'completed', label: 'Đã xong' },
          ]}
        />
        <span className="num text-[13px] text-muted">{total} trận</span>
      </div>

      {isCompletedView && (
        <div className="mb-2.5 grid gap-1.5">
          <div className="relative">
            <label htmlFor="completed-match-search" className="sr-only">
              Tìm trận đã xong theo tên đội hoặc giải đấu
            </label>
            <input
              id="completed-match-search"
              type="search"
              value={search}
              onChange={(e) => onSearchChange(e.target.value)}
              placeholder="Tìm đội hoặc giải..."
              className="min-h-10 w-full border border-line-2 bg-panel px-3 text-[13.5px] text-fg placeholder:text-dim max-md:min-h-11"
            />
          </div>
          <div className="flex items-center justify-between gap-2">
            <button
              type="button"
              aria-pressed={hasBetsOnly}
              onClick={onToggleHasBets}
              className={`min-h-9 border px-3 text-[13px] font-semibold transition max-md:min-h-11 ${
                hasBetsOnly
                  ? 'border-cobalt bg-cobalt text-white'
                  : 'border-line-2 bg-panel text-muted hover:bg-raise hover:text-fg'
              }`}
            >
              Chỉ trận có đặt cược
            </button>
            {(search.trim() || hasBetsOnly) && (
              <button
                type="button"
                onClick={() => {
                  onSearchChange('');
                  if (hasBetsOnly) onToggleHasBets();
                }}
                className="min-h-9 px-2 text-[12.5px] text-muted hover:text-fg max-md:min-h-11"
              >
                Xóa lọc
              </button>
            )}
          </div>
        </div>
      )}

      {matches.length === 0 ? (
        <p className="m-0 bg-panel p-4 text-[13.5px] text-muted">
          {isCompletedView
            ? search.trim() || hasBetsOnly
              ? 'Không tìm thấy trận đã xong nào khớp bộ lọc.'
              : 'Chưa có trận đã xong nào trong cơ sở dữ liệu.'
            : 'Chưa có trận LoL pre-match nào. Bấm Quét ngay để đồng bộ từ Raybet.'}
        </p>
      ) : (
        <>
          <ul className="m-0 grid list-none grid-cols-1 gap-1 p-0">
            {matches.map((m) => {
              const outright = m.bo_format?.toUpperCase() === 'OUTRIGHT';
              const hasTier = m.best_tier && m.best_tier !== 'SKIP';
              const stMeta = matchStatusMeta(m.status);
              const scored = !outright && hasScore(m);
              const betCount = m.bet_count ?? 0;
              const liveBetCount = m.live_bet_count ?? 0;
              const dryRunBetCount = m.dry_run_bet_count ?? Math.max(0, betCount - liveBetCount);
              const liveProfit = m.live_bet_profit_k ?? (liveBetCount > 0 ? m.bet_profit_k ?? null : null);
              const dryProfit = m.dry_run_bet_profit_k ?? (liveBetCount === 0 ? m.bet_profit_k ?? null : null);
              const predSummary = m.prediction_summary;
              return (
                <li key={m.match_id}>
                  <button
                    type="button"
                    aria-current={m.match_id === selectedMatchId ? 'true' : undefined}
                    onClick={() => onSelectMatch(m.match_id)}
                    className="grid w-full grid-cols-1 gap-1 bg-panel px-3 py-2.5 text-left transition hover:bg-raise aria-[current=true]:bg-raise aria-[current=true]:shadow-[inset_3px_0_0_var(--color-cobalt-text)]"
                  >
                    <span className="flex justify-between gap-2 text-[12.5px] text-muted">
                      <span className="min-w-0 truncate">{m.tournament}</span>
                      <span className="num shrink-0">
                        {isCompletedView ? (
                          <span className={`font-semibold ${stMeta.cls}`}>{stMeta.label}</span>
                        ) : outright ? (
                          'Chung cuộc'
                        ) : (
                          m.bo_format
                        )}
                      </span>
                    </span>

                    {outright ? (
                      <span className="min-w-0 truncate font-display text-[17px] font-bold">{m.team_a.name}</span>
                    ) : (
                      [
                        { team: m.team_a, score: m.home_score, opp: m.away_score },
                        { team: m.team_b, score: m.away_score, opp: m.home_score },
                      ].map(({ team, score, opp }) => {
                        const wonSide = scored && score != null && opp != null && score > opp;
                        return (
                          <span key={team.name} className="flex items-baseline justify-between gap-2">
                            <span
                              className={`min-w-0 truncate font-display text-[17px] font-bold leading-tight ${
                                scored && !wonSide ? 'text-muted' : 'text-fg'
                              }`}
                            >
                              {team.name}
                            </span>
                            {scored ? (
                              <span
                                className={`num font-display text-[19px] font-extrabold ${
                                  wonSide ? 'text-pos' : 'text-dim'
                                }`}
                              >
                                {score}
                              </span>
                            ) : (
                              <span className="num font-display text-[17px] font-semibold">{formatOdds(team.match_odds)}</span>
                            )}
                          </span>
                        );
                      })
                    )}

                    <span className="num flex flex-wrap justify-between gap-x-2 text-[12.5px] text-muted">
                      <span>
                        {isCompletedView
                          ? formatTimeVi(m.start_time)
                          : `${formatShortTime(m.start_time)} · ${formatUntil(m.start_time)}`}
                      </span>
                      <span>
                        {isCompletedView ? (
                          <>
                            {betCount > 0 && (
                              <span className="font-semibold text-fg">
                                {liveBetCount > 0 && dryRunBetCount > 0 ? (
                                  <>
                                    <span className="text-live-text">LIVE</span> {liveBetCount}
                                    {liveProfit != null && (
                                      <>
                                        {' '}
                                        <b className={signedTextClass(liveProfit)}>{formatSignedK(liveProfit, 0)}</b>
                                      </>
                                    )}
                                    <span className="font-normal text-muted"> · DR {dryRunBetCount}</span>
                                    {dryProfit != null && (
                                      <>
                                        {' '}
                                        <b className={signedTextClass(dryProfit)}>{formatSignedK(dryProfit, 0)}</b>
                                      </>
                                    )}
                                  </>
                                ) : liveBetCount > 0 ? (
                                  <>
                                    <span className="text-live-text">LIVE</span> {liveBetCount} lệnh
                                    {liveProfit != null && (
                                      <>
                                        {' '}
                                        <b className={signedTextClass(liveProfit)}>{formatSignedK(liveProfit, 0)}</b>
                                      </>
                                    )}
                                  </>
                                ) : (
                                  <>
                                    {betCount} lệnh
                                    {dryProfit != null && (
                                      <>
                                        {' '}
                                        <b className={signedTextClass(dryProfit)}>{formatSignedK(dryProfit, 0)}</b>
                                      </>
                                    )}
                                  </>
                                )}
                              </span>
                            )}
                            {betCount > 0 && predSummary && predSummary.decided > 0 && ' · '}
                            {predSummary && predSummary.decided > 0 ? (
                              <span>
                                {predSummary.won}/{predSummary.decided} đúng
                              </span>
                            ) : betCount === 0 ? (
                              <span>{m.market_count} kèo</span>
                            ) : null}
                          </>
                        ) : (
                          <>
                            {m.market_count} kèo
                            {hasTier && (
                              <>
                                {' · '}
                                <b className={`font-display ${tierTextClass(m.best_tier)}`}>{m.best_tier}</b>{' '}
                                {formatPct(m.best_win_prob, 0)}
                              </>
                            )}
                            {m.is_low_data_warning && ' · dữ liệu mỏng'}
                          </>
                        )}
                      </span>
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>

          {isCompletedView && hasMore && (
            <div className="mt-2.5 grid gap-1 text-center">
              <Button size="sm" variant="outline" disabled={loadingMore} onClick={onLoadMore} className="w-full">
                {loadingMore ? 'Đang tải thêm...' : `Tải thêm (${matches.length}/${total})`}
              </Button>
            </div>
          )}
        </>
      )}
    </nav>
  );
}
