import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { PrinterSetupWizard } from '../components/PrinterSetupWizard';
import type { PhysicalPrinter } from '../api/client';

const mocks = vi.hoisted(() => ({
  create: vi.fn(), setup: vi.fn(), plugin: vi.fn(), key: vi.fn(), embed: false,
  printers: vi.fn(), models: vi.fn(), model: vi.fn(), installed: vi.fn(),
  capabilities: ['printer-setup-v1'], adapterSetup: vi.fn(), edgeNodes: vi.fn(), bindings: vi.fn(),
  localSetup: undefined as undefined | ((state: { open: boolean }) => void),
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ user: { id: 1 } }) }));
vi.mock('../api/client', () => ({
  physicalPrintersAPI: { create: mocks.create, setupConnection: mocks.setup,
    list: mocks.printers, listInstalledCandidates: mocks.installed, listBindings: mocks.bindings },
  printersAPI: { list: mocks.models, get: mocks.model }, devicesAPI: { regenerateKey: mocks.key },
  edgeNodesAPI: { list: mocks.edgeNodes },
}));
vi.mock('../utils/pluginBridge', () => ({
  isPluginEmbed: () => mocks.embed, requestPrinterSetup: mocks.plugin,
  requestPluginCapabilities: vi.fn(),
  subscribeToPluginCapabilities: (cb: (caps: Set<string>) => void) => {
    cb(new Set(mocks.capabilities)); return () => {};
  },
  subscribeToLocalPrinterSetup: (cb: (state: { open: boolean }) => void) => {
    mocks.localSetup = cb;
    return () => { if (mocks.localSetup === cb) mocks.localSetup = undefined; };
  },
}));
vi.mock('../components/presetSlots/adapters', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../components/presetSlots/adapters')>();
  return { ...actual, feedAdapterFor: (id: string) => ({ ...actual.feedAdapterFor(id),
    renderSetup: (context: unknown) => { mocks.adapterSetup(context); return <div data-testid="adapter-setup">{id}</div>; } }) };
});
vi.mock('../components/presetSlots/EdgeConnectionSetup', () => ({ EdgeConnectionSetup: () => <div>edge-setup</div> }));

const saved = { id: 7, name: 'Workshop', printer_profile_ids: [], material_systems: [], connectors: [] } as unknown as PhysicalPrinter;
const probe = { ok: true, probeId: 'probe-1', provider: 'happy_hare', gateCount: 4,
  connection: { source_instance_id: 'local-desktop-source', connection_ref: 'ref-1',
    origin: 'orca_profile', provider: 'moonraker', endpoint_token: 'a'.repeat(64) } };

function show(physicalPrinter?: PhysicalPrinter, initialPrinterId?: number) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return { client, ...render(<QueryClientProvider client={client}>
    <PrinterSetupWizard onClose={vi.fn()} physicalPrinter={physicalPrinter} initialPrinterId={initialPrinterId} />
  </QueryClientProvider>) };
}
async function namePrinter() {
  await waitFor(() => expect(screen.getByText('printerSetup.newDevice')).not.toBeDisabled());
  fireEvent.click(screen.getByText('printerSetup.newDevice'));
  fireEvent.change(screen.getByLabelText('printerSetup.name'), { target: { value: 'Workshop' } });
  fireEvent.click(screen.getByRole('button', { name: 'printerSetup.stepper.next' }));
}
function chooseMoonraker() {
  fireEvent.focus(screen.getByLabelText('printerSetup.connectionType'));
  fireEvent.click(screen.getByText('printerSetup.connections.moonraker'));
}
function goNext() {
  fireEvent.click(screen.getByRole('button', { name: 'printerSetup.stepper.next' }));
}
function savePrinter() {
  for (let i = 0; i < 3; i += 1) {
    const next = screen.queryByRole('button', { name: 'printerSetup.stepper.next' });
    if (!next) break;
    fireEvent.click(next);
  }
  fireEvent.click(screen.getByRole('button', { name: /^printerSetup\.(save|connect|saveAndConnect)$/ }));
}

