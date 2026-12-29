import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { PhysicalPrinter } from '../../api/client';
import { PrinterSettingsWorkspace, type PrinterSettingsTab } from './PrinterSettingsWorkspace';

const mocks = vi.hoisted(() => ({
  getPrinter: vi.fn(),
  updateDevice: vi.fn(),
  setupConnection: vi.fn(),
  createSystem: vi.fn(),
  setup: vi.fn(),
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, values?: Record<string, unknown>) =>
      values?.owner != null ? `${key}:${String(values.owner)}` : key,
    i18n: { language: 'en' },
  }),
}));

vi.mock('../../api/client', () => ({
  devicesAPI: { update: mocks.updateDevice },
  physicalPrintersAPI: {
    get: (...args: unknown[]) => mocks.getPrinter(...args),
    setupConnection: mocks.setupConnection,
    createSystem: mocks.createSystem,
  },
  presetsAPI: { list: vi.fn().mockResolvedValue({ items: [], total: 0 }) },
  spoolsAPI: { list: vi.fn().mockResolvedValue([]) },
  workshopAPI: { heldSpools: vi.fn().mockResolvedValue([]) },
}));

vi.mock('../../utils/pluginBridge', async (original) => ({
  ...await original<typeof import('../../utils/pluginBridge')>(),
  isPluginEmbed: () => true,
  pluginTakesTypedAddress: () => true,
  requestPrinterSetup: (...args: unknown[]) => mocks.setup(...args),
}));

vi.mock('../Toast', () => ({ toast: { info: vi.fn(), success: vi.fn(), error: vi.fn() } }));
vi.mock('./PrinterLiveConnectionPanel', () => ({
  PrinterLiveConnectionPanel: ({ sharedHelper, address }: { sharedHelper?: boolean; address?: string }) => (
    <div>{sharedHelper ? 'helper-connection-panel' : 'live-connection-panel'}{address && ` at ${address}`}</div>
  ),
}));
vi.mock('./OnboardingSlotSystem', () => ({ ProductionPrinterSlots: () => null }));

function printer(overrides: Partial<PhysicalPrinter> = {}): PhysicalPrinter {
  return {
    id: 7,
    logical_id: 'printer-7',
    printer_id: null,
    name: 'Voron',
    printer_profile_ids: [],
    material_systems: [],
    connectors: [],
    has_api_key: true,
    printer_hostname: 'voron.local',
    reports_feed: true,
    last_seen_at: null,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    ...overrides,
  };
}

function renderWorkspace(shown: PhysicalPrinter, initialTab: PrinterSettingsTab) {
  mocks.getPrinter.mockResolvedValue(shown);
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <PrinterSettingsWorkspace
        printer={shown}
        allPrinters={[shown]}
        printerProfiles={[]}
        initialTab={initialTab}
        onSelectPrinter={vi.fn()}
        onBack={vi.fn()}
        onOpenAdvanced={vi.fn()}
      />
    </QueryClientProvider>,
  );
}

describe('PrinterSettingsWorkspace in a workshop', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('saves the first feed on a shared printer through the workshop endpoint', async () => {
    const shared = printer({ is_mine: false, owner_name: 'owner1', printer_hostname: null });
    mocks.createSystem.mockResolvedValueOnce(shared);
    renderWorkspace(shared, 'feed');
    fireEvent.click(await screen.findByRole('button', { name: 'printerWorkspace.feed.edit' }));
    await act(async () => { fireEvent.click(screen.getByText('printerWizard.topology.apply')); });
    expect(mocks.createSystem).toHaveBeenCalledWith(7, expect.objectContaining({ slots: expect.any(Array) }));
    expect(mocks.setupConnection).not.toHaveBeenCalled();
  });

  it("keeps another member's connection, keys and deletion with the owner, but lets one add their OrcaSlicer", async () => {
    renderWorkspace(
      printer({ is_mine: false, owner_name: 'owner1', printer_hostname: null }),
      'connection',
    );

    expect(await screen.findByText('printerWorkspace.shared.connectionByOwner:owner1')).toBeInTheDocument();
    expect(screen.getByText('printerWorkspace.header.sharedBy:owner1')).toBeInTheDocument();
    expect(screen.queryByText('live-connection-panel')).not.toBeInTheDocument();
    expect(screen.getByText('helper-connection-panel')).toBeInTheDocument();
    expect(screen.queryByText('printerWorkspace.connection.delete')).not.toBeInTheDocument();
    expect(screen.queryByText('printerWorkspace.connection.edit')).not.toBeInTheDocument();
    // The name stays editable for every member.
    expect(screen.getByDisplayValue('Voron')).toBeInTheDocument();
  });
});

describe('a new address typed in the connection form', () => {
  const evidence = {
    source_instance_id: 'desktop-1', connection_ref: 'local-1', origin: 'local_manual',
    provider: 'moonraker', endpoint_token: 'a'.repeat(64),
  };

  beforeEach(() => vi.clearAllMocks());

  async function saveAddress(connection: string, address: string) {
    fireEvent.click(await screen.findByRole('button', { name: 'printerWorkspace.connection.edit' }));
    fireEvent.click(screen.getByRole('button', { name: /printerWizard\.routes\.orca/ }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: connection } });
    fireEvent.change(screen.getByPlaceholderText(/\d/), { target: { value: address } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'common.save' })); });
  }

  it('goes to the plugin and is never kept by the site', async () => {
    renderWorkspace(printer({ printer_hostname: null }), 'connection');
    await saveAddress('anycubic', '192.168.1.60');

    await screen.findByText('live-connection-panel at 192.168.1.60');
    expect(mocks.updateDevice).not.toHaveBeenCalled();
    // The card learns the kind of the material system, never the address.
    expect(JSON.stringify(mocks.setupConnection.mock.calls)).not.toContain('192.168');
  });

  it('is checked and handed to the plugin at once for Klipper', async () => {
    mocks.setup.mockImplementation((operation: string) => Promise.resolve(
      operation === 'probe' ? { ok: true, probeId: 'probe-1', connection: evidence } : { ok: true },
    ));
    renderWorkspace(printer({ printer_hostname: null }), 'connection');
    await saveAddress('moonraker', '192.168.1.50');

    await waitFor(() => expect(mocks.setup).toHaveBeenCalledWith('activate', {
      probeId: 'probe-1', physicalPrinterId: 7,
    }));
    expect(mocks.setupConnection).toHaveBeenCalledWith(7, { connection: evidence });
    expect(mocks.updateDevice).not.toHaveBeenCalled();
  });
});
