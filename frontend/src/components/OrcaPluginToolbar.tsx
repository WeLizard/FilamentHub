import { useCallback, useEffect, useId, useRef, useState, type KeyboardEvent } from 'react';
import {
  ArrowLeft,
  ArrowUpRight,
  BookOpen,
  Bug,
  ChevronDown,
  Globe,
  LogOut,
  Package,
  RefreshCw,
  RotateCcw,
  User,
} from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useTranslation } from 'react-i18next';

import {
  requestPluginProfileSync,
  requestPluginRecovery,
  openSitePathInBrowser,
} from '../utils/pluginBridge';
import { openProblemReport } from '../utils/problemReport';
import { useClickOutside } from '../hooks/useClickOutside';
import { usePluginDeveloperMode } from '../hooks/usePluginDeveloperMode';
import { toast } from './Toast';

interface OrcaPluginToolbarProps {
  authenticated: boolean;
  /** The signed-in person's name: it opens the account menu. */
  accountName: string | null;
  /** The preset counter shown next to the name; it is not part of the menu button. */
  accountStats: string | null;
  onLogin: () => void;
  onLogout: () => void;
}

const TOOLBAR_HEIGHT_PROPERTY = '--orca-plugin-toolbar-height';
const PLUGIN_HOME_PATH = '/embed';
const PLUGIN_HOME_SEARCH = '?tab=spools';

// Any route outside the plugin home (/embed) is treated as nested so the user
// never gets trapped without a Back button if they follow a link into an
// unexpected section of the site inside OrcaSlicer.
function isNestedPluginRoute(pathname: string): boolean {
  const normalized = pathname.replace(/\/+$/, '') || '/';
  return normalized !== PLUGIN_HOME_PATH;
}

interface InternalRoute {
  pathname: string;
  search?: string;
  hash?: string;
}

// Orca opens plugin sections directly, so the previous route is not reliably in
// browser history. Read it only from a same-origin internal hint we wrote
// ourselves; anything else falls back to the embedded inventory.
function readPluginReturnTarget(state: unknown): InternalRoute | null {
  if (!state || typeof state !== 'object') return null;
  const candidate = (state as { pluginReturnTo?: unknown }).pluginReturnTo;
  if (!candidate || typeof candidate !== 'object') return null;
  const { pathname, search, hash } = candidate as Record<string, unknown>;
  if (typeof pathname !== 'string' || !pathname.startsWith('/') || pathname.startsWith('//')) return null;
  return {
    pathname,
    search: typeof search === 'string' ? search : '',
    hash: typeof hash === 'string' ? hash : '',
  };
}

/** The signed-in account in the panel: its name opens the menu with Sign out. */
function AccountMenu({ label, onLogout }: { label: string; onLogout: () => void }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const logoutRef = useRef<HTMLButtonElement>(null);
  const menuId = useId();

  const close = useCallback(() => setOpen(false), []);
  useClickOutside({ ref: rootRef, isOpen: open, onClose: close });

  useEffect(() => {
    if (open) logoutRef.current?.focus();
  }, [open]);

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (!open || event.key !== 'Escape') return;
    event.stopPropagation();
    close();
    buttonRef.current?.focus();
  };

  return (
    <div ref={rootRef} className="relative flex min-w-0" onKeyDown={onKeyDown}>
      <button
        ref={buttonRef}
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        className={`inline-flex min-h-9 min-w-0 items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm font-semibold text-white transition-colors ${
          open ? 'border-white/25 bg-white/10' : 'border-white/15 hover:border-white/25 hover:bg-white/10'
        }`}
      >
        <span className="truncate">{label}</span>
        <ChevronDown
          aria-hidden="true"
          className={`h-4 w-4 shrink-0 opacity-70 transition-transform ${open ? 'rotate-180' : ''}`}
        />
      </button>

      {open && (
        <div
          id={menuId}
          role="menu"
          aria-label={label}
          className="absolute left-0 top-full z-10 mt-1 min-w-[max(100%,11rem)] rounded-md border border-white/15 bg-slate-950 py-1 shadow-xl"
        >
          <button
            ref={logoutRef}
            type="button"
            role="menuitem"
            onClick={() => {
              close();
              onLogout();
            }}
            className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm font-medium text-gray-200 transition-colors hover:bg-white/10 focus-visible:bg-white/10 focus-visible:outline-none"
          >
            <LogOut aria-hidden="true" className="h-4 w-4" />
            {t('layout.nav_logout')}
          </button>
        </div>
      )}
    </div>
  );
}

