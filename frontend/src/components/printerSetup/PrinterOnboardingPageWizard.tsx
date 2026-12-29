import { useCallback, useEffect, useEffectEvent, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Box,
  Check,
  CheckCircle2,
  ChevronRight,
  Clock,
  Cpu,
  Ellipsis,
  FileText,
  Globe,
  HelpCircle,
  Info,
  Layers,
  Loader2,
  Plus,
  RefreshCw,
  Save,
  Settings2,
  ShieldCheck,
  Users,
  Wifi,
} from 'lucide-react';
import {
  physicalPrintersAPI,
  presetsAPI,
  spoolsAPI,
  type PhysicalPrinter,
} from '../../api/client';
import {
  isPluginEmbed,
  requestPluginCapabilities,
  requestPrinterSetup,
  subscribeToPluginCapabilities,
  TYPED_ADDRESS_CAPABILITY,
  type PrinterSetupCandidate,
} from '../../utils/pluginBridge';
import { LayeredPrinterIcon } from '../icons/LayeredPrinterIcon';
import { toast } from '../Toast';
import { apiErrorDetail } from '../../utils/apiErrorDetail';
import { translateApiError } from '../../utils/translateApiError';
import { slotSpoolId, usageIsNotCounted } from '../../utils/printerFleet';
import { WizardStepper } from './WizardStepper';
import {
  activateConnection,
  askPrinter,
  checkedConnection,
  type CheckedConnection,
} from './connectionLink';
import {
  awaitsConnection,
  buildCreatePayloadFromDraft,
  buildSlotsForFeed,
  feedIsKnown,
  candidateToDraft,
  connectionCheckPlan,
  connectionMetaFor,
  draftFromPhysicalPrinter,
  formatFeedSummary,
  materialSystemUpdate,
  makeIsSettled,
  savedConnection,
  withKnownConnection,
  withReportedFeed,
  type WizardPrinterDraft,
} from './onboardingTypes';
import { ConnectionStep, UnconnectedPrinterCard } from './ConnectionStep';
import { PRIMARY_BUTTON, SECONDARY_BUTTON } from './GuidedConnection';
import {
  CandidateProfilesModal,
  ClarifyCandidateModal,
  ConnectionHelpModal,
  FeedTopologyModal,
  ManualPrinterModal,
  OrcaPermissionSimulationModal,
} from './PrinterOnboardingModals';
import { ProductionPrinterSlots } from './OnboardingSlotSystem';
import { PrinterLiveConnectionPanel } from './PrinterLiveConnectionPanel';
import type { PrinterCard } from '../presetSlots/adapters/printerLink';
import type { SlotSpoolRequest } from '../presetSlots/PresetSlotsPanel';

export interface PrinterOnboardingPageWizardProps {
  onClose: () => void;
  onCompleted?: (savedIds: number[]) => void;
  onOpenPrinterSettings?: (printerId: number) => void;
  onOpenAddSpool?: (request?: SlotSpoolRequest) => void;
  physicalPrinter?: PhysicalPrinter;
}

function isDevOrcaMockUrl(): boolean {
  if (!import.meta.env.DEV || typeof window === 'undefined') return false;
  try {
    return new URLSearchParams(window.location.search).get('orca_dev_mock') === '1';
  } catch {
    return false;
  }
}

