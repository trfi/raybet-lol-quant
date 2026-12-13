import { useEffect, useRef, useState, type ComponentType, type MouseEvent } from 'react';
import type { AutoBetStatusResponse } from '../../types/api';
import { SETTINGS_SECTIONS, routeHref, type Route } from '../../routing';
import { autoBetState } from '../autobet/autoBetState';
import {
  AutoBetIcon,
  ChevronDownIcon,
  LedgerIcon,
  LogOutIcon,
  MatchesIcon,
  SettingsIcon,
  SidebarCollapseIcon,
  SidebarExpandIcon,
  SignalsIcon,
} from '../ui/icons';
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

type Icon = ComponentType<{ size?: number }>;

const MAIN_ITEMS: { href: string; page: Route['page']; label: string; icon: Icon }[] = [
  { href: routeHref({ page: 'signals' }), page: 'signals', label: 'Tín hiệu', icon: SignalsIcon },
  { href: routeHref({ page: 'matches', matchId: null }), page: 'matches', label: 'Trận đấu', icon: MatchesIcon },
  { href: routeHref({ page: 'autobet', tab: 'overview' }), page: 'autobet', label: 'Auto-Bet', icon: AutoBetIcon },
  { href: routeHref({ page: 'ledger' }), page: 'ledger', label: 'Sổ lệnh', icon: LedgerIcon },
  { href: routeHref({ page: 'settings', section: 'autobet' }), page: 'settings', label: 'Cài đặt', icon: SettingsIcon },
];

const COLLAPSED_KEY = 'raybet_nav_collapsed';
const SETTINGS_OPEN_KEY = 'raybet_nav_settings_open';
const SHORTCUT_LABEL = /Mac|iPhone|iPad/.test(navigator.userAgent) ? '⌘B' : 'Ctrl+B';

const itemCls =
  'group relative flex min-h-[42px] items-center gap-3 pl-[19px] pr-4 font-display text-[17px] font-semibold text-muted no-underline transition hover:bg-panel hover:text-fg aria-[current=page]:bg-[linear-gradient(90deg,rgb(0_71_171/0.5),transparent_80%)] aria-[current=page]:text-fg max-lg:min-h-11';

const tipCls =
  'hidden lg:block lg:pointer-events-none lg:absolute lg:left-full lg:top-1/2 lg:z-50 lg:ml-2 lg:-translate-y-1/2 lg:whitespace-nowrap lg:bg-raise lg:px-2.5 lg:py-1.5 lg:font-sans lg:text-[13px] lg:font-semibold lg:text-fg lg:opacity-0 lg:shadow-[0_6px_18px_rgb(0_0_0/0.5)] lg:transition-opacity lg:group-hover:opacity-100 lg:group-focus-visible:opacity-100';

const flyoutCls =
  'lg:invisible lg:absolute lg:left-full lg:top-0 lg:z-50 lg:w-52 lg:bg-raise lg:pb-1.5 lg:shadow-[0_6px_18px_rgb(0_0_0/0.5)] lg:group-focus-within/settings:visible lg:group-hover/settings:visible';

function readFlag(key: string, fallback: boolean): boolean {
  try {
    const v = window.localStorage.getItem(key);
    return v === null ? fallback : v === '1';
  } catch {
    return fallback;
  }
}

function writeFlag(key: string, value: boolean) {
  try {
    window.localStorage.setItem(key, value ? '1' : '0');
  } catch {
    /* storage unavailable */
  }
}

function flipCollapsed(v: boolean): boolean {
  writeFlag(COLLAPSED_KEY, !v);
  return !v;
}

