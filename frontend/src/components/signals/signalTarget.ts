import type { BetTarget, SignalItem } from '../../types/api';

export function isOutright(s: Pick<SignalItem, 'bo_format'>): boolean {
  return s.bo_format?.toUpperCase() === 'OUTRIGHT';
}

export function signalMatchLabel(s: Pick<SignalItem, 'bo_format' | 'team_a' | 'team_b'>): string {
  return isOutright(s) ? s.team_a : `${s.team_a} vs ${s.team_b}`;
}

export function roundSuffix(roundLabel: string): string {
  return roundLabel && roundLabel !== 'Toàn trận' && roundLabel !== 'Chung cuộc' ? ` · ${roundLabel}` : '';
}

export function signalToBetTarget(s: SignalItem): BetTarget {
  return {
    match_id: s.match_id,
    match_label: signalMatchLabel(s),
    tournament: s.tournament,
    round_label: s.round_label,
    market_id: s.market_id,
    market_name_vi: s.market_name_vi,
    selection_id: s.selection_id,
    selection_name_vi: s.selection_name_vi,
    decimal_odds: s.decimal_odds,
    win_prob: s.win_prob,
    ev_pct: s.ev_pct,
    kelly_stake_k: s.kelly_stake_k,
    min_stake_k: s.min_stake_k,
    max_stake_k: s.max_stake_k,
    signal_id: s.signal_id,
    tier: s.tier,
    warnings: s.warnings,
  };
}
