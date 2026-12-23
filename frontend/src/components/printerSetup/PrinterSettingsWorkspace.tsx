import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import {
  ArrowLeft,
  Check,
  CheckCircle2,
  ChevronRight,
  Clock,
  FileText,
  Info,
  Layers,
  Link2,
  Monitor,
  Pencil,
  RefreshCw,
  Save,
  Settings2,
  SlidersHorizontal,
  Trash2,
  AlertTriangle,
  Users,
  Wifi,
} from 'lucide-react';
import {
  devicesAPI,
  physicalPrintersAPI,
  presetsAPI,
  spoolsAPI,
  type PhysicalPrinter,
} from '../../api/client';
import { usePrinterSlotSpools } from '../../hooks/usePrinterSlotSpools';
import { formatLastSeen, useNow } from '../../utils/deviceLink';
import { materialSlotOwnLabel } from '../../utils/materialSlotComparison';
import { spoolmanLinkLost, usageIsNotCounted } from '../../utils/printerFleet';
import type { PrinterProfile } from '../../types/api';
import { ConfirmModal } from '../ConfirmModal';
import { toast } from '../Toast';
import { apiErrorDetail } from '../../utils/apiErrorDetail';
import { translateApiError } from '../../utils/translateApiError';
import {
  buildCreatePayloadFromDraft,
  buildSlotsForFeed,
  connectionCheckPlan,
  connectionMetaFor,
  FEED_KIND_META,
  feedOfPrinter,
  formatFeedSummary,
  type OnboardingFeedKind,
  type OnboardingRouteId,
  type WizardPrinterDraft,
  type WizardSlotDraft,
  savedAccountingMode,
  savedConnection,
} from './onboardingTypes';
import {
  CandidateProfilesModal,
  ConsumptionSetupModal,
  FeedTopologyModal,
  ManualPrinterModal,
} from './PrinterOnboardingModals';
import { ProductionPrinterSlots } from './OnboardingSlotSystem';
import { PrinterLiveConnectionPanel } from './PrinterLiveConnectionPanel';
import { activateConnection, askPrinter, checkedConnection } from './connectionLink';
import { isPluginEmbed, pluginTakesTypedAddress } from '../../utils/pluginBridge';
import { feedAdapterFor } from '../presetSlots/adapters';
import type { SlotSpoolRequest } from '../presetSlots/PresetSlotsPanel';

export type PrinterSettingsTab =
  | 'connection'
  | 'feed'
  | 'profiles'
  | 'accounting';

export interface PrinterSettingsWorkspaceProps {
  printer: PhysicalPrinter;
  allPrinters: PhysicalPrinter[];
  printerProfiles: PrinterProfile[];
  initialTab?: PrinterSettingsTab;
  onSelectPrinter: (printer: PhysicalPrinter) => void;
  onBack: () => void;
  onEditConfiguration?: (profile: PrinterProfile) => void;
  onOpenAddSpool?: (request?: SlotSpoolRequest) => void;
  /** The catalog model, attached Orca configurations, moving a connection, merging two cards. */
  onOpenAdvanced?: () => void;
}

function printerToDraft(printer: PhysicalPrinter): WizardPrinterDraft {
  const sys = printer.material_systems[0];
  const provider = sys?.provider ?? 'manual';

  const activeSlots = (sys?.slots ?? []).filter(
    (s) => s.active && s.displayed !== false,
  );

  const mappedSlots: WizardSlotDraft[] = activeSlots.map((s) => ({
    slotKey: `mslot-${s.id}`,
    providerIndex: s.provider_index,
    kind:
      s.kind === 'bypass'
        ? 'bypass'
        : s.kind === 'external'
          ? 'external'
          : 'slot',
    label:
      provider === 'bambu' && s.kind === 'slot'
        ? String(
            activeSlots
              .filter((x) => x.kind === 'slot')
              .findIndex((x) => x.id === s.id) + 1,
          )
        : s.kind === 'external'
          ? 'External spool'
          : s.kind === 'bypass'
            ? 'Bypass'
            : materialSlotOwnLabel(s, provider),
    spoolId: s.assignment?.spool_id ?? null,
    presetId: s.assignment?.preset_id ?? null,
    detectedMaterial: s.observation?.material ?? null,
    detectedColorHex: s.observation?.color_hex ?? null,
    materialSlotId: s.id,
    expectedRevision: s.assignment_revision,
  }));

  return {
    id: `settings:${printer.id}`,
    existingPrinterId: printer.id,
    alreadyAdded: true,
    selected: true,
    hidden: false,
    name: printer.name,
    modelName: printer.name,
    modelRecognized: true,
    ...savedConnection(printer),
    endpoint: printer.printer_hostname || '',
    profiles: [],
    nozzles: ['0.4'],
    printerProfileIds: printer.printer_profile_ids,
    connectionStatus: printer.reports_feed
      ? 'ready'
      : provider === 'manual'
        ? 'manual'
        : 'idle',
    feedConfigured: Boolean(sys),
    feedSource: sys ? 'auto' : 'none',
    ...feedOfPrinter(printer),
    activeFeedPath: 'system',
    slots: mappedSlots,
    accountingMode: savedAccountingMode(printer),
    accountingVerified: Boolean(printer.reports_feed || printer.has_api_key),
  };
}

