/** Страница профиля пользователя */

import { Suspense, useCallback, useState, useMemo, useEffect, useEffectEvent, useRef, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Dropdown } from '../components/Dropdown';
import { SpoolMaterialPicker } from '../components/SpoolMaterialPicker';
import { PresetTestedOn } from '../components/PresetTestedOn';
import { FailedLoadNotice } from '../components/QueryErrorState';
import { useInfiniteQuery, useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useNavigate, useLocation } from 'react-router-dom';
import {
  User,
  Package,
  Settings,
  Calculator,
  Play,
  Star,
  Sparkles,
  XCircle,
  Plus,
  Download,
  Trash2,
  Thermometer,
  Gauge,
  Edit,
  Wind,
  Fan,
  Factory,
  Loader2,
  Eye,
  Clock,
  RotateCcw,
  Cog,
  ChevronDown,
  ChevronUp,
  CheckCircle,
  HelpCircle,
  X,
  BookOpen,
  Zap,
  Shield,
  QrCode,
  Camera,
  Lock,
  BriefcaseBusiness,
  FileText,
  Upload,
  Users, UsersRound, History, FolderPlus, Layers, Bell, BellOff, Nfc } from 'lucide-react';
import { Printer3DIcon } from '../components/icons/Printer3DIcon';
import { FilamentSpoolIcon } from '../components/icons/FilamentSpoolIcon';
import { useAuth } from '../contexts/AuthContext';
import { isDemoSession } from '../demo/demoTransport';
import { useHeaderVisible } from '../hooks/useHeaderVisible';
import { useCurrencyCatalogue } from '../hooks/useCurrencyCatalogue';
import { useUserCurrency } from '../hooks/useUserCurrency';
import { presetsAPI, filamentsAPI, brandsAPI, savedPresetsAPI, filamentReviewsAPI, printerProfilesAPI, printProfilesAPI, authAPI, spoolsAPI, spoolTagsAPI, spoolQrAPI, qrAPI, calculatorAPI, crmAPI, physicalPrintersAPI, achievementsAPI, workshopAPI } from '../api/client';
import { formatNetWeight, singleSpoolWeights } from '../utils/packaging';
import { extractQrShortCode, createQrFrameDecoder } from '../utils/qrScanner';
import {
  EdgeTagStationProvider,
  edgeTagStationErrorText,
  identifyStationTag,
  useEdgeTagStation,
  type StationTagIntake,
} from '../hooks/useEdgeTagStation';
import { ReadSpoolTagButton } from '../components/ReadSpoolTagButton';
import { isWritableTag, spoolTagUris, tagFormatLabel, writeSpoolUri, type EdgeTagRead } from '../utils/edgeTagStation';
import type {
  DecodedSpoolTag,
  UserSpool,
  SpoolState,
  PhysicalPrinter,
  MaterialSlot,
  QrScanResponse,
  SpoolUpdatePayload,
  SpoolCollection,
} from '../api/client';
import type { Filament, Preset } from '../types/api';
import { SpoolIcon } from '../components/icons/SpoolIcon';
import { BlenderSpoolVisual } from '../components/materials/BlenderSpoolVisual';
import { filamentMulticolor } from '../utils/spoolColors';
import { NozzleRequirementBadge } from '../components/NozzleRequirementBadge';
import { translateApiError } from '../utils/translateApiError';
import {
  getSpoolCurrentLocation,
  getSpoolLastLocation,
  spoolSlotPlaces,
  type SpoolSlotPlace,
} from '../utils/spoolLocation';
import { materialSlotLabel, materialSlotShortLabel } from '../utils/materialSlotComparison';
import { currencySymbol, normalizeCurrency, splitTotalPrice } from '../utils/currency';
import { formatImportedPresetTemperature } from '../utils/presetImport';
import { isPluginEmbed, notifyProfileChanged } from '../utils/pluginBridge';
import {
  readUiChoice,
  readUiPreference,
  uiScopeForUser,
  writeUiPreference,
} from '../utils/uiPreferences';
import { downloadBlob, safeDownloadStem } from '../utils/download';
import { formatDecimalInput, formatSpoolGrams, parseDecimalInput } from '../utils/decimalInput';
import { clearIdempotencyAttempt, idempotencyKeyForAttempt } from '../utils/idempotencyAttempt';
import { filamentPublicPath } from '../utils/catalogUrls';
import { calculatorHistoryKeys } from '../utils/calculatorHistoryQueries';
import { mergeSpoolFeedPages, spoolQueryKeys } from '../utils/spoolQueries';
import { spoolViewPreferenceKey } from '../utils/spoolViewPreference';
import { ViewPresetModal } from '../components/ViewPresetModal';
import { ModalOverlay } from '../components/ModalOverlay';
import { QrScanResultModal } from '../components/QrScanResultModal';
import { ConfirmModal } from '../components/ConfirmModal';
import { ConfirmDeleteModal } from '../components/ConfirmDeleteModal';
import { toast } from '../components/Toast';
import { OrcaSettingsView } from '../components/OrcaSettingsView';
import { CreatePrinterRequestModal } from '../components/CreatePrinterRequestModal';
import { SEOHead } from '../components/SEOHead';
import { WorkshopInterestCard } from '../components/WorkshopInterestCard';
import { PrinterLimitCard, PrinterLimitNotice } from '../components/workshop/PrinterLimit';
import { WORKSHOP_OVERVIEW_KEY } from '../components/workshop/workshopQueries';
import { WorkshopWishBox } from '../components/WorkshopWishBox';
import { SpoolImportButton } from '../components/SpoolManagerImportButton';
import { RevenueStrip } from '../components/RevenueStrip';
import { SpoolSpendingStrip } from '../components/SpoolSpendingStrip';
import { SpoolCatalogOffers } from '../components/SpoolCatalogOffers';
import { SpoolImportResolveModal } from '../components/SpoolImportResolveModal';
import { ExportFromOrcaSlicerButton } from '../components/ExportFromOrcaSlicerButton';
import { ExportPrinterProfilesButton } from '../components/ExportPrinterProfilesButton';
import type { ConfigurationPrintProfile } from '../components/PrinterConfigurationRow';
import { PresetSyncToggle } from '../components/PresetSyncToggle';
import {
  ASSIGNMENT_DELIVERY_FEEDBACK_KEY,
  assignmentDeliveryNotice,
  assignMaterialSlot,
} from '../components/presetSlots/assignmentDelivery';
import { AchievementShowcase } from '../components/AchievementShowcase';
import { GuidedEmptyState } from '../components/GuidedEmptyState';
import type { SlotSpoolRequest } from '../components/presetSlots/PresetSlotsPanel';
import { readSlotTagForNewSpool, SlotTagChanged } from '../components/presetSlots/slotTagBinding';
import { ViewModeToggle } from '../components/ViewModeToggle';
import type { ViewMode } from '../components/ViewModeToggle';
import { useStoredUiChoice } from '../hooks/useStoredUiChoice';
import { useStoredViewMode } from '../hooks/useStoredViewMode';
import { SpoolUsageModal } from '../components/SpoolUsageModal';
import { SpoolLabelButton } from '../components/SpoolLabelButton';
import { SpoolTagsButton } from '../components/SpoolTagsButton';
import { SpoolFolderBar } from '../components/SpoolFolderBar';
import { spoolFolderParams, useSpoolFolderFilter } from '../components/spoolFolders';
import { SpoolFolderChips, SpoolFolderPicker } from '../components/SpoolFolderPicker';
import { SpoolGroupList } from '../components/SpoolGroupList';
import {
  StockAlertDefaultControl,
  StockAlertRuleModal,
  type StockAlertTarget,
} from '../components/StockAlertControls';
import { useStockAlertRules, type SpoolAlertState } from '../hooks/useStockAlertRules';
import type {
  AchievementCode,
  AchievementOverview,
  PresetDraftAnalysis,
  PrinterProfile,
  PrintProfile,
} from '../types/api';
import { formatDate, formatDateTime as formatLocalDateTime } from '../utils/formatDate';
import { apiErrorDetail, apiErrorStatus, asApiError } from '../utils/apiErrorDetail';
import { ShownName } from '../components/ShownName';
import { lazyPart } from '../utils/loadPart';

const BrandProfilePage = lazyPart(() => import('./BrandProfilePage').then((module) => ({ default: module.BrandProfilePage })));
const CalculatorPage = lazyPart(() => import('./CalculatorPage').then((module) => ({ default: module.CalculatorPage })));
const CrmWorkspacePage = lazyPart(() => import('./CrmWorkspacePage').then((module) => ({ default: module.CrmWorkspacePage })));
const CreatePresetModal = lazyPart(() => import('../components/CreatePresetModal').then((module) => ({ default: module.CreatePresetModal })));
const CreatePrinterProfileModal = lazyPart(() => import('../components/CreatePrinterProfileModal').then((module) => ({ default: module.CreatePrinterProfileModal })));
const CreatePrintProfileModal = lazyPart(() => import('../components/CreatePrintProfileModal').then((module) => ({ default: module.CreatePrintProfileModal })));
const AddPhysicalPrinterModal = lazyPart(() => import('../components/AddPhysicalPrinterModal').then((module) => ({ default: module.AddPhysicalPrinterModal })));
const MyPrintersList = lazyPart(() => import('../components/MyPrintersList').then((module) => ({ default: module.MyPrintersList })));
const EdgeNodesPanel = lazyPart(() => import('../components/edge/EdgeNodesPanel').then((module) => ({ default: module.EdgeNodesPanel })));
const PresetSlotsPanel = lazyPart(() => import('../components/presetSlots/PresetSlotsPanel').then((module) => ({ default: module.PresetSlotsPanel })));
const SettingsTab = lazyPart(() => import('../components/SettingsTab').then((module) => ({ default: module.SettingsTab })));
const WorkshopPanel = lazyPart(() => import('../components/workshop/WorkshopPanel').then((module) => ({ default: module.WorkshopPanel })));

function ProfilePanelLoading() {
  return <div className="flex min-h-64 items-center justify-center"><Loader2 className="h-8 w-8 animate-spin text-purple-400" /></div>;
}

const CALCULATOR_WORKSPACE_MODES = ['calculator', 'history', 'quotes', 'orders', 'customers'] as const;
type CalculatorWorkspaceMode = (typeof CALCULATOR_WORKSPACE_MODES)[number];

const PRESET_FILTERS = ['all', 'own', 'saved', 'synced', 'drafts'] as const;
type PresetFilter = (typeof PRESET_FILTERS)[number];

const SPOOL_TABS = ['active', 'shelf', 'archived'] as const;
type SpoolTab = (typeof SPOOL_TABS)[number];
const SPOOL_GROUP_MODES = ['flat', 'material'] as const;
const SPOOL_GROUPINGS = ['product', 'brand', 'type'] as const;

const PROFILE_TABS = [
  'dashboard',
  'presets',
  'spools',
  'calculator-pro',
  'workshop',
  'settings',
  'printer-profiles',
] as const;
type ProfileTab = (typeof PROFILE_TABS)[number];
// Reveal the selected tab without scrolling the page or the enclosing webview.
function revealProfileTab(button: HTMLButtonElement | null) {
  const strip = button?.closest<HTMLElement>('[data-profile-tabs]');
  if (!strip || !button) return;
  const reveal = () => {
    const tab = button.getBoundingClientRect();
    const viewport = strip.getBoundingClientRect();
    if (tab.left < viewport.left || tab.right > viewport.right) {
      strip.scrollLeft += (tab.left + tab.right - viewport.left - viewport.right) / 2;
    }
  };
  reveal();
  if (typeof ResizeObserver === 'undefined') return;
  const observer = new ResizeObserver(reveal);
  observer.observe(strip);
  observer.observe(button);
  return () => observer.disconnect();
}

const PROFILE_TAB_LABELS: Record<ProfileTab, string> = {
  dashboard: 'dashboard',
  presets: 'presets',
  spools: 'spools',
  'calculator-pro': 'calculatorPro',
  workshop: 'workshop',
  settings: 'settings',
  'printer-profiles': 'printers',
};

/** Мягкое напоминание: аккаунт работает, но адрес ещё не подтверждён. */
function UnverifiedEmailNotice() {
  const { t } = useTranslation();
  const [state, setState] = useState<'idle' | 'sending' | 'sent'>('idle');

  const resend = async () => {
    setState('sending');
    try {
      await authAPI.resendVerification();
      setState('sent');
    } catch {
      setState('idle');
      toast.error(t('profilePage.emailNotVerifiedResendError'));
    }
  };

  return (
    <div className="flex flex-col gap-2 rounded-xl border border-amber-400/30 bg-amber-400/10 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
      <p className="text-sm text-amber-100">{t('profilePage.emailNotVerified')}</p>
      {state === 'sent' ? (
        <span className="text-sm text-amber-200/80">{t('profilePage.emailNotVerifiedSent')}</span>
      ) : (
        <button
          onClick={resend}
          disabled={state === 'sending'}
          className="shrink-0 rounded-lg border border-amber-300/40 px-3 py-1.5 text-sm text-amber-100 transition-colors hover:bg-amber-400/15 disabled:opacity-50"
        >
          {t('profilePage.emailNotVerifiedResend')}
        </button>
      )}
    </div>
  );
}

function ProfileModeSwitch({
  showBrandCabinet,
  onChange,
}: {
  showBrandCabinet: boolean;
  onChange: (showBrandCabinet: boolean) => void;
}) {
  const { t } = useTranslation();
  const itemClass = 'flex items-center gap-1.5 rounded-md px-3 py-1 text-sm transition-all';
  return (
      <div className="inline-flex rounded-lg border border-white/20 bg-white/10 p-0.5">
        <button
          type="button"
          onClick={() => onChange(false)}
          aria-pressed={!showBrandCabinet}
          className={`${itemClass} ${!showBrandCabinet ? 'bg-purple-600 text-white' : 'text-gray-300 hover:text-white'}`}
        >
          <User className="h-3.5 w-3.5" />
          <span className="hidden sm:inline">{t('profilePage.user')}</span>
          <span className="sm:hidden">{t('profilePage.profile')}</span>
        </button>
        <button
          type="button"
          onClick={() => onChange(true)}
          aria-pressed={showBrandCabinet}
          className={`${itemClass} ${showBrandCabinet ? 'bg-green-600 text-white' : 'text-gray-300 hover:text-white'}`}
        >
          <Factory className="h-3.5 w-3.5" />
          <span className="hidden sm:inline">{t('profilePage.company')}</span>
          <span className="sm:hidden">{t('profilePage.brand')}</span>
        </button>
      </div>
  );
}

