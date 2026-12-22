import { useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { PhysicalPrinter } from '../../api/client';
import { PrinterLiveConnectionPanel } from '../printerSetup/PrinterLiveConnectionPanel';

vi.mock('../../api/client', () => ({
  printerBridgeAPI: {
    status: vi.fn().mockResolvedValue({ paired: true, last_observation_at: '2026-12-22T04:07:02Z' }),
  },
  devicesAPI: {}, spoolAPI: {}, presetSlotAPI: {}, physicalPrinterAPI: {}, edgeAPI: {}, octoprintBridgeAPI: {},
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ i18n: { language: 'en' }, t: (key: string) => key }),
  Trans: () => null,
}));

const printer = (provider: string) => ({
  id: 7, name: 'Printer', connectors: [], reports_feed: false, has_api_key: false,
  material_systems: [{
    id: 9, name: 'Feed', kind: 'mmu', provider, capabilities: [], active: true,
    declared_slot_count: null, slots: [],
  }],
} as unknown as PhysicalPrinter);

// The screen around a connection reads the printer again when its data arrive,
// and draws itself anew: the printer wizard keeps its own copy of the card, and
// without this the slots the printer just listed are missing from it.
describe('the first reading of a printer', () => {
  it.each([
    ['creality', 'edge'], ['creality', 'orca'], ['bambu', 'edge'], ['bambu', 'orca'],
  ] as const)('is told to the screen once (%s through %s)', async (provider, route) => {
    const observed = vi.fn();
    function Screen() {
      const [, redraw] = useState(0);
      return <PrinterLiveConnectionPanel printer={printer(provider)} route={route}
        onConnectionObserved={() => {
          observed();
          if (observed.mock.calls.length < 20) redraw((count) => count + 1);
        }} />;
    }
    render(<QueryClientProvider client={new QueryClient()}><Screen /></QueryClientProvider>);

    await waitFor(() => expect(observed).toHaveBeenCalled());
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(observed).toHaveBeenCalledTimes(1);
  });
});
