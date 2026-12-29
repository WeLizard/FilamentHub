import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { WikiArticleListResponse, WikiLanguage } from '../types/api';
import { WikiPage } from './WikiPage';

const mocks = vi.hoisted(() => ({
  language: 'ru' as WikiLanguage,
  listArticles: vi.fn(),
  listCategories: vi.fn(),
  searchArticles: vi.fn(),
}));

vi.mock('../api/client', () => ({ wikiAPI: mocks }));
vi.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ user: null }) }));
vi.mock('../components/SEOHead', () => ({ SEOHead: () => null }));
vi.mock('../components/wiki', () => ({
  WikiAuthoringModal: () => null,
  WikiPeerReviewModal: () => null,
}));
vi.mock('react-router-dom', () => ({ useNavigate: () => vi.fn() }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, values?: { count?: number; shown?: number; total?: number }) => {
      if (key === 'wikiPage.searchResults') return `Results (${values?.count})`;
      if (key === 'wikiPage.searchShown') return `Shown ${values?.shown} of ${values?.total}`;
      return key;
    },
    i18n: { resolvedLanguage: mocks.language },
  }),
}));

function result(page: number, total: number, titles: string[]): WikiArticleListResponse {
  return {
    items: titles.map((title, index) => ({
      id: (page - 1) * 20 + index + 1,
      category_id: 1,
      title,
      slug: title,
      content_key: title,
      summary: 'Article summary',
      language: mocks.language,
      space_key: 'knowledge',
      provenance: 'editorial',
      tags: null,
      author: null,
      published: true,
      order: 0,
      views: 0,
      created_at: '2026-12-29T00:00:00Z',
      updated_at: '2026-12-29T00:00:00Z',
    })),
    total,
    page,
    page_size: 20,
    total_pages: Math.ceil(total / 20),
  };
}

function renderWiki() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const page = () => (
    <QueryClientProvider client={queryClient}>
      <WikiPage />
    </QueryClientProvider>
  );
  const { rerender } = render(page());
  return () => rerender(page());
}

async function submitSearch(value: string) {
  const input = await screen.findByRole('textbox', { name: 'wikiPage.searchPlaceholder' });
  fireEvent.change(input, { target: { value } });
  fireEvent.submit(input.closest('form')!);
}

beforeEach(() => {
  mocks.language = 'ru';
  mocks.listArticles.mockReset().mockResolvedValue(result(1, 0, []));
  mocks.listCategories.mockReset().mockResolvedValue({ items: [] });
  mocks.searchArticles.mockReset();
});

afterEach(cleanup);