export function PrinterOnboardingPageWizard({
  onClose,
  onCompleted,
  onOpenPrinterSettings,
  onOpenAddSpool,
  physicalPrinter,
}: PrinterOnboardingPageWizardProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [step, setStep] = useState<'choose' | 'connection' | 'feed' | 'review'>(
    physicalPrinter ? 'connection' : 'choose',
  );
  // The site opened in a browser has no way to a printer; the plugin's page has.
  const inOrca = isPluginEmbed();
  const [pluginReady, setPluginReady] = useState<boolean | null>(null);
  const [typedAddressReady, setTypedAddressReady] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [checkingList, setCheckingList] = useState(false);
  const [savingAll, setSavingAll] = useState(false);
  const [preparingFeed, setPreparingFeed] = useState(false);
  const [persistedPrinters, setPersistedPrinters] = useState<Record<number, PhysicalPrinter>>(
    () => (physicalPrinter ? { [physicalPrinter.id]: physicalPrinter } : {}),
  );
  // The printer whose connection is being changed is the only card. It is
  // read once: later refreshes of the same printer must not wipe what the
  // person has entered meanwhile.
  const [drafts, setDrafts] = useState<WizardPrinterDraft[]>(() =>
    physicalPrinter ? [draftFromPhysicalPrinter(physicalPrinter)] : [],
  );
  const [activeDraftId, setActiveDraftId] = useState<string | null>(() =>
    physicalPrinter ? `existing:${physicalPrinter.id}` : null,
  );
  // The printer the person asked to connect by name; otherwise the step opens
  // the first one that waits.
  const [connectingId, setConnectingId] = useState<string | null>(null);
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  // Printers saved in this run, by card. A card is saved when it is first
  // needed, and several things may need it at once: it must be created once.
  const createdIds = useRef(new Map<string, number>());
  const savingCards = useRef(new Map<string, Promise<PhysicalPrinter>>());
  // What a queue of checks reads when a card's turn comes.
  const latestDrafts = useRef(drafts);
  useEffect(() => {
    latestDrafts.current = drafts;
  }, [drafts]);

  // Modals
  const [showHelp, setShowHelp] = useState(false);
  const [clarifyDraftId, setClarifyDraftId] = useState<string | null>(null);
  const [profilesDraftId, setProfilesDraftId] = useState<string | null>(null);
  // In a browser nobody but the person can name the make of a card without one.
  const [manualModalState, setManualModalState] = useState<{
    open: boolean;
    draftId: string | null;
    initialStep: 1 | 2;
  }>(() => (!inOrca && drafts[0]?.makeUnknown
    ? { open: true, draftId: drafts[0].id, initialStep: 2 }
    : { open: false, draftId: null, initialStep: 1 }));
  // The question opens by itself once; after that it is one button away.
  const makeAsked = useRef(!inOrca);
  const [recognizing, setRecognizing] = useState(inOrca);
  // What OrcaSlicer listed when the printer was looked up there.
  const orcaPrinters = useRef<PrinterSetupCandidate[]>([]);
  const discoveryRequest = useRef<ReturnType<typeof requestPrinterSetup> | null>(null);
  const recognizedPrinterId = useRef<number | null>(null);
  const editingPrinterId = physicalPrinter?.id;
  const [topologyDraftId, setTopologyDraftId] = useState<string | null>(null);
  const [permissionQueue, setPermissionQueue] = useState<{
    ids: string[];
    index: number;
  } | null>(null);

  const existingPrintersQuery = useQuery({
    queryKey: ['physical-printers-onboarding'],
    queryFn: ({ signal }) => physicalPrintersAPI.list(signal),
  });
  const existingPrinters = existingPrintersQuery.data ?? [];

  const spoolsQuery = useQuery({
    queryKey: ['spools'],
    queryFn: ({ signal }) => spoolsAPI.list(signal),
  });
  const spools = spoolsQuery.data ?? [];

  const presetsQuery = useQuery({
    queryKey: ['onboarding-presets'],
    queryFn: () => presetsAPI.list({ page: 1, size: 50, active_only: true }),
  });
  const presets = presetsQuery.data?.items ?? [];

  /** Ask for the make when neither the card nor OrcaSlicer has it. */
  const askMake = useCallback(() => {
    const [draft] = latestDrafts.current;
    if (!draft?.makeUnknown || makeAsked.current) return;
    makeAsked.current = true;
    setManualModalState({ open: true, draftId: draft.id, initialStep: 2 });
  }, []);

  // Plugin capability discovery
  useEffect(() => {
    if (!isPluginEmbed()) return;
    const unsub = subscribeToPluginCapabilities((caps) => {
      const ready = caps.has('printer-setup-v1');
      setPluginReady(ready);
      if (!ready) askMake();
      setTypedAddressReady(caps.has(TYPED_ADDRESS_CAPABILITY));
    });
    requestPluginCapabilities();
    return unsub;
  }, [askMake]);

  /**
   * Put the plugin's list on screen, keeping what the person has entered. A
   * card already being connected is only asked again, and only when the person
   * has asked for the fresh list.
   */
  const applyCandidates = (candidates: PrinterSetupCandidate[], askAgain = false) => {
    setDrafts((prev) => {
      const prevById = new Map(prev.map((d) => [d.id, d]));
      const savedHere = (d: WizardPrinterDraft) => d.existingPrinterId != null && !d.alreadyAdded;
      const again = (d: WizardPrinterDraft): WizardPrinterDraft =>
        askAgain && awaitsConnection(d) ? { ...d, connectionStatus: 'idle' } : d;
      const mapped = candidates.map((cand) => {
        const fresh = candidateToDraft(cand, existingPrinters);
        const old = prevById.get(fresh.id);
        if (!old) {
          // Its address changed, and with it the reference: the same printer.
          const moved = prev.find((d) => d.id.startsWith('cand:') && savedHere(d)
            && d.name === fresh.name && d.connection === fresh.connection
            && !candidates.some((item) => `cand:${item.connectionRef}` === d.id));
          return moved
            ? again({ ...moved, id: fresh.id, connectionRef: fresh.connectionRef }) : fresh;
        }
        if (old.connectionStatus !== 'idle' || savedHere(old)) return again(old);
        return {
          ...fresh,
          selected: fresh.alreadyAdded ? false : old.selected,
          hidden: old.hidden,
          name: old.name,
          modelName: old.modelName || fresh.modelName,
          modelRecognized: old.modelRecognized || fresh.modelRecognized,
          endpoint: old.endpoint || fresh.endpoint,
        };
      });
      const listed = new Set(mapped.flatMap((d) => [d.id, d.existingPrinterId]));
      const own = prev.filter((d) => !listed.has(d.id)
        && (d.id.startsWith('manual:') || (savedHere(d) && !listed.has(d.existingPrinterId))));
      return [...mapped, ...own];
    });
  };

  /** The person asked for a fresh list: show that it is being read. */
  const loadCandidates = async (showToast = false) => {
    if (!pluginReady) return;
    setScanning(true);
    try {
      const request = requestPrinterSetup('list');
      const res = await request;
      if (res.candidates) {
        discoveryRequest.current = request;
        applyCandidates(res.candidates, true);
        if (showToast) {
          toast.info(t('printerWizard.toast.listRefreshed'));
        }
      }
    } catch {
      // Keep existing drafts intact
    } finally {
      setScanning(false);
    }
  };

  const onDiscoveredCandidates = useEffectEvent((candidates: PrinterSetupCandidate[]) => {
    applyCandidates(candidates);
  });

  // Reconcile against the site's saved printers as they arrive, reusing the
  // plugin's list. Only a refresh requested by the person asks the plugin again.
  useEffect(() => {
    if (!pluginReady || editingPrinterId !== undefined) return;
    let current = true;
    const request = discoveryRequest.current ??= requestPrinterSetup('list');
    request
      .then((res) => {
        if (current && discoveryRequest.current === request && res.candidates) {
          onDiscoveredCandidates(res.candidates);
        }
      })
      .catch(() => {
        // Keep existing drafts intact
      });
    return () => {
      current = false;
    };
  }, [pluginReady, editingPrinterId, existingPrintersQuery.data]);

  const updateDraft = (
    id: string,
    updater: (prev: WizardPrinterDraft) => WizardPrinterDraft,
  ) => {
    setDrafts((prev) => prev.map((d) => (d.id === id ? updater(d) : d)));
  };

  const visibleStep1Drafts = useMemo(
    () => drafts.filter((d) => !d.hidden),
    [drafts],
  );
  const hiddenCount = drafts.filter((d) => d.hidden).length;
  const selectableDrafts = visibleStep1Drafts.filter((d) => !d.alreadyAdded);
  const selectedDrafts = drafts.filter((d) => d.selected && !d.hidden);
  const allSelectableChecked =
    selectableDrafts.length > 0 && selectableDrafts.every((d) => d.selected);

  const totalProfilesCount = visibleStep1Drafts.reduce(
    (sum, d) => sum + Math.max(1, d.profiles.length),
    0,
  );

  /** The saved printer behind a card, as last read from the site. */
  const savedPrinterOf = (draft: WizardPrinterDraft): PhysicalPrinter | null =>
    draft.existingPrinterId
      ? persistedPrinters[draft.existingPrinterId] ??
        existingPrinters.find((p) => p.id === draft.existingPrinterId) ??
        null
      : null;

  const rememberPrinter = (printer: PhysicalPrinter) => {
    setPersistedPrinters((prev) => ({ ...prev, [printer.id]: printer }));
  };

  const refreshPersistedPrinter = async (printerId: number) => {
    try {
      const fresh = await physicalPrintersAPI.get(printerId);
      rememberPrinter(fresh);
      setDrafts((prev) =>
        prev.map((d) => (d.existingPrinterId === fresh.id
          ? {
            ...withReportedFeed(d, fresh),
            accountingVerified: d.accountingVerified || fresh.reports_feed,
          }
          : d)),
      );
      await queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
    } catch {
      // Ignore transient fetch errors during refresh
    }
  };

  const savedIdOf = (draft: WizardPrinterDraft): number | undefined =>
    draft.existingPrinterId ?? createdIds.current.get(draft.id);

  /** The printer behind a card, created when it is not on the site yet. */
  const saveCard = (draft: WizardPrinterDraft): Promise<PhysicalPrinter> => {
    const running = savingCards.current.get(draft.id);
    if (running) return running;
    const saving = (async () => {
      const savedId = savedIdOf(draft);
      if (savedId) {
        const known = persistedPrinters[savedId]
          ?? existingPrinters.find((p) => p.id === savedId)
          ?? await physicalPrintersAPI.get(savedId);
        rememberPrinter(known);
        return known;
      }
      const created = await physicalPrintersAPI.create(buildCreatePayloadFromDraft(t, draft));
      // The card is tied to its printer at once: a retry after a failure
      // further on must not create a second one.
      createdIds.current.set(draft.id, created.id);
      rememberPrinter(created);
      setDrafts((prev) =>
        prev.map((d) => (d.id === draft.id ? { ...d, existingPrinterId: created.id } : d)),
      );
      void queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
      return created;
    })().finally(() => savingCards.current.delete(draft.id));
    savingCards.current.set(draft.id, saving);
    return saving;
  };

  /**
   * Give a saved printer the protocol now chosen on its card. The server
   * refuses once the printer has been connected by another one.
   */
  const matchProtocol = async (
    printer: PhysicalPrinter, draft: WizardPrinterDraft,
  ): Promise<PhysicalPrinter> => {
    const before = savedConnection(printer);
    if (printer.material_systems.length > 0 && before.connection === draft.connection
      && (draft.route !== 'manual' || before.route === 'manual')) return printer;
    const { material_system: wanted } = buildCreatePayloadFromDraft(t, draft);
    // The server compares the slots with what the page has seen of them.
    const [system] = (await physicalPrintersAPI.get(printer.id)).material_systems;
    const updated = await physicalPrintersAPI.setupConnection(
      printer.id, system ? materialSystemUpdate(system, wanted) : { material_system: wanted },
    );
    rememberPrinter(updated);
    void queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
    return updated;
  };

  /** The card's printer, ready to be connected; null after telling why it is not. */
  const prepareCard = async (draft: WizardPrinterDraft): Promise<PrinterCard | null> => {
    try {
      const printer = await matchProtocol(await saveCard(draft), draft);
      const [system] = printer.material_systems;
      if (system) return { printer, system };
      toast.error(t('printerWizard.toast.saveFailed'));
    } catch (err) {
      toast.error(translateApiError(t, apiErrorDetail(err), t('printerWizard.toast.saveFailed')));
    }
    return null;
  };

  /** The card on the site as the person leaves it, connected or not. */
  const keepCard = async (draft: WizardPrinterDraft): Promise<PhysicalPrinter> => {
    const printer = await saveCard(draft);
    try {
      return await matchProtocol(printer, draft);
    } catch {
      // It stays connected the way it was; nothing is lost by that.
      return printer;
    }
  };

  /** Have the plugin read a printer that has answered, from now on. */
  const takeOver = async (
    draft: WizardPrinterDraft, checked: CheckedConnection,
  ): Promise<boolean> => {
    try {
      const alreadySaved = savedIdOf(draft) != null || savingCards.current.has(draft.id);
      const printer = await matchProtocol(await saveCard({ ...draft, checked }), draft);
      if (alreadySaved) {
        await physicalPrintersAPI.setupConnection(printer.id, { connection: checked.connection });
      }
      if (!await activateConnection(t, printer.id, draft, checked)) return false;
      await refreshPersistedPrinter(printer.id);
      return true;
    } catch (err) {
      const detail = apiErrorDetail(err);
      if (detail) toast.error(translateApiError(t, detail, t('printerWizard.toast.linkFailed')));
      return false;
    }
  };

  /** Ask a Klipper printer and, when it answers, connect it right away. */
  const probeDraft = async (draft: WizardPrinterDraft) => {
    const plan = connectionCheckPlan(draft, pluginReady === true, typedAddressReady);
    // An answer belongs to the address it came from: a new check starts clean.
    updateDraft(draft.id, (d) => ({
      ...d, connectionStatus: plan === 'probe' ? 'checking' : plan, checked: undefined,
    }));
    if (plan !== 'probe') return;
    const finish = (connectionStatus: WizardPrinterDraft['connectionStatus']) => {
      updateDraft(draft.id, (d) => ({ ...d, connectionStatus }));
    };
    try {
      const res = await askPrinter(t, draft);
      if (!res.ok) {
        finish(res.code === 'host_permission' ? 'permission'
          : res.code === 'cancelled' ? 'permission_cancelled'
            : res.code === 'timeout' ? 'permission_timeout'
              // The plugin keeps what it found for ten minutes. This is not a
              // printer that is down: the list has to be read again.
              : res.code === 'connection_not_found' ? 'stale' : 'offline');
        return;
      }
      const checked = checkedConnection(res);
      const answered = (d: WizardPrinterDraft): WizardPrinterDraft => ({
        ...d,
        checked,
        printerHostname: res.printerHostname ?? d.printerHostname,
        ...(res.provider === 'happy_hare' && res.gateCount
          ? {
              feedKind: 'happy_hare' as const,
              slotCount: res.gateCount,
              feedConfigured: true,
              feedSource: 'auto' as const,
              slots: buildSlotsForFeed('happy_hare', res.gateCount, d.hasExternalSlot, d.slots),
            }
          : {}),
      });
      updateDraft(draft.id, answered);
      finish(!checked || await takeOver(answered(draft), checked) ? 'ready' : 'link_failed');
    } catch {
      finish('offline');
    }
  };

  /**
   * Find the printer whose connection is being set up among those OrcaSlicer
   * knows: then neither its make nor its address is asked for.
   */
  const recognizePrinter = () => {
    const before = latestDrafts.current[0];
    void requestPrinterSetup('list').then(
      ({ candidates }) => recognizeAmong(before, candidates),
      // Without a list the guide asks for the address instead.
      () => recognizeAmong(before, undefined),
    );
  };

  const recognizeAmong = async (
    before: WizardPrinterDraft, candidates: PrinterSetupCandidate[] | undefined,
  ) => {
    setRecognizing(false);
    const now = latestDrafts.current[0];
    if (!candidates) {
      askMake();
      return;
    }
    orcaPrinters.current = candidates;
    // The person has chosen another way meanwhile: theirs stands.
    if (now.connection !== before.connection || now.route !== before.route) return;
    // An entry OrcaSlicer no longer had is looked for afresh.
    const known = withKnownConnection(now.connectionStatus === 'stale'
      ? { ...now, connectionStatus: 'idle', connectionRef: undefined, addressKnown: undefined }
      : now, candidates);
    if (known === now) {
      askMake();
      return;
    }
    if (now.makeUnknown) setManualModalState({ open: false, draftId: null, initialStep: 1 });
    updateDraft(now.id, () => known);
    if (known.connectionRef && awaitsConnection(known)
      && connectionCheckPlan(known, true) === 'probe') await probeDraft(known);
  };

  const recognizeOnEntry = useEffectEvent(() => recognizePrinter());

  useEffect(() => {
    if (!pluginReady || editingPrinterId === undefined || recognizedPrinterId.current === editingPrinterId) return;
    recognizedPrinterId.current = editingPrinterId;
    recognizeOnEntry();
  }, [pluginReady, editingPrinterId]);

  /** Ask the printers that can be asked, one at a time: each may need a permission. */
  const checkWaiting = async (waiting: WizardPrinterDraft[]) => {
    setCheckingList(true);
    try {
      for (const { id, connectionStatus } of waiting) {
        if (connectionStatus !== 'idle') continue;
        const draft = latestDrafts.current.find((d) => d.id === id);
        if (draft?.connectionStatus === 'idle') await probeDraft(draft);
      }
    } finally {
      setCheckingList(false);
    }
  };

  /** Open the connection step, on this printer when the person has named one. */
  const goToConnection = (draftId: string | null = null) => {
    setConnectingId(draftId);
    if (draftId) setActiveDraftId(draftId);
    setStep('connection');
  };

  const advanceToStep2 = () => {
    if (selectedDrafts.length === 0) return;
    goToConnection();
    void checkWaiting(selectedDrafts);
  };

  const advanceToStep3 = async () => {
    // Nothing is known about this printer yet, so there is nothing to save or feed.
    if (selectedDrafts.some((d) => d.makeUnknown)) {
      onClose();
      return;
    }
    if (!activeDraftId || !selectedDrafts.some((d) => d.id === activeDraftId)) {
      setActiveDraftId(selectedDrafts[0]?.id ?? null);
    }
    setPreparingFeed(true);
    try {
      for (const draft of selectedDrafts) await keepCard(draft);
      setStep('feed');
    } catch (err) {
      toast.error(translateApiError(
        t, apiErrorDetail(err), t('printerWizard.toast.prepareSlotsFailed'),
      ));
    } finally {
      setPreparingFeed(false);
    }
  };

  const persistSelectedPrinters = async (isLater: boolean) => {
    // A printer left without an answer about its make stays as it was: saving it
    // would turn it into one kept by hand, which nobody has asked for.
    if (selectedDrafts.every((d) => d.makeUnknown)) {
      onClose();
      return;
    }
    setSavingAll(true);
    const savedIds: number[] = [];
    try {
      for (const draft of selectedDrafts) {
        const printer = await keepCard(draft);
        const name = draft.name.trim();
        // The slots are saved on their own step as they are filled.
        if (name && name !== printer.name) await physicalPrintersAPI.update(printer.id, { name });
        savedIds.push(printer.id);
      }
      await queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
      await queryClient.invalidateQueries({
        queryKey: ['physical-printers-onboarding'],
      });
      await queryClient.invalidateQueries({ queryKey: ['spools'] });

      if (isLater) {
        toast.info(t('printerWizard.toast.progressSaved'));
        onClose();
      } else {
        toast.success(t('printerWizard.toast.printersSaved'));
        if (onCompleted) {
          onCompleted(savedIds);
        } else {
          onClose();
        }
      }
    } catch {
      toast.error(t('printerWizard.toast.saveFailed'));
    } finally {
      setSavingAll(false);
    }
  };

  const activeFeedDraft =
    selectedDrafts.find((d) => d.id === activeDraftId) ??
    selectedDrafts[0] ??
    null;

  const unconnected = selectedDrafts.filter(awaitsConnection);
  const connectedOnReview = selectedDrafts.filter((d) => !awaitsConnection(d));
  const reviewText = unconnected.length === 0 ? 'printerWizard.review'
    : `printerWizard.review.${selectedDrafts.length === 1 ? 'unconnected' : 'someUnconnected'}`;

  const clarifyTarget = drafts.find((d) => d.id === clarifyDraftId) ?? null;
  const profilesTarget = drafts.find((d) => d.id === profilesDraftId) ?? null;
  const manualTarget = manualModalState.draftId
    ? drafts.find((d) => d.id === manualModalState.draftId) ?? null
    : null;
  const manualPrinter = manualTarget && savedPrinterOf(manualTarget);
  const topologyTarget = drafts.find((d) => d.id === topologyDraftId) ?? null;
  const currentPermissionDraft = permissionQueue
    ? drafts.find((d) => d.id === permissionQueue.ids[permissionQueue.index]) ?? null
    : null;

  return (
    <div className="space-y-4" onClick={() => openMenuId && setOpenMenuId(null)}>
      {/* Breadcrumbs on EVERY step */}
      <nav
        aria-label="Breadcrumb"
        className="flex items-center gap-1.5 text-xs text-purple-200/75"
      >
        <span>{t('printerSetup.pageFlow.breadcrumbProfile')}</span>
        <ChevronRight className="h-3 w-3 opacity-60" />
        <button
          type="button"
          disabled={savingAll}
          onClick={onClose}
          className="transition hover:text-white disabled:opacity-40"
        >
          {t('printerSetup.pageFlow.breadcrumbPrinters')}
        </button>
        <ChevronRight className="h-3 w-3 opacity-60" />
        <span className="text-purple-100">{t('printerSetup.pageFlow.breadcrumbSetup')}</span>
      </nav>

      {/* Page Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2
            id="printer-setup-title"
            className="text-2xl font-bold tracking-tight text-white sm:text-[28px]"
          >
            {t('printerSetup.pageFlow.pageTitle')}
          </h2>
          <p className="mt-1 text-sm text-purple-100/75">
            {t('printerSetup.pageFlow.pageSubtitle')}
          </p>
        </div>
        <button
          type="button"
          disabled={savingAll}
          onClick={() => void persistSelectedPrinters(true)}
          className="inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-medium text-purple-100/85 transition hover:bg-white/10 hover:text-white disabled:opacity-40"
        >
          <Save className="h-3.5 w-3.5" />
          {t('printerSetup.pageFlow.continueLater')}
        </button>
      </div>

      {/* Main Wizard Frosted Glass Panel */}
      <div className="flex w-full flex-col overflow-hidden rounded-2xl border border-white/15 bg-white/[0.04] text-white shadow-2xl backdrop-blur-md">
        <WizardStepper
          currentStep={step}
          connectionPending={unconnected.length > 0}
          onSelectStep={(target) => {
            if (savingAll || preparingFeed) return;
            if (physicalPrinter && target === 'choose') return;
            if (target === 'feed') {
              void advanceToStep3();
              return;
            }
            if (target === 'connection') {
              goToConnection();
              return;
            }
            setStep(target);
          }}
        />

        <div className="space-y-5 px-6 py-6 sm:px-8 sm:py-7">
          {/* ================= STEP 1: ПРИНТЕРЫ ================= */}
          {step === 'choose' && (
            <div className="space-y-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <p className="text-[11px] font-bold uppercase tracking-wider text-purple-300">
                    {t('printerWizard.choose.eyebrow')}
                  </p>
                  <h3 className="mt-1 text-xl font-bold text-white sm:text-2xl">
                    {visibleStep1Drafts.length > 0
                      ? t('printerSetup.pageFlow.foundTitle')
                      : t('printerWizard.choose.titleEmpty')}
                  </h3>
                  <p className="mt-1 text-sm text-purple-100/80">
                    {t('printerSetup.pageFlow.foundSubtitle')}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() =>
                    setManualModalState({
                      open: true,
                      draftId: null,
                      initialStep: 1,
                    })
                  }
                  className="inline-flex items-center gap-1.5 rounded-xl border border-white/20 bg-white/[0.07] px-4 py-2.5 text-sm font-medium text-white transition hover:border-purple-400/60 hover:bg-purple-500/20"
                >
                  <Plus className="h-4 w-4" />
                  {t('printerSetup.newDevice')}
                </button>
              </div>

              {/* OrcaSlicer Summary Strip */}
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/10 bg-white/[0.04] px-4 py-3 text-xs">
                <div className="flex flex-wrap items-center gap-2.5 text-purple-100/85">
                  <Wifi
                    className={`h-4 w-4 shrink-0 ${
                      pluginReady ? 'text-emerald-300' : 'text-purple-300/70'
                    }`}
                  />
                  {pluginReady ? (
                    <>
                      <span className="font-semibold text-white">
                        {t('printerSetup.pageFlow.orcaConnected')}
                      </span>
                      <span className="text-white/25" aria-hidden="true">
                        |
                      </span>
                      <span className="text-purple-100/80">
                        {t('printerWizard.counts.profiles', { count: totalProfilesCount })}{' '}
                        ·{' '}
                        {t('printerWizard.counts.connections', { count: visibleStep1Drafts.length })}
                      </span>
                    </>
                  ) : (
                    <span>
                      {t('printerWizard.choose.pluginHint')}
                    </span>
                  )}
                </div>
                {pluginReady && (
                  <button
                    type="button"
                    disabled={scanning}
                    onClick={() => void loadCandidates(true)}
                    className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium text-purple-100/85 transition hover:bg-white/10 hover:text-white disabled:opacity-40"
                  >
                    <RefreshCw
                      className={`h-3.5 w-3.5 ${scanning ? 'animate-spin' : ''}`}
                    />
                    {scanning ? t('printerWizard.choose.checking') : t('printerSetup.pageFlow.refreshShort')}
                  </button>
                )}
              </div>

              {/* Selection Bar */}
              {visibleStep1Drafts.length > 0 && (
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <label className="inline-flex cursor-pointer items-center gap-2.5 text-xs font-medium text-purple-100/85 hover:text-white">
                    <input
                      type="checkbox"
                      checked={allSelectableChecked}
                      disabled={selectableDrafts.length === 0}
                      onChange={() => {
                        const targetVal = !allSelectableChecked;
                        setDrafts((prev) =>
                          prev.map((d) =>
                            d.hidden || d.alreadyAdded
                              ? d
                              : { ...d, selected: targetVal },
                          ),
                        );
                      }}
                      className="h-4 w-4 rounded border-white/30 bg-white/10 accent-purple-500"
                    />
                    <span>{t('printerWizard.choose.selectAll')}</span>
                  </label>
                  <span className="text-xs text-purple-200/80">
                    {t('printerWizard.choose.selectedCount', { count: selectedDrafts.length })}
                  </span>
                </div>
              )}

              {/* Discovery Cards Grid */}
              {visibleStep1Drafts.length > 0 ? (
                <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                  {visibleStep1Drafts.map((card) => {
                    const connLabel = connectionMetaFor(card.connection).label;
                    const needsClarify = !card.modelRecognized;

                    return (
                      <article
                        key={card.id}
                        className={`relative flex min-w-0 flex-col gap-3 rounded-2xl border p-4 transition ${
                          card.selected
                            ? 'border-purple-400/75 bg-purple-500/[0.13] shadow-lg shadow-purple-500/10'
                            : 'border-white/15 bg-white/[0.045] hover:border-white/25 hover:bg-white/[0.07]'
                        }`}
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-white/15 bg-white/[0.07] text-purple-200">
                            <LayeredPrinterIcon className="h-5 w-5" />
                          </div>
                          {card.alreadyAdded ? (
                            <span className="rounded-full border border-emerald-400/35 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-semibold text-emerald-200">
                              {t('printerWizard.choose.alreadyAdded')}
                            </span>
                          ) : (
                            <input
                              type="checkbox"
                              checked={card.selected}
                              onChange={() =>
                                updateDraft(card.id, (d) => ({
                                  ...d,
                                  selected: !d.selected,
                                }))
                              }
                              aria-label={t('printerWizard.choose.selectPrinter', { name: card.name })}
                              className="h-4 w-4 shrink-0 cursor-pointer rounded border-white/30 bg-white/10 accent-purple-500"
                            />
                          )}
                        </div>

                        <div className="min-w-0">
                          <h4
                            className="truncate text-sm font-bold text-white"
                            title={card.name}
                          >
                            {card.name}
                          </h4>
                          <p className="mt-0.5 truncate text-xs text-purple-200/75">
                            {card.modelRecognized
                              ? card.modelName
                              : t('printerSetup.pageFlow.modelUnknown')}
                          </p>
                        </div>

                        {/* Status Badge */}
                        {card.sharedOwner != null ? (
                          <span className="inline-flex w-fit items-center gap-1 rounded-full border border-purple-300/35 bg-purple-500/15 px-2.5 py-0.5 text-[11px] font-medium text-purple-100">
                            <Users className="h-3 w-3" /> {t('printerWizard.choose.sharedBy', { owner: card.sharedOwner })}
                          </span>
                        ) : card.existingPrinterId && !card.alreadyAdded ? (
                          <span className="inline-flex w-fit items-center gap-1 rounded-full border border-purple-400/40 bg-purple-500/20 px-2.5 py-0.5 text-[11px] font-medium text-purple-100">
                            <Check className="h-3 w-3" /> {t('printerWizard.choose.toExisting')}
                          </span>
                        ) : card.modelRecognized ? (
                          <span className="inline-flex w-fit items-center gap-1 rounded-full border border-emerald-400/35 bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-medium text-emerald-200">
                            <Check className="h-3 w-3" /> {t('printerSetup.pageFlow.modelDetected')}
                          </span>
                        ) : (
                          <span className="inline-flex w-fit items-center gap-1 rounded-full border border-amber-400/35 bg-amber-500/15 px-2.5 py-0.5 text-[11px] font-medium text-amber-200">
                            <HelpCircle className="h-3 w-3" /> {t('printerSetup.pageFlow.specifyModel')}
                          </span>
                        )}

                        {/* Adapter + Endpoint */}
                        <div className="space-y-1.5 border-t border-white/10 pt-2.5 text-xs">
                          <div className="flex items-center gap-1.5 min-w-0">
                            <Cpu className="h-3.5 w-3.5 shrink-0 text-purple-300/70" />
                            <span className="truncate font-medium text-white/90">
                              {connLabel}
                            </span>
                          </div>
                          <div className="flex items-center gap-1.5 min-w-0">
                            <Globe className="h-3.5 w-3.5 shrink-0 text-purple-300/70" />
                            <span className="truncate text-purple-200/75">
                              {card.route === 'manual'
                                ? t('printerWizard.common.noAddress')
                                : card.endpoint || t(card.addressKnown
                                  ? 'printerWizard.common.addressKnown'
                                  : 'printerWizard.choose.connectNext')}
                            </span>
                          </div>
                        </div>

                        {/* Profiles & Nozzles */}
                        <div className="flex items-start gap-1.5 text-xs">
                          <FileText className="mt-0.5 h-3.5 w-3.5 shrink-0 text-purple-300/70" />
                          <div className="min-w-0">
                            <p className="truncate font-medium text-white/90">
                              {card.profiles.length > 1
                                ? t('printerSetup.pageFlow.profilesMerged', { count: card.profiles.length })
                                : card.profiles.length === 1
                                  ? t('printerSetup.pageFlow.profileSingle')
                                  : t('printerWizard.choose.manualCard')}
                            </p>
                            {card.nozzles.length > 0 && (
                              <p className="truncate text-[11px] text-purple-200/70">
                                {card.nozzles.length > 1
                                  ? t('printerSetup.pageFlow.nozzlesList', {
                                      list: card.nozzles.join(t('printerWizard.choose.nozzleJoin')),
                                    })
                                  : t('printerSetup.pageFlow.nozzleSingle', { value: card.nozzles[0] })}
                              </p>
                            )}
                          </div>
                        </div>

                        {/* Card Footer Actions + "..." Overflow Menu */}
                        <div className="mt-auto flex items-center justify-between gap-2 pt-1">
                          {card.alreadyAdded && card.existingPrinterId ? (
                            <button
                              type="button"
                              onClick={() => {
                                if (onOpenPrinterSettings) {
                                  onOpenPrinterSettings(card.existingPrinterId!);
                                } else {
                                  onClose();
                                }
                              }}
                              className="inline-flex items-center gap-1 rounded-xl border border-white/15 bg-white/[0.07] px-3 py-1.5 text-xs font-medium text-white transition hover:border-purple-400/60 hover:bg-purple-600/30"
                            >
                              {t('printerWizard.choose.openPrinter')}{' '}
                              <ChevronRight className="h-3.5 w-3.5" />
                            </button>
                          ) : (
                            <button
                              type="button"
                              onClick={() => setClarifyDraftId(card.id)}
                              className={`inline-flex items-center gap-1 rounded-xl px-3.5 py-1.5 text-xs font-semibold transition ${
                                needsClarify && !card.selected
                                  ? 'bg-purple-600 text-white hover:bg-purple-500'
                                  : 'border border-white/15 bg-white/[0.07] text-white hover:border-purple-400/60 hover:bg-purple-600/30'
                              }`}
                            >
                              {needsClarify ? t('printerSetup.pageFlow.clarify') : t('printerSetup.pageFlow.editBinding')}
                              <ChevronRight className="h-3.5 w-3.5" />
                            </button>
                          )}

                          <div
                            className="relative"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <button
                              type="button"
                              aria-label={t('printerWizard.choose.actionsFor', { name: card.name })}
                              onClick={() =>
                                setOpenMenuId((prev) =>
                                  prev === card.id ? null : card.id,
                                )
                              }
                              className="rounded-lg p-1.5 text-purple-200/75 transition hover:bg-white/10 hover:text-white"
                            >
                              <Ellipsis className="h-4 w-4" />
                            </button>
                            {openMenuId === card.id && (
                              <div className="absolute bottom-9 right-0 z-30 w-48 overflow-hidden rounded-xl border border-white/15 bg-[#1b1f2a] py-1 shadow-2xl">
                                {card.profiles.length > 0 && (
                                  <button
                                    type="button"
                                    onClick={() => {
                                      setOpenMenuId(null);
                                      setProfilesDraftId(card.id);
                                    }}
                                    className="flex w-full items-center gap-2 px-3.5 py-2 text-left text-xs text-slate-200 hover:bg-white/10 hover:text-white"
                                  >
                                    <FileText className="h-3.5 w-3.5 text-purple-300" />
                                    {t('printerWizard.choose.viewProfiles')}
                                  </button>
                                )}
                                <button
                                  type="button"
                                  onClick={() => {
                                    setOpenMenuId(null);
                                    updateDraft(card.id, (d) => ({
                                      ...d,
                                      hidden: true,
                                      selected: false,
                                    }));
                                    toast.info(
                                      t('printerWizard.choose.hiddenToast'),
                                    );
                                  }}
                                  className="flex w-full items-center gap-2 px-3.5 py-2 text-left text-xs text-slate-200 hover:bg-white/10 hover:text-white"
                                >
                                  {t('printerWizard.choose.hide')}
                                </button>
                              </div>
                            )}
                          </div>
                        </div>
                      </article>
                    );
                  })}
                </div>
              ) : (
                <div className="rounded-2xl border border-dashed border-white/15 bg-white/[0.02] p-8 text-center">
                  <LayeredPrinterIcon className="mx-auto mb-2.5 h-8 w-8 text-purple-300/75" />
                  <p className="text-sm font-semibold text-white">
                    {t('printerWizard.choose.emptyTitle')}
                  </p>
                  <p className="mx-auto mt-1 max-w-md text-xs text-purple-100/75">
                    {t('printerWizard.choose.emptyHint')}
                  </p>
                </div>
              )}

              {hiddenCount > 0 && (
                <div>
                  <button
                    type="button"
                    onClick={() =>
                      setDrafts((prev) =>
                        prev.map((d) => ({ ...d, hidden: false })),
                      )
                    }
                    className="text-xs font-medium text-purple-300 underline underline-offset-2 hover:text-white"
                  >
                    {t('printerWizard.choose.showHidden', { count: hiddenCount })}
                  </button>
                </div>
              )}

              <div className="flex items-center gap-2 rounded-xl border border-white/10 bg-white/[0.03] px-4 py-2.5 text-xs text-purple-100/80">
                <Info className="h-4 w-4 shrink-0 text-purple-300/80" />
                <span>
                  {t('printerSetup.pageFlow.modelHint')}
                </span>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-white/10 pt-4">
                <span className="text-xs text-purple-100/85">
                  {selectedDrafts.length > 0
                    ? t('printerWizard.choose.toSave', { count: selectedDrafts.length })
                    : t('printerWizard.choose.selectAtLeastOne')}
                </span>
                <button
                  type="button"
                  disabled={selectedDrafts.length === 0}
                  onClick={advanceToStep2}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-purple-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg shadow-purple-600/25 transition hover:bg-purple-500 disabled:opacity-40"
                >
                  {t('printerSetup.pageFlow.addSelected', { count: selectedDrafts.length })}
                  <ArrowRight className="h-4 w-4" />
                </button>
              </div>
            </div>
          )}

          {/* ================= STEP 2: ПОДКЛЮЧЕНИЕ ================= */}
          {step === 'connection' && (
            <ConnectionStep
              drafts={selectedDrafts}
              printerOf={savedPrinterOf}
              initialId={connectingId}
              inOrca={inOrca}
              pluginReady={pluginReady}
              typedAddressReady={typedAddressReady}
              waitForOthers={checkingList}
              recognizing={recognizing && pluginReady !== false}
              leaving={preparingFeed}
              onBack={physicalPrinter ? undefined : () => setStep('choose')}
              onNext={() => void advanceToStep3()}
              prepareCard={prepareCard}
              onAddress={(draft, endpoint) => {
                updateDraft(draft.id, (d) => ({ ...d, endpoint }));
              }}
              onAddressLinked={(draft, address) => {
                updateDraft(draft.id, (d) => ({ ...d, linkedAddress: address }));
              }}
              onObserved={(draft) => {
                updateDraft(draft.id, (d) => ({
                  ...d, connectionStatus: 'ready', accountingVerified: true,
                }));
                const savedId = savedIdOf(draft);
                if (savedId) void refreshPersistedPrinter(savedId);
              }}
              onProbe={(draft) => void probeDraft(draft)}
              onAllow={(draft) => {
                if (isDevOrcaMockUrl()) {
                  setPermissionQueue({ ids: [draft.id], index: 0 });
                } else {
                  void probeDraft(draft);
                }
              }}
              onRefreshList={() => {
                if (physicalPrinter) {
                  recognizePrinter();
                } else {
                  setStep('choose');
                  void loadCandidates(true);
                }
              }}
              onOtherWay={(draft) => {
                makeAsked.current = true;
                setManualModalState({ open: true, draftId: draft.id, initialStep: 2 });
              }}
            />
          )}

          {/* ================= STEP 3: ПОДАЧА И КАТУШКИ ================= */}
          {step === 'feed' && activeFeedDraft && (
            <div className="space-y-5">
              <div>
                <p className="text-[11px] font-bold uppercase tracking-wider text-purple-300">
                  {t('printerWizard.equipment.eyebrow')}
                </p>
                <h3 className="mt-1 text-xl font-bold text-white sm:text-2xl">
                  {t('printerWizard.equipment.title')}
                </h3>
                <p className="mt-1 text-sm text-purple-100/80">
                  {t('printerWizard.equipment.subtitle')}
                </p>
              </div>

              {/* Printer Switcher Tabs */}
              {selectedDrafts.length > 1 && (
                <div
                  role="tablist"
                  className="flex flex-wrap items-center gap-2"
                >
                  {selectedDrafts.map((item) => {
                    const isActive = item.id === activeFeedDraft.id;
                    return (
                      <button
                        key={item.id}
                        type="button"
                        role="tab"
                        aria-selected={isActive}
                        onClick={() => setActiveDraftId(item.id)}
                        className={`inline-flex items-center gap-2 rounded-xl border px-3.5 py-2 text-xs font-semibold transition ${
                          isActive
                            ? 'border-purple-400 bg-purple-500/20 text-white'
                            : 'border-white/15 bg-white/[0.04] text-purple-100/80 hover:border-white/25 hover:text-white'
                        }`}
                      >
                        <LayeredPrinterIcon className="h-4 w-4 text-purple-300" />
                        <span>{item.name}</span>
                        {feedIsKnown(item) ? (
                          <Check className="h-3.5 w-3.5 text-emerald-300" />
                        ) : (
                          <span className="h-2 w-2 rounded-full bg-amber-300" />
                        )}
                      </button>
                    );
                  })}
                </div>
              )}

              {/* Equipment Panel */}
              <div className="flex flex-col gap-4 rounded-2xl border border-white/15 bg-white/[0.035] p-5">
                <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 pb-4">
                  <div className="flex items-center gap-3">
                    <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-white/15 bg-white/[0.07] text-purple-200">
                      <LayeredPrinterIcon className="h-5 w-5" />
                    </div>
                    <div>
                      <h4 className="text-base font-bold text-white">
                        {activeFeedDraft.name}
                      </h4>
                      <p className="text-xs text-purple-200/75">
                        {formatFeedSummary(t, activeFeedDraft)}
                      </p>
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <span
                      className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] font-medium ${
                        feedIsKnown(activeFeedDraft)
                          ? 'border-emerald-400/35 bg-emerald-500/15 text-emerald-200'
                          : 'border-amber-400/35 bg-amber-500/15 text-amber-200'
                      }`}
                    >
                      {feedIsKnown(activeFeedDraft) ? (
                        <>
                          <Check className="h-3 w-3" />
                          {activeFeedDraft.feedSource === 'auto'
                            ? t('printerWizard.equipment.detected')
                            : activeFeedDraft.feedSource === 'manual'
                              ? t('printerWizard.equipment.confirmedManually')
                              : t('printerWizard.connect.status.ready')}
                        </>
                      ) : activeFeedDraft.feedConfigured ? (
                        t('printerWizard.equipment.afterConnection')
                      ) : (
                        t('printerWizard.equipment.needsClarify')
                      )}
                    </span>
                    <button
                      type="button"
                      onClick={() => setTopologyDraftId(activeFeedDraft.id)}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.07] px-3 py-1.5 text-xs font-medium text-white hover:bg-white/10"
                    >
                      <Settings2 className="h-3.5 w-3.5" /> {t('printerSetup.batch.editItem')}
                    </button>
                  </div>
                </div>

                {activeFeedDraft.feedConfigured ? (
                  (() => {
                    const livePrinter = savedPrinterOf(activeFeedDraft);
                    if (!livePrinter) {
                      return (
                        <div className="flex items-center justify-center gap-2 rounded-2xl border border-white/10 bg-black/15 py-6 text-xs text-purple-200/80">
                          <Loader2 className="h-4 w-4 animate-spin text-purple-300" />
                          <span>{t('printerWizard.equipment.loadingSlots')}</span>
                        </div>
                      );
                    }
                    return (
                      <ProductionPrinterSlots
                        printer={livePrinter}
                        spools={spools}
                        presets={presets}
                        onOpenAddSpool={onOpenAddSpool}
                        onUpdated={() => void refreshPersistedPrinter(livePrinter.id)}
                      />
                    );
                  })()
                ) : (
                  <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-dashed border-purple-300/30 bg-purple-500/[0.06] p-4">
                    <div className="flex items-start gap-3">
                      <Layers className="mt-0.5 h-5 w-5 shrink-0 text-purple-300" />
                      <div>
                        <p className="text-sm font-bold text-white">
                          {t('printerWizard.equipment.clarifyFeed')}
                        </p>
                        <p className="text-xs text-purple-100/80">
                          {t('printerWizard.equipment.clarifyFeedHint')}
                        </p>
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => setTopologyDraftId(activeFeedDraft.id)}
                      className="rounded-xl bg-purple-600 px-4 py-2 text-xs font-semibold text-white hover:bg-purple-500"
                    >
                      {t('printerWizard.equipment.setFeed')}
                    </button>
                  </div>
                )}

                {awaitsConnection(activeFeedDraft) && (
                  <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-amber-400/35 bg-amber-500/10 px-4 py-3">
                    <p className="min-w-0 flex-[1_1_260px] text-xs text-amber-100/90">
                      {t('printerWizard.equipment.notConnected')}
                    </p>
                    <button
                      type="button"
                      onClick={() => goToConnection(activeFeedDraft.id)}
                      className={SECONDARY_BUTTON}
                    >
                      {t('printerWizard.connect.connect')}
                    </button>
                  </div>
                )}

                {/* Connecting is done on the step before; here is what belongs to the
                    slots. Happy Hare is also linked from the printer's own side. */}
                {(() => {
                  const livePrinter = savedPrinterOf(activeFeedDraft);
                  if (!livePrinter) return null;
                  const ownSide = activeFeedDraft.connection === 'moonraker'
                    && activeFeedDraft.route !== 'edge';
                  return (
                    <PrinterLiveConnectionPanel
                      printer={livePrinter}
                      route={activeFeedDraft.route}
                      parts={ownSide ? 'all' : 'extras'}
                      spools={spools}
                      onConnectionObserved={ownSide ? () => {
                        updateDraft(activeFeedDraft.id, (d) => ({
                          ...d,
                          connectionStatus: 'ready',
                          accountingVerified: true,
                        }));
                        void refreshPersistedPrinter(livePrinter.id);
                      } : undefined}
                      onKeyIssued={(apiKey) => {
                        updateDraft(activeFeedDraft.id, (d) => ({
                          ...d,
                          issuedApiKey: apiKey,
                        }));
                      }}
                    />
                  );
                })()}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-purple-100/80">
                <span className="inline-flex items-center gap-1.5">
                  <Box className="h-4 w-4 text-purple-300" />
                  {t('printerWizard.equipment.noSpoolHint')}
                </span>
                {onOpenAddSpool && (
                  <button
                    type="button"
                    onClick={() => onOpenAddSpool()}
                    className="inline-flex items-center gap-1 font-semibold text-purple-200 transition hover:text-white"
                  >
                    <Plus className="h-3.5 w-3.5" /> {t('printerWizard.equipment.addSpool')}
                  </button>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-white/10 pt-4">
                <button
                  type="button"
                  onClick={() => goToConnection()}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.06] px-4 py-2.5 text-sm font-medium text-white hover:bg-white/10"
                >
                  <ArrowLeft className="h-4 w-4" /> {t('printerSetup.back')}
                </button>
                <div className="flex items-center gap-2.5">
                  {selectedDrafts.length > 1 &&
                    selectedDrafts.findIndex(
                      (d) => d.id === activeFeedDraft.id,
                    ) <
                      selectedDrafts.length - 1 && (
                      <button
                        type="button"
                        onClick={() => {
                          const idx = selectedDrafts.findIndex(
                            (d) => d.id === activeFeedDraft.id,
                          );
                          const next = selectedDrafts[idx + 1];
                          if (next) setActiveDraftId(next.id);
                        }}
                        className="inline-flex items-center gap-1 rounded-xl border border-white/15 bg-white/[0.06] px-4 py-2.5 text-sm font-medium text-white hover:bg-white/10"
                      >
                        {t('printerWizard.equipment.nextPrinter')} <ChevronRight className="h-4 w-4" />
                      </button>
                    )}
                  <button
                    type="button"
                    onClick={() => setStep('review')}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-purple-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg shadow-purple-600/25 transition hover:bg-purple-500"
                  >
                    {t('printerWizard.equipment.next')} <ArrowRight className="h-4 w-4" />
                  </button>
                </div>
              </div>
            </div>
          )}

          {/* ================= STEP 4: ПРОВЕРКА ================= */}
          {step === 'review' && (
            <div className="space-y-5">
              <div>
                <p className="text-[11px] font-bold uppercase tracking-wider text-purple-300">
                  {t(`${reviewText}.eyebrow`)}
                </p>
                <h3 className="mt-1 text-xl font-bold text-white sm:text-2xl">
                  {t(`${reviewText}.title`)}
                </h3>
                <p className="mt-1 text-sm text-purple-100/80">
                  {t(`${reviewText}.subtitle`)}
                </p>
              </div>

              {unconnected.map((card) => (
                <UnconnectedPrinterCard
                  key={card.id}
                  draft={card}
                  inOrca={inOrca}
                  onConnect={() => goToConnection(card.id)}
                />
              ))}

              <div className="grid grid-cols-1 gap-4 empty:hidden md:grid-cols-2 lg:grid-cols-3">
                {connectedOnReview.map((card) => {
                  const connOk = card.connectionStatus === 'ready';
                  const savedPrinter = savedPrinterOf(card);
                  const shownSlots = (savedPrinter?.material_systems[0]?.slots ?? [])
                    .filter((slot) => slot.active && slot.displayed !== false);
                  const assignedCount = shownSlots.filter((slot) => slotSpoolId(slot) != null).length;
                  const usageNotCounted = savedPrinter != null && usageIsNotCounted(savedPrinter);

                  return (
                    <article
                      key={card.id}
                      className="flex flex-col gap-3.5 rounded-2xl border border-white/15 bg-white/[0.045] p-4"
                    >
                      <div className="flex items-center gap-3">
                        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-white/15 bg-white/[0.07] text-purple-200">
                          <LayeredPrinterIcon className="h-5 w-5" />
                        </div>
                        <div className="min-w-0">
                          <h4 className="truncate text-sm font-bold text-white">
                            {card.name}
                          </h4>
                          <p className="text-xs text-purple-200/75">
                            {t('printerWizard.counts.profiles', { count: Math.max(1, card.profiles.length) })}
                          </p>
                        </div>
                      </div>

                      <ul className="space-y-2 text-xs">
                        <li className="flex items-start gap-2">
                          {connOk ? (
                            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-300" />
                          ) : (
                            <Clock className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" />
                          )}
                          <span className="text-purple-100/90">
                            {connOk
                              ? t('printerSetup.batch.connectionVerified')
                              : t('printerWizard.review.manualNoNetwork')}
                          </span>
                        </li>
                        <li className="flex items-start gap-2">
                          {feedIsKnown(card) ? (
                            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-300" />
                          ) : (
                            <Clock className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" />
                          )}
                          <span className="text-purple-100/90">
                            {feedIsKnown(card)
                              ? formatFeedSummary(t, card)
                              : card.feedConfigured
                                ? t('printerWizard.review.feedAfterConnection')
                                : t('printerWizard.review.feedLater')}
                          </span>
                        </li>
                        <li className="flex items-start gap-2">
                          <Box className="mt-0.5 h-4 w-4 shrink-0 text-purple-300" />
                          <span className="text-purple-100/90">
                            {assignedCount > 0
                              ? t('printerWizard.review.spoolsAssigned', { assigned: assignedCount, total: shownSlots.length })
                              : t('printerWizard.review.spoolsLater')}
                          </span>
                        </li>
                        <li className="flex items-start gap-2">
                          {usageNotCounted ? (
                            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" />
                          ) : card.accountingVerified ? (
                            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-300" />
                          ) : (
                            <Clock className="mt-0.5 h-4 w-4 shrink-0 text-purple-200/80" />
                          )}
                          <span className="text-purple-100/90">
                            {card.route === 'manual'
                              ? t('printerSetup.manualTracking')
                              : usageNotCounted
                                ? t('printerSetup.usageNotCounted')
                                : card.accountingVerified
                                  ? t('printerWizard.review.accountingVerified')
                                  : t('printerWizard.review.accountingLater')}
                          </span>
                        </li>
                      </ul>

                      {card.sharedOwner != null ? (
                        <p className="border-t border-white/10 pt-3 text-[11px] text-purple-200/75">
                          {t('printerWizard.review.sharedOwner', { owner: card.sharedOwner })}
                        </p>
                      ) : null}

                      <button
                        type="button"
                        onClick={() => goToConnection(card.id)}
                        className="mt-auto inline-flex w-fit items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.07] px-3 py-1.5 text-xs font-medium text-white hover:bg-white/10"
                      >
                        <Settings2 className="h-3.5 w-3.5" /> {t('printerSetup.batch.editItem')}
                      </button>
                    </article>
                  );
                })}
              </div>


              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-white/10 pt-4">
                <button
                  type="button"
                  disabled={savingAll}
                  onClick={() => setStep('feed')}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.06] px-4 py-2.5 text-sm font-medium text-white hover:bg-white/10 disabled:opacity-40"
                >
                  <ArrowLeft className="h-4 w-4" /> {t('printerSetup.back')}
                </button>
                <button
                  type="button"
                  disabled={savingAll || selectedDrafts.length === 0}
                  onClick={() => void persistSelectedPrinters(false)}
                  className={unconnected.length > 0 ? SECONDARY_BUTTON : PRIMARY_BUTTON}
                >
                  {savingAll ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <Check className="h-4 w-4" />
                  )}
                  {t(unconnected.length === 0 ? 'printerWizard.review.finish'
                    : connectedOnReview.length === 0 ? 'printerWizard.review.finishUnconnected'
                      : 'printerWizard.review.finishRestLater')}
                </button>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Support Footer Bar — opens ConnectionHelpModal (NEVER /wiki!) */}
      <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-xs text-purple-200/75">
        <span className="inline-flex items-center gap-1.5">
          <ShieldCheck className="h-3.5 w-3.5 text-purple-300/80" />
          {t('printerSetup.pageFlow.autoSaveNote')}
        </span>
        <button
          type="button"
          onClick={() => setShowHelp(true)}
          className="inline-flex items-center gap-1.5 font-medium text-purple-100/85 transition hover:text-white"
        >
          <span>{t('printerSetup.pageFlow.howConnectionWorks')}</span>
          <HelpCircle className="h-3.5 w-3.5" />
        </button>
      </div>

      {/* ================= MODALS ================= */}
      {showHelp && <ConnectionHelpModal onClose={() => setShowHelp(false)} />}

      {clarifyTarget && (
        <ClarifyCandidateModal
          draft={clarifyTarget}
          existingPrinters={existingPrinters}
          onClose={() => setClarifyDraftId(null)}
          onSave={(updated) => updateDraft(clarifyTarget.id, () => updated)}
        />
      )}

      {profilesTarget && (
        <CandidateProfilesModal
          printerName={profilesTarget.name}
          profiles={profilesTarget.profiles}
          nozzles={profilesTarget.nozzles}
          onClose={() => setProfilesDraftId(null)}
        />
      )}

      {manualModalState.open && (
        <ManualPrinterModal
          initialDraft={manualTarget}
          initialStep={manualModalState.initialStep}
          askAddress={false}
          makeSettled={manualPrinter != null && makeIsSettled(manualPrinter)}
          onClose={() =>
            setManualModalState({ open: false, draftId: null, initialStep: 1 })
          }
          onSubmit={(submitted) => {
            if (manualTarget) {
              // OrcaSlicer may list several printers under one name; the make tells them apart.
              const chosen = submitted.route === 'manual'
                ? submitted : withKnownConnection(submitted, orcaPrinters.current);
              updateDraft(manualTarget.id, () => chosen);
              if (awaitsConnection(chosen)) void probeDraft(chosen);
            } else {
              setDrafts((prev) => [...prev, submitted]);
              goToConnection(submitted.id);
              void checkWaiting(selectedDrafts);
            }
          }}
        />
      )}

      {topologyTarget && (
        <FeedTopologyModal
          draft={topologyTarget}
          onClose={() => setTopologyDraftId(null)}
          onApply={async ({ feedKind, slotCount, hasExternalSlot }) => {
            const nextSlots = buildSlotsForFeed(
              feedKind,
              slotCount,
              hasExternalSlot,
              topologyTarget.slots,
            );
            const nextDraft: WizardPrinterDraft = {
              ...topologyTarget,
              feedConfigured: true,
              feedSource: 'manual',
              feedKind,
              slotCount,
              hasExternalSlot,
              slots: nextSlots,
            };

            if (topologyTarget.existingPrinterId) {
              const live = savedPrinterOf(topologyTarget);
              const payload = buildCreatePayloadFromDraft(t, nextDraft);
              try {
                const sys = live?.material_systems[0];
                rememberPrinter(await physicalPrintersAPI.setupConnection(
                  topologyTarget.existingPrinterId,
                  sys ? materialSystemUpdate(sys, payload.material_system)
                    : { material_system: payload.material_system },
                ));
                await queryClient.invalidateQueries({
                  queryKey: ['physical-printers'],
                });
              } catch (err) {
                toast.error(
                  translateApiError(t, apiErrorDetail(err), t('printerWizard.toast.feedUpdateFailed')),
                );
                // The printer listed its slots meanwhile: the next try starts from them.
                void refreshPersistedPrinter(topologyTarget.existingPrinterId);
                return;
              }
            }
            updateDraft(topologyTarget.id, () => nextDraft);
          }}
        />
      )}

      {currentPermissionDraft && permissionQueue && (
        <OrcaPermissionSimulationModal
          printerName={currentPermissionDraft.name}
          endpoint={currentPermissionDraft.endpoint}
          index={permissionQueue.index}
          total={permissionQueue.ids.length}
          onDecision={(outcome) => {
            if (outcome === 'granted') {
              void probeDraft(currentPermissionDraft);
            } else if (outcome === 'denied') {
              updateDraft(currentPermissionDraft.id, (d) => ({
                ...d,
                connectionStatus: 'permission_denied',
              }));
            } else if (outcome === 'timeout') {
              updateDraft(currentPermissionDraft.id, (d) => ({
                ...d,
                connectionStatus: 'permission_timeout',
              }));
            } else {
              updateDraft(currentPermissionDraft.id, (d) => ({
                ...d,
                connectionStatus: 'permission_cancelled',
              }));
            }

            if (permissionQueue.index + 1 < permissionQueue.ids.length) {
              setPermissionQueue({
                ids: permissionQueue.ids,
                index: permissionQueue.index + 1,
              });
            } else {
              setPermissionQueue(null);
            }
          }}
        />
      )}
    </div>
  );
}
