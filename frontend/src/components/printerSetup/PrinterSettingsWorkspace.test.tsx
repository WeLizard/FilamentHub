import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { PhysicalPrinter } from '../../api/client';
import { PrinterSettingsWorkspace, type PrinterSettingsTab } from './PrinterSettingsWorkspace';

const mocks = vi.hoisted(() => ({
  getPrinter: vi.fn(),
  overview: vi.fn(),
  sharePrinter: vi.fn(),
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, values?: Record<string, unknown>) =>
      values?.owner != null ? `${key}:${String(values.owner)}` : key,
    i18n: { language: 'en' },
  }),
}));

vi.mock('../../api/client', () => ({
  devicesAPI: {},
  physicalPrintersAPI: { get: (...args: unknown[]) => mocks.getPrinter(...args) },
  presetsAPI: { list: vi.fn().mockResolvedValue({ items: [], total: 0 }) },
  spoolsAPI: { list: vi.fn().mockResolvedValue([]) },
  workshopAPI: {
    overview: (...args: unknown[]) => mocks.overview(...args),
    sharePrinter: (...args: unknown[]) => mocks.sharePrinter(...args),
  },
}));

vi.mock('../Toast', () => ({ toast: { info: vi.fn(), success: vi.fn(), error: vi.fn() } }));
vi.mock('./PrinterLiveConnectionPanel', () => ({
  PrinterLiveConnectionPanel: () => <div>live-connection-panel</div>,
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
    mocks.overview.mockResolvedValue({
      can_create: false,
      workshop: { id: 1 },
      pending_invites: [],
      my_printers: [],
    });
    mocks.sharePrinter.mockResolvedValue({});
  });

  // The access tab used to only show a toast: the printer never became shared.
  it('shares the printer with the workshop from the access tab', async () => {
    renderWorkspace(printer(), 'access');

    const workshopChoice = await screen.findByRole('button', { name: /printerWizard\.scope\.workshop/ });
    await waitFor(() => expect(workshopChoice).toBeEnabled());
    fireEvent.click(workshopChoice);

    await waitFor(() => expect(mocks.sharePrinter).toHaveBeenCalledWith(7, true));
  });

  it("keeps another member's connection, keys and deletion with the owner", async () => {
    renderWorkspace(
      printer({ shared: true, is_mine: false, owner_name: 'owner1', printer_hostname: null }),
      'connection',
    );

    expect(await screen.findByText('printerWorkspace.shared.connectionByOwner:owner1')).toBeInTheDocument();
    expect(screen.getByText('printerWorkspace.header.sharedBy:owner1')).toBeInTheDocument();
    expect(screen.queryByText('live-connection-panel')).not.toBeInTheDocument();
    expect(screen.queryByText('printerWorkspace.connection.delete')).not.toBeInTheDocument();
    expect(screen.queryByText('printerWorkspace.connection.edit')).not.toBeInTheDocument();
    // The name stays editable for every member.
    expect(screen.getByDisplayValue('Voron')).toBeInTheDocument();
  });
});
