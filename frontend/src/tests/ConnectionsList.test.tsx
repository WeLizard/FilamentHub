import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { describe, expect, it, vi } from 'vitest';
import type { PhysicalPrinter } from '../api/client';

const revokeConnector = vi.hoisted(() => vi.fn());
const recoverConnector = vi.hoisted(() => vi.fn());
const recoverySucceeded = vi.hoisted(() => vi.fn());
vi.mock('../api/client', () => ({
  physicalPrintersAPI: { revokeConnector },
  printerBridgeAPI: { recoverConnector },
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}));
vi.mock('../components/Toast', () => ({ toast: { error: vi.fn(), success: recoverySucceeded } }));

const printer = {
  id: 5,
  contact_channels: [
    { kind: 'native_spoolman', source: 'moonraker', connector_id: null, material_system_id: 9, last_contact_at: null, state: 'unknown', basis: 'websocket_lease' },
    { kind: 'connector', source: 'bambu:edge_agent', connector_id: 31, material_system_id: 9, last_contact_at: '2026-10-29T09:00:00Z', state: 'live', basis: 'heartbeat' },
    { kind: 'connector', source: 'bambu:edge_agent', connector_id: 32, material_system_id: 9, last_contact_at: '2026-10-29T09:00:00Z', state: 'live', basis: 'heartbeat' },
  ],
  connectors: [
    { id: 31, provider: 'bambu', transport: 'edge_agent', material_system_id: 9, capabilities: [], active: true, last_seen_at: null },
    { id: 32, provider: 'bambu', transport: 'edge_agent', material_system_id: 9, capabilities: [], active: true, last_seen_at: null },
  ],
} as unknown as PhysicalPrinter;

