import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AgentConnectRequests } from './AgentConnectRequests';
import type { AgentConnectRequest } from '../../types/api';

const connect = vi.hoisted(() => ({ list: vi.fn(), approve: vi.fn(), reject: vi.fn() }));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}));
vi.mock('../../api/client', () => ({ adminAgentConnectAPI: connect }));

const request = (overrides: Partial<AgentConnectRequest> = {}): AgentConnectRequest => ({
  id: 5, user_code: '4F7K-9QX2', name: 'triage agent', requested_scopes: ['feedback:read', 'logs:read'],
  client_ip: '203.0.113.7', country_code: 'RU',
  created_at: new Date(Date.now() - 120_000).toISOString(), expires_at: new Date(Date.now() + 480_000).toISOString(),
  ...overrides,
});

function mount(linkCode?: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(<QueryClientProvider client={client}><AgentConnectRequests linkCode={linkCode} /></QueryClientProvider>);
}

const label = (scope: string) => `adminAgent.scopes.${scope.replace(/[^a-z0-9]+/gi, '_')}.label`;

describe('agent connect requests', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    connect.list.mockResolvedValue({ items: [request()], available_scopes: ['feedback:read', 'logs:read', 'proposals:write'] });
    connect.approve.mockResolvedValue({});
    connect.reject.mockResolvedValue(undefined);
  });

  it('approves with the permissions and term the administrator chose, not the ones requested', async () => {
    mount('4f7k 9qx2');
    expect(await screen.findByText('adminAgent.connect.matchesLink')).toBeVisible();
    expect(screen.getByRole('checkbox', { name: label('feedback:read') })).toBeChecked();

    fireEvent.click(screen.getByRole('checkbox', { name: label('logs:read') }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: '90' } });
    fireEvent.click(screen.getByRole('button', { name: 'adminAgent.connect.approve' }));

    await waitFor(() => expect(connect.approve).toHaveBeenCalledTimes(1));
    const [id, scopes, expiresAt] = connect.approve.mock.calls[0];
    expect([id, scopes]).toEqual([5, ['feedback:read']]);
    const days = (new Date(expiresAt).getTime() - Date.now()) / 86_400_000;
    expect(days).toBeGreaterThan(89.9);
    expect(days).toBeLessThan(90.1);
    expect(await screen.findByText('adminAgent.connect.approved')).toBeVisible();
  });

  it('does not approve a key without permissions', async () => {
    mount();
    for (const scope of ['feedback:read', 'logs:read']) {
      fireEvent.click(await screen.findByRole('checkbox', { name: label(scope) }));
    }
    fireEvent.click(screen.getByRole('button', { name: 'adminAgent.connect.approve' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('adminAgent.connect.noScopes');
    expect(connect.approve).not.toHaveBeenCalled();
  });

  it('says when the request from the link is gone', async () => {
    connect.list.mockResolvedValue({ items: [], available_scopes: ['feedback:read'] });
    mount('ZZZZ-ZZZZ');
    expect(await screen.findByText('adminAgent.connect.linkMissing')).toBeVisible();
  });
});
