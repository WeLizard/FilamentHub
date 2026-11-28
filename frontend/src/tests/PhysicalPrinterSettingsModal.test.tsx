import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const updateMock = vi.fn();
const setConfigurationsMock = vi.fn();
const assignBindingMock = vi.fn();
const detachBindingMock = vi.fn();
const reconnectConnector = vi.fn();
const previewMergeMock = vi.fn();
const mergeMock = vi.fn();

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}));

const profiles = [
  { id: 10, name: 'Voron 04', printer_id: 1, orca_printer_model: 'Voron 2.4 350', printer_model: '2.4 350', nozzle_diameters: [0.4] },
  { id: 11, name: 'Voron 06', printer_id: 1, orca_printer_model: 'Voron 2.4 350', printer_model: '2.4 350', nozzle_diameters: [0.6] },
];

vi.mock('@tanstack/react-query', () => ({
  useQueryClient: () => ({ invalidateQueries: vi.fn() }),
  useQueries: ({ queries }: { queries: unknown[] }) =>
    queries.map(() => ({ data: undefined })),
  useQuery: ({ queryKey }: { queryKey: unknown[] }) => {
    const key = queryKey[0];
    if (key === 'printers') return { data: { items: [{ id: 1, name: 'Voron 2.4 350' }] } };
    if (key === 'printer') return { data: { id: 1, name: 'Voron 2.4 350' } };
    if (key === 'printer-profiles') return { data: profiles };
    if (key === 'physical-printers') return { data: [{ id: 5, name: 'My Voron' }, { id: 8, name: 'Main printer' }] };
    return { data: undefined };
  },
  useMutation: ({
    mutationFn,
    onSuccess,
    onError,
  }: {
    mutationFn: (value?: unknown) => Promise<unknown>;
    onSuccess?: (result: unknown) => void;
    onError?: (e: unknown) => void;
  }) => ({
    mutate: async (value?: unknown) => {
      try {
        const result = await mutationFn(value);
        onSuccess?.(result);
      } catch (e) {
        onError?.(e);
      }
    },
    isPending: false,
  }),
}));

vi.mock('../api/client', () => ({
  authAPI: { getPreferences: vi.fn().mockResolvedValue({ currency: 'RUB' }) },
  physicalPrintersAPI: {
    update: updateMock,
    setConfigurations: setConfigurationsMock,
    assignBinding: assignBindingMock,
    detachBinding: detachBindingMock,
    reconnectConnector,
    listBindingsForSettings: vi.fn(),
    list: vi.fn(),
    previewMerge: previewMergeMock,
    merge: mergeMock,
  },
  printerProfilesAPI: { list: vi.fn() },
  printersAPI: { list: vi.fn(), get: vi.fn() },
}));

vi.mock('../contexts/AuthContext', () => ({
  useAuth: () => ({ user: { id: 1 } }),
}));

const basePrinter = {
  id: 5,
  logical_id: 'abc',
  printer_id: 1,
  name: 'My Voron',
  printer_profile_ids: [10],
  material_systems: [],
  connectors: [],
  created_at: '',
  updated_at: '',
};

async function renderModal(
  overrides: Record<string, unknown> = {},
  bindings: Array<Record<string, unknown>> = [],
) {
  const { PhysicalPrinterSettingsModal } = await import('../components/PhysicalPrinterSettingsModal');
  const onClose = vi.fn();
  render(
    <PhysicalPrinterSettingsModal
      isOpen
      printer={{ ...basePrinter, ...overrides } as never}
      bindings={bindings.map((binding, index) => ({ id: index + 1, ...binding })) as never}
      onClose={onClose}
    />,
  );
  return { onClose };
}

