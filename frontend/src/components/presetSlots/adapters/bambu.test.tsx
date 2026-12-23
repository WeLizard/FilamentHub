import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  status: vi.fn(),
  issuePairingCode: vi.fn(),
  configure: vi.fn(),
  requestRefresh: vi.fn(),
  requestAssignment: vi.fn(),
  answerCode: vi.fn(),
  codeRequest: undefined as undefined | ((request: {
    requestId: string; physicalPrinterId: number; materialSystemId: number;
  }) => void),
  localSetup: undefined as undefined | ((state: {
    open: boolean;
    provider: 'bambu' | 'moonraker';
    physicalPrinterId?: number;
    materialSystemId?: number;
    outcome?: 'saved' | 'cancelled' | 'removed';
  }) => void),
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}));

vi.mock('../../../api/client', () => ({
  printerBridgeAPI: {
    status: mocks.status,
    issuePairingCode: mocks.issuePairingCode,
  },
}));

vi.mock('../../../utils/pluginBridge', () => ({
  isPluginEmbed: () => true,
  requestPluginCapabilities: vi.fn(),
  subscribeToPluginCapabilities: (callback: (capabilities: Set<string>) => void) => {
    callback(new Set(['bambu-lan-bridge', 'material-observation-refresh-v1']));
    return () => {};
  },
  configureBambuBridgeInPlugin: mocks.configure,
  requestBambuObservationRefresh: mocks.requestRefresh,
  requestBambuSlotAssignment: mocks.requestAssignment,
  answerBambuPairingCodeRequest: mocks.answerCode,
  subscribeToBambuPairingCodeRequests: (callback: NonNullable<typeof mocks.codeRequest>) => {
    mocks.codeRequest = callback;
    return () => { if (mocks.codeRequest === callback) mocks.codeRequest = undefined; };
  },
  subscribeToLocalPrinterSetup: (callback: NonNullable<typeof mocks.localSetup>) => {
    mocks.localSetup = callback;
    return () => { if (mocks.localSetup === callback) mocks.localSetup = undefined; };
  },
}));

vi.mock('../../Toast', () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}));

import { bambuAdapter } from './bambu';
import type { AdapterViewContext } from './types';

const context = {
  printer: {
    id: 11,
    name: 'Bambu Lab P2S',
    connectors: [],
  },
  system: {
    id: 21,
    provider: 'bambu',
    slots: [],
  },
  gates: [],
  spools: [],
  linkConfirmed: false,
} as unknown as AdapterViewContext;

function show(autoConnect: boolean, connectionRef?: string, setupContext = context) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return { client, ...render(
    <QueryClientProvider client={client}>
      {bambuAdapter.renderSetup?.({ ...setupContext, autoConnect, connectionRef })}
    </QueryClientProvider>,
  ) };
}

