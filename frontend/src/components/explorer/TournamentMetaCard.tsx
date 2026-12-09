import { Clock, Cpu, Flame, ShieldCheck, Swords } from 'lucide-react';
import type { ChampionPresenceItem, HistoricalStats, TeamMetrics } from '../../types/api';
import { formatPct } from '../../utils/format';

interface TournamentMetaCardProps { stats: HistoricalStats; teamAName: string; teamBName: string; }

const stageLabelVi = (stage?: string): string | null => {
  if (!stage) return null;
  const s = stage.toLowerCase();
  if (s.includes('play_in') || s.includes('play-in')) return 'Play-Ins';
  if (s.includes('early')) return 'Đầu Swiss-Bảng';
  if (s.includes('mid') || s.includes('late') || s.includes('swiss') || s.includes('group')) return 'Giữa-Cuối Giải';
  if (s.includes('knockout') || s.includes('playoff')) return 'Knockout Bo5';
  return stage;
};

const relPillClass = (v?: number | null) =>
  v == null ? 'border-slate-700 bg-slate-800/70 text-slate-300'
    : v >= 0.7 ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
      : v >= 0.45 ? 'border-amber-500/40 bg-amber-500/10 text-amber-300'
        : 'border-rose-500/40 bg-rose-500/15 text-rose-300';

const fmtNum = (v?: number | null, digits = 1, suffix = '') => (v == null || Number.isNaN(v) ? '—' : `${v.toFixed(digits)}${suffix}`);

function TeamMetaBox({ name, comp, accent }: { name: string; comp?: TeamMetrics; accent: 'sky' | 'emerald' }) {
  if (!comp) return null;
  const fatigued = comp.rest_hours != null && comp.rest_hours < 36;
  const hasObj = comp.avg_dragons_for != null || comp.avg_barons_for != null || comp.avg_towers_for != null;
  return (
    <div className="rounded-lg border border-slate-800/80 bg-[#0e1622] p-2.5 text-[11px]">
      <div className="flex flex-wrap items-center justify-between gap-1.5">
        <div className="flex items-center gap-1.5">
          <span className={`font-bold ${accent === 'sky' ? 'text-sky-300' : 'text-emerald-300'}`}>{name}</span>
          {comp.region_code && <span className="rounded border border-slate-700 bg-slate-800/90 px-1.5 py-0.5 font-mono-num text-[10px] text-slate-200">{comp.region_code}</span>}
          {comp.is_marquee_brand && <span className="rounded border border-amber-500/35 bg-amber-500/10 px-1.5 py-0.5 text-[9.5px] font-semibold text-amber-300">Brand</span>}
        </div>
        <span className="font-mono-num text-[10.5px] text-slate-400">
          {comp.patch_games_count ?? 0} ván patch{comp.in_tournament_games ? ` • ${comp.in_tournament_games} ván giải` : ''}
        </span>
      </div>
      <div className="mt-2 grid grid-cols-3 gap-1.5 font-mono-num">
        <div className="rounded bg-slate-900/80 px-2 py-1">
          <div className="font-sans text-[10px] text-slate-400">Bể Tướng</div>
          <div className="font-bold text-slate-100">{formatPct(comp.champion_pool_depth, 0)}</div>
        </div>
        <div className="rounded bg-slate-900/80 px-2 py-1">
          <div className="font-sans text-[10px] text-slate-400">Early Agency</div>
          <div className="font-bold text-cyan-300">{formatPct(comp.early_agency_score, 0)}</div>
        </div>
        <div className={`rounded px-2 py-1 ${fatigued ? 'border border-amber-500/40 bg-amber-500/15' : 'bg-slate-900/80'}`}>
          <div className="flex items-center gap-1 font-sans text-[10px] text-slate-400">
            <Clock className={`h-2.5 w-2.5 ${fatigued ? 'text-amber-300' : 'text-slate-500'}`} />Nghỉ / 72h
          </div>
          <div className={`font-bold ${fatigued ? 'text-amber-200' : 'text-slate-100'}`}>
            {comp.rest_hours != null ? `${Math.round(comp.rest_hours)}h` : '—'} / {comp.maps_played_last_72h ?? 0}v
          </div>
        </div>
      </div>
      {hasObj && (
        <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-0.5 font-mono-num text-[10px] text-slate-400">
          <span>Rồng: <strong className="text-slate-200">{fmtNum(comp.avg_dragons_for)}</strong></span>
          {comp.first_dragon_rate != null && <span>Rồng đầu: <strong className="text-slate-200">{formatPct(comp.first_dragon_rate, 0)}</strong></span>}
          <span>Baron: <strong className="text-slate-200">{fmtNum(comp.avg_barons_for, 2)}</strong></span>
          <span>Trụ: <strong className="text-slate-200">{fmtNum(comp.avg_towers_for)}</strong></span>
        </div>
      )}
      {comp.top_champions && comp.top_champions.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1">
          {comp.top_champions.slice(0, 5).map((champ) => (
            <span key={champ} className="rounded bg-slate-800/90 px-1.5 py-0.5 text-[10px] text-slate-200">{champ}</span>
          ))}
        </div>
      )}
    </div>
  );
}

