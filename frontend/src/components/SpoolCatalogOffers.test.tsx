import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiMocks = vi.hoisted(() => ({ catalogOffers: vi.fn(), linkCatalogOffers: vi.fn() }));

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
});
