import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { describe, expect, it, vi } from 'vitest';
import type { CatalogCurationProposal } from '../../../types/api';
import { adminCatalogCurationAPI } from '../../../api/client';
import { ProposalReworkEditor } from './ProposalReworkEditor';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key.split('.').at(-1), i18n: { language: 'en' } }),
  initReactI18next: { type: '3rdParty', init: () => undefined },
}));
vi.mock('../../../api/client', () => ({ adminCatalogCurationAPI: { rework: vi.fn() } }));

const rows = ['one', 'two', 'three'].map((key) => ({ filament_key: key, brand_key: 'maker', line: 'PLA',
  name: key, color_name: key, diameter: 1.75, enabled: false }));
const proposal: CatalogCurationProposal = {
  id: 8, revision: 3, title: 'Source', status: 'applied', applied_batch_id: 9,
  created_at: '', updated_at: '', created_by_user_id: null, created_by_service_account_id: 12,
  evidence: [], source_facts: [], unmapped_facts: [], coverage_note: '',
  draft: { filename: 'test.json', brands: [{ brand_key: 'maker', name: 'Maker' }], filaments: rows,
    brand_markets: [], filament_markets: [], presets: [] },
  application: {
    summary: { create: 1, update: 0, noop: 0, skipped: 2, error: 0 },
    rows: rows.map((row, i) => ({ key: row.filament_key, row: i + 2, status: i === 1 ? 'create' : 'skipped', message: null })),
  },
};

function mount(source = proposal) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const saved = vi.fn();
  const api = vi.mocked(adminCatalogCurationAPI.rework);
  api.mockReset().mockResolvedValue({ ...source, id: 10, revision: 1, status: 'draft', applied_batch_id: null,
    rework: { source_id: source.id, state: 'returned', keys: ['one', 'three'], fields: ['bed'], comment: '' } });
  render(<QueryClientProvider client={client}>
    <ProposalReworkEditor source={source} initialKey="one" onSaved={saved} onBack={vi.fn()} onOpen={vi.fn()} />
  </QueryClientProvider>);
  return { api, saved };
}
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }));
const fill = (name: string, value: string) => fireEvent.change(screen.getByRole('textbox', { name }), { target: { value } });

describe('reviewing skipped materials', () => {
  it('only returns selected skipped keys, keeps feedback on group selection, and requires confirmation', async () => {
    const { api, saved } = mount();
    expect(screen.queryByRole('button', { name: 'two' })).toBeNull();
    fireEvent.click(screen.getByRole('checkbox', { name: 'mark · bed' }));
    fill('comment', 'Check the plate temperature');
    click('selectAll');
    expect(screen.queryByRole('textbox', { name: 'diameter' })).toBeNull();
    click(/^send/);
    expect(api).not.toHaveBeenCalled();
    click('confirm');
    await waitFor(() => expect(saved).toHaveBeenCalledOnce());
    expect(api).toHaveBeenCalledWith(8, { action: 'return', revision: 3, keys: ['one', 'three'],
      fields: ['bed'], comment: 'Check the plate temperature' });
  });

  it('normalizes changed values only, keeps the source immutable and can edit and return together', async () => {
    const { api } = mount();
    fill('hex', '#abc');
    fill('diameter', '2,85');
    fireEvent.click(screen.getByRole('checkbox', { name: 'mark · nozzle' }));
    click(/^send/);
    click('confirm');
    await waitFor(() => expect(api).toHaveBeenCalledWith(8, { action: 'return', revision: 3,
      keys: ['one'], fields: ['nozzle'], comment: '', changes: { color_hex: '#AABBCC', diameter: 2.85 } }));
    expect(rows[0].diameter).toBe(1.75);
  });

  it('blocks malformed values and preserves edits when a stale save is rejected', async () => {
    const { api } = mount({ ...proposal, created_by_service_account_id: null });
    expect(screen.queryByRole('button', { name: /^send/ })).toBeNull();
    fill('hex', '#12');
    click('save');
    expect(screen.getByRole('alert')).toHaveTextContent('hexInvalid');
    fill('hex', '#123456');
    api.mockRejectedValueOnce({ response: { data: {} } });
    click('save');
    click('confirm');
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('requestError'));
    expect(screen.getByRole('textbox', { name: 'hex' })).toHaveValue('#123456');
    expect(api).toHaveBeenCalledWith(8, { revision: 3, action: 'save', keys: ['one'], changes: { color_hex: '#123456' } });
  });
});
