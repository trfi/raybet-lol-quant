import type { MatchSummary, SelectionOutcome } from '../../types/api';

export function isCompletedMatch(status: string | null | undefined): boolean {
  return Boolean(status && status !== 'pre_match');
}

export function matchStatusMeta(status: string | null | undefined): { label: string; cls: string } {
  switch (status) {
    case 'finished':
      return { label: 'Đã xong', cls: 'text-muted' };
    case 'cancelled':
      return { label: 'Đã hủy', cls: 'text-neg' };
    case 'started':
    case 'live':
      return { label: 'Đang đấu · Chờ KQ', cls: 'text-cobalt-text' };
    default:
      return { label: 'Sắp đấu', cls: 'text-muted' };
  }
}

export function outcomeMeta(outcome: SelectionOutcome | null | undefined): { label: string; cls: string } | null {
  switch (outcome) {
    case 'won':
      return { label: 'Thắng', cls: 'text-pos' };
    case 'lost':
      return { label: 'Thua', cls: 'text-neg' };
    case 'void':
      return { label: 'Hoàn', cls: 'text-muted' };
    default:
      return null;
  }
}

export function hasScore(m: Pick<MatchSummary, 'home_score' | 'away_score'>): boolean {
  return m.home_score != null && m.away_score != null;
}

export function formatRoundScores(roundScores?: Record<string, [number, number]>): string[] {
  if (!roundScores) return [];
  return Object.entries(roundScores)
    .sort(([a], [b]) => {
      const na = Number.parseInt(a.replace(/\D/g, ''), 10);
      const nb = Number.parseInt(b.replace(/\D/g, ''), 10);
      return (Number.isNaN(na) ? 99 : na) - (Number.isNaN(nb) ? 99 : nb);
    })
    .map(([key, pair]) => `V${key.replace(/^r/i, '')} ${pair[0]}-${pair[1]}`);
}

export function cleanSelectionKey(raw: string | null | undefined): string {
  return String(raw ?? '').replace(/^sel_/, '').trim();
}