export function OrcaPluginToolbar({
  authenticated,
  accountName,
  accountStats,
  onLogin,
  onLogout,
}: OrcaPluginToolbarProps) {
  const { t } = useTranslation();
  const developerMode = usePluginDeveloperMode();
  const navigate = useNavigate();
  const location = useLocation();
  const [syncing, setSyncing] = useState(false);
  const toolbarRef = useRef<HTMLElement>(null);

  // Toasts are positioned below the toolbar instead of over its controls; the
  // toolbar wraps on narrow Orca panels, so its height is measured, not fixed.
  useEffect(() => {
    const toolbar = toolbarRef.current;
    if (!toolbar) return undefined;
    const root = document.documentElement;
    const publish = () => {
      root.style.setProperty(TOOLBAR_HEIGHT_PROPERTY, `${toolbar.offsetHeight}px`);
    };
    publish();
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(publish);
    observer?.observe(toolbar);
    return () => {
      observer?.disconnect();
      root.style.removeProperty(TOOLBAR_HEIGHT_PROPERTY);
    };
  }, []);

  const destinations = [
    {
      path: '/embed',
      search: '?tab=spools',
      label: t('layout.plugin_nav_spools'),
      icon: Package,
      authenticated: true,
    },
    {
      path: '/embed/catalog',
      search: '',
      label: t('layout.nav_catalog'),
      icon: Package,
      authenticated: false,
    },
    {
      path: '/profile',
      search: '?tab=dashboard',
      label: t('layout.nav_profile'),
      icon: User,
      authenticated: true,
    },
    { path: '/wiki', search: '', label: t('layout.nav_wiki'), icon: BookOpen, authenticated: false },
  ];

  const navigateInsidePlugin = (path: string, search: string) => {
    navigateToRoute({ pathname: path, search });
  };

  const navigateToRoute = (route: InternalRoute) => {
    // Keep the per-tab bridge binding in the URL. A hard reload on Profile or
    // Wiki must reopen the same direct plugin surface instead of site chrome.
    const nextParams = new URLSearchParams(route.search ?? '');
    const currentParams = new URLSearchParams(location.search);
    const hostLanguage = currentParams.get('lng');
    if (hostLanguage && !nextParams.has('lng')) {
      nextParams.set('lng', hostLanguage);
    }
    if (import.meta.env.DEV && currentParams.get('orca_dev_mock') === '1' && !nextParams.has('orca_dev_mock')) {
      nextParams.set('orca_dev_mock', '1');
    }
    const nextSearch = nextParams.toString();
    navigate(
      {
        pathname: route.pathname,
        search: nextSearch ? `?${nextSearch}` : '',
        hash: location.hash || route.hash || '',
      },
      {
        state: {
          pluginReturnTo: { pathname: location.pathname, search: location.search, hash: location.hash },
        },
      },
    );
  };

  const goBackInsidePlugin = () => {
    navigateToRoute(readPluginReturnTarget(location.state) ?? { pathname: PLUGIN_HOME_PATH, search: PLUGIN_HOME_SEARCH });
  };

  const isNestedPluginPage = isNestedPluginRoute(location.pathname);

  const isActiveDestination = (path: string) => {
    if (path === '/embed') {
      return location.pathname === '/embed';
    }
    if (location.pathname !== path) return false;
    return true;
  };

  const runSync = async () => {
    if (syncing) return;
    setSyncing(true);
    try {
      await requestPluginProfileSync('all');
    } catch {
      // The shared plugin result subscriber shows the host-provided error.
    } finally {
      setSyncing(false);
    }
  };

  const buttonClass = (active = false) => [
    'inline-flex min-h-9 shrink-0 items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm font-medium transition-colors',
    active
      ? 'border-purple-400/70 bg-purple-500/20 text-white'
      : 'border-transparent text-gray-200 hover:border-white/20 hover:bg-white/10',
  ].join(' ');

  return (
    <header
      ref={toolbarRef}
      data-testid="orca-plugin-toolbar"
      className="sticky top-0 z-[90] border-b border-white/10 bg-slate-950/95 px-3 py-2 shadow-lg backdrop-blur"
    >
      <div className="flex min-w-0 flex-wrap items-center gap-1.5">
        <div data-testid="orca-plugin-account-group" className="mr-auto flex min-w-0 items-center gap-1.5">
          {isNestedPluginPage && (
            <button
              type="button"
              onClick={goBackInsidePlugin}
              className="inline-flex min-h-9 min-w-0 items-center gap-1.5 rounded-md border border-white/15 px-3 py-1.5 text-sm font-semibold text-white hover:border-white/25 hover:bg-white/10"
            >
              <ArrowLeft aria-hidden="true" className="h-4 w-4 shrink-0" />
              <span className="truncate">{t('layout.plugin_back')}</span>
            </button>
          )}

          {authenticated ? (
            <>
              <AccountMenu label={accountName || t('layout.nav_profile')} onLogout={onLogout} />
              {accountStats && (
                <span
                  data-testid="orca-plugin-account-stats"
                  className="shrink-0 whitespace-nowrap px-1 text-sm font-medium text-gray-300"
                >
                  {accountStats}
                </span>
              )}
            </>
          ) : (
            <button
              type="button"
              onClick={onLogin}
              className="inline-flex min-h-9 min-w-0 items-center rounded-md border border-white/15 px-3 py-1.5 text-sm font-semibold text-white"
            >
              <span className="truncate">{t('layout.nav_login')}</span>
            </button>
          )}

          <button
            type="button"
            onClick={() => {
              if (!openSitePathInBrowser('/')) {
                toast.error(t('layout.plugin_open_site_failed'));
              }
            }}
            className={buttonClass()}
          >
            <Globe className="h-4 w-4" />
            {t('layout.plugin_open_site')}
            <ArrowUpRight aria-hidden="true" className="h-3.5 w-3.5 opacity-70" />
          </button>
        </div>

        {destinations
          .filter((item) => !item.authenticated || authenticated)
          .map(({ path, search, label, icon: Icon }) => {
            const active = isActiveDestination(path);
            return (
              <button
                key={`${path}${search}`}
                type="button"
                onClick={() => navigateInsidePlugin(path, search)}
                className={buttonClass(active)}
                aria-current={active ? 'page' : undefined}
              >
                <Icon className="h-4 w-4" />
                {label}
              </button>
            );
          })}

        {authenticated && (
          <>
            <button type="button" onClick={() => void runSync()} disabled={syncing} className={buttonClass()}>
              <RefreshCw className={`h-4 w-4 ${syncing ? 'animate-spin' : ''}`} />
              {t('layout.plugin_sync')}
            </button>
            <button type="button" onClick={requestPluginRecovery} className={buttonClass()}>
              <RotateCcw className="h-4 w-4" />
              {t('layout.plugin_recover')}
            </button>
            {developerMode && (
              <button
                type="button"
                onClick={() => openProblemReport()}
                className={buttonClass()}
                title={t('layout.plugin_report_problem')}
                aria-label={t('layout.plugin_report_problem')}
              >
                <Bug className="h-4 w-4" />
              </button>
            )}
          </>
        )}
      </div>
    </header>
  );
}
