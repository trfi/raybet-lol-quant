import type { ChampionPresenceItem, HistoricalStats, TeamMetrics } from '../../types/api';
import { formatPct } from '../../utils/format';

interface TournamentMetaCardProps {
  stats: HistoricalStats;
  teamAName: string;
  teamBName: string;
}

const stageLabelVi = (stage?: string): string | null => {
  if (!stage) return null;
  const s = stage.toLowerCase();
  if (s.includes('play_in') || s.includes('play-in')) return 'Play-in';
  if (s.includes('early')) return 'Đầu vòng bảng';
  if (s.includes('mid') || s.includes('late') || s.includes('swiss') || s.includes('group')) return 'Giữa và cuối giải';
  if (s.includes('knockout') || s.includes('playoff')) return 'Knockout Bo5';
  return stage;
};

const relClass = (v?: number | null) => (v == null ? 'text-muted' : v < 0.45 ? 'text-neg' : v >= 0.72 ? 'text-pos' : 'text-fg');
const fmtNum = (v?: number | null, digits = 1, suffix = '') => (v == null || Number.isNaN(v) ? 'N/A' : `${v.toFixed(digits)}${suffix}`);

function TeamMeta({ name, comp, primary }: { name: string; comp?: TeamMetrics; primary: boolean }) {
  if (!comp) return null;
  const fatigued = comp.rest_hours != null && comp.rest_hours < 36;
  const hasObj = comp.avg_dragons_for != null || comp.avg_barons_for != null || comp.avg_towers_for != null;
  const cells: [string, string, boolean][] = [
    ['Bể tướng', formatPct(comp.champion_pool_depth, 0), false],
    ['Early agency', formatPct(comp.early_agency_score, 0), false],
    ['Nghỉ / ván 72h', `${comp.rest_hours != null ? `${Math.round(comp.rest_hours)}h` : 'N/A'} / ${comp.maps_played_last_72h ?? 0}`, fatigued],
  ];
  return (
    <div className="bg-raise p-3 text-[13.5px]">
      <div className="flex flex-wrap items-baseline justify-between gap-x-2">
        <b className={`font-display text-[17px] ${primary ? 'text-cobalt-text' : 'text-fg'}`}>
          {name}
          {comp.region_code && <span className="ml-1.5 font-normal text-muted">{comp.region_code}</span>}
          {comp.is_marquee_brand && <span className="ml-1.5 font-normal text-muted">· brand lớn</span>}
        </b>
        <span className="num text-[12.5px] text-muted">
          {comp.patch_games_count ?? 0} ván patch{comp.in_tournament_games ? ` · ${comp.in_tournament_games} ván giải` : ''}
        </span>
      </div>
      <dl className="m-0 mt-2 grid grid-cols-3 gap-2">
        {cells.map(([k, v, warn]) => (
          <div key={k}>
            <dt className="text-[12.5px] text-muted">{k}</dt>
            <dd className={`num m-0 font-display text-[17px] font-bold ${warn ? 'text-neg' : ''}`}>{v}</dd>
          </div>
        ))}
      </dl>
      {fatigued && <p className="m-0 mt-1 text-[12.5px] text-neg">Nghỉ dưới 36 giờ, có thể mệt.</p>}
      {hasObj && (
        <p className="num m-0 mt-2 text-[12.5px] text-muted">
          Rồng {fmtNum(comp.avg_dragons_for)}
          {comp.first_dragon_rate != null && ` · rồng đầu ${formatPct(comp.first_dragon_rate, 0)}`} · Baron {fmtNum(comp.avg_barons_for, 2)} · Trụ{' '}
          {fmtNum(comp.avg_towers_for)}
        </p>
      )}
      {comp.top_champions && comp.top_champions.length > 0 && (
        <p className="m-0 mt-1 text-[12.5px] text-muted">Tướng hay dùng: {comp.top_champions.slice(0, 5).join(', ')}</p>
      )}
    </div>
  );
}

