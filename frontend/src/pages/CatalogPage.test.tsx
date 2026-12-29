import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CatalogPage } from './CatalogPage';

const {
  listFilamentsMock,
  listBrandsMock,
  listPrintersMock,
  navigateMock,
  locationMock,
  locationVersion,
  locationListeners,
  navigationTypeMock,
  readerCountryMock,
} = vi.hoisted(() => ({
  listFilamentsMock: vi.fn(),
  listBrandsMock: vi.fn(),
  listPrintersMock: vi.fn(),
  navigateMock: vi.fn(),
  locationMock: { pathname: '/', search: '', hash: '', state: null as unknown, key: 'test' },
  locationVersion: { value: 0 },
  locationListeners: new Set<() => void>(),
  navigationTypeMock: { value: 'POP' as 'POP' | 'PUSH' | 'REPLACE' },
  readerCountryMock: { value: null as string | null },
}));

const { pluginMock } = vi.hoisted(() => ({
  pluginMock: {
    embed: false,
    signedOutImport: false,
    importPreset: vi.fn(),
  },
}));

vi.mock('../utils/pluginBridge', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../utils/pluginBridge')>()),
  isPluginEmbed: () => pluginMock.embed,
  pluginSupportsSignedOutImport: () => pluginMock.signedOutImport,
  importPresetIntoPlugin: (...args: unknown[]) => pluginMock.importPreset(...args),
  requestPluginCapabilities: () => {},
  subscribeToPluginCapabilities: () => () => {},
}));

vi.mock('react-router-dom', async () => {
  const { useSyncExternalStore } = await import('react');
  return {
    useNavigate: () => navigateMock,
    useNavigationType: () => navigationTypeMock.value,
    useLocation: () => {
      useSyncExternalStore(
        (listener) => {
          locationListeners.add(listener);
          return () => locationListeners.delete(listener);
        },
        () => locationVersion.value,
        () => locationVersion.value,
      );
      return { ...locationMock };
    },
    Link: ({ to, children, ...props }: { to: string; children: React.ReactNode }) => (
      <a href={to} {...props}>{children}</a>
    ),
  };
});

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { language: 'en' },
  }),
}));

vi.mock('../contexts/AuthContext', () => ({
  useAuth: () => ({ user: null }),
}));

vi.mock('../hooks/useConfiguredNozzleHrc', () => ({
  useConfiguredNozzleHrc: () => null,
}));

vi.mock('../hooks/useReaderCountry', () => ({
  useReaderCountry: () => readerCountryMock.value,
}));

vi.mock('../components/SEOHead', () => ({
  SEOHead: () => null,
}));

vi.mock('../api/client', () => ({
  filamentsAPI: {
    list: (...args: unknown[]) => listFilamentsMock(...args),
    getMaterialTypes: vi.fn().mockResolvedValue(['PLA', 'PETG']),
    getMaterialTypeGroups: vi.fn().mockResolvedValue([]),
  },
  brandsAPI: {
    list: (...args: unknown[]) => listBrandsMock(...args),
    get: vi.fn().mockResolvedValue({ id: 3, name: 'FiberLab' }),
  },
  printersAPI: {
    list: (...args: unknown[]) => listPrintersMock(...args),
  },
  physicalPrintersAPI: {
    list: vi.fn().mockResolvedValue([]),
  },
  savedPresetsAPI: {
    list: vi.fn().mockResolvedValue({ items: [] }),
    save: vi.fn(),
  },
  qrAPI: {
    generate: vi.fn(),
    getQRCodeURL: vi.fn((id: number) => `/api/v1/qr/filament/${id}`),
  },
}));

const catalogFilament = {
  id: 17,
  brand_id: 3,
  brand_name: 'FiberLab',
  brand_slug: 'fiberlab',
  brand_verified: true,
  name: 'PETG CF',
  material_type: 'PETG',
  color_name: 'Graphite',
  color_hex: '#303238',
  ral_code: null,
  visual_settings: { filler: 'carbon', effects: ['carbon'] },
  additives: [{ code: 'carbon_fiber', content_percent: 15, content_basis: 'weight' }],
  property_claims: [{ code: 'wear_resistant' }],
  diameter: 1.75,
  density: 1.24,
  price_per_kg: null,
  spool_weight: 750,
  empty_spool_weight_g: 210,
  recommended_nozzle_temp_min: 235,
  recommended_nozzle_temp_max: 255,
  recommended_bed_temp_min: 70,
  recommended_bed_temp_max: 85,
  required_nozzle_hrc: 50,
  description: null,
  views_count: 0,
  scans_count: 0,
  qr_code: null,
  active: true,
  availability: 'available',
  created_at: '2026-08-01T00:00:00Z',
  updated_at: '2026-08-01T00:00:00Z',
  preset_summaries: [],
} as const;

