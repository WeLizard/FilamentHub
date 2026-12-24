import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiMocks = vi.hoisted(() => ({
  catalogOffers: vi.fn(), linkCatalogOffers: vi.fn(), answerCatalogQuestion: vi.fn(),
}));

vi.mock('../api/client', () => ({ spoolsAPI: apiMocks }));
vi.mock('./Toast', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, values?: { count?: number }) => (
      values?.count == null ? key : `${key}:${values.count}`
    ),
    i18n: { language: 'en' },
  }),
}));

const offer = (spoolIds: number[], filamentId: number, certain: boolean) => ({
  spool_ids: spoolIds,
  names: [`Spool ${spoolIds[0]}`],
  vendor: 'eSUN',
  material: 'PLA',
  color_name: 'Yellow',
  color_hex: null,
  filament: {
    id: filamentId, name: 'PLA+', brand_name: 'eSUN', material_type: 'PLA+', color_name: 'Yellow', color_hex: null,
  },
  certain,
});

const question = (spoolId: number, linkedId: number, betterId: number | null) => ({
  spool_ids: [spoolId],
  names: [`Spool ${spoolId}`],
  vendor: 'Creality',
  material: 'PLA',
  color_name: 'Brown',
  color_hex: null,
  filament: {
    id: linkedId, name: 'Hyper PLA', brand_name: 'Creality', material_type: 'PLA', color_name: 'White', color_hex: null,
  },
  better: betterId === null ? null : {
    id: betterId, name: 'Hyper PLA', brand_name: 'Creality', material_type: 'PLA', color_name: 'Brown', color_hex: null,
  },
});

async function renderOffers() {
  const { SpoolCatalogOffers } = await import('./SpoolCatalogOffers');
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SpoolCatalogOffers userId={7} />
    </QueryClientProvider>,
  );
}

describe('SpoolCatalogOffers', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    apiMocks.catalogOffers.mockResolvedValue({
      items: [offer([1, 2], 10, true), offer([3], 11, false)],
      spool_count: 3,
    });
    apiMocks.linkCatalogOffers.mockResolvedValue({ linked_spool_ids: [1, 2] });
  });

  it('links a doubtful match only when it is ticked, and does not ask about it again', async () => {
    const { unmount } = await renderOffers();
    expect(await screen.findByText('profilePage.spoolCatalogOffers.found:3')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'profilePage.spoolCatalogOffers.open' }));
    const submit = screen.getByRole('button', { name: 'profilePage.spoolCatalogOffers.submit:2' });
    fireEvent.click(submit);
    fireEvent.click(submit);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(apiMocks.linkCatalogOffers).toHaveBeenCalledTimes(1);
    expect(apiMocks.linkCatalogOffers).toHaveBeenCalledWith([{ filament_id: 10, spool_ids: [1, 2] }]);

    unmount();
    apiMocks.catalogOffers.mockResolvedValue({
      items: [offer([3], 11, false), offer([4], 12, true)],
      spool_count: 2,
    });
    await renderOffers();
    expect(await screen.findByText('profilePage.spoolCatalogOffers.found:1')).toBeInTheDocument();
  });

  it('sends each answer about a wrong link once and leaves when nothing is left to ask', async () => {
    apiMocks.catalogOffers.mockResolvedValue({
      items: [], spool_count: 0, questions: [question(5, 20, 21), question(6, 22, null)],
    });
    apiMocks.answerCatalogQuestion.mockImplementation(
      async ({ spool_ids }: { spool_ids: number[] }) => ({ spool_ids }),
    );
    await renderOffers();
    fireEvent.click(await screen.findByRole('button', { name: 'profilePage.spoolCatalogOffers.check' }));

    const better = screen.getByRole('button', { name: 'profilePage.spoolCatalogOffers.isBetter' });
    fireEvent.click(better);
    fireEvent.click(better);
    await waitFor(() => expect(better).not.toBeInTheDocument());
    expect(screen.getByRole('dialog')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'profilePage.spoolCatalogOffers.unlink' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(apiMocks.answerCatalogQuestion.mock.calls).toEqual([
      [{ spool_ids: [5], linked_filament_id: 20, filament_id: 21 }],
      [{ spool_ids: [6], linked_filament_id: 22, filament_id: null }],
    ]);
    expect(screen.queryByText(/wrong_/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'profilePage.spoolCatalogOffers.check' })).not.toBeInTheDocument();
  });
});
