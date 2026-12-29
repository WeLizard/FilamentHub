import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { MaterialSystem, PhysicalPrinter } from '../../../api/client';
import { anycubicAdapter } from './anycubic';
import { feedAdapterFor, supportsEdgeSetup } from './index';
import { topologyFromSystem } from './topology';
import { EdgeConnectionSetup } from '../EdgeConnectionSetup';

const { issuePairingCode, status, configure, refresh } = vi.hoisted(() => ({
  issuePairingCode: vi.fn(),
  status: vi.fn(),
  configure: vi.fn(),
  refresh: vi.fn(),
}));

vi.mock('../../../api/client', () => ({
  printerBridgeAPI: { issuePairingCode, status, revoke: vi.fn() },
  // Other adapters in the registry import these; this test never calls them.
  spoolAPI: {}, presetSlotAPI: {}, physicalPrinterAPI: {}, edgeAPI: {}, octoprintBridgeAPI: {},
}));

vi.mock('../../../utils/pluginBridge', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../utils/pluginBridge')>()),
  isPluginEmbed: () => true,
  configureLanBridgeInPlugin: configure,
  requestProfileLanObservationRefresh: refresh,
  requestPluginCapabilities: vi.fn(),
  subscribeToPluginCapabilities: vi.fn((callback) => {
    callback(new Set(['anycubic-lan-bridge']));
    return vi.fn();
  }),
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ i18n: { language: 'en' }, t: (key: string) => key }),
  Trans: () => null,
}));

const system = {
  id: 9, name: 'ACE', kind: 'mmu', provider: 'anycubic', capabilities: [], active: true,
  declared_slot_count: null, slots: [],
} as unknown as MaterialSystem;
const printer = {
  id: 7, name: 'Kobra S1', material_systems: [system], connectors: [],
} as unknown as PhysicalPrinter;

describe('Anycubic through OrcaSlicer', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    status.mockResolvedValue({ paired: false, last_observation_at: null });
    issuePairingCode.mockResolvedValue({
      pairing_code: 'FH-ABCDE-12345', expires_at: new Date(Date.now() + 600_000).toISOString(),
    });
  });

  it('is the feed system an Anycubic card is shown with, not the direct-feed fallback', () => {
    expect(feedAdapterFor('anycubic')).toBe(anycubicAdapter);
    // An ACE card starts with four slots and the printer's own spool holder.
    const ace = anycubicAdapter.onboarding!.topologies[0];
    expect(ace.slots(4).map((slot) => slot.provider_index)).toEqual([0, 1, 2, 3]);
    // The Kobra X built-in feeder takes the numbers the plugin gives it, after every ACE slot.
    const builtIn = anycubicAdapter.onboarding!.topologies.find((choice) => choice.id === 'built_in')!;
    expect(builtIn.slots(0).map((slot) => slot.provider_index)).toEqual([16, 17, 18, 19]);
    // Opened again, a built-in feeder is shown as one, not as an ACE unit.
    const saved = { ...system, slots: [16, 17, 18, 19, 255].map((provider_index) => ({
      provider_index, kind: provider_index === 255 ? 'external' : 'slot', active: true, label: null,
    })) } as unknown as MaterialSystem;
    expect(topologyFromSystem(anycubicAdapter.onboarding!.topologies, saved).choice).toBe('built_in');
    expect(topologyFromSystem(anycubicAdapter.onboarding!.topologies, {
      ...saved, slots: saved.slots.map((slot, index) => ({ ...slot, provider_index: index === 4 ? 255 : index })),
    } as MaterialSystem).choice).toBe('ace');
    expect(ace.extras).toEqual([expect.objectContaining({ index: 255, kind: 'external', checked: true })]);
  });

  it('links through the plugin and explains a printer with LAN mode off', async () => {
    configure.mockResolvedValueOnce({ ok: false, code: 'lan_mode' });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}>
      {anycubicAdapter.renderSetup?.({ printer, system, gates: [], spools: [], linkConfirmed: false })}
    </QueryClientProvider>);

    fireEvent.click(await screen.findByText('presetSlots.anycubic.connect'));

    expect(await screen.findByRole('alert')).toHaveTextContent('presetSlots.anycubic.result.lan_mode');
    expect(configure).toHaveBeenCalledWith('anycubic', 7, 9, 'FH-ABCDE-12345', {});
    expect(refresh).not.toHaveBeenCalled();
  });

  it('starts the automatic connection once with the latest selection after the status loads', async () => {
    const disconnected = { paired: false, last_observation_at: null };
    const pending: { resolve?: (value: typeof disconnected) => void } = {};
    status.mockImplementationOnce(() => new Promise<typeof disconnected>((resolve) => {
      pending.resolve = resolve;
    }));
    configure.mockResolvedValueOnce({ ok: false, code: 'lan_mode' });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const setup = (connectionRef: string) => (
      <QueryClientProvider client={client}>
        {anycubicAdapter.renderSetup?.({ printer, system, gates: [], spools: [], linkConfirmed: false, autoConnect: true, connectionRef })}
      </QueryClientProvider>
    );
    const view = render(setup('first'));
    await waitFor(() => expect(pending.resolve).toBeDefined());
    view.rerender(setup('latest'));
    pending.resolve?.(disconnected);

    expect(await screen.findByRole('alert')).toHaveTextContent('presetSlots.anycubic.result.lan_mode');
    expect(configure).toHaveBeenCalledExactlyOnceWith('anycubic', 7, 9, 'FH-ABCDE-12345', { connectionRef: 'latest' });

    view.rerender(setup('changed-after-attempt'));
    expect(issuePairingCode).toHaveBeenCalledTimes(1);
  });

  it('is set up for FH Edge with the printer address alone', async () => {
    vi.stubEnv('VITE_ENABLE_EDGE_UI', 'true');
    expect(supportsEdgeSetup('anycubic', 'mmu')).toBe(true);
    expect(anycubicAdapter.onboarding!.methods).toContain('edge');
    status.mockResolvedValue({ paired: false, last_observation_at: null, provider: 'anycubic' });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}>
      <EdgeConnectionSetup printer={printer} system={system} collapsible={false} />
    </QueryClientProvider>);

    const create = await screen.findByText('presetSlots.edge.createCode');
    await waitFor(() => expect(create).not.toBeDisabled());
    fireEvent.click(create);

    expect(await screen.findByText('presetSlots.edge.addToNodeAnycubic')).toBeInTheDocument();
    expect(screen.getByText('presetSlots.edge.securityAnycubic')).toBeInTheDocument();
    const entry = screen.getByText(/"adapter": "anycubic"/).textContent ?? '';
    expect(entry).toContain('"printer_url": "PRINTER-LAN-IP"');
    // The printer hands out its own login: no serial number or code is asked for.
    expect(entry).not.toMatch(/serial_number|check_code|access_code/);
    expect(issuePairingCode).toHaveBeenCalledWith(7, 9, 'edge_agent');
    vi.unstubAllEnvs();
  });
});