describe('Bambu setup', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.localSetup = undefined;
    mocks.codeRequest = undefined;
    mocks.requestRefresh.mockResolvedValue({
      ok: true,
      operation: 'refresh',
      physicalPrinterId: 11,
      materialSystemId: 21,
      observationUploaded: true,
    });
    mocks.status.mockResolvedValue({
      configured: false,
      paired: false,
      pairing_expires_at: null,
      last_seen_at: null,
      last_observation_at: null,
      last_snapshot_sequence: null,
      last_snapshot_source_instance_id: null,
      source_instance_id: null,
      node_instance_id: null,
      provider: 'bambu',
      transport: 'orca_plugin_lan',
      capabilities: [],
    });
    mocks.issuePairingCode.mockResolvedValue({
      pairing_code: 'FH-ABCDE-12345',
      expires_at: '2026-09-01T22:00:00Z',
    });
  });

  it('starts local pairing once immediately after the wizard saves a Bambu printer', async () => {
    show(true, 'opaque-bambu-ref');

    await waitFor(() => expect(mocks.issuePairingCode).toHaveBeenCalledTimes(1));
    expect(mocks.issuePairingCode).toHaveBeenCalledWith(11, 21);
    await waitFor(() => expect(mocks.configure).toHaveBeenCalledWith(
      11,
      21,
      'Bambu Lab P2S',
      'FH-ABCDE-12345',
      'opaque-bambu-ref',
      undefined,
    ));
  });

  it('sends a selected recovery code without issuing an ordinary pairing code, and accepts its renewal', async () => {
    const recoveryContext = {
      ...context,
      printer: {
        ...context.printer,
        connectors: [{
          id: 30, material_system_id: 21, provider: 'bambu', transport: 'orca_plugin_lan',
          capabilities: ['read'], active: true, last_seen_at: null,
        }, {
          id: 31, material_system_id: 21, provider: 'bambu', transport: 'orca_plugin_lan',
          capabilities: ['read'], active: true, last_seen_at: null,
        }],
      },
    };
    const expiresAt = new Date(Date.now() + 60_000).toISOString();
    const view = show(false, undefined, {
      ...recoveryContext,
      recovery: { connector: recoveryContext.printer.connectors[1], code: `FHR-${'a'.repeat(64)}`, expiresAt },
    });

    await waitFor(() => expect(mocks.configure).toHaveBeenCalledTimes(1));
    expect(mocks.configure).toHaveBeenLastCalledWith(
      11, 21, 'Bambu Lab P2S', `FHR-${'a'.repeat(64)}`, undefined, undefined,
    );
    expect(mocks.issuePairingCode).not.toHaveBeenCalled();

    view.rerender(
      <QueryClientProvider client={view.client}>
        {bambuAdapter.renderSetup?.({
          ...recoveryContext,
          recovery: { connector: recoveryContext.printer.connectors[1], code: `FHR-${'b'.repeat(64)}`, expiresAt },
        })}
      </QueryClientProvider>,
    );
    await waitFor(() => expect(mocks.configure).toHaveBeenCalledTimes(2));
    expect(mocks.issuePairingCode).not.toHaveBeenCalled();
  });

  it('does not open local pairing automatically on an ordinary printer card', async () => {
    show(false);

    await waitFor(() => expect(mocks.status).toHaveBeenCalled());
    expect(mocks.issuePairingCode).not.toHaveBeenCalled();
    expect(mocks.configure).not.toHaveBeenCalled();
  });

  it('uses the printer status observation even when a stale bridge query still says unpaired', async () => {
    const receivedAt = new Date().toISOString();
    const setupContext = {
      ...context,
      printer: {
        ...context.printer,
        connectors: [{
          id: 31,
          material_system_id: 21,
          provider: 'bambu',
          transport: 'orca_plugin_lan',
          capabilities: ['read', 'presence'],
          active: true,
          last_seen_at: receivedAt,
          status_observation: {
            source: 'bambu_lan',
            observed_at: receivedAt,
            received_at: receivedAt,
            state: 'idle',
            progress_percent: null,
            remaining_seconds: null,
            current_layer: null,
            total_layers: null,
            job_name: null,
            nozzle_temperature: null,
            nozzle_target_temperature: null,
            bed_temperature: null,
            bed_target_temperature: null,
            chamber_temperature: null,
            wifi_signal: null,
            error_code: null,
          },
        }],
      },
    };

    show(false, undefined, setupContext);

    expect(await screen.findByText('presetSlots.bambu.connected')).toBeInTheDocument();
    expect(screen.queryByText('presetSlots.bambu.notConnected')).not.toBeInTheDocument();
  });

  it('does not treat a paired heartbeat as a printer snapshot', async () => {
    mocks.status.mockResolvedValue({
      configured: true,
      paired: true,
      pairing_expires_at: null,
      last_seen_at: new Date().toISOString(),
      last_observation_at: null,
      last_snapshot_sequence: null,
      last_snapshot_source_instance_id: null,
      source_instance_id: 'local-source',
      node_instance_id: 'local-node',
      provider: 'bambu',
      transport: 'orca_plugin_lan',
      capabilities: ['read', 'presence'],
    });

    show(false);

    expect(await screen.findByText('presetSlots.bambu.awaitingFirstData')).toBeInTheDocument();
    expect(screen.queryByText('presetSlots.bambu.connected')).not.toBeInTheDocument();
    expect(screen.queryByText('deviceLink.lastData')).not.toBeInTheDocument();
  });

  it('reloads bridge and printer snapshots after the local setup is saved', async () => {
    const receivedAt = new Date().toISOString();
    const view = show(false);
    await screen.findByText('presetSlots.bambu.notConnected');
    const invalidate = vi.spyOn(view.client, 'invalidateQueries');
    mocks.status.mockResolvedValue({
      configured: true,
      paired: true,
      pairing_expires_at: null,
      last_seen_at: receivedAt,
      last_observation_at: receivedAt,
      last_snapshot_sequence: 1,
      last_snapshot_source_instance_id: 'local-source',
      source_instance_id: 'local-source',
      node_instance_id: 'local-node',
      provider: 'bambu',
      transport: 'orca_plugin_lan',
      capabilities: ['read', 'presence'],
    });

    act(() => mocks.localSetup?.({
      open: false,
      provider: 'bambu',
      physicalPrinterId: 11,
      materialSystemId: 21,
      outcome: 'saved',
    }));

    expect(await screen.findByText('presetSlots.bambu.connected')).toBeInTheDocument();
    expect(mocks.status).toHaveBeenCalledTimes(2);
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['printer-bridge-status', 11, 21] });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['physical-printers'] });
  });

  it('reports every reconciliation run without a preview or apply step', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { toast } = await import('../../Toast');
    const actionContext = {
      ...context,
      printer: {
        ...context.printer,
        connectors: [{
          id: 31,
          material_system_id: 21,
          provider: 'bambu',
          transport: 'orca_plugin_lan',
          active: true,
        }],
      },
    };
    render(
      <QueryClientProvider client={client}>
        {bambuAdapter.renderActions?.(actionContext as unknown as AdapterViewContext)}
      </QueryClientProvider>,
    );

    const button = await screen.findByText('presetSlots.bambu.materials.check');
    fireEvent.click(button);

    await waitFor(() => expect(mocks.requestRefresh).toHaveBeenCalledWith(11, 21));
    await waitFor(() => expect(toast.success).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(button).not.toBeDisabled());
    fireEvent.click(button);
    await waitFor(() => expect(toast.success).toHaveBeenCalledTimes(2));
    expect(toast.success).toHaveBeenLastCalledWith(
      'presetSlots.bambu.materials.refreshed',
      undefined,
      'bambu-materials-11-21',
    );
    expect(screen.queryByText('presetSlots.bambu.materials.apply')).not.toBeInTheDocument();
  });

  it('tells why the last setup did not connect, as the plugin reported it', async () => {
    mocks.status.mockResolvedValue({
      ...(await mocks.status()),
      configured: true,
      last_setup_report: { stage: 'auth', code: 'bambuLanAuthRejected', reported_at: '2026-11-27T10:00:00Z' },
    });

    show(false);

    expect(await screen.findByText('presetSlots.bambu.lastAttempt')).toHaveAttribute('role', 'status');
  });

  it('shows no old reason once the printer is paired', async () => {
    mocks.status.mockResolvedValue({
      ...(await mocks.status()),
      configured: true,
      paired: true,
      last_setup_report: { stage: 'auth', code: 'bambuLanAuthRejected', reported_at: '2026-11-27T10:00:00Z' },
    });

    show(false);

    await screen.findByText('presetSlots.bambu.awaitingFirstData');
    expect(screen.queryByText('presetSlots.bambu.lastAttempt')).not.toBeInTheDocument();
  });

  it('gives the plugin one new code while its setup window from this card is open', async () => {
    show(true, 'opaque-bambu-ref');
    await waitFor(() => expect(mocks.configure).toHaveBeenCalledTimes(1));
    mocks.issuePairingCode.mockResolvedValueOnce({
      pairing_code: 'FH-NEWER-67890', expires_at: '2026-09-01T22:10:00Z',
    });
    const request = { requestId: 'renew-request-1', physicalPrinterId: 11, materialSystemId: 21 };

    await act(async () => { mocks.codeRequest?.(request); });

    await waitFor(() => expect(mocks.answerCode).toHaveBeenCalledWith(request, 'FH-NEWER-67890'));
    expect(mocks.issuePairingCode).toHaveBeenCalledTimes(2);
  });

  it('issues no code for a plugin request when no setup window is open from this card', async () => {
    show(false);
    await waitFor(() => expect(mocks.status).toHaveBeenCalled());

    await act(async () => {
      mocks.codeRequest?.({ requestId: 'renew-request-2', physicalPrinterId: 11, materialSystemId: 21 });
    });
    expect(mocks.issuePairingCode).not.toHaveBeenCalled();
    expect(mocks.answerCode).not.toHaveBeenCalled();

    // After the window from this card was closed, the card stays out of it too.
    show(true, 'opaque-bambu-ref');
    await waitFor(() => expect(mocks.configure).toHaveBeenCalledTimes(1));
    act(() => mocks.localSetup?.({
      open: false, provider: 'bambu', physicalPrinterId: 11, materialSystemId: 21, outcome: 'cancelled',
    }));
    await act(async () => {
      mocks.codeRequest?.({ requestId: 'renew-request-3', physicalPrinterId: 11, materialSystemId: 21 });
    });
    expect(mocks.issuePairingCode).toHaveBeenCalledTimes(1);
    expect(mocks.answerCode).not.toHaveBeenCalled();
  });
});
