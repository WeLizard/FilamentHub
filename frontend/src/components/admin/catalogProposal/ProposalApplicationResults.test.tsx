import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { CatalogCurationListItem, CatalogCurationProposal } from '../../../types/api';
import { ProposalApplicationResults } from './ProposalApplicationResults';
import { applicationStatusKey, applicationTotals } from './proposalRework';

vi.mock('react-i18next', async () => {
  const { default: i18next } = await import('i18next');
  const { default: translation } = await import('../../../locales/ru/translation.json');
  const i18n = i18next.createInstance();
  await i18n.init({ lng: 'ru', resources: { ru: { translation } } });
  return {
    useTranslation: () => ({ t: i18n.t.bind(i18n), i18n }),
    initReactI18next: { type: '3rdParty', init: () => undefined },
  };
});

const filament = (key: string, name: string, line: string, color: string, hex?: string) => ({
  enabled: true, filament_key: key, brand_key: 'maker', mode: 'create', name, line,
  material_type: line, color_name: color, color_hex: hex, diameter: 1.75,
});

function makeProposal({ id = 2, brand = 'eSUN', filaments = [
  filament('esun-abs-black', 'ABS BLACK', 'ABS', 'BLACK', '#272729'),
  filament('esun-abs-blue', 'ABS BLUE', 'ABS', 'BLUE', '#01378D'),
  filament('esun-abs-white', 'ABS WHITE', 'ABS', 'WHITE'),
], statuses = ['skipped', 'create', 'skipped'], messages = ['Disabled by administrator', null, 'Disabled by administrator'] as (string | null)[], brands = [brand] }: {
  id?: number; brand?: string; filaments?: ReturnType<typeof filament>[];
  statuses?: ('skipped' | 'create' | 'update' | 'noop' | 'error')[]; messages?: (string | null)[]; brands?: string[];
} = {}) {
  const rows = filaments.map((row, index) => ({ row: index + 2, key: row.filament_key, status: statuses[index], message: messages[index] }));
  const counts = { create: 0, update: 0, noop: 0, skipped: 0, error: 0 };
  statuses.forEach((status) => { counts[status] += 1; });
  return {
    id, title: `${brand} materials`, status: 'applied', revision: 1,
    created_by_user_id: 1, created_by_service_account_id: null,
    created_at: '2027-01-02T00:00:00Z', updated_at: '2027-01-02T00:00:00Z',
    applied_batch_id: id, evidence: [], source_facts: [], unmapped_facts: [], coverage_note: '',
    draft: { filename: 'catalog.json', brands: brands.map((name) => ({ brand_key: name.toLowerCase(), name })), filaments },
    application: { rows, summary: counts },
  } as unknown as CatalogCurationProposal;
}

function makeListItem(proposal: CatalogCurationProposal, rework?: object) {
  const summary = proposal.application?.summary;
  return {
    id: proposal.id, title: proposal.title, status: proposal.status, revision: proposal.revision,
    created_by_user_id: proposal.created_by_user_id, created_by_service_account_id: proposal.created_by_service_account_id,
    created_at: proposal.created_at, updated_at: proposal.updated_at, applied_batch_id: proposal.applied_batch_id,
    brand_name: proposal.draft.brands[0]?.name, brand_count: proposal.draft.brands.length,
    filament_count: proposal.draft.filaments.length, application_summary: summary,
    reworks: rework ? [rework] : undefined,
  } as unknown as CatalogCurationListItem;
}

function subject(proposal: CatalogCurationProposal, options: Partial<Parameters<typeof ProposalApplicationResults>[0]> = {}) {
  return <ProposalApplicationResults proposal={proposal} items={[makeListItem(proposal)]} total={1} onSelect={vi.fn()} onEdit={options.onEdit ?? vi.fn()} showDraft={false} onToggleDraft={vi.fn()} {...options} />;
}

