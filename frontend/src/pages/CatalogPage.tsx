/** Страница каталога материалов */

import { memo, useCallback, useState, useEffect, useMemo, useRef, useSyncExternalStore } from 'react';
import { useInfiniteQuery, useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate, useLocation, useNavigationType } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import {
  Search,
  Package,
  Thermometer,
  Ruler,
  QrCode,
  Shield,
  ChevronLeft,
  ChevronRight,
  Droplet,
  Palette,
  Fan,
  Layers,
  Factory,
  Building2,
} from 'lucide-react';
import { toast } from '../components/Toast';
import { useAuth } from '../contexts/AuthContext';
import { filamentsAPI, brandsAPI, savedPresetsAPI, qrAPI, printersAPI, physicalPrintersAPI } from '../api/client';
import { translateApiError } from '../utils/translateApiError';
import { currencySymbol } from '../utils/currency';
import { isPluginEmbed } from '../utils/pluginBridge';
import { useSignedOutPresetImport } from '../hooks/useSignedOutPresetImport';
import { presetActionLabel } from '../utils/presetActionLabel';
import { Dropdown } from '../components/Dropdown';
import { FilamentPreview } from '../components/FilamentPreview';
import { NozzleRequirementBadge } from '../components/NozzleRequirementBadge';
import { OffscreenSection } from '../components/OffscreenSection';
import { CatalogFilamentTable } from '../components/CatalogFilamentTable';
import { ViewModeToggle } from '../components/ViewModeToggle';
import { QueryErrorState } from '../components/QueryErrorState';
import { SegmentedToggle } from '../components/SegmentedToggle';
import { BrandLogoFrame } from '../components/BrandLogoFrame';
import { useConfiguredNozzleHrc } from '../hooks/useConfiguredNozzleHrc';
import { useDebounce } from '../hooks/useDebounce';
import { useStoredViewMode } from '../hooks/useStoredViewMode';
import { useStoredUiChoice } from '../hooks/useStoredUiChoice';
import { useLoadMoreOnScroll } from '../hooks/useLoadMoreOnScroll';
import { SEOHead } from '../components/SEOHead';
import {
  formatTemperatureRange,
  getFilamentCompositionFacts,
  hasNonStandardDiameter,
} from '../utils/filamentFacts';
import type { CatalogBrandGroup, Filament } from '../types/api';
import type { AxiosError } from 'axios';
import { formatDate } from '../utils/formatDate';
import { useReaderCountry } from '../hooks/useReaderCountry';
import { MarketNotice } from '../components/MarketNotice';
import { FilamentHandlingBadges } from '../components/FilamentHandlingBadges';
import { filamentPublicPath } from '../utils/catalogUrls';
import { sortedCountries } from '../utils/countries';
import { FILAMENT_COLOR_GROUPS } from '../utils/filamentColorGroups';
import { OTHER_MATERIAL_BASE, materialBaseLabel, unnamedMaterialFamily } from '../utils/materialTypeGroups';
import { ShownName } from '../components/ShownName';
import {
  catalogItemAnchorId,
  parseCatalogSearch,
  consumeCatalogReturn,
  recordCatalogReturn,
  readCatalogReturn,
  updateCatalogSearch,
  type CatalogFilterParam,
} from '../utils/catalogReturnState';

const CATALOG_PAGE_SIZE = 24;
const DESKTOP_TABLE_MEDIA_QUERY = '(min-width: 1280px)';
// The catalogue lists either materials or the brands that make them.
const CATALOG_SUBJECTS = ['materials', 'brands'] as const;

