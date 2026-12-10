import type { ReactNode } from 'react';
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import type { MatchDetailResponse } from '../../types/api';
import { formatPct, formatShortTime } from '../../utils/format';
import { CHART, chartAxis, chartLegend, chartTooltip } from '../charts/chartTheme';
import { TournamentMetaCard } from './TournamentMetaCard';

interface MatchStatsChartsProps {
  detail: MatchDetailResponse;
}

function Block({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section className="bg-panel p-4 max-md:p-3">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-3">
        <h3 className="m-0 font-display text-lg font-bold">{title}</h3>
        {aside && <span className="num text-[12.5px] text-muted">{aside}</span>}
      </div>
      {children}
    </section>
  );
}

const minutes = (v: number | null | undefined) => (v != null ? `${v.toFixed(1)}p` : 'N/A');
const th = 'py-2 font-normal text-muted';
const td = 'num py-2 text-right';

export function MatchStatsCharts({ detail }: MatchStatsChartsProps) {
  const { match, historical_stats: stats, odds_movement: movement } = detail;
  const teamA = match.team_a.name;
  const teamB = match.team_b.name;
  const compA = stats.team_comparison.team_a;
  const compB = stats.team_comparison.team_b;

  const tempoData = [
    { metric: 'Mạng/ván', [teamA]: compA.avg_kills_for, [teamB]: compB.avg_kills_for },
    { metric: 'Chết/ván', [teamA]: compA.avg_kills_against, [teamB]: compB.avg_kills_against },
    { metric: 'Trước 10p', [teamA]: compA.pre_10m_kills, [teamB]: compB.pre_10m_kills },
    { metric: 'Max kills', [teamA]: compA.max_player_kills_avg, [teamB]: compB.max_player_kills_avg },
    { metric: 'SP kills', [teamA]: compA.support_avg_kills, [teamB]: compB.support_avg_kills },
  ];
  const movementData = movement
    .filter((pt) => pt.team_a_odds != null || pt.team_b_odds != null)
    .map((pt) => ({ time: formatShortTime(pt.timestamp), teamA: pt.team_a_odds, teamB: pt.team_b_odds }));
  const avgKills =
    compA?.avg_total_kills != null && compB?.avg_total_kills != null
      ? `${((compA.avg_total_kills + compB.avg_total_kills) / 2).toFixed(1)} mạng`
      : 'N/A';

  const formRows: [string, string, string][] = [
    ['Win 10 ván gần nhất', formatPct(compA.win_rate_last_10, 0), formatPct(compB.win_rate_last_10, 0)],
    [
      'Win phe xanh / đỏ',
      `${formatPct(compA.blue_side_wr, 0)} / ${formatPct(compA.red_side_wr, 0)}`,
      `${formatPct(compB.blue_side_wr, 0)} / ${formatPct(compB.red_side_wr, 0)}`,
    ],
    [
      'Đầu tiên 5 / 10 mạng',
      `${formatPct(compA.first_to_5_kills_rate, 0)} / ${formatPct(compA.first_to_10_kills_rate, 0)}`,
      `${formatPct(compB.first_to_5_kills_rate, 0)} / ${formatPct(compB.first_to_10_kills_rate, 0)}`,
    ],
    ['Thời lượng ván TB', minutes(compA?.avg_game_duration_min), minutes(compB?.avg_game_duration_min)],
  ];

  return (
    <div className="grid grid-cols-1 gap-3">
      <TournamentMetaCard stats={stats} teamAName={teamA} teamBName={teamB} />

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
        <Block title="Phân phối tổng mạng (Negative Binomial)" aside={`TB ${avgKills}`}>
          <div className="h-52">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={stats.kill_distribution} margin={{ top: 4, right: 4, left: -18, bottom: 0 }}>
                <CartesianGrid stroke={CHART.grid} vertical={false} />
                <XAxis dataKey="bucket" {...chartAxis} />
                <YAxis {...chartAxis} unit="%" />
                <Tooltip {...chartTooltip} />
                <Bar dataKey="prob_pct" name="Xác suất (%)" fill={CHART.primary} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Block>

        <Block title="Nhịp giao tranh và kèo phụ" aside={`Mẫu ${stats.sample_games_a} vs ${stats.sample_games_b} ván`}>
          <div className="h-52">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={tempoData} margin={{ top: 4, right: 4, left: -18, bottom: 0 }}>
                <CartesianGrid stroke={CHART.grid} vertical={false} />
                <XAxis dataKey="metric" {...chartAxis} />
                <YAxis {...chartAxis} />
                <Tooltip {...chartTooltip} />
                <Legend {...chartLegend} />
                <Bar dataKey={teamA} fill={CHART.primary} />
                <Bar dataKey={teamB} fill={CHART.secondary} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Block>
      </div>

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
        <Block title="Phong độ hai đội">
          <table className="w-full text-[14px]">
            <thead>
              <tr className="border-b border-line-2">
                <th className={`${th} text-left`}>Chỉ số</th>
                <th className={`${th} text-right text-cobalt-text`}>{teamA}</th>
                <th className={`${th} text-right text-fg`}>{teamB}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {formRows.map(([label, a, b]) => (
                <tr key={label}>
                  <td className="py-2 text-muted">{label}</td>
                  <td className={td}>{a}</td>
                  <td className={td}>{b}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Block>

        <Block title="Biến động odds Raybet" aside={`H2H ${stats.h2h.team_a_wins} - ${stats.h2h.team_b_wins}`}>
          {movementData.length > 0 ? (
            <div className="h-48">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={movementData} margin={{ top: 4, right: 4, left: -18, bottom: 0 }}>
                  <CartesianGrid stroke={CHART.grid} vertical={false} />
                  <XAxis dataKey="time" {...chartAxis} />
                  <YAxis {...chartAxis} domain={['auto', 'auto']} />
                  <Tooltip {...chartTooltip} />
                  <Legend {...chartLegend} />
                  <Line type="monotone" dataKey="teamA" name={teamA} stroke={CHART.primary} strokeWidth={2} dot={{ r: 2.5 }} connectNulls />
                  <Line type="monotone" dataKey="teamB" name={teamB} stroke={CHART.secondary} strokeWidth={2} dot={{ r: 2.5 }} connectNulls />
                </LineChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <p className="m-0 text-[13.5px] text-muted">Chưa có lịch sử biến động odds cho trận này.</p>
          )}
        </Block>
      </div>

      {stats.player_props.length > 0 && (
        <Block title="Tuyển thủ (max kills, deaths, support)">
          <div className="overflow-x-auto">
            <table className="w-full min-w-[520px] text-left text-[14px]">
              <thead>
                <tr className="border-b border-line-2">
                  <th className={th}>Đội</th>
                  <th className={th}>Tuyển thủ</th>
                  <th className={th}>Vị trí</th>
                  <th className={`${th} text-right`}>Kills TB</th>
                  <th className={`${th} text-right`}>Deaths TB</th>
                  <th className={`${th} text-right`}>Tỷ trọng mạng</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {stats.player_props.map((p, idx) => (
                  <tr key={`${p.team}-${p.player_name}-${idx}`}>
                    <td className="py-2 text-muted">{p.team}</td>
                    <td className="py-2 font-semibold">{p.player_name}</td>
                    <td className="py-2 text-muted">{p.role}</td>
                    <td className={td}>{p.avg_kills.toFixed(1)}</td>
                    <td className={td}>{p.avg_deaths.toFixed(1)}</td>
                    <td className={td}>{p.kill_share_pct.toFixed(1)}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Block>
      )}
    </div>
  );
}