describe('PhysicalPrinterSettingsModal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    updateMock.mockResolvedValue({});
    setConfigurationsMock.mockResolvedValue({});
    assignBindingMock.mockResolvedValue(undefined);
    detachBindingMock.mockResolvedValue(undefined);
    mergeMock.mockResolvedValue(undefined);
  });

  it('renders name and the linked configuration', async () => {
    await renderModal();
    expect(screen.getByDisplayValue('My Voron')).toBeTruthy();
    expect(screen.getByText(/Voron 2\.4 350 · 0\.4/)).toBeTruthy();
  });

  it('can explicitly reconnect the retired Klipper installation', async () => {
    await renderModal({ connectors: [
      { id: 42, material_system_id: 9, source_instance_id: 'orca-desk', transport: 'orca_plugin_lan', provider: 'legacy', active: false },
      { id: 43, material_system_id: 9, source_instance_id: 'orca-laptop', transport: 'orca_plugin_lan', provider: 'legacy', active: true },
    ] });
    fireEvent.click(screen.getByText('printerSettings.detachedConnections'));
    fireEvent.click(screen.getByRole('button', { name: 'printerSettings.connectionRestore' }));
    expect(reconnectConnector).toHaveBeenCalledWith(5, 42);
  });

  it('requires preview and explicit confirmation before merging cards', async () => {
    previewMergeMock.mockResolvedValue({ allowed: true, source_name: 'My Voron', target_name: 'Main printer',
      target_id: 8, revision: 'a'.repeat(64), configurations: 1, connections: 1, history: 3 });
    const { onClose } = await renderModal();
    fireEvent.focus(screen.getByPlaceholderText('printerConnections.mergeChoose'));
    fireEvent.click(screen.getByText('Main printer · #8'));
    expect(mergeMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('printerConnections.previewMerge'));
    expect(await screen.findByText('printerConnections.mergeConfirm')).toBeInTheDocument();
    expect(previewMergeMock).toHaveBeenCalledWith(5, 8);
    expect(mergeMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('printerConnections.mergeAction'));
    await waitFor(() => expect(mergeMock).toHaveBeenCalledWith(5, 8, 'a'.repeat(64)));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });

  it('shows every connection bound to the physical printer', async () => {
    await renderModal({}, [
      {
        physical_printer_id: 5,
        connection_ref: 'moonraker-ref',
        provider: 'moonraker',
        display_endpoint: '192.168.0.122:7125',
        endpoint_shared: true,
        last_seen_at: '2026-08-13T20:00:00Z',
      },
      {
        physical_printer_id: 5,
        connection_ref: 'octoprint-ref',
        provider: 'octoprint',
        display_endpoint: 'workshop.local:5000',
        endpoint_shared: true,
        last_seen_at: '2026-08-13T20:01:00Z',
      },
    ]);

    expect(
      screen.getByText('presetSlots.connectionProvider.moonraker · 192.168.0.122:7125'),
    ).toBeInTheDocument();
    expect(
      screen.getByText('presetSlots.connectionProvider.octoprint · workshop.local:5000'),
    ).toBeInTheDocument();
  });

  it('keeps every separately detachable connection visible even when addresses are hidden', async () => {
    await renderModal({}, [
      {
        physical_printer_id: 5,
        connection_ref: 'octoprint-local-a',
        provider: 'octoprint',
        display_endpoint: null,
        endpoint_shared: false,
        last_seen_at: '2026-08-13T20:02:00Z',
      },
      {
        physical_printer_id: 5,
        connection_ref: 'octoprint-local-b',
        provider: 'octoprint',
        display_endpoint: null,
        endpoint_shared: false,
        last_seen_at: '2026-08-13T20:01:00Z',
      },
      {
        physical_printer_id: 5,
        connection_ref: null,
        provider: 'octoprint',
        display_endpoint: '192.168.31.200:5000',
        endpoint_shared: true,
        last_seen_at: '2026-08-08T20:00:00Z',
      },
    ]);

    expect(
      screen.getAllByText('presetSlots.connectionProvider.octoprint · 192.168.31.200:5000'),
    ).toHaveLength(1);
    expect(screen.getAllByRole('button', { name: /printerSettings.connectionDetach/ })).toHaveLength(3);
    fireEvent.click(screen.getAllByRole('button', { name: /printerSettings.connectionDetach/ })[0]);
    expect(detachBindingMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'printerSettings.connectionDetach' }));
    await waitFor(() => expect(detachBindingMock).toHaveBeenCalledWith(1, 5));
    expect(updateMock).not.toHaveBeenCalled();
    expect(setConfigurationsMock).not.toHaveBeenCalled();
  });

  it('restores a detached connection to the same printer without creating a card', async () => {
    await renderModal({}, [{ id: 91, physical_printer_id: 5, provider: 'moonraker',
      connection_ref: 'retained-ref', preset_name: 'Workshop', status: 'detached',
      last_seen_at: '2026-08-30T03:00:00Z' }]);
    expect(screen.getByText('printerSettings.noConnection')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /printerSettings.connectionDetach/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('printerSettings.detachedConnections'));
    fireEvent.click(screen.getByText('printerSettings.connectionRestore'));
    await waitFor(() => expect(assignBindingMock).toHaveBeenCalledWith(91, 5));
    expect(updateMock).not.toHaveBeenCalled();
  });

  it('keeps the connection visible when detachment fails', async () => {
    detachBindingMock.mockRejectedValueOnce(new Error('network'));
    await renderModal({}, [{ id: 91, physical_printer_id: 5, provider: 'moonraker',
      connection_ref: 'retained-ref', preset_name: 'Workshop', last_seen_at: '2026-08-30T03:00:00Z' }]);
    fireEvent.click(screen.getByRole('button', { name: /printerSettings.connectionDetach/ }));
    fireEvent.click(screen.getByRole('button', { name: 'printerSettings.connectionDetach' }));
    expect(await screen.findByText('printerSettings.connectionDetachError')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /printerSettings.connectionDetach/ })).toBeInTheDocument();
  });

  it('moves an observed Orca connection to this physical printer explicitly', async () => {
    await renderModal({}, [
      {
        id: 91,
        physical_printer_id: 8,
        physical_printer_name: 'Observed shell',
        connection_ref: 'orca-local-v1:account:workshop',
        preset_name: 'Workshop Voron 0.4',
        provider: 'moonraker',
        display_endpoint: null,
        endpoint_shared: false,
        last_seen_at: '2026-08-30T03:00:00Z',
      },
    ]);

    fireEvent.focus(screen.getByPlaceholderText('printerSettings.connectionSelect'));
    fireEvent.click(await screen.findByText(/Workshop Voron 0\.4/));
    fireEvent.click(screen.getByText('printerSettings.connectionAssign'));

    await waitFor(() => expect(assignBindingMock).toHaveBeenCalledWith(91, 5));
  });

  it('saves name and catalog model without touching configurations when unchanged', async () => {
    await renderModal();
    fireEvent.change(screen.getByDisplayValue('My Voron'), { target: { value: 'Big Red' } });
    fireEvent.click(screen.getByText('common.save'));

    await waitFor(() => expect(updateMock).toHaveBeenCalledWith(5, { name: 'Big Red', printer_id: 1 }));
    expect(setConfigurationsMock).not.toHaveBeenCalled();
  });

  it('detaches a configuration and persists the reduced set on save', async () => {
    await renderModal();
    fireEvent.click(screen.getByTitle('printerSettings.detach'));
    expect(screen.queryByText(/Voron 2\.4 350 · 0\.4/)).toBeNull();

    fireEvent.click(screen.getByText('common.save'));
    await waitFor(() => expect(setConfigurationsMock).toHaveBeenCalledWith(5, []));
  });

  it('attaches an available configuration and persists it on save', async () => {
    await renderModal();
    // Open the "attach" dropdown and pick the 0.6 configuration (id 11).
    fireEvent.focus(screen.getByPlaceholderText('printerSettings.attachConfiguration'));
    fireEvent.click(await screen.findByText(/Voron 2\.4 350 · 0\.6/));

    fireEvent.click(screen.getByText('common.save'));
    await waitFor(() =>
      expect(setConfigurationsMock).toHaveBeenCalledWith(5, [10, 11]),
    );
  });

  it('reports partial success when configurations fail after basics saved', async () => {
    setConfigurationsMock.mockRejectedValue(new Error('network'));
    const { onClose } = await renderModal();
    fireEvent.click(screen.getByTitle('printerSettings.detach')); // change configs
    fireEvent.click(screen.getByText('common.save'));

    await waitFor(() =>
      expect(screen.getByText('printerSettings.savePartialError')).toBeTruthy(),
    );
    expect(updateMock).toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
  });

  it('guards unsaved changes before closing', async () => {
    const { onClose } = await renderModal();
    fireEvent.change(screen.getByDisplayValue('My Voron'), { target: { value: 'Changed' } });
    fireEvent.click(screen.getByText('common.cancel'));

    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByText('unsavedGuard.title')).toBeTruthy();

    fireEvent.click(screen.getByText('unsavedGuard.confirm'));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });

  it('surfaces a save error and does not close', async () => {
    updateMock.mockRejectedValue({ response: { data: { detail: undefined } } });
    const { onClose } = await renderModal();
    fireEvent.click(screen.getByText('common.save'));

    await waitFor(() => expect(screen.getByText('printerSettings.saveError')).toBeTruthy());
    expect(onClose).not.toHaveBeenCalled();
  });
});
