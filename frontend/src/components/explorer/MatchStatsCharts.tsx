import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { MatchDetailResponse } from '../../types/api';
import { formatPct, formatShortTime } from '../../utils/format';
import { TournamentMetaCard } from './TournamentMetaCard';

interface MatchStatsChartsProps {
  detail: MatchDetailResponse;
}

export function MatchStatsCharts({ detail }: MatchStatsChartsProps) {
  const { match, historical_stats: stats, odds_movement: movement } = detail;
  const teamA = match.team_a.name;
  const teamB = match.team_b.name;
  const compA = stats.team_comparison.team_a;
  const compB = stats.team_comparison.team_b;

  const tempoData = [
    { metric: 'Mạng/Ván', [teamA]: compA.avg_kills_for, [teamB]: compB.avg_kills_for },
    { metric: 'Chết/Ván', [teamA]: compA.avg_kills_against, [teamB]: compB.avg_kills_against },
    { metric: 'Trước 10p', [teamA]: compA.pre_10m_kills, [teamB]: compB.pre_10m_kills },
    { metric: 'Max Kills', [teamA]: compA.max_player_kills_avg, [teamB]: compB.max_player_kills_avg },
    { metric: 'SP Kills', [teamA]: compA.support_avg_kills, [teamB]: compB.support_avg_kills },
  ];

  const movementData = movement.map((pt) => ({
    time: formatShortTime(pt.timestamp),
    teamA: pt.team_a_odds,
    teamB: pt.team_b_odds,
  }));

  const avgKills =
    compA?.avg_total_kills != null && compB?.avg_total_kills != null
      ? `${((compA.avg_total_kills + compB.avg_total_kills) / 2).toFixed(1)} mạng`
      : '—';

  return (
    <div className="space-y-4">
      <TournamentMetaCard stats={stats} teamAName={teamA} teamBName={teamB} />
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <div className="rounded-xl border border-slate-800/90 bg-[#0b121c] p-3.5">
          <div className="mb-2 flex items-center justify-between">
            <h4 className="text-xs font-bold text-slate-200">Phân Phối Tổng Mạng Dự Kiến (Negative Binomial)</h4>
            <span className="font-mono-num text-[11px] text-slate-400">
              TB: {avgKills}
            </span>
          </div>
          <div className="h-48">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={stats.kill_distribution} margin={{ top: 8, right: 8, left: -20, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                <XAxis dataKey="bucket" stroke="#94a3b8" fontSize={11} />
                <YAxis stroke="#94a3b8" fontSize={11} unit="%" />
                <Tooltip
                  contentStyle={{ backgroundColor: '#0f172a', border: '1px solid #334155', fontSize: 12 }}
                />
                <Bar dataKey="prob_pct" name="Xác suất (%)" fill="#22d3ee" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="rounded-xl border border-slate-800/90 bg-[#0b121c] p-3.5">
          <div className="mb-2 flex items-center justify-between">
            <h4 className="text-xs font-bold text-slate-200">Nhịp Độ Giao Tranh &amp; Kèo Phụ (Team / Player)</h4>
            <span className="font-mono-num text-[11px] text-slate-400">
              Mẫu: {stats.sample_games_a} vs {stats.sample_games_b} ván
            </span>
          </div>
          <div className="h-48">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={tempoData} margin={{ top: 8, right: 8, left: -20, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                <XAxis dataKey="metric" stroke="#94a3b8" fontSize={11} />
                <YAxis stroke="#94a3b8" fontSize={11} />
                <Tooltip
                  contentStyle={{ backgroundColor: '#0f172a', border: '1px solid #334155', fontSize: 12 }}
                />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Bar dataKey={teamA} fill="#38bdf8" radius={[3, 3, 0, 0]} />
                <Bar dataKey={teamB} fill="#34d399" radius={[3, 3, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <div className="rounded-xl border border-slate-800/90 bg-[#0b121c] p-3.5">
          <h4 className="mb-2.5 text-xs font-bold text-slate-200">So Sánh Phong Độ &amp; Tỉ Lệ Thắng Đội</h4>
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-slate-800 text-[11px] text-slate-400">
                <th className="py-1.5 text-left">Chỉ Số</th>
                <th className="py-1.5 text-right text-sky-300">{teamA}</th>
                <th className="py-1.5 text-right text-emerald-300">{teamB}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 font-mono-num">
              <tr>
                <td className="py-1.5 font-sans text-slate-300">Tỉ lệ thắng 10 ván gần nhất</td>
                <td className="py-1.5 text-right">{formatPct(compA.win_rate_last_10, 0)}</td>
                <td className="py-1.5 text-right">{formatPct(compB.win_rate_last_10, 0)}</td>
              </tr>
              <tr>
                <td className="py-1.5 font-sans text-slate-300">Winrate Đội Xanh / Đội Đỏ</td>
                <td className="py-1.5 text-right">
                  {formatPct(compA.blue_side_wr, 0)} / {formatPct(compA.red_side_wr, 0)}
                </td>
                <td className="py-1.5 text-right">
                  {formatPct(compB.blue_side_wr, 0)} / {formatPct(compB.red_side_wr, 0)}
                </td>
              </tr>
              <tr>
                <td className="py-1.5 font-sans text-slate-300">Đội đầu tiên 5 / 10 mạng</td>
                <td className="py-1.5 text-right">
                  {formatPct(compA.first_to_5_kills_rate, 0)} / {formatPct(compA.first_to_10_kills_rate, 0)}
                </td>
                <td className="py-1.5 text-right">
                  {formatPct(compB.first_to_5_kills_rate, 0)} / {formatPct(compB.first_to_10_kills_rate, 0)}
                </td>
              </tr>
              <tr>
                <td className="py-1.5 font-sans text-slate-300">Thời lượng ván trung bình</td>
                <td className="py-1.5 text-right">{compA?.avg_game_duration_min != null ? `${compA.avg_game_duration_min.toFixed(1)}p` : '—'}</td>
                <td className="py-1.5 text-right">{compB?.avg_game_duration_min != null ? `${compB.avg_game_duration_min.toFixed(1)}p` : '—'}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <div className="rounded-xl border border-slate-800/90 bg-[#0b121c] p-3.5">
          <div className="mb-2 flex items-center justify-between">
            <h4 className="text-xs font-bold text-slate-200">Biến Động Odds Raybet</h4>
            <span className="text-[11px] text-slate-400">
              H2H: {teamA} {stats.h2h.team_a_wins} - {stats.h2h.team_b_wins} {teamB}
            </span>
          </div>
          {movementData.length > 0 ? (
            <div className="h-44">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={movementData} margin={{ top: 8, right: 8, left: -20, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="time" stroke="#94a3b8" fontSize={11} />
                  <YAxis stroke="#94a3b8" fontSize={11} domain={['auto', 'auto']} />
                  <Tooltip
                    contentStyle={{ backgroundColor: '#0f172a', border: '1px solid #334155', fontSize: 12 }}
                  />
                  <Legend wrapperStyle={{ fontSize: 11 }} />
                  <Line type="monotone" dataKey="teamA" name={teamA} stroke="#38bdf8" strokeWidth={2} dot={false} />
                  <Line type="monotone" dataKey="teamB" name={teamB} stroke="#34d399" strokeWidth={2} dot={false} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <div className="flex h-44 items-center justify-center text-xs text-slate-500">
              Chưa có lịch sử biến động odds cho trận này.
            </div>
          )}
        </div>
      </div>

      {stats.player_props.length > 0 && (
        <div className="rounded-xl border border-slate-800/90 bg-[#0b121c] p-3.5">
          <h4 className="mb-2 text-xs font-bold text-slate-200">Chỉ Số Tuyển Thủ (Player Props — Max Kills / Deaths / Support)</h4>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-800 text-[11px] text-slate-400">
                  <th className="py-1.5">Đội</th>
                  <th className="py-1.5">Tuyển Thủ</th>
                  <th className="py-1.5">Vị Trí</th>
                  <th className="py-1.5 text-right">Kills TB</th>
                  <th className="py-1.5 text-right">Deaths TB</th>
                  <th className="py-1.5 text-right">Tỷ Trọng Mạng</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {stats.player_props.map((p, idx) => (
                  <tr key={`${p.team}-${p.player_name}-${idx}`}>
                    <td className="py-1.5 font-semibold text-slate-300">{p.team}</td>
                    <td className="py-1.5 font-bold text-white">{p.player_name}</td>
                    <td className="py-1.5 font-mono-num text-[11px] text-cyan-300">{p.role}</td>
                    <td className="py-1.5 text-right font-mono-num text-emerald-300">{p.avg_kills.toFixed(1)}</td>
                    <td className="py-1.5 text-right font-mono-num text-rose-300">{p.avg_deaths.toFixed(1)}</td>
                    <td className="py-1.5 text-right font-mono-num text-slate-300">{p.kill_share_pct.toFixed(1)}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
