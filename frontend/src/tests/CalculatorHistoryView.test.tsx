import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider, useInfiniteQuery } from '@tanstack/react-query';
import { describe, expect, it, vi } from 'vitest';

import type { CalculatorHistoryEntrySummary } from '../types/api';
import { shouldShowInitialHistoryError } from '../utils/calculatorHistoryQueries';

vi.mock('react-i18next', () => ({
  initReactI18next: { type: '3rdParty', init: () => undefined },
  useTranslation: () => ({
    t: (key: string, variables?: { weight?: string }) => {
      switch (key) {
        case 'profilePage.calculator.historyManualTitle': return 'Manual estimate';
        case 'profilePage.calculator.historyManualWeight': return `${variables?.weight} g`;
        case 'profilePage.calculator.historyCurrencyUnknown': return 'Currency unspecified';
        case 'profilePage.calc.h': return 'h';
        default: return key;
      }
    },
    i18n: { language: 'en' },
  }),
}));

const entry = (id: number): CalculatorHistoryEntrySummary => ({
  id,
  title: `Estimate ${id}`,
  created_at: '2026-09-12T12:00:00Z',
  total_cost: id,
  quantity: 1,
  source: 'manual',
});

describe('Calculator history feed', () => {
  it('keeps loaded pages and classifies a next-page failure separately', async () => {
    const queryPage = vi.fn(async ({ pageParam }: { pageParam: string | null }) => {
      if (pageParam === 'page-2') throw new Error('second page unavailable');
      return { items: [entry(1)], total: 2, next_cursor: 'page-2' };
    });
    const Harness = () => {
      const query = useInfiniteQuery({
        queryKey: ['history-query-state-test'],
        queryFn: ({ pageParam }) => queryPage({ pageParam }),
        initialPageParam: null as string | null,
        getNextPageParam: (lastPage) => lastPage.next_cursor ?? undefined,
        retry: false,
      });
      const count = query.data?.pages.flatMap((page) => page.items).length ?? 0;
      return (
        <>
          <span>count:{count}</span>
          {shouldShowInitialHistoryError(query.error, query.data?.pages) ? <span>initial-error</span> : null}
          {query.isFetchNextPageError ? <span>next-page-error</span> : null}
          <button type="button" onClick={() => void query.fetchNextPage()}>next</button>
        </>
      );
    };
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><Harness /></QueryClientProvider>);

    expect(await screen.findByText('count:1')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'next' }));
    expect(await screen.findByText('next-page-error')).toBeInTheDocument();
    expect(screen.getByText('count:1')).toBeInTheDocument();
    expect(screen.queryByText('initial-error')).not.toBeInTheDocument();
    await waitFor(() => expect(queryPage).toHaveBeenCalledTimes(2));
  });

  it('exposes a retry action when the first compact page fails', async () => {
    const { HistoryView } = await import('../pages/CalculatorPage');
    const onRetryLoad = vi.fn();
    render(
      <HistoryView
        entries={[]}
        historyLoadError="History unavailable"
        historyLoadMoreError={null}
        isDeletingHistory={false}
        restoringEntryId={null}
        failedRestoreEntryId={null}
        isLoading={false}
        isLoadingMore={false}
        hasMore={false}
        total={0}
        onRetryLoad={onRetryLoad}
        onLoadMore={vi.fn()}
        onDeleteEntry={vi.fn()}
        onRestoreEntry={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'common.retry' }));
    expect(onRetryLoad).toHaveBeenCalledTimes(1);
  });

  it('renders appended entries and exposes a retryable next-page error', async () => {
    const { HistoryView } = await import('../pages/CalculatorPage');
    const onLoadMore = vi.fn();
    render(
      <HistoryView
        entries={[entry(2), entry(1)]}
        historyLoadError={null}
        historyLoadMoreError="Next page failed"
        isDeletingHistory={false}
        restoringEntryId={null}
        failedRestoreEntryId={null}
        isLoading={false}
        isLoadingMore={false}
        hasMore
        total={3}
        onRetryLoad={vi.fn()}
        onLoadMore={onLoadMore}
        onDeleteEntry={vi.fn()}
        onRestoreEntry={vi.fn()}
      />,
    );

    expect(screen.getByText('Estimate 2')).toBeInTheDocument();
    expect(screen.getByText('Estimate 1')).toBeInTheDocument();
    expect(screen.getByText('Next page failed')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'profilePage.calculator.historyLoadMore' }));
    expect(onLoadMore).toHaveBeenCalledTimes(1);
  });

  it('removes the load-more action at the terminal cursor', async () => {
    const { HistoryView } = await import('../pages/CalculatorPage');
    render(
      <HistoryView
        entries={[entry(1)]}
        historyLoadError={null}
        historyLoadMoreError={null}
        isDeletingHistory={false}
        restoringEntryId={null}
        failedRestoreEntryId={null}
        isLoading={false}
        isLoadingMore={false}
        hasMore={false}
        total={1}
        onRetryLoad={vi.fn()}
        onLoadMore={vi.fn()}
        onDeleteEntry={vi.fn()}
        onRestoreEntry={vi.fn()}
      />,
    );

    expect(screen.queryByRole('button', { name: 'profilePage.calculator.historyLoadMore' })).not.toBeInTheDocument();
  });

  it('shows hydration progress and exposes retry on the failed entry', async () => {
    const { HistoryView } = await import('../pages/CalculatorPage');
    const onRestoreEntry = vi.fn();
    const { rerender } = render(
      <HistoryView
        entries={[entry(1)]}
        historyLoadError={null}
        historyLoadMoreError={null}
        isDeletingHistory={false}
        restoringEntryId={1}
        failedRestoreEntryId={null}
        isLoading={false}
        isLoadingMore={false}
        hasMore={false}
        total={1}
        onRetryLoad={vi.fn()}
        onLoadMore={vi.fn()}
        onDeleteEntry={vi.fn()}
        onRestoreEntry={onRestoreEntry}
      />,
    );
    expect(screen.getByRole('button', { name: 'profilePage.calculator.restoreHistoryEntry' })).toBeDisabled();

    rerender(
      <HistoryView
        entries={[entry(1)]}
        historyLoadError={null}
        historyLoadMoreError={null}
        isDeletingHistory={false}
        restoringEntryId={null}
        failedRestoreEntryId={1}
        isLoading={false}
        isLoadingMore={false}
        hasMore={false}
        total={1}
        onRetryLoad={vi.fn()}
        onLoadMore={vi.fn()}
        onDeleteEntry={vi.fn()}
        onRestoreEntry={onRestoreEntry}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'common.retry' }));
    expect(onRestoreEntry).toHaveBeenCalledWith(expect.objectContaining({ id: 1 }));
  });

  it('uses each estimate currency and localizes automatic titles without replacing custom ones', async () => {
    const { HistoryView } = await import('../pages/CalculatorPage');
    render(
      <HistoryView
        entries={[
          { ...entry(1), currency: 'RUB', manual_summary: { weight_g: 137, time_hours: 3, is_legacy: false } },
          { ...entry(2), title: 'Exclusive prototype', currency: 'USD' },
          { ...entry(3), currency: null },
        ]}
        historyLoadError={null}
        historyLoadMoreError={null}
        isDeletingHistory={false}
        restoringEntryId={null}
        failedRestoreEntryId={null}
        isLoading={false}
        isLoadingMore={false}
        hasMore={false}
        total={3}
        onRetryLoad={vi.fn()}
        onLoadMore={vi.fn()}
        onDeleteEntry={vi.fn()}
        onRestoreEntry={vi.fn()}
      />,
    );

    expect(screen.getByText('Manual estimate · 137 g · 3 h')).toBeInTheDocument();
    expect(screen.getByText('Exclusive prototype')).toBeInTheDocument();
    expect(screen.getByText('1.00 ₽')).toBeInTheDocument();
    expect(screen.getByText('2.00 $')).toBeInTheDocument();
    expect(screen.getByText('3.00 Currency unspecified')).toBeInTheDocument();
  });
});