function OwnerKeepsNote({ text }: { text: string }) {
  return (
    <div className="flex items-start gap-2 rounded-xl border border-white/10 bg-white/[0.03] px-4 py-3 text-xs text-purple-100/80">
      <Users className="mt-0.5 h-4 w-4 shrink-0 text-purple-300" />
      <span>{text}</span>
    </div>
  );
}

export function PrinterSettingsWorkspace({
  printer,
  allPrinters,
  printerProfiles,
  initialTab = 'connection',
  onSelectPrinter,
  onBack,
  onEditConfiguration,
  onOpenAddSpool,
  onOpenAdvanced,
}: PrinterSettingsWorkspaceProps) {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<PrinterSettingsTab>(initialTab);
  const [nameInput, setNameInput] = useState(printer.name);
  const [savingName, setSavingName] = useState(false);
  const [checkingConn, setCheckingConn] = useState(false);
  const [selectedNozzle, setSelectedNozzle] = useState('0.4');

  // Local override when the user switches route (e.g. to 'edge') before the first connector appears
  const [selectedRouteOverride, setSelectedRouteOverride] =
    useState<OnboardingRouteId | null>(null);
  // Address typed in the connection form, for the card below to connect by.
  const [typedAddress, setTypedAddress] = useState<string>();

  // Modals
  const [showEditConn, setShowEditConn] = useState(false);
  const [showTopology, setShowTopology] = useState(false);
  const [showAccounting, setShowAccounting] = useState(false);
  const [showAllProfiles, setShowAllProfiles] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const detailQuery = useQuery({
    queryKey: ['physical-printer-detail', printer.id],
    queryFn: ({ signal }) => physicalPrintersAPI.get(printer.id, signal),
    initialData: printer,
  });
  const livePrinter = detailQuery.data ?? printer;
  const now = useNow();
  const lostSpoolman = spoolmanLinkLost(livePrinter, now);
  // Another workshop member's printer: its connection, keys and deletion stay
  // with the owner; everything else works as with one's own.
  const mine = livePrinter.is_mine !== false;
  const ownerName = livePrinter.owner_name ?? '';

  // Another printer, or this one renamed elsewhere: start from what is saved.
  const savedIdentity = `${livePrinter.id}:${livePrinter.name}`;
  const [shownIdentity, setShownIdentity] = useState(savedIdentity);
  if (shownIdentity !== savedIdentity) {
    setShownIdentity(savedIdentity);
    setNameInput(livePrinter.name);
    setSelectedRouteOverride(null);
    setTypedAddress(undefined);
  }

  const spoolsQuery = useQuery({
    queryKey: ['spools'],
    queryFn: ({ signal }) => spoolsAPI.list(signal),
  });
  const spools = spoolsQuery.data ?? [];
  // A shared printer's slots may hold another member's spool.
  const { slotSpools } = usePrinterSlotSpools([livePrinter], {
    ownSpools: spools,
    enabled: spoolsQuery.isSuccess,
  });

  const presetsQuery = useQuery({
    queryKey: ['onboarding-presets'],
    queryFn: () => presetsAPI.list({ page: 1, size: 50, active_only: true }),
  });
  const presets = presetsQuery.data?.items ?? [];

  const draft = printerToDraft(livePrinter);
  const usageNotCounted = usageIsNotCounted(livePrinter);
  const usageReady = draft.accountingVerified && !usageNotCounted;
  const linkedProfiles = printerProfiles.filter((prof) =>
    livePrinter.printer_profile_ids.includes(prof.id),
  );
  const nozzleOptions = Array.from(
    new Set([
      '0.2',
      '0.4',
      '0.6',
      '0.8',
      ...linkedProfiles
        .flatMap((p) => (p.nozzle_diameters ?? []).map((n) => String(n)))
        .filter((v): v is string => Boolean(v)),
    ]),
  );

  const handleSaveName = async () => {
    const trimmed = nameInput.trim();
    if (!trimmed || trimmed === livePrinter.name) return;
    setSavingName(true);
    try {
      const updated = await physicalPrintersAPI.update(livePrinter.id, {
        name: trimmed,
      });
      queryClient.setQueryData(['physical-printer-detail', livePrinter.id], updated);
      await queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
      toast.success(t('printerWorkspace.toast.nameSaved'));
    } catch {
      toast.error(t('printerWorkspace.toast.nameFailed'));
    } finally {
      setSavingName(false);
    }
  };

  /**
   * Use the address typed in the connection form. It goes to the plugin only:
   * the site keeps no address of a printer. False when the printer could not
   * be linked and the person has been told so.
   */
  const linkByAddress = async (submitted: WizardPrinterDraft): Promise<boolean> => {
    const address = submitted.endpoint.trim();
    if (submitted.route !== 'orca' || !address || address === draft.endpoint) return true;
    const plan = connectionCheckPlan(submitted, isPluginEmbed(), pluginTakesTypedAddress());
    if (plan !== 'probe') {
      setTypedAddress(address);
      return true;
    }
    const answer = await askPrinter(t, submitted);
    const checked = checkedConnection(answer);
    if (!checked) {
      if (answer.code !== 'cancelled') {
        toast.error(t(`printerSetup.errors.${answer.code}`, { defaultValue: t('printerSetup.failed') }));
      }
      return false;
    }
    await physicalPrintersAPI.setupConnection(livePrinter.id, { connection: checked.connection });
    if (await activateConnection(t, livePrinter.id, submitted, checked)) return true;
    toast.error(t('printerWizard.toast.linkFailed'));
    return false;
  };

  const handleCheckConnection = async () => {
    setCheckingConn(true);
    try {
      await detailQuery.refetch();
      toast.info(t('printerWorkspace.toast.stateRefreshed'));
    } finally {
      setCheckingConn(false);
    }
  };

  const handleApplyTopology = async ({
    feedKind,
    slotCount,
    hasExternalSlot,
  }: {
    feedKind: OnboardingFeedKind;
    slotCount: number;
    hasExternalSlot: boolean;
  }) => {
    const newSlots = buildSlotsForFeed(feedKind, slotCount, hasExternalSlot);
    const sys = livePrinter.material_systems[0];
    const currentProvider = sys?.provider ?? 'manual';
    const provider =
      feedKind === 'ams'
        ? 'bambu'
        : feedKind === 'happy_hare'
          ? 'happy_hare'
          : feedKind === 'cfs'
            ? 'creality'
            : feedKind === 'ace' || feedKind === 'anycubic_built_in'
              ? 'anycubic'
              : currentProvider;
    const kind =
      feedKind === 'single'
        ? 'direct_feed'
        : feedKind === 'ams'
          ? 'ams'
          : feedKind === 'multi_tool'
            ? 'multi_tool'
            : 'mmu';
    const capabilities = [...feedAdapterFor(provider).capabilities];
    try {
      const slotsPayload = newSlots.map((s, idx) => ({
        provider_index: s.providerIndex,
        kind: s.kind,
        label:
          provider === 'bambu' && s.kind === 'slot'
            ? `AMS 1 · ${idx + 1}`
            : s.kind === 'external'
              ? 'External spool'
              : s.kind === 'bypass'
                ? 'Bypass'
                : s.label,
      }));
      let updated: PhysicalPrinter;
      if (sys) {
        updated = await physicalPrintersAPI.setupConnection(livePrinter.id, {
          material_system_id: sys.id,
          material_system_update: {
            name: t(FEED_KIND_META[feedKind].titleKey),
            provider,
            kind,
            slots: slotsPayload,
            expected_slots: sys.slots.map((s) => ({
              material_slot_id: s.id,
              expected_revision: s.assignment_revision,
              expected_spool_id:
                s.assignment?.spool_id ?? s.legacy_projection?.spool_id ?? null,
            })),
          },
        });
      } else {
        updated = await physicalPrintersAPI.setupConnection(livePrinter.id, {
          material_system: {
            name: t(FEED_KIND_META[feedKind].titleKey),
            provider,
            kind,
            capabilities: [...capabilities],
            slots: slotsPayload,
          },
        });
      }
      queryClient.setQueryData(['physical-printer-detail', livePrinter.id], updated);
      await queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
      toast.success(t('printerWorkspace.toast.feedSaved'));
    } catch (err) {
      toast.error(translateApiError(t, apiErrorDetail(err), t('printerWizard.toast.feedUpdateFailed')));
      void detailQuery.refetch();
    }
  };

  const handleDeletePrinter = async () => {
    setDeleting(true);
    try {
      await physicalPrintersAPI.remove(livePrinter.id);
      await queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
      toast.success(t('printerWorkspace.toast.deleted'));
      setConfirmDelete(false);
      onBack();
    } catch {
      toast.error(t('printerWorkspace.toast.deleteFailed'));
    } finally {
      setDeleting(false);
    }
  };

  const navItems: Array<{
    id: PrinterSettingsTab;
    label: string;
    icon: React.ComponentType<{ className?: string }>;
  }> = [
    { id: 'connection', label: t('printerWorkspace.tabs.connection'), icon: Link2 },
    { id: 'feed', label: t('printerWorkspace.tabs.feed'), icon: Layers },
    { id: 'profiles', label: t('printerWorkspace.tabs.profiles'), icon: FileText },
    { id: 'accounting', label: t('printerWorkspace.tabs.accounting'), icon: SlidersHorizontal },
  ];

  const isLiveConnected = Boolean(livePrinter.reports_feed);
  const assignedSpoolsCount = draft.slots.filter((s) => s.spoolId != null).length;

  return (
    <div className="space-y-4">
      {/* The way back first; switching to another printer sits beside it. */}
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1.5 text-sm font-medium text-purple-100 transition hover:text-white"
        >
          <ArrowLeft className="h-4 w-4" /> {t('printerSettings.backToPrinters')}
        </button>
        {allPrinters.length > 1 && (
          <label className="flex flex-wrap items-center gap-2.5 text-xs text-purple-200/80">
            <span>{t('printerSettings.otherPrinter')}</span>
            <select
              value={livePrinter.id}
              onChange={(e) => {
                const target = allPrinters.find(
                  (p) => p.id === Number(e.target.value),
                );
                if (target) onSelectPrinter(target);
              }}
              className="rounded-xl border border-white/15 bg-black/25 px-3 py-1.5 text-xs font-medium text-white focus:border-purple-400 focus:outline-none"
            >
              {allPrinters.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>

      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-[11px] font-bold uppercase tracking-wider text-purple-300">
            {t('printerWorkspace.header.eyebrow')}
          </p>
          <h2 className="mt-0.5 text-2xl font-bold tracking-tight text-white sm:text-[28px]">
            {livePrinter.name}
          </h2>
          <p className="mt-0.5 text-xs text-purple-200/75">
            {connectionMetaFor(draft.connection).label}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <span
            className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium ${
              isLiveConnected
                ? 'border-emerald-400/35 bg-emerald-500/15 text-emerald-200'
                : draft.route === 'manual'
                  ? 'border-white/15 bg-white/[0.06] text-purple-100'
                  : 'border-amber-400/35 bg-amber-500/15 text-amber-200'
            }`}
          >
            <Wifi className="h-3.5 w-3.5" />
            {isLiveConnected
              ? t('printerWorkspace.status.active')
              : draft.route === 'manual'
                ? t('printerSetup.manualTracking')
                : t('printerWorkspace.status.waiting')}
          </span>
          {!mine && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-white/15 bg-white/[0.06] px-3 py-1 text-xs font-medium text-purple-100">
              <Users className="h-3.5 w-3.5" />
              {t('printerWorkspace.header.sharedBy', { owner: ownerName })}
            </span>
          )}
        </div>
      </div>

      {/* 210px Sidebar + Content Grid */}
      <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-[210px_minmax(0,1fr)]">
        {/* Sticky Left Nav */}
        <nav
          aria-label={t('printerWorkspace.header.navLabel')}
          className="flex flex-col gap-1 rounded-2xl border border-white/15 bg-black/20 p-2 backdrop-blur-md"
        >
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = tab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setTab(item.id)}
                className={`flex min-h-[42px] items-center justify-between gap-2 rounded-xl px-3 py-2 text-left text-xs font-semibold transition ${
                  active
                    ? 'border border-purple-400/40 bg-purple-600/25 text-white'
                    : 'text-purple-100/80 hover:bg-white/[0.06] hover:text-white'
                }`}
              >
                <span className="flex items-center gap-2.5">
                  <Icon className="h-4 w-4 text-purple-300" />
                  {item.label}
                </span>
                <ChevronRight className="h-3.5 w-3.5 opacity-60" />
              </button>
            );
          })}
        </nav>

        {/* Content Pane */}
        <div className="rounded-2xl border border-white/15 bg-white/[0.04] p-6 text-white shadow-2xl backdrop-blur-md">
          {/* TAB 1: ПОДКЛЮЧЕНИЕ */}
          {tab === 'connection' && (
            <div className="space-y-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h3 className="text-lg font-bold text-white">{t('printerWorkspace.tabs.connection')}</h3>
                  <p className="mt-0.5 text-xs text-purple-100/75">
                    {t('printerWorkspace.connection.subtitle')}
                  </p>
                </div>
                {mine && (
                  <button
                    type="button"
                    onClick={() => setShowEditConn(true)}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.07] px-3.5 py-2 text-xs font-medium text-white hover:bg-white/10"
                  >
                    <Pencil className="h-3.5 w-3.5" /> {t('printerWorkspace.connection.edit')}
                  </button>
                )}
              </div>

              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                {/* Box 1: Ваш принтер */}
                <div className="space-y-3.5 rounded-2xl border border-white/10 bg-black/15 p-4">
                  <h4 className="text-sm font-bold text-white">{t('printerWorkspace.connection.yourPrinter')}</h4>
                  <div className="space-y-1.5">
                    <label className="block text-xs text-purple-200/75">
                      {t('printerWorkspace.connection.nameLabel')}
                    </label>
                    <input
                      type="text"
                      value={nameInput}
                      onChange={(e) => setNameInput(e.target.value)}
                      className="w-full rounded-xl border border-white/15 bg-black/25 px-3.5 py-2 text-sm text-white focus:border-purple-400 focus:outline-none"
                    />
                  </div>
                  <button
                    type="button"
                    disabled={
                      savingName ||
                      !nameInput.trim() ||
                      nameInput.trim() === livePrinter.name
                    }
                    onClick={() => void handleSaveName()}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-purple-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-purple-500 disabled:opacity-40"
                  >
                    <Save className="h-3.5 w-3.5" /> {t('printerWorkspace.connection.saveName')}
                  </button>

                  <dl className="space-y-2 border-t border-white/10 pt-3 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <dt className="text-purple-200/70">{t('printerWorkspace.connection.adapter')}</dt>
                      <dd className="font-medium text-white">
                        {connectionMetaFor(draft.connection).label}
                      </dd>
                    </div>
                    {mine && (
                      <div className="flex items-center justify-between gap-2">
                        <dt className="text-purple-200/70">{t('printerWorkspace.connection.address')}</dt>
                        <dd className="font-medium text-white">
                          {draft.endpoint || t('printerWorkspace.connection.localConnection')}
                        </dd>
                      </div>
                    )}
                  </dl>
                </div>

                {/* Box 2: Способ связи */}
                <div className="flex flex-col gap-3 rounded-2xl border border-white/10 bg-black/15 p-4">
                  <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-white/15 bg-white/[0.06] text-purple-200">
                    <Monitor className="h-4 w-4" />
                  </div>
                  <div>
                    <p className="text-[10px] font-bold uppercase tracking-wider text-purple-300">
                      {t('printerWorkspace.connection.routeEyebrow')}
                    </p>
                    <h4 className="mt-0.5 text-base font-bold text-white">
                      {draft.route === 'manual'
                        ? t('printerWorkspace.connection.routeManual')
                        : draft.route === 'native'
                          ? 'OctoPrint Bridge'
                          : draft.route === 'edge'
                            ? 'FH Edge'
                            : 'OrcaSlicer'}
                    </h4>
                    <p className="mt-1 text-xs text-purple-100/80">
                      {draft.route === 'manual'
                        ? t('printerWorkspace.connection.routeManualHint')
                        : draft.route === 'edge'
                          ? t('printerWizard.routeHints.edge')
                          : t('printerWorkspace.connection.routeHint')}
                    </p>
                  </div>

                  <span
                    className={`inline-flex w-fit items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
                      isLiveConnected
                        ? 'border-emerald-400/35 bg-emerald-500/15 text-emerald-200'
                        : 'border-white/15 bg-white/[0.06] text-purple-100'
                    }`}
                  >
                    <Wifi className="h-3 w-3" />
                    {isLiveConnected ? t('printerWorkspace.status.active') : t('printerWorkspace.status.readyToConnect')}
                  </span>

                  <div className="mt-auto pt-1">
                    <button
                      type="button"
                      disabled={checkingConn}
                      onClick={() => void handleCheckConnection()}
                      className="inline-flex items-center gap-1.5 rounded-xl bg-purple-600 px-4 py-2 text-xs font-semibold text-white hover:bg-purple-500 disabled:opacity-40"
                    >
                      <RefreshCw
                        className={`h-3.5 w-3.5 ${checkingConn ? 'animate-spin' : ''}`}
                      />
                      {t('printerSetup.batch.checkConnection')}
                    </button>
                  </div>
                </div>
              </div>

              {/* Live adapter pairing / Edge / LAN bridge / Moonraker key setup */}
              {mine ? (
                <PrinterLiveConnectionPanel
                  // A new address starts the connection anew.
                  key={typedAddress}
                  printer={livePrinter}
                  route={selectedRouteOverride ?? draft.route}
                  address={typedAddress}
                  autoConnect={Boolean(typedAddress)}
                  onAddressLinked={() => setTypedAddress(undefined)}
                  spools={spools}
                  onConnectionObserved={() => void detailQuery.refetch()}
                />
              ) : (
                <>
                  <OwnerKeepsNote text={t('printerWorkspace.shared.connectionByOwner', { owner: ownerName })} />
                  <PrinterLiveConnectionPanel
                    printer={livePrinter}
                    spools={spools}
                    sharedHelper
                    onConnectionObserved={() => void detailQuery.refetch()}
                  />
                </>
              )}

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 text-xs">
                <div className="flex items-start gap-2.5">
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-300" />
                  <div>
                    <p className="font-bold text-white">{t('printerWorkspace.connection.accessTitle')}</p>
                    <p className="text-purple-200/75">
                      {isLiveConnected
                        ? t('printerWorkspace.connection.accessChecked')
                        : t('printerWorkspace.connection.accessSaved')}
                    </p>
                  </div>
                </div>
                <div className="flex items-start gap-2.5">
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-300" />
                  <div>
                    <p className="font-bold text-white">{t('printerWorkspace.connection.equipment')}</p>
                    <p className="text-purple-200/75">
                      {formatFeedSummary(t, draft)}
                    </p>
                  </div>
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-white/[0.03] px-4 py-3 text-xs text-purple-100/80">
                <span className="inline-flex items-center gap-2">
                  <Info className="h-4 w-4 shrink-0 text-purple-300" />
                  {t('printerWorkspace.connection.reimportHint')}
                </span>
                <span className="inline-flex flex-wrap items-center gap-x-4 gap-y-2">
                  {mine && onOpenAdvanced && (
                    <button
                      type="button"
                      onClick={onOpenAdvanced}
                      className="inline-flex items-center gap-1 text-purple-100 transition hover:text-white"
                    >
                      <SlidersHorizontal className="h-3.5 w-3.5" /> {t('printerSettings.openAdvanced')}
                    </button>
                  )}
                  {mine && (
                    <button
                      type="button"
                      onClick={() => setConfirmDelete(true)}
                      className="inline-flex items-center gap-1 text-rose-300 transition hover:text-rose-200"
                    >
                      <Trash2 className="h-3.5 w-3.5" /> {t('printerWorkspace.connection.delete')}
                    </button>
                  )}
                </span>
              </div>
            </div>
          )}

          {/* TAB 2: ПОДАЧА И КАТУШКИ */}
          {tab === 'feed' && (
            <div className="space-y-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h3 className="text-lg font-bold text-white">
                    {t('printerWorkspace.tabs.feed')}
                  </h3>
                  <p className="mt-0.5 text-xs text-purple-100/75">
                    {t('printerWorkspace.feed.subtitle')}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setShowTopology(true)}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.07] px-3.5 py-2 text-xs font-medium text-white hover:bg-white/10"
                >
                  <Settings2 className="h-3.5 w-3.5" /> {t('printerWorkspace.feed.edit')}
                </button>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-white/10 bg-black/15 px-4 py-3.5">
                <div className="flex items-center gap-3">
                  <Layers className="h-5 w-5 text-purple-300" />
                  <div>
                    <p className="text-sm font-bold text-white">
                      {formatFeedSummary(t, draft)}
                    </p>
                    <p className="text-xs text-purple-200/75">
                      {isLiveConnected ? t('printerWorkspace.feed.fromPrinter') : t('printerWorkspace.feed.fromProfile')}
                    </p>
                  </div>
                </div>
                <span className="text-xs font-medium text-purple-100/85">
                  {t('printerWizard.slots.assigned', { assigned: assignedSpoolsCount, total: draft.slots.length })}
                </span>
              </div>

              <ProductionPrinterSlots
                printer={livePrinter}
                spools={spools}
                slotSpools={slotSpools}
                presets={presets}
                onOpenAddSpool={onOpenAddSpool}
                onUpdated={() => void detailQuery.refetch()}
              />

              <div className="flex items-center gap-2 rounded-xl border border-white/10 bg-white/[0.03] px-4 py-3 text-xs text-purple-100/80">
                <Info className="h-4 w-4 shrink-0 text-purple-300" />
                <span>
                  {t('printerWorkspace.feed.hint')}
                </span>
              </div>
            </div>
          )}

          {/* TAB 3: ПРОФИЛИ И СОПЛА */}
          {tab === 'profiles' && (
            <div className="space-y-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h3 className="text-lg font-bold text-white">
                    {t('printerWorkspace.tabs.profiles')}
                  </h3>
                  <p className="mt-0.5 text-xs text-purple-100/75">
                    {t('printerWorkspace.profiles.subtitle')}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setShowAllProfiles(true)}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.07] px-3.5 py-2 text-xs font-medium text-white hover:bg-white/10"
                >
                  <FileText className="h-3.5 w-3.5" /> {t('printerWorkspace.profiles.all')}
                </button>
                {mine && onOpenAdvanced && (
                  <button
                    type="button"
                    onClick={onOpenAdvanced}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.07] px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-white/15"
                  >
                    <Link2 className="h-3.5 w-3.5" /> {t('printerSettings.attachConfiguration')}
                  </button>
                )}
              </div>

              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <div className="space-y-3 rounded-2xl border border-white/10 bg-black/15 p-4">
                  <h4 className="text-sm font-bold text-white">
                    {t('printerWorkspace.profiles.nozzleTitle')}
                  </h4>
                  <div className="space-y-1.5">
                    <label className="block text-xs text-purple-200/75">
                      {t('printerWorkspace.profiles.diameter')}
                    </label>
                    <select
                      value={selectedNozzle}
                      onChange={(e) => setSelectedNozzle(e.target.value)}
                      className="w-full rounded-xl border border-white/15 bg-black/25 px-3.5 py-2 text-sm text-white focus:border-purple-400 focus:outline-none"
                    >
                      {nozzleOptions.map((noz) => (
                        <option key={noz} value={noz}>
                          {t('printerWizard.common.nozzleMm', { value: noz })}
                        </option>
                      ))}
                    </select>
                  </div>
                  <p className="text-xs text-purple-200/75">
                    {t('printerWorkspace.profiles.nozzleHint')}
                  </p>
                </div>

                <div className="flex flex-col gap-2.5 rounded-2xl border border-white/10 bg-black/15 p-4">
                  <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-white/15 bg-white/[0.06] text-purple-200">
                    <FileText className="h-4 w-4" />
                  </div>
                  <h4 className="text-sm font-bold text-white">
                    {t('printerWorkspace.profiles.orcaCount', { count: linkedProfiles.length })}
                  </h4>
                  <p className="text-xs leading-relaxed text-purple-100/80">
                    {t('printerWorkspace.profiles.belongHint')}
                  </p>
                </div>
              </div>

              {linkedProfiles.length > 0 ? (
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  {linkedProfiles.map((prof, idx) => (
                    <button
                      key={prof.id}
                      type="button"
                      onClick={() => onEditConfiguration?.(prof)}
                      className={`flex items-center justify-between gap-3 rounded-xl border px-4 py-3 text-left transition ${
                        idx === 0
                          ? 'border-purple-400/50 bg-purple-500/15'
                          : 'border-white/15 bg-black/15 hover:border-white/25'
                      }`}
                    >
                      <div className="flex items-center gap-3 min-w-0">
                        <FileText className="h-4 w-4 shrink-0 text-purple-300" />
                        <div className="min-w-0">
                          <p className="truncate text-xs font-bold text-white">
                            {prof.name}
                          </p>
                          <p className="text-[11px] text-purple-200/75">
                            {t('printerWizard.common.sourceOrca')}
                          </p>
                        </div>
                      </div>
                      {idx === 0 && (
                        <CheckCircle2 className="h-4 w-4 shrink-0 text-purple-200" />
                      )}
                    </button>
                  ))}
                </div>
              ) : mine ? (
                <div className="rounded-xl border border-dashed border-white/15 bg-white/[0.02] p-5 text-xs text-purple-100/80">
                  {t('printerWorkspace.profiles.empty')}
                </div>
              ) : (
                <OwnerKeepsNote text={t('printerWorkspace.shared.profilesByOwner', { owner: ownerName })} />
              )}
            </div>
          )}

          {/* TAB 4: УЧЁТ РАСХОДА */}
          {tab === 'accounting' && (
            <div className="space-y-5">
              <div>
                <h3 className="text-lg font-bold text-white">{t('printerWorkspace.tabs.accounting')}</h3>
                <p className="mt-0.5 text-xs text-purple-100/75">
                  {t('printerWorkspace.accounting.subtitle')}
                </p>
              </div>

              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <div className="flex flex-col gap-3 rounded-2xl border border-white/10 bg-black/15 p-4">
                  <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-white/15 bg-white/[0.06] text-purple-200">
                    <SlidersHorizontal className="h-4 w-4" />
                  </div>
                  <div>
                    <p className="text-[10px] font-bold uppercase tracking-wider text-purple-300">
                      {t('printerWorkspace.accounting.eyebrow')}
                    </p>
                    <h4 className="mt-0.5 text-base font-bold text-white">
                      {draft.accountingMode === 'moonraker'
                        ? 'Moonraker / Happy Hare'
                        : draft.accountingMode === 'octoprint'
                          ? 'OctoPrint Bridge'
                          : draft.accountingMode === 'manual'
                            ? t('printerWorkspace.accounting.manual')
                            : draft.accountingMode === 'edge'
                              ? 'FH Edge'
                              : t('printerWorkspace.accounting.plugin')}
                    </h4>
                  </div>
                  <span
                    className={`inline-flex w-fit items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
                      usageReady
                        ? 'border-emerald-400/35 bg-emerald-500/15 text-emerald-200'
                        : 'border-amber-400/35 bg-amber-500/15 text-amber-200'
                    }`}
                  >
                    {usageNotCounted ? <AlertTriangle className="h-3 w-3" /> : <Check className="h-3 w-3" />}
                    {usageNotCounted
                      ? t('printerSetup.usageNotCounted')
                      : draft.accountingVerified
                        ? t('printerWorkspace.accounting.verified')
                        : t('printerWorkspace.accounting.needsKey')}
                  </span>
                  {mine && (
                    <div className="mt-auto pt-1">
                      <button
                        type="button"
                        onClick={() => setShowAccounting(true)}
                        className="inline-flex items-center gap-1.5 rounded-xl bg-purple-600 px-4 py-2 text-xs font-semibold text-white hover:bg-purple-500"
                      >
                        <Settings2 className="h-3.5 w-3.5" /> {t('printerWorkspace.accounting.settings')}
                      </button>
                    </div>
                  )}
                </div>

                <div className="space-y-3 rounded-2xl border border-white/10 bg-black/15 p-4">
                  <h4 className="text-sm font-bold text-white">{t('printerWorkspace.accounting.readyTitle')}</h4>
                  <ul className="space-y-2 text-xs">
                    <li className="flex items-center gap-2">
                      {isLiveConnected ? (
                        <CheckCircle2 className="h-4 w-4 text-emerald-300" />
                      ) : (
                        <Clock className="h-4 w-4 text-amber-300" />
                      )}
                      <span className="text-purple-100">{t('printerWorkspace.accounting.connection')}</span>
                    </li>
                    <li className="flex items-center gap-2">
                      {assignedSpoolsCount > 0 ? (
                        <CheckCircle2 className="h-4 w-4 text-emerald-300" />
                      ) : (
                        <Clock className="h-4 w-4 text-purple-200/80" />
                      )}
                      <span className="text-purple-100">
                        {t('printerWorkspace.accounting.spools', { count: assignedSpoolsCount })}
                      </span>
                    </li>
                    <li className="flex items-center gap-2">
                      {lostSpoolman || usageNotCounted ? (
                        <AlertTriangle className="h-4 w-4 shrink-0 text-amber-300" />
                      ) : draft.accountingVerified ? (
                        <CheckCircle2 className="h-4 w-4 text-emerald-300" />
                      ) : (
                        <Clock className="h-4 w-4 text-amber-300" />
                      )}
                      <span className={lostSpoolman || usageNotCounted ? 'text-amber-200' : 'text-purple-100'}>
                        {lostSpoolman
                          ? t('printerWorkspace.accounting.spoolmanDisconnected')
                          : usageNotCounted
                            ? t('printerSetup.usageNotCounted')
                            : t('printerWorkspace.accounting.eventsSource')}
                      </span>
                    </li>
                  </ul>
                  <p className="text-xs leading-relaxed text-purple-200/75">
                    {lostSpoolman ? (
                      <>
                        {t('printerWorkspace.accounting.spoolmanNoteBefore')}
                        <code className="rounded bg-white/10 px-1 font-mono text-[11px]">[spoolman]</code>
                        {t('printerWorkspace.accounting.spoolmanNoteMiddle')}
                        <code className="rounded bg-white/10 px-1 font-mono text-[11px]">moonraker.conf</code>
                        {t('printerWorkspace.accounting.spoolmanNoteAfter')}{' '}
                        {now - Date.parse(lostSpoolman.received_at) < 60_000
                          ? t('printerWorkspace.accounting.spoolmanReportedNow')
                          : t('printerWorkspace.accounting.spoolmanReportedAgo', {
                              time: formatLastSeen(lostSpoolman.received_at, t, i18n.language, now),
                            })}
                      </>
                    ) : (
                      t('printerWorkspace.accounting.readNote')
                    )}
                  </p>
                </div>
              </div>

              {mine && (
                <PrinterLiveConnectionPanel
                  printer={livePrinter}
                  route={selectedRouteOverride ?? draft.route}
                  spools={spools}
                  onConnectionObserved={() => void detailQuery.refetch()}
                />
              )}

              <div className="flex items-center gap-2 rounded-xl border border-white/10 bg-white/[0.03] px-4 py-3 text-xs text-purple-100/80">
                <Info className="h-4 w-4 shrink-0 text-purple-300" />
                <span>
                  {t('printerWorkspace.accounting.sharedNote')}
                </span>
              </div>
            </div>
          )}

        </div>
      </div>

      {/* Modals inside Settings */}
      {showEditConn && (
        <ManualPrinterModal
          initialDraft={draft}
          initialStep={2}
          titleOverride={t('printerWorkspace.connection.edit')}
          onClose={() => setShowEditConn(false)}
          onSubmit={async (submitted) => {
            try {
              if (submitted.name.trim() !== livePrinter.name) {
                await physicalPrintersAPI.update(livePrinter.id, {
                  name: submitted.name.trim(),
                });
              }
              const payload = buildCreatePayloadFromDraft(t, submitted);
              const sys = livePrinter.material_systems[0];
              if (
                sys &&
                (payload.material_system.provider !== sys.provider ||
                  payload.material_system.kind !== sys.kind)
              ) {
                await physicalPrintersAPI.setupConnection(livePrinter.id, {
                  material_system_id: sys.id,
                  material_system_update: {
                    name: payload.material_system.name,
                    provider: payload.material_system.provider,
                    kind: payload.material_system.kind,
                    slots: payload.material_system.slots,
                    expected_slots: sys.slots.map((s) => ({
                      material_slot_id: s.id,
                      expected_revision: s.assignment_revision,
                      expected_spool_id:
                        s.assignment?.spool_id ??
                        s.legacy_projection?.spool_id ??
                        null,
                    })),
                  },
                });
              } else if (!sys) {
                await physicalPrintersAPI.setupConnection(livePrinter.id, {
                  material_system: payload.material_system,
                });
              }
              setSelectedRouteOverride(submitted.route);
              const linked = await linkByAddress(submitted);
              await detailQuery.refetch();
              await queryClient.invalidateQueries({
                queryKey: ['physical-printers'],
              });
              if (linked) toast.success(t('printerWorkspace.toast.connectionUpdated'));
            } catch {
              toast.error(t('printerWorkspace.toast.connectionFailed'));
            }
          }}
        />
      )}

      {showTopology && (
        <FeedTopologyModal
          draft={draft}
          onClose={() => setShowTopology(false)}
          onApply={(next) => void handleApplyTopology(next)}
        />
      )}

      {showAccounting && (
        <ConsumptionSetupModal
          draft={draft}
          usageNotCounted={usageNotCounted}
          onClose={() => setShowAccounting(false)}
          onIssueKey={async () => {
            try {
              const res = await devicesAPI.regenerateKey(livePrinter.id);
              return res.api_key ?? null;
            } catch {
              return null;
            }
          }}
          onConfirmAccounting={() => {
            void detailQuery.refetch();
            toast.success(t('printerWorkspace.toast.accountingSaved'));
          }}
        />
      )}

      {showAllProfiles && (
        <CandidateProfilesModal
          printerName={livePrinter.name}
          profiles={
            linkedProfiles.length > 0
              ? linkedProfiles.map((p) => p.name)
              : [t('printerWorkspace.profiles.notAttached')]
          }
          nozzles={linkedProfiles.map((p) =>
            p.nozzle_diameters?.[0] != null ? String(p.nozzle_diameters[0]) : '0.4',
          )}
          onClose={() => setShowAllProfiles(false)}
        />
      )}

      <ConfirmModal
        isOpen={confirmDelete}
        onClose={() => {
          if (!deleting) setConfirmDelete(false);
        }}
        onConfirm={() => void handleDeletePrinter()}
        isLoading={deleting}
        title={t('printerWorkspace.delete.title')}
        message={t('printerWorkspace.delete.message', { name: livePrinter.name })}
        confirmText={t('printerWorkspace.delete.confirm')}
      />
    </div>
  );
}