export const ProfilePage: React.FC = () => {
  const { user, refreshUser } = useAuth();
  const queryClient = useQueryClient();
  const { t } = useTranslation();
  const isHeaderVisible = useHeaderVisible();
  const [isUploadingAvatar, setIsUploadingAvatar] = useState(false);
  const handleAvatarUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    setIsUploadingAvatar(true);
    try {
      await authAPI.uploadAvatar(file);
      await refreshUser();
      toast.success(t('profilePage.avatarUploadSuccess'));
    } catch (error) {
      toast.error(
        translateApiError(
          t,
          apiErrorDetail(error),
          t('profilePage.avatarUploadError'),
        ),
      );
    } finally {
      setIsUploadingAvatar(false);
    }
  };
  const location = useLocation();
  const pluginEmbedded = isPluginEmbed();
  const dedicatedSpools = pluginEmbedded && location.pathname === '/embed';
  const navigate = useNavigate();
  const profileSearchParams = useMemo(
    () => new URLSearchParams(location.search),
    [location.search],
  );
  const spoolIntakeFilamentId = useMemo(() => {
    const rawId = profileSearchParams.get('filament_id');
    if (profileSearchParams.get('add_spool') !== '1' || !rawId) {
      return null;
    }
    const parsed = Number(rawId);
    return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
  }, [profileSearchParams]);
  const requestedSpoolParam = profileSearchParams.get('spool');
  const [pendingOpenSpoolId, setPendingOpenSpoolId] = useState<number | null>(null);
  const acknowledgeOpenSpool = useCallback(() => setPendingOpenSpoolId(null), [setPendingOpenSpoolId]);
  const spoolIntakeSource = profileSearchParams.get('source') === 'qr' ? 'qr' : 'manual';
  const spoolIntakePlacement = profileSearchParams.get('placement') === 'printer'
    ? 'printer'
    : profileSearchParams.get('placement') === 'shelf'
      ? 'shelf'
      : 'ask';
  const [showBrandCabinet, setShowBrandCabinet] = useState<boolean>(() => {
    if (dedicatedSpools) return false;
    const requested = (location.state as { brandCabinet?: boolean } | null)?.brandCabinet;
    if (typeof requested === 'boolean') return requested;
    return readUiPreference(uiScopeForUser(user?.id), 'brandCabinet') === '1';
  }); // Показывать ли кабинет производителя
  const [isAddBrandFlowActive, setIsAddBrandFlowActive] = useState(false);
  const uiScope = uiScopeForUser(user?.id);
  const profileTabPreferenceKey = pluginEmbedded ? 'plugin.profileTab' : 'profileTab';
  const [userTab, setUserTab] = useState<ProfileTab>(() => {
    if (dedicatedSpools) return 'spools';
    // Deep-link на конкретную вкладку: navigate('/profile', { state: { tab } })
    const requested = profileSearchParams.get('tab')
      ?? (location.state as { tab?: string } | null)?.tab;
    if (PROFILE_TABS.includes(requested as ProfileTab)) {
      return requested as ProfileTab;
    }
    if (pluginEmbedded && location.pathname === '/embed') {
      return 'spools';
    }
    return readUiChoice(uiScopeForUser(user?.id), profileTabPreferenceKey, PROFILE_TABS, 'dashboard');
  });
  const [calculatorWorkspaceMode, setCalculatorWorkspaceMode] = useState<CalculatorWorkspaceMode>(
    () => readUiChoice(
      uiScopeForUser(user?.id),
      'calculatorView',
      CALCULATOR_WORKSPACE_MODES,
      'calculator',
    ),
  );
  const [calculatorEconomicsOpen, setCalculatorEconomicsOpen] = useState(false);
  const [calculatorQuoteProfileOpen, setCalculatorQuoteProfileOpen] = useState(false);
  const [isAddSpoolOpen, setIsAddSpoolOpen] = useState(
    () => profileSearchParams.get('add_spool') === '1' && spoolIntakeFilamentId !== null,
  );
  const [printerAddSpoolState, setPrinterAddSpoolState] = useState<{
    open: boolean;
    slotRequest: SlotSpoolRequest | null;
  }>({ open: false, slotRequest: null });
  const [showHelpModal, setShowHelpModal] = useState(false);
  const [isCreatePresetModalOpen, setIsCreatePresetModalOpen] = useState(false);
  const [resolvingImportId, setResolvingImportId] = useState<number | null>(null);
  const [isViewPresetModalOpen, setIsViewPresetModalOpen] = useState(false);
  const [isCreatePrinterRequestModalOpen, setIsCreatePrinterRequestModalOpen] = useState(false);
  const [editingPreset, setEditingPreset] = useState<Preset | null>(null);
  const [viewingPreset, setViewingPreset] = useState<Preset | null>(null);
  const [deletingPreset, setDeletingPreset] = useState<Preset | null>(null);
  const [selectedPrinterProfile, setSelectedPrinterProfile] = useState<PrinterProfile | null>(null);
  const [selectedPrintProfile, setSelectedPrintProfile] = useState<PrintProfile | null>(null);
  // A one-off chore, so it waits in one line until asked for.
  const [showUnattachedConfigurations, setShowUnattachedConfigurations] = useState(false);
  const [expandedPrinterProfileId, setExpandedPrinterProfileId] = useState<number | null>(null); // ID профиля принтера, для которого показываем профили печати
  const [isCreatePrinterProfileModalOpen, setIsCreatePrinterProfileModalOpen] = useState(false);
  const [isCreatePrintProfileModalOpen, setIsCreatePrintProfileModalOpen] = useState(false);
  const [editingPrinterProfile, setEditingPrinterProfile] = useState<PrinterProfile | null>(null);
  const [editingPrintProfile, setEditingPrintProfile] = useState<PrintProfile | null>(null);
  const [createPrintProfileContext, setCreatePrintProfileContext] = useState<PrinterProfile | null>(null);
  const [presetFilter, setPresetFilter] = useState<PresetFilter>(
    () => readUiChoice(uiScopeForUser(user?.id), 'presetFilter', PRESET_FILTERS, 'all'),
  );
  const [isScanning, setIsScanning] = useState(false);
  const [presetsViewMode, setPresetsViewMode] = useStoredViewMode(
    'profile.presetsView',
    user?.id,
  );
  const needsPresetData = !showBrandCabinet && (userTab === 'dashboard' || userTab === 'presets');
  const needsPrinterProfileData = !showBrandCabinet && (
    userTab === 'dashboard' || userTab === 'printer-profiles' || userTab === 'spools'
  );
  const needsDashboardData = !showBrandCabinet && userTab === 'dashboard';
  const needsSpoolData = !showBrandCabinet && (userTab === 'dashboard' || userTab === 'spools' || isAddSpoolOpen || printerAddSpoolState.open);

  const profileLinkKey = JSON.stringify([location.key, dedicatedSpools, spoolIntakeFilamentId]);
  const [appliedProfileLink, setAppliedProfileLink] = useState<string | null>(null);
  if (appliedProfileLink !== profileLinkKey) {
    setAppliedProfileLink(profileLinkKey);
    const requestedTab = profileSearchParams.get('tab');
    if (dedicatedSpools) {
      setUserTab('spools');
    } else if (PROFILE_TABS.includes(requestedTab as ProfileTab)) {
      setUserTab(requestedTab as ProfileTab);
    }
    const requestedPresetFilter = profileSearchParams.get('preset_filter');
    if (PRESET_FILTERS.includes(requestedPresetFilter as PresetFilter)) {
      setPresetFilter(requestedPresetFilter as PresetFilter);
    }
    if (profileSearchParams.get('add_spool') === '1' && spoolIntakeFilamentId !== null) {
      setIsAddSpoolOpen(true);
    }
    // A scanned personal spool QR deep-links straight to that spool's card.
    const requestedSpoolId = Number(requestedSpoolParam);
    if (requestedSpoolParam !== null && Number.isSafeInteger(requestedSpoolId) && requestedSpoolId > 0) {
      setPendingOpenSpoolId(requestedSpoolId);
      setUserTab('spools');
    }
  }

  useEffect(() => {
    const requestedTab = profileSearchParams.get('tab');
    const requestedPresetFilter = profileSearchParams.get('preset_filter');
    // The deep link has done its job. Left in the address it would win over the
    // remembered tab on every reload and pin the person to one section.
    if (requestedTab !== null || requestedPresetFilter !== null || requestedSpoolParam !== null) {
      const nextParams = new URLSearchParams(profileSearchParams);
      nextParams.delete('tab');
      nextParams.delete('preset_filter');
      nextParams.delete('spool');
      const nextSearch = nextParams.toString();
      navigate(
        `${location.pathname}${nextSearch ? `?${nextSearch}` : ''}${location.hash}`,
        { replace: true },
      );
    }
  }, [profileSearchParams, requestedSpoolParam, navigate, location.pathname, location.hash]);

  useEffect(() => {
    if (dedicatedSpools) return;
    writeUiPreference(uiScope, profileTabPreferenceKey, userTab);
  }, [uiScope, profileTabPreferenceKey, userTab, dedicatedSpools]);

  useEffect(() => {
    writeUiPreference(uiScope, 'calculatorView', calculatorWorkspaceMode);
  }, [uiScope, calculatorWorkspaceMode]);

  useEffect(() => {
    if (dedicatedSpools) return;
    writeUiPreference(uiScope, 'brandCabinet', showBrandCabinet ? '1' : '0');
  }, [uiScope, showBrandCabinet, dedicatedSpools]);

  useEffect(() => {
    writeUiPreference(uiScope, 'presetFilter', presetFilter);
  }, [uiScope, presetFilter]);

  const setAddSpoolOpen = useCallback((open: boolean) => {
    setIsAddSpoolOpen(open);
    if (open || profileSearchParams.get('add_spool') !== '1') {
      return;
    }
    const nextParams = new URLSearchParams(profileSearchParams);
    nextParams.delete('add_spool');
    nextParams.delete('filament_id');
    nextParams.delete('source');
    nextParams.delete('placement');
    const nextSearch = nextParams.toString();
    navigate(`${location.pathname}${nextSearch ? `?${nextSearch}` : ''}`, { replace: true });
  }, [setIsAddSpoolOpen, profileSearchParams, navigate, location.pathname]);
  const workspaceHistoryQuery = useQuery({
    queryKey: calculatorHistoryKeys.summary,
    queryFn: ({ signal }) => calculatorAPI.listHistory({ page: 1, size: 1 }, signal),
    enabled: userTab === 'calculator-pro' && (user?.has_calculator_access ?? false),
  });
  const workspaceSummaryQuery = useQuery({
    queryKey: ['crm', 'summary'],
    queryFn: crmAPI.getSummary,
    enabled: userTab === 'calculator-pro' && (user?.has_calculator_access ?? false),
  });
  const identityLine = useMemo(() => {
    if (!user) return '';
    const displayName = user.full_name || user.username;
    const parts: string[] = [];
    if (user.username && user.username !== displayName) parts.push(`@${user.username}`);
    if (user.role && user.role !== 'user') parts.push(t(`profilePage.role.${user.role}`));
    return parts.join(' · ');
  }, [user, t]);

  const achievementOverviewQuery = useQuery({
    queryKey: ['achievement-overview', user?.id],
    queryFn: achievementsAPI.evaluateMine,
    enabled: !!user?.id,
    staleTime: 60_000,
  });
  const earnedAchievementCodes = useMemo(
    () => new Set((achievementOverviewQuery.data?.achievements ?? []).map(({ code }) => code)),
    [achievementOverviewQuery.data?.achievements],
  );
  const achievementHistoryReady = achievementOverviewQuery.isSuccess;
  const showFirstSpoolGuide = achievementHistoryReady
    && !earnedAchievementCodes.has('spool_collector_1');
  const showFirstProfileGuide = achievementHistoryReady
    && !earnedAchievementCodes.has('first_profile');
  const showFirstPrinterGuide = achievementHistoryReady
    && !earnedAchievementCodes.has('printer_integration_connected');
  const acknowledgeNewAchievements = (codes: AchievementCode[]) => {
    const acknowledged = new Set(codes);
    queryClient.setQueryData<AchievementOverview>(
      ['achievement-overview', user?.id],
      (current) => current
        ? {
            ...current,
            newly_earned: current.newly_earned.filter((code) => !acknowledged.has(code as AchievementCode)),
          }
        : current,
    );
  };

  // Загружаем все пресеты пользователя (активные + черновики)
  const userPresetsQuery = useQuery({
    queryKey: ['user-presets', user?.id],
    queryFn: () => presetsAPI.list({
      active_only: false,
      page: 1,
      size: 100,
      user_id: user?.id,
      is_official: false,
    }),
    enabled: !!user?.id && needsPresetData,
    staleTime: 60_000,
  });
  const userPresetsData = userPresetsQuery.data;

  const { data: draftQueue } = useQuery({
    queryKey: ['preset-draft-queue', user?.id],
    queryFn: () => presetsAPI.getDraftQueue(100),
    enabled: !!user?.id && needsPresetData,
    staleTime: 60_000,
  });

  const draftAnalysisById = useMemo(
    () => new Map((draftQueue?.items ?? []).map((item) => [item.preset_id, item])),
    [draftQueue?.items],
  );

  // Загружаем сохранённые пресеты
  const savedPresetsQuery = useQuery({
    queryKey: ['saved-presets', user?.id],
    queryFn: ({ signal }) => savedPresetsAPI.list(signal),
    enabled: !!user?.id && needsPresetData,
    staleTime: 60_000,
  });
  const savedPresetsData = savedPresetsQuery.data;

  // Загружаем детали сохранённых пресетов
  const savedPresetIds = useMemo(() => {
    if (!savedPresetsData?.items) return [];
    // Сортируем по saved_at (новые первыми) для стабильности
    const sorted = [...savedPresetsData.items].sort((a, b) => {
      const dateA = new Date(a.saved_at).getTime();
      const dateB = new Date(b.saved_at).getTime();
      return dateB - dateA; // Новые первыми
    });
    return sorted.map(sp => sp.preset_id);
  }, [savedPresetsData]);
  
  const savedPresetsDetailsQuery = useQuery({
    queryKey: ['saved-presets-details', savedPresetIds],
    queryFn: async () => {
      // Batch fetch all saved presets in one API call
      const response = await presetsAPI.list({
        ids: savedPresetIds.join(','),
        active_only: false,
        size: 100,
      });
      return response.items || [];
    },
    enabled: needsPresetData && savedPresetIds.length > 0,
    staleTime: 60_000,
  });
  const savedPresetsDetails = savedPresetsDetailsQuery.data;
  const presetQueries = [userPresetsQuery, savedPresetsQuery, savedPresetsDetailsQuery];
  const presetsLoading = presetQueries.some((query) => query.isLoading);
  const presetsFailed = presetQueries.some((query) => query.isError && query.data === undefined);

  const printerProfilesQuery = useQuery({
    queryKey: ['printer-profiles', user?.id],
    queryFn: ({ signal }) => printerProfilesAPI.listAllOwned(user!.id, signal),
    enabled: !!user?.id && needsPrinterProfileData,
    staleTime: 60_000,
  });

  const { data: printerProfilesData, isLoading: isLoadingPrinterProfiles } = printerProfilesQuery;

  const printProfilesQuery = useQuery({
    queryKey: ['print-profiles', user?.id],
    queryFn: ({ signal }) => printProfilesAPI.listAllOwned(user!.id, signal),
    enabled: !!user?.id && needsPrinterProfileData,
    staleTime: 60_000,
  });
  const printProfilesData = printProfilesQuery.data;

  // Объединяем пресеты: созданные пользователем + сохранённые из каталога
  // Исключаем из сохранённых те, которые уже есть в созданных (чтобы не было дублей)
  const allMyPresets = useMemo(() => {
    const created = (userPresetsData?.items || []).map(p => ({ ...p, source: 'own' as const }));
    const createdIds = new Set(created.map(p => p.id));
    const saved = (savedPresetsDetails || [])
      .filter(p => !createdIds.has(p.id)) // Исключаем пресеты, которые уже созданы пользователем
      .map(p => ({ ...p, source: 'saved' as const }));
    return [...created, ...saved];
  }, [userPresetsData, savedPresetsDetails]);

  const syncByPresetId = useMemo(() => {
    const m = new Map<number, boolean>();
    for (const sp of savedPresetsData?.items ?? []) m.set(sp.preset_id, sp.sync !== false);
    return m;
  }, [savedPresetsData]);

  // This is desired state only. Actual state is a separate device-scoped
  // observation returned by /orcaslicer/sync-status.
  const desiredPresetIds = useMemo(() => new Set(
    user?.allow_filament_presets_export === false
      ? []
      : allMyPresets
          .filter((p) => (
            p.active
            && p.filament_id != null
            && syncByPresetId.get(p.id) === true
          ))
          .map(p => p.id),
  ), [allMyPresets, syncByPresetId, user?.allow_filament_presets_export]);

  const filteredPresets = useMemo(() => {
    switch (presetFilter) {
      // Awaiting moderation is a publication stage, not an unfinished preset: it
      // stays in "own" so a working preset does not disappear from where its
      // author expects it.
      case 'own':
        return allMyPresets.filter(p => p.source === 'own' && p.active);
      case 'saved':
        return allMyPresets.filter(p => p.source === 'saved');
      case 'synced':
        return allMyPresets.filter(p => desiredPresetIds.has(p.id));
      case 'drafts':
        return allMyPresets
          .filter(p => p.source === 'own' && !p.active)
          .sort((left, right) => {
            const priority: Record<string, number> = {
              ready: 0,
              almost_ready: 1,
              needs_decision: 2,
              ambiguous: 3,
            };
            const leftState = draftAnalysisById.get(left.id)?.review_state ?? 'ambiguous';
            const rightState = draftAnalysisById.get(right.id)?.review_state ?? 'ambiguous';
            return (priority[leftState] ?? 4) - (priority[rightState] ?? 4);
          });
      default:
        return allMyPresets;
    }
  }, [allMyPresets, desiredPresetIds, draftAnalysisById, presetFilter]);

  const userPresets = filteredPresets;

  const myPrinterProfiles = useMemo(() => printerProfilesData ?? [], [printerProfilesData]);
  const myPrintProfiles = useMemo(() => printProfilesData ?? [], [printProfilesData]);

  // Lookup map для PrintProfile по slug -> name (для отображения вместо slug)
  const printProfileNameBySlug = useMemo(() => {
    const map = new Map<string, string>();
    myPrintProfiles.forEach((profile) => {
      if (profile.slug && profile.name) {
        map.set(profile.slug, profile.name);
      }
    });
    return map;
  }, [myPrintProfiles]);

  // Группируем профили принтера по принтерам (по printer_id)
  const [createPrinterFrom, setCreatePrinterFrom] = useState<PrinterProfile | null>(null);
  const [deletingConfiguration, setDeletingConfiguration] = useState<PrinterProfile | null>(null);
  const deleteConfigurationMutation = useMutation({
    mutationFn: (id: number) => printerProfilesAPI.delete(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['printer-profiles'] });
      queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
      setDeletingConfiguration(null);
    },
  });

  const { data: myPhysicalPrinters } = useQuery({
    queryKey: ['physical-printers'],
    queryFn: ({ signal }) => physicalPrintersAPI.list(signal),
    enabled: !!user?.id && !showBrandCabinet && userTab === 'printer-profiles',
    staleTime: 60_000,
  });

  // Конфигурации, уже закреплённые за реальным принтером: они живут в его
  // карточке, а не в общем списке.
  const linkedPrinterProfileIds = useMemo(() => {
    const linked = new Set<number>();
    (myPhysicalPrinters ?? []).forEach((printer) => {
      printer.printer_profile_ids.forEach((id) => linked.add(id));
    });
    return linked;
  }, [myPhysicalPrinters]);

  const printProfilesByConfiguration = useMemo(() => {
    const grouped = new Map<number, ConfigurationPrintProfile[]>();
    myPrinterProfiles.forEach((configuration) => grouped.set(configuration.id, []));

    myPrintProfiles.forEach((printProfile) => {
      const exactIds = printProfile.printer_profile_ids ?? [];
      if (exactIds.length > 0) {
        exactIds.forEach((configurationId) => {
          const existing = grouped.get(configurationId) ?? [];
          existing.push({ profile: printProfile, exact: true });
          grouped.set(configurationId, existing);
        });
      }
      if (printProfile.configuration_links_resolved) return;

      myPrinterProfiles.forEach((configuration) => {
        if (!configuration.printer_slug) return;
        const compatible =
          printProfile.printer_links?.some(
            (link) => link.printer_slug === configuration.printer_slug,
          ) ||
          printProfile.compatible_printers?.includes(configuration.printer_slug) ||
          printProfile.compatible_printers?.includes(configuration.name);
        if (compatible) {
          const existing = grouped.get(configuration.id) ?? [];
          if (!existing.some((entry) => entry.profile.id === printProfile.id)) {
            existing.push({ profile: printProfile, exact: false });
            grouped.set(configuration.id, existing);
          }
        }
      });
    });

    grouped.forEach((profiles) => {
      profiles.sort((left, right) => left.profile.name.localeCompare(right.profile.name));
    });
    return grouped;
  }, [myPrinterProfiles, myPrintProfiles]);

  const printersWithProfiles = useMemo(() => {
    const printerMap = new Map<number, {
      id: number;
      slug: string | null;
      name: string;
      manufacturer: string | null;
      model: string | null;
      profiles: PrinterProfile[];
    }>();

    // Конфигурации, чью модель не удалось сопоставить с каталогом. Раньше они
    // молча исчезали из списка; это настройки пользователя, и он должен их
    // видеть, чтобы привязать модель вручную.
    const unassigned: PrinterProfile[] = [];

    myPrinterProfiles.forEach((profile) => {
      // Привязанные к принтеру показываются в его карточке выше — здесь остаётся
      // только то, что своего принтера ещё не нашло.
      if (linkedPrinterProfileIds.has(profile.id)) {
        return;
      }
      if (!profile.printer_id) {
        unassigned.push(profile);
        return;
      }

      if (!printerMap.has(profile.printer_id)) {
        // Use the exact canonical Orca identity.  printer_model is only the
        // short catalog model and must not be combined back with manufacturer.
        const displayName = profile.orca_printer_model || profile.printer_name || profile.name;
        
        printerMap.set(profile.printer_id, {
          id: profile.printer_id,
          slug: profile.printer_slug,
          name: displayName,
          manufacturer: profile.printer_manufacturer,
          model: profile.printer_model,
          profiles: [],
        });
      }
      
      printerMap.get(profile.printer_id)!.profiles.push(profile);
    });

    const grouped = Array.from(printerMap.values()).sort((a, b) => {
      // Сортируем сначала по производителю, затем по модели
      const manufacturerA = a.manufacturer || '';
      const manufacturerB = b.manufacturer || '';
      if (manufacturerA !== manufacturerB) {
        return manufacturerA.localeCompare(manufacturerB);
      }
      const modelA = a.model || '';
      const modelB = b.model || '';
      return modelA.localeCompare(modelB);
    });

    if (unassigned.length > 0) {
      grouped.push({
        id: 0,
        slug: null,
        name: t('profilePage.unassignedConfigurations'),
        manufacturer: null,
        model: null,
        profiles: unassigned,
      });
    }
    return grouped;
  }, [myPrinterProfiles, linkedPrinterProfileIds, t]);
  const unattachedConfigurationCount = printersWithProfiles.reduce(
    (sum, group) => sum + group.profiles.length,
    0,
  );

  const [printProfileQualityFilter, setPrintProfileQualityFilter] = useState<string | null>(null);
  const [printProfileNozzleFilter, setPrintProfileNozzleFilter] = useState<string | null>(null);
  const [printProfilePrinterFilter, setPrintProfilePrinterFilter] = useState<string | null>(null);


  const printProfileQualityOptions = useMemo(() => {
    const order = ['superdraft', 'draft', 'standard', 'optimal', 'fine', 'highdetail'];
    const unique = new Set<string>();
    myPrintProfiles.forEach(profile => {
      if (profile.quality_tier) {
        unique.add(profile.quality_tier.toLowerCase());
      }
    });
    const sorted = Array.from(unique);
    sorted.sort((a, b) => {
      const indexA = order.indexOf(a);
      const indexB = order.indexOf(b);
      const safeA = indexA === -1 ? order.length : indexA;
      const safeB = indexB === -1 ? order.length : indexB;
      if (safeA === safeB) {
        return a.localeCompare(b);
      }
      return safeA - safeB;
    });
    return sorted;
  }, [myPrintProfiles]);

  const printProfileNozzleOptions = useMemo(() => {
    const unique = new Set<string>();
    myPrintProfiles.forEach(profile => {
      if (profile.default_nozzle) {
        unique.add(profile.default_nozzle.trim());
      }
    });
    const sorted = Array.from(unique).sort((a, b) => {
      const numA = parseFloat(a);
      const numB = parseFloat(b);
      const isNumA = Number.isFinite(numA);
      const isNumB = Number.isFinite(numB);
      if (isNumA && isNumB) {
        return numA - numB;
      }
      if (isNumA) {
        return -1;
      }
      if (isNumB) {
        return 1;
      }
      return a.localeCompare(b);
    });
    return sorted;
  }, [myPrintProfiles]);

  const printProfilePrinterOptions = useMemo(() => {
    const unique = new Set<string>();
    myPrintProfiles.forEach(profile => {
      profile.printer_links?.forEach(link => {
        if (link.printer_slug) {
          unique.add(link.printer_slug);
        }
      });
    });
    return Array.from(unique).sort();
  }, [myPrintProfiles]);


  if (printerProfilesData && printProfilesData) {
    if (printProfileQualityFilter && !printProfileQualityOptions.includes(printProfileQualityFilter)) {
      setPrintProfileQualityFilter(null);
    }
    if (printProfileNozzleFilter && !printProfileNozzleOptions.includes(printProfileNozzleFilter)) {
      setPrintProfileNozzleFilter(null);
    }
    if (printProfilePrinterFilter && !printProfilePrinterOptions.includes(printProfilePrinterFilter)) {
      setPrintProfilePrinterFilter(null);
    }
  }

  // Загружаем отзывы пользователя
  const userReviewsQuery = useQuery({
    queryKey: ['user-reviews', user?.id],
    queryFn: () => filamentReviewsAPI.getMyReviews({ page: 1, size: 100, active_only: true }),
    enabled: !!user?.id && needsDashboardData,
    staleTime: 60_000,
  });

  const userReviewsData = userReviewsQuery.data;

  // Вычисляем статистику из отзывов
  const reviewsStats = useMemo(() => {
    if (!userReviewsData || userReviewsData.items.length === 0) {
      return {
        successCount: 0,
        avgRating: null,
        totalReviews: 0,
      };
    }

    const reviews = userReviewsData.items;
    const successCount = reviews.filter(r => r.success).length;
    const avgRating = reviews.reduce((sum, r) => sum + r.rating, 0) / reviews.length;

    return {
      successCount,
      avgRating: avgRating.toFixed(1),
      totalReviews: reviews.length,
    };
  }, [userReviewsData]);

  // Загружаем статистику пресетов
  const presetsStatsQuery = useQuery({
    queryKey: ['presets-stats', user?.id],
    queryFn: ({ signal }) => authAPI.getPresetsStats(signal),
    enabled: !!user?.id && needsDashboardData,
    staleTime: 60_000,
  });

  const presetsStats = presetsStatsQuery.data;

  // Мутация для удаления пресета (созданного пользователем)
  const deletePresetMutation = useMutation({
    mutationFn: (id: number) => presetsAPI.delete(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['user-presets'] });
      queryClient.invalidateQueries({ queryKey: ['presets'] });
      queryClient.invalidateQueries({ queryKey: ['filament-presets'] });
      queryClient.invalidateQueries({ queryKey: ['presets-stats'] });
      notifyProfileChanged();
    },
  });

  // Мутация для удаления сохранённого пресета
  const unsavePresetMutation = useMutation({
    mutationFn: (presetId: number) => savedPresetsAPI.unsave(presetId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['saved-presets'] });
      queryClient.invalidateQueries({ queryKey: ['saved-presets-details'] });
      queryClient.invalidateQueries({ queryKey: ['user-presets'] });
      queryClient.invalidateQueries({ queryKey: ['presets-stats'] });
      notifyProfileChanged();
    },
    onError: (error: unknown) => {
      toast.error(translateApiError(t, apiErrorDetail(error), t('profilePage.unsaveError')));
    },
  });

  const handleDeletePreset = (preset: Preset) => {
    setDeletingPreset(preset);
  };

  const confirmDeletePreset = () => {
    if (!deletingPreset) return;
    if (deletingPreset.source === 'saved') {
      unsavePresetMutation.mutate(deletingPreset.id);
    } else {
      deletePresetMutation.mutate(deletingPreset.id);
    }
    setDeletingPreset(null);
  };

  const handleEditPreset = (preset: Preset) => {
    setEditingPreset(preset);
    setIsCreatePresetModalOpen(true);
  };

  const handleViewPreset = (preset: Preset) => {
    setViewingPreset(preset);
    setIsViewPresetModalOpen(true);
  };

  const handleCreatePreset = () => {
    setEditingPreset(null);
    setIsCreatePresetModalOpen(true);
  };

  const handleClosePresetModal = () => {
    setIsCreatePresetModalOpen(false);
    setEditingPreset(null);
  };

  const spoolsQuery = useQuery({
    queryKey: spoolQueryKeys.legacy(user?.id),
    queryFn: ({ signal }) => spoolsAPI.list(signal),
    enabled: !!user?.id && needsSpoolData,
    staleTime: 60_000,
  });
  const { data: spoolsData = [], refetch: refetchSpools } = spoolsQuery;

  const formatDateTime = (value: string) =>
    formatLocalDateTime(value, {
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });

  const handleDownloadPrinterProfile = async (profile: PrinterProfile) => {
    try {
      const blob = await printerProfilesAPI.exportOrcaSlicer(profile.id);
      const base = safeDownloadStem(profile.slug || profile.name, `printer-profile-${profile.id}`);
      downloadBlob(blob, `${base}.orca_printer.json`);
    } catch (error) {
      toast.error(`${t('profilePage.downloadPrinterProfileError')}: ${translateApiError(t, apiErrorDetail(error), t('profilePage.unknownError'))}`);
    }
  };

  const handleDownloadPrintProfile = async (profile: PrintProfile) => {
    try {
      const blob = await printProfilesAPI.exportOrcaSlicer(profile.id);
      const base = safeDownloadStem(profile.slug || profile.name, `print-profile-${profile.id}`);
      downloadBlob(blob, `${base}.orca_process.json`);
    } catch (error) {
      toast.error(`${t('profilePage.downloadPrintProfileError')}: ${translateApiError(t, apiErrorDetail(error), t('profilePage.unknownError'))}`);
    }
  };

  if (!user) {
    return null; // ProtectedRoute должен это обработать
  }

  // Если выбран профиль компании, показываем BrandProfilePage
  if (showBrandCabinet && !dedicatedSpools) {
    return (
      <div>
        <SEOHead title={t('profilePage.company')} allowAI={false} />
        <h1 className="sr-only">{t('profilePage.company')}</h1>
        <div>
          <Suspense fallback={<div className="flex min-h-[50vh] items-center justify-center"><Loader2 className="h-8 w-8 animate-spin text-purple-400" /></div>}>
            <BrandProfilePage
              onBack={() => setShowBrandCabinet(false)}
              initialEditing={Boolean((location.state as { editBrand?: boolean } | null)?.editBrand)}
              initialClaimBrandId={(location.state as { onboardingBrandId?: number } | null)?.onboardingBrandId}
              initialClaimBrandName={(location.state as { onboardingBrandName?: string } | null)?.onboardingBrandName}
              onAddBrandFlowChange={setIsAddBrandFlowActive}
              modeSwitch={
                isAddBrandFlowActive ? undefined : (
                  <ProfileModeSwitch showBrandCabinet onChange={setShowBrandCabinet} />
                )
              }
            />
          </Suspense>
        </div>
      </div>
    );
  }

  const pageTitle = t(`profilePage.tabs.${PROFILE_TAB_LABELS[userTab]}`);

  return (
    <div className="space-y-6 md:space-y-10">
      <SEOHead title={pageTitle} allowAI={false} />
      <h1 className="sr-only">{pageTitle}</h1>
      {user && !user.email_verified && <UnverifiedEmailNotice />}
      {!dedicatedSpools && <div className="space-y-3 md:space-y-4">
        <div className="grid min-w-0 gap-3 min-[1140px]:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] min-[1140px]:items-start min-[1140px]:gap-x-6">
          <div className="flex justify-center min-[1140px]:col-start-2 min-[1140px]:row-start-1">
            <ProfileModeSwitch showBrandCabinet={false} onChange={setShowBrandCabinet} />
          </div>
          {/* Header — компактная строка: аватар + имя·роль + ачивки (без крупного «Мой профиль») */}
          <div className="min-w-0 min-[1140px]:col-start-1 min-[1140px]:row-start-1">
            <div className="flex min-w-0 items-center gap-3">
              <label htmlFor="profile-avatar-upload" className="group/avatar relative w-11 h-11 md:w-14 md:h-14 shrink-0 rounded-xl overflow-hidden cursor-pointer shadow-lg shadow-purple-500/25" title={t('profilePage.avatarUpload')}>
                {user.avatar_url ? (
                  <img src={user.avatar_url} alt={user.full_name || user.username} className="w-full h-full object-cover" />
                ) : (
                  <span className="w-full h-full flex items-center justify-center bg-gradient-to-r from-purple-500 to-pink-500">
                    <User className="w-6 h-6 md:w-7 md:h-7 text-white" />
                  </span>
                )}
                <span className="absolute inset-0 flex items-center justify-center bg-black/45 opacity-0 group-hover/avatar:opacity-100 transition-opacity">
                  {isUploadingAvatar ? <Loader2 className="w-4 h-4 text-white animate-spin" /> : <Camera className="w-4 h-4 text-white" />}
                </span>
              </label>
              <input
                id="profile-avatar-upload"
                type="file"
                accept=".png,.jpg,.jpeg,.bmp,.webp"
                onChange={handleAvatarUpload}
                className="sr-only"
                disabled={isUploadingAvatar}
              />
              <div className="min-w-0 flex-1">
                <p className="text-base md:text-xl font-bold text-white truncate">{user.full_name || user.username}</p>
                {identityLine && (
                  <p className="text-xs md:text-sm text-gray-400 truncate">{identityLine}</p>
                )}
                <div className="mt-2 hidden max-w-full sm:block">
                  <AchievementShowcase
                    overview={achievementOverviewQuery.data}
                    isHeaderVisible={isHeaderVisible}
                    onAcknowledgeNew={acknowledgeNewAchievements}
                  />
                </div>
              </div>
            </div>
            <div className="mt-3 w-full sm:hidden">
              <AchievementShowcase
                overview={achievementOverviewQuery.data}
                isHeaderVisible={isHeaderVisible}
                onAcknowledgeNew={acknowledgeNewAchievements}
              />
            </div>
          </div>
        </div>

        {/* Tabs - горизонтальный скролл на мобильных */}
        <div data-profile-tabs className="overflow-x-auto -mx-4 px-4 md:mx-0 md:px-0 scrollbar-hide">
          <div className="flex justify-start md:justify-center gap-1.5 md:gap-2 mt-3 md:mt-4 min-w-max">
            {([
              { id: 'dashboard' as const, label: t('profilePage.tabs.dashboard'), shortLabel: t('profilePage.tabs.dashboardShort'), icon: Play },
              { id: 'presets' as const, label: t('profilePage.tabs.presets'), shortLabel: t('profilePage.tabs.presetsShort'), icon: Settings },
              { id: 'printer-profiles' as const, label: t('profilePage.tabs.printers'), shortLabel: t('profilePage.tabs.printersShort'), icon: Printer3DIcon },
              { id: 'spools' as const, label: t('profilePage.tabs.spools'), shortLabel: t('profilePage.tabs.spoolsShort'), icon: FilamentSpoolIcon },
              {
                id: 'calculator-pro' as const,
                label: t('profilePage.tabs.calculatorPro'),
                shortLabel: t('profilePage.tabs.calculatorProShort'),
                icon: Calculator,
                premium: true,
              },
              {
                id: 'workshop' as const,
                label: t('profilePage.tabs.workshop'),
                shortLabel: t('profilePage.tabs.workshopShort'),
                icon: Sparkles,
              },
              { id: 'settings' as const, label: t('profilePage.tabs.settings'), shortLabel: t('profilePage.tabs.settingsShort'), icon: Cog },
            ])
              // Account and security settings belong to a real account, not to the sample one.
              .filter((tab) => !isDemoSession() || (tab.id !== 'settings' && tab.id !== 'workshop'))
              .map((tab) => {
              const isPremiumTab = tab.premium === true;
              const hasCalculatorProAccess = user?.has_calculator_access ?? false;
              const isLocked = isPremiumTab && !hasCalculatorProAccess;
              
              return (
                <button
                  key={tab.id}
                  ref={userTab === tab.id ? revealProfileTab : undefined}
                  aria-current={userTab === tab.id ? 'page' : undefined}
                  onClick={() => setUserTab(tab.id)}
                  className={`flex items-center gap-1.5 md:gap-2 px-2.5 md:px-4 py-1.5 md:py-2 rounded-lg transition-all text-xs md:text-sm whitespace-nowrap ${
                    userTab === tab.id
                      ? 'bg-purple-600 text-white'
                      : isLocked
                      ? 'text-gray-400 hover:text-white hover:bg-white/10 active:bg-white/15'
                      : 'text-gray-300 hover:text-white hover:bg-white/10 active:bg-white/15'
                  } ${isLocked ? 'opacity-60' : ''}`}
                  title={isLocked ? t('profilePage.premiumRequired') : undefined}
                >
                  <tab.icon className="w-3.5 h-3.5 md:w-4 md:h-4" />
                  <span className="hidden md:inline">{tab.label}</span>
                  <span className="md:hidden">{tab.shortLabel}</span>
                  {isLocked && <Lock className="w-3 h-3 md:w-3.5 md:h-3.5 ml-1" />}
                </button>
              );
            })}
            <button
              onClick={() => setShowHelpModal(true)}
              className="flex items-center gap-1.5 px-2 md:px-3 py-1.5 md:py-2 rounded-lg transition-all text-xs md:text-sm text-gray-400 hover:text-white hover:bg-white/10 active:bg-white/15"
              title={t('profilePage.help.title')}
            >
              <HelpCircle className="w-3.5 h-3.5 md:w-4 md:h-4" />
              <span className="hidden lg:inline">{t('profilePage.help.button')}</span>
            </button>
          </div>
        </div>
      </div>}

      {/* Dashboard Tab */}
      {user && <PrinterLimitNotice user={user} onUserUpdate={refreshUser} />}
      {userTab === 'dashboard' && (
        <div className="space-y-4 md:space-y-6">
          <SpoolSpendingStrip userId={user?.id} />
          <RevenueStrip userId={user?.id} />
          <FailedLoadNotice
            message={t('profilePage.loadError.dashboard')}
            queries={[userReviewsQuery, presetsStatsQuery, ...presetQueries, spoolsQuery]}
          />
          {/* Stats Cards */}
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 md:gap-6">
            <StatCard
              icon={CheckCircle}
              label={t('profilePage.stats.successfulPrints')}
              value={userReviewsData ? reviewsStats.successCount.toString() : '—'}
              color="from-purple-500/20 to-pink-500/20"
              borderColor="border-purple-500/30"
              iconColor="text-green-400"
            />
            {/* Объединённая плашка для пресетов */}
            <div className="bg-gradient-to-r from-blue-500/20 to-cyan-500/20 p-3 md:p-6 rounded-xl md:rounded-2xl border border-blue-500/30 shadow-xl">
              <div className="flex items-center justify-between">
                <div>
                  <p className="text-gray-300 text-[10px] md:text-sm mb-0.5 md:mb-1">{t('profilePage.stats.presets')}</p>
                  <p className="text-xl md:text-3xl font-bold text-white">
                    {presetsStats ? `${presetsStats.total_presets}/${presetsStats.synced_presets}` : '—'}
                  </p>
                  <p className="text-[10px] md:text-xs text-gray-400 mt-0.5 md:mt-1">
                    <span className="md:hidden">{t('profilePage.stats.totalSyncShort')}</span>
                    <span className="hidden md:inline">{t('profilePage.stats.totalSync')}</span>
                  </p>
                </div>
                <Settings className="w-5 h-5 md:w-8 md:h-8 text-blue-400" />
              </div>
            </div>
            <StatCard
              icon={Star}
              label={t('profilePage.stats.reviewsLeft')}
              value={userReviewsData ? reviewsStats.totalReviews.toString() : '—'}
              color="from-purple-500/20 to-pink-500/20"
              borderColor="border-purple-500/30"
              iconColor="text-purple-400"
            />
            <StatCard
              icon={Star}
              label={t('profilePage.stats.avgRating')}
              value={reviewsStats.avgRating || '—'}
              color="from-yellow-500/20 to-orange-500/20"
              borderColor="border-yellow-500/30"
              iconColor="text-yellow-400"
            />
          </div>

          {/* Recent Activity */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            <RecentPresets presets={userPresets.slice(0, 3)} loaded={!presetsLoading && !presetsFailed} />
            <RecentSpools spools={spoolsData.slice(0, 3)} loaded={spoolsQuery.data !== undefined} onViewAll={() => setUserTab('spools')} />
          </div>
        </div>
      )}

      {/* Presets Tab */}
      {userTab === 'presets' && (
        <div className="space-y-4 md:space-y-6">
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
            <h3 className="text-lg md:text-2xl font-bold text-white">{t('profilePage.filamentProfiles')}</h3>
            <div className="flex items-center gap-2 md:gap-3">
              <ViewModeToggle value={presetsViewMode} onChange={setPresetsViewMode} />
              {typeof window !== 'undefined' && window.filamenthub?.exportFilamentPresets && (
                <ExportFromOrcaSlicerButton />
              )}
              {typeof window !== 'undefined' && window.filamenthub?.scanOrphanedPresets && (
                <button
                  onClick={async () => {
                    if (isScanning) return;
                    setIsScanning(true);
                    try {
                      await window.filamenthub!.scanOrphanedPresets!();
                    } catch (e) {
                      console.error('Orphaned scan error:', e);
                    } finally {
                      setIsScanning(false);
                    }
                  }}
                  disabled={isScanning}
                  className="px-3 py-2 rounded-lg border text-sm font-medium transition-all bg-white/10 border-white/20 text-white hover:bg-white/20 disabled:opacity-50 disabled:cursor-not-allowed"
                  title={t('profilePage.scanOrphanedTitle')}
                >
                  {isScanning ? (
                    <Loader2 className="w-4 h-4 inline mr-1.5 animate-spin" />
                  ) : (
                    <RotateCcw className="w-4 h-4 inline mr-1.5" />
                  )}
                  <span className="hidden sm:inline">{t('profilePage.scanOrphaned')}</span>
                </button>
              )}
              <button
                onClick={handleCreatePreset}
                className="flex-1 sm:flex-none bg-gradient-to-r from-purple-600 to-pink-600 hover:from-purple-700 hover:to-pink-700 active:from-purple-800 active:to-pink-800 text-white px-3 md:px-4 py-2 rounded-lg md:rounded-xl transition-all shadow-lg shadow-purple-500/25 text-sm md:text-base"
              >
                <Plus className="w-4 h-4 inline mr-1.5 md:mr-2" />
                <span className="hidden sm:inline">{t('profilePage.newPreset')}</span>
                <span className="sm:hidden">{t('profilePage.add')}</span>
              </button>
            </div>
          </div>

          <FailedLoadNotice message={t('profilePage.loadError.presets')} queries={presetQueries} />

          {/* Filter chips */}
          {allMyPresets.length > 0 && (
            <div className="flex flex-wrap gap-2">
              {([
                { key: 'all' as const, label: t('profilePage.presetFilterAll'), count: allMyPresets.length },
                { key: 'own' as const, label: t('profilePage.presetFilterOwn'), count: allMyPresets.filter(p => p.source === 'own' && p.active).length },
                { key: 'saved' as const, label: t('profilePage.presetFilterSaved'), count: allMyPresets.filter(p => p.source === 'saved').length },
                { key: 'synced' as const, label: t('presetSync.desiredFilter'), count: desiredPresetIds.size },
                { key: 'drafts' as const, label: t('profilePage.presetFilterDrafts'), count: allMyPresets.filter(p => p.source === 'own' && !p.active).length },
              ]).filter(f => f.key === 'all' || f.count > 0).map(f => (
                <button
                  key={f.key}
                  onClick={() => setPresetFilter(f.key)}
                  className={`px-3 py-1.5 rounded-lg text-sm transition-all ${
                    presetFilter === f.key
                      ? 'bg-purple-600 text-white shadow-lg shadow-purple-500/25'
                      : 'bg-white/5 text-gray-400 hover:bg-white/10 hover:text-white border border-white/10'
                  }`}
                >
                  {f.label}
                  <span className={`ml-1.5 text-xs ${presetFilter === f.key ? 'text-purple-200' : 'text-gray-500'}`}>
                    {f.count}
                  </span>
                </button>
              ))}
            </div>
          )}

          {presetFilter === 'drafts' && draftQueue && draftQueue.total > 0 && (
            <div className="flex flex-col gap-2 rounded-xl border border-cyan-300/20 bg-cyan-400/[0.08] px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <p className="text-sm font-semibold text-white">
                  {t('profilePage.draftQueueTitle', { count: draftQueue.total })}
                </p>
                <p className="mt-0.5 text-xs text-gray-300">
                  {t('profilePage.draftQueueSummary', {
                    ready: draftQueue.ready + draftQueue.almost_ready,
                    review: draftQueue.needs_decision + draftQueue.ambiguous,
                  })}
                </p>
              </div>
              <span className="text-xs text-cyan-100">
                {t('profilePage.draftQueueHint')}
              </span>
            </div>
          )}

          <div className={presetsViewMode === 'grid' ? 'grid grid-cols-1 lg:grid-cols-2 gap-4 md:gap-6' : 'space-y-2'}>
            {userPresets.map((preset) => (
              <PresetCard
                key={preset.id}
                viewMode={presetsViewMode}
                preset={preset}
                onEdit={handleEditPreset}
                onView={handleViewPreset}
                onDelete={handleDeletePreset}
                draftAnalysis={draftAnalysisById.get(preset.id)}
              />
            ))}
          </div>

          {presetsLoading && userPresets.length === 0 && <ProfileSectionLoader />}
          {userPresets.length === 0 && !presetsLoading && !presetsFailed && (
            showFirstProfileGuide && allMyPresets.length === 0 ? (
              <GuidedEmptyState
                icon={<Settings className="h-5 w-5" />}
                eyebrow={t('profilePage.newcomer.presets.eyebrow')}
                title={t('profilePage.newcomer.presets.title')}
                description={t('profilePage.newcomer.presets.description')}
                actionLabel={t('profilePage.newPreset')}
                onAction={handleCreatePreset}
                guideLabel={t('profilePage.newcomer.howTo')}
                guideTo="/wiki/articles/orca-preset-guide?start=1&journey=user%3Aslicer&returnTo=%2Fprofile%3Ftab%3Dpresets"
              />
            ) : (
              <div className="text-center py-8 md:py-12">
                <Settings className="w-12 h-12 md:w-16 md:h-16 text-gray-400 mx-auto mb-3 md:mb-4" />
                <p className="text-gray-400 text-base md:text-xl">
                  <span className="md:hidden">{t('profilePage.noPresetsShort')}</span>
                  <span className="hidden md:inline">{t('profilePage.noPresetsLong')}</span>
                </p>
              </div>
            )
          )}
        </div>
      )}

      {/* Spools Tab */}
      {userTab === 'spools' && (
        <SpoolsTab
          spools={spoolsData}
          printerProfiles={myPrinterProfiles.map((profile) => ({ id: profile.id, name: profile.name }))}
          onRefetch={refetchSpools}
          showNewcomerGuide={showFirstSpoolGuide}
          isAddOpen={isAddSpoolOpen}
          setIsAddOpen={setAddSpoolOpen}
          initialFilamentId={spoolIntakeFilamentId}
          initialSource={spoolIntakeSource}
          initialPlacement={spoolIntakePlacement}
          openSpoolId={pendingOpenSpoolId}
          onOpenSpoolHandled={acknowledgeOpenSpool}
          onResolveImport={(draftId) => {
            const draft = userPresets.find((preset) => preset.id === draftId);
            if (draft) {
              handleEditPreset(draft);
            } else {
              toast.error(t('profilePage.spoolManagerImport.draftNotReady'));
              queryClient.invalidateQueries({ queryKey: ['user-presets'] });
            }
          }}
          onResolveCompatImport={setResolvingImportId}
        />
      )}

      {/* Print Calculator Tab */}
      {userTab === 'calculator-pro' && (
        <div className="space-y-4">
          <section className="relative mx-auto max-w-7xl overflow-hidden rounded-[1.65rem] border border-white/10 bg-slate-950/70 shadow-xl shadow-black/25 backdrop-blur-xl">
            <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_0%_0%,rgba(34,211,238,0.16),transparent_30%),radial-gradient(circle_at_100%_0%,rgba(245,158,11,0.1),transparent_26%)]" />
            <div className="relative p-3.5 md:p-4">
              <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
                <div className="flex min-w-0 items-center gap-3">
                  <span className="shrink-0 rounded-full border border-cyan-400/25 bg-cyan-400/10 px-2.5 py-1 text-[10px] font-semibold uppercase tracking-[0.2em] text-cyan-200">
                    {t('profilePage.calculator.proBadge')}
                  </span>
                  <h2 className="truncate text-base font-semibold text-white md:text-lg">{t('crmWorkspace.workspaceTitle')}</h2>
                </div>

                {calculatorWorkspaceMode === 'calculator' && (
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      onClick={() => {
                        setCalculatorEconomicsOpen((open) => {
                          if (!open) setCalculatorQuoteProfileOpen(false);
                          return !open;
                        });
                      }}
                      aria-expanded={calculatorEconomicsOpen}
                      className={`inline-flex items-center gap-2 rounded-xl border px-3 py-2 text-xs font-medium transition ${calculatorEconomicsOpen ? 'border-cyan-400/30 bg-cyan-400/15 text-cyan-50' : 'border-white/10 bg-white/5 text-slate-300 hover:bg-white/10 hover:text-white'}`}
                    >
                      <Settings className="h-3.5 w-3.5" />
                      {t('profilePage.calculator.staticEconomicsTitle')}
                      <ChevronDown className={`h-3.5 w-3.5 transition-transform ${calculatorEconomicsOpen ? 'rotate-180' : ''}`} />
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setCalculatorQuoteProfileOpen((open) => {
                          if (!open) setCalculatorEconomicsOpen(false);
                          return !open;
                        });
                      }}
                      aria-expanded={calculatorQuoteProfileOpen}
                      className={`inline-flex items-center gap-2 rounded-xl border px-3 py-2 text-xs font-medium transition ${calculatorQuoteProfileOpen ? 'border-cyan-400/30 bg-cyan-400/15 text-cyan-50' : 'border-white/10 bg-white/5 text-slate-300 hover:bg-white/10 hover:text-white'}`}
                    >
                      <FileText className="h-3.5 w-3.5" />
                      {t('profilePage.calculator.quoteProfileTitle')}
                      <ChevronDown className={`h-3.5 w-3.5 transition-transform ${calculatorQuoteProfileOpen ? 'rotate-180' : ''}`} />
                    </button>
                  </div>
                )}
              </div>

              <div className="mt-3 flex flex-col gap-3 border-t border-white/10 pt-3 xl:flex-row xl:items-center xl:justify-between">
                <div className="min-w-0 overflow-x-auto scrollbar-hide" role="tablist" aria-label={t('crmWorkspace.workspaceTitle')}>
                  <div className="flex min-w-max gap-1">
                    {([
                      { id: 'calculator' as const, label: t('profilePage.calculator.tabs.calculator'), icon: Calculator },
                      { id: 'history' as const, label: t('profilePage.calculator.tabs.history'), icon: Clock },
                      { id: 'quotes' as const, label: t('crmWorkspace.tabs.quotesShort'), icon: FileText },
                      { id: 'orders' as const, label: t('crmWorkspace.tabs.orders'), icon: BriefcaseBusiness },
                      { id: 'customers' as const, label: t('crmWorkspace.tabs.customers'), icon: UsersRound },
                    ]).map((item) => (
                      <button
                        key={item.id}
                        type="button"
                        role="tab"
                        aria-selected={calculatorWorkspaceMode === item.id}
                        onClick={() => setCalculatorWorkspaceMode(item.id)}
                        className={`inline-flex items-center gap-2 rounded-xl px-3 py-2 text-xs font-semibold transition md:text-sm ${calculatorWorkspaceMode === item.id ? 'bg-cyan-500 text-slate-950 shadow-md shadow-cyan-500/20' : 'text-slate-300 hover:bg-white/10 hover:text-white'}`}
                      >
                        <item.icon className="h-4 w-4" />
                        {item.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-slate-400">
                  <span><strong className="mr-1 font-semibold tabular-nums text-white">{workspaceHistoryQuery.data?.total ?? '—'}</strong>{t('profilePage.calculator.workspaceSavedEstimates')}</span>
                  <span><strong className="mr-1 font-semibold tabular-nums text-white">{workspaceSummaryQuery.data ? workspaceSummaryQuery.data.quotes_draft + workspaceSummaryQuery.data.quotes_sent : '—'}</strong>{t('crmWorkspace.metrics.awaiting')}</span>
                  <span><strong className="mr-1 font-semibold tabular-nums text-white">{workspaceSummaryQuery.data?.orders_active ?? '—'}</strong>{t('crmWorkspace.metrics.activeOrders')}</span>
                </div>
              </div>
            </div>
          </section>

          {calculatorWorkspaceMode === 'calculator' || calculatorWorkspaceMode === 'history' ? (
            <div className="mx-auto max-w-7xl">
              <Suspense fallback={<ProfilePanelLoading />}>
                <CalculatorPage
                  embedded
                  activeTab={calculatorWorkspaceMode}
                  onActiveTabChange={setCalculatorWorkspaceMode}
                  staticSettingsOpen={calculatorEconomicsOpen}
                  quoteProfileOpen={calculatorQuoteProfileOpen}
                  onStaticSettingsOpenChange={setCalculatorEconomicsOpen}
                  onQuoteProfileOpenChange={setCalculatorQuoteProfileOpen}
                />
              </Suspense>
            </div>
          ) : (
            <div className="mx-auto max-w-7xl">
              <Suspense fallback={<ProfilePanelLoading />}>
                <CrmWorkspacePage
                  embedded
                  activeTab={calculatorWorkspaceMode}
                  onActiveTabChange={setCalculatorWorkspaceMode}
                  onNewCalculation={() => setCalculatorWorkspaceMode('calculator')}
                />
              </Suspense>
            </div>
          )}
        </div>
      )}

      {/* Printer Profiles Tab */}
      {userTab === 'printer-profiles' && (
        <div className="space-y-8">
      {deletingConfiguration && (
        <ConfirmModal
          isOpen
          onClose={() => setDeletingConfiguration(null)}
          onConfirm={() => deleteConfigurationMutation.mutate(deletingConfiguration.id)}
          isLoading={deleteConfigurationMutation.isPending}
          variant="danger"
          title={t('profilePage.deleteConfiguration')}
          message={t('profilePage.deleteConfigurationMessage', { name: deletingConfiguration.name })}
          confirmText={t('profilePage.delete')}
          cancelText={t('common.cancel')}
        />
      )}

          {createPrinterFrom && (
            <Suspense fallback={null}>
              <AddPhysicalPrinterModal
                isOpen
                onClose={() => setCreatePrinterFrom(null)}
                initialName={createPrinterFrom.name}
                initialPrinterId={createPrinterFrom.printer_id}
                initialProfileIds={[createPrinterFrom.id]}
              />
            </Suspense>
          )}

          <Suspense fallback={<ProfilePanelLoading />}>
            <MyPrintersList
              printerProfiles={myPrinterProfiles}
              printProfilesByConfiguration={printProfilesByConfiguration}
              currentUserId={user?.id ?? null}
              showNewcomerGuide={showFirstPrinterGuide}
              onOpenAddSpool={(slotRequest) =>
                setPrinterAddSpoolState({ open: true, slotRequest: slotRequest ?? null })
              }
              onEditConfiguration={(profile) => {
                setEditingPrinterProfile(profile);
                setIsCreatePrinterProfileModalOpen(true);
              }}
              onViewConfiguration={setSelectedPrinterProfile}
              onViewPrintProfile={setSelectedPrintProfile}
              onEditPrintProfile={(printProfile, configuration) => {
                setEditingPrintProfile(printProfile);
                setCreatePrintProfileContext(configuration);
                setIsCreatePrintProfileModalOpen(true);
              }}
              onCreatePrintProfile={(configuration) => {
                setEditingPrintProfile(null);
                setCreatePrintProfileContext(configuration);
                setIsCreatePrintProfileModalOpen(true);
              }}
              onDownloadPrintProfile={(profile) => void handleDownloadPrintProfile(profile)}
            />
          </Suspense>

          {printerAddSpoolState.open && (
            <ModalOverlay onClose={() => setPrinterAddSpoolState({ open: false, slotRequest: null })}>
              <div className="w-full max-w-2xl">
                <SpoolForm
                  mode="create"
                  shelfSpools={spoolsData}
                  initialSlot={printerAddSpoolState.slotRequest}
                  onSaved={() => {
                    setPrinterAddSpoolState({ open: false, slotRequest: null });
                    refetchSpools();
                    void queryClient.invalidateQueries({ queryKey: ['spools'] });
                    void queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
                    void queryClient.invalidateQueries({ queryKey: ['physical-printer-detail'] });
                    void queryClient.invalidateQueries({ queryKey: ['achievement-overview'] });
                  }}
                  onCancel={() => setPrinterAddSpoolState({ open: false, slotRequest: null })}
                />
              </div>
            </ModalOverlay>
          )}

          <Suspense fallback={<ProfilePanelLoading />}>
            <EdgeNodesPanel />
          </Suspense>

          <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
            <div className="min-w-0 flex-1 basis-56">
              <h2 className="text-sm text-white">
                {t('profilePage.orcaProfilesHeading')}
                <span className="ml-2 font-mono tabular-nums text-white/45">{printerProfilesData ? unattachedConfigurationCount : '—'}</span>
              </h2>
              <p className="text-xs text-white/45">{t('profilePage.orcaProfilesDescription')}</p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {/* Кнопка экспорта из OrcaSlicer */}
              <ExportPrinterProfilesButton />
              <button
                type="button"
                className="inline-flex h-8 items-center gap-1.5 rounded-lg px-3 text-xs text-white/65 transition-colors hover:bg-white/10 hover:text-white"
                onClick={() => {
                  setEditingPrinterProfile(null);
                  setIsCreatePrinterProfileModalOpen(true);
                }}
                title={t('profilePage.createPrinterProfile')}
              >
                <Plus className="h-4 w-4" />
                {t('profilePage.addProfile')}
              </button>
              {unattachedConfigurationCount > 0 && (
                <button
                  type="button"
                  aria-expanded={showUnattachedConfigurations}
                  onClick={() => setShowUnattachedConfigurations((current) => !current)}
                  className="h-8 rounded-lg border border-white/15 px-3 text-xs font-medium text-white transition-colors hover:bg-white/10"
                >
                  {t(showUnattachedConfigurations ? 'profilePage.hideUnattached' : 'profilePage.showUnattached')}
                </button>
              )}
            </div>
          </div>

          <FailedLoadNotice
            message={t('profilePage.loadError.printerProfiles')}
            queries={[printerProfilesQuery, printProfilesQuery]}
          />

          {isLoadingPrinterProfiles ? (
            <ProfileSectionLoader />
          ) : printersWithProfiles.length > 0 && showUnattachedConfigurations ? (
            <div className="grid gap-6 md:grid-cols-2 lg:grid-cols-3">
              {printersWithProfiles.map((printer) => {
                
                return (
                  <div key={printer.id} className="glass-panel border border-white/15 rounded-2xl p-6 shadow-xl">
                    {/* Заголовок принтера */}
                    <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-2 mb-4">
                      <div className="min-w-full sm:min-w-0 sm:flex-1">
                        <div className="flex items-center gap-3 mb-2">
                          <Printer3DIcon className="w-6 h-6 text-purple-400 flex-shrink-0" />
                          <div>
                            {printer.manufacturer && (
                              <p className="text-xs text-gray-400">{printer.manufacturer}</p>
                            )}
                            <h3 className="text-lg font-semibold text-white">{printer.name}</h3>
                          </div>
                        </div>
                        {printer.id === 0 && (
                          <p className="text-xs text-amber-200/80">{t('profilePage.noModelHint')}</p>
                        )}
                      </div>
                      {printer.id !== 0 && (
                        <div className="flex-shrink-0">
                          <StatusBadge
                            label={t('profilePage.profilesCount', { count: printer.profiles.length })}
                            variant="accent"
                          />
                        </div>
                      )}
                    </div>

                    {/* Профили принтера */}
                    <div className="space-y-2 mt-4 pt-4 border-t border-white/10">
                      {printer.profiles.map((profile) => {
                          // Фильтруем профили печати для этого профиля принтера
                          const printProfilesForPrinterProfile = (
                            printProfilesByConfiguration.get(profile.id) ?? []
                          ).map((entry) => entry.profile);

                          const isProfileExpanded = expandedPrinterProfileId === profile.id;
                          // Полный профиль для редактирования (карточка из printer.profiles
                          // может быть облегчённой — модалке нужен полный объект).
                          const fullPrinterProfile = myPrinterProfiles.find((p) => p.id === profile.id);

                          return (
                            <div key={profile.id} className="bg-white/5 rounded-xl border border-white/10 p-3">
                              {/* Заголовок профиля принтера */}
                              <div className="mb-2">
                                <div className="flex items-start gap-2">
                                  <Settings className="mt-0.5 w-4 h-4 text-blue-400 flex-shrink-0" />
                                  <h4 className="min-w-0 flex-1 text-sm font-semibold text-white break-words">{profile.name}</h4>
                                </div>
                                {profile.nozzle_diameters && profile.nozzle_diameters.length > 0 && (
                                  <p className="text-xs text-gray-400 ml-6">
                                    {t('profilePage.nozzles')}: {profile.nozzle_diameters.join(', ')} {t('profilePage.mm')}
                                  </p>
                                )}
                                <div className="mt-2 ml-6 flex flex-wrap items-center gap-2">
                                  {printProfilesForPrinterProfile.length > 0 && (
                                    <StatusBadge label={t('profilePage.printProfilesCount', { count: printProfilesForPrinterProfile.length })} variant="accent" />
                                  )}
                                  {fullPrinterProfile && (
                                    <button
                                      type="button"
                                      onClick={() => setDeletingConfiguration(fullPrinterProfile)}
                                      className="p-1.5 bg-white/10 hover:bg-rose-500/20 rounded-lg text-rose-300 transition-all"
                                      title={t('profilePage.deleteConfiguration')}
                                    >
                                      <Trash2 className="w-4 h-4" />
                                    </button>
                                  )}
                                  {fullPrinterProfile && (
                                    <button
                                      type="button"
                                      onClick={() => setCreatePrinterFrom(fullPrinterProfile)}
                                      className="p-1.5 bg-white/10 hover:bg-white/20 rounded-lg text-white transition-all"
                                      title={t('profilePage.createPrinterFromConfig')}
                                    >
                                      <Printer3DIcon className="w-4 h-4" />
                                    </button>
                                  )}
                                  {fullPrinterProfile && (
                                    <button
                                      type="button"
                                      onClick={() => {
                                        setEditingPrinterProfile(fullPrinterProfile);
                                        setIsCreatePrinterProfileModalOpen(true);
                                      }}
                                      className="p-1.5 bg-white/10 hover:bg-white/20 rounded-lg text-white transition-all"
                                      title={t('profilePage.edit')}
                                    >
                                      <Edit className="w-4 h-4" />
                                    </button>
                                  )}
                                </div>
                              </div>
                              
                              {/* Кнопка раскрытия деталей */}
                              <button
                                type="button"
                                onClick={() => setExpandedPrinterProfileId(isProfileExpanded ? null : profile.id)}
                                className="w-full mt-2 px-3 py-1.5 rounded-lg border border-white/20 text-xs text-gray-400 hover:text-white hover:bg-white/10 transition-all flex items-center justify-center gap-2"
                              >
                                {isProfileExpanded ? (
                                  <>
                                    <ChevronUp className="w-3 h-3" />
                                    {t('profilePage.hideDetails')}
                                  </>
                                ) : (
                                  <>
                                    <ChevronDown className="w-3 h-3" />
                                    {t('profilePage.showDetails')}
                                  </>
                                )}
                              </button>

                              {/* Детали профиля принтера и профили печати */}
                              {isProfileExpanded && (
                                <div className="mt-3 pt-3 space-y-3 border-t border-white/10 px-2">
                                  {/* Краткая информация о профиле принтера */}
                                  <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3 text-xs">
                                    <div>
                                      <span className="text-gray-400">{t('profilePage.updated')}:</span>{' '}
                                      <span className="text-white">{formatDateTime(profile.updated_at)}</span>
                                    </div>
                                    {profile.default_print_profile_slug && (
                                      <div>
                                        <span className="text-gray-400">Default Profile:</span>{' '}
                                        <span className="text-white" title={profile.default_print_profile_slug}>
                                          {printProfileNameBySlug.get(profile.default_print_profile_slug) || profile.default_print_profile_slug}
                                        </span>
                                      </div>
                                    )}
                                    {typeof profile.printable_height_mm === 'number' && (
                                      <div>
                                        <span className="text-gray-400">{t('profilePage.height')}:</span>{' '}
                                        <span className="text-white">{profile.printable_height_mm.toFixed(0)} {t('profilePage.mm')}</span>
                                      </div>
                                    )}
                                  </div>

                                  {/* Кнопки действий профиля принтера */}
                                  <div className="flex flex-wrap gap-2">
                                    <button
                                      type="button"
                                      onClick={() => setSelectedPrinterProfile(profile)}
                                      className="px-3 py-1.5 rounded-lg border border-white/20 text-xs text-white/90 hover:bg-white/10 transition-all flex items-center gap-1.5"
                                    >
                                      <Eye className="w-3 h-3" />
                                      {t('profilePage.view')}
                                    </button>
                                    <button
                                      type="button"
                                      onClick={() => handleDownloadPrinterProfile(profile)}
                                      className="px-3 py-1.5 rounded-lg border border-white/20 text-xs text-white/90 hover:bg-white/10 transition-all flex items-center gap-1.5"
                                    >
                                      <Download className="w-3 h-3" />
                                      {t('profilePage.downloadJson')}
                                    </button>
                                  </div>

                                  {/* Профили печати для этого профиля принтера */}
                                  {printProfilesForPrinterProfile.length > 0 && (
                                    <div className="pt-2 border-t border-white/10">
                                      <p className="text-xs text-gray-400 mb-2">{t('profilePage.printProfilesLabel')}:</p>
                                      <div className="space-y-2">
                                        {printProfilesForPrinterProfile.map((printProfile) => (
                                          <div
                                            key={printProfile.id}
                                            className="bg-white/5 rounded-lg p-3 border border-white/10"
                                          >
                                            <div className="flex items-start justify-between gap-3">
                                              <div className="flex-1">
                                                <h5 className="text-xs font-semibold text-white">{printProfile.name}</h5>
                                                {printProfile.quality_tier && (
                                                  <p className="text-xs text-gray-400 mt-0.5">
                                                    {t('profilePage.quality')}: {printProfile.quality_tier}
                                                  </p>
                                                )}
                                                {printProfile.layer_height_mm && (
                                                  <p className="text-xs text-gray-400">
                                                    {t('profilePage.layerHeight')}: {printProfile.layer_height_mm.toFixed(2)} {t('profilePage.mm')}
                                                  </p>
                                                )}
                                              </div>
                                              <div className="flex items-center gap-2">
                                                {printProfile.is_official && (
                                                  <StatusBadge label={t('profilePage.badge.system')} variant="accent" />
                                                )}
                                                <StatusBadge
                                                  label={printProfile.active ? t('profilePage.badge.active') : t('profilePage.badge.disabled')}
                                                  variant={printProfile.active ? 'success' : 'muted'}
                                                />
                                              </div>
                                            </div>
                                            {printProfile.description && (
                                              <p className="mt-1.5 text-xs text-gray-300 line-clamp-2">
                                                {printProfile.description}
                                              </p>
                                            )}
                                            <div className="mt-2 flex flex-wrap gap-2">
                                              <button
                                                type="button"
                                                onClick={() => setSelectedPrintProfile(printProfile)}
                                                className="px-2 py-1 rounded border border-white/20 text-xs text-white/90 hover:bg-white/10 transition-all flex items-center gap-1"
                                              >
                                                <Eye className="w-3 h-3" />
                                                {t('profilePage.view')}
                                              </button>
                                              {!printProfile.is_official && (
                                                <button
                                                  type="button"
                                                  onClick={() => {
                                                    setEditingPrintProfile(printProfile);
                                                    setCreatePrintProfileContext(profile);
                                                    setIsCreatePrintProfileModalOpen(true);
                                                  }}
                                                  className="px-2 py-1 rounded border border-white/20 text-xs text-white/90 hover:bg-white/10 transition-all flex items-center gap-1"
                                                >
                                                  <Edit className="w-3 h-3" />
                                                  {t('profilePage.edit')}
                                                </button>
                                              )}
                                              <button
                                                type="button"
                                                onClick={() => handleDownloadPrintProfile(printProfile)}
                                                className="px-2 py-1 rounded border border-white/20 text-xs text-white/90 hover:bg-white/10 transition-all flex items-center gap-1"
                                              >
                                                <Download className="w-3 h-3" />
                                                {t('profilePage.download')}
                                              </button>
                                            </div>
                                          </div>
                                        ))}
                                      </div>
                                    </div>
                                  )}

                                  {/* Кнопка добавления профиля печати */}
                                  <button
                                    type="button"
                                    onClick={() => {
                                      setEditingPrintProfile(null);
                                      setCreatePrintProfileContext(profile);
                                      setIsCreatePrintProfileModalOpen(true);
                                    }}
                                    className="w-full px-3 py-2 rounded-lg border border-dashed border-white/20 text-xs text-gray-400 hover:text-white hover:border-white/40 transition-all flex items-center justify-center gap-2"
                                  >
                                    <Plus className="w-3 h-3" />
                                    {t('profilePage.addPrintProfile')}
                                  </button>
                                </div>
                              )}
                            </div>
                          );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>
          ) : null}
        </div>
      )}

      {/* Print Profiles Tab */}
      {/* Workshop Tab */}
      {userTab === 'workshop' && user && (
        <div className="max-w-6xl mx-auto space-y-4">
          <PrinterLimitCard />
          <Suspense fallback={<ProfilePanelLoading />}>
            <WorkshopPanel />
          </Suspense>
          <div className="grid items-start gap-4 lg:grid-cols-2">
            <WorkshopInterestCard user={user} onUserUpdate={refreshUser} />
            {user.role !== 'admin' && <WorkshopWishBox />}
          </div>
        </div>
      )}

      {/* Settings Tab */}
      {userTab === 'settings' && user && (
        <Suspense fallback={<ProfilePanelLoading />}>
          <SettingsTab user={user} onUserUpdate={refreshUser} />
        </Suspense>
      )}

      {/* Create/Edit Preset Modal */}
      {resolvingImportId !== null && (
        <SpoolImportResolveModal
          importId={resolvingImportId}
          onClose={() => setResolvingImportId(null)}
          onResolved={() => {
            setResolvingImportId(null);
            queryClient.invalidateQueries({ queryKey: spoolQueryKeys.root });
            notifyProfileChanged();
          }}
        />
      )}
      {isCreatePresetModalOpen && (
        <Suspense fallback={null}>
          <CreatePresetModal
            isOpen
            onClose={handleClosePresetModal}
            preset={editingPreset}
            officialContext={false}
          />
        </Suspense>
      )}

      {/* View Preset Modal */}
      <ViewPresetModal
        isOpen={isViewPresetModalOpen}
        onClose={() => {
          setIsViewPresetModalOpen(false);
          setViewingPreset(null);
        }}
        preset={viewingPreset}
      />

      {/* Activate Preset Modal */}
      {/* Create Printer Request Modal */}
      <CreatePrinterRequestModal
        isOpen={isCreatePrinterRequestModalOpen}
        onClose={() => setIsCreatePrinterRequestModalOpen(false)}
      />

      {/* Create/Edit Printer Profile Modal */}
      {isCreatePrinterProfileModalOpen && (
        <Suspense fallback={null}>
          <CreatePrinterProfileModal
            isOpen
            onClose={() => {
              setIsCreatePrinterProfileModalOpen(false);
              setEditingPrinterProfile(null);
            }}
            profile={editingPrinterProfile}
            onRequestPrinter={() => {
              // Закрываем текущую модалку и открываем модалку создания заявки
              setIsCreatePrinterProfileModalOpen(false);
              setIsCreatePrinterRequestModalOpen(true);
            }}
          />
        </Suspense>
      )}

      {/* Create/Edit Print Profile Modal */}
      {isCreatePrintProfileModalOpen && (
        <Suspense fallback={null}>
          <CreatePrintProfileModal
            isOpen
            onClose={() => {
              setIsCreatePrintProfileModalOpen(false);
              setEditingPrintProfile(null);
              setCreatePrintProfileContext(null);
            }}
            profile={editingPrintProfile}
            printerProfileContext={createPrintProfileContext}
          />
        </Suspense>
      )}

      {/* Help Modal */}
      {showHelpModal && (
        <ModalOverlay onClose={() => setShowHelpModal(false)}>
          <div className={`bg-gradient-to-br from-gray-900 via-gray-800 to-gray-900 rounded-2xl w-full max-w-4xl overflow-hidden flex flex-col border border-white/20 shadow-2xl mx-4 ${isHeaderVisible ? 'max-h-[calc(100vh-100px)]' : 'max-h-[90vh]'}`}>
            <div className="flex items-center justify-between p-5 border-b border-white/10">
              <div className="flex items-center gap-3">
                <div className="p-2 bg-purple-600/20 rounded-xl">
                  <BookOpen className="w-5 h-5 text-purple-400" />
                </div>
                <h2 className="text-lg font-bold text-white">{t('profilePage.help.title')}</h2>
              </div>
              <button aria-label={t('common.close')} onClick={() => setShowHelpModal(false)} className="p-2 hover:bg-white/10 rounded-lg transition-colors">
                <X className="w-5 h-5 text-gray-400" />
              </button>
            </div>
            <div className="overflow-y-auto p-5 space-y-4" style={{ maxHeight: 'calc(85vh - 70px)' }}>

              <HelpSection icon={Settings} title={t('profilePage.help.presetsTitle')}>
                <p>{t('profilePage.help.presetsDesc')}</p>
                <p className="mt-2 text-gray-400 text-sm">{t('profilePage.help.presetsHow')}</p>
                <ul className="list-disc list-inside space-y-1 text-gray-400 text-sm mt-2">
                  <li>{t('profilePage.help.presetsStep1')}</li>
                  <li>{t('profilePage.help.presetsStep2')}</li>
                  <li>{t('profilePage.help.presetsStep3')}</li>
                  <li>{t('profilePage.help.presetsStep4')}</li>
                </ul>
                <p className="mt-2 text-gray-400 text-sm">{t('profilePage.help.presetsNote')}</p>
              </HelpSection>

              <HelpSection icon={Printer3DIcon} title={t('profilePage.help.printersTitle')}>
                <p>{t('profilePage.help.printersDesc')}</p>
                <ul className="list-disc list-inside space-y-1 text-gray-400 text-sm mt-2">
                  <li>{t('profilePage.help.printersStep1')}</li>
                  <li>{t('profilePage.help.printersStep2')}</li>
                  <li>{t('profilePage.help.printersStep3')}</li>
                </ul>
                <p className="mt-2 text-gray-400 text-sm">{t('profilePage.help.printersNote')}</p>
              </HelpSection>

              <HelpSection icon={Package} title={t('profilePage.help.spoolsTitle')}>
                <p>{t('profilePage.help.spoolsDesc')}</p>
                <ul className="list-disc list-inside space-y-1 text-gray-400 text-sm mt-2">
                  <li>{t('profilePage.help.spoolsStep1')}</li>
                  <li>{t('profilePage.help.spoolsStep2')}</li>
                  <li>{t('profilePage.help.spoolsStep3')}</li>
                </ul>
              </HelpSection>

              <HelpSection icon={Calculator} title={t('profilePage.help.calculatorTitle')}>
                <p>{t('profilePage.help.calculatorDesc')}</p>
                <ul className="list-disc list-inside space-y-1 text-gray-400 text-sm mt-2">
                  <li>{t('profilePage.help.calculatorStep1')}</li>
                  <li>{t('profilePage.help.calculatorStep2')}</li>
                  <li>{t('profilePage.help.calculatorStep3')}</li>
                </ul>
              </HelpSection>

              <HelpSection icon={Shield} title={t('profilePage.help.brandTitle')}>
                <p>{t('profilePage.help.brandDesc')}</p>
                <ul className="list-disc list-inside space-y-1 text-gray-400 text-sm mt-2">
                  <li>{t('profilePage.help.brandStep1')}</li>
                  <li>{t('profilePage.help.brandStep2')}</li>
                  <li>{t('profilePage.help.brandStep3')}</li>
                </ul>
              </HelpSection>

              <HelpSection icon={Settings} title={t('profilePage.help.settingsTitle')}>
                <p>{t('profilePage.help.settingsDesc')}</p>
                <ul className="list-disc list-inside space-y-1 text-gray-400 text-sm mt-2">
                  <li>{t('profilePage.help.settingsStep1')}</li>
                  <li>{t('profilePage.help.settingsStep2')}</li>
                  <li>{t('profilePage.help.settingsStep3')}</li>
                </ul>
              </HelpSection>

              <HelpSection icon={Zap} title={t('profilePage.help.tipsTitle')}>
                <ul className="list-disc list-inside space-y-1 text-gray-400 text-sm">
                  <li>{t('profilePage.help.tip1')}</li>
                  <li>{t('profilePage.help.tip2')}</li>
                  <li>{t('profilePage.help.tip3')}</li>
                  <li>{t('profilePage.help.tip4')}</li>
                  <li>{t('profilePage.help.tip5')}</li>
                </ul>
              </HelpSection>

            </div>
          </div>
        </ModalOverlay>
      )}

      {/*
        Reserved for future verified print recipes built from profiles that were
        actually used for slicing or printing. This is intentional product
        groundwork, not abandoned dashboard UI: do not restore a placeholder
        until FilamentHub can capture and reuse the real OrcaSlicer selection.
      */}


      {selectedPrinterProfile && (
        <PrinterProfileModal
          profile={selectedPrinterProfile}
          onClose={() => setSelectedPrinterProfile(null)}
          formatDateTime={formatDateTime}
          printProfileNameBySlug={printProfileNameBySlug}
        />
      )}

      {selectedPrintProfile && (
        <PrintProfileModal
          profile={selectedPrintProfile}
          onClose={() => setSelectedPrintProfile(null)}
          formatDateTime={formatDateTime}
        />
      )}

      <ConfirmDeleteModal
        isOpen={deletingPreset !== null}
        onClose={() => setDeletingPreset(null)}
        onConfirm={confirmDeletePreset}
        message={deletingPreset?.source === 'saved' ? t('profilePage.confirmUnsave') : t('profilePage.confirmDelete')}
        isLoading={unsavePresetMutation.isPending || deletePresetMutation.isPending}
      />
    </div>
  );
};

interface StatCardProps {
  icon: React.ComponentType<{ className?: string }>;
  label: string;
  value: string;
  color: string;
  borderColor: string;
  iconColor: string;
}

const StatCard: React.FC<StatCardProps> = ({ icon: Icon, label, value, color, borderColor, iconColor }) => (
  <div className={`bg-gradient-to-r ${color} p-3 md:p-6 rounded-xl md:rounded-2xl border ${borderColor} shadow-xl`}>
    <div className="flex items-center justify-between">
      <div>
        <p className="text-gray-300 text-[10px] md:text-sm mb-0.5">{label}</p>
        <p className="text-xl md:text-3xl font-bold text-white">{value}</p>
      </div>
      <Icon className={`w-5 h-5 md:w-8 md:h-8 ${iconColor}`} />
    </div>
  </div>
);

interface RecentPresetsProps {
  presets: Preset[];
  loaded: boolean;
}

const RecentPresets: React.FC<RecentPresetsProps> = ({ presets, loaded }) => {
  const { t } = useTranslation();
  return (
  <div className="glass-panel rounded-2xl p-6 border border-white/20 shadow-xl">
    <h3 className="text-xl font-bold text-white mb-4 flex items-center">
      <Settings className="w-5 h-5 mr-2" />
      {t('profilePage.recentPresets')}
    </h3>
    <div className="space-y-3">
      {presets.length > 0 ? (
        presets.map((preset) => (
          <div key={preset.id} className="flex items-center justify-between p-3 bg-white/5 rounded-xl">
            <div className="flex-1">
              <div className="flex items-center gap-2 mb-1">
                <p className="text-white font-medium">{preset.name}</p>
                <PresetTestedOn printers={preset.printers} />
              </div>
              <p className="text-gray-400 text-sm">
                {preset.extruder_temp}°C / {preset.bed_temp}°C
              </p>
            </div>
            <div className="text-right">
              <p className="text-green-400 font-semibold">{preset.usage_count} {t('profilePage.usages')}</p>
              <p className="text-gray-400 text-sm">
                {formatDate(preset.created_at)}
              </p>
            </div>
          </div>
        ))
      ) : (
        <p className="text-gray-400 text-center py-4">{loaded ? t('profilePage.noPresets') : '—'}</p>
      )}
    </div>
  </div>
  );
};

// ── Spool helpers ────────────────────────────────────────────────────────────

const SPOOL_STATE_COLORS: Record<string, string> = {
  active: 'bg-green-500/20 text-green-300 border-green-500/30',
  shelf: 'bg-blue-500/20 text-blue-300 border-blue-500/30',
  archived: 'bg-gray-500/20 text-gray-300 border-gray-500/30',
  empty: 'bg-red-500/20 text-red-300 border-red-500/30',
};

interface SpoolCardProps {
  spool: UserSpool;
  isBusy?: boolean;
  onEdit?: () => void;
  onUse?: () => void;
  onDelete?: () => void;
  onStateChange?: (state: SpoolState) => void;
  onResolveImport?: (draftId: number) => void;
  onResolveCompatImport?: (importId: number) => void;
  viewMode?: ViewMode;
  folders?: SpoolCollection[];
  onOpenFolders?: () => void;
  alertState?: SpoolAlertState;
  onOpenStockAlert?: () => void;
  /** The printer slot the spool is assigned to, when it is in one. */
  place?: SpoolSlotPlace;
}

const SpoolAlertIcon: React.FC<{ state?: SpoolAlertState; className: string }> = ({ state, className }) => (
  state === 'off'
    ? <BellOff className={className} />
    : <Bell className={`${className}${state === 'own' ? ' text-purple-300' : ''}`} />
);

export const SpoolCard: React.FC<SpoolCardProps> = ({
  spool,
  isBusy = false,
  onEdit,
  onUse,
  onDelete,
  onStateChange,
  onResolveImport,
  onResolveCompatImport,
  viewMode = 'grid',
  folders = [],
  onOpenFolders,
  alertState,
  onOpenStockAlert,
  place,
}) => {
  const { t, i18n } = useTranslation();
  const { currency: userCurrency } = useUserCurrency();
  const [showUsage, setShowUsage] = useState(false);
  const pct = Math.max(0, Math.min(100, spool.remaining_pct));
  const stateKey = `profilePage.spoolState.${spool.state}` as const;
  const iconColor = spool.filament?.color_hex
    ? `#${spool.filament.color_hex.replace('#', '')}`
    : spool.extra?.color_hex || '#9333ea';
  const multicolor = filamentMulticolor(spool.filament?.visual_settings);
  const displayName = spool.filament?.name || spool.extra?.display_name || t('profilePage.spoolNoFilament');
  const importedDetails = [spool.extra?.vendor, spool.extra?.material]
    .filter(Boolean)
    .join(' · ');
  const purchaseCurrency = currencySymbol(
    normalizeCurrency(
      spool.currency
      || spool.extra?.currency
      || (spool.price != null ? 'RUB' : userCurrency),
    ),
  );
  const catalogCurrency = currencySymbol(
    normalizeCurrency(spool.filament?.currency || userCurrency),
  );
  const pctToneClass = pct <= 10 ? 'text-red-300' : pct <= 30 ? 'text-yellow-300' : 'text-green-300';
  const importDraftId = Number(spool.extra?.import_draft_id);
  const canResolveImport =
    !spool.filament && Number.isInteger(importDraftId) && importDraftId > 0;
  const compatImportId = spool.compat_import_id;
  const canResolveCompatImport = !spool.filament && typeof compatImportId === 'number' && compatImportId > 0;

  const currentLocation = getSpoolCurrentLocation(spool.extra);
  const placeLabel = place && !currentLocation
    ? t(place.slot.kind === 'slot' ? 'profilePage.spoolInSlot' : 'profilePage.spoolInRoute', {
        printer: place.printer,
        slot: materialSlotShortLabel(place.slot, place.system.slots, place.system.provider, t),
      })
    : null;

  // Another workshop member's spool: a small mark of whose it is.
  const ownerChip = spool.owner_name ? (
    <span
      title={t('profilePage.spoolOwner', { owner: spool.owner_name })}
      className="inline-flex min-w-0 max-w-[12rem] flex-shrink items-center gap-1 rounded-full border border-purple-300/30 bg-purple-500/15 px-1.5 py-0.5 text-[10px] font-medium text-purple-100"
    >
      <Users className="h-3 w-3 shrink-0" aria-hidden />
      <span className="truncate">{spool.owner_name}</span>
    </span>
  ) : null;

  const isUnknownRemaining = Boolean(spool.extra?.remaining_unknown)
    || spool.remaining_weight_g == null
    || !Number.isFinite(spool.remaining_weight_g);

  if (viewMode === 'list') {
    return (
      <div className="glass-panel flex flex-wrap items-center gap-3 rounded-xl border border-white/15 px-3 py-2 shadow-lg sm:flex-nowrap">
        <div className="flex h-[44px] w-[44px] flex-shrink-0 items-center justify-center">
          <BlenderSpoolVisual
            pct={isUnknownRemaining ? null : pct}
            color={iconColor}
            multicolor={multicolor}
            remainingWeightG={isUnknownRemaining ? null : spool.remaining_weight_g}
            fullWeightG={spool.initial_weight_g}
            unknownRemaining={isUnknownRemaining}
            showMetrics={false}
            size={40}
          />
        </div>

        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <p className="truncate text-sm font-semibold text-white">{displayName}</p>
            <span className={`flex-shrink-0 rounded-full border px-2 py-0.5 text-[10px] ${SPOOL_STATE_COLORS[spool.state] ?? ''}`}>
              {t(stateKey)}
            </span>
            {ownerChip}
            {currentLocation && (
              <span className="hidden flex-shrink-0 items-center gap-1 rounded bg-purple-500/20 px-1.5 py-0.5 text-[10px] text-purple-300 sm:inline-flex">
                <span className="text-purple-400">{currentLocation.printer}</span>
                <span>#{currentLocation.gate}</span>
              </span>
            )}
            {placeLabel && (
              <span className="hidden min-w-0 flex-shrink items-center truncate rounded bg-purple-500/20 px-1.5 py-0.5 text-[10px] text-purple-200 sm:inline-flex">
                {placeLabel}
              </span>
            )}
            <SpoolFolderChips folders={folders} onClick={onOpenFolders} max={2} className="hidden flex-nowrap sm:flex" />
          </div>
          <p className="truncate text-xs text-purple-100/80">
            {spool.filament
              ? `${spool.filament.brand_name ? `${spool.filament.brand_name} · ` : ''}${spool.filament.material_type}`
              : importedDetails}
          </p>
        </div>

        <div className="w-32 flex-shrink-0">
          {isUnknownRemaining ? (
            <div className="text-xs font-medium text-purple-100/90">{t('profilePage.spoolRemaining')}: ?</div>
          ) : (
            <>
              <div className="flex items-baseline gap-1 text-xs">
                <span className={`font-semibold ${pctToneClass}`}>
                  {spool.remaining_weight_g.toLocaleString(i18n?.language, {
                    maximumFractionDigits: 1,
                    useGrouping: false,
                  })} {t('common.unitGram')}
                </span>
                <span className="text-purple-100/75">({pct.toFixed(0)}%)</span>
              </div>
              <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-white/15">
                <div
                  className="h-full rounded-full transition-all duration-500"
                  style={{ width: `${pct}%`, backgroundColor: iconColor }}
                />
              </div>
            </>
          )}
        </div>

        <div className="flex flex-shrink-0 items-center gap-1">
          {canResolveCompatImport && (
            <button
              type="button"
              onClick={() => onResolveCompatImport?.(compatImportId)}
              disabled={!onResolveCompatImport || isBusy}
              title={t('profilePage.spoolImportResolve.open')}
              className="rounded-lg border border-amber-400/30 bg-amber-500/10 px-2 py-1 text-xs text-amber-200 hover:bg-amber-500/20 disabled:opacity-50"
            >{t('profilePage.spoolImportResolve.open')}</button>
          )}
          <SpoolLabelButton spool={spool} compact busy={isBusy} />
          <SpoolTagsButton spool={spool} compact busy={isBusy} />
          {spool.used_weight_g > 0 ? (
            <button
              type="button"
              onClick={() => setShowUsage(true)}
              title={t('spoolUsage.open')}
              aria-label={t('spoolUsage.open')}
              className="inline-flex h-7 w-7 items-center justify-center rounded-lg text-purple-100/80 transition hover:bg-white/10 hover:text-white"
            >
              <History className="h-4 w-4" />
            </button>
          ) : (
            <span className="inline-block h-7 w-7" aria-hidden="true" />
          )}
          {onOpenFolders && (
            <button
              type="button"
              onClick={onOpenFolders}
              disabled={isBusy}
              title={t('profilePage.spoolShelf.putInFolder')}
              aria-label={t('profilePage.spoolShelf.putInFolder')}
              className="rounded-lg p-1.5 text-gray-300 transition hover:bg-white/10 hover:text-white disabled:opacity-50"
            >
              <FolderPlus className="h-4 w-4" />
            </button>
          )}
          {onOpenStockAlert && (
            <button
              type="button"
              onClick={onOpenStockAlert}
              disabled={isBusy}
              title={t('profilePage.stockAlerts.spoolButton')}
              aria-label={t('profilePage.stockAlerts.spoolButton')}
              className="rounded-lg p-1.5 text-gray-300 transition hover:bg-white/10 hover:text-white disabled:opacity-50"
            >
              <SpoolAlertIcon state={alertState} className="h-4 w-4" />
            </button>
          )}
          <button
            type="button"
            onClick={onEdit}
            disabled={!onEdit || isBusy}
            title={t('profilePage.spoolActions.edit')}
            className="rounded-lg p-1.5 text-gray-300 transition hover:bg-white/10 hover:text-white disabled:opacity-50"
          >
            <Edit className="h-4 w-4" />
          </button>
          <button
            type="button"
            onClick={onUse}
            disabled={!onUse || isBusy || spool.remaining_weight_g <= 0}
            title={t('profilePage.spoolActions.use')}
            className="rounded-lg p-1.5 text-gray-300 transition hover:bg-white/10 hover:text-white disabled:opacity-50"
          >
            <Gauge className="h-4 w-4" />
          </button>
          <select
            value={spool.state}
            onChange={(e) => onStateChange?.(e.target.value as SpoolState)}
            disabled={!onStateChange || isBusy}
            aria-label={t('profilePage.spoolStateLabel')}
            className="rounded-lg border border-white/20 bg-white/5 px-2 py-1 text-[11px] text-gray-200 focus:border-purple-500 focus:outline-none disabled:opacity-50"
          >
            {(['shelf', 'active', 'archived', 'empty'] as const).map(state => (
              <option key={state} value={state}>{t(`profilePage.spoolState.${state}`)}</option>
            ))}
          </select>
          {onDelete && (
            <button
              type="button"
              onClick={onDelete}
              disabled={isBusy}
              title={t('profilePage.spoolActions.delete')}
              className="rounded-lg p-1.5 text-red-300 transition hover:bg-red-500/20 disabled:opacity-50"
            >
              <Trash2 className="h-4 w-4" />
            </button>
          )}
        </div>

        <SpoolUsageModal spool={spool} isOpen={showUsage} onClose={() => setShowUsage(false)} />
      </div>
    );
  }

  return (
    <div className="glass-panel border border-white/15 rounded-2xl p-4 shadow-xl flex gap-3 items-stretch">
      {/* Spool visual — Blender v3 baked artwork with SpoolIcon SVG fallback */}
      <div className="flex-shrink-0 self-stretch flex items-center justify-center w-[132px]">
        <BlenderSpoolVisual
          pct={isUnknownRemaining ? null : pct}
          color={iconColor}
          multicolor={multicolor}
          remainingWeightG={isUnknownRemaining ? null : spool.remaining_weight_g}
          fullWeightG={spool.initial_weight_g}
          unknownRemaining={isUnknownRemaining}
          showMetrics
          size={124}
        />
      </div>

      {/* Info */}
      <div className="flex-1 min-w-0 flex flex-col gap-1.5">
        {/* Name + state badge */}
        <div className="flex items-start justify-between gap-2">
          <p className="text-white font-semibold text-sm leading-tight truncate">
            {displayName}
          </p>
          <div className="flex flex-shrink-0 items-center gap-1">
            <span className={`text-xs px-2 py-0.5 rounded-full border ${SPOOL_STATE_COLORS[spool.state] ?? ''}`}>
              {t(stateKey)}
            </span>
          </div>
        </div>
        {ownerChip && <div className="-mt-0.5 flex min-w-0">{ownerChip}</div>}

        {/* Brand · material + right-aligned weight stats & prominent usage history button */}
        <div className="flex min-h-[28px] flex-wrap items-center justify-between gap-x-3 gap-y-1 text-xs">
          <div className="flex items-center gap-1.5 min-w-0">
            {spool.filament && (
              <>
                <p className="text-purple-100/85 font-medium truncate">
                  {spool.filament.brand_name && `${spool.filament.brand_name} · `}
                  {spool.filament.material_type}
                </p>
                <NozzleRequirementBadge requiredHrc={spool.filament.required_nozzle_hrc} size="tight" />
              </>
            )}
            {!spool.filament && importedDetails && (
              <p className="text-purple-100/85 font-medium truncate">{importedDetails}</p>
            )}
          </div>

          <div className="ml-auto flex items-center justify-end gap-2 text-right">
            {isUnknownRemaining ? (
              <div className="flex items-center gap-2">
                <span className="font-medium text-purple-100/90">
                  {t('profilePage.spoolRemaining')}: ?
                </span>
                {onEdit && (
                  <button
                    type="button"
                    onClick={onEdit}
                    disabled={isBusy}
                    className="text-purple-200 underline decoration-purple-200/60 underline-offset-2 transition hover:text-white disabled:opacity-50"
                  >
                    {t('profilePage.spoolActions.edit')}
                  </button>
                )}
              </div>
            ) : (
              <div className="flex flex-wrap items-center justify-end gap-x-2 gap-y-0.5">
                <span className={`font-semibold ${pctToneClass}`}>
                  {formatSpoolGrams(spool.remaining_weight_g)} {t('common.unitGram')}
                  <span className="text-purple-100/85 font-normal ml-1">({pct.toFixed(0)}%)</span>
                </span>
                <span className="text-purple-100/75">
                  {t('profilePage.spoolUsed')}: {formatSpoolGrams(spool.used_weight_g)} {t('common.unitGram')}
                  {' / '}
                  {formatSpoolGrams(spool.initial_weight_g)} {t('common.unitGram')}
                </span>
              </div>
            )}
            {spool.used_weight_g > 0 && (
              <button
                type="button"
                onClick={() => setShowUsage(true)}
                title={t('spoolUsage.open')}
                aria-label={t('spoolUsage.open')}
                className="inline-flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-lg border border-purple-200/30 bg-white/10 text-purple-100 transition hover:border-purple-300/60 hover:bg-purple-500/25 hover:text-white"
              >
                <History className="h-4 w-4" />
              </button>
            )}
          </div>
        </div>
        <SpoolFolderChips folders={folders} onClick={onOpenFolders} />
        <SpoolUsageModal spool={spool} isOpen={showUsage} onClose={() => setShowUsage(false)} />

        <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/15">
          {isUnknownRemaining ? (
            <div className="h-full w-full rounded-full border border-dashed border-purple-200/40 bg-white/[0.06]" />
          ) : (
            <div
              className="h-full rounded-full transition-all duration-500"
              style={{ width: `${pct}%`, backgroundColor: iconColor }}
            />
          )}
        </div>

        {/* Price per spool */}
        {(spool.price != null || spool.filament?.price_per_kg != null) && (
          <p className="text-purple-100/80 text-xs">
            <span className="text-purple-100/70">{t('profilePage.spoolPrice')}: </span>
            <span className="font-medium text-white/95">
              {spool.price != null
                ? `${spool.price.toLocaleString(i18n.language, { maximumFractionDigits: 20 })} ${purchaseCurrency}`
                : `${((spool.filament!.price_per_kg! * spool.initial_weight_g) / 1000).toFixed(0)} ${catalogCurrency}`}
            </span>
            {spool.price == null && spool.filament?.price_per_kg != null && (
              <span className="text-purple-100/65 ml-1">
                ({spool.filament.price_per_kg.toFixed(0)} {catalogCurrency}/{t('common.unitKilogram')}, {t('profilePage.spoolPriceRecommended')})
              </span>
            )}
          </p>
        )}

        {/* Lot / comment */}
        {(spool.lot_nr || spool.comment) && (
          <p className="text-purple-100/75 text-xs truncate">
            {spool.lot_nr && <span className="mr-2">№ {spool.lot_nr}</span>}
            {spool.comment}
          </p>
        )}

        {/* Current slot badge, or the last known slot for shelf twins */}
        {(() => {
          const current = getSpoolCurrentLocation(spool.extra);
          if (current) {
            return (
              <span className="inline-flex items-center gap-1 text-[10px] px-1.5 py-0.5 rounded bg-purple-500/20 border border-purple-500/30 text-purple-300 w-fit">
                <span className="font-mono">MMU</span>
                <span className="text-purple-400">{current.printer}</span>
                <span>#{current.gate}</span>
              </span>
            );
          }
          if (placeLabel) {
            return (
              <span className="inline-flex w-fit max-w-full items-center truncate rounded border border-purple-500/30 bg-purple-500/20 px-1.5 py-0.5 text-[10px] text-purple-200">
                {placeLabel}
              </span>
            );
          }
          const last = getSpoolLastLocation(spool.extra);
          if (!last) return null;
          const dateLabel = last.unloadedAt
            ? new Date(last.unloadedAt).toLocaleDateString()
            : null;
          return (
            <span className="text-[10px] text-gray-500 w-fit">
              {t('profilePage.spoolLastLocation', {
                printer: last.printer,
                gate: last.gate,
              })}
              {dateLabel && ` · ${dateLabel}`}
            </span>
          );
        })()}

        {canResolveCompatImport && (
          <button
            type="button"
            onClick={() => onResolveCompatImport?.(compatImportId)}
            disabled={!onResolveCompatImport || isBusy}
            className="inline-flex w-full items-center justify-center rounded-lg border border-amber-400/30 bg-amber-500/10 px-3 py-1.5 text-[11px] font-medium text-amber-200 transition hover:bg-amber-500/20 disabled:opacity-50"
          >{t('profilePage.spoolImportResolve.open')}</button>
        )}
        {!canResolveCompatImport && canResolveImport && (
          <button
            type="button"
            onClick={() => onResolveImport?.(importDraftId)}
            disabled={!onResolveImport || isBusy}
            className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg border border-amber-400/30 bg-amber-500/10 px-3 py-1.5 text-[11px] font-medium text-amber-200 transition hover:bg-amber-500/20 disabled:opacity-50"
          >
            <FileText className="h-3.5 w-3.5" />
            {t('profilePage.spoolManagerImport.completeImport')}
          </button>
        )}

        {/* The actions wrap instead of squeezing into fixed columns: on a phone
            the card's text column is too narrow for four labelled buttons. */}
        <div className="mt-auto flex flex-wrap gap-2 pt-1 [&>*]:min-w-[4.75rem] [&>*]:flex-1">
          <SpoolLabelButton spool={spool} busy={isBusy} />
          <SpoolTagsButton spool={spool} busy={isBusy} />
          <button
            type="button"
            onClick={onEdit}
            disabled={!onEdit || isBusy}
            className="inline-flex items-center justify-center gap-1 rounded-lg border border-white/20 bg-white/5 px-2 py-1 text-[11px] text-gray-200 hover:bg-white/10 disabled:opacity-50"
          >
            <Edit className="h-3 w-3" />
            <span>{t('profilePage.spoolActions.edit')}</span>
          </button>
          <button
            type="button"
            onClick={onUse}
            disabled={!onUse || isBusy || spool.remaining_weight_g <= 0}
            className="inline-flex items-center justify-center gap-1 rounded-lg border border-white/20 bg-white/5 px-2 py-1 text-[11px] text-gray-200 hover:bg-white/10 disabled:opacity-50"
          >
            <Gauge className="h-3 w-3" />
            <span>{t('profilePage.spoolActions.use')}</span>
          </button>
          {/* On a narrow card the state takes a row of its own: beside the icons
              and "Delete" its text had no room left. */}
          <div className="@container !basis-full">
          <div className="flex flex-wrap items-center gap-1.5">
            {onOpenFolders && (
              <button
                type="button"
                onClick={onOpenFolders}
                disabled={isBusy}
                title={t('profilePage.spoolShelf.putInFolder')}
                aria-label={t('profilePage.spoolShelf.putInFolder')}
                className="inline-flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-lg border border-white/20 bg-white/5 text-purple-100/85 transition hover:bg-white/10 hover:text-white disabled:opacity-50"
              >
                <FolderPlus className="h-3.5 w-3.5" />
              </button>
            )}
            {onOpenStockAlert && (
              <button
                type="button"
                onClick={onOpenStockAlert}
                disabled={isBusy}
                title={t('profilePage.stockAlerts.spoolButton')}
                aria-label={t('profilePage.stockAlerts.spoolButton')}
                className="inline-flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-lg border border-white/20 bg-white/5 text-purple-100/85 transition hover:bg-white/10 hover:text-white disabled:opacity-50"
              >
                <SpoolAlertIcon state={alertState} className="h-3.5 w-3.5" />
              </button>
            )}
            <select
              value={spool.state}
              onChange={(e) => onStateChange?.(e.target.value as SpoolState)}
              disabled={!onStateChange || isBusy}
              aria-label={t('profilePage.spoolStateLabel')}
              className="min-w-0 flex-1 rounded-lg border border-white/20 bg-white/5 px-2 py-1 text-[11px] text-gray-200 focus:border-purple-500 focus:outline-none disabled:opacity-50 @max-[17rem]:order-first @max-[17rem]:basis-full"
            >
              {(['shelf', 'active', 'archived', 'empty'] as const).map(s => (
                <option key={s} value={s}>{t(`profilePage.spoolState.${s}`)}</option>
              ))}
            </select>
            {onDelete && (
              <button
                type="button"
                onClick={onDelete}
                disabled={isBusy}
                className="inline-flex flex-shrink-0 items-center justify-center gap-1 rounded-lg border border-red-500/30 bg-red-500/10 px-2 py-1 text-[11px] text-red-200 hover:bg-red-500/20 disabled:opacity-50 @max-[17rem]:flex-1"
              >
                <Trash2 className="h-3 w-3" />
                <span>{t('profilePage.spoolActions.delete')}</span>
              </button>
            )}
          </div>
          </div>
        </div>
      </div>
    </div>
  );
};

interface FeedTarget {
  key: string;
  printerId: number;
  materialSystemId: number;
  printerName: string;
  systemName: string;
  provider: string;
  slots: MaterialSlot[];
}

const collectFeedTargets = (printers: PhysicalPrinter[]): FeedTarget[] => {
  const targets: FeedTarget[] = [];
  printers.forEach((printer) => {
    printer.material_systems
      .filter((system) => system.active)
      .forEach((system) => {
        const slots = system.slots
          .filter((slot) => slot.active && slot.displayed !== false)
          .sort((left, right) => left.provider_index - right.provider_index || left.id - right.id);
        if (slots.length > 0) {
          targets.push({
            key: `${printer.id}:${system.id}`,
            printerId: printer.id,
            materialSystemId: system.id,
            printerName: printer.name,
            systemName: system.name,
            provider: system.provider,
            slots,
          });
        }
      });
  });
  return targets;
};

interface FilamentBrandOption {
  value: string;
  label: string;
  group: string;
}

/** Brand headings A-Z, entries by name within a brand, brandless entries last under `otherLabel`. */
function groupFilamentOptionsByBrand(
  filaments: Filament[],
  otherLabel: string,
): FilamentBrandOption[] {
  const collator = new Intl.Collator(undefined, { sensitivity: 'base', numeric: true });
  const entries = filaments.map((filament) => ({
    value: String(filament.id),
    label: [filament.name, filament.color_name].filter(Boolean).join(' · ') || filament.name,
    brand: filament.brand_name?.trim() || '',
  }));
  entries.sort((a, b) => {
    if (!a.brand !== !b.brand) return a.brand ? -1 : 1;
    return collator.compare(a.brand, b.brand) || collator.compare(a.label, b.label);
  });
  // One heading per brand even when spellings differ only in case ("eSUN" / "Esun").
  const headings = new Map<string, string>();
  return entries.map(({ value, label, brand }) => {
    const key = brand.toLocaleLowerCase();
    if (brand && !headings.has(key)) headings.set(key, brand);
    return { value, label, group: brand ? headings.get(key)! : otherLabel };
  });
}

// Shown until the account's own limit arrives; the server enforces the real one.
const DEFAULT_SPOOL_BATCH_LIMIT = 20;

/** One line of what a factory tag says: maker, material, colour, nozzle. */
function stationTagFactsText(decoded: DecodedSpoolTag): string {
  return [
    [decoded.vendor_name, decoded.name ?? decoded.material].filter(Boolean).join(' '),
    decoded.color_hex ? `#${decoded.color_hex}` : null,
    decoded.extruder_temp ? `${decoded.extruder_temp} °C` : null,
  ].filter(Boolean).join(' · ');
}
const SPOOL_BATCH_ATTEMPT_KEY = 'spool-batch-create';

interface SpoolFormProps {
  mode: 'create' | 'edit';
  shelfSpools?: readonly UserSpool[];
  spool?: UserSpool;
  initialFilamentId?: number | null;
  initialSource?: 'manual' | 'qr';
  initialPlacement?: 'ask' | 'shelf' | 'printer';
  /** A free tag read on the station; the new spool starts from what it says. */
  initialStationTag?: StationTagIntake | null;
  /** The slot this spool is being added for; it is offered that slot once created. */
  initialSlot?: SlotSpoolRequest | null;
  /** Jump to another owned spool, e.g. from a scanned personal QR. */
  onOpenSpool?: (spoolId: number) => void;
  onSaved: () => void;
  onCancel: () => void;
}

const NO_SHELF_SPOOLS: readonly UserSpool[] = [];

export function SpoolForm(props: SpoolFormProps) {
  return <SpoolEditor key={`${props.mode}:${props.spool?.id ?? ''}`} {...props} />;
}

const SpoolEditor: React.FC<SpoolFormProps> = ({
  mode,
  shelfSpools = NO_SHELF_SPOOLS,
  spool,
  initialFilamentId = null,
  initialSource = 'manual',
  initialPlacement = 'ask',
  initialStationTag = null,
  initialSlot = null,
  onOpenSpool,
  onSaved,
  onCancel,
}) => {
  const { user } = useAuth();
  // Nobody photographs a spool with a desktop camera from inside OrcaSlicer, and
  // its embedded browser may not expose the camera at all.
  const pluginEmbedded = isPluginEmbed();
  const cameraScanAvailable = !pluginEmbedded;
  const slotTag = mode === 'create' ? initialSlot?.tag : undefined;
  const useCatalogPicker = mode === 'create' && (!pluginEmbedded || !!slotTag);
  const [isMaterialFormOpen, setIsMaterialFormOpen] = useState(false);
  const [isAddingColor, setIsAddingColor] = useState(false);
  const [baseFilamentId, setBaseFilamentId] = useState<number | null>(null);
  const [basePresetId, setBasePresetId] = useState('');
  const [colorVariantId, setColorVariantId] = useState('');
  const basePresetRestoreRef = useRef<{
    filamentId: string;
    selectedMaterial: Filament | null;
    baseFilamentId: number | null;
    colorVariantId: string;
    source: string;
  } | null>(null);
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const [filamentId, setFilamentId] = useState<string>(spool?.filament_id ? String(spool.filament_id) : '');
  const [initialWeight, setInitialWeight] = useState<string>(
    spool ? formatDecimalInput(spool.initial_weight_g) : '1000',
  );
  const [usedWeight, setUsedWeight] = useState<string>(
    spool ? formatDecimalInput(spool.used_weight_g) : '0',
  );
  const initialWeightEditedRef = useRef(false);
  const usedWeightEditedRef = useRef(false);
  const [state, setState] = useState<SpoolState>(spool?.state ?? 'shelf');
  const [source, setSource] = useState(spool?.source ?? initialSource);
  const [price, setPrice] = useState<string>(spool?.price != null ? String(spool.price) : '');
  const [quantity, setQuantity] = useState('1');
  const [priceMode, setPriceMode] = useState<'per_spool' | 'total'>('per_spool');
  const batchLimitQuery = useQuery({
    queryKey: ['spools', 'batch-limit'],
    queryFn: spoolsAPI.batchLimit,
    staleTime: 10 * 60_000,
    enabled: mode === 'create' && !slotTag,
  });
  const batchLimit = batchLimitQuery.data?.limit ?? DEFAULT_SPOOL_BATCH_LIMIT;
  const [lotNr, setLotNr] = useState<string>(spool?.lot_nr ?? '');
  const [comment, setComment] = useState<string>(spool?.comment ?? '');
  const [isQrPanelOpen, setIsQrPanelOpen] = useState(false);
  const [qrInput, setQrInput] = useState('');
  const [qrBusy, setQrBusy] = useState(false);
  const [qrError, setQrError] = useState<string | null>(null);
  const [qrSuccess, setQrSuccess] = useState<string | null>(null);
  const [selectedMaterial, setSelectedMaterial] = useState<Filament | null>(null);
  const [qrScanResult, setQrScanResult] = useState<QrScanResponse | null>(null);
  // A tag read on an Edge station; it is linked to the spool this form creates.
  const [stationTag, setStationTag] = useState<EdgeTagRead | null>(null);
  // The spool a tag read on the station already marks, offered to open.
  const [stationTagSpoolId, setStationTagSpoolId] = useState<number | null>(null);
  // What a factory or open-format tag (TigerTag, OpenSpool...) says about its filament.
  const [stationTagFacts, setStationTagFacts] = useState<{
    format: string;
    decoded: DecodedSpoolTag;
    inCatalog: boolean;
  } | null>(null);
  const appliedStationTagRef = useRef<StationTagIntake | null>(null);
  // A tag naming a material the catalogue lacks carries enough to start its card.
  const stationTagMaterialDraft = useMemo(() => {
    if (!stationTagFacts || stationTagFacts.inCatalog) return undefined;
    const { vendor_name: brandName, material: materialType, name, color_hex: color } = stationTagFacts.decoded;
    return {
      brandName,
      materialType,
      name,
      colorHex: color && /^[0-9a-f]{6}/i.test(color) ? `#${color.slice(0, 6).toUpperCase()}` : undefined,
    };
  }, [stationTagFacts]);
  const stationTagSearch = stationTagFacts && !stationTagFacts.inCatalog
    ? [stationTagFacts.decoded.vendor_name, stationTagFacts.decoded.material].filter(Boolean).join(' ')
    : initialSlot?.search ?? '';
  const edgeStation = useEdgeTagStation();
  const stationBusy = edgeStation.status === 'connecting' || edgeStation.status === 'working';
  const [isCameraOpen, setIsCameraOpen] = useState(false);
  const [isCameraBusy, setIsCameraBusy] = useState(false);
  const [isCameraReady, setIsCameraReady] = useState(false);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const cameraStreamRef = useRef<MediaStream | null>(null);
  const cameraFrameRef = useRef<number | null>(null);
  const cameraDetectorRef = useRef<((video: HTMLVideoElement) => Promise<string | null>) | null>(null);
  const isCameraScanningRef = useRef(false);
  const cameraRequest = useRef(0);
  const appliedInitialFilamentRef = useRef<number | null>(null);
  // Touch-primary devices (phones/tablets) get camera-first UX; desktop gets
  // manual code entry as the primary path (webcam scanning is awkward there).
  const isTouchDevice = useMemo(
    () =>
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(pointer: coarse)').matches,
    [],
  );
  const [errorText, setErrorText] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [gateStep, setGateStep] = useState(false);
  const [createdSpool, setCreatedSpool] = useState<UserSpool | null>(null);
  const [selectedTargetKey, setSelectedTargetKey] = useState<string>('');
  const [selectedSlotId, setSelectedSlotId] = useState<string>('');
  const [assigning, setAssigning] = useState(false);
  const { currency: userCurrency } = useUserCurrency();
  const { data: currencies } = useCurrencyCatalogue();
  const priceCurrencyCode = normalizeCurrency(
    spool?.currency
    || spool?.extra?.currency
    || (spool?.price != null ? 'RUB' : userCurrency),
  );
  const priceCurrency = currencySymbol(priceCurrencyCode);

  const [resolvingDraftPreset, setResolvingDraftPreset] = useState<Preset | null>(null);
  const { data: userPresetData = { presets: [] as Preset[], filaments: [] as Filament[] } } = useQuery({
    queryKey: ['spool-form-user-preset-filaments', user?.id],
    queryFn: async () => {
      const pageSize = 100;
      const firstPage = await presetsAPI.list({
        active_only: false,
        page: 1,
        size: pageSize,
        user_id: user?.id,
      });
      const allPresets = [...firstPage.items];
      const pageCount = Math.ceil((firstPage.total ?? firstPage.items.length) / pageSize);
      for (let page = 2; page <= pageCount; page += 1) {
        const nextPage = await presetsAPI.list({
          active_only: false,
          page,
          size: pageSize,
          user_id: user?.id,
        });
        allPresets.push(...nextPage.items);
      }
      const uniqueIds = new Set<number>();
      const knownPresetIds = new Set<number>();
      allPresets.forEach((preset) => {
        knownPresetIds.add(preset.id);
        if (preset.filament_id) {
          uniqueIds.add(preset.filament_id);
        }
      });
      // Also include materials from catalog presets the user saved to their library
      try {
        const saved = await savedPresetsAPI.list();
        const extraSavedIds = (saved?.items ?? [])
          .map((item) => item.preset_id)
          .filter((id) => !knownPresetIds.has(id))
          .slice(0, 40);
        if (extraSavedIds.length > 0) {
          const savedPresetResults = await Promise.allSettled(
            extraSavedIds.map((presetId) => presetsAPI.get(presetId)),
          );
          savedPresetResults.forEach((res) => {
            if (res.status === 'fulfilled' && res.value?.filament_id) {
              uniqueIds.add(res.value.filament_id);
            }
          });
        }
      } catch {
        // Non-blocking: saved presets are optional enrichment for spool intake
      }
      const filamentResults = await Promise.allSettled(
        Array.from(uniqueIds, (filamentId) => filamentsAPI.get(filamentId)),
      );
      return {
        presets: allPresets,
        filaments: filamentResults.flatMap(result => result.status === 'fulfilled' ? [result.value] : []),
      };
    },
    enabled: !!user?.id,
    staleTime: 60_000,
  });
  const presetFilaments = userPresetData.filaments;
  const unlinkedDraftPresets = useMemo(
    () => userPresetData.presets.filter((preset) => preset.filament_id == null && !preset.active),
    [userPresetData.presets],
  );

  const printersQuery = useQuery<PhysicalPrinter[]>({
    queryKey: ['physical-printers'],
    queryFn: ({ signal }) => physicalPrintersAPI.list(signal),
    enabled: mode === 'create',
    staleTime: 10_000,
  });

  const { data: initialFilament } = useQuery({
    queryKey: ['spool-form-initial-filament', initialFilamentId],
    queryFn: () => filamentsAPI.get(initialFilamentId!),
    enabled: mode === 'create' && initialFilamentId !== null,
  });

  const feedTargets = useMemo(
    () => collectFeedTargets(printersQuery.data ?? []),
    [printersQuery.data],
  );

  useEffect(() => {
    if (
      mode !== 'create'
      || !initialFilament
      || filamentId !== ''
      || appliedInitialFilamentRef.current === initialFilament.id
    ) {
      return;
    }
    appliedInitialFilamentRef.current = initialFilament.id;
    basePresetRestoreRef.current = null;
    setSelectedMaterial(initialFilament);
    setFilamentId(String(initialFilament.id));
    setBaseFilamentId(initialFilament.id);
    setColorVariantId(String(initialFilament.id));
    setBasePresetId('');
    setSource(initialSource);
    if (!initialWeightEditedRef.current && initialFilament.spool_weight && initialFilament.spool_weight > 0) {
      setInitialWeight(String(initialFilament.spool_weight));
    }
  }, [filamentId, initialFilament, initialSource, mode]);

  const spoolFilament = spool?.filament;
  const spoolCreatedAt = spool?.created_at ?? '';
  const spoolUpdatedAt = spool?.updated_at ?? '';
  const filamentOptions = useMemo(() => {
    const list = [...presetFilaments];
    if (selectedMaterial && !list.some((item) => item.id === selectedMaterial.id)) {
      list.unshift(selectedMaterial);
    }
    if (spoolFilament && !list.some((item) => item.id === spoolFilament.id)) {
      list.unshift({
        id: spoolFilament.id,
        brand_id: 0,
        brand_name: spoolFilament.brand_name,
        name: spoolFilament.name,
        material_type: spoolFilament.material_type,
        color_name: spoolFilament.color_name,
        color_hex: spoolFilament.color_hex,
        ral_code: null,
        visual_settings: null,
        diameter: 1.75,
        density: null,
        price_per_kg: null,
        spool_weight: null,
        empty_spool_weight_g: null,
        recommended_nozzle_temp_min: null,
        recommended_nozzle_temp_max: null,
        recommended_bed_temp_min: null,
        recommended_bed_temp_max: null,
        required_nozzle_hrc: null,
        description: null,
        views_count: null,
        scans_count: null,
        qr_code: null,
        active: true,
        availability: 'available',
        created_at: spoolCreatedAt,
        updated_at: spoolUpdatedAt,
      });
    }
    return list;
  }, [presetFilaments, selectedMaterial, spoolFilament, spoolCreatedAt, spoolUpdatedAt]);

  const groupedFilamentOptions = useMemo(
    () => groupFilamentOptionsByBrand(filamentOptions, t('profilePage.spoolAddModal.otherBrand')),
    [filamentOptions, t],
  );
  const basePresets = userPresetData.presets.filter((preset: Preset) =>
    preset.filament_id !== null
      && !preset.is_official
      && !preset.is_weighted,
  );
  const selectedBasePreset = basePresets.find((preset: Preset) => String(preset.id) === basePresetId);
  const selectedBaseFilamentQuery = useQuery({
    queryKey: ['spool-form-base-filament', selectedBasePreset?.filament_id],
    queryFn: () => filamentsAPI.get(selectedBasePreset!.filament_id!),
    enabled: mode === 'create'
      && selectedBasePreset?.filament_id != null
      && !presetFilaments.some((item) => item.id === selectedBasePreset.filament_id),
    staleTime: 60_000,
  });
  const baseFilament = filamentOptions.find(item => item.id === baseFilamentId)
    ?? selectedBaseFilamentQuery.data
    ?? (selectedMaterial?.id === baseFilamentId ? selectedMaterial : null);
  const colorMaterialDraft = useMemo(() => isAddingColor && baseFilament ? {
    brandId: baseFilament.brand_id,
    brandName: baseFilament.brand_name ?? undefined,
    materialType: baseFilament.material_type,
    name: baseFilament.line_name || baseFilament.name,
    diameter: baseFilament.diameter,
    lineId: baseFilament.line_id ?? undefined,
    requireColor: true,
  } : stationTagMaterialDraft, [baseFilament, isAddingColor, stationTagMaterialDraft]);
  const colorVariantsQuery = useQuery({
    queryKey: ['spool-form-color-variants', baseFilamentId],
    queryFn: () => filamentsAPI.colorVariants(baseFilamentId!),
    enabled: mode === 'create' && !!basePresetId && baseFilamentId !== null,
    staleTime: 60_000,
  });
  const colorOptions = useMemo(() => {
    if (!baseFilament) return [];
    const byId = new Map<number, { id: number; name: string; color_name: string | null; color_hex: string | null }>();
    byId.set(baseFilament.id, {
      id: baseFilament.id,
      name: baseFilament.name,
      color_name: baseFilament.color_name,
      color_hex: baseFilament.color_hex,
    });
    for (const variant of colorVariantsQuery.data ?? []) byId.set(variant.id, variant);
    return [...byId.values()].map(variant => ({
      value: String(variant.id),
      label: [variant.color_name || variant.name, variant.color_hex].filter(Boolean).join(' · '),
    }));
  }, [baseFilament, colorVariantsQuery.data]);
  const selectedTargetId = Number(colorVariantId || filamentId) || null;
  const selectedTargetQuery = useQuery({
    queryKey: ['spool-form-target-filament', selectedTargetId],
    queryFn: () => filamentsAPI.get(selectedTargetId!),
    enabled: mode === 'create' && !!selectedTargetId && selectedTargetId !== baseFilament?.id,
    staleTime: 60_000,
  });
  const selectedFilament = selectedTargetQuery.data
    ?? filamentOptions.find(item => String(item.id) === filamentId)
    ?? (baseFilament?.id === selectedTargetId ? baseFilament : undefined);
  const packagingWeights = useMemo(
    () => singleSpoolWeights(selectedFilament?.packagings),
    [selectedFilament?.packagings],
  );
  const selectCatalogMaterial = (item: Filament | null) => {
    basePresetRestoreRef.current = null;
    setSelectedMaterial(item);
    setFilamentId(item ? String(item.id) : '');
    setBaseFilamentId(item?.id ?? null);
    setBasePresetId('');
    setColorVariantId(item ? String(item.id) : '');
    setIsAddingColor(false);
    setSource('manual');
    setQrSuccess(null);
    setQrError(null);
    setErrorText(null);
    setIsMaterialFormOpen(false);
  };

  const selectAddedColorMaterial = (item: Filament) => {
    setFilamentId(String(item.id));
    setColorVariantId(String(item.id));
    if (baseFilamentId !== null) {
      void queryClient.invalidateQueries({ queryKey: ['spool-form-color-variants', baseFilamentId] });
    }
    setSource('manual');
    setErrorText(null);
    setIsAddingColor(false);
    setIsMaterialFormOpen(false);
  };

  const clearBasePreset = useCallback(() => {
    const previous = basePresetRestoreRef.current;
    if (!previous) return;
    setBasePresetId('');
    setBaseFilamentId(previous.baseFilamentId);
    setColorVariantId(previous.colorVariantId);
    setFilamentId(previous.filamentId);
    setSelectedMaterial(previous.selectedMaterial);
    setSource(previous.source);
    basePresetRestoreRef.current = null;
  }, []);

  const releaseCamera = useCallback(() => {
    cameraRequest.current += 1;
    isCameraScanningRef.current = false;
    if (cameraFrameRef.current !== null) {
      cancelAnimationFrame(cameraFrameRef.current);
      cameraFrameRef.current = null;
    }
    cameraDetectorRef.current = null;
    if (cameraStreamRef.current) {
      cameraStreamRef.current.getTracks().forEach((track) => track.stop());
      cameraStreamRef.current = null;
    }
    if (videoRef.current) {
      videoRef.current.srcObject = null;
    }
  }, []);

  const stopCameraScan = () => {
    releaseCamera();
    setIsCameraBusy(false);
    setIsCameraReady(false);
    setIsCameraOpen(false);
  };

  useEffect(() => releaseCamera, [releaseCamera]);

  const resolveQrCode = useCallback(async (rawCode: string) => {
    const shortCode = extractQrShortCode(rawCode);
    if (!shortCode) {
      setQrError(t('profilePage.spoolAddModal.scanQrInvalid'));
      return;
    }

    setQrBusy(true);
    setQrError(null);
    setQrSuccess(null);
    try {
      const response = await qrAPI.scan(shortCode);
      if (!response?.filament) {
        setQrError(t('profilePage.spoolAddModal.scanQrNoFilament'));
        return;
      }
      setQrScanResult(response);
    } catch (error) {
      setQrError(translateApiError(t, apiErrorDetail(error)));
    } finally {
      setQrBusy(false);
    }
  }, [t]);

  // A read tag fills the form: a tag of another spool offers that spool, a
  // FilamentHub address picks the material like a scanned QR code, and factory
  // data picks the catalog material it names, with the roll's weights.
  const applyStationTag = useCallback(async ({ tag, identity }: StationTagIntake) => {
    setQrError(null);
    setQrSuccess(null);
    setStationTagSpoolId(null);
    setStationTagFacts(null);
    if (identity.status === 'matched' && identity.spool_id !== null) {
      setStationTag(null);
      setStationTagSpoolId(identity.spool_id);
      setQrError(t('edgeTags.tagInUse'));
      return;
    }
    setStationTag(tag);
    clearBasePreset();
    const decoded = identity.decoded;
    if (identity.format && decoded) {
      setStationTagFacts({ format: identity.format, decoded, inCatalog: identity.filament_id != null });
      if (identity.filament_id != null) {
        const filament = await filamentsAPI.get(identity.filament_id);
        setSelectedMaterial(filament);
        setFilamentId(String(filament.id));
        basePresetRestoreRef.current = null;
        setBaseFilamentId(filament.id);
        setBasePresetId('');
        setColorVariantId(String(filament.id));
        setSource('catalog');
        if (!initialWeightEditedRef.current && filament.spool_weight && filament.spool_weight > 0) {
          setInitialWeight(String(filament.spool_weight));
        }
      }
      const rollWeight = decoded.initial_weight ?? decoded.weight;
      if (!initialWeightEditedRef.current && rollWeight && rollWeight > 0) {
        setInitialWeight(formatDecimalInput(rollWeight));
      }
      if (!usedWeightEditedRef.current && decoded.used_weight != null && decoded.used_weight >= 0) {
        setUsedWeight(formatDecimalInput(decoded.used_weight));
      }
      return;
    }
    if (tag.uri && extractQrShortCode(tag.uri)) await resolveQrCode(tag.uri);
  }, [clearBasePreset, resolveQrCode, t]);

  const showStationTagError = useCallback((error: unknown) => {
    const detail = (error as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail;
    setQrError(edgeTagStationErrorText(t, error) ?? translateApiError(t, detail));
  }, [t]);

  const readStationTag = () => {
    setQrError(null);
    setQrSuccess(null);
    edgeStation.run(async (station) => applyStationTag(await identifyStationTag(await station.read())))
      .catch(showStationTagError);
  };

  useEffect(() => {
    if (mode !== 'create' || !initialStationTag || appliedStationTagRef.current === initialStationTag) return;
    appliedStationTagRef.current = initialStationTag;
    void applyStationTag(initialStationTag).catch(showStationTagError);
  }, [initialStationTag, mode, applyStationTag, showStationTagError]);

  const linkStationTag = async (spoolId: number) => {
    const tag = stationTag;
    if (!tag) return;
    try {
      await spoolTagsAPI.link(spoolId, {
        uid: tag.uid,
        technology: 'nfc',
        format: stationTagFacts?.format ?? tag.type,
      });
    } catch (error) {
      toast.warning(t('edgeTags.linkAfterCreateFailed', {
        reason: translateApiError(t, apiErrorDetail(error)),
      }), undefined, 'spool-tags');
      return;
    }
    // A blank tag gets the new spool's address right away, so a phone opens
    // the spool from it. A tag with another address or with factory data is
    // left as it is. Only a station still connected is used: choosing a port
    // again needs a click.
    if (!isWritableTag(tag) || tag.uri || stationTagFacts || edgeStation.status !== 'ready') return;
    try {
      await edgeStation.run(async (station) => {
        const identity = await spoolQrAPI.issue(spoolId);
        await writeSpoolUri(station, tag, spoolTagUris(identity.target_url, identity.short_code, window.location.origin));
      });
      toast.success(t('edgeTags.written'), undefined, 'spool-tags');
    } catch (error) {
      const detail = (error as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail;
      toast.warning(t('edgeTags.writeAfterCreateFailed', {
        reason: edgeTagStationErrorText(t, error) ?? translateApiError(t, detail),
      }), undefined, 'spool-tags');
    }
  };

  const startCameraScan = async () => {
    setQrError(null);
    setQrSuccess(null);

    if (!navigator.mediaDevices?.getUserMedia) {
      setQrError(t('profilePage.spoolAddModal.scanQrCameraNotSupported'));
      return;
    }

    setIsCameraBusy(true);
    setIsCameraOpen(true);
    const request = ++cameraRequest.current;

    try {
      const decode = await createQrFrameDecoder();
      if (request !== cameraRequest.current) return;

      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: 'environment' } },
        audio: false,
      });
      if (request !== cameraRequest.current) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      cameraStreamRef.current = stream;

      if (videoRef.current) {
        videoRef.current.srcObject = stream;
        await videoRef.current.play();
      }
      if (request !== cameraRequest.current) return;

      cameraDetectorRef.current = decode;
      isCameraScanningRef.current = true;
      setIsCameraReady(true);

      let lastDecodeAt = 0;
      const scanFrame = async (now: number) => {
        if (!isCameraScanningRef.current || request !== cameraRequest.current) {
          return;
        }

        const video = videoRef.current;
        const decoder = cameraDetectorRef.current;

        if (!video || !decoder || video.readyState < 2) {
          cameraFrameRef.current = requestAnimationFrame((ts) => {
            void scanFrame(ts);
          });
          return;
        }

        // Throttle to ~8 decodes/sec — ample for QR, keeps the device cool.
        if (now - lastDecodeAt >= 120) {
          lastDecodeAt = now;
          try {
            const rawValue = await decoder(video);
            if (!isCameraScanningRef.current || request !== cameraRequest.current) {
              return;
            }
            if (rawValue) {
              stopCameraScan();
              await resolveQrCode(rawValue);
              return;
            }
          } catch {
            // Игнорируем временные ошибки декодирования и продолжаем цикл.
          }
        }

        cameraFrameRef.current = requestAnimationFrame((ts) => {
          void scanFrame(ts);
        });
      };

      cameraFrameRef.current = requestAnimationFrame((ts) => {
        void scanFrame(ts);
      });
    } catch (error) {
      if (request !== cameraRequest.current) return;
      const apiErr = asApiError(error);
      stopCameraScan();
      if (apiErr?.name === 'NotAllowedError' || apiErr?.name === 'PermissionDeniedError') {
        setQrError(t('profilePage.spoolAddModal.scanQrCameraPermissionDenied'));
      } else if (apiErr?.message === 'qr-decoder-unavailable') {
        setQrError(t('profilePage.spoolAddModal.scanQrCameraNotSupported'));
      } else {
        setQrError(translateApiError(t, apiErrorDetail(error)));
      }
    } finally {
      if (request === cameraRequest.current) setIsCameraBusy(false);
    }
  };

  const handlePasteQrFromClipboard = async () => {
    setQrError(null);
    try {
      if (!navigator.clipboard?.readText) {
        setQrError(t('profilePage.spoolAddModal.scanQrPasteFailed'));
        return;
      }
      const text = await navigator.clipboard.readText();
      if (!text.trim()) {
        setQrError(t('profilePage.spoolAddModal.scanQrInvalid'));
        return;
      }
      setQrInput(text);
      await resolveQrCode(text);
    } catch {
      setQrError(t('profilePage.spoolAddModal.scanQrPasteFailed'));
    }
  };

  const applyQrScanResult = () => {
    if (!qrScanResult) {
      return;
    }
    const filament = qrScanResult.filament;
    setSelectedMaterial(filament);
    setFilamentId(String(filament.id));
    basePresetRestoreRef.current = null;
    setBaseFilamentId(filament.id);
    setBasePresetId('');
    setColorVariantId(String(filament.id));
    setSource('qr');
    if (filament.spool_weight && filament.spool_weight > 0) {
      setInitialWeight(String(filament.spool_weight));
    }
    setQrInput('');
    stopCameraScan();
    setIsQrPanelOpen(false);
    setQrScanResult(null);
    setQrSuccess(t('profilePage.spoolAddModal.scanQrSuccess'));
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (saving) return;
    if (useCatalogPicker && !selectedFilament) {
      setErrorText(t('profilePage.spoolAddModal.catalogRequired'));
      return;
    }
    if (basePresetId && !selectedFilament) {
      setErrorText(t('profilePage.spoolAddModal.catalogRequired'));
      return;
    }
    setErrorText(null);
    const parsedInitialInput = parseDecimalInput(initialWeight);
    const parsedUsedInput = parseDecimalInput(usedWeight || '0');
    const parsedInitial = mode === 'edit' && spool && !initialWeightEditedRef.current
      ? spool.initial_weight_g
      : parsedInitialInput;
    const parsedUsed = mode === 'edit' && spool && !usedWeightEditedRef.current
      ? spool.used_weight_g
      : parsedUsedInput;

    if (!Number.isFinite(parsedInitial) || parsedInitial <= 0 || parsedInitial > 10_000) {
      setErrorText(t('profilePage.spoolActions.invalidInitialWeight'));
      return;
    }
    if (!Number.isFinite(parsedUsed) || parsedUsed < 0 || parsedUsed > 10_000) {
      setErrorText(t('profilePage.spoolActions.invalidUsedWeight'));
      return;
    }
    if (parsedUsed > parsedInitial) {
      setErrorText(t('profilePage.spoolActions.usedGreaterThanInitial'));
      return;
    }
    if (mode === 'create' && parsedUsed === parsedInitial) {
      setErrorText(t('profilePage.spoolActions.emptyOnCreate'));
      return;
    }
    const parsedQuantity = mode === 'create' && !slotTag ? Number(quantity) : 1;
    if (!Number.isInteger(parsedQuantity) || parsedQuantity < 1 || parsedQuantity > batchLimit) {
      setErrorText(t('profilePage.spoolAddModal.invalidQuantity', { max: batchLimit }));
      return;
    }

    setSaving(true);
    try {
      const parsedPrice = price !== '' ? parseFloat(price) : null;
      const savedPrice = parsedPrice != null && Number.isFinite(parsedPrice) ? parsedPrice : null;
      if (mode === 'edit' && spool) {
        const payload: SpoolUpdatePayload = {
          ...(Number(filamentId) || null) !== spool.filament_id
            ? { filament_id: Number(filamentId) || null }
            : {},
          // Only a stated used amount is a balance check; a label-weight edit
          // must not look like one to the usage ledger.
          ...(initialWeightEditedRef.current ? { initial_weight_g: parsedInitial } : {}),
          ...(usedWeightEditedRef.current ? { used_weight_g: parsedUsed } : {}),
          ...(initialWeightEditedRef.current || usedWeightEditedRef.current
            ? { expected_initial_weight_g: spool.initial_weight_g }
            : {}),
          ...(usedWeightEditedRef.current ? { expected_used_weight_g: spool.used_weight_g } : {}),
          ...(savedPrice !== spool.price
            ? {
              price: savedPrice,
              currency: savedPrice == null ? null : priceCurrencyCode,
            }
            : {}),
          ...(state !== spool.state ? { state } : {}),
          ...(lotNr || null) !== spool.lot_nr ? { lot_nr: lotNr || null } : {},
          ...(comment || null) !== spool.comment ? { comment: comment || null } : {},
        };
        await spoolsAPI.update(spool.id, payload);
        queryClient.invalidateQueries({ queryKey: ['user-spools'] });
        onSaved();
      } else {
        const payload = {
          filament_id: filamentId ? Number(filamentId) : null,
          initial_weight_g: parsedInitial,
          used_weight_g: parsedUsed,
          price: savedPrice,
          currency: savedPrice == null ? null : priceCurrencyCode,
          state: initialPlacement !== 'ask' ? 'shelf' : state,
          source,
          lot_nr: lotNr || null,
          comment: comment || null,
        };
        if (slotTag) {
          const tag = await readSlotTagForNewSpool(slotTag);
          await spoolsAPI.createFromTag({
            ...payload,
            ...(basePresetId ? { base_preset_id: Number(basePresetId) } : {}),
            state: 'shelf',
            tag,
          });
          void queryClient.invalidateQueries({ queryKey: ['user-spools'] });
          void queryClient.invalidateQueries({ queryKey: ['spool-tags'] });
          void queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
          toast.success(t('spoolTags.linked'));
          onSaved();
          return;
        }
        let newSpool: UserSpool;
        if (basePresetId || parsedQuantity > 1) {
          const batch = {
            ...payload,
            ...(basePresetId ? { base_preset_id: Number(basePresetId) } : {}),
            state: parsedQuantity > 1 ? 'shelf' as const : payload.state,
            quantity: parsedQuantity,
            price_mode: priceMode,
          };
          const result = await spoolsAPI.createBatch({
            ...batch,
            idempotency_key: idempotencyKeyForAttempt(SPOOL_BATCH_ATTEMPT_KEY, 'spool-batch', batch),
          });
          const createdSpools = result.spools ?? [];
          if (parsedQuantity === 1) {
            newSpool = createdSpools[0];
            if (!newSpool) throw new Error('Spool batch response did not contain the created spool.');
            clearIdempotencyAttempt(SPOOL_BATCH_ATTEMPT_KEY);
          } else {
            clearIdempotencyAttempt(SPOOL_BATCH_ATTEMPT_KEY);
            // One tag identifies one spool, never a whole batch.
            if (stationTag) toast.info(t('edgeTags.batchNotLinked'), undefined, 'spool-tags');
            queryClient.invalidateQueries({ queryKey: ['user-spools'] });
            onSaved();
            return;
          }
        } else {
          newSpool = await spoolsAPI.create(payload);
        }
        await linkStationTag(newSpool.id);
        queryClient.invalidateQueries({ queryKey: ['user-spools'] });
        if (initialSlot) {
          setCreatedSpool(newSpool);
          setSelectedTargetKey(initialSlot.targetKey);
          setSelectedSlotId(String(initialSlot.slotId));
          setGateStep(true);
          return;
        }
        if (initialPlacement === 'shelf') {
          onSaved();
          return;
        }
        let availableTargets = feedTargets;
        if (!printersQuery.isSuccess) {
          const refreshed = await printersQuery.refetch();
          availableTargets = collectFeedTargets(refreshed.data ?? []);
        }
        if (availableTargets.length > 0 || initialPlacement === 'printer') {
          setCreatedSpool(newSpool);
          if (availableTargets.length === 1) {
            setSelectedTargetKey(availableTargets[0].key);
          }
          setGateStep(true);
        } else {
          onSaved();
        }
      }
    } catch (error) {
      setErrorText(error instanceof SlotTagChanged
        ? t('spoolTags.slotChanged')
        : translateApiError(t, apiErrorDetail(error)));
    } finally {
      setSaving(false);
    }
  };

  const handleAssignToGate = async () => {
    const target = feedTargets.find((item) => item.key === selectedTargetKey);
    const targetSlot = target?.slots.find((slot) => String(slot.id) === selectedSlotId);
    if (!createdSpool || !target || !targetSlot) return;
    setAssigning(true);
    setErrorText(null);
    try {
      const outcome = await assignMaterialSlot(target.printerId, target.materialSystemId, targetSlot.id, {
        expected_revision: targetSlot.assignment_revision,
        expected_spool_id: targetSlot.assignment?.spool_id ?? null,
        spool_id: createdSpool.id,
      });
      const notice = assignmentDeliveryNotice(outcome);
      if (notice) {
        toast[notice.tone](t(notice.key), undefined, ASSIGNMENT_DELIVERY_FEEDBACK_KEY);
      }
      queryClient.invalidateQueries({ queryKey: ['user-spools'] });
      queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
      onSaved();
    } catch (err) {
      if (apiErrorStatus(err) === 409) {
        await printersQuery.refetch();
      }
      setErrorText(translateApiError(t, apiErrorDetail(err)));
      setAssigning(false);
    }
  };

  const handlePutOnShelf = async () => {
    if (!createdSpool) return;
    setAssigning(true);
    setErrorText(null);
    try {
      await spoolsAPI.update(createdSpool.id, { state: 'shelf' });
      queryClient.invalidateQueries({ queryKey: ['user-spools'] });
      onSaved();
    } catch (err) {
      setErrorText(translateApiError(t, apiErrorDetail(err)));
      setAssigning(false);
    }
  };

  const inputCls = 'w-full bg-white/5 border border-white/20 rounded-lg px-3 py-2 text-white text-sm focus:outline-none focus:border-purple-500 placeholder-gray-500';
  const labelCls = 'block text-xs text-gray-400 mb-1';

  // A spool added for a slot is meant for that slot: assigning is the main action.
  const gatePrimaryCls = 'px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-sm font-medium transition-colors disabled:opacity-50';
  const gateSecondaryCls = 'px-4 py-2 rounded-lg border border-white/20 text-gray-200 text-sm font-medium hover:bg-white/10 disabled:opacity-50 transition-colors';
  if (gateStep && createdSpool) {
    const selectedTarget = feedTargets.find((item) => item.key === selectedTargetKey);
    const selectedTargetSlot = selectedTarget?.slots.find(
      (slot) => String(slot.id) === selectedSlotId,
    );
    return (
      <div className="glass-panel border border-white/20 rounded-2xl p-4 md:p-5 space-y-4 max-w-2xl mx-auto">
        <div className="flex items-center gap-2">
          <CheckCircle className="w-5 h-5 text-green-400 flex-shrink-0" />
          <h3 className="text-white font-semibold text-base">{t('profilePage.spoolGateStep.title')}</h3>
        </div>
        <p className="text-gray-400 text-sm">{t('profilePage.spoolGateStep.hint')}</p>

        <div className="space-y-3">
          {feedTargets.length === 0 && (
            <p className="rounded-lg border border-amber-400/20 bg-amber-400/10 px-3 py-2 text-xs text-amber-200">
              {t('profilePage.spoolGateStep.noTargets')}
            </p>
          )}
          {feedTargets.length > 1 ? (
            <div>
              <label className={labelCls}>{t('profilePage.spoolGateStep.systemLabel')}</label>
              <select
                aria-label={t('profilePage.spoolGateStep.systemLabel')}
                value={selectedTargetKey}
                onChange={(e) => { setSelectedTargetKey(e.target.value); setSelectedSlotId(''); }}
                className={inputCls}
              >
                <option value="">{t('profilePage.spoolGateStep.selectSystem')}</option>
                {feedTargets.map((target) => (
                  <option key={target.key} value={target.key}>
                    {`${target.printerName} · ${target.systemName}`}
                  </option>
                ))}
              </select>
            </div>
          ) : selectedTarget && (
            <p className="text-xs text-gray-400">
              {`${selectedTarget.printerName} · ${selectedTarget.systemName}`}
            </p>
          )}

          {selectedTarget && (
            <div>
              <label className={labelCls}>{t('profilePage.spoolGateStep.gateLabel')}</label>
              <div className="flex flex-wrap gap-2">
                {selectedTarget.slots.map((slot) => {
                  const occupied = slot.assignment?.spool_id != null;
                  const slotLabel = materialSlotLabel(slot, selectedTarget.provider, t);
                  return (
                    <button
                      key={slot.id}
                      type="button"
                      onClick={() => setSelectedSlotId(String(slot.id))}
                      title={slotLabel}
                      aria-label={slotLabel}
                      className={`relative min-w-10 h-10 rounded-lg border px-2 text-xs font-semibold whitespace-nowrap transition-colors ${
                        selectedSlotId === String(slot.id)
                          ? 'border-purple-500 bg-purple-500/30 text-purple-200'
                          : 'border-white/20 bg-white/5 text-gray-300 hover:bg-white/10'
                      }`}
                    >
                      {slotLabel}
                      {occupied && (
                        <span
                          title={t('profilePage.spoolGateStep.slotOccupied')}
                          className="absolute right-1 top-1 h-1.5 w-1.5 rounded-full bg-amber-400"
                        />
                      )}
                    </button>
                  );
                })}
              </div>
              {selectedTargetSlot?.assignment?.spool_id != null && (
                <p className="mt-2 text-xs text-amber-300">
                  {t('presetSlots.modal.replaceWarning', {
                    spool: `#${selectedTargetSlot.assignment.spool_id}`,
                  })}
                </p>
              )}
            </div>
          )}
        </div>

        {errorText && <p className="text-red-400 text-xs">{errorText}</p>}

        <div className="flex flex-wrap gap-2 pt-1">
          <button
            type="button"
            onClick={handlePutOnShelf}
            disabled={assigning}
            className={initialSlot ? gateSecondaryCls : gatePrimaryCls}
          >
            {t('profilePage.spoolGateStep.skip')}
          </button>
          <button
            type="button"
            onClick={handleAssignToGate}
            disabled={assigning || !selectedTarget || selectedSlotId === ''}
            className={`inline-flex items-center justify-center gap-1.5 ${initialSlot ? gatePrimaryCls : gateSecondaryCls}`}
          >
            {assigning && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            {t('profilePage.spoolGateStep.assign')}
          </button>
        </div>
      </div>
    );
  }

  const batchCount = Number(quantity);
  const isBatch = mode === 'create' && Number.isInteger(batchCount) && batchCount > 1 && batchCount <= batchLimit;
  const quantityOverLimit = mode === 'create' && batchCount > batchLimit;
  const priceFractionDigits = currencies?.find(currency => currency.code === priceCurrencyCode)?.decimals;
  const priceStep = isBatch && priceMode === 'total' && priceFractionDigits !== undefined
    ? 10 ** -priceFractionDigits
    : 'any';
  const batchPreview = (() => {
    if (!isBatch) return null;
    const money = (amount: number) => `${amount.toLocaleString(i18n.language, {
      minimumFractionDigits: priceFractionDigits,
      maximumFractionDigits: priceMode === 'per_spool' ? 4 : priceFractionDigits,
    })} ${priceCurrency}`;
    const head = t('profilePage.spoolAddModal.previewCreate', {
      count: batchCount,
      weight: formatDecimalInput(parseDecimalInput(initialWeight) || 0),
    });
    const parsedPrice = price !== '' ? Number(price) : NaN;
    if (!Number.isFinite(parsedPrice) || parsedPrice < 0) {
      return `${head} · ${t('profilePage.spoolAddModal.previewNoPrice')}`;
    }
    if (priceMode === 'per_spool') {
      const total = Number((parsedPrice * batchCount).toFixed(4));
      return `${head} · ${t('profilePage.spoolAddModal.previewPerSpool', { count: batchCount, price: money(parsedPrice), total: money(total) })}`;
    }
    // The catalogue lists active currencies only. Let the API validate a total
    // if the selected currency is missing or the catalogue has not loaded.
    if (priceFractionDigits === undefined) return head;
    if (Number(parsedPrice.toFixed(priceFractionDigits)) !== parsedPrice) {
      return `${head} · ${t('apiErrors.ERR_SPOOL_BATCH_PRICE_PRECISION', { decimals: priceFractionDigits })}`;
    }
    const shares = splitTotalPrice(parsedPrice, batchCount, priceFractionDigits)
      .map(share => `${money(share.amount)} × ${share.count}`)
      .join(', ');
    return `${head} · ${t('profilePage.spoolAddModal.previewTotal', { total: money(parsedPrice), shares })}`;
  })();

  const isMaterialPickStep = mode === 'create' && useCatalogPicker && !selectedFilament && !basePresetId;
  const parsedInitPreview = parseDecimalInput(initialWeight);
  const parsedUsedPreview = parseDecimalInput(usedWeight) ?? 0;
  const previewRemainingG = parsedInitPreview != null && parsedInitPreview > 0
    ? Math.max(0, parsedInitPreview - Math.max(0, parsedUsedPreview))
    : null;
  const previewRemainingPct = parsedInitPreview != null && parsedInitPreview > 0 && previewRemainingG != null
    ? Math.max(0, Math.min(100, Math.round((previewRemainingG / parsedInitPreview) * 100)))
    : 100;

  return (
    <>
    <form onSubmit={handleSubmit} className="rounded-2xl border border-white/15 bg-[#161923] p-5 md:p-6 space-y-4 max-w-2xl mx-auto shadow-2xl">
      {qrScanResult && (
        <QrScanResultModal
          result={qrScanResult}
          userId={user?.id ?? null}
          onClose={() => setQrScanResult(null)}
          onContinue={applyQrScanResult}
          continueLabel={t('qrScanResult.useForSpool')}
          onOpenOwnSpool={onOpenSpool}
        />
      )}
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-white/10 pb-3.5">
        <div>
          <p className="text-[11px] font-bold uppercase tracking-wider text-purple-300">
            {t('profilePage.tabs.spools')}
          </p>
          <h3 className="mt-0.5 text-xl font-bold text-white">
            {mode === 'edit' ? t('profilePage.spoolEditModal.title') : t('profilePage.spoolAddModal.title')}
          </h3>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {!slotTag && mode === 'create' && edgeStation.supported && (
            <button
              type="button"
              onClick={readStationTag}
              disabled={qrBusy || stationBusy}
              className="inline-flex items-center gap-1.5 rounded-xl border border-cyan-400/30 bg-cyan-400/10 px-2.5 py-1.5 text-xs font-medium text-cyan-100 hover:bg-cyan-400/20 transition-colors disabled:opacity-60"
            >
              {stationBusy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Nfc className="w-3.5 h-3.5" />}
              <span>{t('edgeTags.readForNewSpool')}</span>
            </button>
          )}
          {!slotTag && (
            <button
              type="button"
              onClick={() => {
                if (isQrPanelOpen) stopCameraScan();
                setIsQrPanelOpen(!isQrPanelOpen);
              }}
              className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.04] px-2.5 py-1.5 text-xs font-medium text-purple-100 hover:bg-white/10 transition-colors"
            >
              <QrCode className="w-3.5 h-3.5" />
              <span>{t('profilePage.spoolAddModal.scanQr')}</span>
            </button>
          )}
          <button
            type="button"
            onClick={onCancel}
            aria-label={t('common.close')}
            className="rounded-xl border border-white/10 bg-white/[0.04] p-1.5 text-gray-400 transition hover:bg-white/10 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      <div>

        {edgeStation.status === 'connecting' && (
          <p className="mb-2 text-xs text-gray-400">{t('edgeTags.connecting')}</p>
        )}
        {stationTag && stationTagFacts && (
          <div className="mb-2 rounded-lg border border-cyan-400/20 bg-cyan-400/5 px-3 py-2 text-xs text-cyan-100">
            <p className="flex flex-wrap items-center gap-1.5">
              <span className="font-medium">{t('edgeTags.factoryTag', { format: tagFormatLabel(stationTagFacts.format) })}</span>
              {stationTagFacts.decoded.color_hex && (
                <span
                  className="inline-block h-3 w-3 rounded-full border border-white/30"
                  style={{ backgroundColor: `#${stationTagFacts.decoded.color_hex.slice(0, 6)}` }}
                />
              )}
              <span>{stationTagFactsText(stationTagFacts.decoded)}</span>
            </p>
            <p className="mt-1 text-cyan-200/80">
              {t(stationTagFacts.inCatalog ? 'edgeTags.factoryTagMatched' : 'edgeTags.factoryTagNoMatch')}
            </p>
          </div>
        )}
        {stationTag && !stationTagFacts && (
          <p className="mb-2 text-xs text-cyan-200">{t(isWritableTag(stationTag) && !stationTag.uri ? 'edgeTags.newBlankSpoolTag' : 'edgeTags.newSpoolTag', { uid: stationTag.uid })}</p>
        )}

        {isQrPanelOpen && (
          <div className="mb-3 p-3 bg-white/5 border border-white/10 rounded-lg space-y-2">
            <p className="text-xs text-gray-400">{t('profilePage.spoolAddModal.scanQrHint')}</p>

            {/* Мобила: камера — основной способ */}
            {cameraScanAvailable && isTouchDevice && (
              <button
                type="button"
                onClick={() => {
                  if (isCameraOpen) {
                    stopCameraScan();
                    return;
                  }
                  void startCameraScan();
                }}
                disabled={isCameraBusy}
                className="w-full inline-flex items-center justify-center gap-2 px-3 py-2.5 rounded-md bg-purple-600/80 hover:bg-purple-600 text-white text-sm font-medium transition-colors disabled:opacity-60"
              >
                {isCameraBusy ? <Loader2 className="w-4 h-4 animate-spin" /> : <Camera className="w-4 h-4" />}
                <span>{isCameraOpen ? t('profilePage.spoolAddModal.scanQrCameraStop') : t('profilePage.spoolAddModal.scanQrCameraStart')}</span>
              </button>
            )}

            {/* Превью камеры */}
            {cameraScanAvailable && isCameraOpen && (
              <div className="rounded-lg overflow-hidden border border-white/15 bg-black/30">
                <video ref={videoRef} className="w-full max-h-64 object-cover" playsInline muted autoPlay />
                <div className="px-3 py-2 text-xs text-gray-300 border-t border-white/10">
                  <p>{isCameraReady ? t('profilePage.spoolAddModal.scanQrCameraHint') : t('profilePage.spoolAddModal.scanQrCameraStarting')}</p>
                </div>
              </div>
            )}

            {/* Ручной ввод кода — основной на ПК, запасной на мобиле */}
            {cameraScanAvailable && isTouchDevice && (
              <p className="text-[11px] text-gray-500 pt-1">{t('profilePage.spoolAddModal.scanQrOrEnterCode')}</p>
            )}
            <input
              type="text"
              value={qrInput}
              onChange={(e) => setQrInput(e.target.value)}
              placeholder={t('profilePage.spoolAddModal.scanQrPlaceholder')}
              className={inputCls}
              disabled={qrBusy}
            />
            <div className="flex gap-2 flex-wrap">
              <button
                type="button"
                onClick={() => resolveQrCode(qrInput)}
                disabled={qrBusy}
                className="inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-md bg-purple-600/80 hover:bg-purple-600 text-white text-xs font-medium transition-colors disabled:opacity-60"
              >
                {qrBusy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <QrCode className="w-3.5 h-3.5" />}
                <span>{t('profilePage.spoolAddModal.scanQrApply')}</span>
              </button>
              <button
                type="button"
                onClick={handlePasteQrFromClipboard}
                disabled={qrBusy}
                className="px-3 py-2 rounded-md border border-white/20 text-gray-300 text-xs hover:bg-white/10 transition-colors disabled:opacity-60"
              >
                {t('profilePage.spoolAddModal.scanQrPaste')}
              </button>
              {/* ПК: камера доступна, но второстепенно (вебкой неудобно) */}
              {cameraScanAvailable && !isTouchDevice && (
                <button
                  type="button"
                  onClick={() => {
                    if (isCameraOpen) {
                      stopCameraScan();
                      return;
                    }
                    void startCameraScan();
                  }}
                  disabled={isCameraBusy}
                  className="px-3 py-2 rounded-md border border-white/20 text-gray-400 text-xs hover:bg-white/10 transition-colors disabled:opacity-60 inline-flex items-center gap-1.5"
                >
                  {isCameraBusy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Camera className="w-3.5 h-3.5" />}
                  <span>{isCameraOpen ? t('profilePage.spoolAddModal.scanQrCameraStop') : t('profilePage.spoolAddModal.scanQrCameraStart')}</span>
                </button>
              )}
            </div>
            {!cameraScanAvailable && (
              <p className="text-[11px] text-gray-500">{t('profilePage.spoolAddModal.scanQrUsePhoneHint')}</p>
            )}
          </div>
        )}

        {useCatalogPicker ? (
          <SpoolMaterialPicker
            // A tag whose material the catalog lacks starts the search with what it names.
            key={stationTagSearch}
            initialSearch={stationTagSearch}
            selected={(basePresetId ? selectedFilament : selectedMaterial) ?? undefined}
            shelfSpools={shelfSpools}
            presetMaterials={presetFilaments}
            draftPresetsWithoutMaterial={unlinkedDraftPresets}
            onResolveDraftPreset={setResolvingDraftPreset}
            previewRemainingPct={previewRemainingPct}
            onSelect={selectCatalogMaterial}
             onCreate={() => {
               setIsAddingColor(false);
               setIsMaterialFormOpen(true);
             }}
          />
        ) : (
          <>
            <Dropdown
              value={filamentId}
              options={groupedFilamentOptions}
              onChange={(next) => {
                 const material = filamentOptions.find(item => String(item.id) === String(next)) ?? null;
                 setFilamentId(String(next));
                 setSelectedMaterial(material);
                 setBaseFilamentId(material?.id ?? null);
                 setBasePresetId('');
                 setColorVariantId(material ? String(material.id) : '');
                setSource('manual');
              }}
              placeholder={t('profilePage.spoolAddModal.filamentPlaceholder')}
              filterable
            />
            {filamentOptions.length === 0 && (
              <p className="mt-1 text-xs text-gray-500">{t('profilePage.spoolAddModal.noPresetFilaments')}</p>
            )}
          </>
        )}
         {mode === 'create' && !stationTag && basePresets.length > 0 && (
           <div className="space-y-3 rounded-lg border border-white/10 bg-white/[0.03] p-3">
             <div>
               <label className="mb-1 block text-xs text-gray-300">{t('profilePage.spoolAddModal.basePreset')}</label>
               <Dropdown
                 value={basePresetId}
                 options={[
                   { value: '', label: t('profilePage.spoolAddModal.noBasePreset') },
                   ...basePresets.map((preset: Preset) => ({
                     value: String(preset.id),
                     label: [
                       preset.name,
                       presetFilaments.find((material) => material.id === preset.filament_id)?.name,
                       preset.active ? '' : t('profilePage.spoolAddModal.draftPreset'),
                     ].filter(Boolean).join(' · '),
                   })),
                 ]}
                 onChange={(next) => {
                   const value = String(next);
                   if (!value) {
                     clearBasePreset();
                     return;
                   }
                   if (!basePresetId) {
                     basePresetRestoreRef.current = {
                       filamentId,
                       selectedMaterial,
                       baseFilamentId,
                       colorVariantId,
                       source,
                     };
                   }
                   setBasePresetId(value);
                   const preset = basePresets.find((item: Preset) => String(item.id) === value);
                   const sourceFilamentId = preset?.filament_id ?? null;
                   setBaseFilamentId(sourceFilamentId);
                   setColorVariantId(sourceFilamentId ? String(sourceFilamentId) : '');
                   setFilamentId(sourceFilamentId ? String(sourceFilamentId) : '');
                   if (sourceFilamentId && String(sourceFilamentId) !== filamentId) setSource('manual');
                 }}
                 placeholder={t('profilePage.spoolAddModal.noBasePreset')}
               />
             </div>
             {basePresetId && baseFilament && (
               <div>
                 <label className="mb-1 block text-xs text-gray-300">{t('profilePage.spoolAddModal.spoolColor')}</label>
                 <Dropdown
                   value={colorVariantId || String(baseFilament.id)}
                   options={colorOptions}
                   onChange={(next) => {
                     const value = String(next);
                     setColorVariantId(value);
                     setFilamentId(value);
                     setSource(basePresetRestoreRef.current?.filamentId === value
                       ? basePresetRestoreRef.current.source
                       : 'manual');
                   }}
                   placeholder={t('profilePage.spoolAddModal.spoolColor')}
                 />
                 {colorVariantsQuery.isError && (
                   <p className="mt-1 text-xs text-red-300">{t('profilePage.spoolAddModal.colorsLoadError')}</p>
                 )}
                 <button
                   type="button"
                   onClick={() => {
                     setIsAddingColor(true);
                     setIsMaterialFormOpen(true);
                   }}
                   className="mt-2 inline-flex items-center gap-1.5 text-xs text-purple-300 hover:text-purple-200"
                 >
                   <Plus className="h-3.5 w-3.5" />
                   {t('profilePage.spoolAddModal.addColor')}
                 </button>
                 <p className="mt-1 text-xs text-gray-500">{t('profilePage.spoolAddModal.basePresetPrivacy')}</p>
               </div>
             )}
           </div>
         )}
        {qrError && (
          <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-red-300 bg-red-500/10 border border-red-500/30 rounded-lg px-3 py-2">
            <p>{qrError}</p>
            {stationTagSpoolId !== null && onOpenSpool && (
              <button
                type="button"
                onClick={() => onOpenSpool(stationTagSpoolId)}
                className="shrink-0 rounded-md border border-white/20 px-2 py-1 text-gray-100 hover:bg-white/10 transition-colors"
              >
                {t('qrScanResult.openOwnSpool')}
              </button>
            )}
          </div>
        )}
        {qrSuccess && (!basePresetId || source === 'qr') && (
          <p className="mt-2 text-xs text-green-300 bg-green-500/10 border border-green-500/30 rounded-lg px-3 py-2">{qrSuccess}</p>
        )}
      </div>

      {!isMaterialPickStep && (
      <>
      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
        <div>
          <label className={labelCls}>{t('profilePage.spoolAddModal.initialWeight')}</label>
          <input aria-label={t('profilePage.spoolAddModal.initialWeight')} type="text" inputMode="decimal" pattern="[0-9]+([.,][0-9]+)?" value={initialWeight}
            onChange={e => {
              initialWeightEditedRef.current = true;
              setInitialWeight(e.target.value);
            }} className={inputCls} required />
          {packagingWeights.length > 1 && (
            <div className="mt-1.5 flex flex-wrap gap-1.5" aria-label={t('filamentPackaging.title')}>
              {packagingWeights.map(weight => (
                <button
                  key={weight}
                  type="button"
                  onClick={() => {
                    initialWeightEditedRef.current = true;
                    setInitialWeight(formatDecimalInput(weight));
                  }}
                  className={`rounded-md border px-2 py-0.5 text-xs transition-colors ${
                    parseDecimalInput(initialWeight) === weight
                      ? 'border-purple-400 bg-purple-600/40 text-white'
                      : 'border-white/15 bg-white/5 text-gray-300 hover:bg-white/10'
                  }`}
                >
                  {formatNetWeight(weight, t, i18n.language)}
                </button>
              ))}
            </div>
          )}
        </div>
        <div>
          <div className="flex items-center justify-between gap-2">
            <label className={labelCls}>{t('profilePage.spoolAddModal.usedWeight')}</label>
            {previewRemainingG != null && (
              <span className="mb-1 text-[11px] font-medium text-purple-200/80 tabular-nums">
                {Math.round(previewRemainingG)} {t('common.unitGram')} · {previewRemainingPct}%
              </span>
            )}
          </div>
          <input aria-label={t('profilePage.spoolAddModal.usedWeight')} type="text" inputMode="decimal" pattern="[0-9]+([.,][0-9]+)?" value={usedWeight}
            onChange={e => {
              usedWeightEditedRef.current = true;
              setUsedWeight(e.target.value);
            }} className={inputCls} />
        </div>
      </div>

      <p className="text-xs text-gray-400">
        {t('profilePage.spoolAddModal.balanceHint')}
      </p>

      <div className={`grid grid-cols-1 gap-3 ${mode === 'edit' ? 'md:grid-cols-2' : ''}`}>
        {mode === 'edit' && (
          <div>
            <label className={labelCls}>{t('profilePage.spoolAddModal.state')}</label>
            <select aria-label={t('profilePage.spoolAddModal.state')} value={state} onChange={e => setState(e.target.value as SpoolState)} className={inputCls}>
              {(['shelf', 'active', 'archived', 'empty'] as const).map(s => (
                <option key={s} value={s}>{t(`profilePage.spoolState.${s}`)}</option>
              ))}
            </select>
          </div>
        )}

        <div className={mode === 'create' ? 'flex flex-wrap items-end gap-3' : ''}>
          {mode === 'create' && !slotTag && (
            <div className="w-28">
              <label className={labelCls}>{t('profilePage.spoolAddModal.quantity')}</label>
              <input aria-label={t('profilePage.spoolAddModal.quantity')} type="number" min="1" max={batchLimit} step="1" value={quantity}
                onChange={e => setQuantity(e.target.value)} className={inputCls} />
            </div>
          )}
          <div className={mode === 'create' ? 'min-w-[12rem] flex-1' : ''}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label className={labelCls}>
                {t('profilePage.spoolAddModal.price', { currency: priceCurrency })}
              </label>
              {isBatch && (
                <div className="mb-1 inline-flex rounded-lg border border-white/15 p-0.5 text-[11px]">
                  {(['per_spool', 'total'] as const).map(option => (
                    <button key={option} type="button" onClick={() => setPriceMode(option)}
                      className={`rounded-md px-2 py-0.5 transition-colors ${priceMode === option ? 'bg-purple-600 text-white' : 'text-gray-400 hover:text-white'}`}>
                      {t(option === 'per_spool' ? 'profilePage.spoolAddModal.pricePerSpool' : 'profilePage.spoolAddModal.priceTotal')}
                    </button>
                  ))}
                </div>
              )}
            </div>
            <input aria-label={t('profilePage.spoolAddModal.price', { currency: priceCurrency })} type="number" min="0" step={priceStep} value={price}
              onChange={e => setPrice(e.target.value)}
              placeholder={t('profilePage.spoolAddModal.pricePlaceholder')} className={inputCls} />
          </div>
        </div>
      </div>

      {quantityOverLimit && (
        <p className="text-xs text-amber-200">{t('profilePage.spoolAddModal.invalidQuantity', { max: batchLimit })}</p>
      )}
      {batchPreview && (
        <p className="text-xs text-gray-300 bg-white/5 border border-white/10 rounded-lg px-3 py-2">{batchPreview}</p>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
        <div>
          <label className={labelCls}>{t('profilePage.spoolAddModal.lotNr')}</label>
          <input aria-label={t('profilePage.spoolAddModal.lotNr')} type="text" value={lotNr} onChange={e => setLotNr(e.target.value)}
            placeholder={t('profilePage.spoolAddModal.optional')} className={inputCls} />
        </div>
        <div>
          <label className={labelCls}>{t('profilePage.spoolAddModal.comment')}</label>
          <input aria-label={t('profilePage.spoolAddModal.comment')} type="text" value={comment} onChange={e => setComment(e.target.value)}
            placeholder={t('profilePage.spoolAddModal.optional')} className={inputCls} />
        </div>
      </div>
      </>
      )}

      {errorText && (
        <p role="alert" className="text-xs text-red-300 bg-red-500/10 border border-red-500/30 rounded-lg px-3 py-2">{errorText}</p>
      )}

      <div className="flex items-center justify-end gap-2 border-t border-white/10 pt-3.5">
        <button type="button" onClick={onCancel}
          className="px-4 py-2 rounded-xl border border-white/15 bg-white/[0.04] text-sm text-gray-200 hover:bg-white/10 transition-all">
          {t('profilePage.spoolAddModal.cancel')}
        </button>
        <button type="submit" disabled={saving || ((useCatalogPicker || !!basePresetId) && !selectedFilament)}
          className="inline-flex items-center justify-center gap-1.5 bg-purple-600 hover:bg-purple-500 text-white px-5 py-2 rounded-xl text-sm font-semibold shadow-lg shadow-purple-600/20 transition-all disabled:opacity-50">
          {saving ? (
            <Loader2 className="w-4 h-4 animate-spin" />
          ) : mode === 'edit' ? t('profilePage.spoolEditModal.submit') : t('profilePage.spoolAddModal.submit')}
        </button>
      </div>
    </form>
    {isMaterialFormOpen && (
      <Suspense fallback={null}>
        <CreatePresetModal
          isOpen
          materialOnly
          brandId={isAddingColor ? baseFilament?.brand_id : undefined}
          materialDraft={colorMaterialDraft}
          onClose={() => {
            setIsMaterialFormOpen(false);
            setIsAddingColor(false);
          }}
          onMaterialCreated={isAddingColor ? selectAddedColorMaterial : selectCatalogMaterial}
        />
      </Suspense>
    )}
    {resolvingDraftPreset && (
      <Suspense fallback={null}>
        <CreatePresetModal
          isOpen
          preset={resolvingDraftPreset}
          onClose={async () => {
            const draftId = resolvingDraftPreset.id;
            setResolvingDraftPreset(null);
            void queryClient.invalidateQueries({ queryKey: ['spool-form-user-preset-filaments', user?.id] });
            void queryClient.invalidateQueries({ queryKey: ['user-presets'] });
            try {
              const refreshed = await presetsAPI.get(draftId);
              if (refreshed?.filament_id) {
                const filament = await filamentsAPI.get(refreshed.filament_id);
                selectCatalogMaterial(filament);
              }
            } catch {
              // Draft remained unresolved or closed without saving
            }
          }}
        />
      </Suspense>
    )}
    </>
  );
};

interface UseSpoolFormProps {
  spool: UserSpool;
  onSaved: () => void;
  onCancel: () => void;
}

const MAX_MANUAL_USE_G = 5000;

const UseSpoolForm: React.FC<UseSpoolFormProps> = ({ spool, onSaved, onCancel }) => {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [remaining, setRemaining] = useState(() => Number(formatSpoolGrams(spool.remaining_weight_g)));
  const maxUse = Math.min(remaining, MAX_MANUAL_USE_G);
  const [deltaWeight, setDeltaWeight] = useState(() => String(Math.min(10, maxUse)));
  const [errorText, setErrorText] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorText(null);
    const parsedDelta = parseFloat(deltaWeight);

    if (!Number.isFinite(parsedDelta) || parsedDelta < 1e-9) {
      setErrorText(t('profilePage.spoolUseModal.invalidDelta'));
      return;
    }
    if (parsedDelta > MAX_MANUAL_USE_G) {
      setErrorText(t('profilePage.spoolUseModal.singleLimit', { weight: MAX_MANUAL_USE_G }));
      return;
    }
    if (parsedDelta > remaining) {
      setErrorText(t('profilePage.spoolUseModal.exceedsRemaining'));
      return;
    }

    setSaving(true);
    try {
      await spoolsAPI.use(spool.id, parsedDelta);
      queryClient.invalidateQueries({ queryKey: ['user-spools'] });
      onSaved();
    } catch (error) {
      const detail = apiErrorDetail(error);
      if (apiErrorStatus(error) === 409) {
        void queryClient.invalidateQueries({ queryKey: ['user-spools'] });
        const actual = (detail as { params?: { remaining_weight_g?: unknown } } | undefined)?.params?.remaining_weight_g;
        if (typeof actual === 'number' && Number.isFinite(actual) && actual >= 0) {
          const weight = formatSpoolGrams(actual);
          setRemaining(Number(weight));
          setErrorText(t('profilePage.spoolUseModal.remainingChanged', { weight }));
          return;
        }
      }
      setErrorText(translateApiError(t, detail));
    } finally {
      setSaving(false);
    }
  };

  const inputCls = 'w-full bg-white/5 border border-white/20 rounded-lg px-3 py-2 text-white text-sm focus:outline-none focus:border-purple-500 placeholder-gray-500';
  const labelCls = 'block text-xs text-gray-400 mb-1';

  return (
    <form onSubmit={handleSubmit} className="glass-panel border border-white/20 rounded-2xl p-4 md:p-5 space-y-4 max-w-xl mx-auto">
      <h3 className="text-white font-semibold text-base">{t('profilePage.spoolUseModal.title')}</h3>
      <p className="text-xs text-gray-400">
        {spool.filament?.name ?? t('profilePage.spoolNoFilament')} · {t('profilePage.spoolRemaining')}: {remaining} {t('common.unitGram')}
      </p>
      <div>
        <label className={labelCls}>{t('profilePage.spoolUseModal.deltaLabel')}</label>
        <input
          aria-label={t('profilePage.spoolUseModal.deltaLabel')}
          type="number"
          min="0.000000001"
          max={maxUse}
          step="any"
          value={deltaWeight}
          onChange={e => setDeltaWeight(e.target.value)}
          className={inputCls}
          required
        />
      </div>

      {remaining > MAX_MANUAL_USE_G && (
        <p className="text-xs text-gray-300">{t('profilePage.spoolUseModal.singleLimit', { weight: MAX_MANUAL_USE_G })}</p>
      )}
      {errorText && (
        <p role="alert" className="text-xs text-red-300 bg-red-500/10 border border-red-500/30 rounded-lg px-3 py-2">{errorText}</p>
      )}

      <div className="flex gap-2 pt-1">
        <button type="submit" disabled={saving || maxUse <= 0}
          className="flex-1 bg-gradient-to-r from-purple-600 to-pink-600 hover:from-purple-700 hover:to-pink-700 text-white py-2 rounded-lg text-sm font-medium transition-all disabled:opacity-60">
          {saving ? <Loader2 className="w-4 h-4 animate-spin mx-auto" /> : t('profilePage.spoolUseModal.submit')}
        </button>
        <button type="button" onClick={onCancel}
          className="px-4 py-2 rounded-lg border border-white/20 text-sm text-gray-300 hover:bg-white/10 transition-all">
          {t('profilePage.spoolUseModal.cancel')}
        </button>
      </div>
    </form>
  );
};

interface SpoolsTabProps {
  spools: UserSpool[];
  printerProfiles: Array<{ id: number; name: string }>;
  onRefetch: () => void;
  showNewcomerGuide: boolean;
  isAddOpen: boolean;
  setIsAddOpen: (v: boolean) => void;
  initialFilamentId?: number | null;
  initialSource?: 'manual' | 'qr';
  initialPlacement?: 'ask' | 'shelf' | 'printer';
  /** Spool to open for editing on arrival (deep link from a scanned personal QR). */
  openSpoolId?: number | null;
  onOpenSpoolHandled?: () => void;
  onResolveImport: (draftId: number) => void;
  onResolveCompatImport: (importId: number) => void;
}

export const SpoolsTab: React.FC<SpoolsTabProps> = ({
  spools,
  printerProfiles,
  onRefetch,
  showNewcomerGuide,
  isAddOpen,
  setIsAddOpen,
  initialFilamentId = null,
  initialSource = 'manual',
  initialPlacement = 'ask',
  openSpoolId = null,
  onOpenSpoolHandled,
  onResolveImport,
  onResolveCompatImport,
}) => {
  const { t } = useTranslation();
  const pluginEmbedded = isPluginEmbed();
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const spoolUiScope = uiScopeForUser(user?.id);
  const [spoolTab, setSpoolTab] = useState<SpoolTab>(
    () => readUiChoice(uiScopeForUser(user?.id), 'spoolTab', SPOOL_TABS, 'active'),
  );

  useEffect(() => {
    writeUiPreference(spoolUiScope, 'spoolTab', spoolTab);
  }, [spoolUiScope, spoolTab]);
  const [editingSpool, setEditingSpool] = useState<UserSpool | null>(null);
  const [usingSpool, setUsingSpool] = useState<UserSpool | null>(null);
  const [busySpoolId, setBusySpoolId] = useState<number | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [isHelpOpen, setIsHelpOpen] = useState(false);
  const [spoolsViewMode, setSpoolsViewMode] = useStoredViewMode(
    spoolViewPreferenceKey(pluginEmbedded),
    user?.id,
  );
  const [spoolSlotsSection, setSpoolSlotsSection] = useStoredUiChoice(
    pluginEmbedded ? 'plugin.spoolsPrinterSlotsSection' : 'profile.spoolsPrinterSlotsSection',
    user?.id,
    ['collapsed', 'expanded'] as const,
    'collapsed',
  );
  const [deletingSpoolId, setDeletingSpoolId] = useState<number | null>(null);
  const [spoolGroupMode, setSpoolGroupMode] = useStoredUiChoice(
    pluginEmbedded ? 'plugin.spoolsGroupMode' : 'profile.spoolsGroupMode',
    user?.id,
    SPOOL_GROUP_MODES,
    'flat',
  );
  const [spoolGrouping, setSpoolGrouping] = useStoredUiChoice(
    pluginEmbedded ? 'plugin.spoolsGrouping' : 'profile.spoolsGrouping',
    user?.id,
    SPOOL_GROUPINGS,
    'product',
  );
  const groupedByMaterial = spoolGroupMode === 'material';
  const collectionsQuery = useQuery({
    queryKey: spoolQueryKeys.collections(user?.id),
    queryFn: ({ signal }) => spoolsAPI.listCollections(signal),
    enabled: !!user?.id,
    staleTime: 60_000,
  });
  const collections = useMemo(() => collectionsQuery.data ?? [], [collectionsQuery.data]);
  const [folderFilter, setFolderFilter] = useSpoolFolderFilter(
    pluginEmbedded ? 'plugin.spoolsFolder' : 'profile.spoolsFolder',
    user?.id,
    collectionsQuery.data,
  );
  const folderFiltered = folderFilter !== 'all';
  const [folderPickerSpool, setFolderPickerSpool] = useState<UserSpool | null>(null);
  const stockAlerts = useStockAlertRules(user?.id);
  const [stockAlertTarget, setStockAlertTarget] = useState<StockAlertTarget | null>(null);

  // A free tag read from the toolbar, handed to the add form; every way the
  // form closes drops it, so the next add form starts clean.
  const [stationTagIntake, setStationTagIntake] = useState<StationTagIntake | null>(null);
  // A spool being added for a printer slot, from what the printer sees in it.
  const [slotIntake, setSlotIntake] = useState<SlotSpoolRequest | null>(null);
  const closeAddSpool = useCallback(() => {
    setIsAddOpen(false);
    setStationTagIntake(null);
    setSlotIntake(null);
  }, [setIsAddOpen]);

  const spoolOpenRequest = useRef(0);
  const showSpoolEditor = (target: UserSpool) => {
    closeAddSpool();
    setUsingSpool(null);
    setEditingSpool(target);
  };
  const showOpenError = (error: unknown) => setActionError(translateApiError(t, apiErrorDetail(error)));
  const openSpoolForEdit = async (spoolId: number) => {
    const request = ++spoolOpenRequest.current;
    try {
      const target = await spoolsAPI.get(spoolId);
      if (request === spoolOpenRequest.current) showSpoolEditor(target);
    } catch (error) {
      if (request === spoolOpenRequest.current) showOpenError(error);
    }
  };

  // Clearing the deep link changes the URL-dependent close handler, not the
  // requested spool. Use the current handler when the original read completes.
  const showLinkedSpool = useEffectEvent(showSpoolEditor);
  const showLinkedSpoolError = useEffectEvent(showOpenError);
  useEffect(() => {
    if (openSpoolId === null) return;
    const request = ++spoolOpenRequest.current;
    const controller = new AbortController();
    const { signal } = controller;
    void spoolsAPI.get(openSpoolId, signal).then((target) => {
      if (!signal.aborted && request === spoolOpenRequest.current) showLinkedSpool(target);
    }).catch((error: unknown) => {
      if (!signal.aborted && request === spoolOpenRequest.current) showLinkedSpoolError(error);
    }).finally(() => {
      if (!signal.aborted) onOpenSpoolHandled?.();
    });
    return () => controller.abort();
  }, [openSpoolId, onOpenSpoolHandled]);

  const stateFilters = useMemo(() => ({
    ...(spoolTab === 'archived'
      ? { state_group: 'archived' as const }
      : { state: spoolTab }),
    ...spoolFolderParams(folderFilter),
  }), [spoolTab, folderFilter]);
  const feedParams = useMemo(() => ({ limit: 24, ...stateFilters }), [stateFilters]);
  // The same list the slots panel reads: a spool's card says which slot holds it.
  const { data: slotPrinters } = useQuery({
    queryKey: ['physical-printers'],
    queryFn: ({ signal }) => physicalPrintersAPI.list(signal),
    enabled: !!user?.id,
    staleTime: 10_000,
  });
  const slotPlaces = useMemo(() => spoolSlotPlaces(slotPrinters), [slotPrinters]);
  const feedQuery = useInfiniteQuery({
    queryKey: spoolQueryKeys.feed(user?.id, feedParams),
    queryFn: ({ pageParam, signal }) => spoolsAPI.feed(
      { ...feedParams, cursor: pageParam },
      signal,
    ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    enabled: !!user?.id,
    staleTime: 60_000,
  });

  // the machines themselves live on the Printers tab.







  const handleDelete = (id: number) => {
    setDeletingSpoolId(id);
  };

  const performDeleteSpool = async (id: number) => {
    setDeletingSpoolId(null);
    setActionError(null);
    setBusySpoolId(id);
    try {
      await spoolsAPI.delete(id);
      queryClient.invalidateQueries({ queryKey: ['user-spools'] });
      onRefetch();
    } catch (error) {
      setActionError(translateApiError(t, apiErrorDetail(error)));
    } finally {
      setBusySpoolId(null);
    }
  };

  const handleStateChange = async (id: number, state: SpoolState) => {
    setActionError(null);
    setBusySpoolId(id);
    try {
      await spoolsAPI.update(id, { state });
      queryClient.invalidateQueries({ queryKey: ['user-spools'] });
      onRefetch();
    } catch (error) {
      setActionError(translateApiError(t, apiErrorDetail(error)));
    } finally {
      setBusySpoolId(null);
    }
  };

  const filteredSpools = useMemo(
    () => mergeSpoolFeedPages(feedQuery.data?.pages),
    [feedQuery.data?.pages],
  );
  // Another workshop member's spool is deleted by its owner or a workshop
  // administrator; the role is asked for only once such a spool is shown.
  const showsOthersSpools = filteredSpools.some((spool) => spool.owner_name);
  const workshopQuery = useQuery({
    queryKey: WORKSHOP_OVERVIEW_KEY,
    queryFn: ({ signal }) => workshopAPI.overview(signal),
    enabled: showsOthersSpools,
    staleTime: 60_000,
  });
  const isWorkshopAdmin = workshopQuery.data?.workshop?.my_role === 'admin';
  const mayDeleteSpool = (spool: UserSpool) => !spool.owner_name || isWorkshopAdmin;
  const feedSummary = feedQuery.data?.pages[0]?.summary;
  const spoolTabCounts = {
    shelf: feedSummary?.state_counts.shelf ?? 0,
    active: feedSummary?.state_counts.active ?? 0,
    archived: (feedSummary?.state_counts.archived ?? 0) + (feedSummary?.state_counts.empty ?? 0),
  };

  const renderSpoolCard = (spool: UserSpool) => (
    <SpoolCard
      key={spool.id}
      place={slotPlaces.get(spool.id)}
      viewMode={spoolsViewMode}
      spool={spool}
      isBusy={busySpoolId === spool.id}
      onEdit={() => {
        closeAddSpool();
        setUsingSpool(null);
        setEditingSpool(spool);
      }}
      onUse={() => {
        closeAddSpool();
        setEditingSpool(null);
        setUsingSpool(spool);
      }}
      onDelete={mayDeleteSpool(spool) ? () => handleDelete(spool.id) : undefined}
      onStateChange={(state) => handleStateChange(spool.id, state)}
      onResolveImport={onResolveImport}
      onResolveCompatImport={onResolveCompatImport}
      folders={collections.filter((folder) => spool.collection_ids?.includes(folder.id))}
      onOpenFolders={() => setFolderPickerSpool(spool)}
      alertState={stockAlerts.spoolState(spool.id)}
      onOpenStockAlert={() => setStockAlertTarget({
        scope: 'spool',
        spoolId: spool.id,
        name: spool.filament?.name || spool.extra?.display_name || t('profilePage.spoolNoFilament'),
      })}
    />
  );
  const spoolList = groupedByMaterial ? (
    <SpoolGroupList
      userId={user?.id}
      filters={stateFilters}
      groupBy={spoolGrouping}
      viewMode={spoolsViewMode}
      renderSpool={renderSpoolCard}
      materialAlertOn={(key) => !!stockAlerts.materialRule(key)}
      onOpenMaterialAlert={(group, name) => setStockAlertTarget({ scope: 'material', materialKey: group.key, name })}
    />
  ) : (
    <div className={spoolsViewMode === 'grid' ? 'grid grid-cols-1 md:grid-cols-2 gap-4' : 'space-y-2'}>
      {filteredSpools.map(renderSpoolCard)}
    </div>
  );

  const spoolTabs: Array<{ key: 'shelf' | 'active' | 'archived'; label: string; count: number }> = [
    { key: 'active', label: t('profilePage.spoolTabs.active'), count: spoolTabCounts.active },
    { key: 'shelf', label: t('profilePage.spoolTabs.shelf'), count: spoolTabCounts.shelf },
    { key: 'archived', label: t('profilePage.spoolTabs.archived'), count: spoolTabCounts.archived },
  ];

  return (
    <EdgeTagStationProvider>
      <div className="space-y-4 md:space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <h3 className="text-lg md:text-2xl font-bold text-white">{t('profilePage.spoolsTitle')}</h3>
            <button
              type="button"
              onClick={() => setIsHelpOpen((prev) => !prev)}
              className={`flex items-center justify-center w-6 h-6 rounded-full border transition-colors ${
                isHelpOpen
                  ? 'border-purple-500 bg-purple-500/20 text-purple-300'
                  : 'border-white/20 text-gray-400 hover:border-white/40 hover:text-gray-200'
              }`}
              title={t('profilePage.spoolHelp.toggle')}
            >
              <HelpCircle className="w-3.5 h-3.5" />
            </button>
          </div>
          <div className="flex items-center gap-2">
            <ViewModeToggle value={spoolsViewMode} onChange={setSpoolsViewMode} />
            <SpoolImportButton
              onImported={() => {
                queryClient.invalidateQueries({ queryKey: ['user-spools'] });
                queryClient.invalidateQueries({ queryKey: ['user-presets'] });
                queryClient.invalidateQueries({ queryKey: ['saved-presets'] });
                queryClient.invalidateQueries({ queryKey: ['saved-presets-details'] });
                onRefetch();
              }}
            />
            <ReadSpoolTagButton
              onSpool={(spoolId) => void openSpoolForEdit(spoolId)}
              onNewSpool={(intake) => {
                setEditingSpool(null);
                setUsingSpool(null);
                setStationTagIntake(intake);
                setIsAddOpen(true);
              }}
            />
            <button
              onClick={() => {
                setEditingSpool(null);
                setUsingSpool(null);
                setStationTagIntake(null);
                setIsAddOpen(true);
              }}
              className="flex items-center gap-1.5 bg-gradient-to-r from-purple-600 to-pink-600 hover:from-purple-700 hover:to-pink-700 text-white px-3 md:px-4 py-2 rounded-lg text-sm transition-all shadow-lg shadow-purple-500/25"
            >
              <Plus className="w-4 h-4" />
              <span>{t('profilePage.spoolsAdd')}</span>
            </button>
          </div>
        </div>

        {isHelpOpen && (
          <div className="space-y-3 rounded-2xl border border-blue-500/20 bg-blue-500/10 p-4 text-sm text-gray-300">
            <div>
              <p className="font-semibold text-white">{t('profilePage.spoolHelp.title')}</p>
              <p className="mt-1 text-xs leading-relaxed text-gray-400">
                {t('profilePage.spoolHelp.description')}
              </p>
            </div>
            <div className="grid gap-3 lg:grid-cols-2">
              <div className="rounded-xl border border-white/10 bg-black/10 p-3">
                <div className="mb-2 flex items-center gap-2 font-medium text-gray-200">
                  <Plus className="h-4 w-4 text-blue-300" />
                  {t('profilePage.spoolHelp.manualTitle')}
                </div>
                <ul className="space-y-1.5 text-xs leading-relaxed text-gray-400">
                  <li>{t('profilePage.spoolHelp.line1')}</li>
                  <li>{t('profilePage.spoolHelp.line2')}</li>
                  <li>{t('profilePage.spoolHelp.line3')}</li>
                  <li>{t('profilePage.spoolHelp.line4')}</li>
                </ul>
              </div>
              <div className="rounded-xl border border-purple-400/20 bg-purple-500/10 p-3">
                <div className="mb-2 flex items-center gap-2 font-medium text-purple-100">
                  <Upload className="h-4 w-4 text-purple-300" />
                  {t('profilePage.spoolHelp.importTitle')}
                </div>
                <ul className="space-y-1.5 text-xs leading-relaxed text-gray-300">
                  <li>{t('profilePage.spoolHelp.importLine1')}</li>
                  <li>{t('profilePage.spoolHelp.importLine2')}</li>
                  <li>{t('profilePage.spoolHelp.importLine3')}</li>
                </ul>
                <p className="mt-2 border-t border-white/10 pt-2 text-[11px] leading-relaxed text-purple-200/70">
                  {t('profilePage.spoolHelp.importNote')}
                </p>
              </div>
            </div>
          </div>
        )}


        <div className="space-y-4 md:space-y-6">
          {isAddOpen && (
            <ModalOverlay onClose={() => closeAddSpool()}>
              <div className="w-full max-w-2xl">
                <SpoolForm
                  mode="create"
                  shelfSpools={spools}
                  initialFilamentId={initialFilamentId}
                  initialSource={initialSource}
                  initialPlacement={initialPlacement}
                  initialStationTag={stationTagIntake}
                  initialSlot={slotIntake}
                  onOpenSpool={(spoolId) => void openSpoolForEdit(spoolId)}
                  onSaved={() => {
                    closeAddSpool();
                    onRefetch();
                    queryClient.invalidateQueries({ queryKey: ['achievement-overview'] });
                  }}
                  onCancel={() => closeAddSpool()}
                />
              </div>
            </ModalOverlay>
          )}

          {editingSpool && (
            <ModalOverlay onClose={() => setEditingSpool(null)}>
              <div className="w-full max-w-2xl">
                <SpoolForm
                  mode="edit"
                  spool={editingSpool}
                  onOpenSpool={(spoolId) => void openSpoolForEdit(spoolId)}
                  onSaved={() => {
                    setEditingSpool(null);
                    onRefetch();
                  }}
                  onCancel={() => setEditingSpool(null)}
                />
              </div>
            </ModalOverlay>
          )}

          {usingSpool && (
            <ModalOverlay onClose={() => setUsingSpool(null)}>
              <div className="w-full max-w-xl">
                <UseSpoolForm
                  spool={usingSpool}
                  onSaved={() => {
                    setUsingSpool(null);
                    onRefetch();
                  }}
                  onCancel={() => setUsingSpool(null)}
                />
              </div>
            </ModalOverlay>
          )}

          {actionError && (
            <p className="text-xs text-red-300 bg-red-500/10 border border-red-500/30 rounded-lg px-3 py-2">{actionError}</p>
          )}

          {(collections.length > 0 || folderFiltered || (feedSummary?.total ?? 0) > 0) && (
            <SpoolFolderBar collections={collections} selected={folderFilter} onSelect={setFolderFilter} />
          )}

          {user && <SpoolCatalogOffers userId={user.id} />}

          <div className="flex flex-wrap items-center gap-2">
            {spoolTabs.map((tab) => (
              <button
                key={tab.key}
                type="button"
                onClick={() => setSpoolTab(tab.key)}
                className={[
                  'inline-flex items-center gap-2 rounded-lg border px-3 py-1.5 text-sm transition-colors',
                  spoolTab === tab.key
                    ? 'border-purple-400/70 bg-purple-500/20 text-white'
                    : 'border-white/15 bg-white/5 text-gray-300 hover:bg-white/10',
                ].join(' ')}
              >
                <span>{tab.label}</span>
                <span className="inline-flex min-w-[20px] items-center justify-center rounded-full bg-black/20 px-1.5 text-xs">
                  {tab.count}
                </span>
              </button>
            ))}
            <div className="ml-auto flex flex-wrap items-center justify-end gap-2">
              <StockAlertDefaultControl alerts={stockAlerts} />
              <button
                type="button"
                onClick={() => setSpoolGroupMode(groupedByMaterial ? 'flat' : 'material')}
                aria-pressed={groupedByMaterial}
                title={t('profilePage.spoolShelf.groupToggleTitle')}
                className={[
                  'inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-sm transition-colors',
                  groupedByMaterial
                    ? 'border-purple-400/70 bg-purple-500/20 text-white'
                    : 'border-white/15 bg-white/5 text-gray-300 hover:bg-white/10',
                ].join(' ')}
              >
                <Layers className="h-4 w-4" />
                <span>{t('profilePage.spoolShelf.groupToggle')}</span>
              </button>
              {groupedByMaterial && (
                <div role="group" aria-label={t('profilePage.spoolShelf.groupingLabel')} className="inline-flex overflow-hidden rounded-lg border border-white/15">
                  {SPOOL_GROUPINGS.map((mode) => (
                    <button
                      key={mode}
                      type="button"
                      onClick={() => setSpoolGrouping(mode)}
                      aria-pressed={spoolGrouping === mode}
                      className={[
                        'px-2.5 py-1.5 text-sm transition-colors',
                        spoolGrouping === mode
                          ? 'bg-purple-500/20 text-white'
                          : 'bg-white/5 text-gray-300 hover:bg-white/10',
                      ].join(' ')}
                    >
                      {t(`profilePage.spoolShelf.grouping.${mode}`)}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>

          {feedQuery.isPending ? (
            <p className="flex items-center gap-2 text-sm text-gray-400">
              <Loader2 className="h-4 w-4 animate-spin" />
              {t('profilePage.spoolsLoading')}
            </p>
          ) : feedQuery.isError && !feedQuery.isFetchNextPageError ? (
            <div className="rounded-xl border border-red-400/25 bg-red-500/10 px-4 py-3 text-sm text-red-100">
              <p>{t('profilePage.spoolsLoadError')}</p>
              <button type="button" onClick={() => feedQuery.refetch()} className="mt-2 inline-flex rounded-lg border border-red-300/30 px-3 py-2">
                {t('profilePage.spoolsRetry')}
              </button>
            </div>
          ) : spoolTab === 'active' ? (
            <div className="space-y-4 md:space-y-5">
              <div className="glass-panel border border-white/20 rounded-2xl p-4 md:p-5">
                <button
                  type="button"
                  onClick={() => setSpoolSlotsSection(spoolSlotsSection === 'collapsed' ? 'expanded' : 'collapsed')}
                  aria-expanded={spoolSlotsSection === 'expanded'}
                  className="flex items-center gap-2 text-sm font-semibold text-white"
                >
                  <span>{t('profilePage.deviceSetup.title')}</span>
                  <ChevronDown className={`h-4 w-4 text-gray-400 transition-transform ${spoolSlotsSection === 'expanded' ? 'rotate-180' : ''}`} />
                </button>
                {spoolSlotsSection === 'expanded' && (
                  <div className="mt-3">
                    <Suspense fallback={<ProfilePanelLoading />}>
                      <PresetSlotsPanel
                        compact
                        cardLayout="flow"
                        spools={spools}
                        printerProfiles={printerProfiles}
                        onCreateSpoolForSlot={(request) => {
                          setEditingSpool(null);
                          setUsingSpool(null);
                          setStationTagIntake(null);
                          setSlotIntake(request);
                          setIsAddOpen(true);
                        }}
                      />
                    </Suspense>
                  </div>
                )}
              </div>

              <div className="space-y-3">
                <h4 className="text-base md:text-lg font-semibold text-white">{t('profilePage.spoolTabs.active')}</h4>
                {filteredSpools.length === 0 ? (
                  (feedSummary?.total ?? 0) === 0 && showNewcomerGuide && !folderFiltered ? (
                    <GuidedEmptyState
                      icon={<Package className="h-5 w-5" />}
                      eyebrow={t('profilePage.newcomer.spools.eyebrow')}
                      title={t('profilePage.newcomer.spools.title')}
                      description={t('profilePage.newcomer.spools.description')}
                      actionLabel={t('profilePage.spoolsAdd')}
                      onAction={() => setIsAddOpen(true)}
                      guideLabel={t('profilePage.newcomer.howTo')}
                      guideTo="/wiki/articles/spool-on-shelf?start=1&journey=user%3Ashelf&returnTo=%2Fprofile%3Ftab%3Dspools"
                    />
                  ) : (
                    <div className="text-center py-10 border border-white/10 rounded-2xl bg-white/5">
                      <Package className="w-10 h-10 text-gray-500 mx-auto mb-3" />
                      <p className="text-gray-400 text-sm md:text-base">{t('profilePage.spoolsActiveEmpty')}</p>
                    </div>
                  )
                ) : (
                  spoolList
                )}
              </div>
            </div>
          ) : (feedSummary?.total ?? 0) === 0 && !folderFiltered ? (
            showNewcomerGuide ? (
              <GuidedEmptyState
                icon={<Package className="h-5 w-5" />}
                eyebrow={t('profilePage.newcomer.spools.eyebrow')}
                title={t('profilePage.newcomer.spools.title')}
                description={t('profilePage.newcomer.spools.description')}
                actionLabel={t('profilePage.spoolsAdd')}
                onAction={() => setIsAddOpen(true)}
                guideLabel={t('profilePage.newcomer.howTo')}
                guideTo="/wiki/articles/spool-on-shelf?start=1&journey=user%3Ashelf&returnTo=%2Fprofile%3Ftab%3Dspools"
              />
            ) : (
              <div className="text-center py-12 md:py-16">
                <Package className="w-14 h-14 md:w-20 md:h-20 text-gray-500 mx-auto mb-4" />
                <p className="text-gray-400 text-base md:text-lg">{t('profilePage.spoolsEmpty')}</p>
              </div>
            )
          ) : filteredSpools.length === 0 ? (
            <div className="text-center py-10 border border-white/10 rounded-2xl bg-white/5">
              <Package className="w-10 h-10 text-gray-500 mx-auto mb-3" />
              <p className="text-gray-400 text-sm md:text-base">
                {t('profilePage.spoolsEmptyInTab', { tab: t(`profilePage.spoolTabs.${spoolTab}`) })}
              </p>
            </div>
          ) : (
            spoolList
          )}
          {!groupedByMaterial && feedQuery.hasNextPage && !(feedQuery.isError && !feedQuery.isFetchNextPageError) && (
            <div>
              <button
                type="button"
                onClick={() => feedQuery.fetchNextPage()}
                disabled={feedQuery.isFetchingNextPage}
                className="inline-flex items-center gap-2 rounded-lg border border-white/15 px-3 py-2 text-sm text-gray-200 transition hover:bg-white/10 disabled:opacity-60"
              >
                {feedQuery.isFetchingNextPage && <Loader2 className="h-4 w-4 animate-spin" />}
                {feedQuery.isFetchingNextPage
                  ? t('profilePage.spoolsLoadingMore')
                  : t('profilePage.spoolsLoadMore')}
              </button>
              {feedQuery.isFetchNextPageError && (
                <p className="mt-2 text-xs text-amber-200">{t('profilePage.spoolsLoadMoreError')}</p>
              )}
            </div>
          )}
        </div>


        <ConfirmDeleteModal
          isOpen={deletingSpoolId !== null}
          onClose={() => setDeletingSpoolId(null)}
          onConfirm={() => {
            if (deletingSpoolId !== null) void performDeleteSpool(deletingSpoolId);
          }}
          message={t('profilePage.spoolActions.deleteConfirm')}
        />
        {folderPickerSpool && (
          <SpoolFolderPicker
            spool={folderPickerSpool}
            collections={collections}
            userId={user?.id}
            onClose={() => setFolderPickerSpool(null)}
          />
        )}
        {stockAlertTarget && (
          <StockAlertRuleModal
            target={stockAlertTarget}
            alerts={stockAlerts}
            onClose={() => setStockAlertTarget(null)}
          />
        )}
      </div>
    </EdgeTagStationProvider>
  );
};

interface RecentSpoolsProps {
  spools: UserSpool[];
  loaded: boolean;
  onViewAll: () => void;
}

const RecentSpools: React.FC<RecentSpoolsProps> = ({ spools, loaded, onViewAll }) => {
  const { t } = useTranslation();
  return (
    <div className="glass-panel rounded-2xl p-6 border border-white/20 shadow-xl">
      <div className="flex items-center justify-between mb-4">
        <h3 className="text-xl font-bold text-white flex items-center gap-2">
          <Package className="w-5 h-5" />
          {t('profilePage.recentSpools')}
        </h3>
        <button onClick={onViewAll} className="text-xs text-purple-400 hover:text-purple-300 transition-colors">
          {t('profilePage.spoolsTitle')} →
        </button>
      </div>
      <div className="space-y-1.5">
        {spools.length > 0 ? (
          spools.map(spool => {
            const iconColor = spool.filament?.color_hex
              ? `#${spool.filament.color_hex.replace('#', '')}`
              : spool.extra?.color_hex || '#9333ea';
            const importedDetails = [spool.extra?.vendor, spool.extra?.material]
              .filter(Boolean)
              .join(' · ');
            return (
              <div key={spool.id} className="flex items-center gap-2.5 p-2 bg-white/5 rounded-xl">
                <SpoolIcon pct={spool.remaining_pct} color={iconColor} size={38} />
                <div className="flex-1 min-w-0">
                  <p className="text-white text-xs font-medium truncate leading-tight">
                    {spool.filament?.name ?? spool.extra?.display_name ?? t('profilePage.spoolNoFilament')}
                  </p>
                  {spool.filament && (
                    <p className="text-gray-500 text-xs truncate leading-tight">
                      {spool.filament.material_type}
                    </p>
                  )}
                  {!spool.filament && importedDetails && (
                    <p className="text-gray-500 text-xs truncate leading-tight">
                      {importedDetails}
                    </p>
                  )}
                </div>
                <div className="text-right flex-shrink-0">
                  <p className="text-white text-xs font-medium">{formatSpoolGrams(spool.remaining_weight_g)} {t('common.unitGram')}</p>
                  <p className="text-gray-500 text-xs">{spool.remaining_pct.toFixed(0)}%</p>
                </div>
              </div>
            );
          })
        ) : (
          <p className="text-gray-400 text-center py-4 text-sm">{loaded ? t('profilePage.noSpools') : '—'}</p>
        )}
      </div>
    </div>
  );
};

const HelpSection: React.FC<{ icon: React.ElementType; title: string; children: ReactNode }> = ({ icon: Icon, title, children }) => (
  <div className="bg-white/5 border border-white/10 rounded-xl p-4">
    <div className="flex items-center gap-2 mb-2">
      <Icon className="w-4 h-4 text-purple-400 flex-shrink-0" />
      <h3 className="text-sm font-semibold text-white">{title}</h3>
    </div>
    <div className="text-sm text-gray-300 leading-relaxed">{children}</div>
  </div>
);

interface PresetCardProps {
  preset: Preset;
  onEdit?: (preset: Preset) => void;
  onView?: (preset: Preset) => void;
  onDelete?: (preset: Preset) => void;
  draftAnalysis?: PresetDraftAnalysis;
  viewMode?: ViewMode;
}

const PresetCard: React.FC<PresetCardProps> = ({
  preset,
  onEdit,
  onView,
  onDelete,
  draftAnalysis,
  viewMode = 'grid',
}) => {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [isDownloading, setIsDownloading] = useState(false);
  const isImportedDraft = Boolean(
    preset.source === 'own'
    && !preset.active
    && !preset.name?.includes('@fh')
    && (preset.external_id || preset.orcaslicer_settings?.fhub_draft_id),
  );

  // Проверяем, запущен ли frontend внутри OrcaSlicer
  useEffect(() => {
    // Проверяем наличие window.filamenthub или window.wx
    const inOrca = typeof window !== 'undefined' && (
      window.filamenthub?.importProfile ||
      window.wx?.postMessage
    );

    // Если в OrcaSlicer, подписываемся на ответы от C++
    if (inOrca) {
      const handleMessage = (event: MessageEvent) => {
        try {
          const data = typeof event.data === 'string' ? JSON.parse(event.data) : event.data;
          if (data.command === 'import_profile' && data.status === 'error') {
            toast.error(`${t('profilePage.importError')}: ${data.message || t('profilePage.unknownError')}`);
          }
        } catch {
          // Игнорируем сообщения, которые не являются ответами от OrcaSlicer
        }
      };

      window.addEventListener('message', handleMessage);

      // Cleanup при размонтировании
      return () => {
        window.removeEventListener('message', handleMessage);
      };
    }
  }, [t]);

  // Загружаем филамент для отображения информации
  const { data: filament } = useQuery({
    queryKey: ['filament', preset.filament_id],
    queryFn: () => filamentsAPI.get(preset.filament_id!),
    enabled: !!preset.filament_id,
  });

  // Загружаем бренд
  const { data: brand } = useQuery({
    queryKey: ['brand', filament?.brand_id],
    queryFn: () => brandsAPI.get(filament!.brand_id),
    enabled: !!filament?.brand_id,
  });

  // Обработчик скачивания пресета в формате OrcaSlicer
  const handleDownload = async () => {
    if (isDownloading) return; // Предотвращаем множественные клики
    
    setIsDownloading(true);
    try {
      const exportedPreset = await presetsAPI.exportOrcaSlicer(preset.id);
      const jsonContent = exportedPreset.data;
      
      // Получаем имя файла из заголовка Content-Disposition
      let filename = 'preset.json';
      
      // Пытаемся получить имя файла из заголовка Content-Disposition
      const contentDisposition = exportedPreset.contentDisposition;
      
      if (contentDisposition) {
        // Парсим имя файла из заголовка
        // Формат: attachment; filename="filename.json" или attachment; filename=filename.json
        // Также поддерживаем: attachment; filename*=UTF-8''filename.json
        
        // Сначала пытаемся получить из filename*=UTF-8'' (RFC 5987)
        let matches = /filename\*=UTF-8''([^;]+)/i.exec(contentDisposition);
        if (matches && matches[1]) {
          // Декодируем имя файла из RFC 5987 формата
          filename = decodeURIComponent(matches[1]);
        } else {
          // Если нет filename*, пытаемся получить из обычного filename
          matches = /filename\s*=\s*"([^"]+)"|filename\s*=\s*([^;]+)/i.exec(contentDisposition);
          if (matches && (matches[1] || matches[2])) {
            filename = matches[1] || matches[2];
            // Убираем возможные пробелы и декодируем URL-encoded символы
            filename = filename.trim();
            try {
              filename = decodeURIComponent(filename);
            } catch {
              // Если decodeURIComponent не работает, используем как есть
            }
          }
        }
      }
      
      // Если не получилось из заголовка, формируем имя из preset.name
      if (filename === 'preset.json' || !filename || filename === '') {
        // Формируем безопасное имя из preset.name (убираем только недопустимые символы для файловой системы)
        const safeName = preset.name
          .replace(/[<>:"/\\|?*]/g, '_') // Заменяем недопустимые символы
          .trim()
          .replace(/\s+/g, '_') // Заменяем пробелы на подчеркивания
          .substring(0, 100) || 'preset'; // Ограничиваем длину
        
        filename = `${safeName}.json`;
      }
      
      // Убеждаемся, что имя файла заканчивается на .json
      if (!filename.toLowerCase().endsWith('.json')) {
        filename = `${filename}.json`;
      }
      
      // Создаем blob из JSON с красивым форматированием
      const jsonString = JSON.stringify(jsonContent, null, 2);
      const blob = new Blob([jsonString], { 
        type: 'application/json;charset=utf-8' // Явно указываем кодировку для кириллицы
      });
      
      downloadBlob(blob, filename);
    } catch (error) {
      const apiErr = asApiError(error);
      console.error('Error downloading preset:', error);

      let errorMessage: string;
      if (apiErr.response) {
        const status = apiErr.response.status;
        const data = apiErr.response.data;

        if (status === 0) {
          // Network error (injected by interceptor)
          errorMessage = translateApiError(t, data?.detail, t('profilePage.errors.connectionError'));
        } else if (status === 401) {
          errorMessage = t('profilePage.errors.authRequired');
        } else if (status === 404) {
          errorMessage = t('profilePage.errors.presetNotFound');
        } else if (status === 500) {
          errorMessage = `${t('profilePage.errors.serverExportError')}: ${translateApiError(t, data?.detail, t('profilePage.errors.internalError'))}`;
          console.error('Error 500 details:', data?.detail);
        } else {
          errorMessage = translateApiError(t, data?.detail, `${t('profilePage.errors.errorCode', { code: status })}: ${data?.message || t('profilePage.errors.requestError')}`);
        }
      } else {
        errorMessage = apiErr.message || t('profilePage.errors.requestError');
      }

      toast.error(`${t('profilePage.downloadPresetError')}: ${errorMessage}`);
    } finally {
      setIsDownloading(false);
    }
  };

  const actionButtons = (
    <div className="flex space-x-2">
      {/* Edit only for own presets */}
      {preset.source === 'own' && (
        <button
      onClick={() => onEdit?.(preset)}
      className="p-2 bg-white/10 hover:bg-white/20 rounded-lg text-white transition-all"
      title={t('profilePage.edit')}
        >
      <Edit className="w-4 h-4" />
        </button>
      )}
      {/* View (details + version history) for all presets */}
      <button
        onClick={() => onView?.(preset)}
        className="p-2 bg-white/10 hover:bg-white/20 rounded-lg text-white transition-all"
        title={t('profilePage.viewPreset')}
      >
        <Eye className="w-4 h-4" />
      </button>
      {preset.active && preset.filament_id && (
        <>
      <PresetSyncToggle preset={preset} size="sm" className="p-2 bg-white/10 hover:bg-white/20 rounded-lg" />
      <button
        onClick={handleDownload}
        disabled={isDownloading}
        className="p-2 bg-white/10 hover:bg-white/20 rounded-lg text-white transition-all disabled:opacity-50 disabled:cursor-not-allowed"
        title={isDownloading ? t('profilePage.downloading') : t('profilePage.downloadOrcaSlicer')}
      >
        {isDownloading ? (
          <Loader2 className="w-4 h-4 animate-spin" />
        ) : (
          <Download className="w-4 h-4" />
        )}
      </button>
        </>
      )}
      <button
        onClick={() => onDelete?.(preset)}
        className="p-2 bg-white/10 hover:bg-red-500/20 rounded-lg text-white transition-all"
        title={preset.source === 'saved' ? t('profilePage.removeFromProfile') : t('profilePage.delete')}
      >
        <Trash2 className="w-4 h-4" />
      </button>
    </div>
  );

  if (viewMode === 'list') {
    return (
      <div className="glass-panel flex flex-wrap items-center gap-3 rounded-xl border border-white/20 px-3 py-2 shadow-lg sm:flex-nowrap">
        <span
          className="h-7 w-7 flex-shrink-0 rounded-full border border-white/25"
          style={{ backgroundColor: filament?.color_hex ? `#${filament.color_hex.replace('#', '')}` : 'transparent' }}
          title={filament?.color_name ?? undefined}
        />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <p className="truncate text-sm font-semibold text-white">{preset.name}</p>
            {preset.source === 'saved' && (
              <span className="flex-shrink-0 rounded bg-blue-600/30 px-1.5 py-0.5 text-[10px] font-medium text-blue-300">
                {t('profilePage.fromCatalog')}
              </span>
            )}
            {!preset.active && preset.source === 'own' && !preset.name?.includes('@fh') && (
              <span className="flex-shrink-0 rounded bg-orange-600/30 px-1.5 py-0.5 text-[10px] font-medium text-orange-300">
                {t('profilePage.draft')}
              </span>
            )}
            {preset.active && preset.source === 'own' && preset.moderation_status === 'pending' && (
              <span className="flex-shrink-0 rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
                {t('profilePage.awaitingModeration')}
              </span>
            )}
            {preset.is_weighted && (
              <span className="flex-shrink-0 rounded bg-green-600/30 px-1.5 py-0.5 text-[10px] font-medium text-green-300">
                {t('profilePage.generative')}
              </span>
            )}
          </div>
          {filament && (
            <button
              type="button"
              onClick={() => navigate(filamentPublicPath(filament), { state: { from: 'profile' } })}
              className="block max-w-full truncate text-left text-xs text-gray-400 transition hover:text-gray-200"
            >
              {brand && <span className={brand.verified ? 'text-green-400' : ''}>{brand.name} · </span>}
              <ShownName text={filament.name} compact />
              {filament.color_name && <> · <ShownName text={filament.color_name} compact /></>}
            </button>
          )}
        </div>

        <div className="flex flex-shrink-0 items-center gap-3 text-xs text-gray-300">
          <span className="whitespace-nowrap">
            {t('profilePage.preset.nozzle')}:{' '}
            {formatImportedPresetTemperature(preset.orcaslicer_settings, 'extruder_temp', preset.extruder_temp)}
          </span>
          <span className="whitespace-nowrap">
            {t('profilePage.preset.bed')}:{' '}
            {formatImportedPresetTemperature(preset.orcaslicer_settings, 'bed_temp', preset.bed_temp)}
          </span>
          <span
            className="hidden whitespace-nowrap text-gray-500 lg:inline"
            title={t('profilePage.preset.createdAt', { date: new Date(preset.created_at).toLocaleDateString() })}
          >
            {t('profilePage.preset.updatedAt', { date: new Date(preset.updated_at).toLocaleDateString() })}
          </span>
        </div>

        {isImportedDraft && (
          <button
            type="button"
            onClick={() => onEdit?.(preset)}
            title={t('profilePage.reviewAndPublishDraft')}
            className="flex-shrink-0 rounded-lg border border-cyan-300/25 bg-cyan-400/15 p-2 text-cyan-100 transition hover:bg-cyan-400/25"
          >
            <Zap className="h-4 w-4" />
          </button>
        )}

        {actionButtons}
      </div>
    );
  }

  return (
      <div className="@container glass-panel rounded-2xl p-6 border border-white/20 shadow-xl">
        <div className="flex items-start justify-between mb-4 gap-4">
          <div className="flex-1 min-w-0">
            <div className="flex items-center flex-wrap gap-2 mb-1">
              <span
                className="h-5 w-5 flex-shrink-0 rounded-full border border-white/25"
                style={{ backgroundColor: filament?.color_hex ? `#${filament.color_hex.replace('#', '')}` : 'transparent' }}
                title={filament?.color_name ?? undefined}
              />
              <h4 className="text-xl font-bold text-white break-words">{preset.name}</h4>
              <PresetTestedOn printers={preset.printers} />
              {preset.source === 'saved' && (
                <span className="px-2 py-0.5 bg-blue-600/30 rounded text-blue-300 text-xs font-medium whitespace-nowrap">
                  {t('profilePage.fromCatalog')}
                </span>
              )}
              {!preset.active && preset.source === 'own' && !preset.name?.includes('@fh') && (
                <span className="px-2 py-0.5 bg-orange-600/30 rounded text-orange-300 text-xs font-medium whitespace-nowrap">
                  {t('profilePage.draft')}
                </span>
              )}
              {preset.active && preset.source === 'own' && preset.moderation_status === 'pending' && (
                <span className="px-2 py-0.5 bg-amber-500/20 rounded text-amber-300 text-xs font-medium whitespace-nowrap" title={t('profilePage.awaitingModerationTooltip')}>
                  {t('profilePage.awaitingModeration')}
                </span>
              )}
              {Boolean(preset.orcaslicer_settings?.orphaned) && (
                <span className="px-2 py-0.5 bg-purple-600/30 rounded text-purple-300 text-xs font-medium whitespace-nowrap" title={t('profilePage.orphanedTooltip')}>
                  {t('profilePage.orphaned')}
                </span>
              )}
              {Boolean(preset.orcaslicer_settings?.enrichment) && (
                <span className="px-2 py-0.5 bg-cyan-600/20 rounded text-cyan-400 text-xs whitespace-nowrap">
                  {t('profilePage.materialDetected', { type: (preset.orcaslicer_settings?.enrichment as Record<string, unknown>).material_type as string })}
                </span>
              )}
              {preset.is_weighted && (
                <span className="px-2 py-0.5 bg-green-600/30 rounded text-green-300 text-xs font-medium whitespace-nowrap">
                  {t('profilePage.generative')}
                </span>
              )}
            </div>
          {filament && (
            <div className="mt-1 cursor-pointer hover:opacity-80 transition-opacity" onClick={() => navigate(filamentPublicPath(filament), { state: { from: 'profile' } })}>
              <div className="min-w-0 space-y-1">
                {brand && (
                  <div className="flex items-center gap-2 min-w-0">
                    <span
                      className={`text-sm font-medium ${brand.verified ? 'text-green-400' : 'text-gray-300'} truncate max-w-[45%]`}
                      title={brand.name}
                    >
                      {brand.name}
                    </span>
                    <span className="text-gray-500 flex-shrink-0">•</span>
                    <span className="text-gray-400 text-sm truncate flex-1 min-w-0" title={filament.name}>
                      <ShownName text={filament.name} compact />
                    </span>
                  </div>
                )}
                {!brand && (
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="text-gray-400 text-sm truncate flex-1 min-w-0" title={filament.name}>
                      <ShownName text={filament.name} compact />
                    </span>
                  </div>
                )}
                <div className="flex items-center gap-2 flex-wrap">
                  {filament.color_name && (
                    <span className="text-gray-400 text-sm truncate max-w-full" title={filament.color_name}>
                      <ShownName text={filament.color_name} compact />
                    </span>
                  )}
                  <span className="px-2 py-0.5 bg-purple-600/30 rounded text-purple-300 text-xs font-medium flex-shrink-0">
                    {filament.material_type}
                  </span>
                </div>
              </div>
            </div>
          )}
        </div>
        {actionButtons}
      </div>

        {isImportedDraft && (
          <div className={`mb-4 flex flex-col gap-3 rounded-xl border p-3 sm:flex-row sm:items-center sm:justify-between ${
            preset.moderation_status === 'rejected'
            ? 'border-rose-400/25 bg-rose-500/10'
            : 'border-cyan-400/20 bg-cyan-500/10'
        }`}>
          <div className="min-w-0">
            {(preset.moderation_status === 'rejected' || draftAnalysis?.review_state === 'ambiguous') && (
              <p className="text-sm font-medium text-white">
                {preset.moderation_status === 'rejected'
                  ? t('profilePage.draftContributionNeedsFix')
                  : t('profilePage.draftContributionAmbiguous')}
              </p>
            )}
            <p className="mt-0.5 text-xs leading-5 text-gray-300">
              {preset.moderation_status === 'rejected'
                ? t('profilePage.draftContributionNeedsFixHint')
                : t('profilePage.draftContributionHint')}
            </p>
            {draftAnalysis && (
              <div className="mt-2 flex flex-wrap gap-2 text-[11px]">
                <span className="rounded-md border border-white/10 bg-black/10 px-2 py-1 text-gray-200">
                  {t('profilePage.draftPresetReadiness', { value: draftAnalysis.preset_readiness_percent })}
                </span>
                <span className="rounded-md border border-white/10 bg-black/10 px-2 py-1 text-gray-200">
                  {t('profilePage.draftCatalogReadiness', { value: draftAnalysis.catalog_readiness_percent })}
                </span>
              </div>
            )}
          </div>
          <div className="flex shrink-0 flex-col items-stretch gap-1 sm:items-end">
            <button
              type="button"
              onClick={() => onEdit?.(preset)}
              className="inline-flex items-center justify-center gap-2 rounded-lg border border-cyan-300/25 bg-cyan-400/15 px-3 py-2 text-sm font-medium text-cyan-100 transition hover:bg-cyan-400/25"
            >
              <Zap className="h-4 w-4" />
              {t('profilePage.reviewAndPublishDraft')}
            </button>
            {preset.moderation_status !== 'rejected' && draftAnalysis?.review_state !== 'ambiguous' && draftAnalysis && (
              <p className="text-center text-[11px] text-cyan-100/75">
                {t('profilePage.draftContributionDecisionsRemaining', {
                  count: draftAnalysis.preset_decisions.length + draftAnalysis.catalog_decisions.length,
                })}
              </p>
            )}
          </div>
        </div>
      )}

      {/* Columns follow the card's own width: a card in the grid view is narrow even on a wide screen. */}
      <div className="grid grid-cols-2 @md:grid-cols-3 @xl:grid-cols-4 gap-4 mb-4 text-sm">
        <div className="flex items-start space-x-2 min-w-0">
          <Thermometer className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />
          <span className="text-gray-300 leading-tight break-words">
            {t('profilePage.preset.nozzle')}:{' '}
            {formatImportedPresetTemperature(
              preset.orcaslicer_settings,
              'extruder_temp',
              preset.extruder_temp,
            )}
          </span>
        </div>
        <div className="flex items-start space-x-2 min-w-0">
          <Thermometer className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />
          <span className="text-gray-300 leading-tight break-words">
            {t('profilePage.preset.bed')}:{' '}
            {formatImportedPresetTemperature(
              preset.orcaslicer_settings,
              'bed_temp',
              preset.bed_temp,
            )}
          </span>
        </div>
        {preset.flow_rate && (
          <div className="flex items-start space-x-2 min-w-0">
            <Gauge className="w-4 h-4 text-yellow-400 shrink-0 mt-0.5" />
            <span className="text-gray-300 leading-tight break-words">{t('profilePage.preset.flow')}: {preset.flow_rate}%</span>
          </div>
        )}
        {preset.fan_speed !== null && (
          <div className="flex items-start space-x-2 min-w-0">
            <Fan className="w-4 h-4 text-orange-400 shrink-0 mt-0.5" />
            <span className="text-gray-300 leading-tight break-words">{t('profilePage.preset.fan')}: {preset.fan_speed}%</span>
          </div>
        )}
        {preset.retraction_length && (
          <div className="flex items-start space-x-2 min-w-0">
            <Wind className="w-4 h-4 text-purple-400 shrink-0 mt-0.5" />
            <span className="text-gray-300 leading-tight break-words">{t('profilePage.preset.retract')}: {preset.retraction_length}mm</span>
          </div>
        )}
        {preset.retraction_speed && (
          <div className="flex items-start space-x-2 min-w-0">
            <Gauge className="w-4 h-4 text-indigo-400 shrink-0 mt-0.5" />
            <span className="text-gray-300 leading-tight break-words">{t('profilePage.preset.retractSpeed')}: {preset.retraction_speed}mm/s</span>
          </div>
        )}
        <div className="flex items-start space-x-2 min-w-0">
          <CheckCircle className="w-4 h-4 text-green-400 shrink-0 mt-0.5" />
          <span className="text-gray-300 leading-tight break-words">{t('profilePage.preset.usageCount')}: {preset.usage_count}</span>
        </div>
      </div>

      <div className="flex items-center justify-between text-xs sm:text-sm gap-3">
        {preset.rating ? (
          <div className="flex items-center space-x-1">
            <Star className="w-4 h-4 text-yellow-400 fill-current" />
            <span className="text-white">{preset.rating.toFixed(1)}</span>
          </div>
        ) : (
          <span />
        )}
        <div className="ml-auto flex items-center gap-3 whitespace-nowrap">
          <span className="text-gray-400">
            {t('profilePage.created')}: {new Date(preset.created_at).toLocaleDateString()}
          </span>
          {preset.created_at !== preset.updated_at && (
            <span className="text-blue-400">
              {t('profilePage.modified')}: {new Date(preset.updated_at).toLocaleDateString()}
            </span>
          )}
        </div>
      </div>
    </div>
  );
};


const ProfileSectionLoader: React.FC = () => {
  const { t } = useTranslation();
  return (
  <div className="flex items-center justify-center gap-3 py-12 text-gray-300">
    <Loader2 className="w-5 h-5 animate-spin" />
    <span>{t('profilePage.loadingProfiles')}</span>
  </div>
  );
};

type StatusVariant = 'default' | 'accent' | 'success' | 'warning' | 'muted';

const STATUS_BADGE_STYLES: Record<StatusVariant, string> = {
  default: 'bg-white/10 text-gray-200 border border-white/20',
  accent: 'bg-purple-500/15 text-purple-200 border border-purple-500/30',
  success: 'bg-green-500/15 text-green-200 border border-green-500/30',
  warning: 'bg-yellow-500/15 text-yellow-200 border border-yellow-500/30',
  muted: 'bg-white/5 text-gray-400 border border-white/10',
};

interface StatusBadgeProps {
  label: string;
  variant?: StatusVariant;
}

const StatusBadge: React.FC<StatusBadgeProps> = ({ label, variant = 'default' }) => (
  <span className={`inline-flex items-center px-3 py-1 rounded-full text-xs font-medium uppercase tracking-wide ${STATUS_BADGE_STYLES[variant]}`}>
    {label}
  </span>
);

interface InfoRowProps {
  label: string;
  value: ReactNode;
}

const InfoRow: React.FC<InfoRowProps> = ({ label, value }) => (
  <div>
    <p className="text-xs uppercase tracking-wide text-gray-400">{label}</p>
    <p className="text-sm text-white mt-1 break-words">{value ?? '—'}</p>
  </div>
);

interface PrinterProfileModalProps {
  profile: PrinterProfile;
  onClose: () => void;
  formatDateTime: (value: string) => string;
  printProfileNameBySlug?: Map<string, string>;
}

const PrinterProfileModal: React.FC<PrinterProfileModalProps> = ({ profile, onClose, formatDateTime, printProfileNameBySlug }) => {
  const { t } = useTranslation();

  return (
    <ModalOverlay onClose={onClose}>
      <div className="relative w-full max-w-4xl max-h-[85vh] overflow-hidden rounded-2xl border border-white/20 bg-white/10 backdrop-blur-md shadow-2xl">
        <div className="flex items-start justify-between gap-4 px-6 pt-6 pb-4 border-b border-white/10">
          <div>
            <h3 className="text-2xl font-semibold text-white">{profile.name}</h3>
            <p className="text-sm text-gray-300">Slug: {profile.slug}</p>
          </div>
          <button
            aria-label={t('common.close')}
            type="button"
            className="text-gray-300 hover:text-white transition-colors"
            onClick={onClose}
          >
            <XCircle className="w-5 h-5" />
          </button>
        </div>
        <div className="px-6 pb-6 pt-2 space-y-6 overflow-y-auto max-h-[70vh] custom-scrollbar">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            <InfoRow label={t('profilePage.profileId')} value={`#${profile.id}`} />
            <InfoRow label={t('profilePage.printerBinding')} value={profile.printer_id ? `ID ${profile.printer_id}` : t('profilePage.notSpecifiedF')} />
            <InfoRow label={t('profilePage.created')} value={formatDateTime(profile.created_at)} />
            <InfoRow label={t('profilePage.updated')} value={formatDateTime(profile.updated_at)} />
            <InfoRow label={t('profilePage.type')} value={profile.is_official ? t('profilePage.official') : t('profilePage.custom')} />
            <InfoRow label={t('profilePage.status')} value={profile.active ? t('profilePage.badge.active') : t('profilePage.badge.disabled')} />
            <InfoRow label={t('profilePage.source')} value={profile.source || t('profilePage.notSpecifiedM')} />
            <InfoRow label={t('profilePage.vendor')} value={profile.vendor || t('profilePage.notSpecifiedM')} />
            <InfoRow label="Setting ID" value={profile.setting_id || '—'} />
            <InfoRow label="External ID" value={profile.external_id || '—'} />
            <InfoRow
              label={t('profilePage.nozzleDiameters')}
              value={profile.nozzle_diameters && profile.nozzle_diameters.length > 0 ? profile.nozzle_diameters.join(', ') : t('profilePage.notSpecifiedPl')}
            />
            <InfoRow
              label={t('profilePage.printHeight')}
              value={
                typeof profile.printable_height_mm === 'number' ? `${profile.printable_height_mm.toFixed(0)} ${t('profilePage.mm')}` : t('profilePage.notSpecifiedF')}
            />
            <InfoRow
        label={t('profilePage.defaultPrintProfile')}
        value={profile.default_print_profile_slug
          ? (printProfileNameBySlug?.get(profile.default_print_profile_slug) || profile.default_print_profile_slug)
          : t('profilePage.notSetM')}
      />
          </div>
          {profile.description && (
            <div>
              <h4 className="text-sm font-semibold text-white mb-2">{t('profilePage.description')}</h4>
              <p className="text-sm text-gray-200 whitespace-pre-wrap">{profile.description}</p>
            </div>
          )}
          {profile.notes && (
            <div>
              <h4 className="text-sm font-semibold text-white mb-2">{t('profilePage.notes')}</h4>
              <p className="text-sm text-gray-200 whitespace-pre-wrap">{profile.notes}</p>
            </div>
          )}
          {profile.start_gcode && (
            <div>
              <h4 className="text-sm font-semibold text-white mb-2">{t('profilePage.startGcode')}</h4>
              <pre className="bg-black/40 border border-white/10 rounded-xl p-4 text-xs text-gray-200 overflow-auto max-h-60 whitespace-pre-wrap">
                {profile.start_gcode}
              </pre>
            </div>
          )}
          {profile.end_gcode && (
            <div>
              <h4 className="text-sm font-semibold text-white mb-2">{t('profilePage.endGcode')}</h4>
              <pre className="bg-black/40 border border-white/10 rounded-xl p-4 text-xs text-gray-200 overflow-auto max-h-60 whitespace-pre-wrap">
                {profile.end_gcode}
              </pre>
            </div>
          )}
          <OrcaSettingsView settings={profile.orcaslicer_settings} />
        </div>
      </div>
    </ModalOverlay>
  );
};

interface PrintProfileModalProps {
  profile: PrintProfile;
  onClose: () => void;
  formatDateTime: (value: string) => string;
}

const PrintProfileModal: React.FC<PrintProfileModalProps> = ({ profile, onClose, formatDateTime }) => {
  const { t } = useTranslation();

  const printersList = profile.printer_links ?? [];
  const filamentsList = profile.filament_links ?? [];
  const defaultNozzle = profile.default_nozzle ? `${profile.default_nozzle} ${t('profilePage.mm')}` : t('profilePage.notSpecifiedN');
  const layerHeight =
    typeof profile.layer_height_mm === 'number' ? `${profile.layer_height_mm.toFixed(2)} ${t('profilePage.mm')}` : t('profilePage.notSpecifiedF');

  return (
    <ModalOverlay onClose={onClose}>
      <div className="relative w-full max-w-4xl max-h-[85vh] overflow-hidden rounded-2xl border border-white/20 bg-white/10 backdrop-blur-md shadow-2xl">
        <div className="flex items-start justify-between gap-4 px-6 pt-6 pb-4 border-b border-white/10">
          <div>
            <h3 className="text-2xl font-semibold text-white">{profile.name}</h3>
            <p className="text-sm text-gray-300">Slug: {profile.slug}</p>
          </div>
          <button
            aria-label={t('common.close')}
            type="button"
            className="text-gray-300 hover:text-white transition-colors"
            onClick={onClose}
          >
            <XCircle className="w-5 h-5" />
          </button>
        </div>
        <div className="px-6 pb-6 pt-2 space-y-6 overflow-y-auto max-h-[70vh] custom-scrollbar">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            <InfoRow label={t('profilePage.profileId')} value={`#${profile.id}`} />
            <InfoRow label={t('profilePage.created')} value={formatDateTime(profile.created_at)} />
            <InfoRow label={t('profilePage.updated')} value={formatDateTime(profile.updated_at)} />
            <InfoRow label={t('profilePage.category')} value={profile.category || t('profilePage.notSpecifiedF')} />
            <InfoRow label={t('profilePage.type')} value={profile.is_official ? t('profilePage.official') : t('profilePage.custom')} />
            <InfoRow label={t('profilePage.status')} value={profile.active ? t('profilePage.badge.active') : t('profilePage.badge.disabled')} />
            <InfoRow label={t('profilePage.source')} value={profile.source || t('profilePage.notSpecifiedM')} />
            <InfoRow label={t('profilePage.vendor')} value={profile.vendor || t('profilePage.notSpecifiedM')} />
            <InfoRow label="Setting ID" value={profile.setting_id || '—'} />
            <InfoRow label="External ID" value={profile.external_id || '—'} />
            <InfoRow label={t('profilePage.qualityClass')} value={profile.quality_tier || '—'} />
            <InfoRow label={t('profilePage.defaultNozzle')} value={defaultNozzle} />
            <InfoRow label={t('profilePage.layerHeight')} value={layerHeight} />
          </div>
          {profile.description && (
            <div>
              <h4 className="text-sm font-semibold text-white mb-2">{t('profilePage.description')}</h4>
              <p className="text-sm text-gray-200 whitespace-pre-wrap">{profile.description}</p>
            </div>
          )}
          {profile.notes && (
            <div>
              <h4 className="text-sm font-semibold text-white mb-2">{t('profilePage.notes')}</h4>
              <p className="text-sm text-gray-200 whitespace-pre-wrap">{profile.notes}</p>
            </div>
          )}
          {printersList.length > 0 && (
            <div>
              <h4 className="text-sm font-semibold text-white mb-2">{t('profilePage.compatiblePrinters')}</h4>
              <div className="flex flex-wrap gap-2">
                {printersList.map((item) => (
                  <span
                    key={`${item.printer_slug}-${item.relation_type}-${item.condition ?? 'explicit'}`}
                    className="px-2 py-1 bg-white/10 border border-white/15 rounded-lg text-xs text-gray-100"
                  >
                    {item.printer_slug}
                    {item.relation_type === 'condition' && item.condition ? ` (${t('profilePage.condition')}: ${item.condition})` : null}
                  </span>
                ))}
              </div>
            </div>
          )}
          {filamentsList.length > 0 && (
            <div>
              <h4 className="text-sm font-semibold text-white mb-2">{t('profilePage.compatibleFilaments')}</h4>
              <div className="flex flex-wrap gap-2">
                {filamentsList.map((item) => (
                  <span
                    key={`${item.filament_slug}-${item.relation_type}`}
                    className="px-2 py-1 bg-white/10 border border-white/15 rounded-lg text-xs text-gray-100"
                  >
                    {item.filament_slug}
                  </span>
                ))}
              </div>
            </div>
          )}
          <OrcaSettingsView settings={profile.orcaslicer_settings} />
        </div>
      </div>
    </ModalOverlay>
  );
};
