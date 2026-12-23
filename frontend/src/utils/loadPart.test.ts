import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { loadPart, shouldReloadForStaleBuild } from './loadPart';

describe('shouldReloadForStaleBuild', () => {
  beforeEach(() => sessionStorage.clear());

  it('reloads once and not again while the same failure repeats', () => {
    expect(shouldReloadForStaleBuild(sessionStorage, 1_000_000)).toBe(true);
    expect(shouldReloadForStaleBuild(sessionStorage, 1_005_000)).toBe(false);
  });

  it('reloads again for a later release', () => {
    expect(shouldReloadForStaleBuild(sessionStorage, 1_000_000)).toBe(true);
    expect(shouldReloadForStaleBuild(sessionStorage, 1_000_000 + 3_600_000)).toBe(true);
  });
});

describe('loadPart', () => {
  const reload = vi.fn();
  const lost = new TypeError('Failed to fetch dynamically imported module');
  const siteAnswers = (html: string) => vi.stubGlobal('fetch', vi.fn(async () => new Response(html)));

  beforeEach(() => {
    vi.useFakeTimers();
    sessionStorage.clear();
    reload.mockClear();
    vi.stubGlobal('location', { ...window.location, reload });
    document.head.innerHTML = '<script type="module" src="/assets/index-current.js"></script>';
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    document.head.innerHTML = '';
  });

  it('waits out a lost connection without reloading the page under the reader', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('offline'); }));
    const load = vi.fn()
      .mockRejectedValueOnce(lost).mockRejectedValueOnce(lost).mockRejectedValueOnce(lost)
      .mockResolvedValue('page');

    const result = loadPart(load);
    await vi.advanceTimersByTimeAsync(4000);

    await expect(result).resolves.toBe('page');
    expect(reload).not.toHaveBeenCalled();
  });

  it('reloads once for a newer build and never settles into the error screen', async () => {
    siteAnswers('<script type="module" src="/assets/index-next.js"></script>');
    const settled = vi.fn();

    void loadPart(() => Promise.reject(lost)).then(settled, settled);
    await vi.advanceTimersByTimeAsync(60_000);

    expect(reload).toHaveBeenCalledOnce();
    expect(settled).not.toHaveBeenCalled();
  });

  it('gives up with the real error when the file is missing after the reload too', async () => {
    siteAnswers('<script type="module" src="/assets/index-current.js"></script>');
    void loadPart(() => Promise.reject(lost));
    await vi.advanceTimersByTimeAsync(5000);
    expect(reload).toHaveBeenCalledOnce();

    const afterReload = expect(loadPart(() => Promise.reject(lost))).rejects.toBe(lost);
    await vi.advanceTimersByTimeAsync(20_000);

    await afterReload;
    expect(reload).toHaveBeenCalledOnce();
  });
});
