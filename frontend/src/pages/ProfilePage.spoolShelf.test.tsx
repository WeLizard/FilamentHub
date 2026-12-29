import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { SpoolCollection, SpoolFeedResponse, SpoolGroupsResponse, UserSpool } from '../api/client';

const api = vi.hoisted(() => ({
  feed: vi.fn(),
  groups: vi.fn(),
  listCollections: vi.fn(),
  createCollection: vi.fn(),
  deleteCollection: vi.fn(),
  updateCollectionMembers: vi.fn(),
  alertRules: vi.fn(),
  saveAlertRule: vi.fn(),
  use: vi.fn(),
  delete: vi.fn(),
}));

vi.mock('react-i18next', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react-i18next')>()),
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }),
}));
vi.mock('../contexts/AuthContext', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../contexts/AuthContext')>()),
  useAuth: () => ({ user: { id: 1 } }),
}));
vi.mock('../hooks/useUserCurrency', () => ({ useUserCurrency: () => ({ currency: 'RUB' }) }));
vi.mock('../components/SpoolLabelButton', () => ({ SpoolLabelButton: () => null }));
vi.mock('../components/SpoolTagsButton', () => ({ SpoolTagsButton: () => null }));
vi.mock('../components/SpoolUsageModal', () => ({ SpoolUsageModal: () => null }));
vi.mock('../components/SpoolManagerImportButton', () => ({ SpoolImportButton: () => null }));
vi.mock('../components/Toast', () => ({
  toast: { error: vi.fn(), info: vi.fn(), success: vi.fn(), warning: vi.fn() },
}));
vi.mock('../api/client', async (importOriginal) => {
  const original = await importOriginal<typeof import('../api/client')>();
  return {
    ...original,
    spoolsAPI: { ...original.spoolsAPI, ...api },
    stockAlertsAPI: { ...original.stockAlertsAPI, rules: api.alertRules, saveRule: api.saveAlertRule },
  };
});

import { SpoolsTab } from './ProfilePage';

const spool = (id: number, collection_ids: number[] = []): UserSpool => ({
  id, user_id: 1, filament_id: 12,
  filament: { id: 12, name: 'Galaxy PLA', material_type: 'PLA', color_name: null, color_hex: '3366ff',
    brand_name: 'Acme', price_per_kg: null, currency: null, required_nozzle_hrc: null },
  initial_weight_g: 1000, used_weight_g: 200, remaining_weight_g: 800, remaining_pct: 80,
  price: null, currency: null, state: 'active', source: 'manual', lot_nr: null, comment: null,
  created_at: '2026-10-20T00:00:00Z', updated_at: '2026-10-20T00:00:00Z', last_used_at: null,
  extra: null, collection_ids,
});

const feedPage = (items: UserSpool[]): SpoolFeedResponse => ({
  items,
  next_cursor: null,
  summary: { total: items.length, state_counts: { active: items.length, shelf: 0, archived: 0, empty: 0 }, available_remaining_weight_g: null },
});

let folders: SpoolCollection[] = [];

function renderTab() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <SpoolsTab
        spools={[]}
        printerProfiles={[]}
        onRefetch={vi.fn()}
        showNewcomerGuide={false}
        isAddOpen={false}
        setIsAddOpen={vi.fn()}
        onResolveImport={vi.fn()}
        onResolveCompatImport={vi.fn()}
      />
    </QueryClientProvider>,
  );
}

