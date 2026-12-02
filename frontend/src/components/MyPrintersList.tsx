import { useEffect, useMemo, useState } from 'react';
import { useInfiniteQuery, useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Activity, ArchiveRestore, Check, CheckCheck, ChevronDown, ChevronRight, Clock, Download, History, Import, Layers, Loader2, Plus, Search, SlidersHorizontal, X } from 'lucide-react';
import {
  physicalPrintersAPI,
  printProfilesAPI,
  printerProfilesAPI,
  type PhysicalPrinter,
  type PrinterConnectionBinding,
} from '../api/client';
import type { PrinterProfile, PrintProfile } from '../types/api';
import { PhysicalPrinterSettingsModal } from './PhysicalPrinterSettingsModal';
import {
  PrinterConfigurationRow,
  type ConfigurationPrintProfile,
} from './PrinterConfigurationRow';
import { AddPhysicalPrinterModal } from './AddPhysicalPrinterModal';
import { toast } from './Toast';
import {
  isPluginEmbed,
  requestPluginCapabilities,
  subscribeToPluginCapabilities,
} from '../utils/pluginBridge';
import { downloadBlob, safeDownloadStem } from '../utils/download';
import { apiErrorDetail } from '../utils/apiErrorDetail';
import { translateApiError } from '../utils/translateApiError';
import { LayeredPrinterIcon } from './icons/LayeredPrinterIcon';
import { PrintJobHistoryModal } from './PrintJobHistoryModal';
import {
  PrinterSettingsWorkspace,
  type PrinterSettingsTab,
} from './printerSetup/PrinterSettingsWorkspace';
import type { SlotSpoolRequest } from './presetSlots/PresetSlotsPanel';
import { visiblePrinterConnections } from '../utils/printerConnections';
import { GuidedEmptyState } from './GuidedEmptyState';
import { PrinterRecoveryModal } from './PrinterRecoveryModal';
import { PrinterConnectionReview } from './PrinterConnectionReview';
import { PrinterSuggestions } from './PrinterSuggestions';
import { usePrinterContactEvents } from '../hooks/usePrinterContactEvents';
import { latestFreshStatusConnector, useNow } from '../utils/deviceLink';
import { useStoredUiChoice } from '../hooks/useStoredUiChoice';
import { useStoredUiFlags } from '../hooks/useStoredUiFlags';
import { RECENT_PRINT_JOBS_KEY, usePrinterFleet } from '../hooks/usePrinterFleet';
import {
  DEFAULT_FLEET_DETAILS,
  FLEET_DETAILS,
  fleetPreferenceKey,
  printerNeedsSetup,
} from '../utils/printerFleet';
import { PrinterFleetList } from './printerFleet/PrinterFleetList';
import { ViewModeToggle } from './ViewModeToggle';
import {
  mergePhysicalPrinterPages,
  physicalPrinterQueryKeys,
} from '../utils/physicalPrinterQueries';

const COLLAPSED_CONFIGURATION_LIMIT = 4;
// 'auto' until the person picks a view themselves.
const PRINTER_VIEWS = ['auto', 'grid', 'list'] as const;
// Cards stop being readable at a glance beyond a handful of printers.
const FLEET_VIEW_FROM = 5;

function primaryNozzle(profile: PrinterProfile): number | null {
  const nozzle = profile.nozzle_diameters?.[0];
  return typeof nozzle === 'number' && Number.isFinite(nozzle) ? nozzle : null;
}

interface MyPrintersListProps {
  /** The user's Orca machine profiles, shown under the printer they belong to. */
  printerProfiles: PrinterProfile[];
  /** Process profiles assigned to each machine configuration. */
  printProfilesByConfiguration?: Map<number, ConfigurationPrintProfile[]>;
  currentUserId?: number | null;
  showNewcomerGuide?: boolean;
  /** Open the configuration (PrinterProfile) editor. */
  onEditConfiguration?: (profile: PrinterProfile) => void;
  /** Open the read-only configuration view. */
  onViewConfiguration?: (profile: PrinterProfile) => void;
  onViewPrintProfile?: (profile: PrintProfile) => void;
  onEditPrintProfile?: (
    profile: PrintProfile,
    configuration: PrinterProfile,
  ) => void;
  onCreatePrintProfile?: (configuration: PrinterProfile) => void;
  onDownloadPrintProfile?: (profile: PrintProfile) => void;
  onOpenAddSpool?: (request?: SlotSpoolRequest) => void;
}

/**
 * Seamless list of the user's real printers, auto-discovered from OrcaSlicer.
 * Identity is physical_printer_id; the endpoint is only a label. Gate/spool
 * layout lives in "My Filaments" — here we only show how a printer is equipped.
 */
