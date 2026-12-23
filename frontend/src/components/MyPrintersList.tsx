import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useInfiniteQuery, useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { ArchiveRestore, CheckCheck, Download, Import, Loader2, Plus, X } from 'lucide-react';
import {
  physicalPrintersAPI,
  printProfilesAPI,
  printerProfilesAPI,
  type PhysicalPrinter,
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
import { Printer3DIcon } from './icons/Printer3DIcon';
import { PrintJobHistoryModal } from './PrintJobHistoryModal';
import {
  PrinterSettingsWorkspace,
  type PrinterSettingsTab,
} from './printerSetup/PrinterSettingsWorkspace';
import { feedKindOfSystem, type OnboardingFeedKind } from './printerSetup/onboardingTypes';
import type { SlotSpoolRequest } from './presetSlots/PresetSlotsPanel';
import { GuidedEmptyState } from './GuidedEmptyState';
import { PrinterRecoveryModal } from './PrinterRecoveryModal';
import { PrinterConnectionReview } from './PrinterConnectionReview';
import { PrinterSuggestions } from './PrinterSuggestions';
import { SearchField } from './SearchField';
import { DuplicatePrintersHint } from './DuplicatePrintersHint';
import { usePrinterContactEvents } from '../hooks/usePrinterContactEvents';
import { useNow } from '../utils/deviceLink';
import { useStoredUiFlags } from '../hooks/useStoredUiFlags';
import { RECENT_PRINT_JOBS_KEY, usePrinterFleet } from '../hooks/usePrinterFleet';
import {
  DEFAULT_FLEET_DETAILS,
  FLEET_DETAILS,
  fleetDetailsPreferenceKey,
  type FleetFocus,
} from '../utils/printerFleet';
import { PrinterFleetList } from './printerFleet/PrinterFleetList';
import {
  mergePhysicalPrinterPages,
  physicalPrinterQueryKeys,
} from '../utils/physicalPrinterQueries';

const COLLAPSED_CONFIGURATION_LIMIT = 4;

/** Feed units people know by the maker's own name. */
const FEED_UNIT_NAMES: Partial<Record<OnboardingFeedKind, string>> = { ams: 'AMS', cfs: 'CFS', ace: 'ACE' };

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
  // These screens take the list's place on the page. Each opens from its own
  // beginning, and the list comes back where the person has left it.
  const screen = useRef<HTMLDivElement>(null);
  const listPosition = useRef<number | null>(null);
  // The plugin's header stays on top of whatever is scrolled to; the site's scrolls away.
  const screenClass = pluginEmbed ? 'scroll-mt-28' : 'scroll-mt-4';
  const screenOpen = Boolean(workspaceState || showAdd || setupPrinter);
  const openFromList = (open: () => void) => {
    listPosition.current = window.scrollY;
    open();
  };
  useLayoutEffect(() => {
    if (screenOpen) {
      screen.current?.scrollIntoView({ block: 'start' });
    } else if (listPosition.current != null) {
      window.scrollTo({ top: listPosition.current });
      listPosition.current = null;
    }
  }, [screenOpen]);
  const [showCompletedBanner, setShowCompletedBanner] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [focus, setFocus] = useState<FleetFocus>('all');
  const [showRecovery, setShowRecovery] = useState(false);
  const [pluginCanRecover, setPluginCanRecover] = useState(false);
  const [bundleActionPrinterIds, setBundleActionPrinterIds] = useState<Set<number>>(
    () => new Set(),
  );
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

  const list = useMemo(
    () => mergePhysicalPrinterPages(printersQuery.data),
    [printersQuery.data],
  );
  const totalPrinters = printersQuery.data?.pages.at(-1)?.total ?? list.length;
  const [fleetDetails, toggleFleetDetail] = useStoredUiFlags(
    fleetDetailsPreferenceKey(pluginEmbed),
    currentUserId,
    FLEET_DETAILS,
    DEFAULT_FLEET_DETAILS,
  );
  const fleet = usePrinterFleet(list, currentUserId, now, true);
  const { hasNextPage, isFetchingNextPage, isFetchNextPageError, fetchNextPage } = printersQuery;
  useEffect(() => {
    // The list is counted and filtered as a whole, so its remaining pages load without a click.
    if (hasNextPage && !isFetchingNextPage && !isFetchNextPageError) {
      void fetchNextPage();
    }
  }, [hasNextPage, isFetchingNextPage, isFetchNextPageError, fetchNextPage]);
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
      <div ref={screen} className={screenClass}>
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
      </div>
    );
  }

  if (showAdd) {
    return (
      <div ref={screen} className={screenClass}>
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
      </div>
    );
  }
  if (setupPrinter) {
    return (
      <div ref={screen} className={screenClass}>
        <AddPhysicalPrinterModal
          isOpen
          variant="page"
          physicalPrinter={setupPrinter}
          onClose={() => setSetupPrinter(null)}
          onOpenAddSpool={onOpenAddSpool}
        />
      </div>
    );
  }

  const query = searchQuery.trim().toLowerCase();
  const rows = query
    ? fleet.rows.filter((row) => row.printer.name.toLowerCase().includes(query))
    : fleet.rows;

  const configurationsOf = (printer: PhysicalPrinter) =>
    printer.printer_profile_ids
      .map((id) => {
        const profile = profileById.get(id);
        return profile ? { id, profile } : null;
      })
      .filter((entry): entry is { id: number; profile: PrinterProfile } => entry != null)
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

  /** "Bambu Lab P1S · AMS · 4 slots": the model and how the printer is fed. */
  const subtitleOf = (printer: PhysicalPrinter): string => {
    const model = configurationsOf(printer)[0]?.profile.printer_model || null;
    const system = printer.material_systems[0];
    let feed: string | null = null;
    if (system) {
      const regular = system.slots.filter(
        (slot) => slot.active && slot.displayed !== false && slot.kind !== 'bypass' && slot.kind !== 'external',
      );
      const outer = system.slots.some(
        (slot) => slot.active && (slot.kind === 'bypass' || slot.kind === 'external'),
      );
      const oneSpoolKind = ['single_extruder', 'direct_feed', 'single'].includes(system.kind);
      const unit = system.provider === 'bambu_ams' || system.name.toUpperCase().includes('AMS')
        ? 'AMS'
        : FEED_UNIT_NAMES[feedKindOfSystem(system)];
      // A card added as a single spool lists several slots once the printer has named them.
      if (regular.length <= 1 && (oneSpoolKind || !outer)) {
        feed = t('myPrinters.cards.feed.single');
      } else if (unit) {
        feed = `${unit} · ${t('myPrinters.cards.feed.slots', { count: regular.length })}`;
      } else if (system.kind === 'toolchanger') {
        feed = t('myPrinters.cards.feed.tools', { count: regular.length });
      } else {
        feed = `MMU · ${t('myPrinters.cards.feed.channels', { count: regular.length })}`;
      }
    }
    return [model, feed].filter(Boolean).join(' · ') || t('myPrinters.fleet.noModel');
  };

  const renderConfigurations = (printer: PhysicalPrinter) => {
    const configurations = configurationsOf(printer);
    const expanded = expandedConfigurationPrinterIds.has(printer.id);
    const shown = expanded ? configurations : configurations.slice(0, COLLAPSED_CONFIGURATION_LIMIT);
    return (
      <>
        {shown.map(({ id, profile }) => (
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
        {configurations.length > COLLAPSED_CONFIGURATION_LIMIT && (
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
            className="flex w-full items-center justify-center rounded-lg border border-dashed border-white/10 px-2.5 py-1.5 text-xs text-white/65 transition-colors hover:text-white"
            aria-expanded={expanded}
          >
            {expanded
              ? t('profilePage.hideDetails')
              : `${t('filamentDetailPage.showMorePresets')} +${configurations.length - shown.length}`}
          </button>
        )}
      </>
    );
  };

  const renderActions = (printer: PhysicalPrinter) => {
    if (pluginEmbed) return null;
    const available = hasRestorableBundle(printer);
    const working = bundleActionPrinterIds.has(printer.id);
    return (
      <button
        type="button"
        onClick={() => void handlePrinterBundle(printer)}
        disabled={!available || working}
        className="flex h-7 w-7 items-center justify-center rounded-lg text-white/65 transition-colors hover:bg-white/10 hover:text-white disabled:cursor-not-allowed disabled:opacity-40"
        title={available ? t('myPrinters.downloadBundle') : t('myPrinters.bundleUnavailable')}
        aria-label={t('myPrinters.downloadBundle')}
      >
        {working ? <Loader2 className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />}
      </button>
    );
  };

  const quietButton =
    'inline-flex h-9 items-center gap-2 rounded-lg px-3 text-sm text-white/65 transition-colors hover:bg-white/10 hover:text-white';

  return (
    <>
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3">
        <h3 className="text-xl font-semibold text-white">
          {t('myPrinters.fleet.title')}
          {totalPrinters > 0 && (
            <span className="ml-2 font-mono text-sm font-normal tabular-nums text-white/45">
              {totalPrinters}
            </span>
          )}
        </h3>
        <div className="flex flex-wrap items-center gap-2">
          {list.length > 1 && (
            <SearchField
              value={searchQuery}
              onChange={setSearchQuery}
              placeholder={t('myPrinters.fleet.search')}
              label={t('myPrinters.cards.search')}
            />
          )}
          {pluginEmbed && list.length > 0 && (
            <button type="button" onClick={() => setShowAdd(true)} className={quietButton}>
              <Import className="h-4 w-4" />
              {t('myPrinters.cards.checkOrcaProfiles')}
            </button>
          )}
          {pluginEmbed && pluginCanRecover && currentUserId != null && (
            <button type="button" onClick={() => setShowRecovery(true)} className={quietButton}>
              <ArchiveRestore className="h-4 w-4" />
              {t('printerRecovery.open')}
            </button>
          )}
          <button
            type="button"
            onClick={() => setShowAdd(true)}
            className="inline-flex h-9 items-center gap-2 rounded-lg bg-purple-600 px-4 text-sm font-medium text-white transition-colors hover:bg-purple-500"
          >
            <Plus className="h-4 w-4" />
            {t('addPrinter.title')}
          </button>
        </div>
      </div>

      <DuplicatePrintersHint userId={currentUserId} />

      {showCompletedBanner && (
        <div className="flex items-center justify-between gap-3 rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
          <div className="flex min-w-0 items-start gap-3">
            <CheckCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-300" />
            <div className="min-w-0">
              <p className="text-sm font-medium text-white">{t('myPrinters.cards.addedTitle')}</p>
              <p className="text-xs text-white/65">{t('myPrinters.cards.addedHint')}</p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => setShowCompletedBanner(false)}
            aria-label={t('myPrinters.cards.hideNotice')}
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-white/65 transition-colors hover:bg-white/10 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      <PrinterConnectionReview printers={list} userId={currentUserId} />
      {printersQuery.isPending ? (
        <p className="text-sm text-white/65">{t('myPrinters.loading')}</p>
      ) : printersQuery.isError && !printersQuery.isFetchNextPageError ? (
        <div className="space-y-2 text-sm text-amber-200">
          <p>{t('myPrinters.loadError')}</p>
          <button
            type="button"
            onClick={() => void printersQuery.refetch()}
            className="inline-flex h-9 items-center rounded-lg border border-amber-300/30 px-3 text-amber-100 transition-colors hover:bg-amber-300/10"
          >
            {t('myPrinters.retry')}
          </button>
        </div>
      ) : list.length === 0 ? (
        showNewcomerGuide ? (
          <GuidedEmptyState
            icon={<Printer3DIcon size={20} />}
            eyebrow={t('profilePage.newcomer.printers.eyebrow')}
            title={t('profilePage.newcomer.printers.title')}
            description={t('profilePage.newcomer.printers.description')}
            actionLabel={t('addPrinter.title')}
            onAction={() => setShowAdd(true)}
            guideLabel={t('profilePage.newcomer.howTo')}
            guideTo="/wiki/articles/printer-feed-guide?start=1&journey=user%3Aprinter&returnTo=%2Fprofile%3Ftab%3Dprinter-profiles"
          />
        ) : (
          <div className="rounded-2xl border border-dashed border-white/15 p-6 text-center">
            <p className="text-sm text-white/65">{t('myPrinters.empty')}</p>
            <p className="mt-1 text-xs text-white/45">{t('myPrinters.emptyHint')}</p>
          </div>
        )
      ) : rows.length === 0 && query ? (
        <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-6 text-center">
          <p className="text-sm font-medium text-white">{t('myPrinters.cards.notFoundTitle')}</p>
          <p className="mt-1 text-xs text-white/65">{t('myPrinters.cards.notFoundHint')}</p>
          <button
            type="button"
            onClick={() => {
              setSearchQuery('');
              setFocus('all');
            }}
            className="mt-3 rounded-lg border border-white/15 px-3 py-1.5 text-xs font-medium text-white transition-colors hover:bg-white/10"
          >
            {t('myPrinters.fleet.showAll')}
          </button>
        </div>
      ) : (
        <PrinterFleetList
          rows={rows}
          summary={fleet.summary}
          focus={focus}
          onFocus={setFocus}
          loadingRest={hasNextPage && !isFetchNextPageError}
          shown={fleetDetails}
          onToggleDetail={toggleFleetDetail}
          now={now}
          onOpenPrinter={(printer, tab) => openFromList(() => setWorkspaceState({ printer, tab }))}
          onConnectPrinter={(printer) => openFromList(() => setSetupPrinter(printer))}
          onOpenHistory={setHistoryPrinter}
          subtitle={subtitleOf}
          configurationCount={(printer) => configurationsOf(printer).length}
          renderConfigurations={renderConfigurations}
          renderActions={renderActions}
        />
      )}
      {printersQuery.hasNextPage && printersQuery.isFetchNextPageError && (
        <div className="flex flex-col items-start gap-2">
          <button
            type="button"
            onClick={() => void printersQuery.fetchNextPage()}
            disabled={printersQuery.isFetchingNextPage}
            className="inline-flex h-9 items-center gap-2 rounded-lg border border-white/15 px-3 text-sm text-white transition-colors hover:bg-white/10 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {printersQuery.isFetchingNextPage && <Loader2 className="h-4 w-4 animate-spin" />}
            {printersQuery.isFetchingNextPage ? t('myPrinters.loadingMore') : t('myPrinters.loadMore')}
          </button>
          <p className="text-sm text-amber-200">{t('myPrinters.loadMoreError')}</p>
        </div>
      )}
      <PrinterSuggestions
        confirmed={list}
        userId={currentUserId}
        defaultOpen={!printersQuery.isPending && list.length === 0}
        onSetUp={() => {
          setSearchQuery('');
          setFocus('unset');
        }}
      />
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
