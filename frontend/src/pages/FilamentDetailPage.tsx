/** Детальная страница филамента */

import { useState, useEffect, useLayoutEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { QueryErrorState } from '../components/QueryErrorState';
import { PresetTestedOn } from '../components/PresetTestedOn';
import { InfoHint } from '../components/InfoHint';
import { ProductQrButton } from '../components/ProductQrButton';
import { useConfiguredNozzleHrc } from '../hooks/useConfiguredNozzleHrc';
import { isNozzleTooSoft } from '../utils/nozzleHardness';
import { Link, useParams, useNavigate, useLocation } from 'react-router-dom';
import { unnamedMaterialFamily } from '../utils/materialTypeGroups';
import { useQuery, useInfiniteQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import {
  Star,
  CheckCircle,
  Settings,
  Users,
  Thermometer,
  Gauge,
  QrCode,
  Shield,
  ArrowLeft,
  TrendingUp,
  MessageCircle,
  Package,
  Ruler,
  Plus,
  Wind,
  ExternalLink,
  Fan,
  Flame,
  Hammer,
  Eye,
  ChevronLeft,
  ChevronRight,
  Layers,
  BookOpen,
} from 'lucide-react';
import { useAuth } from '../contexts/AuthContext';
import { filamentsAPI, brandsAPI, savedPresetsAPI, filamentReviewsAPI, physicalPrintersAPI, wikiAPI } from '../api/client';
import { apiErrorStatus } from '../utils/apiErrorDetail';
import { translateApiError } from '../utils/translateApiError';
import { currencySymbol } from '../utils/currency';
import { DEFAULT_DIAMETER, spoolLengthMeters } from '../utils/materialDensity';
import { ReviewCard } from '../components/ReviewCard';
import { CreateReviewModal } from '../components/CreateReviewModal';
import { ConfirmDeleteModal } from '../components/ConfirmDeleteModal';
import { toast } from '../components/Toast';
import { PresetSyncToggle } from '../components/PresetSyncToggle';
import { ViewPresetModal } from '../components/ViewPresetModal';
import { FilamentPreview } from '../components/FilamentPreview';
import { RodHeatSlider, RodViewControls } from '../components/RodViewControls';
import { useRodView } from '../hooks/useRodView';
import { FilamentAdditionalProperties } from '../components/FilamentAdditionalProperties';
import { SEOHead } from '../components/SEOHead';
import { externalUrl, externalUrlHost } from '../utils/externalUrl';
import { formatTemperatureRange, getFilamentCompositionFacts } from '../utils/filamentFacts';
import { FilamentReview } from '../types/api';
import type { Preset } from '../types/api';
import type { AxiosError } from 'axios';
import { useReaderCountry } from '../hooks/useReaderCountry';
import { MarketNotice } from '../components/MarketNotice';
import { FilamentCorrectionRequestModal } from '../components/FilamentCorrectionRequestModal';
import { FilamentHandlingDetails } from '../components/FilamentHandlingDetails';
import { FilamentPackagings } from '../components/FilamentPackagings';
import { FilamentTechnicalProperties } from '../components/FilamentTechnicalProperties';
import {
  brandPublicPath,
  filamentPublicPath,
  filamentVariantLabel,
} from '../utils/catalogUrls';
import { absoluteLocalizedUrl, normalizeSiteLocale } from '../utils/siteLocale';
import { navigateBackToCatalog } from '../utils/catalogReturnState';
import { useConfigurationPresetRecommendation } from '../hooks/useConfigurationPresetRecommendation';
import { useSignedOutPresetImport } from '../hooks/useSignedOutPresetImport';
import { ShownName } from '../components/ShownName';
import { useShownText } from '../hooks/useShownText';
import {
  PresetRecommendationEvidence,
  PrinterConfigurationSelect,
} from '../components/ConfigurationPresetRecommendation';

// A grid of tiles rather than a column of rows, so a page's worth arrives at
// once and the next arrives before the person reaches the end of this one.
const PRESETS_PER_PAGE = 24;

/** A count that did not load is a dash, not a zero; i18next takes a string count as it is. */
const shownCount = (count: number | undefined) => (count ?? '—') as number;

// Orca writes numbers as strings, sometimes as a one-element list, sometimes
// with a comma for a decimal point.
const getOrcaNumber = (
  settings: Record<string, unknown> | null | undefined,
  key: string,
): number | null => {
  if (!settings) {
    return null;
  }
  const rawValue = settings[key];
  if (rawValue === undefined || rawValue === null) {
    return null;
  }
  const baseValue = Array.isArray(rawValue) ? rawValue[0] : rawValue;
  if (baseValue === undefined || baseValue === null || baseValue === '') {
    return null;
  }
  const normalized =
    typeof baseValue === 'string'
      ? baseValue.replace(',', '.').replace(/[^0-9.-]/g, '')
      : baseValue;
  const parsed =
    typeof normalized === 'string' ? parseFloat(normalized) : Number(normalized);
  return Number.isNaN(parsed) ? null : parsed;
};

// The advanced block is drawn above a rule. Having settings is not the same as
// having any of the six values it shows, and when it had none the rule was left
// standing over an empty space.
const hasAdvancedOrcaValues = (settings: Parameters<typeof getOrcaNumber>[0]): boolean => {
  const rangeLow = getOrcaNumber(settings, 'nozzle_temperature_range_low');
  const rangeHigh = getOrcaNumber(settings, 'nozzle_temperature_range_high');
  const volumetric = getOrcaNumber(settings, 'filament_max_volumetric_speed');
  const fanMin = getOrcaNumber(settings, 'fan_min_speed');
  const fanMax = getOrcaNumber(settings, 'fan_max_speed');
  const chamber = getOrcaNumber(settings, 'chamber_temperature');

  return (
    (rangeLow !== null && rangeHigh !== null) ||
    volumetric !== null ||
    (fanMin !== null && fanMax !== null) ||
    (chamber !== null && chamber > 0)
  );
};

const PresetTitle: React.FC<{ name: string }> = ({ name }) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const textRef = useRef<HTMLParagraphElement | null>(null);
  const [eyeLeft, setEyeLeft] = useState<number | null>(null);

  useLayoutEffect(() => {
    const container = containerRef.current;
    const text = textRef.current;
    const textNode = text?.firstChild;
    if (!container || !text || !textNode) {
      return;
    }

    let active = true;
    const updateEyePosition = () => {
      if (!active) {
        return;
      }
      const range = document.createRange();
      range.selectNodeContents(textNode);
      const firstLine = range.getClientRects()[0];
      if (!firstLine) {
        setEyeLeft(null);
        return;
      }

      const containerRect = container.getBoundingClientRect();
      const nextLeft = Math.max(
        0,
        Math.min(
          firstLine.right - containerRect.left + 8,
          container.clientWidth - 16,
        ),
      );
      setEyeLeft((current) => (current === nextLeft ? current : nextLeft));
    };

    updateEyePosition();
    document.fonts?.ready.then(updateEyePosition);

    if (typeof ResizeObserver === 'undefined') {
      window.addEventListener('resize', updateEyePosition);
      return () => {
        active = false;
        window.removeEventListener('resize', updateEyePosition);
      };
    }

    const resizeObserver = new ResizeObserver(updateEyePosition);
    resizeObserver.observe(container);

    return () => {
      active = false;
      resizeObserver.disconnect();
    };
  }, [name]);

  return (
    <div ref={containerRef} className="relative mb-1 min-w-0 pr-6">
      <p ref={textRef} className="min-w-0 break-words text-lg font-semibold text-white">
        {name}
      </p>
      <Eye
        aria-hidden="true"
        className="absolute top-1.5 h-4 w-4 text-gray-500"
        style={{ left: eyeLeft ?? 0, visibility: eyeLeft === null ? 'hidden' : 'visible' }}
      />
    </div>
  );
};

export const FilamentDetailPage: React.FC = () => {
  const { t, i18n } = useTranslation();
  const shownText = useShownText();
  const readerCountry = useReaderCountry();
  const configuredNozzleHrc = useConfiguredNozzleHrc();
  const { id, brandSlug, filamentSlug } = useParams<{
    id?: string;
    brandSlug?: string;
    filamentSlug?: string;
  }>();
  const navigate = useNavigate();
  const location = useLocation();
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const [correctionRequestOpen, setCorrectionRequestOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<'presets' | 'reviews'>('presets');
  const [detailPreset, setDetailPreset] = useState<Preset | null>(null);
  const [showCreateReviewModal, setShowCreateReviewModal] = useState(false);
  const [editingReview, setEditingReview] = useState<FilamentReview | null>(null);
  const [reviewsPage, setReviewsPage] = useState(1);
  const [deletingReviewId, setDeletingReviewId] = useState<number | null>(null);
  const [activeCarousel, setActiveCarousel] = useState(0);
  const [presetSort, setPresetSort] = useState<'best' | 'new'>('best');
  const [presetPrinterId, setPresetPrinterId] = useState<number | null>(null);
  const detailTabsRef = useRef<HTMLDivElement | null>(null);
  const loadMorePresetsRef = useRef<HTMLDivElement | null>(null);
  const isQrEntry = new URLSearchParams(location.search).get('qr') === 'true';
  
  // Определяем откуда пришли (из каталога или профиля)
  const cameFrom = location.state?.from || 'catalog';
  const handleBackToCatalog = () => navigateBackToCatalog(navigate, location.state);

  const openDetailTab = (tab: 'presets' | 'reviews') => {
    setActiveTab(tab);
    window.requestAnimationFrame(() => {
      detailTabsRef.current?.scrollIntoView({
        behavior: window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
          ? 'auto'
          : 'smooth',
        block: 'start',
      });
    });
  };

  // Загружаем филамент
  const resourceKey = id ?? `${brandSlug ?? ''}/${filamentSlug ?? ''}`;
  const {
    data: filament,
    isLoading: isLoadingFilament,
    error: filamentError,
    isFetching: isFetchingFilament,
    refetch: refetchFilament,
  } = useQuery({
    queryKey: ['filament', resourceKey, readerCountry],
    queryFn: () => id
      ? filamentsAPI.get(Number(id), readerCountry)
      : filamentsAPI.getBySlug(brandSlug!, filamentSlug!, readerCountry),
    enabled: Boolean(id || (brandSlug && filamentSlug)),
  });
  const rodView = useRodView(filament?.visual_settings);

  // Загружаем бренд
  const { data: brandData } = useQuery({
    queryKey: ['brand', filament?.brand_id, readerCountry],
    queryFn: () => brandsAPI.get(filament!.brand_id, undefined, readerCountry),
    enabled: !!filament?.brand_id,
  });

  // Статья о материале показывается, только если она опубликована.
  const { data: materialArticle } = useQuery({
    queryKey: ['wiki', 'article', filament?.material_wiki_slug],
    queryFn: () => wikiAPI.getArticle(filament!.material_wiki_slug as string),
    enabled: !!filament?.material_wiki_slug,
    retry: false,
    staleTime: 30 * 60 * 1000,
  });

  useEffect(() => {
    if (!filament) {
      return;
    }
    const canonicalPath = filamentPublicPath(filament);
    if (location.pathname !== canonicalPath) {
      navigate(`${canonicalPath}${location.search}${location.hash}`, {
        replace: true,
        state: location.state,
      });
    }
  }, [filament, location.hash, location.pathname, location.search, location.state, navigate]);

  // Загружаем все пресеты
  // Loaded a page at a time as the person scrolls: a popular material can carry
  // hundreds of presets, and until now everything past the first fifty was
  // unreachable while the tab still counted them.
  const {
    data: presetPages,
    isLoading: isLoadingPresets,
    isFetchingNextPage: isFetchingMorePresets,
    hasNextPage: hasMorePresets,
    fetchNextPage: fetchMorePresets,
    isFetching: isFetchingPresets,
    error: presetsError,
    refetch: refetchPresets,
  } = useInfiniteQuery({
    queryKey: ['filament-presets', filament?.id, presetSort, presetPrinterId],
    queryFn: ({ pageParam }) =>
      filamentsAPI.getPresets(filament!.id, {
        page: pageParam,
        size: PRESETS_PER_PAGE,
        sort: presetSort,
        printer_id: presetPrinterId ?? undefined,
      }),
    enabled: !!filament?.id,
    initialPageParam: 1,
    getNextPageParam: (lastPage) =>
      lastPage.page < lastPage.pages ? lastPage.page + 1 : undefined,
  });

  const loadedPresets = presetPages?.pages.flatMap((page) => page.items) ?? [];
  const totalPresets = presetPages?.pages[0]?.total ?? 0;
  const shownPresetTotal = shownCount(presetPages && totalPresets);

  // Only machines the person registered and matched to a catalogue model can
  // narrow the list: the filter asks the server about that model.
  const { data: physicalPrinters } = useQuery({
    queryKey: ['physical-printers-for-filter', user?.id],
    queryFn: ({ signal }) => physicalPrintersAPI.list(signal),
    enabled: !!user?.id,
  });
  const myPrinters = (physicalPrinters ?? [])
    .filter((printer): printer is typeof printer & { printer_id: number } => printer.printer_id !== null)
    .map((printer) => ({ id: printer.printer_id, name: printer.name }));

  // The next page is asked for while the last tiles are still coming into view,
  // so scrolling never stops at a wall.
  useEffect(() => {
    const target = loadMorePresetsRef.current;
    if (!target || !hasMorePresets || typeof IntersectionObserver === 'undefined') {
      return;
    }

    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting && !isFetchingMorePresets) {
          void fetchMorePresets();
        }
      },
      { rootMargin: '400px 0px' },
    );
    observer.observe(target);
    return () => observer.disconnect();
  }, [fetchMorePresets, hasMorePresets, isFetchingMorePresets]);

  // Загружаем список сохранённых пресетов
  const { data: savedPresets } = useQuery({
    queryKey: ['saved-presets', user?.id],
    queryFn: ({ signal }) => savedPresetsAPI.list(signal),
    enabled: !!user?.id,
  });

  const openSignIn = () => navigate(`/?auth=login&return_url=${encodeURIComponent(location.pathname + location.search)}`);
  // Signed out in the OrcaSlicer tab, the plugin imports a preset itself.
  const signedOutImport = useSignedOutPresetImport(Boolean(user), openSignIn);
  const savedPresetIds: ReadonlySet<number> = signedOutImport.enabled
    ? signedOutImport.importedIds
    : new Set(savedPresets?.items.map(sp => sp.preset_id) || []);
  const configurationRecommendation = useConfigurationPresetRecommendation(
    user?.id ?? null,
    filament?.id ?? null,
  );

  // Мутация для сохранения пресета
  const savePresetMutation = useMutation({
    mutationFn: (presetId: number) => {
      if (!user) {
        throw new Error(t('filamentDetailPage.loginRequired'));
      }
      return savedPresetsAPI.save(presetId, false);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['saved-presets'] });
      queryClient.invalidateQueries({ queryKey: ['saved-presets-details'] });
      queryClient.invalidateQueries({ queryKey: ['user-presets'] });
    },
    onError: (error: AxiosError<{ detail: unknown }>) => {
      toast.error(translateApiError(t, error.response?.data?.detail, t('filamentDetailPage.errorSavingPreset')));
    },
  });

  const handleSavePreset = (presetId: number) => {
    if (signedOutImport.enabled) {
      void signedOutImport.importPreset(presetId);
      return;
    }
    savePresetMutation.mutate(presetId);
  };
  const isSavingPreset = savePresetMutation.isPending || signedOutImport.busyPresetId !== null;
  const addPresetLabel = (presetId: number) => {
    if (signedOutImport.enabled) {
      return signedOutImport.busyPresetId === presetId
        ? t('presetImport.importing')
        : t('catalogPage.importToOrca');
    }
    return savePresetMutation.isPending ? t('filamentDetailPage.saving') : t('filamentDetailPage.addToProfile');
  };
  const addedPresetLabel = signedOutImport.enabled ? t('presetImport.inOrca') : t('filamentDetailPage.added');

  // Загружаем отзывы
  const {
    data: reviewsData,
    isLoading: isLoadingReviews,
    isFetching: isFetchingReviews,
    error: reviewsError,
    refetch: refetchReviews,
  } = useQuery({
    queryKey: ['filament-reviews', filament?.id, reviewsPage],
    queryFn: () => filamentReviewsAPI.list(filament!.id, { page: reviewsPage, size: 20, active_only: true }),
    enabled: !!filament?.id,
  });

  // Загружаем статистику рейтингов
  const { data: ratingStats } = useQuery({
    queryKey: ['filament-rating-stats', filament?.id],
    queryFn: () => filamentReviewsAPI.getStats(filament!.id),
    enabled: !!filament?.id,
  });

  // Мутация для удаления отзыва
  const deleteReviewMutation = useMutation({
    mutationFn: (reviewId: number) => filamentReviewsAPI.delete(reviewId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['filament-reviews', filament?.id] });
      queryClient.invalidateQueries({ queryKey: ['filament-rating-stats', filament?.id] });
    },
  });

  const handleEditReview = (review: FilamentReview) => {
    setEditingReview(review);
    setShowCreateReviewModal(true);
  };

  const handleDeleteReview = (reviewId: number) => {
    setDeletingReviewId(reviewId);
  };

  const handleAddScannedSpool = () => {
    if (!filament) {
      return;
    }
    const target = `/profile?tab=spools&add_spool=1&filament_id=${filament.id}&source=qr`;
    if (user) {
      navigate(target);
      return;
    }
    navigate(`/?auth=login&return_url=${encodeURIComponent(target)}`);
  };

  if (isLoadingFilament) {
    return (
      <div className="flex items-center justify-center min-h-[400px]">
        <div className="text-white text-xl">{t('filamentDetailPage.loadingMaterial')}</div>
      </div>
    );
  }

  if (filamentError && !filament && apiErrorStatus(filamentError) !== 404) {
    return (
      <div className="mx-auto flex min-h-[400px] max-w-2xl flex-col justify-center px-4">
        <QueryErrorState
          message={t('filamentDetailPage.materialLoadError')}
          error={filamentError}
          onRetry={() => void refetchFilament()}
          isRetrying={isFetchingFilament}
        />
      </div>
    );
  }

  if (!filament) {
    return (
      <div className="flex items-center justify-center min-h-[400px]">
        <div className="text-red-400 text-xl">{t('filamentDetailPage.materialNotFound')}</div>
      </div>
    );
  }

  const manufacturerNozzleRange = formatTemperatureRange(
    filament.recommended_nozzle_temp_min,
    filament.recommended_nozzle_temp_max,
  );
  const manufacturerBedRange = formatTemperatureRange(
    filament.recommended_bed_temp_min,
    filament.recommended_bed_temp_max,
  );
  const compositionFacts = getFilamentCompositionFacts(filament);
  const canonicalFilamentPath = filamentPublicPath(filament);
  const filamentVariantName = filamentVariantLabel(filament);
  const activeLocale = normalizeSiteLocale(i18n.resolvedLanguage || i18n.language) || 'en';
  const canonicalFilamentUrl = absoluteLocalizedUrl(canonicalFilamentPath, activeLocale);

  // Те же три пресета, которыми материал представлен в каталоге: официальный,
  // генеративный и лучший от сообщества. Их выбирает сервер, а не страница, —
  // раньше она угадывала по первой загруженной странице и могла промахнуться.
  const carousel = filament.preset_summaries ?? [];
  const carouselIndex = carousel.length > 0 ? Math.min(activeCarousel, carousel.length - 1) : 0;
  const activeSummary = carousel[carouselIndex];

  // Опыт сообщества стоит показывать, только когда он набрался: по трём
  // пресетам «печатают при» — не факт, а совпадение. Граница взята та же, с
  // которой бэкенд перестаёт звать оценку предварительной
  // (preset_recommender.confidence_from_sample_size).
  const COMMUNITY_EXPERIENCE_MIN_PRESETS = 8;
  const weightedSummary = carousel.find((item) => item.is_weighted);
  const communityTemp =
    totalPresets >= COMMUNITY_EXPERIENCE_MIN_PRESETS ? weightedSummary?.extruder_temp ?? null : null;

  // Плотность отвечает на вопрос «хватит ли на модель» только переведённая в метры.
  const spoolMeters = spoolLengthMeters(filament.spool_weight, filament.density, filament.diameter);

  const hasConfigurationRecommendation = configurationRecommendation.selectedKey !== '';
  const configurationRecommendationResolved = hasConfigurationRecommendation
    && !configurationRecommendation.isLoadingRecommendation
    && !configurationRecommendation.isRecommendationError;
  const recommendedPreset = configurationRecommendation.recommendation?.preset;
  const primaryPreset = configurationRecommendationResolved
    ? recommendedPreset
      ? loadedPresets.find((preset) => preset.id === recommendedPreset.id) ?? recommendedPreset
      : undefined
    : loadedPresets.find((p) => p.id === activeSummary?.id) ??
      loadedPresets.find((p) => p.is_official) ??
      loadedPresets.find((p) => p.is_weighted) ??
      (loadedPresets.length > 0
        ? [...loadedPresets].sort((a, b) => (b.rating ?? 0) - (a.rating ?? 0))[0]
        : undefined);
  const primaryKind: 'official' | 'weighted' | 'top' =
    (configurationRecommendationResolved
      ? undefined
      : activeSummary?.preset_type as 'official' | 'weighted' | undefined) ??
    (primaryPreset?.is_official ? 'official' : primaryPreset?.is_weighted ? 'weighted' : 'top');
  // В список ниже попадает всё, кроме главного пресета.
  const communityPresets = loadedPresets.filter((p) => p.id !== primaryPreset?.id);
  
  // Проверяем, сохранён ли официальный пресет
  const isOfficialPresetSaved = primaryPreset ? savedPresetIds.has(primaryPreset.id) : false;
  // Проверяем, является ли официальный пресет созданным пользователем
  const isOfficialPresetOwn = primaryPreset && user ? primaryPreset.user_id === user.id : false;

  // РЕЙТИНГ ФИЛАМЕНТА: только из отзывов (FilamentReview)
  // Это оценка качества самого материала пользователями
  const filamentRating = ratingStats?.avg_rating ?? null;
  const filamentSuccessRate = ratingStats?.success_rate ?? null;
  
  // РЕЙТИНГ ПРЕСЕТА: отдельно для каждого пресета (preset.rating)
  // Это оценка качества настроек печати для конкретного пресета
  // Показывается у каждого пресета индивидуально

  const officialSofteningTemperature = primaryPreset
    ? getOrcaNumber(primaryPreset.orcaslicer_settings, 'temperature_vitrification')
    : null;
  const officialRequiredNozzleHRC = primaryPreset
    ? getOrcaNumber(primaryPreset.orcaslicer_settings, 'required_nozzle_HRC') ??
      getOrcaNumber(primaryPreset.orcaslicer_settings, 'required_nozzle_hrc')
    : null;

  const brandWebsiteUrl = externalUrl(brandData?.website);

  const filamentSeoDescription = t('filamentDetailPage.seoDescription', {
    materialType: filament.material_type,
    name: filamentVariantName,
    brand: brandData?.name || '',
  });

  // JSON-LD structured data для филамента
  const jsonLd = filament && brandData
    ? {
        '@context': 'https://schema.org',
        '@graph': [
          {
            '@type': 'Product',
            name: filamentVariantName,
            url: canonicalFilamentUrl,
            description: filamentSeoDescription,
            brand: {
              '@type': 'Brand',
              name: brandData.name,
            },
            category: `3D Printing Filament - ${filament.material_type}`,
            // A brand that hides its prices hides them from search engines too.
            offers: filament.price_hidden || filament.price_per_kg == null ? undefined : {
              '@type': 'Offer',
              price: filament.price_per_kg.toString(),
              priceCurrency: filament.currency || brandData.currency || 'RUB',
            },
          },
          {
            '@type': 'BreadcrumbList',
            itemListElement: [
              {
                '@type': 'ListItem',
                position: 1,
                name: 'FilamentHub',
                item: absoluteLocalizedUrl('/', activeLocale),
              },
              {
                '@type': 'ListItem',
                position: 2,
                name: brandData.name,
                item: absoluteLocalizedUrl(brandPublicPath(brandData), activeLocale),
              },
              {
                '@type': 'ListItem',
                position: 3,
                name: filamentVariantName,
                item: canonicalFilamentUrl,
              },
            ],
          },
        ],
      }
    : undefined;

  return (
    <>
      {filament && (
        <SEOHead
          title={`${filamentVariantName} - ${brandData?.name || 'FilamentHub'}`}
          description={filamentSeoDescription}
          keywords={t('filamentDetailPage.seoKeywords', { name: filamentVariantName, materialType: filament.material_type, brand: brandData?.name || '' })}
          url={canonicalFilamentPath}
          type="product"
          jsonLd={jsonLd}
          allowAI={true}
        />
      )}
      <div className="space-y-4 md:space-y-6">
        {cameFrom === 'profile' && (
          <button
            onClick={() => navigate('/profile')}
            className="flex items-center gap-2 text-sm text-gray-300 transition-colors hover:text-white active:text-white md:text-base"
          >
            <ArrowLeft className="h-4 w-4 md:h-5 md:w-5" />
            <span>{t('filamentDetailPage.backToProfile')}</span>
          </button>
        )}
      <nav
        aria-label={t('filamentDetailPage.backToCatalog')}
        className="flex min-w-0 items-center gap-1.5 text-xs text-gray-400 md:text-sm"
      >
        <button onClick={handleBackToCatalog} className="shrink-0 hover:text-white">
          {t('filamentDetailPage.backToCatalog')}
        </button>
        <ChevronRight className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        {brandData && (
          <>
            <button
              onClick={() => navigate(brandPublicPath(brandData))}
              className="max-w-[35vw] truncate hover:text-white"
            >
              {brandData.name}
            </button>
            <ChevronRight className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          </>
        )}
        <span className="truncate text-gray-300" aria-current="page"><ShownName text={filamentVariantName} compact /></span>
      </nav>

      {/* Заголовок */}
      <div className="glass-panel rounded-xl md:rounded-2xl p-4 md:p-8 border border-white/20 shadow-xl">
        <div className="flex flex-col md:flex-row md:items-start md:justify-between gap-4 mb-4 md:mb-6">
          <div className="flex-1">
            <div className="flex flex-wrap items-center gap-2 md:gap-3 mb-3 md:mb-4">
              {brandData && (
                <>
                  <span
                    onClick={() => navigate(`/brands/${brandData.slug}`)}
                    className={`${brandData.verified ? 'text-green-400' : 'text-purple-300'} font-bold text-lg md:text-2xl hover:underline cursor-pointer transition-colors`}
                  >
                    {brandData.name}
                  </span>
                  {brandData.verified && (
                    <Shield className="w-4 h-4 md:w-6 md:h-6 text-green-400" />
                  )}
                </>
              )}
              <h1 className="text-xl md:text-4xl font-bold text-white"><ShownName text={filament.name} /></h1>
              {filament.base_material_type ? (
                <Link
                  to={`/?material=${encodeURIComponent(filament.base_material_type)}`}
                  title={t('materialTypes.showFamily', { base: filament.base_material_type })}
                  className="px-2 py-0.5 md:px-3 md:py-1 bg-purple-500/20 text-purple-300 text-xs md:text-base rounded-full border border-purple-500/30 transition-colors hover:bg-purple-500/30 hover:text-purple-200"
                >
                  {filament.material_type}
                  {unnamedMaterialFamily(filament.material_type, filament.base_material_type) && (
                    <span className="text-purple-300/60"> · {filament.base_material_type}</span>
                  )}
                </Link>
              ) : (
                <span className="px-2 py-0.5 md:px-3 md:py-1 bg-purple-500/20 text-purple-300 text-xs md:text-base rounded-full border border-purple-500/30">
                  {filament.material_type}
                </span>
              )}
              {materialArticle && (
                <Link
                  to={`/wiki/articles/${materialArticle.slug}`}
                  title={materialArticle.title}
                  className="inline-flex items-center gap-1.5 rounded-full border border-purple-500/30 px-2 py-0.5 text-xs text-purple-300 transition-colors hover:bg-purple-500/20 hover:text-purple-200 md:px-3 md:py-1 md:text-base"
                >
                  <BookOpen className="h-3.5 w-3.5 md:h-4 md:w-4" />
                  {t('materialTypes.wikiLink')}
                </Link>
              )}
              {/* Стандартный пруток есть у всех и потому ничего не говорит;
                  сказать стоит ровно тогда, когда он другой. */}
              {filament.diameter && filament.diameter !== DEFAULT_DIAMETER && (
                <span
                  className="inline-flex items-center gap-1.5 rounded-full border border-sky-500/30 bg-sky-500/20 px-2 py-0.5 text-xs text-sky-200 md:px-3 md:py-1 md:text-base"
                  title={t('filamentDetailPage.diameter')}
                >
                  <Ruler className="h-3.5 w-3.5 md:h-4 md:w-4" />
                  {t('filamentDetailPage.diameterBadge', { diameter: filament.diameter })}
                </span>
              )}
              {filament.availability && filament.availability !== 'available' && (
                <span className="px-2 py-0.5 md:px-3 md:py-1 bg-amber-500/20 text-amber-300 text-xs md:text-base rounded-full border border-amber-500/30">
                  {t(`createFilament.availability.${filament.availability}`)}
                </span>
              )}
            </div>

            {/* Статистика материала */}
            <div className="flex flex-wrap items-center gap-3 md:gap-6 text-xs md:text-lg mb-3 md:mb-4">
              {/* Рейтинг материала (из отзывов) */}
              {filamentRating !== null && (
                <span className="flex items-center text-gray-300" title={t('filamentDetailPage.materialRatingTitle')}>
                  <Star className="w-3.5 h-3.5 md:w-5 md:h-5 mr-1 md:mr-2 text-yellow-400 fill-current" />
                  <span className="font-bold text-white">{filamentRating.toFixed(1)}</span>
                  {ratingStats && ratingStats.total_reviews > 0 && (
                    <span className="text-gray-400 text-xs md:text-sm ml-1">({ratingStats.total_reviews})</span>
                  )}
                </span>
              )}
              {/* Успешность печати (из отзывов) */}
              {filamentSuccessRate !== null && (
                <span className="flex items-center text-gray-300" title={t('filamentDetailPage.successRateTitle')}>
                  <CheckCircle className="w-3.5 h-3.5 md:w-5 md:h-5 mr-1 md:mr-2 text-green-400" />
                  <span className="font-bold text-green-400">{filamentSuccessRate.toFixed(1)}<span className="hidden md:inline">{t('filamentDetailPage.successPercent')}</span><span className="md:hidden">%</span></span>
                  {ratingStats && ratingStats.total_reviews > 0 && (
                    <span className="hidden md:inline text-gray-400 text-sm ml-1">{t('filamentDetailPage.fromReviews', { count: ratingStats.total_reviews })}</span>
                  )}
                </span>
              )}
              <button
                type="button"
                onClick={() => openDetailTab('presets')}
                aria-controls="filament-detail-tabs"
                aria-label={`${t('filamentDetailPage.presetsCountTitle')}: ${t('filamentDetailPage.presetsCount', { count: shownPresetTotal })}`}
                className="group -m-1 flex items-center rounded-lg p-1 text-gray-300 transition-colors hover:bg-white/5 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-purple-400"
                title={t('filamentDetailPage.presetsCountTitle')}
              >
                <TrendingUp className="mr-1 h-3.5 w-3.5 text-blue-400 transition-colors group-hover:text-blue-300 md:mr-2 md:h-5 md:w-5" />
                <span className="font-bold text-white">
                  {shownPresetTotal}{' '}
                  <span className="hidden md:inline">
                    {t('filamentDetailPage.presetsWord', { count: totalPresets })}
                  </span>
                </span>
              </button>
              {ratingStats && ratingStats.total_reviews > 0 && (
                <button
                  type="button"
                  onClick={() => openDetailTab('reviews')}
                  aria-controls="filament-detail-tabs"
                  aria-label={`${t('filamentDetailPage.reviewsCountTitle')}: ${t('filamentDetailPage.reviewsCount', { count: ratingStats.total_reviews })}`}
                  className="group -m-1 hidden items-center rounded-lg p-1 text-gray-300 transition-colors hover:bg-white/5 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-purple-400 md:flex"
                  title={t('filamentDetailPage.reviewsCountTitle')}
                >
                  <MessageCircle className="mr-2 h-5 w-5 text-purple-400 transition-colors group-hover:text-purple-300" />
                  <span className="font-bold text-white">
                    {t('filamentDetailPage.reviewsWithCount', { count: ratingStats.total_reviews })}
                  </span>
                </button>
              )}
            </div>

            {/* Описание */}
            {filament.description && (
              <p className="text-gray-300 text-sm md:text-base">{filament.description}</p>
            )}
          </div>

          <div className="flex shrink-0 items-center justify-between gap-3 md:ml-8 md:min-w-[22rem] md:justify-end md:gap-4">
            {(filament.color_hex || filament.visual_settings) && (
              <div className="flex shrink-0 flex-col items-center gap-2">
              <div
                className="shrink-0"
                role="img"
                aria-label={[filament.name, filament.color_name].filter(Boolean).join(' · ')}
                data-testid="filament-detail-preview"
              >
                <div className="md:hidden">
                  <FilamentPreview
                    colorHex={filament.color_hex || '#FFFFFF'}
                    visualSettings={filament.visual_settings}
                    additives={filament.additives}
                    context={rodView.context}
                    size="small"
                  />
                </div>
                <div className="hidden md:block">
                  <FilamentPreview
                    colorHex={filament.color_hex || '#FFFFFF'}
                    visualSettings={filament.visual_settings}
                    additives={filament.additives}
                    context={rodView.context}
                    size="medium"
                  />
                </div>
              </div>
              <RodHeatSlider view={rodView} />
              </div>
            )}
            <div className="flex min-w-0 flex-col items-end gap-1 text-right">
              {brandWebsiteUrl && (
                <a
                  href={brandWebsiteUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="hidden items-center justify-end space-x-2 text-purple-400 transition-colors hover:text-purple-300 md:inline-flex"
                  title={brandWebsiteUrl}
                >
                  <ExternalLink className="h-5 w-5" />
                  <span className="max-w-36 truncate text-sm">
                    {externalUrlHost(brandData?.website)}
                  </span>
                </a>
              )}
              <MarketNotice filament={filament} compact />
              {/* Рынок, торгующий катушками, не должен видеть цену за килограмм:
                  единица приходит из ячейки страны вместе с самой ценой. */}
              {filament.price_hidden ? null : filament.price_display_unit === 'per_spool' && filament.price_per_kg ? (
                <p className="whitespace-nowrap text-sm font-medium text-gray-300 md:text-base">
                  {filament.price_per_kg} {currencySymbol(filament.currency)}
                  <span className="text-gray-400">/{t('catalogPage.units.spool')}</span>
                </p>
              ) : filament.price_per_kg && filament.spool_weight && filament.spool_weight !== 1000 ? (
                <>
                  <p className="whitespace-nowrap text-sm font-medium text-gray-300 md:text-base">
                    {Math.round((filament.price_per_kg * filament.spool_weight) / 1000)} {currencySymbol(filament.currency)}<span className="text-gray-400">/{Math.round(filament.spool_weight)} {t('catalogPage.units.g')}</span>
                  </p>
                  <p className="whitespace-nowrap text-xs text-gray-500">
                    ≈ {Math.round(filament.price_per_kg)} {currencySymbol(filament.currency)}/{t('catalogPage.units.kg')}
                  </p>
                </>
              ) : filament.price_per_kg ? (
                <p className="whitespace-nowrap text-sm font-medium text-gray-300 md:text-base">
                  {Math.round(filament.price_per_kg)} {currencySymbol(filament.currency)}<span className="text-gray-400">/{t('catalogPage.units.kg')}</span>
                </p>
              ) : filament.spool_weight ? (
                <p className="whitespace-nowrap text-sm text-gray-400">{Math.round(filament.spool_weight)} {t('catalogPage.units.g')}</p>
              ) : null}
            </div>
          </div>
        </div>

        <RodViewControls view={rodView} withHeat={false} className="mb-4 md:mb-6" />

        {/* Детали материала */}
        <div className="mb-4 grid grid-cols-2 gap-3 md:mb-6 md:grid-cols-4 md:gap-6">
          {communityTemp !== null && (
            <div className="flex items-center gap-2 md:gap-3 text-gray-300">
              <TrendingUp className="w-4 h-4 md:w-5 md:h-5 text-emerald-400" />
              <div className="min-w-0">
                <div className="text-[10px] md:text-sm">{t('filamentDetailPage.communityTemp')}</div>
                <div className="text-base md:text-xl font-bold text-white">{communityTemp}°C</div>
                <div className="text-[10px] text-gray-400 md:text-xs">
                  {t('filamentDetailPage.communityTempHint', { count: totalPresets })}
                </div>
              </div>
            </div>
          )}
          {spoolMeters !== null && (
            <div className="flex items-center gap-2 md:gap-3 text-gray-300">
              <Package className="w-4 h-4 md:w-5 md:h-5 text-blue-400" />
              <div>
                <div className="text-base md:text-xl font-bold text-white">
                  {t('filamentDetailPage.spoolLengthValue', { meters: Math.round(spoolMeters) })}
                </div>
                <div className="text-[10px] text-gray-400 md:text-xs">
                  {filament.density} {t('catalogPage.units.gcm3')}
                </div>
              </div>
            </div>
          )}
          {(filament.color_hex || filament.color_name || filament.ral_code) && (
            <div className="flex items-center gap-2 md:gap-3 text-gray-300 min-w-0">
              <div
                className="w-6 h-6 md:w-8 md:h-8 shrink-0 rounded-full border-2 border-white/20"
                style={{ backgroundColor: filament.color_hex || '#FFFFFF' }}
              />
              <div className="min-w-0">
                <div className="text-[10px] md:text-sm">{t('filamentDetailPage.color')}</div>
                <div className="text-base md:text-xl font-bold text-white truncate" title={filament.color_name || ''}>{filament.color_name ? <ShownName text={filament.color_name} /> : '—'}</div>
                {filament.ral_code && <div className="font-mono text-[10px] text-gray-400 md:text-xs">RAL {filament.ral_code}</div>}
              </div>
            </div>
          )}
          {manufacturerNozzleRange && (
            <div className="flex items-center gap-2 text-gray-300 md:gap-3">
              <Thermometer className="h-4 w-4 text-orange-400 md:h-5 md:w-5" />
              <div>
                <div className="text-[10px] md:text-sm">{t('filamentDetailPage.vendorNozzleRange')}</div>
                <div className="text-base font-bold text-white md:text-xl">{manufacturerNozzleRange}°C</div>
              </div>
            </div>
          )}
          {manufacturerBedRange && (
            <div className="flex items-center gap-2 text-gray-300 md:gap-3">
              <Thermometer className="h-4 w-4 text-blue-400 md:h-5 md:w-5" />
              <div>
                <div className="text-[10px] md:text-sm">{t('filamentDetailPage.vendorBedRange')}</div>
                <div className="text-base font-bold text-white md:text-xl">{manufacturerBedRange}°C</div>
              </div>
            </div>
          )}
          <div className="flex items-center gap-2 md:gap-3 text-gray-300 min-w-0">
            <QrCode className="w-4 h-4 md:w-5 md:h-5 shrink-0 text-green-400" />
            <div className="min-w-0">
              <div className="text-[10px] md:text-sm">{t('filamentDetailPage.scans')}</div>
              <div className="text-base md:text-xl font-bold text-white">{filament.scans_count || 0}</div>
            </div>
          </div>
        </div>

        {(compositionFacts.length > 0 || (filament.property_claims?.length ?? 0) > 0 || (filament.additional_properties?.length ?? 0) > 0) && (
          <div className="mb-4 grid gap-3 md:mb-6 md:grid-cols-2">
            {compositionFacts.length > 0 && (
              <section className="rounded-xl border border-white/10 bg-white/5 p-3 md:p-4">
                <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-white">
                  <Layers className="h-4 w-4 text-lime-300" />
                  {t('filamentFeatures.composition')}
                </div>
                <div className="flex flex-wrap gap-2">
                  {compositionFacts.map((fact) => {
                    const label = t(
                      `filamentFeatures.${fact.kind === 'additive' ? 'additives' : 'effects'}.${fact.code}`,
                      { defaultValue: fact.code.replaceAll('_', ' ') },
                    );
                    return (
                      <span
                        key={`${fact.kind}-${fact.code}`}
                        className="rounded-full border border-white/10 bg-black/15 px-2.5 py-1 text-xs text-gray-200"
                      >
                        {label}
                        {fact.kind === 'additive' && fact.contentPercent != null && (
                          <span className="ml-1 text-gray-400">{fact.contentPercent}%</span>
                        )}
                      </span>
                    );
                  })}
                </div>
              </section>
            )}
            {(filament.property_claims?.length ?? 0) > 0 && (
              <section className="rounded-xl border border-white/10 bg-white/5 p-3 md:p-4">
                <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-white">
                  <Shield className="h-4 w-4 text-sky-300" />
                  {t('filamentFeatures.functionalProperties')}
                </div>
                <div className="flex flex-wrap gap-2">
                  {filament.property_claims?.map((claim) => {
                    const details = [claim.value, claim.standard, claim.rating].filter(Boolean).join(' · ');
                    return (
                      <span
                        key={claim.code}
                        className="rounded-full border border-white/10 bg-black/15 px-2.5 py-1 text-xs text-gray-200"
                      >
                        {t(`filamentFeatures.claims.${claim.code}`, { defaultValue: claim.code.replaceAll('_', ' ') })}
                        {details && <span className="ml-1 text-gray-400">{details}</span>}
                      </span>
                    );
                  })}
                </div>
              </section>
            )}
            {(filament.additional_properties?.length ?? 0) > 0 && (
              <FilamentAdditionalProperties properties={filament.additional_properties ?? []} />
            )}
          </div>
        )}

        <FilamentHandlingDetails filament={filament} className="mb-4 md:mb-6" />

        <FilamentTechnicalProperties properties={filament.technical_properties ?? []} className="mb-4 md:mb-6" />

        <FilamentPackagings packagings={filament.packagings ?? []} className="mb-4 md:mb-6" />

        {user && (
          <div className="mb-4 rounded-xl border border-white/10 bg-white/[0.04] p-3.5">
            <PrinterConfigurationSelect
              options={configurationRecommendation.options}
              selectedKey={configurationRecommendation.selectedKey}
              onChange={configurationRecommendation.select}
              isLoading={configurationRecommendation.isLoadingOptions}
              isError={configurationRecommendation.isOptionsError}
            />
            {configurationRecommendation.isLoadingRecommendation && (
              <p className="mt-2 text-xs text-slate-400">
                {t('filamentDetailPage.loadingPresets')}
              </p>
            )}
            {configurationRecommendation.recommendation
              && configurationRecommendation.printerName && (
              <PresetRecommendationEvidence
                recommendation={configurationRecommendation.recommendation}
                printerName={configurationRecommendation.printerName}
              />
            )}
          </div>
        )}

        {isQrEntry && (
          <div className="mb-4 flex flex-col gap-3 rounded-xl border border-emerald-400/25 bg-emerald-500/10 p-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-start gap-3">
              <Package className="mt-0.5 h-5 w-5 shrink-0 text-emerald-300" />
              <div>
                <p className="font-medium text-white">{t('profilePage.spoolAddModal.scanQrSuccess')}</p>
                {!user && (
                  <p className="mt-1 text-sm text-emerald-100/70">{t('filamentDetailPage.loginRequired')}</p>
                )}
              </div>
            </div>
            <button
              type="button"
              onClick={handleAddScannedSpool}
              className="inline-flex shrink-0 items-center justify-center gap-2 rounded-lg bg-emerald-500 px-4 py-2.5 text-sm font-semibold text-slate-950 transition-colors hover:bg-emerald-400"
            >
              <Plus className="h-4 w-4" />
              {t('profilePage.spoolsAdd')}
            </button>
          </div>
        )}

        {/* Кнопки действий */}
        <div className="flex flex-wrap gap-4">
          {primaryPreset ? (
            !user && !signedOutImport.enabled ? (
              <button
                type="button"
                onClick={openSignIn}
                className="flex-1 rounded-xl bg-purple-600 px-8 py-4 text-lg font-semibold text-white transition-colors hover:bg-purple-700"
                title={t('filamentDetailPage.loginRequired')}
              >
                {t('filamentDetailPage.loginToAdd')}
              </button>
            ) : isOfficialPresetOwn ? (
              <button
                disabled
                className="flex-1 bg-purple-600/50 text-white py-4 px-8 rounded-xl cursor-not-allowed text-lg font-semibold flex items-center justify-center"
              >
                <CheckCircle className="w-6 h-6 mr-2" />
                {t('filamentDetailPage.yourPreset')}
              </button>
            ) : isOfficialPresetSaved ? (
              <button
                disabled
                className="flex-1 bg-green-600/50 text-white py-4 px-8 rounded-xl cursor-not-allowed text-lg font-semibold flex items-center justify-center"
              >
                <CheckCircle className="w-6 h-6 mr-2" />
                {addedPresetLabel}
              </button>
            ) : (
              <button
                onClick={() => primaryPreset && handleSavePreset(primaryPreset.id)}
                disabled={isSavingPreset}
                className="flex-1 bg-gradient-to-r from-purple-600 to-pink-600 hover:from-purple-700 hover:to-pink-700 text-white py-4 px-8 rounded-xl transition-all shadow-lg shadow-purple-500/25 hover:shadow-purple-500/40 text-lg font-semibold disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {primaryPreset ? addPresetLabel(primaryPreset.id) : null}
              </button>
            )
          ) : (
            <button
              disabled
              className="flex-1 bg-gray-600/50 text-white py-4 px-8 rounded-xl cursor-not-allowed text-lg font-semibold"
            >
              {presetsError || isLoadingPresets ? t('filamentDetailPage.addToProfile') : t('filamentDetailPage.noPresets')}
            </button>
          )}
          <ProductQrButton key={filament.id} filament={filament} className="px-6 py-4" />
          {user?.email_verified && (
            <button
              type="button"
              onClick={() => setCorrectionRequestOpen(true)}
              aria-label={t('createFilament.requestCommonEdit')}
              className="inline-flex items-center justify-center gap-2 rounded-xl border border-white/20 bg-white/10 px-5 py-4 text-white transition-all hover:bg-white/20"
            >
              <MessageCircle className="h-5 w-5" />
              <span className="hidden sm:inline">{t('createFilament.requestCommonEdit')}</span>
            </button>
          )}
        </div>

      </div>


      {/* Табы: Пресеты / Отзывы */}
      <div
        id="filament-detail-tabs"
        ref={detailTabsRef}
        className="scroll-mt-24 glass-panel rounded-2xl p-6 border border-white/20 shadow-xl"
      >
        <div className="flex space-x-4 mb-6 border-b border-white/10">
          <button
            onClick={() => setActiveTab('presets')}
            className={`pb-4 px-4 font-semibold transition-colors ${
              activeTab === 'presets'
                ? 'text-purple-400 border-b-2 border-purple-400'
                : 'text-gray-400 hover:text-white'
            }`}
          >
            <Settings className="w-5 h-5 inline mr-2" />
            {t('filamentDetailPage.presetsCount', { count: shownPresetTotal })}
          </button>
          <button
            onClick={() => setActiveTab('reviews')}
            className={`pb-4 px-4 font-semibold transition-colors ${
              activeTab === 'reviews'
                ? 'text-purple-400 border-b-2 border-purple-400'
                : 'text-gray-400 hover:text-white'
            }`}
          >
            <MessageCircle className="w-5 h-5 inline mr-2" />
            {t('filamentDetailPage.reviewsCount', { count: shownCount(ratingStats?.total_reviews) })}
          </button>
        </div>

        {activeTab === 'presets' && (
          <div className="space-y-6">
            {/* Официальный пресет */}
            {isLoadingPresets && (
              <div className="text-center py-8 text-gray-400">{t('filamentDetailPage.loadingPresets')}</div>
            )}

            {presetsError && (
              <QueryErrorState
                compact
                message={t('filamentDetailPage.presetsLoadError')}
                error={presetsError}
                onRetry={() => void (hasMorePresets ? fetchMorePresets() : refetchPresets())}
                isRetrying={isFetchingPresets}
              />
            )}

            {primaryPreset && (
              <div
                onClick={() => primaryPreset && setDetailPreset(primaryPreset as unknown as Preset)}
                className="bg-gradient-to-r from-purple-500/20 to-pink-500/20 rounded-xl border border-purple-500/30 hover:border-purple-400/50 p-6 cursor-pointer transition-all"
                title={t('filamentDetailPage.viewDetails')}
              >
                {/* Три группы равной доли: стрелки остаются посередине, как бы
                    ни назывался пресет, и не переезжают при листании. */}
                <div className="mb-4 flex flex-wrap items-center gap-3">
                  <div className="flex items-center gap-2 flex-1 min-w-0">
                    <h3 className="text-xl font-bold text-white flex items-center">
                      <Settings className="w-5 h-5 mr-2" />
                      {t(
                        primaryKind === 'official'
                          ? 'filamentDetailPage.officialPreset'
                          : primaryKind === 'weighted'
                            ? 'filamentDetailPage.generativePreset'
                            : 'filamentDetailPage.topPreset',
                      )}
                    </h3>
                    <Eye className="w-4 h-4 text-gray-300 shrink-0" />
                  </div>

                  {/* Листается так же, как на карточке в каталоге:
                      официальный, генеративный, лучший от сообщества. */}
                  {!configurationRecommendationResolved && carousel.length > 1 && (
                      <div className="flex items-center gap-1 sm:gap-2 shrink-0">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setActiveCarousel(
                              (carouselIndex - 1 + carousel.length) % carousel.length,
                            );
                          }}
                          className="p-1.5 sm:p-2 rounded-full border border-white/20 text-white hover:bg-white/10 transition-colors"
                          aria-label={t('filamentDetailPage.previousPreset')}
                        >
                          <ChevronLeft className="w-3 h-3 sm:w-4 sm:h-4" />
                        </button>
                        <span className="text-[10px] sm:text-xs text-gray-400 min-w-[40px] text-center">
                          {carouselIndex + 1}/{carousel.length}
                        </span>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setActiveCarousel((carouselIndex + 1) % carousel.length);
                          }}
                          className="p-1.5 sm:p-2 rounded-full border border-white/20 text-white hover:bg-white/10 transition-colors"
                          aria-label={t('filamentDetailPage.nextPreset')}
                        >
                          <ChevronRight className="w-3 h-3 sm:w-4 sm:h-4" />
                        </button>
                      </div>
                  )}

                  <div className="flex w-full min-w-0 flex-wrap items-center justify-start gap-3 sm:w-auto sm:flex-1 sm:flex-nowrap sm:justify-end">
                    <PresetTestedOn printers={primaryPreset.printers} />
                    {/* Только официальный пресет приходит от производителя.
                        Плашка теперь показывает и генеративный, и лучший от
                        сообщества — для них эта подпись была бы неправдой. */}
                    {primaryKind === 'official' && (
                      <span className="text-purple-300 font-semibold">
                        {t('filamentDetailPage.manufacturer')}
                      </span>
                    )}
                    {/* Рейтинг и успешность показанного пресета */}
                    <div className="flex items-center space-x-2">
                      {primaryPreset.rating !== null && primaryPreset.rating !== undefined && (
                        <div className="flex items-center space-x-1" title={t('filamentDetailPage.presetRatingTitle')}>
                          <Star className="w-4 h-4 text-yellow-400 fill-current" />
                          <span className="text-white font-semibold">{primaryPreset.rating.toFixed(1)}</span>
                        </div>
                      )}
                      {primaryPreset.success_rate !== null && primaryPreset.success_rate !== undefined && (
                        <div className="flex items-center space-x-1" title={t('filamentDetailPage.presetSuccessTitle')}>
                          <CheckCircle className="w-4 h-4 text-green-400" />
                          <span className="text-green-400 text-sm font-semibold">{primaryPreset.success_rate.toFixed(1)}%</span>
                        </div>
                      )}
                    </div>
                  </div>
                </div>
                <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-4">
                  <div className="flex items-center space-x-2">
                    <Thermometer className="w-5 h-5 text-red-400" />
                    <div>
                      <div className="text-gray-400 text-sm">{t('filamentDetailPage.nozzle')}</div>
                      <div className="text-white font-semibold">{primaryPreset.extruder_temp}°C</div>
                    </div>
                  </div>
                  <div className="flex items-center space-x-2">
                    <Thermometer className="w-5 h-5 text-red-400" />
                    <div>
                      <div className="text-gray-400 text-sm">{t('filamentDetailPage.bed')}</div>
                      <div className="text-white font-semibold">{primaryPreset.bed_temp}°C</div>
                    </div>
                  </div>
                  {primaryPreset.flow_rate && (
                    <div className="flex items-center space-x-2">
                      <Gauge className="w-5 h-5 text-yellow-400" />
                      <div>
                        <div className="text-gray-400 text-sm">{t('filamentDetailPage.flowRate')}</div>
                        <div className="text-white font-semibold">{primaryPreset.flow_rate}%</div>
                      </div>
                    </div>
                  )}
                  {primaryPreset.fan_speed !== null && (
                    <div className="flex items-center space-x-2">
                      <Fan className="w-5 h-5 text-orange-400" />
                      <div>
                        <div className="text-gray-400 text-sm">{t('filamentDetailPage.fan')}</div>
                        <div className="text-white font-semibold">{primaryPreset.fan_speed}%</div>
                      </div>
                    </div>
                  )}
                  {primaryPreset.retraction_length && (
                    <div className="flex items-center space-x-2">
                      <Wind className="w-5 h-5 text-purple-400" />
                      <div>
                        <div className="text-gray-400 text-sm">{t('filamentDetailPage.retraction')}</div>
                        <div className="text-white font-semibold">{primaryPreset.retraction_length}mm</div>
                      </div>
                    </div>
                  )}
                  {primaryPreset.retraction_speed && (
                    <div className="flex items-center space-x-2">
                      <Gauge className="w-5 h-5 text-indigo-400" />
                      <div>
                        <div className="text-gray-400 text-sm">{t('filamentDetailPage.retractionSpeed')}</div>
                        <div className="text-white font-semibold">{primaryPreset.retraction_speed}mm/s</div>
                      </div>
                    </div>
                  )}
                  {officialSofteningTemperature !== null && (
                    <div className="flex items-center space-x-2">
                      <Flame className="w-5 h-5 text-orange-400" />
                      <div>
                        <div className="text-gray-400 text-sm">{t('filamentDetailPage.softeningTemp')}</div>
                        <div className="text-white font-semibold">{officialSofteningTemperature}°C</div>
                      </div>
                    </div>
                  )}
                  {officialRequiredNozzleHRC !== null && (
                    <div className="flex items-center space-x-2">
                      <Hammer className="w-5 h-5 text-amber-400" />
                      <div>
                        <div className="text-gray-400 text-sm">
                          {t('filamentDetailPage.nozzleHardness')}{' '}
                          <InfoHint text={t('paramHints.nozzleHardness')} />
                        </div>
                        <div className="text-white font-semibold">{officialRequiredNozzleHRC} HRC</div>
                        {isNozzleTooSoft(officialRequiredNozzleHRC, configuredNozzleHrc) && (
                          <p className="mt-1 max-w-xs text-xs text-red-300">
                            {t('nozzleHardness.tooSoft', {
                              required: officialRequiredNozzleHRC,
                              configured: configuredNozzleHrc,
                            })}
                          </p>
                        )}
                      </div>
                    </div>
                  )}
                </div>
                
                {/* Расширенные параметры OrcaSlicer */}
                {hasAdvancedOrcaValues(primaryPreset.orcaslicer_settings) && (
                  <div className="mt-4 pt-4 border-t border-white/10">
                    {/* Без заголовка: раздел отделён линией, а весь список
                        параметров и так открывается по клику на пресет. */}
                    <div className="grid grid-cols-2 md:grid-cols-3 gap-3">
                      {(() => {
                        const s = primaryPreset.orcaslicer_settings;
                        const tLow = getOrcaNumber(s, 'nozzle_temperature_range_low');
                        const tHigh = getOrcaNumber(s, 'nozzle_temperature_range_high');
                        const vol = getOrcaNumber(s, 'filament_max_volumetric_speed');
                        const fanMin = getOrcaNumber(s, 'fan_min_speed');
                        const fanMax = getOrcaNumber(s, 'fan_max_speed');
                        const chamber = getOrcaNumber(s, 'chamber_temperature');
                        return (
                          <>
                            {tLow !== null && tHigh !== null && (
                              <div className="flex items-center space-x-2">
                                <Thermometer className="w-4 h-4 text-orange-400" />
                                <div>
                                  <div className="text-gray-400 text-xs">{t('filamentDetailPage.tempRange')}</div>
                                  <div className="text-white text-sm font-semibold">{tLow}–{tHigh}°C</div>
                                </div>
                              </div>
                            )}
                            {vol !== null && (
                              <div className="flex items-center space-x-2">
                                <Gauge className="w-4 h-4 text-blue-400" />
                                <div>
                                  <div className="text-gray-400 text-xs">{t('filamentDetailPage.volumetricSpeed')}</div>
                                  <div className="text-white text-sm font-semibold">{vol}mm³/s</div>
                                </div>
                              </div>
                            )}
                            {fanMin !== null && fanMax !== null && (
                              <div className="flex items-center space-x-2">
                                <Fan className="w-4 h-4 text-cyan-400" />
                                <div>
                                  <div className="text-gray-400 text-xs">{t('filamentDetailPage.fan')}</div>
                                  <div className="text-white text-sm font-semibold">{fanMin}–{fanMax}%</div>
                                </div>
                              </div>
                            )}
                            {chamber !== null && chamber > 0 && (
                              <div className="flex items-center space-x-2">
                                <Thermometer className="w-4 h-4 text-red-400" />
                                <div>
                                  <div className="text-gray-400 text-xs">{t('filamentDetailPage.chamber')}</div>
                                  <div className="text-white text-sm font-semibold">{chamber}°C</div>
                                </div>
                              </div>
                            )}
                          </>
                        );
                      })()}
                    </div>
                  </div>
                )}
              </div>
            )}

            {/* Пресеты сообщества */}
            {(communityPresets.length > 0 || presetPrinterId !== null) && (
              <div>
                <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
                  <h3 className="text-xl font-bold text-white flex items-center">
                    <Users className="w-5 h-5 mr-2" />
                    {t('filamentDetailPage.communityPresets', {
                      count: Math.max(totalPresets - (primaryPreset ? 1 : 0), 0),
                    })}
                  </h3>
                  <div className="flex flex-wrap items-center gap-2">
                    {(['best', 'new'] as const).map((mode) => (
                      <button
                        key={mode}
                        type="button"
                        onClick={() => setPresetSort(mode)}
                        className={`min-h-9 rounded-lg border px-3 text-sm transition ${
                          presetSort === mode
                            ? 'border-purple-400/50 bg-purple-500/20 text-purple-100'
                            : 'border-white/15 bg-white/5 text-gray-300 hover:bg-white/10'
                        }`}
                      >
                        {t(`filamentDetailPage.sort${mode === 'best' ? 'Best' : 'New'}`)}
                      </button>
                    ))}
                    {myPrinters.length > 0 && (
                      <select
                        aria-label={t('profilePage.printer')}
                        value={presetPrinterId ?? ''}
                        onChange={(event) =>
                          setPresetPrinterId(event.target.value ? Number(event.target.value) : null)
                        }
                        className="min-h-9 rounded-lg border border-white/15 bg-white/5 px-3 text-sm text-gray-200"
                      >
                        <option value="">{t('filamentDetailPage.anyPrinter')}</option>
                        {myPrinters.map((printer) => (
                          <option key={printer.id} value={printer.id}>
                            {printer.name}
                          </option>
                        ))}
                      </select>
                    )}
                  </div>
                </div>
                {presetPrinterId !== null && loadedPresets.length === 0 && !isLoadingPresets && !presetsError && (
                  <p className="py-6 text-center text-gray-400">{t('filamentDetailPage.noPresetsForPrinter')}</p>
                )}
                <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
                  {communityPresets.map((preset) => {
                    const isPresetSaved = savedPresetIds.has(preset.id);
                    const isPresetOwn = user ? preset.user_id === user.id : false;
                    const presetSofteningTemperature = getOrcaNumber(
                      preset.orcaslicer_settings,
                      'temperature_vitrification',
                    );
                    const presetRequiredNozzleHRC =
                      getOrcaNumber(preset.orcaslicer_settings, 'required_nozzle_HRC') ??
                      getOrcaNumber(preset.orcaslicer_settings, 'required_nozzle_hrc');
                    return (
                      <div
                        key={preset.id}
                        onClick={() => setDetailPreset(preset as unknown as Preset)}
                        className="p-4 bg-white/5 rounded-xl border border-white/10 hover:bg-white/10 hover:border-white/20 transition-all cursor-pointer"
                        title={t('filamentDetailPage.viewDetails')}
                      >
                        <div className="flex flex-wrap items-start justify-between gap-3 mb-3">
                          <div className="flex items-center space-x-3 min-w-0 flex-1">
                            {preset.moderation_status === 'approved' && (
                              <CheckCircle className="w-5 h-5 text-green-400" />
                            )}
                            <div className="min-w-0 flex-1">
                              <PresetTitle name={shownText(preset.name).shown} />
                              {preset.description && (
                                <p className="text-gray-400 text-sm">{preset.description}</p>
                              )}
                              <PresetTestedOn printers={preset.printers} className="mt-2" />
                            </div>
                          </div>
                          <div className="ml-4 grid shrink-0 grid-cols-[auto_1.25rem] items-start gap-x-2 text-right">
                            {/* Рейтинг остаётся в верхней строке, а крайняя
                                колонка всегда зарезервирована под синхронизацию. */}
                            {preset.rating !== null && preset.rating !== undefined ? (
                              <div className="flex items-center space-x-2 mb-2" title={t('filamentDetailPage.presetRatingTitle')}>
                                <Star className="w-5 h-5 text-yellow-400 fill-current" />
                                <span className="text-white font-bold">{preset.rating.toFixed(1)}</span>
                              </div>
                            ) : (
                              <div className="mb-2 text-gray-500 text-sm">{t('filamentDetailPage.noRating')}</div>
                            )}
                            <div className="flex justify-end" onClick={(e) => e.stopPropagation()}>
                              {user && <PresetSyncToggle preset={preset} size="sm" />}
                            </div>
                            {/* Успешность пресета */}
                            {preset.success_rate !== null && preset.success_rate !== undefined && (
                              <div className="col-start-1 flex items-center space-x-1 mb-1" title={t('filamentDetailPage.presetSuccessTitle')}>
                                <CheckCircle className="w-4 h-4 text-green-400" />
                                <span className="text-green-400 text-sm font-semibold">{preset.success_rate.toFixed(1)}%</span>
                              </div>
                            )}
                            {/* Использования пресета */}
                            <p className="col-start-1 text-gray-400 text-xs">{preset.usage_count} {t('filamentDetailPage.usages')}</p>
                          </div>
                        </div>
                        
                        {/* Параметры пресета */}
                        <div className="grid grid-cols-2 gap-3 pt-3 border-t border-white/10 mb-3">
                        <div className="flex items-center space-x-2">
                          <Thermometer className="w-4 h-4 text-red-400" />
                          <div>
                            <div className="text-gray-400 text-xs">{t('filamentDetailPage.nozzle')}</div>
                            <div className="text-white text-sm font-semibold">{preset.extruder_temp}°C</div>
                          </div>
                        </div>
                        <div className="flex items-center space-x-2">
                          <Thermometer className="w-4 h-4 text-red-400" />
                          <div>
                            <div className="text-gray-400 text-xs">{t('filamentDetailPage.bed')}</div>
                            <div className="text-white text-sm font-semibold">{preset.bed_temp}°C</div>
                          </div>
                        </div>
                        {preset.flow_rate && (
                          <div className="flex items-center space-x-2">
                            <Gauge className="w-4 h-4 text-yellow-400" />
                            <div>
                              <div className="text-gray-400 text-xs">{t('filamentDetailPage.flowRate')}</div>
                              <div className="text-white text-sm font-semibold">{preset.flow_rate}%</div>
                            </div>
                          </div>
                        )}
                        {preset.fan_speed !== null && (
                          <div className="flex items-center space-x-2">
                            <Fan className="w-4 h-4 text-orange-400" />
                            <div>
                              <div className="text-gray-400 text-xs">{t('filamentDetailPage.fan')}</div>
                              <div className="text-white text-sm font-semibold">{preset.fan_speed}%</div>
                            </div>
                          </div>
                        )}
                        {preset.retraction_length && (
                          <div className="flex items-center space-x-2">
                            <Wind className="w-4 h-4 text-purple-400" />
                            <div>
                              <div className="text-gray-400 text-xs">{t('filamentDetailPage.retraction')}</div>
                              <div className="text-white text-sm font-semibold">{preset.retraction_length}mm</div>
                            </div>
                          </div>
                        )}
                        {preset.retraction_speed && (
                          <div className="flex items-center space-x-2">
                            <Gauge className="w-4 h-4 text-indigo-400" />
                            <div>
                              <div className="text-gray-400 text-xs">{t('filamentDetailPage.retractionSpeed')}</div>
                              <div className="text-white text-sm font-semibold">{preset.retraction_speed}mm/s</div>
                            </div>
                          </div>
                        )}
                        {presetSofteningTemperature !== null && (
                          <div className="flex items-center space-x-2">
                            <Flame className="w-4 h-4 text-orange-400" />
                            <div>
                              <div className="text-gray-400 text-xs">{t('filamentDetailPage.softeningTemp')}</div>
                              <div className="text-white text-sm font-semibold">{presetSofteningTemperature}°C</div>
                            </div>
                          </div>
                        )}
                        {presetRequiredNozzleHRC !== null && (
                          <div className="flex items-center space-x-2">
                            <Hammer className="w-4 h-4 text-amber-400" />
                            <div>
                              <div className="text-gray-400 text-xs">{t('filamentDetailPage.nozzleHardness')}{' '}<InfoHint text={t('paramHints.nozzleHardness')} /></div>
                              <div className="text-white text-sm font-semibold">{presetRequiredNozzleHRC} HRC</div>
                            </div>
                          </div>
                        )}
                        </div>
                      
                      {/* Расширенные параметры OrcaSlicer */}
                      {hasAdvancedOrcaValues(preset.orcaslicer_settings) && (
                        <div className="mt-3 pt-3 border-t border-white/10">
                          <div className="grid grid-cols-2 gap-3">
                            {(() => {
                              const s = preset.orcaslicer_settings;
                              const tLow = getOrcaNumber(s, 'nozzle_temperature_range_low');
                              const tHigh = getOrcaNumber(s, 'nozzle_temperature_range_high');
                              const vol = getOrcaNumber(s, 'filament_max_volumetric_speed');
                              const fanMin = getOrcaNumber(s, 'fan_min_speed');
                              const fanMax = getOrcaNumber(s, 'fan_max_speed');
                              const chamber = getOrcaNumber(s, 'chamber_temperature');
                              return (
                                <>
                                  {tLow !== null && tHigh !== null && (
                                    <div className="flex items-center space-x-2">
                                      <Thermometer className="w-4 h-4 text-orange-400" />
                                      <div>
                                        <div className="text-gray-400 text-xs">{t('filamentDetailPage.tempRange')}</div>
                                        <div className="text-white text-sm font-semibold">{tLow}–{tHigh}°C</div>
                                      </div>
                                    </div>
                                  )}
                                  {vol !== null && (
                                    <div className="flex items-center space-x-2">
                                      <Gauge className="w-4 h-4 text-blue-400" />
                                      <div>
                                        <div className="text-gray-400 text-xs">{t('filamentDetailPage.volumetricSpeed')}</div>
                                        <div className="text-white text-sm font-semibold">{vol}mm³/s</div>
                                      </div>
                                    </div>
                                  )}
                                  {fanMin !== null && fanMax !== null && (
                                    <div className="flex items-center space-x-2">
                                      <Fan className="w-4 h-4 text-cyan-400" />
                                      <div>
                                        <div className="text-gray-400 text-xs">{t('filamentDetailPage.fan')}</div>
                                        <div className="text-white text-sm font-semibold">{fanMin}–{fanMax}%</div>
                                      </div>
                                    </div>
                                  )}
                                  {chamber !== null && chamber > 0 && (
                                    <div className="flex items-center space-x-2">
                                      <Thermometer className="w-4 h-4 text-red-400" />
                                      <div>
                                        <div className="text-gray-400 text-xs">{t('filamentDetailPage.chamber')}</div>
                                        <div className="text-white text-sm font-semibold">{chamber}°C</div>
                                      </div>
                                    </div>
                                  )}
                                </>
                              );
                            })()}
                          </div>
                        </div>
                      )}
                      
                      {/* Кнопка добавления в профиль */}
                      <div className="pt-3 border-t border-white/10">
                        {!user && !signedOutImport.enabled ? (
                          <button
                            type="button"
                            onClick={openSignIn}
                            className="flex w-full items-center justify-center rounded-lg bg-purple-600 px-4 py-2 text-white transition-colors hover:bg-purple-700"
                            title={t('filamentDetailPage.loginRequiredTitle')}
                          >
                            {t('filamentDetailPage.loginToAdd')}
                          </button>
                        ) : isPresetOwn ? (
                          <button
                            disabled
                            className="w-full bg-purple-600/50 text-white py-2 px-4 rounded-lg cursor-not-allowed flex items-center justify-center"
                          >
                            <CheckCircle className="w-5 h-5 mr-2" />
                            {t('filamentDetailPage.yourPreset')}
                          </button>
                        ) : isPresetSaved ? (
                          <button
                            disabled
                            className="w-full bg-green-600/50 text-white py-2 px-4 rounded-lg cursor-not-allowed flex items-center justify-center"
                          >
                            <CheckCircle className="w-5 h-5 mr-2" />
                            {addedPresetLabel}
                          </button>
                        ) : (
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              handleSavePreset(preset.id);
                            }}
                            disabled={isSavingPreset}
                            className="w-full bg-gradient-to-r from-purple-600 to-pink-600 hover:from-purple-700 hover:to-pink-700 text-white py-2 px-4 rounded-lg transition-all disabled:opacity-50 disabled:cursor-not-allowed"
                          >
                            {addPresetLabel(preset.id)}
                          </button>
                        )}
                      </div>
                    </div>
                  );
                  })}
                </div>

                {/* Следующая страница подгружается, пока человек ещё листает. */}
                <div ref={loadMorePresetsRef} aria-hidden className="h-px" />
                {isFetchingMorePresets && (
                  <p className="mt-4 text-center text-sm text-gray-400">
                    {t('filamentDetailPage.loadingMorePresets')}
                  </p>
                )}
                {hasMorePresets && typeof IntersectionObserver === 'undefined' && (
                  <button
                    type="button"
                    onClick={() => void fetchMorePresets()}
                    className="mt-4 w-full rounded-xl border border-purple-400/25 bg-purple-500/10 py-2 text-sm text-purple-100"
                  >
                    {t('filamentDetailPage.showMorePresets')}
                  </button>
                )}
              </div>
            )}
          </div>
        )}

        {activeTab === 'reviews' && (
          <div className="space-y-6">
            {/* Заголовок и кнопка создания отзыва */}
            <div className="flex items-center justify-between">
              <div>
                <h3 className="text-xl font-bold text-white mb-2">
                  {t('filamentDetailPage.userReviews')}
                </h3>
                {ratingStats && ratingStats.total_reviews > 0 && (
                  <div className="flex items-center space-x-4 text-sm text-gray-400">
                    {ratingStats.avg_rating && (
                      <div className="flex items-center space-x-1">
                        <Star className="w-4 h-4 text-yellow-400 fill-current" />
                        <span className="text-white font-semibold">{ratingStats.avg_rating.toFixed(1)}</span>
                        <span>{t('filamentDetailPage.outOf5')}</span>
                      </div>
                    )}
                    {ratingStats.success_rate !== null && (
                      <div className="flex items-center space-x-1">
                        <CheckCircle className="w-4 h-4 text-green-400" />
                        <span>{ratingStats.success_rate.toFixed(1)}% {t('filamentDetailPage.successfulPrints')}</span>
                      </div>
                    )}
                  </div>
                )}
              </div>
              {user && (
                <button
                  onClick={() => {
                    setEditingReview(null);
                    setShowCreateReviewModal(true);
                  }}
                  className="px-6 py-3 bg-purple-600 hover:bg-purple-700 text-white rounded-xl transition-colors font-semibold flex items-center space-x-2"
                >
                  <MessageCircle className="w-5 h-5" />
                  <span>{t('filamentDetailPage.leaveReview')}</span>
                </button>
              )}
            </div>

            {/* Список отзывов */}
            {isLoadingReviews ? (
              <div className="text-center py-12 text-gray-400">{t('filamentDetailPage.loadingReviews')}</div>
            ) : reviewsData && reviewsData.items.length > 0 ? (
              <>
                <div className="space-y-4">
                  {reviewsData.items.map((review) => (
                    <ReviewCard
                      key={review.id}
                      review={review}
                      isOwn={user?.id === review.user_id}
                      onEdit={handleEditReview}
                      onDelete={handleDeleteReview}
                    />
                  ))}
                </div>

                {/* Пагинация */}
                {reviewsData.pages > 1 && (
                  <div className="flex items-center justify-center space-x-2 pt-6">
                    <button
                      onClick={() => setReviewsPage((p) => Math.max(1, p - 1))}
                      disabled={reviewsPage === 1}
                      className="px-4 py-2 bg-white/10 hover:bg-white/20 disabled:opacity-50 disabled:cursor-not-allowed text-white rounded-xl transition-colors"
                    >
                      {t('filamentDetailPage.prev')}
                    </button>
                    <span className="text-gray-300">
                      {t('filamentDetailPage.pageOf', { page: reviewsPage, total: reviewsData.pages })}
                    </span>
                    <button
                      onClick={() => setReviewsPage((p) => Math.min(reviewsData.pages, p + 1))}
                      disabled={reviewsPage >= reviewsData.pages}
                      className="px-4 py-2 bg-white/10 hover:bg-white/20 disabled:opacity-50 disabled:cursor-not-allowed text-white rounded-xl transition-colors"
                    >
                      {t('filamentDetailPage.next')}
                    </button>
                  </div>
                )}
              </>
            ) : reviewsError ? (
              <QueryErrorState
                message={t('filamentDetailPage.reviewsLoadError')}
                error={reviewsError}
                onRetry={() => void refetchReviews()}
                isRetrying={isFetchingReviews}
              />
            ) : (
          <div className="text-center py-12 text-gray-400">
            <MessageCircle className="w-16 h-16 mx-auto mb-4 opacity-50" />
                <p className="text-xl mb-2">{t('filamentDetailPage.noReviews')}</p>
                {user && (
                  <p className="text-sm">
                    {t('filamentDetailPage.beFirstReviewer')}
                  </p>
                )}
          </div>
            )}
          </div>
        )}

        {/* Модальное окно создания/редактирования отзыва */}
        {showCreateReviewModal && (
          <CreateReviewModal
            filamentId={filament.id}
            review={editingReview}
            onClose={() => {
              setShowCreateReviewModal(false);
              setEditingReview(null);
            }}
            onSuccess={() => {
              setReviewsPage(1); // Возвращаемся на первую страницу
              // Явно обновляем отзывы после создания
              refetchReviews();
            }}
          />
        )}

        <ViewPresetModal
          isOpen={detailPreset !== null}
          preset={detailPreset}
          onClose={() => setDetailPreset(null)}
        />

        <ConfirmDeleteModal
          isOpen={deletingReviewId !== null}
          onClose={() => setDeletingReviewId(null)}
          onConfirm={() => {
            if (deletingReviewId !== null) deleteReviewMutation.mutate(deletingReviewId);
            setDeletingReviewId(null);
          }}
          message={t('filamentDetailPage.confirmDeleteReview')}
          isLoading={deleteReviewMutation.isPending}
        />
        {filament && (
          <FilamentCorrectionRequestModal
            filamentId={filament.id}
            isOpen={correctionRequestOpen}
            onClose={() => setCorrectionRequestOpen(false)}
            onSent={() => toast.success(t('createFilament.commonEditRequestSent'))}
          />
        )}
      </div>
      </div>
    </>
  );
};