describe('Spool shelf grouping and folders', { timeout: 20_000 }, () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    folders = [];
    api.listCollections.mockImplementation(async () => folders);
    api.alertRules.mockResolvedValue({ default_threshold_g: 100, rules: [] });
    api.saveAlertRule.mockImplementation(async (payload: Record<string, unknown>) => ({
      id: 9, spool_id: null, material_key: null, ...payload,
    }));
    api.feed.mockImplementation(async (params: { group_key?: string }) => (
      params.group_key ? feedPage([spool(1), spool(2)]) : feedPage([spool(1), spool(2), spool(3)])
    ));
  });

  it('writes off exactly the grams a person entered, from the spool they opened', async () => {
    api.use.mockResolvedValue(undefined);
    renderTab();
    await screen.findAllByText('Galaxy PLA');

    fireEvent.click(screen.getAllByRole('button', { name: 'profilePage.spoolActions.use' })[1]);
    const amount = await screen.findByRole('spinbutton');
    fireEvent.change(amount, { target: { value: '120.5' } });
    fireEvent.submit(amount.closest('form')!);

    await waitFor(() => expect(api.use).toHaveBeenCalledWith(2, 120.5));
  });

  it('lets the user consume the fractional remainder and shows the actual weight', async () => {
    api.feed.mockResolvedValue(feedPage([
      { ...spool(1), used_weight_g: 999.5, remaining_weight_g: 0.5 },
    ]));
    api.use.mockResolvedValue(undefined);
    renderTab();
    fireEvent.click(await screen.findByRole('button', { name: 'profilePage.spoolActions.use' }));
    const amount = await screen.findByRole('spinbutton');
    expect(amount).toHaveAttribute('max', '0.5');
    expect(amount).toHaveValue(0.5);
    expect(amount).toBeValid();
    fireEvent.submit(amount.closest('form')!);
    await waitFor(() => expect(api.use).toHaveBeenCalledWith(1, 0.5));
  });

  it('keeps the form open after a conflict and accepts a revised amount', async () => {
    api.use.mockRejectedValueOnce({ response: { status: 409, data: { detail: {
      code: 'ERR_SPOOL_WEIGHT_CONFLICT', params: { remaining_weight_g: 20 },
    } } } }).mockResolvedValueOnce(undefined);
    renderTab();
    fireEvent.click((await screen.findAllByRole('button', { name: 'profilePage.spoolActions.use' }))[0]);
    const amount = await screen.findByRole('spinbutton');
    fireEvent.change(amount, { target: { value: '50' } });
    fireEvent.submit(amount.closest('form')!);
    expect(await screen.findByRole('alert')).toHaveTextContent('profilePage.spoolUseModal.remainingChanged');
    expect(amount).toHaveAttribute('max', '20');
    expect(amount).toHaveValue(50);
    fireEvent.change(amount, { target: { value: '20' } });
    fireEvent.submit(amount.closest('form')!);
    await waitFor(() => expect(screen.queryByRole('spinbutton')).toBeNull());
    expect(api.use.mock.calls).toEqual([[1, 50], [1, 20]]);
  });

  it('shows and enforces the single manual write-off limit on large rolls', async () => {
    api.feed.mockResolvedValue(feedPage([
      { ...spool(1), initial_weight_g: 6000, used_weight_g: 0, remaining_weight_g: 6000 },
    ]));
    renderTab();
    fireEvent.click(await screen.findByRole('button', { name: 'profilePage.spoolActions.use' }));
    const amount = await screen.findByRole('spinbutton');
    expect(screen.getByText('profilePage.spoolUseModal.singleLimit')).toBeVisible();
    expect(amount).toHaveAttribute('max', '5000');
    fireEvent.change(amount, { target: { value: '5500' } });
    expect(amount).toBeInvalid();
    fireEvent.submit(amount.closest('form')!);
    expect(api.use).not.toHaveBeenCalled();
    fireEvent.change(amount, { target: { value: '5000' } });
    expect(amount).toBeValid();
  });

  it('deletes the spool only after the question is answered', async () => {
    api.delete.mockResolvedValue(undefined);
    renderTab();
    await screen.findAllByText('Galaxy PLA');

    fireEvent.click(screen.getAllByRole('button', { name: 'profilePage.spoolActions.delete' })[2]);
    const question = await screen.findByText('profilePage.spoolActions.deleteConfirm');
    expect(question).toBeInTheDocument();
    expect(api.delete).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'confirmDeleteModal.delete' }));
    await waitFor(() => expect(api.delete).toHaveBeenCalledWith(3));
  });

  it('groups the tab by material and loads a group only when it is expanded', async () => {
    const groups: SpoolGroupsResponse = {
      items: [
        { key: 'f:12', spool_count: 2, state_counts: { active: 2, shelf: 0, archived: 0, empty: 0 },
          available_remaining_weight_g: 1600, unknown_mass_count: 1, latest_spool: spool(1) },
        { key: 's:3', spool_count: 1, state_counts: { active: 1, shelf: 0, archived: 0, empty: 0 },
          available_remaining_weight_g: 800, unknown_mass_count: 0, latest_spool: spool(3) },
      ],
      next_cursor: null,
      summary: { total: 3, group_count: 2, available_remaining_weight_g: 2400, unknown_mass_count: 1 },
    };
    api.groups.mockResolvedValue(groups);
    renderTab();
    await screen.findAllByText('Galaxy PLA');

    fireEvent.click(screen.getByRole('button', { name: /profilePage.spoolShelf.groupToggle/ }));
    const header = (await screen.findByText('profilePage.spoolShelf.spoolCount')).closest('button')!;
    expect(api.groups).toHaveBeenCalledWith(expect.objectContaining({ state: 'active', limit: 24 }), expect.anything());
    expect(within(header).getByText('profilePage.spoolShelf.unknownMass')).toBeInTheDocument();
    expect(api.feed).not.toHaveBeenCalledWith(expect.objectContaining({ group_key: 'f:12' }), expect.anything());

    fireEvent.click(header);
    await waitFor(() => expect(api.feed).toHaveBeenCalledWith(
      expect.objectContaining({ group_key: 'f:12', state: 'active' }),
      expect.anything(),
    ));
    expect(header).toHaveAttribute('aria-expanded', 'true');
  });

  it('creates a folder and puts a spool into it', async () => {
    api.createCollection.mockImplementation(async (name: string) => {
      folders = [{ id: 5, name, spool_count: 0 }];
      return folders[0];
    });
    api.updateCollectionMembers.mockResolvedValue({ id: 5, name: 'Dry box', spool_count: 1 });
    renderTab();
    await screen.findAllByText('Galaxy PLA');

    fireEvent.click(screen.getByRole('button', { name: 'profilePage.spoolShelf.newFolder' }));
    const input = screen.getByRole('textbox', { name: 'profilePage.spoolShelf.folderNamePlaceholder' });
    fireEvent.change(input, { target: { value: '  Dry box ' } });
    fireEvent.submit(input.closest('form')!);
    await waitFor(() => expect(api.createCollection).toHaveBeenCalledWith('Dry box'));
    await screen.findByRole('button', { name: /Dry box/ });

    fireEvent.click(screen.getAllByRole('button', { name: 'profilePage.spoolShelf.putInFolder' })[0]);
    const dialog = await screen.findByRole('dialog', { name: 'profilePage.spoolShelf.pickerTitle' });
    fireEvent.click(within(dialog).getByRole('checkbox', { name: 'Dry box' }));
    await waitFor(() => expect(api.updateCollectionMembers).toHaveBeenCalledWith(5, { add: [1] }));
    expect(within(dialog).getByRole('checkbox', { name: 'Dry box' })).toBeChecked();
  });

  it('asks before deleting a folder', async () => {
    folders = [{ id: 7, name: 'Silk', spool_count: 2 }];
    api.deleteCollection.mockResolvedValue(undefined);
    renderTab();

    fireEvent.click(await screen.findByRole('button', { name: /Silk/ }));
    await waitFor(() => expect(api.feed).toHaveBeenCalledWith(
      expect.objectContaining({ collection_id: 7 }),
      expect.anything(),
    ));
    fireEvent.click(screen.getByRole('button', { name: 'profilePage.spoolShelf.deleteFolder' }));
    expect(screen.getByText('profilePage.spoolShelf.deleteFolderMessage')).toBeInTheDocument();
    expect(api.deleteCollection).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'confirmDeleteModal.delete' }));
    await waitFor(() => expect(api.deleteCollection).toHaveBeenCalledWith(7));
  });

  it('saves the account alert with 100 g and a spool alert with the entered grams', async () => {
    renderTab();
    await screen.findAllByText('Galaxy PLA');

    const toggle = await screen.findByRole('button', { name: /profilePage.stockAlerts.toggle/ });
    await waitFor(() => expect(api.alertRules).toHaveBeenCalled());
    fireEvent.click(toggle);
    await waitFor(() => expect(api.saveAlertRule).toHaveBeenCalledWith(
      { scope: 'all', threshold_g: 100, enabled: true },
    ));

    fireEvent.click(screen.getAllByRole('button', { name: 'profilePage.stockAlerts.spoolButton' })[0]);
    const dialog = await screen.findByRole('dialog', { name: 'profilePage.stockAlerts.title' });
    fireEvent.change(within(dialog).getByRole('textbox', { name: 'profilePage.stockAlerts.thresholdLabel' }), {
      target: { value: '250' },
    });
    fireEvent.click(within(dialog).getByRole('button', { name: 'common.save' }));
    await waitFor(() => expect(api.saveAlertRule).toHaveBeenLastCalledWith(
      { scope: 'spool', spool_id: 1, threshold_g: 250, enabled: true },
    ));
  });
});