function ChampionList({ title, items, mode }: { title: string; items: ChampionPresenceItem[]; mode: 'pick' | 'ban' }) {
  return (
    <div className="bg-raise p-3">
      <h4 className="m-0 mb-1.5 font-display text-base font-bold">{title}</h4>
      <table className="w-full text-[13.5px]">
        <thead className="sr-only">
          <tr>
            <th>Tướng</th>
            <th>Pick</th>
            <th>Ban</th>
            <th>Presence</th>
          </tr>
        </thead>
        <tbody>
          {items.slice(0, 5).map((c) => (
            <tr key={c.champion} className="border-t border-line first:border-t-0">
              <td className="py-1 font-semibold">{c.champion}</td>
              <td className={`num py-1 text-right ${mode === 'pick' ? 'text-fg' : 'text-muted'}`}>P {formatPct(c.pick_rate, 0)}</td>
              <td className={`num py-1 text-right ${mode === 'ban' ? 'text-fg' : 'text-muted'}`}>B {formatPct(c.ban_rate, 0)}</td>
              <td className="num py-1 text-right text-muted">Pr {formatPct(c.presence_rate, 0)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function TournamentMetaCard({ stats, teamAName, teamBName }: TournamentMetaCardProps) {
  const meta = stats.tournament_meta ?? null;
  const champMeta = stats.champion_meta ?? null;
  const compA = stats.team_comparison?.team_a;
  const compB = stats.team_comparison?.team_b;
  const patch = meta?.patch_version || compA?.patch_version || compB?.patch_version || '';
  const hasTeamMeta = Boolean(
    compA?.region_code || compB?.region_code || compA?.champion_pool_depth != null || compB?.champion_pool_depth != null || patch,
  );
  const hasChampMeta = Boolean(champMeta && ((champMeta.top_picks?.length ?? 0) > 0 || (champMeta.top_bans?.length ?? 0) > 0));
  if (!meta && !hasTeamMeta && !hasChampMeta) return null;

  const stageVi = stageLabelVi(meta?.stage);
  const propRel = stats.prop_reliability ?? (meta?.meta_maturity != null ? stats.data_reliability * meta.meta_maturity : null);
  const eff =
    meta?.effective_stage_games != null && meta.effective_stage_games !== meta.games_played ? ` (${meta.effective_stage_games.toFixed(0)} eff)` : '';
  const baselines: [string, string][] = meta
    ? [
        ['Ván giải', `${meta.games_played ?? 0}${eff}`],
        ['Blue WR', formatPct(meta.blue_side_wr, 1)],
        ['Mạng TB', fmtNum(meta.avg_total_kills)],
        ['Thời lượng', fmtNum(meta.avg_duration_min, 1, 'p')],
        ['Rồng TB', fmtNum(meta.avg_total_dragons)],
        ['Baron TB', fmtNum(meta.avg_total_barons, 2)],
        ['Trụ TB', fmtNum(meta.avg_total_towers)],
      ]
    : [];
  const tags = [patch && `Patch ${patch}`, stageVi, meta?.is_fearless_draft && 'Fearless Draft'].filter(Boolean).join(' · ');

  return (
    <section aria-labelledby="meta-h" className="bg-panel p-4 max-md:p-3">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h3 id="meta-h" className="m-0 font-display text-lg font-bold">
          Meta giải đấu
          {tags && <span className="ml-2 text-[13.5px] font-normal text-muted">{tags}</span>}
        </h3>
        <p className="num m-0 text-[13px] text-muted">
          Tin cậy kèo chính <b className={relClass(stats.data_reliability)}>{Math.round(stats.data_reliability * 100)}%</b>
          {propRel != null && (
            <>
              {' · '}kèo phụ <b className={relClass(propRel)}>{Math.round(propRel * 100)}%</b>
            </>
          )}
        </p>
      </div>
      {baselines.length > 0 && (
        <dl className="m-0 mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">
          {baselines.map(([label, value]) => (
            <div key={label}>
              <dt className="text-[12.5px] text-muted">{label}</dt>
              <dd className="num m-0 font-display text-lg font-bold">{value}</dd>
            </div>
          ))}
        </dl>
      )}
      {hasTeamMeta && (
        <div className="mt-3 grid grid-cols-1 gap-2 md:grid-cols-2">
          <TeamMeta name={teamAName} comp={compA} primary />
          <TeamMeta name={teamBName} comp={compB} primary={false} />
        </div>
      )}
      {hasChampMeta && champMeta && (
        <div className="mt-3">
          <p className="num m-0 mb-1.5 text-[12.5px] text-muted">
            Pick rate so với presence, tách tướng hay chọn và tướng hay bị cấm · {champMeta.sample_games} ván
            {champMeta.unique_champions_picked ? ` · ${champMeta.unique_champions_picked} tướng` : ''}
          </p>
          <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
            {(champMeta.top_picks?.length ?? 0) > 0 && <ChampionList title="Chọn nhiều nhất" items={champMeta.top_picks} mode="pick" />}
            {(champMeta.top_bans?.length ?? 0) > 0 && <ChampionList title="Cấm nhiều nhất" items={champMeta.top_bans} mode="ban" />}
          </div>
        </div>
      )}
    </section>
  );
}