describe('ProposalApplicationResults', () => {
  it('keeps outcome totals honest and reports the partial state', () => {
    expect(applicationTotals({ create: 1, update: 0, noop: 0, skipped: 2, error: 0 })).toEqual({ applied: 1, notApplied: 2, total: 3 });
    expect(applicationStatusKey({ create: 1, update: 0, noop: 0, skipped: 2, error: 0 })).toBe('adminCatalogImport.curation.application.partial');
  });

  it('groups rows by material line, labels the shared disable reason once and opens a row for editing', () => {
    const proposal = makeProposal();
    const onEdit = vi.fn();
    render(subject(proposal, { onEdit }));

    expect(screen.getByText(/Строки отключены в предложении\./)).toBeInTheDocument();
    expect(screen.getAllByText('ABS').length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: /BLACK/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /BLACK/ }));
    expect(onEdit).toHaveBeenCalledWith(proposal, 'esun-abs-black');

    fireEvent.click(screen.getByRole('button', { name: 'Таблица' }));
    expect(screen.getByRole('button', { name: /WHITE/ })).toBeInTheDocument();
    fireEvent.change(screen.getByRole('textbox', { name: 'Найти материал или цвет' }), { target: { value: 'white' } });
    expect(screen.getByRole('button', { name: /WHITE/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /BLACK/ })).not.toBeInTheDocument();
  });

  it('gives a single skipped CACTUS material a clear edit action on narrow layouts', () => {
    const proposal = makeProposal({ id: 1, brand: 'CACTUS', filaments: [
      filament('cactus-petg-clear', 'PETG прозрачный', 'PETG прозрачный', 'Зеленый прозрачный'),
    ], statuses: ['skipped'], messages: [null] });
    const onEdit = vi.fn();
    render(subject(proposal, { onEdit }));

    const edit = screen.getByRole('button', { name: 'Редактировать материал' });
    expect(edit).toBeInTheDocument();
    expect(screen.getByText('Причина отключения не указана.')).toBeInTheDocument();
    fireEvent.click(edit);
    expect(onEdit).toHaveBeenCalledWith(proposal, 'cactus-petg-clear');
  });

  it('keeps applied and unchanged material outcomes on separate tabs', () => {
    const proposal = makeProposal({
      statuses: ['skipped', 'create', 'noop'], messages: ['Disabled by administrator', null, null],
    });
    render(subject(proposal));
    fireEvent.click(within(screen.getByRole('navigation')).getByRole('button', { name: /Применено/ }));
    expect(screen.getByText('BLUE')).toBeInTheDocument();
    expect(screen.queryByText('BLACK')).not.toBeInTheDocument();
    fireEvent.click(within(screen.getByRole('navigation')).getByRole('button', { name: /Уже совпадало/ }));
    expect(screen.getByText('WHITE')).toBeInTheDocument();
  });

  it('shows the recorded created and updated status in table view', () => {
    const proposal = makeProposal({
      statuses: ['create', 'noop', 'update'], messages: [null, null, null],
    });
    render(subject(proposal));
    fireEvent.click(within(screen.getByRole('navigation')).getByRole('button', { name: /Применено/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Таблица' }));
    expect(screen.getByText('Создана')).toBeInTheDocument();
    expect(screen.getByText('Обновлена')).toBeInTheDocument();
  });

  it('shows brand-wide totals only when every known brand has one complete result', () => {
    const esun = makeProposal({ id: 2 });
    const second = makeProposal({ id: 3, filaments: [filament('x', 'PLA+', 'PLA+', 'WHITE')], statuses: ['create'], messages: [null] });
    const items = [makeListItem(esun), makeListItem(second)];
    const onBrand = vi.fn();
    const onSelect = vi.fn();
    const view = render(subject(esun, { items, total: 2, onSelect, onBrand }));
    fireEvent.click(screen.getByRole('button', { name: /eSUN.*2.*4.*2/ }));
    expect(onBrand).toHaveBeenCalledWith([2, 3]);
    view.rerender(subject(esun, { items, total: 3, onSelect, onBrand }));
    expect(screen.getByRole('button', { name: /eSUN/ })).toBeDisabled();
    fireEvent.click(within(view.container).getByRole('button', { name: /№3/ }));
    expect(onSelect).toHaveBeenCalledWith(3);
  });
});