function ChampionList({ title, items, mode }: { title: string; items: ChampionPresenceItem[]; mode: 'pick' | 'ban' }) {
  return (
    <div className="rounded-lg border border-slate-800/80 bg-[#0e1622] p-2.5">
      <div className="mb-1.5 flex items-center justify-between text-[11px] font-semibold text-slate-200">
        <span className="inline-flex items-center gap-1">
          {mode === 'pick' ? <Swords className="h-3 w-3 text-cyan-400" /> : <Flame className="h-3 w-3 text-rose-400" />}
          {title}
        </span>
        <span className="font-mono-num text-[10px] text-slate-500">Pick / Ban / Pres</span>
      </div>
      <div className="space-y-1">
        {items.slice(0, 5).map((c) => (
          <div key={c.champion} className="flex items-center justify-between gap-2 rounded bg-slate-900/70 px-2 py-1 text-[11px]">
            <span className="truncate font-semibold text-slate-100">{c.champion}</span>
            <div className="flex shrink-0 items-center gap-2 font-mono-num text-[10.5px]">
              <span className={mode === 'pick' ? 'font-bold text-cyan-300' : 'text-slate-400'}>P {formatPct(c.pick_rate, 0)}</span>
              <span className={mode === 'ban' ? 'font-bold text-rose-300' : 'text-slate-400'}>B {formatPct(c.ban_rate, 0)}</span>
              <span className="text-amber-300/90">Pr {formatPct(c.presence_rate, 0)}</span>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

export function TournamentMetaCard({ stats, teamAName, teamBName }: TournamentMetaCardProps) {
  const meta = stats.tournament_meta ?? null;
  const champMeta = stats.champion_meta ?? null;
  const compA = stats.team_comparison?.team_a;
  const compB = stats.team_comparison?.team_b;
  const patch = meta?.patch_version || compA?.patch_version || compB?.patch_version || '';
  const hasTeamMeta = Boolean(compA?.region_code || compB?.region_code || compA?.champion_pool_depth != null || compB?.champion_pool_depth != null || patch);
  const hasChampMeta = Boolean(champMeta && ((champMeta.top_picks?.length ?? 0) > 0 || (champMeta.top_bans?.length ?? 0) > 0));
  if (!meta && !hasTeamMeta && !hasChampMeta) return null;

  const stageVi = stageLabelVi(meta?.stage);
  const propRel = stats.prop_reliability ?? (meta?.meta_maturity != null ? stats.data_reliability * meta.meta_maturity : null);
  const eff = meta?.effective_stage_games != null && meta.effective_stage_games !== meta.games_played ? ` (${meta.effective_stage_games.toFixed(0)} eff)` : '';
  const baselines: [string, string][] = meta ? [
    ['Ván giải', `${meta.games_played ?? 0}${eff}`], ['Blue WR', formatPct(meta.blue_side_wr, 1)],
    ['TB Mạng', fmtNum(meta.avg_total_kills)], ['Thời lượng', fmtNum(meta.avg_duration_min, 1, 'p')],
    ['TB Rồng', fmtNum(meta.avg_total_dragons)], ['TB Baron', fmtNum(meta.avg_total_barons, 2)],
    ['TB Trụ', fmtNum(meta.avg_total_towers)],
  ] : [];

  return (
    <section className="space-y-3 rounded-xl border border-slate-800/90 bg-[#0b121c] p-3.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="inline-flex items-center gap-1.5 text-xs font-bold text-slate-100">
            <Cpu className="h-3.5 w-3.5 text-cyan-400" />Meta Giải Đấu &amp; Phiên Bản
          </span>
          {patch && <span className="rounded border border-cyan-500/40 bg-cyan-500/10 px-2 py-0.5 font-mono-num text-[10.5px] font-bold text-cyan-300">Patch {patch}</span>}
          {stageVi && <span className="rounded border border-slate-700 bg-slate-800/90 px-2 py-0.5 text-[10.5px] font-semibold text-slate-200">{stageVi}</span>}
          {meta?.is_fearless_draft && <span className="rounded border border-violet-500/45 bg-violet-500/15 px-2 py-0.5 text-[10.5px] font-bold text-violet-300">Fearless Draft</span>}
        </div>
        <div className="flex flex-wrap items-center gap-1.5 font-mono-num text-[10.5px]">
          <span className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 font-semibold ${relPillClass(stats.data_reliability)}`}>
            <ShieldCheck className="h-3 w-3" />Kèo chính: {Math.round(stats.data_reliability * 100)}%
          </span>
          {propRel != null && <span className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 font-semibold ${relPillClass(propRel)}`}>Độ chín Kèo phụ: {Math.round(propRel * 100)}%</span>}
        </div>
      </div>
      {baselines.length > 0 && (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7">
          {baselines.map(([label, value]) => (
            <div key={label} className="rounded-lg border border-slate-800/70 bg-[#0e1622] px-2.5 py-1.5">
              <div className="text-[10px] text-slate-400">{label}</div>
              <div className="mt-0.5 font-mono-num text-xs font-bold text-slate-100">{value}</div>
            </div>
          ))}
        </div>
      )}
      {hasTeamMeta && (
        <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
          <TeamMetaBox name={teamAName} comp={compA} accent="sky" />
          <TeamMetaBox name={teamBName} comp={compB} accent="emerald" />
        </div>
      )}
      {hasChampMeta && champMeta && (
        <div className="space-y-1.5">
          <div className="flex items-center justify-between text-[10.5px] text-slate-400">
            <span>Pick Rate vs Presence (phân biệt tướng hay Chọn và tướng OP hay bị Cấm)</span>
            <span className="font-mono-num">{champMeta.sample_games} ván{champMeta.unique_champions_picked ? ` • ${champMeta.unique_champions_picked} tướng` : ''}</span>
          </div>
          <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
            {(champMeta.top_picks?.length ?? 0) > 0 && <ChampionList title="Top Priority Picks (Chọn nhiều)" items={champMeta.top_picks} mode="pick" />}
            {(champMeta.top_bans?.length ?? 0) > 0 && <ChampionList title="Top Most-Banned OP (Cấm nhiều)" items={champMeta.top_bans} mode="ban" />}
          </div>
        </div>
      )}
    </section>
  );
}
