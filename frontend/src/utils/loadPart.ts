import { lazy } from 'react';

// Pages, dialogs and languages are separate files fetched on first use. The
// fetch fails for two reasons that need opposite answers. A connection that broke
// for a moment: ask again and stay on the page. A release that replaced the files
// while the tab was open: only a reload brings the current ones. Reloading for a
// broken connection would lose typed text and land on the browser's offline page.
const RELOADED_AT_KEY = 'fh_stale_build_reloaded_at';
const RELOAD_GUARD_MS = 60_000;
const RETRY_DELAYS_MS = [500, 1000, 2000, 4000, 8000];
// When the site itself answers, a file missing three times needs a fresh page.
const ATTEMPTS_BEFORE_RELOAD = 3;
const SITE_CHECK_TIMEOUT_MS = 5000;

type SiteState = 'unreachable' | 'same-build' | 'newer-build';

/** The entry script of the running build; undefined on the dev server. */
export function currentBuildFile(): string | undefined {
  return document
    .querySelector<HTMLScriptElement>('script[type="module"][src*="/assets/"]')
    ?.src.split('/').pop();
}

export function shouldReloadForStaleBuild(storage: Storage, now: number): boolean {
  try {
    const last = Number(storage.getItem(RELOADED_AT_KEY) ?? 0);
    if (now - last < RELOAD_GUARD_MS) return false;
    storage.setItem(RELOADED_AT_KEY, String(now));
    return true;
  } catch {
    // Without storage the guard cannot hold, so do not risk a reload loop.
    return false;
  }
}

async function checkSite(): Promise<SiteState> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), SITE_CHECK_TIMEOUT_MS);
  try {
    const response = await fetch('/index.html', { cache: 'no-store', signal: controller.signal });
    if (!response.ok) return 'unreachable';
    const build = currentBuildFile();
    return !build || (await response.text()).includes(build) ? 'same-build' : 'newer-build';
  } catch {
    return 'unreachable';
  } finally {
    window.clearTimeout(timer);
  }
}

/** Run a dynamic `import()` so that a failed fetch is repaired before anyone sees it. */
export async function loadPart<T>(load: () => Promise<T>): Promise<T> {
  for (let attempt = 1; ; attempt += 1) {
    try {
      return await load();
    } catch (error) {
      const site = await checkSite();
      const needsReload = site === 'newer-build'
        || (site === 'same-build' && attempt >= ATTEMPTS_BEFORE_RELOAD);
      if (needsReload && shouldReloadForStaleBuild(window.sessionStorage, Date.now())) {
        window.location.reload();
        // Settling now would draw the error screen over a page that is about to reopen.
        return new Promise<T>(() => undefined);
      }
      const delay = RETRY_DELAYS_MS[attempt - 1];
      if (delay === undefined) throw error;
      await new Promise((resolve) => { window.setTimeout(resolve, delay); });
    }
  }
}

/** `React.lazy` for this site: every separately loaded component goes through `loadPart`. */
export const lazyPart: typeof lazy = (load) => lazy(() => loadPart(load));
