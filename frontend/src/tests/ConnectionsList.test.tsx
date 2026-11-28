import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { describe, expect, it, vi } from 'vitest';
import type { PhysicalPrinter } from '../api/client';

const revokeConnector = vi.hoisted(() => vi.fn());
const recoverConnector = vi.hoisted(() => vi.fn());
vi.mock('../api/client', () => ({
  physicalPrintersAPI: { revokeConnector },
  printerBridgeAPI: { recoverConnector },
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}));
vi.mock('../components/Toast', () => ({ toast: { error: vi.fn() } }));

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
  it('lists each channel and revokes only the chosen helper after confirmation', async () => {
    revokeConnector.mockResolvedValue(printer);
    const { ConnectionsList } = await import('../components/presetSlots/ConnectionsList');
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ConnectionsList printer={printer} systemId={9} />
      </QueryClientProvider>,
    );

    expect(screen.getByText('connections.native')).toBeInTheDocument();
    expect(screen.getAllByText('connections.channel.edge')).toHaveLength(2);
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
});