export function MyPrintersList({
  printerProfiles,
  printProfilesByConfiguration,
  currentUserId,
  showNewcomerGuide = false,
  onEditConfiguration,
  onViewConfiguration,
  onViewPrintProfile,
  onEditPrintProfile,
  onCreatePrintProfile,
  onDownloadPrintProfile,
  onOpenAddSpool,
}: MyPrintersListProps) {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  usePrinterContactEvents(currentUserId);
  const now = useNow();
  const pluginEmbed = isPluginEmbed();
  const [settingsPrinter, setSettingsPrinter] = useState<PhysicalPrinter | null>(null);
  const [historyPrinter, setHistoryPrinter] = useState<PhysicalPrinter | null>(null);
  const [showAdd, setShowAdd] = useState(false);
  const [setupPrinter, setSetupPrinter] = useState<PhysicalPrinter | null>(null);
  const [workspaceState, setWorkspaceState] = useState<{
    printer: PhysicalPrinter;
    tab: PrinterSettingsTab;
  } | null>(null);
  const [showCompletedBanner, setShowCompletedBanner] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [filterMode, setFilterMode] = useState<'all' | 'needs_setup'>('all');
  const [showRecovery, setShowRecovery] = useState(false);
  const [pluginCanRecover, setPluginCanRecover] = useState(false);
  const [bundleActionPrinterIds, setBundleActionPrinterIds] = useState<Set<number>>(
    () => new Set(),
  );
  const [openConfigurationPrinterIds, setOpenConfigurationPrinterIds] =
    useState<Set<number>>(() => new Set());
  const [expandedConfigurationPrinterIds, setExpandedConfigurationPrinterIds] =
    useState<Set<number>>(() => new Set());

  useEffect(() => {
    if (!pluginEmbed) {
      return;
    }
    const unsubscribe = subscribeToPluginCapabilities((capabilities) => {
      setPluginCanRecover(capabilities.has('printer-recovery-v1'));
    });
    requestPluginCapabilities();
    return unsubscribe;
  }, [pluginEmbed]);

  const printersQuery = useInfiniteQuery({
    queryKey: physicalPrinterQueryKeys.feed(currentUserId, 12),
    queryFn: ({ pageParam, signal }) => physicalPrintersAPI.feed(
      { size: 12, cursor: pageParam },
      signal,
    ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    enabled: currentUserId != null,
  });
  const { data: bindings } = useQuery({
    queryKey: ['printer-bindings'],
    queryFn: ({ signal }) => physicalPrintersAPI.listBindings(signal),
  });

  const knownProfileIds = useMemo(
    () => new Set(printerProfiles.map((profile) => profile.id)),
    [printerProfiles],
  );
  const missingLinkedProfileIds = useMemo(
    () =>
      Array.from(
        new Set(
          mergePhysicalPrinterPages(printersQuery.data).flatMap(
            (printer) => printer.printer_profile_ids,
          ),
        ),
      )
        .filter((profileId) => !knownProfileIds.has(profileId))
        .sort((left, right) => left - right),
    [knownProfileIds, printersQuery.data],
  );
  const linkedProfileQueries = useQueries({
    queries: missingLinkedProfileIds.map((profileId) => ({
      queryKey: ['printer-profile', profileId],
      queryFn: ({ signal }) => printerProfilesAPI.get(profileId, signal),
      staleTime: 60_000,
    })),
  });
  const { data: linkedPrintProfiles = [] } = useQuery({
    queryKey: ['print-profiles', 'for-configurations', missingLinkedProfileIds],
    queryFn: ({ signal }) => printProfilesAPI.listAllForConfigurations(missingLinkedProfileIds, signal),
    enabled: missingLinkedProfileIds.length > 0,
    staleTime: 60_000,
  });

  const profileById = new Map<number, PrinterProfile>();
  printerProfiles.forEach((profile) => profileById.set(profile.id, profile));
  linkedProfileQueries.forEach((query) => {
    if (query.data) profileById.set(query.data.id, query.data);
  });

  const printProfilesForConfiguration = (
    configurationId: number,
    configuration: PrinterProfile,
  ): ConfigurationPrintProfile[] => {
    const merged = new Map<number, ConfigurationPrintProfile>();
    (printProfilesByConfiguration?.get(configurationId) ?? []).forEach((entry) => {
      merged.set(entry.profile.id, entry);
    });

    linkedPrintProfiles.forEach((profile) => {
      const exact = (profile.printer_profile_ids ?? []).includes(configurationId);
      const modelCompatible =
        profile.configuration_links_resolved !== true &&
        profile.printer_links.some(
          (link) =>
            link.relation_type === 'explicit' &&
            ((link.printer_id != null && link.printer_id === configuration.printer_id) ||
              link.printer_slug === configuration.printer_slug),
        );
      if (exact || modelCompatible) {
        const previous = merged.get(profile.id);
        merged.set(profile.id, { profile, exact: exact || previous?.exact === true });
      }
    });

    return Array.from(merged.values()).sort((left, right) =>
      left.profile.name.localeCompare(right.profile.name),
    );
  };

  const hasRestorableBundle = (printer: PhysicalPrinter): boolean =>
    printer.printer_profile_ids.some((configurationId) => {
      const configuration = profileById.get(configurationId);
      if (!configuration) return false;
      if (configuration.owner_user_id === currentUserId) return true;
      return printProfilesForConfiguration(configurationId, configuration).some(
        (entry) => entry.profile.owner_user_id === currentUserId,
      );
    });

  const bindingsByPrinter = useMemo(() => {
    const map = new Map<number, PrinterConnectionBinding[]>();
    (bindings ?? []).forEach((binding) => {
      const current = map.get(binding.physical_printer_id) ?? [];
      current.push(binding);
      map.set(binding.physical_printer_id, current);
    });
    map.forEach((items, printerId) => {
      map.set(printerId, visiblePrinterConnections(items));
    });
    return map;
  }, [bindings]);

  const list = useMemo(
    () => mergePhysicalPrinterPages(printersQuery.data),
    [printersQuery.data],
  );
  const totalPrinters = printersQuery.data?.pages.at(-1)?.total ?? list.length;
  const [storedView, setStoredView] = useStoredUiChoice(
    fleetPreferenceKey(pluginEmbed, 'view'),
    currentUserId,
    PRINTER_VIEWS,
    'auto',
  );
  const [fleetDetails, toggleFleetDetail] = useStoredUiFlags(
    fleetPreferenceKey(pluginEmbed, 'details'),
    currentUserId,
    FLEET_DETAILS,
    DEFAULT_FLEET_DETAILS,
  );
  const canShowFleet = totalPrinters > 1;
  const fleetView =
    canShowFleet &&
    (storedView === 'auto' ? totalPrinters >= FLEET_VIEW_FROM : storedView === 'list');
  const fleet = usePrinterFleet(list, currentUserId, now, fleetView);
  const { hasNextPage, isFetchingNextPage, isFetchNextPageError, fetchNextPage } = printersQuery;
  useEffect(() => {
    // The fleet is counted as a whole, so its remaining pages load without a click.
    if (fleetView && hasNextPage && !isFetchingNextPage && !isFetchNextPageError) {
      void fetchNextPage();
    }
  }, [fleetView, hasNextPage, isFetchingNextPage, isFetchNextPageError, fetchNextPage]);
  const handlePrinterBundle = async (printer: PhysicalPrinter) => {
    if (
      !hasRestorableBundle(printer) ||
      bundleActionPrinterIds.has(printer.id)
    ) {
      return;
    }
    setBundleActionPrinterIds((current) => {
      const next = new Set(current);
      next.add(printer.id);
      return next;
    });
    try {
      const bundle = await physicalPrintersAPI.downloadOrcaBundle(printer.id);
      downloadBlob(
        bundle,
        `${safeDownloadStem(printer.name, `printer-${printer.id}`)}-orcaslicer.zip`,
      );
      toast.success(t('myPrinters.bundleDownloaded'));
    } catch (error: unknown) {
      toast.error(
        translateApiError(
          t,
          apiErrorDetail(error),
          t('myPrinters.bundleError'),
        ),
      );
    } finally {
      setBundleActionPrinterIds((current) => {
        const next = new Set(current);
        next.delete(printer.id);
        return next;
      });
    }
  };

  if (workspaceState) {
    return (
      <>
      <PrinterSettingsWorkspace
        printer={workspaceState.printer}
        allPrinters={list}
        printerProfiles={printerProfiles}
        initialTab={workspaceState.tab}
        onSelectPrinter={(next) =>
          setWorkspaceState({ printer: next, tab: workspaceState.tab })
        }
        onBack={() => setWorkspaceState(null)}
        onEditConfiguration={onEditConfiguration}
        onOpenAddSpool={onOpenAddSpool}
        onOpenAdvanced={() => setSettingsPrinter(workspaceState.printer)}
      />
      {settingsPrinter && (
        <PhysicalPrinterSettingsModal
          isOpen
          printer={settingsPrinter}
          bindings={bindings ?? []}
          onClose={() => setSettingsPrinter(null)}
          onGone={() => setWorkspaceState(null)}
          onEditConfiguration={(profile) => {
            setSettingsPrinter(null);
            onEditConfiguration?.(profile);
          }}
        />
      )}
      </>
    );
  }

  if (showAdd) {
    return (
      <AddPhysicalPrinterModal
        isOpen
        variant="page"
        onClose={() => setShowAdd(false)}
        onCompleted={() => {
          setShowAdd(false);
          setShowCompletedBanner(true);
        }}
        onOpenPrinterSettings={(pid) => {
          const found = list.find((item) => item.id === pid);
          setShowAdd(false);
          if (found) {
            setWorkspaceState({ printer: found, tab: 'connection' });
          }
        }}
        onOpenAddSpool={onOpenAddSpool}
        printerProfiles={printerProfiles}
      />
    );
  }
  if (setupPrinter) {
    return (
      <AddPhysicalPrinterModal
        isOpen
        variant="page"
        physicalPrinter={setupPrinter}
        onClose={() => setSetupPrinter(null)}
        onOpenAddSpool={onOpenAddSpool}
      />
    );
  }

  const needsSetupCount = list.filter(printerNeedsSetup).length;

  const filteredList = list.filter((p) => {
    if (filterMode === 'needs_setup' && !printerNeedsSetup(p)) return false;
    if (searchQuery.trim()) {
      return p.name.toLowerCase().includes(searchQuery.trim().toLowerCase());
    }
    return true;
  });

  const filteredIds = new Set(filteredList.map((printer) => printer.id));

  return (
    <>
    <div className="space-y-4">
      <div className="space-y-1.5">
        <div className="flex items-center gap-1.5 text-xs text-purple-200/75">
          <span>{t('myPrinters.cards.breadcrumbProfile')}</span>
          <ChevronRight className="h-3.5 w-3.5 opacity-60" />
          <span className="text-purple-100">{t('myPrinters.cards.breadcrumbPrinters')}</span>
        </div>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h3 className="text-2xl font-bold tracking-tight text-white">{t('myPrinters.title')}</h3>
            <p className="mt-0.5 text-sm text-purple-100/75">{t('myPrinters.subtitle')}</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {pluginEmbed && pluginCanRecover && currentUserId != null && (
              <button
                type="button"
                onClick={() => setShowRecovery(true)}
                className="flex items-center gap-2 rounded-xl border border-purple-400/30 bg-purple-500/10 px-3.5 py-2 text-sm font-medium text-purple-100 transition-colors hover:bg-purple-500/20"
              >
                <ArchiveRestore className="h-4 w-4" />
                {t('printerRecovery.open')}
              </button>
            )}
            <button
              type="button"
              onClick={() => setShowAdd(true)}
              className="flex items-center gap-2 rounded-xl bg-purple-600 px-4 py-2 text-sm font-semibold text-white shadow-lg shadow-purple-600/20 transition-colors hover:bg-purple-500"
            >
              <Plus className="h-4 w-4" />
              {t('addPrinter.title')}
            </button>
          </div>
        </div>
      </div>

      {showCompletedBanner && (
        <div className="flex items-center justify-between gap-3 rounded-2xl border border-emerald-400/30 bg-emerald-500/10 px-5 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-emerald-500/20 text-emerald-300">
              <CheckCheck className="h-5 w-5" />
            </div>
            <div>
              <p className="text-sm font-bold text-white">{t('myPrinters.cards.addedTitle')}</p>
              <p className="text-xs text-purple-100/80">
                {t('myPrinters.cards.addedHint')}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => setShowCompletedBanner(false)}
            aria-label={t('myPrinters.cards.hideNotice')}
            className="rounded-lg p-1.5 text-purple-200/75 hover:bg-white/10 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      {list.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2.5">
            <div className="relative w-64 max-w-full">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-purple-200/60" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder={t('myPrinters.cards.search')}
                className="w-full rounded-xl border border-white/15 bg-white/[0.04] py-2 pl-9 pr-3 text-xs text-white placeholder-purple-200/60 focus:border-purple-400 focus:outline-none"
              />
            </div>
            <div className="inline-flex rounded-xl border border-white/15 bg-white/[0.04] p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setFilterMode('all')}
                className={`rounded-lg px-3 py-1.5 font-medium transition ${
                  filterMode === 'all'
                    ? 'bg-white/15 text-white'
                    : 'text-purple-200/75 hover:text-white'
                }`}
              >
                {t('myPrinters.cards.filterAll')} · {list.length}
              </button>
              <button
                type="button"
                onClick={() => setFilterMode('needs_setup')}
                className={`rounded-lg px-3 py-1.5 font-medium transition ${
                  filterMode === 'needs_setup'
                    ? 'bg-white/15 text-white'
                    : 'text-purple-200/75 hover:text-white'
                }`}
              >
                {t('myPrinters.cards.filterNeedsSetup')}
                {needsSetupCount > 0 ? ` · ${needsSetupCount}` : ''}
              </button>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            {pluginEmbed && (
              <button
                type="button"
                onClick={() => setShowAdd(true)}
                className="inline-flex items-center gap-1.5 text-xs font-medium text-purple-100/85 transition hover:text-white"
              >
                <Import className="h-3.5 w-3.5 text-purple-300" />
                {t('myPrinters.cards.checkOrcaProfiles')}
              </button>
            )}
            {canShowFleet && (
              <ViewModeToggle
                value={fleetView ? 'list' : 'grid'}
                onChange={setStoredView}
                gridLabel={t('myPrinters.fleet.view.cards')}
                listLabel={t('myPrinters.fleet.view.fleet')}
                ariaLabel={t('myPrinters.fleet.view.label')}
                showLabels
              />
            )}
          </div>
        </div>
      )}

      <PrinterConnectionReview printers={list} userId={currentUserId} />
      <PrinterSuggestions
        confirmed={list}
        userId={currentUserId}
        onSetUp={() => {
          setSearchQuery('');
          setFilterMode('needs_setup');
        }}
      />
      {printersQuery.isPending ? (
        <p className="text-sm text-gray-400">{t('myPrinters.loading')}</p>
      ) : printersQuery.isError && !printersQuery.isFetchNextPageError ? (
        <div className="space-y-2 text-sm text-amber-300/80">
          <p>{t('myPrinters.loadError')}</p>
          <button
            type="button"
            onClick={() => void printersQuery.refetch()}
            className="inline-flex min-h-10 items-center rounded-lg border border-amber-300/30 px-3 py-2 text-amber-100 transition-colors hover:bg-amber-300/10"
          >
            {t('myPrinters.retry')}
          </button>
        </div>
      ) : list.length === 0 ? (
        showNewcomerGuide ? (
          <GuidedEmptyState
            icon={<LayeredPrinterIcon className="h-5 w-5" />}
            eyebrow={t('profilePage.newcomer.printers.eyebrow')}
            title={t('profilePage.newcomer.printers.title')}
            description={t('profilePage.newcomer.printers.description')}
            actionLabel={t('addPrinter.title')}
            onAction={() => setShowAdd(true)}
            guideLabel={t('profilePage.newcomer.howTo')}
            guideTo="/wiki/articles/printer-feed-guide?start=1&journey=user%3Aprinter&returnTo=%2Fprofile%3Ftab%3Dprinter-profiles"
          />
        ) : (
          <div className="rounded-xl border border-dashed border-white/15 p-6 text-center">
            <LayeredPrinterIcon className="w-7 h-7 text-gray-500 mx-auto mb-2" />
            <p className="text-sm text-gray-400">{t('myPrinters.empty')}</p>
            <p className="mt-1 text-xs text-gray-500">{t('myPrinters.emptyHint')}</p>
          </div>
        )
      ) : filteredList.length === 0 ? (
        <div className="rounded-2xl border border-white/12 bg-white/[0.03] p-8 text-center">
          <LayeredPrinterIcon className="mx-auto mb-3 h-9 w-9 text-purple-300/60" />
          <h4 className="text-base font-bold text-white">{t('myPrinters.cards.notFoundTitle')}</h4>
          <p className="mt-1 text-xs text-purple-100/75">
            {t('myPrinters.cards.notFoundHint')}
          </p>
          <button
            type="button"
            onClick={() => {
              setSearchQuery('');
              setFilterMode('all');
            }}
            className="mt-4 inline-flex items-center gap-2 rounded-xl bg-purple-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-purple-500"
          >
            {t('myPrinters.fleet.showAll')}
          </button>
        </div>
      ) : fleetView ? (
        <PrinterFleetList
          rows={fleet.rows.filter((row) => filteredIds.has(row.printer.id))}
          summary={fleet.summary}
          loadingRest={hasNextPage && !isFetchNextPageError}
          shown={fleetDetails}
          onToggleDetail={toggleFleetDetail}
          now={now}
          onOpenPrinter={(printer, tab) => setWorkspaceState({ printer, tab })}
          onOpenHistory={setHistoryPrinter}
        />
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
          {filteredList.map((printer) => {
            const printerBindings = bindingsByPrinter.get(printer.id) ?? [];
            const liveConnector = latestFreshStatusConnector(
              printer.connectors ?? [],
              now,
            );
            const live = liveConnector?.status_observation ?? null;
            const bundleAvailable = hasRestorableBundle(printer);
            const printerConfigurations = printer.printer_profile_ids
              .map((id) => {
                const profile = profileById.get(id);
                return profile ? { id, profile } : null;
              })
              .filter(
                (entry): entry is { id: number; profile: PrinterProfile } =>
                  entry != null,
              )
              .sort((left, right) => {
                const leftNozzle = primaryNozzle(left.profile);
                const rightNozzle = primaryNozzle(right.profile);
                if (leftNozzle != null && rightNozzle != null && leftNozzle !== rightNozzle) {
                  return leftNozzle - rightNozzle;
                }
                if (leftNozzle != null && rightNozzle == null) return -1;
                if (leftNozzle == null && rightNozzle != null) return 1;
                return left.profile.name.localeCompare(right.profile.name, i18n.language);
              });
            const configurationListExpanded =
              expandedConfigurationPrinterIds.has(printer.id);
            const configurationSectionOpen =
              openConfigurationPrinterIds.has(printer.id);
            const visibleConfigurations = configurationListExpanded
              ? printerConfigurations
              : printerConfigurations.slice(0, COLLAPSED_CONFIGURATION_LIMIT);
            const hiddenConfigurationCount =
              printerConfigurations.length - visibleConfigurations.length;
            const nozzleValues = Array.from(
              new Set(
                printerConfigurations.flatMap(({ profile }) =>
                  (profile.nozzle_diameters ?? []).filter(
                    (value) => typeof value === 'number' && Number.isFinite(value),
                  ),
                ),
              ),
            ).sort((left, right) => left - right);
            const formatNozzle = (value: number) =>
              value.toLocaleString(i18n.language, { maximumFractionDigits: 2 });
            const nozzleRange =
              nozzleValues.length === 0
                ? null
                : nozzleValues.length === 1
                  ? formatNozzle(nozzleValues[0])
                  : `${formatNozzle(nozzleValues[0])}–${formatNozzle(nozzleValues.at(-1)!)}`;

            const primaryBinding = printerBindings[0] ?? null;
            const primaryConnector = (printer.connectors ?? [])[0] ?? null;
            const isConnected =
              Boolean(liveConnector) ||
              Boolean(printer.reports_feed) ||
              printerBindings.some((b) => !b.status || b.status === 'bound');
            const isManualOnly =
              !isConnected &&
              !primaryBinding &&
              !primaryConnector &&
              printer.material_systems.some((sys) => sys.provider === 'manual');

            const connectionLabel = (() => {
              const rawProvider =
                primaryBinding?.provider ??
                primaryConnector?.provider ??
                printer.material_systems[0]?.provider ??
                null;
              if (!rawProvider || rawProvider === 'manual') {
                return pluginEmbed && isConnected ? 'OrcaSlicer' : t('myPrinters.cards.noConnection');
              }
              if (rawProvider === 'orca' || rawProvider === 'orca_plugin') return 'OrcaSlicer';
              if (rawProvider === 'octoprint' || rawProvider === 'octoprint_bridge') {
                return 'OctoPrint Bridge';
              }
              if (rawProvider === 'fh_edge' || rawProvider === 'edge') return 'FH Edge';
              if (rawProvider === 'bambu' || rawProvider === 'bambu_lan' || rawProvider === 'bambu_ams') {
                return pluginEmbed ? 'OrcaSlicer' : 'Bambu Lab';
              }
              if (rawProvider === 'moonraker' || rawProvider === 'happy_hare' || rawProvider === 'legacy') {
                return pluginEmbed ? 'OrcaSlicer' : 'Klipper / Moonraker';
              }
              return t(`presetSlots.connectionProvider.${rawProvider}`, {
                defaultValue: rawProvider,
              });
            })();

            const allActiveSlots = printer.material_systems.flatMap((sys) =>
              sys.slots.filter((slot) => slot.active && slot.displayed !== false),
            );
            const assignedSpoolCount = allActiveSlots.filter(
              (slot) => (slot.assignment?.spool_id ?? slot.legacy_projection?.spool_id) != null,
            ).length;

            const feedSummary = (() => {
              if (printer.material_systems.length === 0) return t('myPrinters.cards.feed.unknown');
              const sys = printer.material_systems[0];
              const regularSlots = sys.slots.filter(
                (s) =>
                  s.active &&
                  s.displayed !== false &&
                  s.kind !== 'bypass' &&
                  s.kind !== 'external',
              );
              const hasBypass = sys.slots.some(
                (s) => s.active && (s.kind === 'bypass' || s.kind === 'external'),
              );
              if (
                sys.kind === 'single_extruder' ||
                sys.kind === 'direct_feed' ||
                sys.kind === 'single' ||
                (regularSlots.length <= 1 && !hasBypass)
              ) {
                return t('myPrinters.cards.feed.single');
              }
              if (sys.provider === 'bambu' || sys.provider === 'bambu_ams' || sys.name.toUpperCase().includes('AMS')) {
                return `AMS · ${t('myPrinters.cards.feed.slots', { count: regularSlots.length })}${
                  hasBypass ? ` + ${t('myPrinters.cards.feed.external')}` : ''
                }`;
              }
              if (sys.kind === 'toolchanger') {
                return t('myPrinters.cards.feed.tools', { count: regularSlots.length });
              }
              return `MMU · ${t('myPrinters.cards.feed.channels', { count: regularSlots.length })}${
                hasBypass ? ` + ${t('myPrinters.cards.feed.bypass')}` : ''
              }`;
            })();

            const modelSubtitle =
              printerConfigurations[0]?.profile.printer_model || t('myPrinters.cards.physicalPrinter');

            return (
              <article
                key={printer.id}
                className="flex flex-col gap-3.5 rounded-2xl border border-white/12 bg-white/[0.04] p-5 transition hover:border-purple-400/30"
              >
                <div className="flex items-start gap-3 min-w-0">
                  <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-white/12 bg-purple-500/15 text-purple-200">
                    <LayeredPrinterIcon className="h-5 w-5" />
                  </div>
                  <div className="min-w-0 flex-1">
                    <h4 className="truncate text-base font-bold text-white">{printer.name}</h4>
                    <p className="truncate text-xs text-purple-200/70">{modelSubtitle}</p>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    {!pluginEmbed && (
                      <button
                        type="button"
                        onClick={() => void handlePrinterBundle(printer)}
                        disabled={
                          !bundleAvailable ||
                          bundleActionPrinterIds.has(printer.id)
                        }
                        className="flex h-7 w-7 items-center justify-center rounded-lg text-purple-200/70 transition-colors hover:bg-white/10 hover:text-white disabled:cursor-not-allowed disabled:opacity-35"
                        title={
                          !bundleAvailable
                            ? t('myPrinters.bundleUnavailable')
                            : t('myPrinters.downloadBundle')
                        }
                        aria-label={t('myPrinters.downloadBundle')}
                      >
                        {bundleActionPrinterIds.has(printer.id) ? (
                          <Loader2 className="h-4 w-4 animate-spin" />
                        ) : (
                          <Download className="h-4 w-4" />
                        )}
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => setHistoryPrinter(printer)}
                      className="flex h-7 w-7 items-center justify-center rounded-lg text-purple-200/70 transition-colors hover:bg-white/10 hover:text-white"
                      title={t('printJobs.open')}
                      aria-label={t('printJobs.open')}
                    >
                      <History className="h-4 w-4" />
                    </button>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                  {isConnected ? (
                    <span className="inline-flex items-center gap-1 rounded-full border border-emerald-400/35 bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-medium text-emerald-200">
                      <Check className="h-3 w-3" />
                      {t('myPrinters.cards.badge.connected')}
                    </span>
                  ) : isManualOnly ? (
                    <span className="inline-flex items-center gap-1 rounded-full border border-amber-400/35 bg-amber-500/15 px-2.5 py-0.5 text-[11px] font-medium text-amber-200">
                      <Clock className="h-3 w-3" />
                      {t('myPrinters.fleet.manual')}
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 rounded-full border border-amber-400/35 bg-amber-500/15 px-2.5 py-0.5 text-[11px] font-medium text-amber-200">
                      <Clock className="h-3 w-3" />
                      {t('myPrinters.cards.badge.needsConnection')}
                    </span>
                  )}
                  <span className="inline-flex items-center rounded-full border border-white/12 bg-white/[0.06] px-2.5 py-0.5 text-[11px] font-medium text-purple-100/80">
                    {t('myPrinters.cards.badge.personal')}
                  </span>
                </div>

                <dl className="space-y-2 border-t border-white/10 pt-3 text-xs">
                  <div className="flex items-baseline justify-between gap-3">
                    <dt className="text-purple-200/70">{t('myPrinters.cards.row.connection')}</dt>
                    <dd className="truncate font-semibold text-white">{connectionLabel}</dd>
                  </div>
                  <div className="flex items-baseline justify-between gap-3">
                    <dt className="text-purple-200/70">{t('myPrinters.cards.row.feed')}</dt>
                    <dd className="truncate font-semibold text-white">{feedSummary}</dd>
                  </div>
                  <div className="flex items-baseline justify-between gap-3">
                    <dt className="text-purple-200/70">{t('myPrinters.cards.row.profiles')}</dt>
                    <dd className="truncate font-semibold text-white">
                      {printerConfigurations.length || printer.printer_profile_ids.length} ·{' '}
                      {nozzleValues.length > 0
                        ? nozzleValues.map(formatNozzle).join(' / ')
                        : '0.4'}{' '}
                      {t('profilePage.mm')}
                    </dd>
                  </div>
                  <div className="flex items-baseline justify-between gap-3">
                    <dt className="text-purple-200/70">{t('myPrinters.cards.row.spools')}</dt>
                    <dd className="truncate font-semibold text-white">
                      {t('myPrinters.cards.spoolsAssigned', {
                        assigned: assignedSpoolCount,
                        total: allActiveSlots.length || '—',
                      })}
                    </dd>
                  </div>
                </dl>

                {live && (
                  <div className="rounded-xl border border-cyan-400/15 bg-cyan-400/[0.06] px-2.5 py-2 text-[11px] text-cyan-100/80">
                    <div className="flex min-w-0 items-center gap-1.5">
                      <Activity className="h-3.5 w-3.5 shrink-0 text-cyan-300" />
                      <span className="font-medium text-cyan-100">
                        {t(`presetSlots.bambu.state.${live.state}`, { defaultValue: live.state })}
                      </span>
                      {live.progress_percent != null && (
                        <span className="tabular-nums">{live.progress_percent}%</span>
                      )}
                      {live.current_layer != null && (
                        <span className="tabular-nums">
                          {t('myPrinters.liveLayer', {
                            current: live.current_layer,
                            total: live.total_layers ?? '—',
                          })}
                        </span>
                      )}
                      {live?.received_at && (
                        <span className="ml-auto shrink-0 text-cyan-100/45">
                          {new Date(live.received_at).toLocaleTimeString(i18n.language, {
                            hour: '2-digit',
                            minute: '2-digit',
                          })}
                        </span>
                      )}
                    </div>
                    {live.job_name && (
                      <p className="mt-1 truncate text-cyan-100/55" title={live.job_name}>
                        {live.job_name}
                      </p>
                    )}
                  </div>
                )}

                {printerConfigurations.length > 0 && (
                  <div className="space-y-1.5">
                    <button
                      type="button"
                      onClick={() =>
                        setOpenConfigurationPrinterIds((current) => {
                          const next = new Set(current);
                          if (next.has(printer.id)) next.delete(printer.id);
                          else next.add(printer.id);
                          return next;
                        })
                      }
                      className={`flex w-full items-center gap-2 rounded-xl border px-2.5 py-1.5 text-left text-[11px] transition-colors ${
                        configurationSectionOpen
                          ? 'border-purple-400/20 bg-purple-500/[0.08] text-gray-200'
                          : 'border-white/10 bg-white/[0.035] text-gray-400 hover:border-purple-400/20 hover:bg-purple-500/[0.06] hover:text-gray-200'
                      }`}
                      aria-expanded={configurationSectionOpen}
                    >
                      <span className="min-w-0 flex-1">
                        {t('profilePage.profilesCount', {
                          count: printerConfigurations.length,
                        })}
                        {nozzleRange && (
                          <>
                            {' · '}
                            {t('profilePage.nozzles')}: {nozzleRange} {t('profilePage.mm')}
                          </>
                        )}
                      </span>
                      <ChevronDown
                        className={`h-3.5 w-3.5 shrink-0 text-purple-300 transition-transform ${configurationSectionOpen ? 'rotate-180' : ''}`}
                      />
                    </button>
                    {configurationSectionOpen && visibleConfigurations.map(({ id, profile }) => (
                      <PrinterConfigurationRow
                        key={id}
                        profile={profile}
                        physicalPrinterName={printer.name}
                        printProfiles={printProfilesForConfiguration(id, profile)}
                        currentUserId={currentUserId}
                        onEdit={onEditConfiguration}
                        onView={onViewConfiguration}
                        onViewPrintProfile={onViewPrintProfile}
                        onEditPrintProfile={onEditPrintProfile}
                        onCreatePrintProfile={onCreatePrintProfile}
                        onDownloadPrintProfile={onDownloadPrintProfile}
                      />
                    ))}
                    {configurationSectionOpen && printerConfigurations.length > COLLAPSED_CONFIGURATION_LIMIT && (
                      <button
                        type="button"
                        onClick={() =>
                          setExpandedConfigurationPrinterIds((current) => {
                            const next = new Set(current);
                            if (next.has(printer.id)) next.delete(printer.id);
                            else next.add(printer.id);
                            return next;
                          })
                        }
                        className="flex w-full items-center justify-center rounded-xl border border-dashed border-white/10 px-2.5 py-1.5 text-[11px] text-purple-200 transition-colors hover:border-white/20 hover:bg-white/5 hover:text-white"
                        aria-expanded={configurationListExpanded}
                      >
                        {configurationListExpanded
                          ? t('profilePage.hideDetails')
                          : `${t('filamentDetailPage.showMorePresets')} +${hiddenConfigurationCount}`}
                      </button>
                    )}
                  </div>
                )}

                <div className="mt-auto flex flex-wrap items-center justify-between gap-2 border-t border-white/10 pt-3">
                  <button
                    type="button"
                    onClick={() => setWorkspaceState({ printer, tab: 'connection' })}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.06] px-3 py-1.5 text-xs font-medium text-white transition hover:bg-white/10"
                  >
                    <SlidersHorizontal className="h-3.5 w-3.5 text-purple-200" />
                    {t('myPrinters.cards.configure')}
                  </button>
                  <button
                    type="button"
                    onClick={() => setWorkspaceState({ printer, tab: 'feed' })}
                    className="inline-flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-xs font-medium text-purple-200 transition hover:bg-white/5 hover:text-white"
                  >
                    <Layers className="h-3.5 w-3.5" />
                    {t('myPrinters.cards.feedAndSpools')}
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      )}
      {printersQuery.hasNextPage &&
        !(printersQuery.isError && !printersQuery.isFetchNextPageError) &&
        (!fleetView || printersQuery.isFetchNextPageError) && (
        <div className="flex flex-col items-start gap-2">
          <button
            type="button"
            onClick={() => void printersQuery.fetchNextPage()}
            disabled={printersQuery.isFetchingNextPage}
            className="inline-flex min-h-10 items-center gap-2 rounded-lg border border-white/20 px-3 py-2 text-sm text-white transition-colors hover:bg-white/10 disabled:opacity-60"
          >
            {printersQuery.isFetchingNextPage && <Loader2 className="h-4 w-4 animate-spin" />}
            {printersQuery.isFetchingNextPage
              ? t('myPrinters.loadingMore')
              : t('myPrinters.loadMore')}
          </button>
          {printersQuery.isFetchNextPageError && (
            <p className="text-sm text-amber-300/80">{t('myPrinters.loadMoreError')}</p>
          )}
        </div>
      )}
    </div>

    {showRecovery && currentUserId != null && (
      <PrinterRecoveryModal
        ownerUserId={currentUserId}
        onClose={() => setShowRecovery(false)}
      />
    )}

    {settingsPrinter && (
      <PhysicalPrinterSettingsModal
        isOpen
        printer={settingsPrinter}
        bindings={bindings ?? []}
        onClose={() => setSettingsPrinter(null)}
        onEditConfiguration={(profile) => {
          setSettingsPrinter(null);
          onEditConfiguration?.(profile);
        }}
      />
    )}
    {historyPrinter && (
      <PrintJobHistoryModal
        printer={historyPrinter}
        onClose={() => {
          setHistoryPrinter(null);
          // A print may have been added or corrected in the history.
          void queryClient.invalidateQueries({ queryKey: RECENT_PRINT_JOBS_KEY });
        }}
      />
    )}
    </>
  );
}
