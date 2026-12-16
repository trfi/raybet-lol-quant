import { useEffect, useState } from 'react';

export type SettingsSection = 'autobet' | 'llm' | 'proxy' | 'telegram' | 'system';
export type AutoBetTab = 'overview' | 'skipped';

export type Route =
  | { page: 'signals' }
  | { page: 'matches'; matchId: string | null }
  | { page: 'autobet'; tab: AutoBetTab }
  | { page: 'ledger' }
  | { page: 'settings'; section: SettingsSection };

export const SETTINGS_SECTIONS: { id: SettingsSection; label: string }[] = [
  { id: 'autobet', label: 'Khóa vốn Auto-Bet' },
  { id: 'llm', label: 'LLM & Decision' },
  { id: 'proxy', label: 'Proxy' },
  { id: 'telegram', label: 'Telegram & phiên' },
  { id: 'system', label: 'Hệ thống' },
];

const SECTION_IDS = new Set<string>(SETTINGS_SECTIONS.map((s) => s.id));

export function parseHash(hash: string): Route {
  const parts = hash.replace(/^#\/?/, '').split('/').filter(Boolean).map(decodeURIComponent);
  switch (parts[0]) {
    case 'matches':
      return { page: 'matches', matchId: parts[1] ?? null };
    case 'autobet':
      return { page: 'autobet', tab: parts[1] === 'skipped' ? 'skipped' : 'overview' };
    case 'ledger':
      return { page: 'ledger' };
    case 'settings':
      return { page: 'settings', section: SECTION_IDS.has(parts[1]) ? (parts[1] as SettingsSection) : 'autobet' };
    default:
      return { page: 'signals' };
  }
}

export function routeHref(route: Route): string {
  switch (route.page) {
    case 'matches':
      return route.matchId ? `#/matches/${encodeURIComponent(route.matchId)}` : '#/matches';
    case 'autobet':
      return route.tab === 'skipped' ? '#/autobet/skipped' : '#/autobet';
    case 'settings':
      return `#/settings/${route.section}`;
    default:
      return `#/${route.page}`;
  }
}

export function navigate(route: Route) {
  window.location.hash = routeHref(route);
}

export function useHashRoute(): Route {
  const [route, setRoute] = useState<Route>(() => parseHash(window.location.hash));
  useEffect(() => {
    const onChange = () => setRoute(parseHash(window.location.hash));
    window.addEventListener('hashchange', onChange);
    return () => window.removeEventListener('hashchange', onChange);
  }, []);
  return route;
}
