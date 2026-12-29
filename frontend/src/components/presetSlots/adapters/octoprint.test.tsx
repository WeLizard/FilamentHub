import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  status: vi.fn(),
  issuePairingCode: vi.fn(),
  downloads: vi.fn(),
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}));

vi.mock('../../../api/client', () => ({
  octoprintBridgeAPI: { status: mocks.status, issuePairingCode: mocks.issuePairingCode },
  downloadsAPI: { getPluginDownloads: mocks.downloads },
}));

vi.mock('../../Toast', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { octoprintAdapter } from './octoprint';
import type { AdapterViewContext } from './types';

const context = {
  printer: { id: 11, name: 'Workshop Prusa', connectors: [] },
  system: { id: 21, provider: 'octoprint', slots: [] },
  gates: [],
  spools: [],
  linkConfirmed: false,
} as unknown as AdapterViewContext;

function show(client = new QueryClient({ defaultOptions: { queries: { retry: false } } })) {
  return render(
    <QueryClientProvider client={client}>{octoprintAdapter.renderSetup?.(context)}</QueryClientProvider>,
  );
}

describe('OctoPrint bridge setup', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.status.mockResolvedValue({ paired: false, pairing_expires_at: null });
    mocks.downloads.mockResolvedValue({ packages: [{
      plugin: 'octoprint', version: '1.2.0', filename: 'bridge.whl', download_url: '/downloads/bridge.whl',
    }] });
  });

  it('keeps the native connection private on another workshop member’s printer', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const key = ['octoprint-bridge-status', context.printer.id, context.system.id];
    const views = (mine: boolean) => {
      const current = {
        ...context,
        printer: { ...context.printer, is_mine: mine, owner_name: mine ? null : 'owner1' },
      };
      return (
        <QueryClientProvider client={client}>
          {octoprintAdapter.renderSettings?.(current)}
          {octoprintAdapter.renderSetup?.(current)}
        </QueryClientProvider>
      );
    };

    const { rerender } = render(views(false));
    expect(mocks.status).not.toHaveBeenCalled();
    expect(mocks.downloads).not.toHaveBeenCalled();
    expect(screen.getByText('printerWorkspace.shared.connectionByOwner')).toBeInTheDocument();
    expect(screen.queryByText('presetSlots.octoprint.setupTitle')).not.toBeInTheDocument();

    mocks.status.mockResolvedValue({
      paired: true, routing: { mode: 'manual', revision: 1, applied_revision: 1 },
    });
    rerender(views(true));
    expect(await screen.findByTitle('presetSlots.octoprint.routingTitle')).toBeInTheDocument();
    expect(screen.getByTitle('presetSlots.octoprint.disconnect')).toBeInTheDocument();
    expect(mocks.status).toHaveBeenCalledWith(context.printer.id, context.system.id);
    expect(screen.queryByText('printerWorkspace.shared.connectionByOwner')).not.toBeInTheDocument();

    rerender(views(false));
    expect(client.getQueryData(key)).toMatchObject({ paired: true });
    expect(screen.queryByTitle('presetSlots.octoprint.disconnect')).not.toBeInTheDocument();
    expect(screen.queryByTitle('presetSlots.octoprint.routingTitle')).not.toBeInTheDocument();
    expect(screen.getByText('printerWorkspace.shared.connectionByOwner')).toBeInTheDocument();
    mocks.status.mockClear();
    await act(async () => { await client.invalidateQueries({ queryKey: key }); });
    expect(mocks.status).not.toHaveBeenCalled();
  });

  it('shows how to install before offering the code', async () => {
    show();

    const button = await screen.findByRole('button', { name: /presetSlots\.octoprint\.issueCodeInstalled/ });
    expect(screen.getByText('downloadPage.octoInstall1')).toBeInTheDocument();
    expect(screen.getByText('presetSlots.octoprint.afterInstall')).toBeInTheDocument();
    expect(await screen.findByRole('link', { name: /downloadPage\.octoDownload/ })).toHaveAttribute('href', '/downloads/bridge.whl');
    expect(button).toBeEnabled();
  });

  it('offers a new code once the issued one has run out', async () => {
    mocks.issuePairingCode
      .mockResolvedValueOnce({ pairing_code: 'OLD-CODE-1', expires_at: '2020-01-01T00:00:00Z' })
      .mockResolvedValueOnce({ pairing_code: 'NEW-CODE-2', expires_at: '2999-01-01T00:00:00Z' });
    show();

    fireEvent.click(await screen.findByRole('button', { name: /presetSlots\.octoprint\.issueCodeInstalled/ }));

    expect(await screen.findByText('presetSlots.octoprint.codeExpired')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /presetSlots\.octoprint\.newCode/ }));
    expect(await screen.findByText('NEW-CODE-2')).toBeInTheDocument();
    expect(screen.queryByText('presetSlots.octoprint.codeExpired')).not.toBeInTheDocument();
  });

  it('forgets a consumed code when the printer disconnects', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const key = ['octoprint-bridge-status', context.printer.id, context.system.id];
    mocks.issuePairingCode.mockResolvedValueOnce({ pairing_code: 'ONCE', expires_at: '2999-01-01T00:00:00Z' });
    show(client);
    fireEvent.click(await screen.findByRole('button', { name: /issueCodeInstalled/ }));
    expect(await screen.findByText('ONCE')).toBeInTheDocument();
    await waitFor(() => expect(client.isFetching()).toBe(0));

    act(() => { client.setQueryData(key, { paired: true }); });
    await waitFor(() => expect(screen.queryByText('ONCE')).not.toBeInTheDocument());
    act(() => { client.setQueryData(key, { paired: false }); });
    expect(await screen.findByRole('button', { name: /issueCodeInstalled/ })).toBeEnabled();
    expect(screen.queryByText('ONCE')).not.toBeInTheDocument();
  });

  it('shows how long a live code lasts and lets the person take a new one', async () => {
    mocks.issuePairingCode
      .mockResolvedValueOnce({ pairing_code: 'LIVE-CODE-1', expires_at: '2999-01-01T00:00:00Z' })
      .mockResolvedValueOnce({ pairing_code: 'LIVE-CODE-2', expires_at: '2999-01-01T00:10:00Z' });
    show();

    fireEvent.click(await screen.findByRole('button', { name: /presetSlots\.octoprint\.issueCodeInstalled/ }));

    expect(await screen.findByText('LIVE-CODE-1')).toBeInTheDocument();
    expect(screen.getByText('presetSlots.octoprint.codeExpires')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /presetSlots\.octoprint\.newCode/ }));
    expect(await screen.findByText('LIVE-CODE-2')).toBeInTheDocument();
    expect(mocks.issuePairingCode).toHaveBeenCalledTimes(2);
  });
});