describe('PrinterSetupWizard', () => {
  beforeEach(() => {
    vi.clearAllMocks(); localStorage.clear(); sessionStorage.clear(); mocks.embed = false;
    mocks.localSetup = undefined;
    mocks.capabilities = ['printer-setup-v1'];
    window.history.replaceState({}, '');
    mocks.create.mockResolvedValue(saved); mocks.setup.mockResolvedValue(saved);
    mocks.printers.mockResolvedValue([]); mocks.models.mockResolvedValue({ items: [] }); mocks.installed.mockResolvedValue([]);
    mocks.model.mockResolvedValue(null);
    // Most flows below are for someone who already runs an FH Edge.
    mocks.edgeNodes.mockResolvedValue([{ id: 1, name: 'Workshop Edge' }]);
    mocks.bindings.mockResolvedValue([]);
  });
  it('creates a usable manual printer and feed system without a plugin or Edge', async () => {
    show();
    expect(screen.getByText('printerSetup.target')).toBeInTheDocument();
    expect(screen.queryByText('printerSetup.routes.edge')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('printerSetup.feedSystem')).not.toBeInTheDocument();
    await namePrinter();
    expect(screen.getByText('printerSetup.manualHint')).toBeInTheDocument();
    savePrinter();
    await screen.findByText('printerSetup.saved');
    expect(mocks.create).toHaveBeenCalledWith(expect.objectContaining({
      name: 'Workshop', request_id: expect.any(String),
      material_system: expect.objectContaining({ provider: 'manual', slot_count: 1 }),
    }));
    expect(mocks.plugin).not.toHaveBeenCalled(); expect(mocks.key).not.toHaveBeenCalled();
  });
  it('reopens and retries the exact unacknowledged request', async () => {
    mocks.create.mockRejectedValueOnce(new Error('response lost'));
    mocks.create.mockResolvedValueOnce({ ...saved, material_systems: [{ provider: 'manual' }] });
    const view = show(); await namePrinter();
    chooseMoonraker();
    fireEvent.click(screen.getByText('printerSetup.routes.edge'));
    savePrinter();
    await screen.findByRole('alert');
    const payload = mocks.create.mock.calls[0][0];
    view.unmount(); show();
    expect(screen.getByText('printerSetup.resume')).toBeInTheDocument();
    fireEvent.click(screen.getByText('printerSetup.resumeButton'));
    await screen.findByText('printerSetup.saved');
    expect(mocks.create.mock.calls[1][0]).toEqual(payload);
    expect(localStorage.getItem('fh-printer-setup-1')).toBeNull();
    expect(window.history.state.fhPrinterSetup).toBeUndefined();
    expect(screen.getByText('edge-setup')).toBeInTheDocument();
  });
  it('still saves when embedded browser storage is denied', async () => {
    const storage = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('Blocked', 'SecurityError');
    });
    try {
      show(); await namePrinter(); savePrinter();
      await screen.findByText('printerSetup.saved');
      expect(mocks.create).toHaveBeenCalledTimes(1);
    } finally { storage.mockRestore(); }
  });
  it('does not send creation when neither storage nor history can retain the request', async () => {
    const deny = () => { throw new DOMException('Blocked', 'SecurityError'); };
    const storage = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(deny);
    const history = vi.spyOn(window.history, 'replaceState').mockImplementation(deny);
    try {
      show(); await namePrinter(); savePrinter();
      expect(await screen.findByRole('alert')).toHaveTextContent('printerSetup.recoveryUnavailable');
      expect(mocks.create).not.toHaveBeenCalled();
      expect(screen.queryByText('printerSetup.resume')).not.toBeInTheDocument();
    } finally { storage.mockRestore(); history.mockRestore(); }
  });
  it('does not offer Edge for an unsupported existing feed system or block manual tracking', async () => {
    show({ ...saved, material_systems: [{ provider: 'octoprint', slots: [] }] } as unknown as PhysicalPrinter);
    expect(screen.queryByText('printerSetup.routes.edge')).not.toBeInTheDocument();
    savePrinter();
    await screen.findByText('printerSetup.saved');
    expect(mocks.setup).toHaveBeenCalledWith(7, expect.not.objectContaining({ material_system: expect.anything() }));
    expect(mocks.create).not.toHaveBeenCalled();
    expect(screen.queryByText('edge-setup')).not.toBeInTheDocument();
  });
  it('blocks a selected Edge route if refreshed data reveals an unsupported system', async () => {
    const { client } = show(saved);
    chooseMoonraker();
    fireEvent.click(screen.getByText('printerSetup.routes.edge'));
    await waitFor(() => expect(client.isFetching({ queryKey: ['physical-printers'] })).toBe(0));
    await act(async () => {
      client.setQueryData(['physical-printers'], [{ ...saved, material_systems: [{ provider: 'octoprint', slots: [] }] }]);
    });
    expect(screen.getByText('printerSetup.routes.edge')).toHaveAttribute('aria-pressed', 'true');
    await waitFor(() => expect(screen.getByText('printerSetup.routes.edge')).toBeDisabled());
    expect(screen.getByRole('button', { name: 'printerSetup.stepper.next' })).toBeDisabled();
    fireEvent.submit(screen.getByRole('button', { name: 'printerSetup.stepper.next' }).closest('form')!);
    expect(mocks.setup).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('printerSetup.routes.manual'));
    expect(screen.getByRole('button', { name: 'printerSetup.stepper.next' })).not.toBeDisabled();
  });
  it('allows correcting a rejected request without reusing its frozen payload', async () => {
    mocks.create.mockRejectedValueOnce({ response: { status: 422 } });
    show(); await namePrinter(); savePrinter();
    await screen.findByRole('alert');
    expect(screen.queryByText('printerSetup.resume')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'printerSetup.save' })).not.toBeDisabled();
  });
  it('attaches to the explicitly selected existing printer instead of creating a card', async () => {
    show(saved);
    savePrinter();
    await screen.findByText('printerSetup.saved');
    expect(mocks.setup).toHaveBeenCalledWith(7, expect.any(Object));
    expect(mocks.create).not.toHaveBeenCalled();
  });
  it('offers manual fallback immediately when local plugin capabilities are unavailable', async () => {
    show(); await namePrinter();
    chooseMoonraker();
    fireEvent.click(screen.getByText('printerSetup.routes.orca'));
    expect(screen.getByText('printerSetup.pluginUnavailable')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'printerSetup.stepper.next' })).toBeDisabled();
    fireEvent.click(screen.getByText('printerSetup.routes.manual'));
    expect(screen.getByRole('button', { name: 'printerSetup.stepper.next' })).not.toBeDisabled();
  });
  it('retries activation, not printer creation, after a failed first snapshot', async () => {
    mocks.embed = true;
    mocks.plugin.mockImplementation(async (op: string) => op === 'list'
      ? { ok: true, candidates: [{ label: 'Local Voron', connectionRef: 'ref-1' }] }
      : op === 'probe' ? probe : { ok: false });
    show(); await namePrinter(); chooseMoonraker(); fireEvent.click(screen.getByText('printerSetup.routes.orca'));
    fireEvent.click(await screen.findByText('Local Voron'));
    await screen.findByText('printerSetup.detectedHappyHare');
    savePrinter();
    await screen.findByText('printerSetup.savedConnectionFailed');
    mocks.plugin.mockResolvedValue({ ok: true, observed: true });
    fireEvent.click(screen.getByText('printerSetup.retryConnection'));
    await screen.findByText('printerSetup.observed');
    expect(mocks.create).toHaveBeenCalledTimes(1);
    expect(mocks.plugin).toHaveBeenLastCalledWith('activate', { probeId: 'probe-1', physicalPrinterId: 7 });
  });
  it('does not offer a local connection already belonging to another selected card', async () => {
    mocks.embed = true;
    mocks.plugin.mockResolvedValue({ ok: true, candidates: [{ label: 'Other', connectionRef: 'ref-2', physicalPrinterId: 9 }] });
    show(saved); chooseMoonraker(); fireEvent.click(screen.getByText('printerSetup.routes.orca'));
    await waitFor(() => expect(mocks.plugin).toHaveBeenCalledTimes(1));
    expect(screen.queryByText('Other')).not.toBeInTheDocument();
    expect(mocks.setup).not.toHaveBeenCalled();
  });
  it('selects an already added printer without presenting its Orca connection as another printer', async () => {
    mocks.embed = true;
    mocks.printers.mockResolvedValue([saved]);
    mocks.plugin.mockImplementation(async (op: string) => op === 'list'
      ? { ok: true, candidates: [{ label: 'Same Workshop connection', connectionRef: 'ref-1', physicalPrinterId: 7 }] }
      : op === 'probe' ? probe : { ok: true, observed: true });
    show();
    const existing = await screen.findByRole('button', { name: /Workshop —/ });
    await waitFor(() => expect(existing).not.toBeDisabled());
    expect(screen.queryByText('Same Workshop connection')).not.toBeInTheDocument();
    fireEvent.click(existing);
    await screen.findByText('printerSetup.detectedHappyHare');
    expect(mocks.plugin).toHaveBeenCalledWith('probe', expect.objectContaining({
      connectionRef: 'ref-1',
      copy: expect.objectContaining({ apiKey: 'printerSetup.apiKey', submit: 'printerSetup.check' }),
    }));
    savePrinter();
    await screen.findByText('printerSetup.observed');
    expect(mocks.setup).toHaveBeenCalledWith(7, expect.any(Object));
    expect(mocks.create).not.toHaveBeenCalled();
  });
  it('offers a new Orca connection before any integration choice and retains its target after a failed probe', async () => {
    mocks.embed = true;
    mocks.plugin.mockImplementation(async (op: string) => op === 'list'
      ? { ok: true, candidates: [{ label: 'Workshop connection', connectionRef: 'ref-1', physicalPrinterId: 7 }] }
      : { ok: false, code: 'unreachable' });
    show();
    expect(screen.queryByText('printerSetup.routes.orca')).not.toBeInTheDocument();
    fireEvent.click(await screen.findByText('Workshop connection'));
    await screen.findByRole('alert');
    expect(screen.getByRole('button', { name: 'printerSetup.stepper.next' })).toBeDisabled();
    fireEvent.click(screen.getByText('printerSetup.routes.manual')); savePrinter();
    await screen.findByText('printerSetup.saved');
    expect(mocks.setup).toHaveBeenCalledWith(7, expect.any(Object));
    expect(mocks.create).not.toHaveBeenCalled();
  });
  it('does not create on selection and clears an existing target when going back to manual addition', async () => {
    mocks.printers.mockResolvedValue([saved]);
    show();
    fireEvent.click(await screen.findByRole('button', { name: /Workshop —/ }));
    expect(mocks.setup).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('printerSetup.back'));
    fireEvent.submit(screen.getByText('printerSetup.newDevice').closest('form')!);
    expect(mocks.create).not.toHaveBeenCalled();
    await namePrinter(); savePrinter();
    await screen.findByText('printerSetup.saved');
    expect(mocks.create).toHaveBeenCalledTimes(1); expect(mocks.setup).not.toHaveBeenCalled();
  });
  it('uses a catalog model as details for a manual printer, not as a detected connection', async () => {
    mocks.models.mockResolvedValue({ items: [{ id: 10, name: 'Voron 2.4' }] });
    show();
    expect(mocks.models).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('printerSetup.newDevice'));
    await waitFor(() => expect(mocks.models).toHaveBeenCalled());
    fireEvent.focus(screen.getByPlaceholderText('addPrinter.modelPlaceholder'));
    fireEvent.click(await screen.findByRole('button', { name: 'Voron 2.4' }));
    expect(screen.getByLabelText('printerSetup.name')).toHaveValue('Voron 2.4');
    expect(mocks.create).not.toHaveBeenCalled();
    savePrinter(); await screen.findByText('printerSetup.saved');
    expect(mocks.create).toHaveBeenCalledWith(expect.objectContaining({ printer_id: 10, name: 'Voron 2.4' }));
    expect(mocks.plugin).not.toHaveBeenCalled();
  });
  it('keeps manual addition available while Orca inventory is slow or fails', async () => {
    mocks.embed = true;
    let finishList!: (result: unknown) => void;
    mocks.plugin.mockReturnValue(new Promise((resolve) => { finishList = resolve; }));
    show();
    expect(screen.getByText('printerSetup.loadingConnections')).toBeInTheDocument();
    expect(screen.getByText('printerSetup.newDevice')).not.toBeDisabled();
    await namePrinter();
    await act(async () => { finishList({ ok: false, code: 'unreachable' }); });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    savePrinter(); await screen.findByText('printerSetup.saved');
    expect(mocks.create).toHaveBeenCalledTimes(1);
  });
  it('keeps wizard fields mounted while the trusted local setup dialog owns input', async () => {
    mocks.embed = true;
    mocks.plugin.mockResolvedValue({ ok: true, candidates: [] });
    show();
    fireEvent.click(screen.getByText('printerSetup.newDevice'));
    const nameInput = screen.getByLabelText('printerSetup.name');
    fireEvent.change(nameInput, { target: { value: 'Workshop field draft' } });
    const dialog = screen.getByRole('dialog');
    const overlay = dialog.parentElement?.parentElement as HTMLElement;

    act(() => mocks.localSetup?.({ open: true }));
    expect(overlay).toHaveStyle({ visibility: 'hidden' });
    expect(overlay).toHaveAttribute('aria-hidden', 'true');
    expect(dialog).toBeInTheDocument();
    expect(nameInput).toBeInTheDocument();

    act(() => mocks.localSetup?.({ open: false }));
    expect(overlay).not.toHaveStyle({ visibility: 'hidden' });
    expect(overlay).not.toHaveAttribute('aria-hidden');
    expect(screen.getByLabelText('printerSetup.name')).toBe(nameInput);
    expect(nameInput).toHaveValue('Workshop field draft');
  });

  it('keeps partial discovery results and offers a bounded retry or manual path', async () => {
    mocks.embed = true;
    mocks.capabilities = ['printer-setup-v1', 'printer-discovery-v1'];
    mocks.plugin.mockResolvedValue({
      ok: true,
      discoveryComplete: false,
      candidates: [{
        label: 'Bambu Lab X1C nearby', connectionRef: 'opaque-bambu-ref', physicalPrinterId: null,
        provider: 'bambu', printerModel: 'Bambu Lab X1C', source: 'network',
      }, {
        label: 'Voron profile', connectionRef: 'profile-moonraker-ref', physicalPrinterId: null,
        provider: 'moonraker', printerModel: 'Voron 2.4', source: 'profile',
      }],
    });

    show();

    expect(await screen.findByText('Bambu Lab X1C nearby')).toBeInTheDocument();
    expect(screen.getByText(/printerSetup\.sources\.network/)).toBeInTheDocument();
    expect(screen.getByText(/printerSetup\.sources\.profile/)).toBeInTheDocument();
    expect(screen.getByText('printerSetup.searchIncomplete')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /printerSetup.retrySearch/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'printerSetup.manualFallback' })).toBeInTheDocument();
    expect(screen.queryByText('printerSetup.noDiscoveredPrinters')).not.toBeInTheDocument();
  });

  it('shows a calm manual fallback when local discovery is cancelled', async () => {
    mocks.embed = true;
    mocks.capabilities = ['printer-setup-v1', 'printer-discovery-v1'];
    mocks.plugin.mockResolvedValue({ ok: false, code: 'cancelled', discoveryComplete: false, candidates: [] });

    show();

    expect(await screen.findByText('printerSetup.searchCancelled')).toHaveAttribute('role', 'status');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'printerSetup.manualFallback' }));
    expect(screen.getByLabelText('printerSetup.name')).toBeInTheDocument();
  });

  it('routes a selected network Bambu reference to local pairing without a Moonraker probe', async () => {
    const connected = { ...saved, printer_id: 10, material_systems: [{
      id: 21, name: 'Bambu Lab', provider: 'bambu', kind: 'mmu', slots: [], capabilities: [],
    }] } as unknown as PhysicalPrinter;
    mocks.embed = true;
    mocks.capabilities = ['printer-setup-v1', 'printer-discovery-v1'];
    mocks.create.mockResolvedValue(connected);
    mocks.installed.mockResolvedValue([{
      model: 'Bambu Lab X1C', printer_id: 10, printer_profile_id: 101,
      catalog_name: 'Bambu Lab X1C', last_seen_at: '2026-09-05T00:00:00Z',
    }]);
    mocks.plugin.mockResolvedValue({
      ok: true,
      discoveryComplete: true,
      candidates: [{
        label: 'Workshop X1C', connectionRef: 'opaque-bambu-ref', physicalPrinterId: null,
        provider: 'bambu', printerModel: 'Bambu Lab X1C', source: 'network',
      }],
    });

    show();
    fireEvent.click(await screen.findByText('Workshop X1C'));
    await waitFor(() => expect(mocks.installed).toHaveBeenCalled());
    await act(async () => undefined);
    expect(screen.getByText('printerSetup.routes.orca')).toHaveAttribute('aria-pressed', 'true');
    savePrinter();

    await screen.findByTestId('adapter-setup');
    expect(mocks.plugin.mock.calls.map((call) => call[0])).toEqual(['list']);
    expect(mocks.create).toHaveBeenCalledWith(expect.objectContaining({
      printer_id: 10,
      printer_profile_ids: [101],
      material_system: expect.objectContaining({ provider: 'bambu' }),
    }));
    expect(mocks.create.mock.calls[0][0]).not.toHaveProperty('connectionRef');
    expect(mocks.adapterSetup).toHaveBeenCalledWith(expect.objectContaining({
      autoConnect: true,
      connectionRef: 'opaque-bambu-ref',
    }));
  });

  it('keeps discovered choices across Back and carries the newly selected Bambu reference through model selection', async () => {
    const connected = { ...saved, printer_id: 10, material_systems: [{
      id: 21, name: 'Bambu Lab', provider: 'bambu', kind: 'mmu', slots: [], capabilities: [],
    }] } as unknown as PhysicalPrinter;
    mocks.embed = true;
    mocks.capabilities = ['printer-setup-v1', 'printer-discovery-v1'];
    mocks.create.mockResolvedValue(connected);
    mocks.models.mockResolvedValue({ items: [{
      id: 10, name: 'Bambu Lab X1 Carbon', manufacturer: 'Bambu Lab',
    }] });
    mocks.plugin.mockResolvedValue({
      ok: true,
      discoveryComplete: true,
      candidates: [{
        label: 'Workshop X1C A', connectionRef: 'opaque-bambu-a', physicalPrinterId: null,
        provider: 'bambu', printerModel: 'Bambu Lab X1 Carbon', source: 'network',
      }, {
        label: 'Workshop X1C B', connectionRef: 'opaque-bambu-b', physicalPrinterId: null,
        provider: 'bambu', printerModel: 'Bambu Lab X1 Carbon', source: 'network',
      }],
    });

    show();
    fireEvent.click(await screen.findByText('Workshop X1C A'));
    fireEvent.click(screen.getByText('printerSetup.back'));

    expect(await screen.findByText('Workshop X1C A')).toBeInTheDocument();
    expect(screen.getByText('Workshop X1C B')).toBeInTheDocument();
    expect(mocks.plugin.mock.calls.map((call) => call[0])).toEqual(['list']);

    fireEvent.click(screen.getByText('Workshop X1C B'));
    expect(screen.getByText('Workshop X1C B')).toBeInTheDocument();
    savePrinter();

    await screen.findByTestId('adapter-setup');
    expect(mocks.plugin.mock.calls.map((call) => call[0])).toEqual(['list']);
    expect(mocks.create).toHaveBeenCalledWith(expect.objectContaining({
      name: 'Workshop X1C B',
      material_system: expect.objectContaining({ provider: 'bambu' }),
    }));
    expect(mocks.create.mock.calls[0][0]).not.toHaveProperty('connectionRef');
    expect(mocks.adapterSetup).toHaveBeenCalledWith(expect.objectContaining({
      autoConnect: true,
      connectionRef: 'opaque-bambu-b',
    }));
  });

  it('routes a discovered OctoPrint device to its native onboarding without a probe', async () => {
    const connected = { ...saved, material_systems: [{
      id: 22, name: 'OctoPrint', provider: 'octoprint', kind: 'direct_feed', slots: [], capabilities: [],
    }] } as unknown as PhysicalPrinter;
    mocks.embed = true;
    mocks.capabilities = ['printer-setup-v1', 'printer-discovery-v1'];
    mocks.create.mockResolvedValue(connected);
    mocks.plugin.mockResolvedValue({ ok: true, discoveryComplete: true, candidates: [{
      label: 'Workshop OctoPrint', connectionRef: 'opaque-octo-ref', physicalPrinterId: null,
      provider: 'octoprint', source: 'network',
    }] });

    show();
    fireEvent.click(await screen.findByText('Workshop OctoPrint'));

    expect(screen.getByText('printerSetup.routes.native')).toHaveAttribute('aria-pressed', 'true');
    savePrinter();
    await screen.findByTestId('adapter-setup');
    expect(mocks.plugin.mock.calls.map((call) => call[0])).toEqual(['list']);
    expect(mocks.create).toHaveBeenCalledWith(expect.objectContaining({
      material_system: expect.objectContaining({ provider: 'octoprint' }),
    }));
    expect(mocks.adapterSetup).toHaveBeenCalledWith(expect.objectContaining({ autoConnect: false }));
  });

  it('uses Bambu equipment choices without offering unrelated connections or requiring AMS', async () => {
    mocks.models.mockResolvedValue({ items: [{ id: 10, name: 'Bambu Lab P1S', manufacturer: 'Bambu Lab' }] });
    show(); fireEvent.click(screen.getByText('printerSetup.newDevice'));
    fireEvent.focus(screen.getByLabelText('printerSetup.model'));
    fireEvent.click(await screen.findByRole('button', { name: 'Bambu Lab P1S' }));
    goNext();
    // A Bambu printer links through OrcaSlicer or, without it running, through FH Edge.
    expect(screen.getByText('printerSetup.routes.edge')).toBeInTheDocument();
    expect(screen.queryByText('printerSetup.connections.octoprint')).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('printerSetup.routes.manual'));
    goNext();
    expect(screen.getByLabelText('printerSetup.feed.label')).toHaveValue('printerSetup.feed.noAms');
    savePrinter(); await screen.findByText('printerSetup.saved');
    expect(mocks.create).toHaveBeenCalledWith(expect.objectContaining({ material_system: expect.objectContaining({
      provider: 'bambu', kind: 'direct_feed', slots: [{ provider_index: 255, kind: 'external' }],
    }) }));
    expect(mocks.plugin).not.toHaveBeenCalled();
    expect(screen.queryByTestId('adapter-setup')).not.toBeInTheDocument();
  });

  it('offers OrcaSlicer first to someone without an FH Edge and says what Edge needs', async () => {
    mocks.edgeNodes.mockResolvedValue([]);
    mocks.models.mockResolvedValue({ items: [{ id: 11, name: 'Flashforge Creator 5 Pro', manufacturer: 'Flashforge' }] });
    show(); fireEvent.click(screen.getByText('printerSetup.newDevice'));
    await waitFor(() => expect(mocks.edgeNodes).toHaveBeenCalled());
    fireEvent.focus(screen.getByLabelText('printerSetup.model'));
    fireEvent.click(await screen.findByRole('button', { name: 'Flashforge Creator 5 Pro' }));
    goNext();

    expect(screen.getByText('printerSetup.routes.orca')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByText('printerSetup.edgeNeedsInstall')).not.toBeInTheDocument();
    // Edge stays selectable: the first Edge is paired from this very screen.
    fireEvent.click(screen.getByText('printerSetup.routes.edge'));
    expect(screen.getByText('printerSetup.edgeNeedsInstall')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'printerSetup.edgeInstallLink' })).toHaveAttribute('href', '/download/edge#edge-install');
  });

  it('does not take an Octo/Klipper profile for OctoPrint and shows the Klipper found behind it', async () => {
    mocks.embed = true;
    mocks.capabilities = ['printer-setup-v1', 'printer-discovery-v1'];
    mocks.printers.mockResolvedValue([saved]);
    mocks.bindings.mockResolvedValue([{
      id: 3, physical_printer_id: 7, provider: 'octoprint', status: 'bound',
      connection_ref: 'opaque-octo-ref', preset_name: 'Snapmaker U1', display_endpoint: 'u1.local',
    }]);
    mocks.plugin.mockResolvedValue({ ok: true, discoveryComplete: true, candidates: [{
      label: 'Snapmaker U1 profile', connectionRef: 'opaque-octo-ref', physicalPrinterId: 7,
      provider: 'octoprint', source: 'orca',
    }, {
      label: 'Snapmaker U1 Klipper', connectionRef: 'local-u1', physicalPrinterId: null,
      provider: 'moonraker', printerModel: 'Snapmaker U1', source: 'profile',
    }] });

    show(saved);

    expect(await screen.findByText('printerSetup.octoKlipperHint')).toBeInTheDocument();
    // Nothing was chosen for the person: the OctoPrint bridge is not preselected.
    expect(screen.queryByText('printerSetup.routes.native')).not.toBeInTheDocument();
  });

  it('creates a Flashforge station for Edge so pairing uses the Flashforge provider', async () => {
    mocks.models.mockResolvedValue({ items: [{ id: 11, name: 'Flashforge Creator 5 Pro', manufacturer: 'Flashforge' }] });
    mocks.create.mockResolvedValueOnce({ ...saved, material_systems: [{ provider: 'flashforge', kind: 'mmu', slots: [] }] });
    show(); fireEvent.click(screen.getByText('printerSetup.newDevice'));
    fireEvent.focus(screen.getByLabelText('printerSetup.model'));
    fireEvent.click(await screen.findByRole('button', { name: 'Flashforge Creator 5 Pro' }));
    goNext();
    // In a browser the plugin cannot link the printer, so Edge is the route offered first.
    expect(screen.getByText('printerSetup.routes.edge')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByText('printerSetup.routes.orca')).toHaveAttribute('aria-pressed', 'false');
    savePrinter(); await screen.findByText('edge-setup');
    expect(mocks.create).toHaveBeenCalledWith(expect.objectContaining({ material_system: expect.objectContaining({
      provider: 'flashforge', kind: 'mmu',
      slots: [0, 1, 2, 3].map((provider_index) => ({ provider_index, kind: 'slot' })),
    }) }));
    expect(mocks.plugin).not.toHaveBeenCalled();
  });

  it('links a Flashforge printer found in OrcaSlicer through the plugin right after saving', async () => {
    mocks.embed = true;
    mocks.plugin.mockResolvedValueOnce({ ok: true, candidates: [
      { connectionRef: 'ff_ref', label: 'Creator 5 Pro 0.4', physicalPrinterId: null, provider: 'flashforge', source: 'profile' },
    ] });
    mocks.create.mockResolvedValueOnce({ ...saved, material_systems: [{ id: 9, provider: 'flashforge', kind: 'mmu', slots: [] }] });
    show(); fireEvent.click(await screen.findByText('Creator 5 Pro 0.4'));
    expect(await screen.findByText('printerSetup.routes.orca')).toHaveAttribute('aria-pressed', 'true');
    savePrinter(); await screen.findByTestId('adapter-setup');
    // The card that pairs the printer receives the local reference chosen above.
    expect(mocks.adapterSetup).toHaveBeenCalledWith(expect.objectContaining({
      autoConnect: true, connectionRef: 'ff_ref',
    }));
  });

  it('connects OctoPrint natively and keeps the feed layout independent of the connection', async () => {
    show(); await namePrinter();
    fireEvent.focus(screen.getByLabelText('printerSetup.connectionType'));
    fireEvent.click(screen.getByText('printerSetup.connections.octoprint'));
    expect(screen.getByText('printerSetup.routes.native')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByText('printerSetup.routes.orca')).not.toBeInTheDocument();
    expect(screen.queryByText('printerSetup.routes.edge')).not.toBeInTheDocument();
    goNext();
    fireEvent.focus(screen.getByLabelText('printerSetup.feed.label'));
    fireEvent.click(screen.getByText('printerSetup.feed.tools'));
    savePrinter(); await screen.findByText('printerSetup.saved');
    expect(mocks.create).toHaveBeenCalledWith(expect.objectContaining({ material_system: expect.objectContaining({
      provider: 'octoprint', kind: 'multi_tool', slots: [
        { provider_index: 0, kind: 'tool' }, { provider_index: 1, kind: 'tool' },
      ],
    }) }));
    expect(mocks.plugin).not.toHaveBeenCalled();
  });

  it('creates manually declared Happy Hare gates and bypass without generating a key or requiring Edge', async () => {
    show(); await namePrinter();
    goNext();
    fireEvent.focus(screen.getByLabelText('printerSetup.feed.label'));
    fireEvent.click(screen.getByText('presetSlots.feedSystem.happy_hare'));
    fireEvent.change(screen.getByLabelText('printerSetup.feed.gateCount'), { target: { value: '8' } });
    fireEvent.click(screen.getByLabelText('printerSetup.feed.bypass'));
    savePrinter(); await screen.findByText('printerSetup.saved');
    const system = mocks.create.mock.calls[0][0].material_system;
    expect(system).toMatchObject({ provider: 'happy_hare', kind: 'mmu' });
    expect(system.slots).toHaveLength(9);
    expect(system.slots[8]).toEqual({ provider_index: 1023, kind: 'bypass' });
    expect(mocks.key).not.toHaveBeenCalled(); expect(mocks.plugin).not.toHaveBeenCalled();
  });

  it.each(['orca', 'edge'] as const)('keeps the %s route when adding Happy Hare to Moonraker', async (route) => {
    show(); await namePrinter(); chooseMoonraker();
    fireEvent.click(screen.getByText('printerSetup.routes.' + route));
    expect(screen.getByText('printerSetup.routes.' + route)).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByLabelText('printerSetup.connectionType')).toHaveValue('printerSetup.connections.moonraker');
    if (route === 'edge') {
      goNext();
      fireEvent.focus(screen.getByLabelText('printerSetup.feed.label'));
      fireEvent.click(screen.getByText('presetSlots.feedSystem.happy_hare'));
      fireEvent.change(screen.getByLabelText('printerSetup.feed.gateCount'), { target: { value: '8' } });
      savePrinter(); await screen.findByText('printerSetup.saved');
      expect(mocks.create.mock.calls[0][0].material_system).toMatchObject({ provider: 'happy_hare', kind: 'mmu' });
      expect(mocks.create.mock.calls[0][0].material_system.slots).toHaveLength(8);
    }
  });

  it('keeps an unknown model usable without silently picking a connection or turning independent tools into an MMU', async () => {
    show(); await namePrinter();
    expect(screen.getByLabelText('printerSetup.connectionType')).toHaveValue('');
    expect(screen.queryByText('printerSetup.routes.edge')).not.toBeInTheDocument();
    goNext();
    fireEvent.focus(screen.getByLabelText('printerSetup.feed.label'));
    fireEvent.click(screen.getByText('printerSetup.feed.tools'));
    savePrinter(); await screen.findByText('printerSetup.saved');
    expect(mocks.create.mock.calls[0][0].material_system).toMatchObject({ provider: 'manual', kind: 'multi_tool' });
  });

  it('applies model-specific options when opened from a saved printer configuration outside the search page', async () => {
    mocks.model.mockResolvedValue({ id: 99, name: 'Bambu Lab X1C', manufacturer: 'Bambulab' });
    show(undefined, 99);
    fireEvent.change(screen.getByLabelText('printerSetup.name'), { target: { value: 'Bambu Lab X1C' } });
    goNext();
    await waitFor(() => expect(screen.getByLabelText('printerSetup.connectionType')).toHaveValue('printerSetup.connections.bambu'));
    // Outside OrcaSlicer the plugin cannot pair, so the route that can work is offered first.
    expect(screen.getByText('printerSetup.routes.edge')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByText('printerSetup.routes.orca')).toBeInTheDocument();
    goNext();
    expect(screen.getByLabelText('printerSetup.feed.label')).toHaveValue('printerSetup.feed.noAms');
  });

  it('restores a zero-slot Happy Hare card manually instead of sending an empty map', async () => {
    show({ ...saved, material_systems: [{ id: 4, provider: 'happy_hare', kind: 'mmu', slots: [] }] } as unknown as PhysicalPrinter);
    goNext();
    fireEvent.click(screen.getByText('printerSetup.feed.edit'));
    expect(screen.getByLabelText('printerSetup.feed.gateCount')).not.toBeDisabled();
    fireEvent.change(screen.getByLabelText('printerSetup.feed.gateCount'), { target: { value: '8' } });
    savePrinter(); await screen.findByText('printerSetup.saved');
    const payload = mocks.setup.mock.calls[0][1];
    expect(payload.material_system).toBeUndefined();
    expect(payload.material_system_update.slots).toHaveLength(8);
    expect(payload.material_system_update.expected_slots).toEqual([]);
  });

  it('uses the known model when configuring an already imported printer without a feed system', async () => {
    mocks.model.mockResolvedValue({ id: 99, name: 'Bambu Lab P1S', manufacturer: 'Bambulab' });
    show({ ...saved, printer_id: 99 });
    await waitFor(() => expect(screen.getByLabelText('printerSetup.connectionType')).toHaveValue('printerSetup.connections.bambu'));
    expect(screen.getByText('printerSetup.routes.edge')).toBeInTheDocument();
    goNext();
    expect(screen.getByLabelText('printerSetup.feed.label')).toHaveValue('printerSetup.feed.noAms');
    savePrinter(); await screen.findByText('printerSetup.saved');
    expect(mocks.setup.mock.calls[0][0]).toBe(saved.id);
    expect(mocks.setup.mock.calls[0][1].material_system.provider).toBe('bambu');
    expect(mocks.create).not.toHaveBeenCalled();
  });

  it('does not overwrite a manual feed choice when catalog suggestions arrive late', async () => {
    let resolveModel!: (model: unknown) => void;
    mocks.model.mockReturnValue(new Promise((resolve) => { resolveModel = resolve; }));
    show(undefined, 99);
    fireEvent.change(screen.getByLabelText('printerSetup.name'), { target: { value: 'Custom Bambu' } });
    goNext();
    goNext();
    fireEvent.focus(screen.getByLabelText('printerSetup.feed.label'));
    fireEvent.click(screen.getByText('printerSetup.feed.tools'));
    await act(async () => resolveModel({ id: 99, name: 'Bambu Lab X1C', manufacturer: 'Bambulab' }));
    expect(screen.getByLabelText('printerSetup.feed.label')).toHaveValue('printerSetup.feed.tools');
    savePrinter(); await screen.findByText('printerSetup.saved');
    expect(mocks.create.mock.calls[0][0].material_system).toMatchObject({ provider: 'manual', kind: 'multi_tool' });
  });

  it('does not guess which of two local connections should be checked', async () => {
    mocks.embed = true;
    mocks.plugin.mockResolvedValue({ ok: true, candidates: [
      { label: 'Front port', connectionRef: 'ref-1', physicalPrinterId: 7 },
      { label: 'Back port', connectionRef: 'ref-2', physicalPrinterId: 7 },
    ] });
    show(saved);
    await screen.findByRole('button', { name: /Front port/ });
    expect(screen.getByRole('button', { name: /Back port/ })).toBeInTheDocument();
    expect(mocks.plugin).toHaveBeenCalledTimes(1);
    expect(mocks.plugin).toHaveBeenLastCalledWith('list');
  });

  it('keeps an existing card and requires a choice between compatible unbound devices', async () => {
    const card = { ...saved, printer_id: 10 } as unknown as PhysicalPrinter;
    const connected = { ...card, material_systems: [{
      id: 21, name: 'Bambu Lab', provider: 'bambu', kind: 'mmu', slots: [], capabilities: [],
    }] } as unknown as PhysicalPrinter;
    mocks.embed = true;
    mocks.capabilities = ['printer-setup-v1', 'printer-discovery-v1'];
    mocks.model.mockResolvedValue({ id: 10, name: 'Bambu Lab X1C', manufacturer: 'Bambu Lab' });
    mocks.setup.mockResolvedValue(connected);
    mocks.plugin.mockResolvedValue({ ok: true, discoveryComplete: true, candidates: [
      { label: 'X1C by the window', connectionRef: 'bambu-window', physicalPrinterId: null,
        provider: 'bambu', printerModel: 'Bambu Lab X1C', source: 'network' },
      { label: 'X1C by the door', connectionRef: 'bambu-door', physicalPrinterId: null,
        provider: 'bambu', printerModel: 'Bambu Lab X1C', source: 'network' },
    ] });

    show(card);

    expect(await screen.findByRole('button', { name: /X1C by the window/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /X1C by the door/ })).toBeInTheDocument();
    expect(mocks.plugin).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: /X1C by the door/ }));
    expect(mocks.plugin).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('button', { name: /X1C by the door/ })).toHaveAttribute('aria-pressed', 'true');
    savePrinter();

    await screen.findByTestId('adapter-setup');
    expect(mocks.setup).toHaveBeenCalledWith(7, expect.any(Object));
    expect(mocks.create).not.toHaveBeenCalled();
    expect(mocks.adapterSetup).toHaveBeenCalledWith(expect.objectContaining({
      autoConnect: true,
      connectionRef: 'bambu-door',
    }));
  });

  it('keeps feed layout editable after Moonraker reports no HH', async () => {
    mocks.embed = true;
    mocks.plugin.mockImplementation(async (op: string) => op === 'list'
      ? { ok: true, candidates: [{ label: 'Klipper tools', connectionRef: 'ref-1', physicalPrinterId: 7 }] }
      : op === 'probe' ? { ...probe, provider: 'manual', gateCount: null } : { ok: true, observed: false });
    show(saved); await screen.findByText('printerSetup.probeConnected');
    goNext();
    fireEvent.focus(screen.getByLabelText('printerSetup.feed.label'));
    fireEvent.click(screen.getByText('printerSetup.feed.tools'));
    savePrinter(); await screen.findByText('printerSetup.connectionReady');
    expect(mocks.setup.mock.calls[0][1].material_system).toMatchObject({ provider: 'manual', kind: 'multi_tool' });
    expect(mocks.setup.mock.calls[0][1].connection).toEqual(probe.connection);
  });

  it('offers HH completion and verifies inventory separately from a successful printer snapshot', async () => {
    const hh = { ...saved, material_systems: [{ id: 4, provider: 'happy_hare', kind: 'mmu', slots: [] }] } as unknown as PhysicalPrinter;
    mocks.embed = true; mocks.setup.mockResolvedValue(hh);
    mocks.plugin.mockImplementation(async (op: string) => op === 'list'
      ? { ok: true, candidates: [{ label: 'Voron', connectionRef: 'ref-1', physicalPrinterId: 7 }] }
      : op === 'probe' ? probe : { ok: true, observed: true, inventoryLinked: false });
    show(hh); await screen.findByText('printerSetup.detectedHappyHare');
    savePrinter(); await screen.findByText('printerSetup.observed');
    expect(screen.getByText('printerSetup.inventoryIncomplete')).toBeInTheDocument();
    expect(screen.queryByText('printerSetup.inventoryReady')).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('printerSetup.finishInventory'));
    expect(screen.getByText('printerSetup.issueKey')).toBeInTheDocument();
    expect(mocks.key).not.toHaveBeenCalled();
    mocks.plugin.mockImplementation(async (op: string) => op === 'probe' ? probe
      : { ok: true, observed: true, inventoryLinked: true });
    fireEvent.click(screen.getByText('printerSetup.checkInventory'));
    await screen.findByText('printerSetup.inventoryReady');
    expect(mocks.setup).toHaveBeenCalledTimes(1);
    expect(mocks.create).not.toHaveBeenCalled();
  });

  it('does not rotate an existing HH key until its replacement is confirmed', async () => {
    const hh = { ...saved, has_api_key: true, material_systems: [{ id: 4, provider: 'happy_hare', kind: 'mmu', slots: [] }] } as unknown as PhysicalPrinter;
    mocks.setup.mockResolvedValue(hh); mocks.key.mockResolvedValue({ api_key: 'test-only-key' });
    show(hh); savePrinter(); await screen.findByText('printerSetup.saved');
    fireEvent.click(screen.getByRole('button', { name: 'printerSetup.replaceKey' }));
    expect(mocks.key).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'confirmModal.cancel' }));
    expect(mocks.key).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'printerSetup.replaceKey' }));
    fireEvent.click(screen.getAllByRole('button', { name: 'printerSetup.replaceKey' }).at(-1)!);
    await waitFor(() => expect(mocks.key).toHaveBeenCalledWith(7));
    expect(screen.queryByText('printerSetup.inventoryReady')).not.toBeInTheDocument();
  });

  it('preserves sparse provider indices, labels, and expectations when reopening or retrying a topology edit', async () => {
    const slots = [0, 128, 255].map((index) => ({ id: index + 10, provider_index: index,
      kind: index === 255 ? 'external' : 'slot', label: `Position ${index}`, active: true,
      assignment_revision: 3, assignment: null, legacy_projection: null }));
    const printer = { ...saved, material_systems: [{ id: 4, provider: 'bambu', kind: 'mmu', slots }] } as unknown as PhysicalPrinter;
    mocks.setup.mockRejectedValueOnce(new Error('response lost')).mockResolvedValueOnce(printer);
    const view = show(printer);
    goNext();
    fireEvent.click(screen.getByText('printerSetup.feed.edit'));
    expect(screen.getByLabelText('printerSetup.feed.amsSlots')).toBeDisabled();
    savePrinter(); await screen.findByRole('alert');
    const payload = mocks.setup.mock.calls[0][1];
    expect(payload.material_system_update.slots).toEqual(slots.map(({ provider_index, kind, label }) => ({ provider_index, kind, label })));
    expect(payload.material_system_update.expected_slots).toEqual(slots.map((slot) => ({ material_slot_id: slot.id, expected_spool_id: null, expected_revision: 3 })));
    view.unmount(); show(printer);
    fireEvent.click(screen.getByText('printerSetup.resumeButton'));
    await screen.findByText('printerSetup.saved');
    expect(mocks.setup.mock.calls[1][1]).toEqual(payload);
    expect(mocks.create).not.toHaveBeenCalled();
  });

  it('adds multiple discovered Orca printers in one batch review flow without duplicating linked printers', async () => {
    mocks.embed = true;
    mocks.capabilities = ['printer-setup-v1', 'printer-discovery-v1'];
    mocks.printers.mockResolvedValue([saved]);
    mocks.plugin.mockResolvedValue({
      ok: true,
      discoveryComplete: true,
      candidates: [
        { label: 'Already Linked', connectionRef: 'linked-ref', physicalPrinterId: 7, provider: 'bambu', source: 'saved' },
        { label: 'Bambu Lab P2S', connectionRef: 'bambu-p2s', physicalPrinterId: null, provider: 'bambu', printerModel: 'Bambu Lab P2S', source: 'network' },
        { label: 'Snapmaker U1', connectionRef: 'u1-ref', physicalPrinterId: null, provider: 'octoprint', printerModel: 'Snapmaker U1', source: 'profile' },
      ],
    });
    mocks.create
      .mockResolvedValueOnce({ ...saved, id: 101, name: 'Bambu Lab P2S' })
      .mockResolvedValueOnce({ ...saved, id: 102, name: 'Snapmaker U1' });

    show();
    await screen.findByText('Bambu Lab P2S');
    expect(screen.queryByText('Already Linked')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'printerSetup.batch.selectAll' }));
    fireEvent.click(screen.getByRole('button', { name: 'printerSetup.batch.reviewSelected' }));

    expect(await screen.findByText('printerSetup.batch.reviewTitle')).toBeInTheDocument();
    expect(screen.getByText('Bambu Lab P2S')).toBeInTheDocument();
    expect(screen.getByText('Snapmaker U1')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'printerSetup.batch.saveAll' }));

    await waitFor(() => expect(mocks.create).toHaveBeenCalledTimes(2));
    expect(mocks.create.mock.calls[0][0]).toMatchObject({ name: 'Bambu Lab P2S' });
    expect(mocks.create.mock.calls[1][0]).toMatchObject({ name: 'Snapmaker U1' });
    expect(await screen.findByRole('button', { name: 'presetSlots.newSystem.done' })).toBeInTheDocument();
  });

  it('handles partial batch failure and retries only the failed printer with the exact same request_id', async () => {
    mocks.embed = true;
    mocks.capabilities = ['printer-setup-v1', 'printer-discovery-v1'];
    mocks.plugin.mockResolvedValue({
      ok: true,
      discoveryComplete: true,
      candidates: [
        { label: 'Bambu A', connectionRef: 'ref-a', physicalPrinterId: null, provider: 'bambu', source: 'network' },
        { label: 'Bambu B', connectionRef: 'ref-b', physicalPrinterId: null, provider: 'bambu', source: 'network' },
      ],
    });
    mocks.create
      .mockResolvedValueOnce({ ...saved, id: 201, name: 'Bambu A' })
      .mockRejectedValueOnce(new Error('network blip'))
      .mockResolvedValueOnce({ ...saved, id: 202, name: 'Bambu B' });

    show();
    await screen.findByText('Bambu A');
    fireEvent.click(screen.getByRole('button', { name: 'printerSetup.batch.selectAll' }));
    fireEvent.click(screen.getByRole('button', { name: 'printerSetup.batch.reviewSelected' }));
    fireEvent.click(screen.getByRole('button', { name: 'printerSetup.batch.saveAll' }));

    await screen.findByText('printerSetup.batch.partialFailureHint');
    expect(mocks.create).toHaveBeenCalledTimes(2);
    const failedRequestId = mocks.create.mock.calls[1][0].request_id;

    fireEvent.click(screen.getByRole('button', { name: 'printerSetup.batch.retryItem' }));
    await waitFor(() => expect(mocks.create).toHaveBeenCalledTimes(3));
    expect(mocks.create.mock.calls[2][0].request_id).toBe(failedRequestId);
    expect(mocks.create.mock.calls[2][0].name).toBe('Bambu B');
    expect(await screen.findByRole('button', { name: 'presetSlots.newSystem.done' })).toBeInTheDocument();
  });

  it('preserves wizard fields across Orca host_permission denial, cancellation, and timeout and resumes on continue', async () => {
    mocks.embed = true;
    let probeCall = 0;
    mocks.plugin.mockImplementation(async (op: string) => {
      if (op === 'list') {
        return { ok: true, candidates: [{ label: 'Voron 2.4', connectionRef: 'voron-ref', physicalPrinterId: null, provider: 'moonraker' }] };
      }
      probeCall += 1;
      if (probeCall === 1) return { ok: false, code: 'host_permission' };
      if (probeCall === 2) return { ok: false, code: 'cancelled' };
      if (probeCall === 3) throw new Error('printer setup timeout');
      return probe;
    });

    show();
    fireEvent.click(await screen.findByText('Voron 2.4'));

    expect(await screen.findByText('printerSetup.permission.deniedTitle')).toBeInTheDocument();
    expect(screen.getByText('Voron 2.4')).toBeInTheDocument();

    // Retry -> cancelled
    fireEvent.click(screen.getByRole('button', { name: 'printerSetup.permission.continueAction' }));
    expect(await screen.findByText('printerSetup.permission.cancelledTitle')).toBeInTheDocument();
    expect(screen.getByText('Voron 2.4')).toBeInTheDocument();

    // Retry -> timeout / expired
    fireEvent.click(screen.getByRole('button', { name: 'printerSetup.permission.continueAction' }));
    expect(await screen.findByText('printerSetup.permission.expiredTitle')).toBeInTheDocument();
    expect(screen.getByText('Voron 2.4')).toBeInTheDocument();

    // Retry -> granted
    fireEvent.click(screen.getByRole('button', { name: 'printerSetup.permission.continueAction' }));
    expect(await screen.findByText('printerSetup.detectedHappyHare')).toBeInTheDocument();
    expect(screen.getByText('Voron 2.4')).toBeInTheDocument();
  });

  it('probes only the requested printer in batch review without cascading host_permission prompts', async () => {
    mocks.embed = true;
    mocks.capabilities = ['printer-setup-v1', 'printer-discovery-v1'];
    mocks.plugin.mockImplementation(async (op: string) => {
      if (op === 'list') {
        return {
          ok: true,
          discoveryComplete: true,
          candidates: [
            { label: 'Voron 1', connectionRef: 'voron-1', physicalPrinterId: null, provider: 'moonraker', source: 'profile' },
            { label: 'Voron 2', connectionRef: 'voron-2', physicalPrinterId: null, provider: 'moonraker', source: 'profile' },
          ],
        };
      }
      return { ok: false, code: 'host_permission' };
    });

    show();
    await screen.findByText('Voron 1');
    fireEvent.click(screen.getByRole('button', { name: 'printerSetup.batch.selectAll' }));
    fireEvent.click(screen.getByRole('button', { name: 'printerSetup.batch.reviewSelected' }));

    // Entering batch review does not auto-cascade probes
    expect(mocks.plugin).toHaveBeenCalledTimes(1);

    const checkButtons = screen.getAllByRole('button', { name: 'printerSetup.batch.checkConnection' });
    fireEvent.click(checkButtons[0]);

    expect(await screen.findByText('printerSetup.permission.deniedTitle')).toBeInTheDocument();
    expect(mocks.plugin).toHaveBeenCalledTimes(2);
    expect(mocks.plugin).toHaveBeenLastCalledWith('probe', expect.objectContaining({ connectionRef: 'voron-1' }));
  });
});