export function Sidebar({ route, open, signalCount, autoBetStatus, authRequired, onNavigate, onLogout }: SidebarProps) {
  const asideRef = useRef<HTMLElement>(null);
  const [collapsed, setCollapsed] = useState(() => readFlag(COLLAPSED_KEY, false));
  const [settingsOpen, setSettingsOpen] = useState(() => readFlag(SETTINGS_OPEN_KEY, true));
  const [animating, setAnimating] = useState(false);
  const c = collapsed;
  const fadeCls = `transition-[opacity,visibility] duration-150 ${c ? 'lg:invisible lg:opacity-0' : ''}`;
  const abState = autoBetStatus ? autoBetState(autoBetStatus) : null;

  useEffect(() => {
    if (!open) return;
    const nav = asideRef.current;
    (nav?.querySelector<HTMLElement>('a[aria-current="page"]') ?? nav?.querySelector<HTMLElement>('a'))?.focus();
  }, [open]);

  const toggle = () => {
    setAnimating(true);
    setCollapsed(flipCollapsed);
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key.toLowerCase() !== 'b' || !(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey) return;
      if (!window.matchMedia('(width >= 64rem)').matches) return;
      e.preventDefault();
      setAnimating(true);
      setCollapsed(flipCollapsed);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const onSettingsClick = (e: MouseEvent<HTMLAnchorElement>) => {
    if (c && e.detail > 0) e.currentTarget.blur();
    onNavigate();
  };

  const toggleSettings = () => {
    setSettingsOpen((v) => {
      writeFlag(SETTINGS_OPEN_KEY, !v);
      return !v;
    });
  };

  return (
    <aside
      ref={asideRef}
      id="app-nav"
      aria-label="Điều hướng chính"
      onTransitionEnd={(e) => {
        if (e.target === e.currentTarget && e.propertyName === 'width') setAnimating(false);
      }}
      className={`flex shrink-0 flex-col gap-5 overflow-x-hidden overflow-y-auto border-r border-line bg-bg py-4 max-lg:fixed max-lg:inset-y-0 max-lg:left-0 max-lg:z-50 max-lg:w-[min(86vw,300px)] max-lg:transition-transform lg:sticky lg:top-0 lg:h-screen lg:transition-[width] lg:duration-200 lg:ease-[cubic-bezier(0.2,0,0,1)] ${
        c ? 'lg:z-30 lg:w-[56px]' : 'lg:w-[224px]'
      } ${animating ? 'lg:overflow-hidden' : c ? 'lg:overflow-visible' : ''} ${open ? 'max-lg:translate-x-0' : 'max-lg:invisible max-lg:-translate-x-full'}`}
    >
      <a
        href="#/signals"
        onClick={onNavigate}
        className="flex min-h-11 items-center pl-[11px] pr-4 text-fg no-underline"
        aria-label="Raybet Quant Desk, về Tín hiệu"
      >
        <Logo wordmarkClassName={fadeCls} />
      </a>
      <nav aria-label="Màn hình">
        <ul className="m-0 list-none p-0">
          {MAIN_ITEMS.map((item) => {
            const Icon = item.icon;
            const isAutoBet = item.page === 'autobet';
            const isSignals = item.page === 'signals';
            const isSettings = item.page === 'settings';
            const tipText =
              item.label +
              (isAutoBet && abState ? ` · ${abState.text}` : '') +
              (isSignals && signalCount !== null ? ` · ${signalCount}` : '');
            return (
              <li key={item.page} className={isSettings ? 'group/settings relative' : undefined}>
                <a
                  href={item.href}
                  onClick={isSettings ? onSettingsClick : onNavigate}
                  aria-current={route.page === item.page ? 'page' : undefined}
                  aria-label={c ? tipText : undefined}
                  className={`${itemCls} ${isSettings ? `pr-12 ${c ? 'lg:pr-4' : ''}` : ''}`}
                >
                  <span className="relative shrink-0">
                    <Icon size={18} />
                    {c && isAutoBet && abState && !abState.alert && (
                      <i aria-hidden="true" className={`absolute -right-1 -top-1 hidden h-2 w-2 animate-fade-in rounded-full ring-2 ring-bg lg:block ${abState.dot}`} />
                    )}
                    {c && isAutoBet && abState?.alert && (
                      <span aria-hidden="true" className="absolute -right-4 -top-2.5 hidden animate-fade-in bg-live px-1 font-sans text-[9px] font-bold leading-[14px] text-white lg:block">
                        {abState.running ? 'LIVE' : 'DỪNG'}
                      </span>
                    )}
                  </span>
                  <span className={`flex-1 whitespace-nowrap ${fadeCls}`}>{item.label}</span>
                  {isSignals && signalCount !== null && (
                    <span className={`num font-display text-base ${fadeCls}`}>{signalCount}</span>
                  )}
                  {c && !isSettings && (
                    <span aria-hidden="true" className={tipCls}>
                      {tipText}
                    </span>
                  )}
                </a>
                {isSettings && (
                  <button
                    type="button"
                    onClick={toggleSettings}
                    aria-expanded={settingsOpen}
                    aria-controls="nav-settings-sections"
                    aria-label="Mục con Cài đặt"
                    className={`absolute right-1 top-0 grid h-[42px] w-11 place-items-center text-muted transition hover:text-fg max-lg:h-11 ${fadeCls}`}
                  >
                    <ChevronDownIcon size={16} className={`transition-transform ${settingsOpen ? '' : '-rotate-90'}`} />
                  </button>
                )}
                {isSettings && (
                  <ul
                    id="nav-settings-sections"
                    className={`m-0 list-none p-0 ${c ? flyoutCls : ''} ${settingsOpen ? '' : c ? 'max-lg:hidden' : 'hidden'}`}
                  >
                    {c && (
                      <li aria-hidden="true" className="hidden px-4 pb-1 pt-2 font-display text-[15px] font-semibold text-fg lg:block">
                        Cài đặt
                      </li>
                    )}
                    {SETTINGS_SECTIONS.map((s) => {
                      const active = route.page === 'settings' && route.section === s.id;
                      return (
                        <li key={s.id}>
                          <a
                            href={routeHref({ page: 'settings', section: s.id })}
                            onClick={onSettingsClick}
                            aria-current={active ? 'location' : undefined}
                            className={`flex min-h-[34px] items-center whitespace-nowrap pl-[49px] pr-4 ${c ? 'lg:pl-4' : ''} text-[13.5px] text-muted no-underline transition hover:text-fg aria-[current=location]:text-fg aria-[current=location]:underline aria-[current=location]:decoration-cobalt-text aria-[current=location]:decoration-2 aria-[current=location]:underline-offset-4 max-lg:min-h-11`}
                          >
                            {s.label}
                          </a>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </li>
            );
          })}
        </ul>
      </nav>
      <div className="mt-auto grid grid-cols-[minmax(0,1fr)] gap-3">
        <div className={`lg:w-[224px] ${fadeCls}`}>
          <AutoBetSummary status={autoBetStatus} />
        </div>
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
        <button
          type="button"
          onClick={toggle}
          aria-keyshortcuts="Control+B Meta+B"
          aria-label={c ? 'Mở rộng' : 'Thu gọn'}
          className="group relative hidden min-h-11 w-[55px] items-center pl-[19px] text-muted transition hover:bg-panel hover:text-fg lg:flex"
        >
          {c ? <SidebarExpandIcon size={18} /> : <SidebarCollapseIcon size={18} />}
          <span aria-hidden="true" className={tipCls}>
            {c ? 'Mở rộng' : 'Thu gọn'} <span className="font-normal text-muted">· {SHORTCUT_LABEL}</span>
          </span>
        </button>
      </div>
    </aside>
  );
}