export const CatalogPage: React.FC = () => {
  const { t, i18n } = useTranslation();
  const readerCountry = useReaderCountry();
  const navigate = useNavigate();
  const location = useLocation();
  const navigationType = useNavigationType();
  const { user } = useAuth();
  const [viewMode, setViewMode] = useStoredViewMode('catalog.resultsView', user?.id);
  const canUseTableView = useDesktopCatalogTable();
  const effectiveViewMode = canUseTableView ? viewMode : 'grid';
  const [catalogSubject, setCatalogSubject] = useStoredUiChoice('catalog.subject', user?.id, CATALOG_SUBJECTS, 'materials');
  const showBrands = catalogSubject === 'brands';
  const queryClient = useQueryClient();
  const { filters: urlFilters, canonicalSearch } = useMemo(
    () => parseCatalogSearch(location.search),
    [location.search],
  );
  const [searchDraft, setSearchDraft] = useState(() => ({
    routeSearch: location.search,
    value: urlFilters.q,
    pending: null as string | null,
  }));
  if (searchDraft.routeSearch !== location.search) {
    const externalNavigation = navigationType === 'POP' || navigationType === 'PUSH';
    const pendingSearchMatchesRoute = searchDraft.pending === urlFilters.q;
    setSearchDraft(externalNavigation || (navigationType === 'REPLACE' && searchDraft.pending === null)
      ? { routeSearch: location.search, value: urlFilters.q, pending: null }
      : {
        ...searchDraft,
        routeSearch: location.search,
        pending: pendingSearchMatchesRoute ? null : searchDraft.pending,
      });
  }
  const searchQuery = searchDraft.value;
  const debouncedSearchQuery = useDebounce(searchQuery.trim(), 250);
  const [_printerModel, _setPrinterModel] = useState('Ender 3 Pro');
  const materialTypeFilter = urlFilters.material;
  const colorGroupFilter = urlFilters.color;
  const brandFilter = urlFilters.brand;
  const [brandSearch, setBrandSearch] = useState('');
  const debouncedBrandSearch = useDebounce(brandSearch.trim(), 250);
  const printerFilter = urlFilters.printer;
  const [printerSearch, setPrinterSearch] = useState('');
  const debouncedPrinterSearch = useDebounce(printerSearch.trim(), 250);
  const catalogCountry = urlFilters.country;
  const [countrySearch, setCountrySearch] = useState('');
  const configuredNozzleHrc = useConfiguredNozzleHrc();
  const [selectedFilament, _setSelectedFilament] = useState<number | null>(null);
  const [showQR, setShowQR] = useState<number | null>(null);

  const shouldApplyReaderCountry = useRef(urlFilters.country === null);
  const restoredEntryRef = useRef<string | null>(null);
  const restorationInFlightRef = useRef<symbol | null>(null);

  const replaceCatalogParam = useCallback((name: CatalogFilterParam, value: string | number | null) => {
    const search = updateCatalogSearch(location.search, name, value);
    navigate(
      { pathname: location.pathname, search: search ? `?${search}` : '', hash: location.hash },
      { replace: true, state: location.state },
    );
  }, [location.hash, location.pathname, location.search, location.state, navigate]);

  useEffect(() => {
    if (searchDraft.pending === null || urlFilters.q === searchDraft.pending) return;
    replaceCatalogParam('q', searchDraft.pending);
  }, [replaceCatalogParam, searchDraft.pending, urlFilters.q]);

  useEffect(() => {
    const currentSearch = location.search.startsWith('?') ? location.search.slice(1) : location.search;
    if (canonicalSearch !== currentSearch) {
      navigate(
        { pathname: location.pathname, search: canonicalSearch ? `?${canonicalSearch}` : '', hash: location.hash },
        { replace: true, state: location.state },
      );
    }
  }, [canonicalSearch, location.hash, location.pathname, location.search, location.state, navigate]);

  useEffect(() => {
    if (!readerCountry || !shouldApplyReaderCountry.current) return;
    const parsedCountry = parseCatalogSearch(`?country=${encodeURIComponent(readerCountry)}`).filters.country;
    if (!parsedCountry) return;
    shouldApplyReaderCountry.current = false;
    replaceCatalogParam('country', parsedCountry);
  }, [readerCountry, replaceCatalogParam]);
  
  // Загружаем список сохранённых пресетов
  const { data: savedPresets } = useQuery({
    queryKey: ['saved-presets', user?.id],
    queryFn: ({ signal }) => savedPresetsAPI.list(signal),
    enabled: !!user?.id,
  });

  const libraryPresetIds = useMemo(
    () => new Set(savedPresets?.items.map((savedPreset) => savedPreset.preset_id) ?? []),
    [savedPresets],
  );

  // The catalog holds hundreds of models, so the list stays short and typing
  // searches the rest on the server instead of scrolling.
  const { data: catalogPrinters } = useQuery({
    queryKey: ['printers', 'catalog-filter', debouncedPrinterSearch],
    queryFn: ({ signal }) =>
      printersAPI.list({ active_only: true, size: 50, search: debouncedPrinterSearch || undefined }, signal),
  });
  const { data: ownedPrinters } = useQuery({
    queryKey: ['physical-printers'],
    queryFn: ({ signal }) => physicalPrintersAPI.list(signal),
    enabled: !!user,
  });

  const ownedPrinterIds = useMemo(
    () =>
      Array.from(
        new Set(
          (ownedPrinters ?? [])
            .map((printer) => printer.printer_id)
            .filter((id): id is number => id != null),
        ),
      ),
    [ownedPrinters],
  );

  // A person's own model is rarely on the first page of an alphabetical list,
  // so those are asked for by id rather than hoped for.
  const { data: ownedModels } = useQuery({
    queryKey: ['printers', 'owned-models', ownedPrinterIds],
    queryFn: () => printersAPI.list({ active_only: true, ids: ownedPrinterIds }),
    enabled: ownedPrinterIds.length > 0,
  });

  // A person looks for their own machine first, so those lead under a heading.
  const printerOptions = useMemo(() => {
    const owned = new Set(ownedPrinterIds);
    const byId = new Map<number, { value: number; label: string; owned: boolean }>();
    for (const printer of [...(ownedModels?.items ?? []), ...(catalogPrinters?.items ?? [])]) {
      if (!byId.has(printer.id)) {
        byId.set(printer.id, {
          value: printer.id,
          label: printer.name,
          owned: owned.has(printer.id),
        });
      }
    }
    return Array.from(byId.values())
      .sort((a, b) => Number(b.owned) - Number(a.owned) || a.label.localeCompare(b.label))
      .map(({ value, label, owned: isOwned }) => ({
        value,
        label,
        group: isOwned
          ? t('catalogPage.myPrintersGroup')
          : t('catalogPage.allPrintersGroup'),
      }));
  }, [catalogPrinters, ownedModels, ownedPrinterIds, t]);


  // Мутация для сохранения пресета
  const savePresetMutation = useMutation({
    mutationFn: (presetId: number) => {
      if (!user) {
        throw new Error(t('catalogPage.errorLoginRequired'));
      }
      return savedPresetsAPI.save(presetId, false);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['saved-presets'] });
      queryClient.invalidateQueries({ queryKey: ['saved-presets-details'] });
      queryClient.invalidateQueries({ queryKey: ['user-presets'] });
      // Refresh the library count. Orca sync remains a separate explicit action.
      queryClient.invalidateQueries({ queryKey: ['presets-stats'] });
    },
    onError: (error: AxiosError<{ detail: unknown }>) => {
      console.error('Error saving preset:', error);
      toast.error(translateApiError(t, error, t('catalogPage.errorSavePreset')));
    },
  });

  const openSignIn = useCallback(() => {
    const params = new URLSearchParams(location.search);
    params.set('auth', 'login');
    navigate({ search: params.toString() });
  }, [location.search, navigate]);
  const signedOutImport = useSignedOutPresetImport(Boolean(user), openSignIn);
  const savedPresetIds = signedOutImport.enabled ? signedOutImport.importedIds : libraryPresetIds;
  const { enabled: signedOutImportEnabled, importPreset: importPresetSignedOut } = signedOutImport;
  const { mutate: savePreset } = savePresetMutation;

  const handleSavePreset = useCallback((presetId: number) => {
    // Signed out in the OrcaSlicer tab, the plugin imports the preset itself.
    if (signedOutImportEnabled) {
      void importPresetSignedOut(presetId);
      return;
    }
    // Signed-out: route into sign-in instead of firing the save (which 401s
    // and surfaces a misleading "failed to add preset" error). Layout opens
    // AuthModal on ?auth=login.
    if (!user) {
      openSignIn();
      return;
    }
    savePreset(presetId);
  }, [importPresetSignedOut, openSignIn, savePreset, signedOutImportEnabled, user]);

  const handleToggleQr = useCallback((filamentId: number) => {
    setShowQR((current) => current === filamentId ? null : filamentId);
  }, []);

  const handleOpenFilament = useCallback((filament: Filament) => {
    const anchorId = catalogItemAnchorId(filament.id);
    const anchor = document.getElementById(anchorId);
    const scrollY = window.scrollY;
    recordCatalogReturn({
      version: 1,
      entryKey: location.key,
      catalogUrl: `${location.pathname}${location.search}${location.hash}`,
      anchorId,
      scrollY,
      anchorOffset: anchor ? -anchor.getBoundingClientRect().top : 0,
    });
    navigate(filamentPublicPath(filament), { state: { from: 'catalog', catalogEntryKey: location.key } });
  }, [location.hash, location.key, location.pathname, location.search, navigate]);

  // Загружаем материалы
  const {
    data: filamentsData,
    isLoading: isLoadingFilaments,
    isFetching: isFetchingFilaments,
    isFetchingNextPage,
    isFetchNextPageError,
    fetchNextPage,
    hasNextPage,
    error: filamentsError,
    refetch: refetchFilaments,
  } = useInfiniteQuery({
    queryKey: [
      'filaments',
      {
        search: debouncedSearchQuery,
        material_base: materialTypeFilter,
        color_group: colorGroupFilter,
        brand_id: brandFilter,
        printer_id: printerFilter,
        // Страна — часть ключа: иначе москвич увидит немецкие цены из кеша.
        country: catalogCountry,
        subject: catalogSubject,
      },
    ],
    queryFn: ({ pageParam }) =>
      filamentsAPI.list({
        active_only: true,
        search: debouncedSearchQuery || undefined,
        material_base: materialTypeFilter || undefined,
        color_group: colorGroupFilter && colorGroupFilter !== 'multicolor'
          ? colorGroupFilter
          : undefined,
        multicolor: colorGroupFilter === 'multicolor' || undefined,
        brand_id: brandFilter || undefined,
        printer_id: printerFilter || undefined,
        country: catalogCountry || undefined,
        group_by: showBrands ? 'brand' : undefined,
        page: pageParam,
        size: CATALOG_PAGE_SIZE,
      }),
    initialPageParam: 1,
    getNextPageParam: (lastPage) =>
      lastPage.page < lastPage.pages ? lastPage.page + 1 : undefined,
    placeholderData: (previousData) => previousData,
  });

  const printerMatchedIds = useMemo(
    () =>
      new Set(
        filamentsData?.pages.flatMap((catalogPage) => catalogPage.printer_matched_ids ?? []) ?? [],
      ),
    [filamentsData],
  );

  // Загружаем бренды для фильтра.
  const { data: brandsData } = useQuery({
    queryKey: ['brands', 'catalog-filter', debouncedBrandSearch],
    queryFn: () => brandsAPI.list({
      active_only: true,
      page: 1,
      size: 50,
      search: debouncedBrandSearch || undefined,
    }),
  });
  const { data: selectedBrand } = useQuery({
    queryKey: ['brand', brandFilter, catalogCountry],
    queryFn: () => brandsAPI.get(brandFilter as number, undefined, catalogCountry || undefined),
    enabled: brandFilter !== null,
  });
  const brandOptions = useMemo(() => {
    const byId = new Map<number, string>();
    if (selectedBrand) {
      byId.set(selectedBrand.id, selectedBrand.name);
    }
    for (const brand of brandsData?.items ?? []) {
      byId.set(brand.id, brand.name);
    }
    return Array.from(byId, ([value, label]) => ({ value, label }));
  }, [brandsData, selectedBrand]);

  // Фильтр по семейству: PLA показывает и PLA+, и PLA HS.
  const { data: materialFamilies = [] } = useQuery({
    queryKey: ['filaments', 'material-types', 'families'],
    queryFn: () => filamentsAPI.getMaterialTypeGroups({ include_reference: false }),
  });

  const countryOptions = useMemo(
    () => sortedCountries(i18n.language).map(({ code, name }) => ({ value: code, label: name })),
    [i18n.language],
  );

  const filaments = useMemo(
    () => filamentsData?.pages.flatMap((catalogPage) => catalogPage.items) ?? [],
    [filamentsData],
  );
  const total = filamentsData?.pages[0]?.total ?? 0;
  const brandGroups = useMemo(
    () => filamentsData?.pages.flatMap((catalogPage) => catalogPage.brand_groups ?? []) ?? [],
    [filamentsData],
  );
  const shownCount = showBrands ? brandGroups.length : filaments.length;
  const materialsTotal = filamentsData?.pages[0]?.materials_total ?? 0;
  // Opening a brand keeps the reader's search and material family.
  const brandLinkSearch = useMemo(() => {
    const params = new URLSearchParams();
    if (debouncedSearchQuery) params.set('q', debouncedSearchQuery);
    if (materialTypeFilter) params.set('material', materialTypeFilter);
    const search = params.toString();
    return search ? `?${search}` : '';
  }, [debouncedSearchQuery, materialTypeFilter]);
  const loadMoreRef = useLoadMoreOnScroll<HTMLElement>({
    hasNextPage,
    isFetching: isFetchingFilaments,
    fetchNextPage,
  });

  useEffect(() => {
    if (!filamentsData || restoredEntryRef.current === location.key) return;
    const marker = readCatalogReturn(
      location.key,
      `${location.pathname}${location.search}${location.hash}`,
    );
    if (!marker || restorationInFlightRef.current) return;
    const attempt = Symbol('catalog-scroll-restoration');
    restorationInFlightRef.current = attempt;
    // Browser restoration runs around POP rendering. Temporarily take ownership
    // and wait through two frames so our item-relative position is the final one.
    const previousScrollRestoration = 'scrollRestoration' in window.history
      ? window.history.scrollRestoration
      : null;
    if (previousScrollRestoration !== null) window.history.scrollRestoration = 'manual';
    let secondFrame = 0;
    const firstFrame = window.requestAnimationFrame(() => {
      secondFrame = window.requestAnimationFrame(() => {
        const anchor = document.getElementById(marker.anchorId);
        if (!anchor) window.scrollTo({ top: 0, behavior: 'auto' });
        else {
          const anchorTop = window.scrollY + anchor.getBoundingClientRect().top;
          window.scrollTo({ top: Math.max(0, anchorTop + marker.anchorOffset), behavior: 'auto' });
        }
        consumeCatalogReturn(marker);
        restoredEntryRef.current = location.key;
        if (restorationInFlightRef.current === attempt) restorationInFlightRef.current = null;
        if (previousScrollRestoration !== null) window.history.scrollRestoration = previousScrollRestoration;
      });
    });
    return () => {
      window.cancelAnimationFrame(firstFrame);
      if (secondFrame) window.cancelAnimationFrame(secondFrame);
      if (restorationInFlightRef.current === attempt) restorationInFlightRef.current = null;
      if (previousScrollRestoration !== null) window.history.scrollRestoration = previousScrollRestoration;
    };
  }, [filamentsData, location.hash, location.key, location.pathname, location.search]);

  if (isLoadingFilaments) {
    return (
      <div className="flex items-center justify-center min-h-[400px]">
        <div className="text-white text-xl">{t('catalogPage.loading')}</div>
      </div>
    );
  }

  if (filamentsError && !filamentsData) {
    // В embed-режиме (WebView плагина, DevTools нет) показываем техдетали ошибки.
    const axiosError = filamentsError as AxiosError<{ detail?: unknown }>;
    let responseDetail: string;
    try {
      responseDetail = JSON.stringify(axiosError.response?.data ?? null);
    } catch {
      responseDetail = String(axiosError.response?.data);
    }
    return (
      <div className="flex flex-col items-center justify-center min-h-[400px] gap-4 px-4">
        <div className="w-full max-w-2xl">
          <QueryErrorState
            message={t('catalogPage.error')}
            error={filamentsError}
            onRetry={() => void refetchFilaments()}
            isRetrying={isFetchingFilaments}
          />
        </div>
        {isPluginEmbed() && (
          <pre className="max-w-full overflow-x-auto whitespace-pre-wrap break-all text-xs font-mono text-red-300 bg-black/40 border border-red-500/40 rounded-lg p-3">
            {[
              `message: ${axiosError.message}`,
              `code: ${axiosError.code ?? '-'}`,
              `status: ${axiosError.response?.status ?? '-'}`,
              `url: ${axiosError.config?.baseURL ?? ''}${axiosError.config?.url ?? '-'}`,
              `response: ${responseDetail}`,
            ].join('\n')}
          </pre>
        )}
      </div>
    );
  }

  return (
    <>
      <SEOHead
        title={t('catalogPage.seoTitle')}
        description={t('catalogPage.seoDescription')}
        keywords={t('catalogPage.seoKeywords')}
        url="/"
        type="website"
        allowAI={true}
      />
      <div className="space-y-6">
        {/* Hero Section — показываем только гостю; залогиненному сразу каталог.
            Подзаголовок скрыт на мобиле, отступы компактнее (не съедать экран). */}
        {user ? (
          <h1 className="sr-only">{t('catalogPage.heroTitle')}</h1>
        ) : (
          <div className="text-center mb-4 sm:mb-6">
            <h1 className="text-xl sm:text-3xl md:text-4xl font-bold text-white mb-2 sm:mb-3 px-2">
              {t('catalogPage.heroTitle')}
            </h1>
            <p className="hidden sm:block text-base sm:text-lg md:text-xl text-gray-300 max-w-3xl mx-auto px-2">
              {t('catalogPage.heroSubtitle')}
            </p>
          </div>
        )}

      {/* Search Bar */}
      <div className="glass-panel rounded-xl sm:rounded-2xl p-4 sm:p-6 border border-white/20 shadow-xl">
        <div className="flex flex-col gap-3 sm:gap-4">
          <div className="flex items-center gap-3">
            {/* Search Input */}
            <div className="relative min-w-0 flex-1">
              <Search className="absolute left-3 sm:left-4 top-1/2 transform -translate-y-1/2 text-gray-400 w-5 h-5" />
              <input
                type="text"
                maxLength={200}
                placeholder={t('catalogPage.searchPlaceholder')}
                value={searchQuery}
                onChange={(e) => {
                  const value = e.target.value;
                  const nextSearch = updateCatalogSearch(location.search, 'q', value);
                  const pending = parseCatalogSearch(nextSearch).filters.q;
                  setSearchDraft((current) => ({
                    ...current,
                    value,
                    pending: pending === urlFilters.q ? null : pending,
                  }));
                }}
                className="w-full rounded-xl border border-white/20 bg-white/10 py-3 pl-10 pr-4 text-sm text-white placeholder-gray-400 transition-all focus:border-transparent focus:outline-none focus:ring-2 focus:ring-purple-500 sm:pl-12 sm:text-base"
              />
            </div>
            <SegmentedToggle
              value={catalogSubject}
              onChange={setCatalogSubject}
              options={[
                { value: 'materials', label: t('catalogPage.showMaterials'), icon: Package },
                { value: 'brands', label: t('catalogPage.showBrands'), icon: Factory },
              ]}
              ariaLabel={t('catalogPage.subject')}
              showLabels
              labelClassName="hidden sm:inline"
              className="shrink-0"
            />
            <ViewModeToggle
              value={viewMode}
              onChange={setViewMode}
              gridLabel={t('catalogPage.cardsView')}
              listLabel={t('catalogPage.tableView')}
              ariaLabel={t('catalogPage.viewMode')}
              showLabels
              className="hidden shrink-0 xl:flex"
            />
          </div>

          {/* Filters - stack on mobile, row on desktop. */}
          <div className="grid grid-cols-2 gap-2 sm:gap-4 lg:grid-cols-5">
            <Dropdown
              value={materialTypeFilter || ''}
              onChange={(val) => {
                replaceCatalogParam('material', val === '' ? null : String(val));
              }}
              options={[
                { value: '', label: t('catalogPage.allTypes') },
                ...materialFamilies.map((family) => ({
                  value: family.base ?? OTHER_MATERIAL_BASE,
                  label: materialBaseLabel(t, family.base),
                })),
                // Старая ссылка с подтипом (?material=PLA+): сервер покажет семейство.
                ...(materialTypeFilter
                  && materialFamilies.length > 0
                  && !materialFamilies.some((family) => (family.base ?? OTHER_MATERIAL_BASE) === materialTypeFilter)
                  ? [{ value: materialTypeFilter, label: materialTypeFilter }]
                  : []),
              ]}
              placeholder={t('catalogPage.allTypes')}
            />
            <Dropdown
              value={colorGroupFilter ?? ''}
              onChange={(value) => {
                const next = String(value);
                replaceCatalogParam('color', next === '' ? null : next);
              }}
              options={[
                { value: '', label: t('catalogPage.allColors') },
                { value: 'multicolor', label: t('catalogPage.multicolor') },
                ...FILAMENT_COLOR_GROUPS.map((group) => ({
                  value: group,
                  label: t(`colorGroups.${group}`),
                })),
              ]}
              placeholder={t('catalogPage.allColors')}
            />
            <Dropdown
              value={brandFilter || ''}
              onChange={(val) => {
                const next = val === '' ? null : Number(val);
                replaceCatalogParam('brand', next);
              }}
              options={[
                { value: '', label: t('catalogPage.allBrands') },
                ...brandOptions,
              ]}
              placeholder={t('catalogPage.allBrands')}
              filterable
              filterValue={brandSearch}
              onFilterChange={setBrandSearch}
            />
            <Dropdown
              value={printerFilter ?? ''}
              onChange={(value) => {
                const next = value === '' ? null : Number(value);
                replaceCatalogParam('printer', next);
              }}
              options={printerOptions}
              placeholder={t('catalogPage.allPrinters')}
              filterable
              filterValue={printerSearch}
              onFilterChange={setPrinterSearch}
            />
            <Dropdown
              value={catalogCountry ?? ''}
              onChange={(value) => {
                shouldApplyReaderCountry.current = false;
                const next = value === '' ? null : String(value);
                replaceCatalogParam('country', next);
              }}
              options={[
                { value: '', label: t('catalogPage.generalMarket') },
                ...countryOptions,
              ]}
              placeholder={t('catalogPage.market')}
              filterable
              filterValue={countrySearch}
              onFilterChange={setCountrySearch}
              className="col-span-2 lg:col-span-1"
            />
          </div>

          <div className="pt-1">
            <p className="text-xs text-gray-400 sm:text-sm" aria-live="polite">
              <ResultsLine
                showBrands={showBrands}
                shown={shownCount}
                total={total}
                materialsTotal={materialsTotal}
              />
            </p>
          </div>
        </div>
      </div>

      {/* One section per loaded page: a section far off screen drops its rows
          or cards and holds its measured height instead. */}
      <div
        className={`space-y-6 transition-opacity ${
          isFetchingFilaments ? 'opacity-60' : 'opacity-100'
        }`}
        aria-busy={isFetchingFilaments}
      >
        {showBrands && (filamentsData?.pages ?? []).map((catalogPage, pageIndex) => (
          <OffscreenSection
            key={`brands:${effectiveViewMode}:${catalogPage.brand_groups?.[0]?.id ?? pageIndex}`}
            className={effectiveViewMode === 'grid' ? 'grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3' : undefined}
          >
            {effectiveViewMode === 'grid' ? (
              (catalogPage.brand_groups ?? []).map((group) => (
                <CatalogBrandCard key={group.id} group={group} linkSearch={brandLinkSearch} />
              ))
            ) : (
              <CatalogBrandTable groups={catalogPage.brand_groups ?? []} linkSearch={brandLinkSearch} />
            )}
          </OffscreenSection>
        ))}
        {!showBrands && (filamentsData?.pages ?? []).map((catalogPage, pageIndex) => (
          <OffscreenSection
            key={`${effectiveViewMode}:${catalogPage.items[0]?.id ?? pageIndex}`}
            className={effectiveViewMode === 'grid' ? 'grid grid-cols-1 lg:grid-cols-2 gap-6' : undefined}
          >
            {effectiveViewMode === 'grid' ? (
              catalogPage.items.map((filament) => (
                <CatalogFilamentCard
                  key={filament.id}
                  filament={filament}
                  isSelected={selectedFilament === filament.id}
                  onSelect={handleSavePreset}
                  onShowQR={handleToggleQr}
                  showQR={showQR === filament.id}
                  onClick={handleOpenFilament}
                  savedPresetIds={savedPresetIds}
                  importedToOrca={signedOutImport.enabled}
                  busyPresetId={signedOutImport.busyPresetId}
                  configuredNozzleHrc={configuredNozzleHrc}
                  fitsPrinter={printerMatchedIds.has(filament.id)}
                />
              ))
            ) : (
              <CatalogFilamentTable
                filaments={catalogPage.items}
                onSelect={handleSavePreset}
                onShowQR={handleToggleQr}
                showQR={showQR}
                savedPresetIds={savedPresetIds}
                importedToOrca={signedOutImport.enabled}
                busyPresetId={signedOutImport.busyPresetId}
                configuredNozzleHrc={configuredNozzleHrc}
                printerMatchedIds={printerMatchedIds}
                onOpenFilament={handleOpenFilament}
              />
            )}
          </OffscreenSection>
        ))}
      </div>

      {shownCount === 0 && (
        <div className="text-center py-12">
          <Package className="w-16 h-16 text-gray-400 mx-auto mb-4" />
          <p className="text-gray-400 text-xl">{t('catalogPage.noResults')}</p>
        </div>
      )}

      {total > 0 && (
        <footer
          ref={loadMoreRef}
          className="flex flex-col items-center gap-3 rounded-xl border border-white/10 bg-white/[0.04] px-4 py-4"
        >
          <p className="text-sm text-gray-400">
            <ResultsLine
              showBrands={showBrands}
              shown={shownCount}
              total={total}
              materialsTotal={materialsTotal}
            />
          </p>
          {hasNextPage && (
            <button
              type="button"
              onClick={() => void fetchNextPage()}
              disabled={isFetchingNextPage}
              className="inline-flex min-h-10 items-center justify-center rounded-xl border border-purple-400/25 bg-purple-500/10 px-5 py-2 text-sm font-medium text-purple-100 transition hover:border-purple-300/40 hover:bg-purple-500/20 disabled:cursor-wait disabled:opacity-60"
            >
              {isFetchingNextPage
                ? t('catalogPage.loadingMore')
                : t('catalogPage.loadMore')}
            </button>
          )}
          {isFetchNextPageError && (
            <p className="text-sm text-rose-300" role="alert">
              {t('catalogPage.loadMoreError')}
            </p>
          )}
          {!hasNextPage && shownCount > CATALOG_PAGE_SIZE && (
            <p className="text-xs text-gray-500">{t('catalogPage.endOfCatalog')}</p>
          )}
        </footer>
      )}
      </div>
    </>
  );
};

