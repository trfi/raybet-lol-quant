import type { MatchSummary } from '../../types/api';
import { formatOdds, formatPct, formatShortTime, formatUntil, tierTextClass } from '../../utils/format';

interface MatchListSidebarProps {
  matches: MatchSummary[];
  selectedMatchId: string | null;
  onSelectMatch: (matchId: string) => void;
}

export function MatchListSidebar({ matches, selectedMatchId, onSelectMatch }: MatchListSidebarProps) {
  return (
    <nav aria-label="Danh sách trận">
      <h2 className="m-0 mb-2 font-display text-lg font-bold">
        Trận sắp đấu <span className="num text-muted">({matches.length})</span>
      </h2>
      {matches.length === 0 ? (
        <p className="m-0 bg-panel p-4 text-[13.5px] text-muted">Chưa có trận LoL pre-match nào. Bấm Quét ngay để đồng bộ từ Raybet.</p>
      ) : (
        <ul className="m-0 grid list-none grid-cols-1 gap-1 p-0">
          {matches.map((m) => {
            const outright = m.bo_format?.toUpperCase() === 'OUTRIGHT';
            const hasTier = m.best_tier && m.best_tier !== 'SKIP';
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
                    <span className="num shrink-0">{outright ? 'Chung cuộc' : m.bo_format}</span>
                  </span>
                  {outright ? (
                    <span className="min-w-0 truncate font-display text-[17px] font-bold">{m.team_a.name}</span>
                  ) : (
                    [m.team_a, m.team_b].map((t) => (
                      <span key={t.name} className="flex items-baseline justify-between gap-2">
                        <span className="min-w-0 truncate font-display text-[17px] font-bold leading-tight">{t.name}</span>
                        <span className="num font-display text-[17px] font-semibold">{formatOdds(t.match_odds)}</span>
                      </span>
                    ))
                  )}
                  <span className="num flex flex-wrap justify-between gap-x-2 text-[12.5px] text-muted">
                    <span>
                      {formatShortTime(m.start_time)} · {formatUntil(m.start_time)}
                    </span>
                    <span>
                      {m.market_count} kèo
                      {hasTier && (
                        <>
                          {' · '}
                          <b className={`font-display ${tierTextClass(m.best_tier)}`}>{m.best_tier}</b> {formatPct(m.best_win_prob, 0)}
                        </>
                      )}
                      {m.is_low_data_warning && ' · dữ liệu mỏng'}
                    </span>
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </nav>
  );
}
