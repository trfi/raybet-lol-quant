import { AlertTriangle, Clock, Layers } from 'lucide-react';
import type { MatchSummary } from '../../types/api';
import { formatOdds, formatPct, formatTimeVi, tierBadgeClass } from '../../utils/format';

interface MatchListSidebarProps {
  matches: MatchSummary[];
  selectedMatchId: string | null;
  onSelectMatch: (matchId: string) => void;
}

export function MatchListSidebar({ matches, selectedMatchId, onSelectMatch }: MatchListSidebarProps) {
  return (
    <aside className="space-y-2">
      <div className="flex items-center justify-between px-1">
        <h3 className="text-xs font-bold uppercase tracking-wider text-slate-400">
          Trận LOL Trước Trận ({matches.length})
        </h3>
      </div>

      {matches.length === 0 ? (
        <div className="rounded-xl border border-slate-800 bg-[#0e1622] p-5 text-center text-xs text-slate-400">
          Chưa có trận LOL pre-match nào. Bấm &quot;Quét &amp; Phân Tích Ngay&quot; để đồng bộ từ Raybet.
        </div>
      ) : (
        <div className="space-y-2">
          {matches.map((m) => {
            const active = m.match_id === selectedMatchId;
            const isOutright = m.bo_format?.toUpperCase() === 'OUTRIGHT';
            return (
              <button
                key={m.match_id}
                type="button"
                onClick={() => onSelectMatch(m.match_id)}
                className={`w-full rounded-xl border p-3 text-left transition ${
                  active
                    ? 'border-cyan-400/70 bg-[#122031] shadow-md shadow-cyan-950/40'
                    : 'border-slate-800/90 bg-[#0e1622] hover:border-slate-700 hover:bg-[#111b2a]'
                }`}
              >
                <div className="flex items-center justify-between gap-2 text-[11px] text-slate-400">
                  <span className="truncate font-medium text-slate-300">{m.tournament}</span>
                  <span
                    className={`shrink-0 rounded px-1.5 py-0.5 font-mono-num text-[10px] ${
                      isOutright
                        ? 'border border-violet-500/45 bg-violet-500/15 font-bold text-violet-300'
                        : 'bg-slate-800 text-cyan-300'
                    }`}
                  >
                    {isOutright ? 'CHUNG CUỘC' : m.bo_format}
                  </span>
                </div>

                {isOutright ? (
                  <div className="mt-2 space-y-0.5">
                    <div className="truncate text-xs font-bold text-slate-100">{m.team_a.name}</div>
                    <div className="text-[10.5px] text-violet-300/80">Kèo Chung cuộc / Đặc biệt giải đấu</div>
                  </div>
                ) : (
                  <div className="mt-2 space-y-1.5">
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <span className="truncate font-bold text-slate-100">{m.team_a.name}</span>
                      <span className="font-mono-num font-bold text-cyan-300">{formatOdds(m.team_a.match_odds)}</span>
                    </div>
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <span className="truncate font-bold text-slate-100">{m.team_b.name}</span>
                      <span className="font-mono-num font-bold text-cyan-300">{formatOdds(m.team_b.match_odds)}</span>
                    </div>
                  </div>
                )}

                <div className="mt-2.5 flex flex-wrap items-center justify-between gap-1.5 border-t border-slate-800/80 pt-2 text-[11px]">
                  <span className="inline-flex items-center gap-1 font-mono-num text-slate-400">
                    <Clock className="h-3 w-3" />
                    {formatTimeVi(m.start_time)}
                  </span>
                  <div className="flex items-center gap-1.5">
                    <span className="inline-flex items-center gap-1 text-slate-400">
                      <Layers className="h-3 w-3" />+{m.market_count}
                    </span>
                    {m.best_tier && m.best_tier !== 'SKIP' && (
                      <span
                        className={`rounded border px-1.5 py-0.5 text-[10px] font-bold ${tierBadgeClass(m.best_tier)}`}
                      >
                        {m.best_tier} • {formatPct(m.best_win_prob, 0)}
                      </span>
                    )}
                    {m.is_low_data_warning && (
                      <span title="Dữ liệu lịch sử mỏng (Showmatch / giải mới)" className="text-amber-400">
                        <AlertTriangle className="h-3.5 w-3.5" />
                      </span>
                    )}
                  </div>
                </div>
              </button>
            );
          })}
        </div>
      )}
    </aside>
  );
}
