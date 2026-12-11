import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AgentServiceAccounts } from './AgentServiceAccounts';
import { buildAgentInstructions } from './agentKeys';
import type { AgentServiceAccount } from '../../types/api';

const mocks = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn(), revoke: vi.fn(), updateScopes: vi.fn() }));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}));
const connect = vi.hoisted(() => ({ list: vi.fn(), approve: vi.fn(), reject: vi.fn() }));
vi.mock('../../api/client', () => ({ adminAgentServiceAccountAPI: mocks, adminAgentConnectAPI: connect }));

const SCOPE_LABEL = 'adminAgent.scopes.catalog_draft.label';

const account = (overrides: Partial<AgentServiceAccount> = {}): AgentServiceAccount => ({
  id: 12, name: 'Catalog agent', scopes: ['catalog:draft'], created_by_user_id: 1,
  created_at: '2026-10-18T12:00:00Z', expires_at: '2027-10-18T12:00:00Z', revoked_at: null, last_used_at: null,
  ...overrides,
});

const listOf = (...items: AgentServiceAccount[]) => ({ items, total: items.length, available_scopes: ['catalog:draft'] });

function mount(linkCode?: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  render(<QueryClientProvider client={client}><AgentServiceAccounts linkCode={linkCode} /></QueryClientProvider>);
}

const openManual = () => fireEvent.click(screen.getByRole('button', { name: 'adminAgent.keys.manualTitle' }));

const rowOf = async (name: string) => (await screen.findByText(name)).closest('article') as HTMLElement;

describe('agent keys', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.list.mockResolvedValue(listOf());
    mocks.create.mockResolvedValue({ account: account(), token: 'fhca_one-time-secret' });
    mocks.revoke.mockResolvedValue(account({ revoked_at: '2026-10-19T12:00:00Z' }));
    mocks.updateScopes.mockImplementation(async (id: number, scopes: string[]) => account({ id, scopes }));
    connect.list.mockResolvedValue({ items: [], available_scopes: ['catalog:draft'] });
  });

  it('shows the key once, keeps it out of the copied instructions and forgets it after Done', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    mount();
    openManual();

    fireEvent.change(screen.getByRole('textbox'), { target: { value: '  Seeder  ' } });
    fireEvent.click(screen.getByRole('button', { name: 'adminAgent.keys.create' }));
    await waitFor(() => expect(mocks.create).toHaveBeenCalledWith('Seeder', ['catalog:draft']));

    expect(await screen.findByRole('textbox', { name: 'adminAgent.keys.token' })).toHaveValue('fhca_one-time-secret');
    const instructions = screen.getByLabelText('adminAgent.keys.connect');
    expect(instructions).not.toHaveTextContent('fhca_one-time-secret');
    expect(instructions).toHaveTextContent('Authorization: Bearer <the key, read from FILAMENTHUB_AGENT_KEY>');
    expect(instructions).toHaveTextContent(`${window.location.origin}/api/v1/service/catalog/curation/proposals`);

    fireEvent.click(screen.getByRole('button', { name: 'adminAgent.keys.copyForAgent' }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(
      buildAgentInstructions(window.location.origin, ['catalog:draft']),
    ));
    fireEvent.click(screen.getByRole('button', { name: 'adminAgent.keys.copyKey' }));
    await waitFor(() => expect(writeText).toHaveBeenLastCalledWith('fhca_one-time-secret'));

    fireEvent.click(screen.getByRole('button', { name: 'adminAgent.keys.done' }));
    expect(screen.queryByDisplayValue('fhca_one-time-secret')).not.toBeInTheDocument();
  });

  it('issues a key with no permissions when the administrator clears them', async () => {
    mount();
    openManual();
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Paused' } });
    fireEvent.click(screen.getByRole('checkbox', { name: SCOPE_LABEL }));
    fireEvent.click(screen.getByRole('button', { name: 'adminAgent.keys.create' }));
    await waitFor(() => expect(mocks.create).toHaveBeenCalledWith('Paused', []));
    expect(buildAgentInstructions('https://x.test', [])).toContain('none (the key is suspended)');
  });

  it('changes the permissions of a live key and locks those of a revoked one', async () => {
    mocks.list.mockResolvedValue(listOf(account(), account({ id: 13, name: 'Old agent', revoked_at: '2026-10-19T12:00:00Z' })));
    mount();

    const live = await rowOf('Catalog agent');
    fireEvent.click(within(live).getByRole('checkbox', { name: SCOPE_LABEL }));
    await waitFor(() => expect(mocks.updateScopes).toHaveBeenCalledWith(12, []));

    const revoked = await rowOf('Old agent');
    expect(within(revoked).getByRole('checkbox', { name: SCOPE_LABEL })).toBeDisabled();
    expect(within(revoked).getByText('adminAgent.keys.revoked')).toBeVisible();
    expect(within(revoked).queryByRole('button', { name: 'adminAgent.keys.revoke' })).not.toBeInTheDocument();
  });

  it('asks before revoking a key', async () => {
    mocks.list.mockResolvedValue(listOf(account()));
    mount();
    const row = await rowOf('Catalog agent');
    fireEvent.click(within(row).getByRole('button', { name: 'adminAgent.keys.revoke' }));
    expect(mocks.revoke).not.toHaveBeenCalled();
    fireEvent.click(within(row).getByRole('button', { name: 'adminAgent.keys.cancel' }));
    fireEvent.click(within(row).getByRole('button', { name: 'adminAgent.keys.revoke' }));
    fireEvent.click(within(row).getByRole('button', { name: 'adminAgent.keys.revoke' }));
    await waitFor(() => expect(mocks.revoke).toHaveBeenCalledWith(12));
  });
});