const catalogResponse = (items: unknown[]) => ({
  items,
  total: items.length,
  page: 1,
  size: 24,
  pages: 1,
  printer_matched_ids: [],
});

const interactiveTableFilament = {
  ...catalogFilament,
  slug: 'petg-cf',
  ral_code: '7024',
  qr_code: 'FHUB-17',
  preset_summaries: [{
    id: 101,
    name: 'Balanced PETG CF',
    is_official: true,
    is_weighted: false,
    extruder_temp: 245,
    bed_temp: 80,
    fan_speed: 40,
    flow_rate: 98,
    rating: 4.8,
    success_rate: 96,
    updated_at: '2026-08-01T00:00:00Z',
    preset_type: 'official',
  }],
} as const;

function stubDesktopLayout(matches: boolean) {
  vi.stubGlobal('matchMedia', vi.fn().mockImplementation((query: string) => ({
    matches,
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  })));
}

function navigateTestLocation(search: string, type: 'POP' | 'PUSH' | 'REPLACE' = 'POP') {
  act(() => {
    locationMock.search = search;
    navigationTypeMock.value = type;
    locationVersion.value += 1;
    locationListeners.forEach((listener) => listener());
  });
}

describe('CatalogPage', () => {
  let intersectionCallback: ((entries: Array<{ isIntersecting: boolean }>) => void) | null;

  beforeEach(() => {
    window.localStorage.clear();
    stubDesktopLayout(false);
    navigateMock.mockReset();
    navigateMock.mockImplementation((to: string | { pathname: string; search: string; hash: string }, options?: { replace?: boolean; state?: unknown }) => {
      if (typeof to === 'string') {
        const next = new URL(to, 'http://localhost');
        Object.assign(locationMock, { pathname: next.pathname, search: next.search, hash: next.hash });
      } else {
        Object.assign(locationMock, to);
      }
      navigationTypeMock.value = options?.replace ? 'REPLACE' : 'PUSH';
      if (options && 'state' in options) locationMock.state = options.state;
      locationVersion.value += 1;
      locationListeners.forEach((listener) => listener());
    });
    locationListeners.clear();
    locationVersion.value += 1;
    navigationTypeMock.value = 'POP';
    Object.assign(locationMock, { pathname: '/', search: '', hash: '', state: null, key: 'test' });
    readerCountryMock.value = null;
    window.history.replaceState({}, document.title);
    vi.stubGlobal('scrollTo', vi.fn());
    intersectionCallback = null;
    class FakeIntersectionObserver {
      observe = vi.fn();
      unobserve = vi.fn();
      disconnect = vi.fn();
      takeRecords = vi.fn(() => []);

      constructor(callback: (entries: Array<{ isIntersecting: boolean }>) => void) {
        intersectionCallback = callback;
      }
    }
    vi.stubGlobal('IntersectionObserver', FakeIntersectionObserver);
    listFilamentsMock.mockReset();
    listFilamentsMock.mockImplementation(async (params: { page?: number }) => ({
      items: [],
      total: 101,
      page: params.page ?? 1,
      size: 24,
      pages: 5,
      printer_matched_ids: [],
    }));
    listBrandsMock.mockReset();
    listBrandsMock.mockResolvedValue({ items: [], total: 0, page: 1, size: 50, pages: 0 });
    listPrintersMock.mockReset();
    listPrintersMock.mockResolvedValue({ items: [], total: 0, page: 1, size: 50, pages: 0 });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    pluginMock.embed = false;
    pluginMock.signedOutImport = false;
    pluginMock.importPreset.mockReset();
  });

  it('loads additional catalog batches and sends search terms to the server', async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <QueryClientProvider client={queryClient}>
        <CatalogPage />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(listFilamentsMock).toHaveBeenCalledWith(
        expect.objectContaining({ page: 1, size: 24, search: undefined }),
      );
    });

    fireEvent.click(await screen.findByRole('button', { name: 'catalogPage.loadMore' }));
    await waitFor(() => {
      expect(listFilamentsMock).toHaveBeenCalledWith(
        expect.objectContaining({ page: 2, size: 24 }),
      );
    });

    fireEvent.change(screen.getByPlaceholderText('catalogPage.searchPlaceholder'), {
      target: { value: 'Sakura' },
    });
    await waitFor(() => {
      expect(listFilamentsMock).toHaveBeenCalledWith(
        expect.objectContaining({ page: 1, search: 'Sakura' }),
      );
    });

    fireEvent.focus(screen.getByPlaceholderText('catalogPage.allColors'));
    fireEvent.click(await screen.findByRole('button', { name: 'colorGroups.red' }));
    await waitFor(() => {
      expect(listFilamentsMock).toHaveBeenCalledWith(
        expect.objectContaining({ page: 1, color_group: 'red' }),
      );
    });

    fireEvent.focus(screen.getByPlaceholderText('catalogPage.allColors'));
    fireEvent.click(await screen.findByRole('button', { name: 'catalogPage.multicolor' }));
    await waitFor(() => {
      expect(listFilamentsMock).toHaveBeenCalledWith(
        expect.objectContaining({ page: 1, color_group: undefined, multicolor: true }),
      );
    });
  });

  it('automatically loads the next batch when the catalog footer approaches the viewport', async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <QueryClientProvider client={queryClient}>
        <CatalogPage />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(intersectionCallback).not.toBeNull();
      expect(listFilamentsMock).toHaveBeenCalledWith(
        expect.objectContaining({ page: 1, size: 24 }),
      );
    });

    act(() => {
      intersectionCallback?.([{ isIntersecting: true }]);
    });

    await waitFor(() => {
      expect(listFilamentsMock).toHaveBeenCalledWith(
        expect.objectContaining({ page: 2, size: 24 }),
      );
    });
  });

  it('shows catalog-level buying facts without promoting standard diameter or density', async () => {
    listFilamentsMock.mockResolvedValue(catalogResponse([catalogFilament]));

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <QueryClientProvider client={queryClient}>
        <CatalogPage />
      </QueryClientProvider>,
    );

    expect(await screen.findByText('PETG CF')).toBeInTheDocument();
    expect(screen.getByText('235\u2013255°C')).toBeInTheDocument();
    expect(screen.getByText('70\u201385°C')).toBeInTheDocument();
    expect(screen.getByText('filamentFeatures.additives.carbon_fiber 15%')).toBeInTheDocument();
    expect(screen.getByText('filamentFeatures.claims.wear_resistant')).toBeInTheDocument();
    expect(screen.queryByText('1.75 catalogPage.units.mm')).not.toBeInTheDocument();
    expect(screen.queryByText('1.24 catalogPage.units.gcm3')).not.toBeInTheDocument();
  });

  it('shows brands instead of materials, keeps the filters in the brand link and remembers the choice', async () => {
    locationMock.search = '?material=PLA';
    listFilamentsMock.mockImplementation(async (params: { group_by?: string }) => (
      params.group_by === 'brand'
        ? {
          ...catalogResponse([]),
          total: 1,
          materials_total: 2,
          brand_groups: [{
            id: 3,
            name: 'FiberLab',
            slug: 'fiberlab',
            logo_url: null,
            logo_bg: null,
            verified: true,
            materials_count: 2,
            families: [{ base: 'PLA', count: 2 }],
          }],
        }
        : catalogResponse([catalogFilament])
    ));

    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <CatalogPage />
      </QueryClientProvider>,
    );
    expect(await screen.findByText('PETG CF')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'catalogPage.showBrands' }));
    const brandLink = await screen.findByRole('link', { name: /FiberLab/ });
    expect(listFilamentsMock).toHaveBeenLastCalledWith(
      expect.objectContaining({ group_by: 'brand', material_base: 'PLA', page: 1 }),
    );
    expect(brandLink).toHaveAttribute('href', '/brands/fiberlab?material=PLA');
    expect(screen.queryByText('PETG CF')).not.toBeInTheDocument();
    expect(JSON.parse(window.localStorage.getItem('filamenthub.ui-state') ?? '{}')).toMatchObject({
      anonymous: { 'catalog.subject': 'brands' },
    });
    locationMock.search = '';
  });

  it('signed out in the OrcaSlicer tab, imports the preset instead of asking to sign in', async () => {
    stubDesktopLayout(true);
    pluginMock.embed = true;
    pluginMock.signedOutImport = true;
    pluginMock.importPreset.mockResolvedValue({ ok: true, name: 'PETG CF @ Voron', restartRequired: false });
    listFilamentsMock.mockResolvedValue(catalogResponse([interactiveTableFilament]));
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <CatalogPage />
      </QueryClientProvider>,
    );
    expect(await screen.findByText('PETG CF')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'catalogPage.tableView' }));

    fireEvent.click(await screen.findByRole('button', { name: 'catalogPage.importToOrca' }));

    expect(await screen.findByRole('button', { name: 'presetImport.inOrca' })).toBeDisabled();
    expect(pluginMock.importPreset).toHaveBeenCalledTimes(1);
    expect(navigateMock).not.toHaveBeenCalled();
  });

  it('signed out with a plugin too old to import, still asks to sign in', async () => {
    stubDesktopLayout(true);
    pluginMock.embed = true;
    listFilamentsMock.mockResolvedValue(catalogResponse([interactiveTableFilament]));
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <CatalogPage />
      </QueryClientProvider>,
    );
    expect(await screen.findByText('PETG CF')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'catalogPage.tableView' }));

    fireEvent.click(await screen.findByRole('button', { name: 'catalogPage.importToOrca' }));

    expect(pluginMock.importPreset).not.toHaveBeenCalled();
    expect(navigateMock).toHaveBeenCalledWith({ search: 'auth=login' });
  });

  it('switches to the table without refetching and restores the remembered view', async () => {
    stubDesktopLayout(true);
    listFilamentsMock.mockResolvedValue(catalogResponse([interactiveTableFilament]));

    const renderCatalog = () => {
      const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false } },
      });
      return render(
        <QueryClientProvider client={queryClient}>
          <CatalogPage />
        </QueryClientProvider>,
      );
    };

    const firstRender = renderCatalog();
    expect(await screen.findByText('PETG CF')).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'catalogPage.tableCaption' })).not.toBeInTheDocument();
    const searchPanel = screen.getByPlaceholderText('catalogPage.searchPlaceholder').closest('.glass-panel');
    expect(searchPanel).toContainElement(screen.getByRole('group', { name: 'catalogPage.viewMode' }));
    expect(searchPanel).toHaveTextContent('catalogPage.resultsRange');
    const callsBeforeSwitch = listFilamentsMock.mock.calls.length;

    fireEvent.click(screen.getByRole('button', { name: 'catalogPage.tableView' }));

    const table = await screen.findByRole('table', { name: 'catalogPage.tableCaption' });
    expect(table).toBeInTheDocument();
    expect(table.parentElement).toHaveClass('overflow-hidden');
    expect(table.className).not.toContain('min-w-');
    expect(listFilamentsMock).toHaveBeenCalledTimes(callsBeforeSwitch);
    expect(JSON.parse(window.localStorage.getItem('filamenthub.ui-state') ?? '{}')).toMatchObject({
      anonymous: { 'catalog.resultsView': 'list' },
    });

    const row = screen.getByText('PETG CF').closest('tr');
    expect(row).not.toBeNull();
    expect(row?.children[0]).toHaveTextContent('Graphite');
    expect(row?.children[0]).toHaveTextContent('RAL 7024');
    expect(row?.children[2]).not.toHaveTextContent('Graphite');
    expect(screen.queryByRole('link', { name: 'catalogPage.openMaterial' })).not.toBeInTheDocument();

    const addButton = screen.getByRole('button', { name: 'catalogPage.addToProfile' });
    const qrButton = screen.getByRole('button', { name: 'catalogPage.qrCode' });
    for (const button of [addButton, qrButton]) {
      expect(button).toHaveClass('size-10', 'shrink-0');
      expect(button.querySelector('svg')).not.toBeNull();
    }

    fireEvent.click(qrButton);
    expect(navigateMock).not.toHaveBeenCalled();
    expect(await screen.findByRole('img', { name: 'QR PETG CF' })).toBeInTheDocument();

    fireEvent.click(row!);
    expect(navigateMock).toHaveBeenCalledWith('/brands/fiberlab/filaments/petg-cf', {
      state: { from: 'catalog', catalogEntryKey: 'test' },
    });
    navigateMock.mockClear();
    fireEvent.click(screen.getByRole('link', { name: 'PETG CF' }));
    expect(navigateMock).toHaveBeenCalledWith('/brands/fiberlab/filaments/petg-cf', {
      state: { from: 'catalog', catalogEntryKey: 'test' },
    });

    firstRender.unmount();
    renderCatalog();

    expect(await screen.findByRole('table', { name: 'catalogPage.tableCaption' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'catalogPage.tableView' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('keeps the saved table preference while rendering cards on a narrow screen', async () => {
    window.localStorage.setItem('filamenthub.ui-state', JSON.stringify({
      anonymous: { 'catalog.resultsView': 'list' },
    }));
    listFilamentsMock.mockResolvedValue(catalogResponse([catalogFilament]));

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={queryClient}>
        <CatalogPage />
      </QueryClientProvider>,
    );

    expect(await screen.findByText('PETG CF')).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'catalogPage.tableCaption' })).not.toBeInTheDocument();
    expect(JSON.parse(window.localStorage.getItem('filamenthub.ui-state') ?? '{}')).toMatchObject({
      anonymous: { 'catalog.resultsView': 'list' },
    });
  });

  it('hydrates canonical URL filters and replaces invalid values without losing auth or hash', async () => {
    Object.assign(locationMock, {
      search: '?auth=login&q=PETG&material=PETG&color=red&brand=3&printer=7&country=de&bad=kept',
      hash: '#results',
    });
    listFilamentsMock.mockResolvedValue(catalogResponse([]));
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(<QueryClientProvider client={queryClient}><CatalogPage /></QueryClientProvider>);

    expect(await screen.findByPlaceholderText('catalogPage.searchPlaceholder')).toHaveValue('PETG');
    await waitFor(() => expect(listFilamentsMock).toHaveBeenCalledWith(expect.objectContaining({
      search: 'PETG', material_base: 'PETG', color_group: 'red', brand_id: 3, printer_id: 7, country: 'DE',
    })));
    expect(navigateMock).toHaveBeenCalledWith({
      pathname: '/',
      search: '?auth=login&q=PETG&material=PETG&color=red&brand=3&printer=7&country=DE&bad=kept',
      hash: '#results',
    }, { replace: true, state: null });
  });

  it('uses replace for transient search changes and preserves unrelated URL state', async () => {
    Object.assign(locationMock, { search: '?auth=login&future=1', hash: '#results', state: { modal: true } });
    listFilamentsMock.mockResolvedValue(catalogResponse([]));
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={queryClient}><CatalogPage /></QueryClientProvider>);

    fireEvent.change(await screen.findByPlaceholderText('catalogPage.searchPlaceholder'), { target: { value: 'ABS' } });
    expect(navigateMock).toHaveBeenLastCalledWith({
      pathname: '/', search: '?auth=login&future=1&q=ABS', hash: '#results',
    }, { replace: true, state: { modal: true } });
  });

  it('keeps the newest local search when an older replace transition arrives late', async () => {
    listFilamentsMock.mockResolvedValue(catalogResponse([]));
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={queryClient}><CatalogPage /></QueryClientProvider>);
    const input = await screen.findByPlaceholderText('catalogPage.searchPlaceholder');

    // Keep this request in flight so the older replace arrives before the
    // newest local request has been committed by the router.
    navigateMock.mockImplementationOnce(() => {});
    fireEvent.change(input, { target: { value: 'newest' } });
    expect(input).toHaveValue('newest');

    navigateTestLocation('?q=older', 'REPLACE');
    await waitFor(() => expect(input).toHaveValue('newest'));
    expect(navigateMock).toHaveBeenLastCalledWith({ pathname: '/', search: '?q=newest', hash: '' }, { replace: true, state: null });
    await waitFor(() => expect(locationMock.search).toBe('?q=newest'));
  });

  it('follows an external replace after the local search settles', async () => {
    listFilamentsMock.mockResolvedValue(catalogResponse([]));
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={queryClient}><CatalogPage /></QueryClientProvider>);
    const input = await screen.findByPlaceholderText('catalogPage.searchPlaceholder');

    fireEvent.change(input, { target: { value: 'local' } });
    await waitFor(() => expect(locationMock.search).toBe('?q=local'));
    navigateTestLocation('?q=external', 'REPLACE');

    await waitFor(() => expect(input).toHaveValue('external'));
  });

  it('does not keep a whitespace search pending after URL canonicalization', async () => {
    listFilamentsMock.mockResolvedValue(catalogResponse([]));
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={queryClient}><CatalogPage /></QueryClientProvider>);
    const input = await screen.findByPlaceholderText('catalogPage.searchPlaceholder');

    fireEvent.change(input, { target: { value: '   ' } });
    await waitFor(() => expect(locationMock.search).toBe(''));
    navigateTestLocation('?q=external', 'REPLACE');

    await waitFor(() => expect(input).toHaveValue('external'));
  });

  it('follows search changes from browser back and forward navigation', async () => {
    listFilamentsMock.mockResolvedValue(catalogResponse([]));
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={queryClient}><CatalogPage /></QueryClientProvider>);
    const input = await screen.findByPlaceholderText('catalogPage.searchPlaceholder');

    navigateTestLocation('?q=restored', 'POP');
    await waitFor(() => expect(input).toHaveValue('restored'));
  });

  it('uses reader country only as a default when the URL has no country', async () => {
    readerCountryMock.value = 'DE';
    listFilamentsMock.mockResolvedValue(catalogResponse([]));
    const firstClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const first = render(<QueryClientProvider client={firstClient}><CatalogPage /></QueryClientProvider>);
    await waitFor(() => expect(listFilamentsMock).toHaveBeenCalledWith(expect.objectContaining({ country: 'DE' })));
    expect(navigateMock).toHaveBeenCalledWith(expect.objectContaining({ search: '?country=DE' }), expect.objectContaining({ replace: true }));
    first.unmount();

    navigateMock.mockReset();
    listFilamentsMock.mockClear();
    navigateTestLocation('?country=FR', 'POP');
    const secondClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={secondClient}><CatalogPage /></QueryClientProvider>);
    await waitFor(() => expect(listFilamentsMock).toHaveBeenCalledWith(expect.objectContaining({ country: 'FR' })));
    expect(navigateMock).not.toHaveBeenCalledWith(expect.objectContaining({ search: '?country=DE' }), expect.anything());
  });

  it('removes an unsupported country and then applies the valid reader default', async () => {
    readerCountryMock.value = 'DE';
    locationMock.search = '?country=ZZ&auth=login';
    listFilamentsMock.mockResolvedValue(catalogResponse([]));
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={queryClient}><CatalogPage /></QueryClientProvider>);

    await waitFor(() => expect(listFilamentsMock).toHaveBeenCalledWith(expect.objectContaining({ country: 'DE' })));
    const [navigationTarget, navigationOptions] = navigateMock.mock.lastCall ?? [];
    expect(navigationTarget).toMatchObject({ pathname: '/', hash: '' });
    expect(Object.fromEntries(new URLSearchParams(navigationTarget?.search ?? ''))).toEqual({ country: 'DE', auth: 'login' });
    expect(navigationOptions).toEqual({ replace: true, state: null });
  });

  it('routes both a mobile card background and its material title through the return-state callback', async () => {
    listFilamentsMock.mockResolvedValue(catalogResponse([interactiveTableFilament]));
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={queryClient}><CatalogPage /></QueryClientProvider>);

    const title = await screen.findByRole('link', { name: 'PETG CF' });
    const card = document.getElementById('catalog-filament-17');
    expect(card).not.toBeNull();
    fireEvent.click(card!);
    expect(navigateMock).toHaveBeenLastCalledWith('/brands/fiberlab/filaments/petg-cf', {
      state: { from: 'catalog', catalogEntryKey: 'test' },
    });
    navigateMock.mockClear();
    fireEvent.click(title);
    expect(navigateMock).toHaveBeenCalledWith('/brands/fiberlab/filaments/petg-cf', {
      state: { from: 'catalog', catalogEntryKey: 'test' },
    });
  });
});
