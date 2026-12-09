import { act, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { BlenderSpoolVisual } from './BlenderSpoolVisual';

const renderArt = vi.hoisted(() => vi.fn());

vi.mock('../../utils/blenderAssetsLoader', () => ({
  canUseBlenderAssets: () => true,
  loadBlenderAssets: () => Promise.resolve({ render: renderArt }),
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

/** The flat icon is shown while the 3D picture is not drawn. */
function fallbackShown(container: HTMLElement) {
  return container.querySelector('[data-fallback]')?.classList.contains('opacity-100') ?? false;
}

async function flush() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
}

describe('BlenderSpoolVisual', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    renderArt.mockReset();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  // A frame that failed to load once (dev server restart, dropped request)
  // used to leave the card on the flat icon until the page was reloaded.
  it('draws the 3D spool again after a frame failed to load', async () => {
    renderArt
      .mockResolvedValueOnce({ state: 'fallback', reason: 'asset_unavailable' })
      .mockResolvedValueOnce({ state: 'ready', fill: 0.5 });
    const { container } = render(
      <BlenderSpoolVisual color="#8b5cf6" pct={50} remainingWeightG={500} fullWeightG={1000} />,
    );

    await flush();
    expect(renderArt).toHaveBeenCalledTimes(1);
    expect(fallbackShown(container)).toBe(true);

    await act(async () => {
      vi.advanceTimersByTime(2000);
    });
    await flush();

    expect(renderArt).toHaveBeenCalledTimes(2);
    expect(fallbackShown(container)).toBe(false);
  });

  it('stops trying after the last pause and keeps the flat icon', async () => {
    renderArt.mockResolvedValue({ state: 'fallback', reason: 'asset_unavailable' });

    const { container } = render(
      <BlenderSpoolVisual color="#8b5cf6" pct={50} remainingWeightG={500} fullWeightG={1000} />,
    );
    for (let step = 0; step < 4; step += 1) {
      await flush();
      await act(async () => {
        vi.advanceTimersByTime(10_000);
      });
    }
    await flush();

    expect(renderArt).toHaveBeenCalledTimes(3);
    expect(fallbackShown(container)).toBe(true);
  });
});