function ResultsLine({
  showBrands,
  shown,
  total,
  materialsTotal,
}: {
  showBrands: boolean;
  shown: number;
  total: number;
  materialsTotal: number;
}) {
  const { t } = useTranslation();
  if (total === 0) return <>{t('catalogPage.resultsCount', { count: 0 })}</>;
  if (!showBrands) return <>{t('catalogPage.resultsRange', { start: 1, end: shown, total })}</>;
  return <>{t('catalogPage.brandsRange', { start: 1, end: shown, total, materials: materialsTotal })}</>;
}

// A card names the brand's main families; the brand page lists them all.
const CARD_FAMILIES_SHOWN = 4;

function BrandFamilies({ group }: { group: CatalogBrandGroup }) {
  const { t } = useTranslation();
  if (group.families.length === 0) return null;
  return (
    <ul className="flex flex-wrap gap-1.5" aria-label={t('catalogPage.brandFamilies')}>
      {group.families.slice(0, CARD_FAMILIES_SHOWN).map((family) => (
        <li
          key={family.base ?? OTHER_MATERIAL_BASE}
          className="rounded-md border border-purple-400/25 bg-purple-500/15 px-2 py-0.5 text-xs text-purple-100"
        >
          {materialBaseLabel(t, family.base)} <span className="text-purple-300/80">{family.count}</span>
        </li>
      ))}
    </ul>
  );
}