describe('WikiPage', () => {
  it('requests the two ranked lists for published knowledge in the current language', async () => {
    mocks.listArticles.mockImplementation(({ sort }) => (
      result(1, 1, sort ? [sort] : [])
    ));
    renderWiki();

    expect(await screen.findByRole('heading', { name: 'popular' })).toBeVisible();
    expect(await screen.findByText('recent')).toBeVisible();
    expect(mocks.listArticles).toHaveBeenCalledWith(
      { page: 1, page_size: 4, language: 'ru', space: 'knowledge', sort: 'popular', published_only: true },
    );
    expect(mocks.listArticles).toHaveBeenCalledWith(
      { page: 1, page_size: 5, language: 'ru', space: 'knowledge', sort: 'recent', published_only: true },
    );
  });

  it.each([
    ['popular', 'recent'],
    ['recent', 'popular'],
  ])('keeps search and %s section retry independent when it fails', async (failedSort, workingSort) => {
    let failed = false;
    mocks.listArticles.mockImplementation(({ sort }) => {
      if (sort === failedSort && !failed) {
        failed = true;
        return Promise.reject(new Error('HTTP 500'));
      }
      return result(1, 1, sort ? [sort] : []);
    });
    mocks.searchArticles.mockResolvedValue(result(1, 1, ['Search result']));
    renderWiki();

    expect(await screen.findByText(workingSort)).toBeVisible();
    const failedSection = await screen.findByRole('region', { name: `wikiPage.${failedSort}Articles` });
    expect(within(failedSection).getByRole('alert')).toHaveTextContent('wikiPage.errorLoadFailed');
    await submitSearch('PLA');
    expect(await screen.findByRole('heading', { name: 'Search result' })).toBeVisible();

    const [clearInput] = screen.getAllByRole('button', { name: 'wikiPage.clearSearch' });
    fireEvent.click(clearInput);
    const restoredSection = screen.getByRole('region', { name: `wikiPage.${failedSort}Articles` });
    fireEvent.click(within(restoredSection).getByRole('button', { name: 'wikiPage.retry' }));

    expect(await within(restoredSection).findByText(failedSort)).toBeVisible();
    expect(within(restoredSection).queryByRole('alert')).not.toBeInTheDocument();
    expect(mocks.listArticles.mock.calls.filter(([params]) => params.sort === workingSort)).toHaveLength(1);
    expect(mocks.listArticles.mock.calls.filter(([params]) => params.sort === failedSort)).toHaveLength(2);
  });

  it('shows the server total, preserves loaded results on failure, and retries the failed next page', async () => {
    mocks.searchArticles
      .mockResolvedValueOnce(result(1, 21, Array.from({ length: 20 }, (_, index) => `PLA ${index + 1}`)))
      .mockRejectedValueOnce(new Error('Network request failed'))
      .mockResolvedValueOnce(result(2, 21, ['Last PLA result']));
    renderWiki();
    await submitSearch(' PLA ');

    expect(await screen.findByRole('heading', { name: 'Results (21)' })).toBeVisible();
    expect(screen.getByText('Shown 20 of 21')).toBeVisible();
    expect(mocks.searchArticles).toHaveBeenNthCalledWith(
      1, 'PLA', { page: 1, page_size: 20, language: 'ru' }, expect.any(AbortSignal),
    );
    fireEvent.click(screen.getByRole('button', { name: 'wikiPage.searchLoadMore' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('wikiPage.searchFailed');
    expect(screen.getByRole('heading', { name: 'PLA 1' })).toBeVisible();
    expect(screen.getByText('Shown 20 of 21')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'wikiPage.retry' }));

    expect(await screen.findByText('Shown 21 of 21')).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Last PLA result' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'wikiPage.searchLoadMore' })).not.toBeInTheDocument();
    expect(mocks.searchArticles.mock.calls.slice(1).map(([, params]) => params.page)).toEqual([2, 2]);
  });

  it('counts unique articles when a later page repeats an article after the result set changes', async () => {
    const firstPage = result(1, 21, Array.from({ length: 20 }, (_, index) => `PLA ${index + 1}`));
    const secondPage = result(2, 22, ['Repeated article', 'Last PLA result']);
    secondPage.items[0] = firstPage.items[19];
    mocks.searchArticles.mockResolvedValueOnce(firstPage).mockResolvedValueOnce(secondPage);
    renderWiki();
    await submitSearch('PLA');

    expect(await screen.findByText('Shown 20 of 21')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'wikiPage.searchLoadMore' }));

    expect(await screen.findByText('Shown 21 of 22')).toBeVisible();
    expect(screen.getAllByRole('heading', { name: 'PLA 20' })).toHaveLength(1);
    expect(screen.getByRole('heading', { name: 'Last PLA result' })).toBeVisible();
  });

  it('discards the previous result on invalid input and allows retrying a failed new search', async () => {
    mocks.searchArticles
      .mockResolvedValueOnce(result(1, 1, ['PLA result']))
      .mockRejectedValueOnce(new Error('Network request failed'))
      .mockResolvedValueOnce(result(1, 1, ['ABS result']));
    renderWiki();
    await submitSearch('PLA');
    expect(await screen.findByRole('heading', { name: 'PLA result' })).toBeVisible();

    await submitSearch('X');
    expect(screen.getByRole('alert')).toHaveTextContent('wikiPage.searchTooShort');
    expect(screen.queryByText('PLA result')).not.toBeInTheDocument();
    expect(mocks.searchArticles).toHaveBeenCalledTimes(1);

    await submitSearch('ABS');
    expect(await screen.findByRole('alert')).toHaveTextContent('wikiPage.searchFailed');
    expect(screen.queryByText('PLA result')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'wikiPage.retry' }));

    expect(await screen.findByRole('heading', { name: 'ABS result' })).toBeVisible();
    expect(mocks.searchArticles.mock.calls.slice(1).map(([query, params]) => [query, params.page])).toEqual([
      ['ABS', 1], ['ABS', 1],
    ]);
  });

  it('drops the old language and ignores late responses after clearing', async () => {
    let resolveRussian!: (value: WikiArticleListResponse) => void;
    let resolveEnglish!: (value: WikiArticleListResponse) => void;
    mocks.searchArticles
      .mockImplementationOnce(() => new Promise<WikiArticleListResponse>((resolve) => { resolveRussian = resolve; }))
      .mockImplementationOnce(() => new Promise<WikiArticleListResponse>((resolve) => { resolveEnglish = resolve; }));
    const rerenderWiki = renderWiki();
    await submitSearch('ABS');
    await waitFor(() => expect(mocks.searchArticles).toHaveBeenCalledTimes(1));
    const russianSignal = mocks.searchArticles.mock.calls[0][2];

    mocks.language = 'en';
    rerenderWiki();
    await waitFor(() => expect(mocks.searchArticles).toHaveBeenNthCalledWith(
      2, 'ABS', { page: 1, page_size: 20, language: 'en' }, expect.any(AbortSignal),
    ));
    expect(russianSignal.aborted).toBe(true);

    const [clearInput] = await screen.findAllByRole('button', { name: 'wikiPage.clearSearch' });
    fireEvent.click(clearInput);
    expect(screen.getByRole('textbox')).toHaveValue('');
    expect(mocks.searchArticles.mock.calls[1][2].aborted).toBe(true);
    await act(async () => {
      resolveEnglish(result(1, 1, ['English late result']));
      resolveRussian(result(1, 1, ['Russian late result']));
    });

    expect(screen.queryByRole('heading', { name: 'Results (1)' })).not.toBeInTheDocument();
    expect(screen.queryByText(/late result/)).not.toBeInTheDocument();
  });
});