describe('ConnectionsList', () => {
  it('shows shared OctoPrint contact without offering to recover or revoke the owner’s connection', async () => {
    const { ConnectionsList } = await import('../components/presetSlots/ConnectionsList');
    const client = new QueryClient();
    const view = (mine: boolean) => {
      const device: PhysicalPrinter = {
        ...printer, is_mine: mine,
        contact_channels: [{ ...printer.contact_channels![1], source: 'octoprint:bridge_https' }],
        connectors: [{ ...printer.connectors[0], provider: 'octoprint', transport: 'bridge_https' }],
      };
      return (
        <QueryClientProvider client={client}>
          <ConnectionsList printer={device} systemId={9} />
        </QueryClientProvider>
      );
    };
    const { rerender } = render(view(true));
    expect(screen.getByText('connections.recover')).toBeInTheDocument();
    fireEvent.click(screen.getByText('connections.revoke'));
    expect(screen.getByText('connections.revokeConfirm')).toBeInTheDocument();

    rerender(view(false));
    expect(screen.getByText('connections.channel.octoprint')).toBeInTheDocument();
    expect(screen.getByText('connections.state.live')).toBeInTheDocument();
    expect(screen.queryByText('connections.recover')).not.toBeInTheDocument();
    expect(screen.queryByText('connections.revokeConfirm')).not.toBeInTheDocument();
    expect(screen.queryByText('connections.revoke')).not.toBeInTheDocument();
  });

  it('lists each channel and revokes only the chosen helper after confirmation', async () => {
    revokeConnector.mockResolvedValue(printer);
    const { ConnectionsList } = await import('../components/presetSlots/ConnectionsList');
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ConnectionsList printer={printer} systemId={9} />
      </QueryClientProvider>,
    );

    expect(screen.getByText('connections.native')).toBeInTheDocument();
    expect(screen.getByText('connections.channel.edge · #31')).toBeInTheDocument();
    expect(screen.getByText('connections.channel.edge · #32')).toBeInTheDocument();
    expect(screen.getByText('connections.state.unknown')).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole('button', { name: 'connections.revoke' })[1]);
    expect(revokeConnector).not.toHaveBeenCalled();
    const confirm = screen.getAllByRole('button', { name: 'connections.revoke' });
    fireEvent.click(confirm[confirm.length - 1]);
    await waitFor(() => expect(revokeConnector).toHaveBeenCalledWith(5, 32));
  });

  it('issues and displays a recovery code only for the selected connector row', async () => {
    const onRecovery = vi.fn();
    recoverConnector.mockResolvedValue({ recovery_code: 'FHR-32', expires_at: '2026-11-28T12:30:00Z' });
    const { ConnectionsList } = await import('../components/presetSlots/ConnectionsList');
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ConnectionsList printer={printer} systemId={9} onRecovery={onRecovery} />
      </QueryClientProvider>,
    );
    const actions = screen.getAllByRole('button', { name: 'connections.recover' });
    fireEvent.click(actions[1]);
    await waitFor(() => expect(recoverConnector).toHaveBeenCalledWith(32));
    expect(recoverConnector).toHaveBeenCalledTimes(1);
    expect(await screen.findByText('FHR-32')).toBeInTheDocument();
    expect(onRecovery).toHaveBeenCalledWith(expect.objectContaining({
      connector: printer.connectors[1], code: 'FHR-32', expiresAt: '2026-11-28T12:30:00Z',
    }));
  });

  it('recovers a direct-feed Klipper connection only in an embed that supports recovery', async () => {
    recoverConnector.mockClear();
    const code = 'FHR-' + 'A'.repeat(64);
    recoverConnector.mockResolvedValue({ recovery_code: code, expires_at: '2099-01-01T12:00:00Z' });
    const legacyPrinter = {
      ...printer,
      contact_channels: [
        { ...printer.contact_channels![1], source: 'legacy:orca_plugin_lan' },
        { ...printer.contact_channels![2], source: 'legacy:orca_plugin_lan', state: 'unknown' as const },
      ],
      connectors: [
        { ...printer.connectors![0], provider: 'legacy', transport: 'orca_plugin_lan', source_instance_id: 'existing-klipper-source' },
        { ...printer.connectors![1], provider: 'legacy', transport: 'orca_plugin_lan', source_instance_id: null },
      ],
    };
    const { ConnectionsList } = await import('../components/presetSlots/ConnectionsList');
    const originalOrca = window.orca;
    const originalUrl = window.location.href;
    const postMessage = vi.fn();
    let deliver: ((message: unknown) => void) | undefined;
    Object.defineProperty(window, 'orca', {
      configurable: true,
      value: {
        postMessage,
        onMessage: (handler: (message: unknown) => void) => { deliver = handler; },
      },
    });
    window.history.replaceState({}, '', '/embed/catalog#fh_bridge=embed-test-session-1234567890');
    const onRecovery = vi.fn();
    const view = render(
      <QueryClientProvider client={new QueryClient()}>
        <ConnectionsList printer={legacyPrinter} systemId={9} onRecovery={onRecovery} />
      </QueryClientProvider>,
    );
    const reply = (pluginVersion: string, capabilities: string[]) => {
      act(() => deliver?.({ source: 'filamenthub-host', type: 'plugin-capabilities', pluginVersion, capabilities }));
    };

    try {
      fireEvent.click(screen.getByText('connections.title'));
      expect(postMessage).toHaveBeenCalledWith(expect.objectContaining({ type: 'plugin-capabilities-request' }));
      reply('0.3.0', ['profile-sync', 'happy-hare-moonraker']);
      expect(screen.queryByRole('button', { name: 'connections.recover' })).not.toBeInTheDocument();
      expect(recoverConnector).not.toHaveBeenCalled();

      reply('0.3.1', ['profile-sync', 'happy-hare-moonraker', 'printer-bridge-recovery']);
      fireEvent.click(screen.getByRole('button', { name: 'connections.recover' }));
      expect(recoverConnector).toHaveBeenCalledExactlyOnceWith(31);
      const message = {
        type: 'recover-moonraker-usage-link',
        requestId: expect.any(String),
        recoveryCode: code,
        physicalPrinterId: 5,
        materialSystemId: 9,
        provider: 'legacy',
      };
      await waitFor(() => expect(postMessage).toHaveBeenCalledWith(expect.objectContaining(message)));
      const sent = postMessage.mock.calls.find(([item]) => item.type === message.type)?.[0];
      act(() => deliver?.({
        source: 'filamenthub-host',
        type: 'moonraker-usage-recovery-result',
        requestId: sent.requestId,
        result: { ok: true },
      }));
      await waitFor(() => expect(recoverySucceeded).toHaveBeenCalledWith('connections.recoverySucceeded'));
      expect(onRecovery).not.toHaveBeenCalled();
    } finally {
      reply('0.3.0', []);
      view.unmount();
      document.documentElement.removeAttribute('data-fh-plugin-appearance');
      sessionStorage.removeItem('fh_plugin_embed');
      sessionStorage.removeItem('fh_plugin_appearance');
      Object.defineProperty(window, 'orca', { configurable: true, value: originalOrca });
      window.history.replaceState({}, '', originalUrl);
    }
  });
});