function BrandName({ group }: { group: CatalogBrandGroup }) {
  return (
    <span className="flex min-w-0 items-center gap-1.5">
      <span className={`truncate font-semibold ${group.verified ? 'text-green-400' : 'text-white'}`}>
        {group.name}
      </span>
      {group.verified && <Shield className="h-4 w-4 shrink-0 text-green-400" aria-hidden />}
    </span>
  );
}

function CatalogBrandLogo({ group }: { group: CatalogBrandGroup }) {
  return (
    <BrandLogoFrame
      src={group.logo_url}
      preparedSrc={group.logo_display_url}
      preparedBackgroundColor={group.logo_display_bg}
      alt=""
      backgroundColor={group.logo_bg}
      size="thumbnail"
      fallback={<Building2 className="h-5 w-5 text-purple-400" aria-hidden />}
      fallbackBackgroundClassName="bg-purple-500/20"
    />
  );
}

function CatalogBrandCard({ group, linkSearch }: { group: CatalogBrandGroup; linkSearch: string }) {
  const { t } = useTranslation();
  return (
    <Link
      to={`/brands/${group.slug}${linkSearch}`}
      className="glass-panel flex flex-col gap-3 rounded-2xl border border-white/15 p-4 transition hover:border-purple-400/50 hover:bg-white/[0.08]"
    >
      <div className="flex items-center gap-3">
        <CatalogBrandLogo group={group} />
        <div className="min-w-0">
          <BrandName group={group} />
          <p className="text-sm text-gray-400">
            {t('catalogPage.brandMaterials', { count: group.materials_count })}
          </p>
        </div>
      </div>
      <BrandFamilies group={group} />
    </Link>
  );
}

