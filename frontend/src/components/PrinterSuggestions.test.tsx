import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { PhysicalPrinter } from '../api/client';
import { PrinterSuggestions } from './PrinterSuggestions';

const api = vi.hoisted(() => ({
  suggestions: vi.fn(),
  resolveSuggestions: vi.fn(),
  previewMerge: vi.fn(),
  merge: vi.fn(),
}));

vi.mock('../api/client', () => ({ physicalPrintersAPI: api }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, params?: Record<string, unknown>) =>
      params ? `${key}:${Object.entries(params).filter(([name]) => name !== 'defaultValue').map(([, value]) => value).join(',')}` : key,
  }),
}));
// The choice per row is a plain list here; the real control is tested on its own.
vi.mock('./Dropdown', () => ({
  Dropdown: ({
    value,
    options,
    onChange,
  }: {
    value: string;
    options: Array<{ value: string; label: string }>;
    onChange: (value: string) => void;
  }) => (
    <select value={value} onChange={(event) => onChange(event.target.value)}>
      {options.map((option) => (
        <option key={option.value} value={option.value}>
          {option.label}
        </option>
      ))}
    </select>
  ),
}));

const seen = (id: number, name: string) => ({
  id,
  name,
  catalog_printer_name: null,
  profile_names: [],
  created_at: '2026-12-02T10:00:00Z',
  same_model_printer_ids: [],
});
const mine = [{ id: 50, name: 'Garage A1' }] as unknown as PhysicalPrinter[];

function show(onSetUp = vi.fn(), defaultOpen = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <PrinterSuggestions confirmed={mine} userId={1} onSetUp={onSetUp} defaultOpen={defaultOpen} />
    </QueryClientProvider>,
  );
  return onSetUp;
}

describe('printers found in OrcaSlicer', () => {
  beforeEach(() => {
    Object.values(api).forEach((mock) => mock.mockReset());
    api.suggestions.mockResolvedValue([seen(1, 'Voron'), seen(2, 'Old profile'), seen(3, 'A1'), seen(4, 'Later')]);
  });

  it('settles several at once and says what happened to each', async () => {
    api.resolveSuggestions.mockResolvedValue([
      { id: 1, status: 'confirmed' },
      { id: 2, status: 'dismissed' },
    ]);
    api.previewMerge.mockResolvedValue({ allowed: true, revision: 'r1', target_id: 50 });
    api.merge.mockResolvedValue(undefined);
    const onSetUp = show();

    // Next to existing printers the list waits in one line until asked for.
    fireEvent.click(await screen.findByRole('button', { name: 'printerSuggestions.review' }));
    const choices = await screen.findAllByRole('combobox');
    // Nothing is attached to an existing printer unless the person says so.
    expect(choices.map((choice) => (choice as HTMLSelectElement).value)).toEqual(['new', 'new', 'new', 'new']);
    fireEvent.change(choices[1], { target: { value: 'hide' } });
    fireEvent.change(choices[2], { target: { value: 'same:50' } });
    fireEvent.click(screen.getByRole('checkbox', { name: 'printerSuggestions.select:Later' }));
    fireEvent.click(screen.getByRole('button', { name: 'printerSuggestions.apply:3' }));

    await screen.findByText('printerSuggestions.result.mergedInto:Garage A1');
    // One request for the plain choices; the merge goes through its own check.
    expect(api.resolveSuggestions).toHaveBeenCalledTimes(1);
    expect(api.resolveSuggestions).toHaveBeenCalledWith([
      { id: 1, action: 'confirm' },
      { id: 2, action: 'dismiss' },
    ]);
    expect(api.merge).toHaveBeenCalledWith(3, 50, 'r1');
    expect(screen.getByText('printerSuggestions.result.added')).toBeInTheDocument();
    expect(screen.getByText('printerSuggestions.result.hidden')).toBeInTheDocument();
    // The one left unticked is still there to decide later.
    expect(screen.getByRole('checkbox', { name: 'printerSuggestions.select:Later' })).toBeInTheDocument();

    // Two became printers (added and merged): the way on is to set them up.
    fireEvent.click(screen.getByRole('button', { name: 'printerSuggestions.setUp:2' }));
    expect(onSetUp).toHaveBeenCalledTimes(1);
  });

  it('keeps a printer that could not be saved in the list, with the reason', async () => {
    api.suggestions.mockResolvedValue([seen(1, 'Voron'), seen(3, 'A1')]);
    api.resolveSuggestions.mockResolvedValue([{ id: 1, status: 'confirmed' }]);
    api.previewMerge.mockResolvedValue({ allowed: false, reason: 'facts_conflict' });
    show(vi.fn(), true);

    const choices = await screen.findAllByRole('combobox');
    fireEvent.change(choices[1], { target: { value: 'same:50' } });
    fireEvent.click(screen.getByRole('button', { name: 'printerSuggestions.apply:2' }));

    // One printer failing does not undo the other.
    await screen.findByText('printerSuggestions.result.added');
    expect(screen.getByRole('alert')).toHaveTextContent('printerConnections.mergeReasons.facts_conflict');
    expect(api.merge).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'printerSuggestions.apply:1' })).toBeEnabled(),
    );
  });
});
