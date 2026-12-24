import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { DuplicatePrintersHint } from './DuplicatePrintersHint';

const api = vi.hoisted(() => ({
  listDuplicates: vi.fn(),
  list: vi.fn(),
  previewMerge: vi.fn(),
  merge: vi.fn(),
  answerDifferent: vi.fn(),
}));

vi.mock('../api/client', () => ({ physicalPrintersAPI: api }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, params?: Record<string, unknown>) =>
      params ? `${key}:${Object.values(params).join(',')}` : key,
  }),
}));
vi.mock('./ConfirmModal', () => ({
  ConfirmModal: ({ isOpen, onConfirm }: { isOpen: boolean; onConfirm: () => void }) =>
    isOpen ? <button type="button" onClick={onConfirm}>confirm-merge</button> : null,
}));

function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <DuplicatePrintersHint userId={1} />
    </QueryClientProvider>,
  );
}

describe('DuplicatePrintersHint', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.listDuplicates.mockResolvedValue([{ printer_ids: [147, 2342], shared_prints: 9 }]);
    api.list.mockResolvedValue([
      { id: 147, name: 'Bambu Lab P2S', is_mine: true },
      { id: 2342, name: 'Bambu P2S', is_mine: false, owner_name: 'member' },
    ]);
    api.previewMerge.mockImplementation(async (source: number, target: number) => ({
      source_id: source, target_id: target, source_name: 's', target_name: 't', allowed: true,
      reason: null, revision: 'r'.repeat(64), configurations: 0, connections: 1, history: 4,
      repeated_prints: 9,
    }));
    api.merge.mockResolvedValue(undefined);
  });

  // Mixing up the direction would delete the card the person asked to keep.
  it('keeps the card the person chose and merges the other one into it', async () => {
    show();
    fireEvent.click(await screen.findByText('printerDuplicates.keep:Bambu Lab P2S'));
    fireEvent.click(await screen.findByText('confirm-merge'));

    await waitFor(() => expect(api.merge).toHaveBeenCalledWith(2342, 147, 'r'.repeat(64)));
    expect(api.previewMerge).toHaveBeenCalledWith(2342, 147);
  });

  // An answer kept only in the browser was asked again on the next computer.
  it('keeps "different printers" on the server and stays while that failed', async () => {
    api.answerDifferent.mockRejectedValueOnce(new Error('offline')).mockResolvedValue(undefined);
    show();
    fireEvent.click(await screen.findByText('printerDuplicates.different'));
    expect(await screen.findByText('printerConnections.failed')).toBeInTheDocument();
    expect(screen.getByText('printerDuplicates.title')).toBeInTheDocument();

    fireEvent.click(screen.getByText('printerDuplicates.different'));
    await waitFor(() => expect(screen.queryByText('printerDuplicates.title')).toBeNull());
    expect(api.answerDifferent).toHaveBeenLastCalledWith([147, 2342]);
  });
});