function CatalogBrandTable({ groups, linkSearch }: { groups: CatalogBrandGroup[]; linkSearch: string }) {
  const { t } = useTranslation();
  return (
    <div className="overflow-hidden rounded-2xl border border-white/15 bg-white/[0.06] shadow-xl">
      <table className="w-full border-collapse text-left">
        <caption className="sr-only">{t('catalogPage.brandsTableCaption')}</caption>
        <thead className="bg-black/20 text-[11px] uppercase tracking-[0.12em] text-gray-400">
          <tr>
            <th scope="col" className="px-4 py-3">{t('catalogPage.tableBrand')}</th>
            <th scope="col" className="px-4 py-3 text-right">{t('catalogPage.tableMaterialsCount')}</th>
            <th scope="col" className="px-4 py-3">{t('catalogPage.brandFamilies')}</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-white/10">
          {groups.map((group) => (
            <tr key={group.id} className="transition hover:bg-white/[0.06]">
              <td className="px-4 py-2.5">
                <Link to={`/brands/${group.slug}${linkSearch}`} className="flex items-center gap-3 hover:underline">
                  <CatalogBrandLogo group={group} />
                  <BrandName group={group} />
                </Link>
              </td>
              <td className="px-4 py-2.5 text-right tabular-nums text-white">{group.materials_count}</td>
              <td className="px-4 py-2.5">
                <BrandFamilies group={group} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

interface MaterialCardProps {
  filament: Filament;
  isSelected?: boolean;
  onSelect?: (presetId: number) => void;
  onShowQR?: (filamentId: number) => void;
  showQR?: boolean;
  onClick: (filament: Filament) => void;
  savedPresetIds?: ReadonlySet<number>;
  /** Signed out in the OrcaSlicer tab: "saved" means already put into OrcaSlicer. */
  importedToOrca?: boolean;
  busyPresetId?: number | null;
  configuredNozzleHrc?: number | null;
  fitsPrinter?: boolean;
}

const EMPTY_SAVED_PRESET_IDS: ReadonlySet<number> = new Set<number>();

export const CatalogFilamentCard = memo(function CatalogFilamentCard({
  filament,
  isSelected: _isSelected = false,
  onSelect,
  onShowQR,
  showQR = false,
  onClick,
  savedPresetIds = EMPTY_SAVED_PRESET_IDS,
  importedToOrca = false,
  busyPresetId = null,
  configuredNozzleHrc = null,
  fitsPrinter = false,
}: MaterialCardProps) {
  const { t } = useTranslation();
  const [currentPresetIndex, setCurrentPresetIndex] = useState(0);
  const presetSummaries = filament.preset_summaries && filament.preset_summaries.length > 0
    ? filament.preset_summaries
    : filament.official_preset
      ? [{ ...filament.official_preset }]
      : [];
  const hasCarousel = presetSummaries.length > 1;
  const currentPreset = presetSummaries[currentPresetIndex] ?? null;
  const isPresetSaved = currentPreset ? savedPresetIds.has(currentPreset.id) : false;
  const isPresetBusy = currentPreset !== null && busyPresetId === currentPreset.id;
  const brand = filament.brand_name && filament.brand_slug
    ? {
        name: filament.brand_name,
        slug: filament.brand_slug,
        verified: filament.brand_verified,
      }
    : null;
  const manufacturerNozzleRange = formatTemperatureRange(
    filament.recommended_nozzle_temp_min,
    filament.recommended_nozzle_temp_max,
  );
  const manufacturerBedRange = formatTemperatureRange(
    filament.recommended_bed_temp_min,
    filament.recommended_bed_temp_max,
  );
  const compositionLabels = getFilamentCompositionFacts(filament).map((fact) => {
    const label = t(`filamentFeatures.${fact.kind === 'additive' ? 'additives' : 'effects'}.${fact.code}`, {
      defaultValue: fact.code.replaceAll('_', ' '),
    });
    return fact.kind === 'additive' && fact.contentPercent != null
      ? `${label} ${fact.contentPercent}%`
      : label;
  });
  const propertyLabels = (filament.property_claims ?? []).map((claim) =>
    t(`filamentFeatures.claims.${claim.code}`, { defaultValue: claim.code.replaceAll('_', ' ') }),
  );

  // УБРАЛИ загрузку пресетов и статистики в каталоге для оптимизации
  // Детальная информация загружается только на странице материала
  // Это решает проблему с сотнями запросов при загрузке каталога

  const handleCardClick = (e: React.MouseEvent) => {
    // Не открываем детальную страницу, если кликнули на отдельное действие или ссылку.
    const target = e.target as HTMLElement;
    if (target.closest('button, a')) {
      return;
    }
    onClick(filament);
  };

  const canShowQR = Boolean(onShowQR && filament.qr_code && brand?.verified);

  const formatPresetValue = (value: number | null | undefined, suffix: string) => {
    if (value === null || value === undefined) return '—';
    return `${Math.round(value)}${suffix}`;
  };

  const formatFanSpeed = (value: number | null | undefined) => {
    if (value === null || value === undefined) return t('catalogPage.fanNo');
    const rounded = Math.round(value);
    return rounded > 0 ? `${rounded}%` : t('catalogPage.fanNo');
  };

  const formatFlowRate = (value: number | null | undefined) => {
    if (value === null || value === undefined) return '—';
    return `${Math.round(value)}%`;
  };

  const formatUpdatedAt = (value: string | null | undefined) => {
    if (!value) return '—';
    try {
      return formatDate(value);
    } catch {
      return '—';
    }
  };

  const getPresetTypeBadge = (presetType: string | undefined, isOfficial: boolean, isWeighted: boolean) => {
    if (presetType === 'official' || isOfficial) {
      return { label: t('catalogPage.badgeOfficial'), className: 'bg-green-500/20 text-green-200 border-green-500/30' };
    }
    if (presetType === 'weighted' || isWeighted) {
      return { label: t('catalogPage.badgeWeighted'), className: 'bg-yellow-500/20 text-yellow-200 border-yellow-500/30' };
    }
    return { label: t('catalogPage.badgeCommunity'), className: 'bg-blue-500/20 text-blue-200 border-blue-500/30' };
  };

  const actionLabel = presetActionLabel(t, { saved: isPresetSaved, busy: isPresetBusy, importedToOrca });

  const handleSavePreset = (e: React.MouseEvent) => {
    e.stopPropagation();
    if (currentPreset && onSelect) {
      onSelect(currentPreset.id);
    }
  };

  const handleCyclePreset = (direction: 'prev' | 'next') => {
    if (!hasCarousel) return;
    const total = presetSummaries.length;
    setCurrentPresetIndex((prev) => {
      if (direction === 'prev') {
        return (prev - 1 + total) % total;
      }
      return (prev + 1) % total;
    });
  };

  const presetBadge = currentPreset ? getPresetTypeBadge(currentPreset.preset_type, currentPreset.is_official, currentPreset.is_weighted) : null;

  return (
    <div 
      id={catalogItemAnchorId(filament.id)}
      onClick={handleCardClick}
      style={{ contentVisibility: 'auto', containIntrinsicSize: '620px' }}
      className="bg-white/10 rounded-xl sm:rounded-2xl p-4 sm:p-6 border border-white/20 hover:bg-white/15 transition-all duration-300 group shadow-xl cursor-pointer"
    >
      {/* Header с названием, ценой и рейтингом */}
      <div className="flex items-start justify-between mb-3 sm:mb-4">
        <div className="flex-1 min-w-0">
          {/* Mobile: Stack brand/name vertically, Desktop: inline */}
          <div className="flex flex-col sm:flex-row sm:items-center gap-1 sm:gap-3 mb-2">
            <div className="flex items-center gap-2 flex-wrap">
            {brand && (
              <>
                <Link
                  to={`/brands/${brand.slug}`}
                  className={`${brand.verified ? "text-green-400" : "text-purple-300"} font-semibold hover:underline transition-colors text-sm sm:text-base`}
                >
                  {brand.name}
                </Link>
                {brand.verified && (
                    <Shield className="w-3.5 h-3.5 sm:w-4 sm:h-4 text-green-400"/>
                )}
              </>
            )}
            </div>
            <h3 className="min-w-0 truncate text-lg font-bold sm:text-xl">
              <Link
                to={filamentPublicPath(filament)}
                onClick={(event) => {
                  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
                  event.preventDefault();
                  event.stopPropagation();
                  onClick(filament);
                }}
                className="text-white transition-colors group-hover:text-purple-300 hover:underline"
              >
                <ShownName text={filament.name} />
              </Link>
            </h3>
          </div>
          <div className="flex items-center gap-2 flex-wrap">
            <span className="px-2 py-0.5 sm:py-1 bg-purple-500/20 text-purple-300 text-xs rounded-full border border-purple-500/30">
              {filament.material_type}
              {unnamedMaterialFamily(filament.material_type, filament.base_material_type) && (
                <span className="text-purple-300/60"> · {filament.base_material_type}</span>
              )}
            </span>
            {fitsPrinter && (
              <span className="px-2 py-0.5 sm:py-1 bg-emerald-500/15 text-emerald-300 text-xs rounded-full border border-emerald-500/30">
                {t('catalogPage.fitsPrinter')}
              </span>
            )}
            {filament.availability && filament.availability !== 'available' && (
              <span className="px-2 py-0.5 sm:py-1 bg-amber-500/20 text-amber-300 text-xs rounded-full border border-amber-500/30">
                {t(`createFilament.availability.${filament.availability}`)}
              </span>
            )}
            <NozzleRequirementBadge
              requiredHrc={filament.required_nozzle_hrc}
              configuredHrc={configuredNozzleHrc}
              compact
            />

            {(filament.color_hex || filament.visual_settings) && (
              <span className="inline-flex items-center justify-center w-16 sm:w-24">
                <div style={{ transform: 'scale(0.35)', transformOrigin: 'center center' }} className="sm:hidden">
                  <FilamentPreview
                    colorHex={filament.color_hex || '#FFFFFF'}
                    visualSettings={filament.visual_settings}
                    additives={filament.additives}
                    size="medium"
                  />
                </div>
                <div style={{ transform: 'scale(0.45)', transformOrigin: 'center center' }} className="hidden sm:block">
                    <FilamentPreview
                      colorHex={filament.color_hex || '#FFFFFF'}
                      visualSettings={filament.visual_settings}
                      additives={filament.additives}
                      size="medium"
                    />
                  </div>
                </span>
              )}
              {canShowQR && (
                <button
                  type="button"
                  onClick={() => onShowQR?.(filament.id)}
                  className="flex-shrink-0 rounded-lg border border-white/20 bg-white/10 p-2 text-white transition-all hover:bg-white/20"
                  aria-label={t('catalogPage.qrCode')}
                  aria-expanded={showQR}
                  aria-controls={`catalog-card-qr-${filament.id}`}
                  title={t('catalogPage.qrCode')}
                >
                  <QrCode className="h-4 w-4" />
                </button>
              )}
          </div>
        </div>
        <div className="ml-2 flex flex-shrink-0 flex-col items-end gap-0.5 text-right sm:ml-4">
          <MarketNotice filament={filament} compact />
          {filament.price_hidden ? null : (filament.price_per_kg || filament.spool_weight) ? (
            <>
            {filament.price_display_unit === 'per_spool' && filament.price_per_kg ? (
              <>
                <p className="text-xs sm:text-sm font-medium text-gray-300">
                  {filament.price_per_kg} {currencySymbol(filament.currency)}
                  <span className="text-gray-400">/{t('catalogPage.units.spool')}</span>
                </p>
                {filament.spool_weight && (
                  <p className="text-[10px] text-gray-500 sm:text-xs">
                    {Math.round(filament.spool_weight)} {t('catalogPage.units.g')}
                  </p>
                )}
              </>
            ) : filament.price_per_kg && filament.spool_weight && filament.spool_weight !== 1000 ? (
              <>
                <p className="text-xs sm:text-sm font-medium text-gray-300">
                  {Math.round((filament.price_per_kg * filament.spool_weight) / 1000)} {currencySymbol(filament.currency)}<span className="text-gray-400">/{Math.round(filament.spool_weight)} {t('catalogPage.units.g')}</span>
                </p>
                <p className="text-[10px] sm:text-xs text-gray-500">
                  ≈ {Math.round(filament.price_per_kg)} {currencySymbol(filament.currency)}/{t('catalogPage.units.kg')}
                </p>
              </>
            ) : filament.price_per_kg ? (
              <p className="text-xs sm:text-sm font-medium text-gray-300">
                {Math.round(filament.price_per_kg)} {currencySymbol(filament.currency)}<span className="text-gray-400">/{t('catalogPage.units.kg')}</span>
              </p>
            ) : (
              <p className="text-xs sm:text-sm text-gray-400">{Math.round(filament.spool_weight!)} {t('catalogPage.units.g')}</p>
            )}
            </>
          ) : null}
        </div>
      </div>

      {/* Детали материала в компактном виде */}
      <div className="mb-3 sm:mb-4 flex flex-wrap items-center gap-2 sm:gap-4 text-xs text-gray-300">
        {hasNonStandardDiameter(filament.diameter) && (
          <div className="flex items-center gap-1 bg-white/5 border border-white/10 rounded-full px-2 sm:px-3 py-0.5 sm:py-1">
            <Ruler className="w-3 h-3 sm:w-3.5 sm:h-3.5 text-purple-300" />
            <span className="hidden sm:inline uppercase tracking-wide text-[11px]">{t('catalogPage.diameter')}</span>
            <span className="text-white font-semibold text-[10px] sm:text-xs">{filament.diameter} {t('catalogPage.units.mm')}</span>
          </div>
        )}
        {(manufacturerNozzleRange || manufacturerBedRange) && (
          <div className="flex items-center gap-1.5 bg-white/5 border border-white/10 rounded-full px-2 sm:px-3 py-0.5 sm:py-1">
            <Thermometer className="w-3 h-3 sm:w-3.5 sm:h-3.5 text-orange-300" />
            {manufacturerNozzleRange && (
              <span className="text-[10px] sm:text-xs text-gray-300">
                {t('catalogPage.nozzle')} <strong className="font-semibold text-white">{manufacturerNozzleRange}°C</strong>
              </span>
            )}
            {manufacturerNozzleRange && manufacturerBedRange && <span className="text-white/25">·</span>}
            {manufacturerBedRange && (
              <span className="text-[10px] sm:text-xs text-gray-300">
                {t('catalogPage.bed')} <strong className="font-semibold text-white">{manufacturerBedRange}°C</strong>
              </span>
            )}
          </div>
        )}
        {filament.color_name && (
          <div className="flex items-center gap-1 sm:gap-2 bg-white/5 border border-white/10 rounded-full px-2 sm:px-3 py-0.5 sm:py-1">
            <Palette className="w-3 h-3 sm:w-3.5 sm:h-3.5 text-amber-300" />
            <span className="text-white font-semibold text-[10px] sm:text-xs truncate max-w-[80px] sm:max-w-[220px]"><ShownName text={filament.color_name} compact /></span>
          </div>
        )}
        {filament.ral_code && (
          <div className="rounded-full border border-white/10 bg-white/5 px-2 py-0.5 font-mono text-[10px] font-semibold text-gray-200 sm:px-3 sm:py-1 sm:text-xs">
            RAL {filament.ral_code}
          </div>
        )}
        {compositionLabels.length > 0 && (
          <div
            className="flex min-w-0 items-center gap-1.5 rounded-full border border-white/10 bg-white/5 px-2 py-0.5 text-[10px] text-gray-200 sm:px-3 sm:py-1 sm:text-xs"
            title={`${t('filamentFeatures.composition')}: ${compositionLabels.join(', ')}`}
          >
            <Layers className="h-3 w-3 shrink-0 text-lime-300 sm:h-3.5 sm:w-3.5" />
            <span className="max-w-[180px] truncate sm:max-w-[280px]">{compositionLabels.slice(0, 2).join(' · ')}</span>
            {compositionLabels.length > 2 && <span className="text-gray-400">+{compositionLabels.length - 2}</span>}
          </div>
        )}
        {propertyLabels.length > 0 && (
          <div
            className="flex min-w-0 items-center gap-1.5 rounded-full border border-white/10 bg-white/5 px-2 py-0.5 text-[10px] text-gray-200 sm:px-3 sm:py-1 sm:text-xs"
            title={`${t('filamentFeatures.functionalProperties')}: ${propertyLabels.join(', ')}`}
          >
            <Shield className="h-3 w-3 shrink-0 text-sky-300 sm:h-3.5 sm:w-3.5" />
            <span className="max-w-[180px] truncate sm:max-w-[280px]">{propertyLabels.slice(0, 2).join(' · ')}</span>
            {propertyLabels.length > 2 && <span className="text-gray-400">+{propertyLabels.length - 2}</span>}
          </div>
        )}
        <FilamentHandlingBadges filament={filament} compact />
      </div>

      {/* Пресеты и детальная информация загружаются только на странице материала для оптимизации */}
      {currentPreset && (
        <div className="mt-4 sm:mt-6 bg-white/5 border border-white/10 rounded-lg sm:rounded-xl p-3 sm:p-5 space-y-3 sm:space-y-4">
          {/* Header: Badge, Name, Date */}
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 sm:gap-3">
            <div className="flex items-center gap-2 text-xs sm:text-sm text-gray-300 flex-wrap">
              {presetBadge && (
                <span className={`px-2 py-0.5 sm:py-1 text-[10px] sm:text-xs rounded-full border ${presetBadge.className}`}>
                  {presetBadge.label}
                </span>
              )}
              <h4 className="text-sm sm:text-base font-semibold text-white truncate max-w-[150px] sm:max-w-[280px]"><ShownName text={currentPreset.name} compact /></h4>
              <span className="text-gray-400 text-[10px] sm:text-xs hidden sm:inline">· {t('catalogPage.updatedAt')} {formatUpdatedAt(currentPreset.updated_at)}</span>
            </div>
            <div className="flex items-center gap-2 sm:gap-3 text-[10px] sm:text-sm text-gray-300">
              <span>
                <span className="text-white font-semibold">
                  ★ {currentPreset.rating ? currentPreset.rating.toFixed(1) : '—'}
                </span>
              </span>
              <span>
                <span className="text-white font-semibold">
                  ✓ {currentPreset.success_rate ? `${currentPreset.success_rate.toFixed(0)}%` : '—'}
                </span>
              </span>
            </div>
          </div>

          {/* Params Grid + Actions */}
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
            <div className="grid grid-cols-4 gap-2 sm:gap-3 text-[10px] sm:text-xs">
              <div className="text-center flex flex-col items-center">
                <Thermometer className="w-3 h-3 sm:w-3.5 sm:h-3.5 text-orange-300 mb-0.5" />
                <div className="text-white font-semibold">
                  {formatPresetValue(currentPreset.extruder_temp, '°')}
                </div>
              </div>
              <div className="text-center flex flex-col items-center">
                <Thermometer className="w-3 h-3 sm:w-3.5 sm:h-3.5 text-blue-300 mb-0.5" />
                <div className="text-white font-semibold">
                  {formatPresetValue(currentPreset.bed_temp, '°')}
                </div>
              </div>
              <div className="text-center flex flex-col items-center">
                <Fan className="w-3 h-3 sm:w-3.5 sm:h-3.5 text-sky-300 mb-0.5" />
                <div className="text-white font-semibold">
                  {formatFanSpeed(currentPreset.fan_speed)}
                </div>
              </div>
              <div className="text-center flex flex-col items-center">
                <Droplet className="w-3 h-3 sm:w-3.5 sm:h-3.5 text-emerald-300 mb-0.5" />
                <div className="text-white font-semibold">
                  {formatFlowRate(currentPreset.flow_rate)}
                </div>
              </div>
            </div>
            <div className="flex items-center justify-between sm:justify-end gap-2">
              {hasCarousel && (
                <div className="flex items-center gap-1 sm:gap-2">
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      handleCyclePreset('prev');
                    }}
                    className="p-1.5 sm:p-2 rounded-full border border-white/20 text-white hover:bg-white/10 transition-colors"
                    aria-label={t('catalogPage.previousPreset')}
                  >
                    <ChevronLeft className="w-3 h-3 sm:w-4 sm:h-4" />
                  </button>
                  <span className="text-[10px] sm:text-xs text-gray-400 min-w-[40px] text-center">
                    {currentPresetIndex + 1}/{presetSummaries.length}
                  </span>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      handleCyclePreset('next');
                    }}
                    className="p-1.5 sm:p-2 rounded-full border border-white/20 text-white hover:bg-white/10 transition-colors"
                    aria-label={t('catalogPage.nextPreset')}
                  >
                    <ChevronRight className="w-3 h-3 sm:w-4 sm:h-4" />
                  </button>
                </div>
              )}
              {onSelect && <button
                type="button"
                onClick={handleSavePreset}
                aria-label={`${actionLabel} — ${filament.name}`}
                title={actionLabel}
                className="px-3 sm:px-4 py-1.5 sm:py-2 rounded-lg border border-white/20 text-xs sm:text-sm text-white hover:bg-white/10 transition-colors disabled:opacity-60 disabled:cursor-not-allowed"
                disabled={isPresetSaved || isPresetBusy}
              >
                {isPresetSaved ? '✓' : isPresetBusy ? '' : '+'}
                <span className="hidden sm:inline ml-1">
                  {actionLabel}
                </span>
              </button>}
            </div>
          </div>
        </div>
      )}
      
      {/* QR Code */}
      {canShowQR && showQR && (
        <div id={`catalog-card-qr-${filament.id}`} className="mt-4 p-4 bg-white/5 rounded-xl border border-white/10">
          <div className="text-center">
            <img
              src={qrAPI.getQRCodeURL(filament.id, 200)}
              alt={`QR ${filament.name}`}
              className="w-48 h-48 mx-auto mb-3 rounded-lg bg-white p-2"
            />
            <p className="text-gray-300 text-sm font-medium mb-1">{t('catalogPage.qrCode')} {filament.qr_code}</p>
            <p className="text-gray-400 text-xs">{t('catalogPage.qrScanHint')}</p>
            <p className="text-gray-500 text-xs mt-1">
              {t('catalogPage.qrScans')} {filament.scans_count || 0}
            </p>
          </div>
        </div>
      )}
    </div>
  );
});

function useDesktopCatalogTable() {
  return useSyncExternalStore(
    subscribeToDesktopCatalogTable,
    getDesktopCatalogTableSnapshot,
    () => false,
  );
}

function getDesktopCatalogTableSnapshot() {
  return typeof window !== 'undefined'
    && typeof window.matchMedia === 'function'
    && window.matchMedia(DESKTOP_TABLE_MEDIA_QUERY).matches;
}

function subscribeToDesktopCatalogTable(onStoreChange: () => void) {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return () => {};
  const mediaQuery = window.matchMedia(DESKTOP_TABLE_MEDIA_QUERY);
  if (typeof mediaQuery.addEventListener === 'function') {
    mediaQuery.addEventListener('change', onStoreChange);
    return () => mediaQuery.removeEventListener('change', onStoreChange);
  }
  mediaQuery.addListener(onStoreChange);
  return () => mediaQuery.removeListener(onStoreChange);
}
