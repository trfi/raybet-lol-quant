import { useEffect, useRef } from 'react';
import type { AutoBetStatusResponse } from '../../types/api';
import { SETTINGS_SECTIONS, routeHref, type Route } from '../../routing';
import { LogOutIcon } from '../ui/icons';
import { Logo } from '../ui/Logo';
import { AutoBetSummary } from './AutoBetSummary';

interface SidebarProps {
  route: Route;
  open: boolean;
  signalCount: number | null;
  autoBetStatus: AutoBetStatusResponse | null;
  authRequired: boolean;
  onNavigate: () => void;
  onLogout: () => void;
}

const MAIN_ITEMS: { route: Route; label: string }[] = [
  { route: { page: 'signals' }, label: 'Signals' },
  { route: { page: 'matches', matchId: null }, label: 'Trận đấu' },
  { route: { page: 'autobet' }, label: 'Auto-Bet' },
  { route: { page: 'ledger' }, label: 'Ledger' },
];

const itemCls =
  'flex min-h-[42px] items-center max-lg:min-h-11 justify-between px-4 font-display text-[17px] font-semibold text-muted no-underline transition hover:bg-panel hover:text-fg aria-[current=page]:bg-[linear-gradient(90deg,rgb(0_71_171/0.5),transparent_80%)] aria-[current=page]:text-fg';

export function Sidebar({ route, open, signalCount, autoBetStatus, authRequired, onNavigate, onLogout }: SidebarProps) {
  const asideRef = useRef<HTMLElement>(null);

  useEffect(() => {
    if (!open) return;
    const nav = asideRef.current;
    (nav?.querySelector<HTMLElement>('a[aria-current="page"]') ?? nav?.querySelector<HTMLElement>('a'))?.focus();
  }, [open]);

  return (
    <aside
      ref={asideRef}
      id="app-nav"
      aria-label="Điều hướng chính"
      className={`flex w-[224px] shrink-0 flex-col gap-5 overflow-y-auto border-r border-line bg-bg py-4 max-lg:fixed max-lg:inset-y-0 max-lg:left-0 max-lg:z-50 max-lg:w-[min(86vw,300px)] max-lg:transition-transform lg:h-screen lg:sticky lg:top-0 ${
        open ? 'max-lg:translate-x-0' : 'max-lg:invisible max-lg:-translate-x-full'
      }`}
    >
      <a href="#/signals" onClick={onNavigate} className="flex min-h-11 items-center px-4 text-fg no-underline" aria-label="Raybet Quant Desk, về Signals">
        <Logo />
      </a>
      <nav aria-label="Màn hình">
        <ul className="m-0 list-none p-0">
          {MAIN_ITEMS.map((item) => (
            <li key={item.route.page}>
              <a
                href={routeHref(item.route)}
                onClick={onNavigate}
                aria-current={route.page === item.route.page ? 'page' : undefined}
                className={itemCls}
              >
                {item.label}
                {item.route.page === 'signals' && signalCount !== null && (
                  <span className="num font-display text-base">{signalCount}</span>
                )}
              </a>
            </li>
          ))}
          <li>
            <a
              href="#/settings/autobet"
              onClick={onNavigate}
              aria-current={route.page === 'settings' ? 'page' : undefined}
              className={itemCls}
            >
              Settings
            </a>
            <ul className="m-0 list-none p-0">
              {SETTINGS_SECTIONS.map((s) => {
                const active = route.page === 'settings' && route.section === s.id;
                return (
                  <li key={s.id}>
                    <a
                      href={routeHref({ page: 'settings', section: s.id })}
                      onClick={onNavigate}
                      aria-current={active ? 'location' : undefined}
                      className="flex min-h-[34px] items-center pl-7 pr-4 text-[13.5px] text-muted no-underline transition hover:text-fg aria-[current=location]:text-fg aria-[current=location]:underline aria-[current=location]:decoration-cobalt-text aria-[current=location]:decoration-2 aria-[current=location]:underline-offset-4 max-lg:min-h-11"
                    >
                      {s.label}
                    </a>
                  </li>
                );
              })}
            </ul>
          </li>
        </ul>
      </nav>
      <div className="mt-auto grid gap-3">
        <AutoBetSummary status={autoBetStatus} />
        {authRequired && (
          <button
            type="button"
            onClick={onLogout}
            className="mx-3 flex min-h-11 items-center gap-2 px-1 text-[14px] text-muted transition hover:text-fg md:hidden"
          >
            <LogOutIcon size={16} />
            Đăng xuất
          </button>
        )}
      </div>
    </aside>
  );
}
