import { useEffect, useMemo, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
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
  ShieldAlert,
  ShieldCheck,
  Wifi,
} from 'lucide-react';
import {
  devicesAPI,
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
} from '../../utils/pluginBridge';
import { LayeredPrinterIcon } from '../icons/LayeredPrinterIcon';
import { toast } from '../Toast';
import { WizardStepper } from './WizardStepper';
import {
  buildCreatePayloadFromDraft,
  buildSlotsForFeed,
  candidateToDraft,
  connectionCheckPlan,
  connectionMetaFor,
  formatFeedSummary,
  pluralizeRu,
  routeTitle,
  type WizardPrinterDraft,
} from './onboardingTypes';
import {
  CandidateProfilesModal,
  ClarifyCandidateModal,
  ConnectionHelpModal,
  ConsumptionSetupModal,
  FeedTopologyModal,
  ManualPrinterModal,
  OrcaPermissionSimulationModal,
} from './PrinterOnboardingModals';
import { ProductionPrinterSlots } from './OnboardingSlotSystem';
import { PrinterLiveConnectionPanel } from './PrinterLiveConnectionPanel';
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
  const queryClient = useQueryClient();
  const [step, setStep] = useState<'choose' | 'connection' | 'feed' | 'review'>(
    physicalPrinter ? 'connection' : 'choose',
  );
  const [pluginReady, setPluginReady] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [savingAll, setSavingAll] = useState(false);
  const [preparingFeed, setPreparingFeed] = useState(false);
  const [persistedPrinters, setPersistedPrinters] = useState<Record<number, PhysicalPrinter>>(
    () => (physicalPrinter ? { [physicalPrinter.id]: physicalPrinter } : {}),
  );
  const [drafts, setDrafts] = useState<WizardPrinterDraft[]>([]);
  const [activeDraftId, setActiveDraftId] = useState<string | null>(null);
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);

  // Modals
  const [showHelp, setShowHelp] = useState(false);
  const [clarifyDraftId, setClarifyDraftId] = useState<string | null>(null);
  const [profilesDraftId, setProfilesDraftId] = useState<string | null>(null);
  const [manualModalState, setManualModalState] = useState<{
    open: boolean;
    draftId: string | null;
    initialStep: 1 | 2;
  }>({ open: false, draftId: null, initialStep: 1 });
  const [topologyDraftId, setTopologyDraftId] = useState<string | null>(null);
  const [accountingDraftId, setAccountingDraftId] = useState<string | null>(null);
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

  // Initialize from single physicalPrinter if editing connection
  useEffect(() => {
    if (!physicalPrinter) return;
    const sys = physicalPrinter.material_systems[0];
    const provider = sys?.provider ?? 'manual';
    const conn =
      provider === 'bambu'
        ? 'bambu'
        : provider === 'octoprint'
          ? 'octoprint'
          : provider === 'creality'
            ? 'creality'
            : provider === 'anycubic'
              ? 'anycubic'
              : provider === 'flashforge'
                ? 'flashforge'
                : provider === 'prusalink'
                  ? 'prusalink'
                  : 'moonraker';
    const feedKind =
      provider === 'bambu'
        ? 'ams'
        : provider === 'happy_hare'
          ? 'happy_hare'
          : sys && sys.slots.length > 1
            ? 'other_mmu'
            : 'single';
    const normalSlots = (sys?.slots ?? []).filter(
      (s) => s.active && s.displayed !== false,
    );
    const hasExt = normalSlots.some(
      (s) => s.kind === 'external' || s.kind === 'bypass',
    );
    const mainCount = normalSlots.filter((s) => s.kind === 'slot').length || 1;
    const singleDraft: WizardPrinterDraft = {
      id: `existing:${physicalPrinter.id}`,
      existingPrinterId: physicalPrinter.id,
      alreadyAdded: true,
      selected: true,
      hidden: false,
      name: physicalPrinter.name,
      modelName: physicalPrinter.name,
      modelRecognized: true,
      connection: conn,
      route: provider === 'manual' ? 'manual' : conn === 'octoprint' ? 'native' : 'orca',
      endpoint: '',
      profiles: [],
      nozzles: ['0.4'],
      printerProfileIds: physicalPrinter.printer_profile_ids,
      connectionStatus: physicalPrinter.reports_feed
        ? 'ready'
        : provider === 'manual'
          ? 'manual'
          : 'idle',
      feedConfigured: Boolean(sys),
      feedSource: 'manual',
      feedKind,
      slotCount: mainCount,
      hasExternalSlot: hasExt,
      activeFeedPath: 'system',
      slots: normalSlots.map((s) => ({
        slotKey: `slot-${s.id}`,
        providerIndex: s.provider_index,
        kind: s.kind === 'bypass' ? 'bypass' : s.kind === 'external' ? 'external' : 'slot',
        label: s.label || String(s.provider_index + 1),
        spoolId: s.assignment?.spool_id ?? null,
        presetId: s.assignment?.preset_id ?? null,
        materialSlotId: s.id,
        expectedRevision: s.assignment_revision,
      })),
      accountingMode:
        provider === 'manual'
          ? 'manual'
          : provider === 'happy_hare'
            ? 'moonraker'
            : provider === 'octoprint'
              ? 'octoprint'
              : 'plugin',
      accountingVerified: Boolean(physicalPrinter.reports_feed),
      scope: 'personal',
    };
    setDrafts([singleDraft]);
    setActiveDraftId(singleDraft.id);
  }, [physicalPrinter]);

  // Plugin capability discovery
  useEffect(() => {
    if (!isPluginEmbed()) return;
    const unsub = subscribeToPluginCapabilities((caps) => {
      setPluginReady(caps.has('printer-setup-v1'));
    });
    requestPluginCapabilities();
    return unsub;
  }, []);

  const loadCandidates = async (showToast = false) => {
    if (!pluginReady) return;
    setScanning(true);
    try {
      const res = await requestPrinterSetup('list');
      if (res.candidates) {
        setDrafts((prev) => {
          const manualOnes = prev.filter((d) => d.id.startsWith('manual:'));
          const prevById = new Map(prev.map((d) => [d.id, d]));
          const mapped = res.candidates!.map((cand) => {
            const fresh = candidateToDraft(cand, existingPrinters);
            const old = prevById.get(fresh.id);
            if (!old) return fresh;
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
          return [...mapped, ...manualOnes];
        });
        if (showToast) {
          toast.info('Список обновлён. Уже добавленные принтеры не дублируются');
        }
      }
    } catch {
      // Keep existing drafts intact
    } finally {
      setScanning(false);
    }
  };

  useEffect(() => {
    if (pluginReady && !physicalPrinter) {
      void loadCandidates(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pluginReady, existingPrinters.length]);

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

  // Probe a single draft via Orca plugin bridge
  const probeDraft = async (draft: WizardPrinterDraft) => {
    const plan = connectionCheckPlan(draft, pluginReady);
    if (plan !== 'probe') {
      updateDraft(draft.id, (d) => ({ ...d, connectionStatus: plan }));
      return;
    }
    updateDraft(draft.id, (d) => ({ ...d, connectionStatus: 'checking' }));
    try {
      const res = await requestPrinterSetup('probe', {
        connectionRef: draft.connectionRef,
      });
      if (res.ok) {
        updateDraft(draft.id, (d) => ({
          ...d,
          connectionStatus: 'ready',
          probeId: res.probeId,
          printerHostname: res.printerHostname ?? d.printerHostname,
          ...(res.provider === 'happy_hare' && res.gateCount
            ? {
                feedKind: 'happy_hare',
                slotCount: res.gateCount,
                feedConfigured: true,
                feedSource: 'auto',
                slots: buildSlotsForFeed(
                  'happy_hare',
                  res.gateCount,
                  d.hasExternalSlot,
                  d.slots,
                ),
              }
            : {}),
        }));
      } else if (res.code === 'host_permission') {
        updateDraft(draft.id, (d) => ({ ...d, connectionStatus: 'permission' }));
      } else if (res.code === 'cancelled') {
        updateDraft(draft.id, (d) => ({
          ...d,
          connectionStatus: 'permission_cancelled',
        }));
      } else if (res.code === 'timeout') {
        updateDraft(draft.id, (d) => ({
          ...d,
          connectionStatus: 'permission_timeout',
        }));
      } else {
        updateDraft(draft.id, (d) => ({ ...d, connectionStatus: 'offline' }));
      }
    } catch {
      updateDraft(draft.id, (d) => ({ ...d, connectionStatus: 'offline' }));
    }
  };

  const advanceToStep2 = async () => {
    if (selectedDrafts.length === 0) return;
    if (!activeDraftId || !selectedDrafts.some((d) => d.id === activeDraftId)) {
      setActiveDraftId(selectedDrafts[0].id);
    }
    setStep('connection');
    for (const d of selectedDrafts) {
      if (d.connectionStatus === 'idle') {
        // Sequential check, never cascading permission dialogs
        await probeDraft(d);
      }
    }
  };

  const refreshPersistedPrinter = async (printerId: number) => {
    try {
      const fresh = await physicalPrintersAPI.get(printerId);
      setPersistedPrinters((prev) => ({ ...prev, [fresh.id]: fresh }));
      await queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
    } catch {
      // Ignore transient fetch errors during refresh
    }
  };

  // A card that was created is tied to its draft at once. If a later printer
  // of the same run fails, the retry then updates this card instead of
  // creating a second one for the same printer.
  const rememberCreatedPrinter = (draftId: string, printer: PhysicalPrinter) => {
    setPersistedPrinters((prev) => ({ ...prev, [printer.id]: printer }));
    setDrafts((prev) =>
      prev.map((d) => (d.id === draftId ? { ...d, existingPrinterId: printer.id } : d)),
    );
  };

  const ensurePersistedForFeed = async () => {
    if (selectedDrafts.length === 0) return;
    setPreparingFeed(true);
    let createdAny = false;
    try {
      for (const draft of selectedDrafts) {
        if (draft.existingPrinterId) {
          if (!persistedPrinters[draft.existingPrinterId]) {
            const found =
              existingPrinters.find((p) => p.id === draft.existingPrinterId) ??
              (await physicalPrintersAPI.get(draft.existingPrinterId));
            setPersistedPrinters((prev) => ({ ...prev, [found.id]: found }));
          }
          continue;
        }
        const payload = buildCreatePayloadFromDraft(draft);
        const created = await physicalPrintersAPI.create(payload);
        createdAny = true;
        rememberCreatedPrinter(draft.id, created);
      }
    } catch {
      toast.error('Не удалось подготовить слоты принтера. Повторите попытку.');
    } finally {
      if (createdAny) {
        await queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
      }
      setPreparingFeed(false);
    }
  };

  const advanceToStep3 = async () => {
    if (!activeDraftId || !selectedDrafts.some((d) => d.id === activeDraftId)) {
      setActiveDraftId(selectedDrafts[0]?.id ?? null);
    }
    await ensurePersistedForFeed();
    setStep('feed');
  };

  const persistSelectedPrinters = async (isLater: boolean) => {
    if (selectedDrafts.length === 0) {
      onClose();
      return;
    }
    setSavingAll(true);
    const savedIds: number[] = [];
    try {
      for (const draft of selectedDrafts) {
        let printer: PhysicalPrinter;
        if (draft.existingPrinterId) {
          printer = await physicalPrintersAPI.update(draft.existingPrinterId, {
            name: draft.name.trim() || draft.name,
          });
        } else {
          const payload = buildCreatePayloadFromDraft(draft);
          printer = await physicalPrintersAPI.create(payload);
          rememberCreatedPrinter(draft.id, printer);
        }
        savedIds.push(printer.id);

        // Apply any slot spool/preset assignments configured in Step 3
        const createdSlots = printer.material_systems[0]?.slots ?? [];
        for (const sDraft of draft.slots) {
          if (sDraft.spoolId == null && sDraft.presetId == null) continue;
          const matchSlot = createdSlots.find(
            (ms) => ms.provider_index === sDraft.providerIndex,
          );
          if (matchSlot) {
            await physicalPrintersAPI.assignSlot(printer.id, matchSlot.id, {
              expected_revision: matchSlot.assignment_revision,
              expected_spool_id: matchSlot.assignment?.spool_id ?? null,
              spool_id: sDraft.spoolId,
              preset_id: sDraft.presetId,
            });
          }
        }
      }
      await queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
      await queryClient.invalidateQueries({
        queryKey: ['physical-printers-onboarding'],
      });
      await queryClient.invalidateQueries({ queryKey: ['spools'] });

      if (isLater) {
        toast.info('Прогресс сохранён. Незавершённые принтеры отмечены в списке');
        onClose();
      } else {
        toast.success('Принтеры сохранены. Повторный импорт обновит их без дублей');
        if (onCompleted) {
          onCompleted(savedIds);
        } else {
          onClose();
        }
      }
    } catch {
      toast.error('Не удалось сохранить один или несколько принтеров. Проверьте данные и повторите.');
    } finally {
      setSavingAll(false);
    }
  };

  const activeFeedDraft =
    selectedDrafts.find((d) => d.id === activeDraftId) ??
    selectedDrafts[0] ??
    null;

  const permissionNeededDrafts = selectedDrafts.filter((d) =>
    ['permission', 'permission_denied', 'permission_timeout', 'permission_cancelled'].includes(
      d.connectionStatus,
    ),
  );
  const readyCount = selectedDrafts.filter(
    (d) => d.connectionStatus === 'ready',
  ).length;
  const anyChecking = selectedDrafts.some(
    (d) => d.connectionStatus === 'checking',
  );

  const clarifyTarget = drafts.find((d) => d.id === clarifyDraftId) ?? null;
  const profilesTarget = drafts.find((d) => d.id === profilesDraftId) ?? null;
  const manualTarget = manualModalState.draftId
    ? drafts.find((d) => d.id === manualModalState.draftId) ?? null
    : null;
  const topologyTarget = drafts.find((d) => d.id === topologyDraftId) ?? null;
  const accountingTarget = drafts.find((d) => d.id === accountingDraftId) ?? null;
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
        <span>Профиль</span>
        <ChevronRight className="h-3 w-3 opacity-60" />
        <button
          type="button"
          disabled={savingAll}
          onClick={onClose}
          className="transition hover:text-white disabled:opacity-40"
        >
          Мои принтеры
        </button>
        <ChevronRight className="h-3 w-3 opacity-60" />
        <span className="text-purple-100">Настройка</span>
      </nav>

      {/* Page Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2
            id="printer-setup-title"
            className="text-2xl font-bold tracking-tight text-white sm:text-[28px]"
          >
            Подключение принтеров
          </h2>
          <p className="mt-1 text-sm text-purple-100/75">
            От профилей в Orca до понятного учёта пластика.
          </p>
        </div>
        <button
          type="button"
          disabled={savingAll}
          onClick={() => void persistSelectedPrinters(true)}
          className="inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-medium text-purple-100/85 transition hover:bg-white/10 hover:text-white disabled:opacity-40"
        >
          <Save className="h-3.5 w-3.5" />
          Продолжить позже
        </button>
      </div>

      {/* Main Wizard Frosted Glass Panel */}
      <div className="flex w-full flex-col overflow-hidden rounded-2xl border border-white/15 bg-white/[0.04] text-white shadow-2xl backdrop-blur-md">
        <WizardStepper
          currentStep={step}
          onSelectStep={(target) => {
            if (savingAll || preparingFeed) return;
            if (physicalPrinter && target === 'choose') return;
            if (target === 'feed') {
              void advanceToStep3();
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
                    ПРОФИЛИ ORCASLICER
                  </p>
                  <h3 className="mt-1 text-xl font-bold text-white sm:text-2xl">
                    {visibleStep1Drafts.length > 0
                      ? 'Нашли ваши принтеры'
                      : 'Добавим первый принтер'}
                  </h3>
                  <p className="mt-1 text-sm text-purple-100/80">
                    Выберите, какие добавить в FilamentHub. Профили сопел останутся у своего принтера.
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
                  Добавить вручную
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
                        OrcaSlicer подключён
                      </span>
                      <span className="text-white/25" aria-hidden="true">
                        |
                      </span>
                      <span className="text-purple-100/80">
                        {pluralizeRu(totalProfilesCount, 'профиль', 'профиля', 'профилей')}{' '}
                        ·{' '}
                        {pluralizeRu(
                          visibleStep1Drafts.length,
                          'подключение',
                          'подключения',
                          'подключений',
                        )}
                      </span>
                    </>
                  ) : (
                    <span>
                      Откройте эту страницу в плагине FilamentHub внутри OrcaSlicer для автопоиска профилей — или нажмите «Добавить вручную».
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
                    {scanning ? 'Проверяем…' : 'Обновить'}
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
                    <span>Выбрать все</span>
                  </label>
                  <span className="text-xs text-purple-200/80">
                    {selectedDrafts.length} выбрано
                  </span>
                </div>
              )}

              {/* Discovery Cards Grid */}
              {visibleStep1Drafts.length > 0 ? (
                <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
                  {visibleStep1Drafts.map((card) => {
                    const connLabel = connectionMetaFor(card.connection).label;
                    const needsClarify =
                      !card.modelRecognized || !card.endpoint.trim();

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
                              Уже добавлен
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
                              aria-label={`Выбрать ${card.name}`}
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
                              : 'Модель не распознана'}
                          </p>
                        </div>

                        {/* Status Badge */}
                        {card.existingPrinterId && !card.alreadyAdded ? (
                          <span className="inline-flex w-fit items-center gap-1 rounded-full border border-purple-400/40 bg-purple-500/20 px-2.5 py-0.5 text-[11px] font-medium text-purple-100">
                            <Check className="h-3 w-3" /> К существующему
                          </span>
                        ) : card.modelRecognized ? (
                          <span className="inline-flex w-fit items-center gap-1 rounded-full border border-emerald-400/35 bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-medium text-emerald-200">
                            <Check className="h-3 w-3" /> Модель определена
                          </span>
                        ) : (
                          <span className="inline-flex w-fit items-center gap-1 rounded-full border border-amber-400/35 bg-amber-500/15 px-2.5 py-0.5 text-[11px] font-medium text-amber-200">
                            <HelpCircle className="h-3 w-3" /> Уточните модель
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
                                ? 'Без сетевого адреса'
                                : card.endpoint || 'Адрес нужно указать'}
                            </span>
                          </div>
                        </div>

                        {/* Profiles & Nozzles */}
                        <div className="flex items-start gap-1.5 text-xs">
                          <FileText className="mt-0.5 h-3.5 w-3.5 shrink-0 text-purple-300/70" />
                          <div className="min-w-0">
                            <p className="truncate font-medium text-white/90">
                              {card.profiles.length > 1
                                ? `${card.profiles.length} профиля → 1 принтер`
                                : card.profiles.length === 1
                                  ? '1 профиль из Orca'
                                  : 'Ручная карточка'}
                            </p>
                            {card.nozzles.length > 0 && (
                              <p className="truncate text-[11px] text-purple-200/70">
                                {card.nozzles.length > 1
                                  ? `Сопла ${card.nozzles.join(' и ')} мм`
                                  : `Сопло ${card.nozzles[0]} мм`}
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
                              Открыть принтер <ChevronRight className="h-3.5 w-3.5" />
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
                              {needsClarify ? 'Уточнить' : 'Изменить привязку'}
                              <ChevronRight className="h-3.5 w-3.5" />
                            </button>
                          )}

                          <div
                            className="relative"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <button
                              type="button"
                              aria-label={`Действия: ${card.name}`}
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
                                    Посмотреть профили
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
                                      'Подключение скрыто. Вернуть его можно кнопкой ниже',
                                    );
                                  }}
                                  className="flex w-full items-center gap-2 px-3.5 py-2 text-left text-xs text-slate-200 hover:bg-white/10 hover:text-white"
                                >
                                  Скрыть подключение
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
                    Пока нет выбранных принтеров для добавления
                  </p>
                  <p className="mx-auto mt-1 max-w-md text-xs text-purple-100/75">
                    Нажмите «Добавить вручную» выше — мы проведём по имени, модели, способу связи и системе подачи.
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
                    Показать скрытые подключения ({hiddenCount})
                  </button>
                </div>
              )}

              <div className="flex items-center gap-2 rounded-xl border border-white/10 bg-white/[0.03] px-4 py-2.5 text-xs text-purple-100/80">
                <Info className="h-4 w-4 shrink-0 text-purple-300/80" />
                <span>
                  Модель помогает подобрать настройки. Систему подачи проверим после подключения.
                </span>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-white/10 pt-4">
                <span className="text-xs text-purple-100/85">
                  {selectedDrafts.length > 0
                    ? `К сохранению: ${pluralizeRu(
                        selectedDrafts.length,
                        'подключение',
                        'подключения',
                        'подключений',
                      )}. Привязки указаны выше.`
                    : 'Выберите хотя бы один принтер или добавьте вручную.'}
                </span>
                <button
                  type="button"
                  disabled={selectedDrafts.length === 0}
                  onClick={() => void advanceToStep2()}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-purple-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg shadow-purple-600/25 transition hover:bg-purple-500 disabled:opacity-40"
                >
                  Добавить выбранные · {selectedDrafts.length}
                  <ArrowRight className="h-4 w-4" />
                </button>
              </div>
            </div>
          )}

          {/* ================= STEP 2: ПОДКЛЮЧЕНИЕ ================= */}
          {step === 'connection' && (
            <div className="space-y-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <p className="text-[11px] font-bold uppercase tracking-wider text-purple-300">
                    СВЯЗЬ С УСТРОЙСТВАМИ
                  </p>
                  <h3 className="mt-1 text-xl font-bold text-white sm:text-2xl">
                    Проверим подключения
                  </h3>
                  <p className="mt-1 text-sm text-purple-100/80">
                    Адреса взяли из настроек. Доступ проверяется отдельно для каждого принтера.
                  </p>
                </div>
                <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-400/30 bg-emerald-500/15 px-3 py-1 text-xs font-semibold text-emerald-200">
                  <Wifi className="h-3.5 w-3.5" />
                  {readyCount} из {selectedDrafts.length} на связи
                </span>
              </div>

              {/* Amber Orca Permission Banner */}
              {permissionNeededDrafts.length > 0 && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-amber-400/35 bg-amber-500/10 px-5 py-4">
                  <div className="flex items-start gap-3">
                    <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-amber-300" />
                    <div className="space-y-0.5">
                      <p className="text-sm font-bold text-white">
                        {permissionNeededDrafts.some(
                          (d) => d.connectionStatus === 'permission_denied',
                        )
                          ? 'Разрешение отклонено в Orca'
                          : 'Orca запрашивает доступ к принтерам'}
                      </p>
                      <p className="text-xs text-amber-100/85">
                        {pluralizeRu(
                          permissionNeededDrafts.length,
                          'подключение ждёт',
                          'подключения ждут',
                          'подключений ждут',
                        )}{' '}
                        разрешения. Подтвердите запросы по очереди; уже введённое сохранится.
                      </p>
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      if (isDevOrcaMockUrl()) {
                        setPermissionQueue({
                          ids: permissionNeededDrafts.map((d) => d.id),
                          index: 0,
                        });
                      } else {
                        void (async () => {
                          for (const d of permissionNeededDrafts) {
                            await probeDraft(d);
                          }
                        })();
                      }
                    }}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-purple-600 px-4 py-2 text-xs font-semibold text-white shadow-md hover:bg-purple-500"
                  >
                    <ShieldCheck className="h-4 w-4" />
                    Разрешить в Orca
                  </button>
                </div>
              )}

              {/* Connection Cards Grid */}
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
                {selectedDrafts.map((card) => {
                  const connLabel = connectionMetaFor(card.connection).label;
                  const st = card.connectionStatus;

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
                          <p className="truncate text-xs text-purple-200/75">
                            {connLabel}
                          </p>
                        </div>
                      </div>

                      {/* Connection Status Row */}
                      <div className="border-t border-white/10 pt-3">
                        {st === 'checking' ? (
                          <div className="flex items-center gap-2.5 text-sm text-purple-100">
                            <Loader2 className="h-4 w-4 animate-spin text-purple-300" />
                            <div>
                              <p className="font-semibold text-white">
                                Проверяем соединение…
                              </p>
                              <p className="text-xs text-purple-200/75">
                                Ожидаем ответ устройства
                              </p>
                            </div>
                          </div>
                        ) : st === 'ready' ? (
                          <div className="flex items-start gap-2.5">
                            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-300" />
                            <div>
                              <p className="text-sm font-bold text-white">
                                Принтер на связи
                              </p>
                              <p className="text-xs text-purple-200/75">
                                Данные устройства получены
                              </p>
                            </div>
                          </div>
                        ) : st === 'unchecked' ? (
                          <div className="flex items-start gap-2.5">
                            <Clock className="mt-0.5 h-4 w-4 shrink-0 text-purple-300" />
                            <div>
                              <p className="text-sm font-bold text-white">
                                Связь не проверялась
                              </p>
                              <p className="text-xs text-purple-200/75">
                                Подключение настраивается на следующем шаге
                              </p>
                            </div>
                          </div>
                        ) : st === 'manual' ? (
                          <div className="flex items-start gap-2.5">
                            <Clock className="mt-0.5 h-4 w-4 shrink-0 text-purple-300" />
                            <div>
                              <p className="text-sm font-bold text-white">
                                Ручной учёт
                              </p>
                              <p className="text-xs text-purple-200/75">
                                Сетевое подключение можно включить позже
                              </p>
                            </div>
                          </div>
                        ) : st === 'address' ? (
                          <div className="flex items-start gap-2.5">
                            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" />
                            <div>
                              <p className="text-sm font-bold text-white">
                                Нужен адрес принтера
                              </p>
                              <p className="text-xs text-purple-200/75">
                                Укажите IP или локальный адрес
                              </p>
                            </div>
                          </div>
                        ) : st === 'offline' ? (
                          <div className="flex items-start gap-2.5">
                            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" />
                            <div>
                              <p className="text-sm font-bold text-white">
                                Принтер не отвечает
                              </p>
                              <p className="text-xs text-purple-200/75">
                                Проверьте питание или адрес в сети
                              </p>
                            </div>
                          </div>
                        ) : (
                          <div className="flex items-start gap-2.5">
                            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" />
                            <div>
                              <p className="text-sm font-bold text-white">
                                {st === 'permission_denied'
                                  ? 'Доступ отклонён'
                                  : st === 'permission_timeout'
                                    ? 'Время ожидания истекло'
                                    : st === 'permission_cancelled'
                                      ? 'Запрос закрыт'
                                      : 'Нужно разрешение Orca'}
                              </p>
                              <p className="text-xs text-purple-200/75">
                                Данные подключения сохранены
                              </p>
                            </div>
                          </div>
                        )}
                      </div>

                      {/* Address Input Box + Inline "Изменить" */}
                      <div className="flex items-center justify-between gap-2 rounded-xl border border-white/10 bg-black/20 px-3 py-2 text-xs">
                        <span className="truncate text-purple-100/85">
                          {card.route === 'manual'
                            ? 'Без сетевого адреса'
                            : card.endpoint || 'Адрес не указан'}
                        </span>
                        <button
                          type="button"
                          onClick={() =>
                            setManualModalState({
                              open: true,
                              draftId: card.id,
                              initialStep: 2,
                            })
                          }
                          className="shrink-0 font-semibold text-purple-200 transition hover:text-white"
                        >
                          Изменить
                        </button>
                      </div>

                      {/* Feed note or retry action */}
                      <div className="mt-auto space-y-2 pt-1 text-xs">
                        {st === 'ready' ? (
                          <>
                            <p className="flex items-center gap-1.5 text-emerald-200">
                              <Check className="h-3.5 w-3.5 shrink-0" />
                              {card.feedConfigured
                                ? formatFeedSummary(card)
                                : 'Систему подачи нужно подтвердить'}
                            </p>
                            <p className="text-purple-200/70">
                              {routeTitle(card.route)}
                            </p>
                          </>
                        ) : st === 'unchecked' ? (
                          <p className="text-purple-200/70">
                            {routeTitle(card.route)}
                          </p>
                        ) : st === 'address' || st === 'manual' ? (
                          <button
                            type="button"
                            onClick={() =>
                              setManualModalState({
                                open: true,
                                draftId: card.id,
                                initialStep: 2,
                              })
                            }
                            className="rounded-xl border border-white/15 bg-white/[0.07] px-3 py-1.5 text-xs font-medium text-white hover:bg-white/10"
                          >
                            {st === 'address' ? 'Указать адрес' : 'Настроить связь'}
                          </button>
                        ) : (
                          <button
                            type="button"
                            disabled={st === 'checking'}
                            onClick={() => {
                              if (
                                isDevOrcaMockUrl() &&
                                st.startsWith('permission')
                              ) {
                                setPermissionQueue({ ids: [card.id], index: 0 });
                              } else {
                                void probeDraft(card);
                              }
                            }}
                            className="rounded-xl border border-white/15 bg-white/[0.07] px-3 py-1.5 text-xs font-medium text-white hover:bg-white/10 disabled:opacity-40"
                          >
                            {st === 'offline' ? 'Повторить' : 'Проверить разрешение'}
                          </button>
                        )}
                      </div>
                    </article>
                  );
                })}
              </div>

              {readyCount < selectedDrafts.length && (
                <div className="flex items-center gap-2 rounded-xl border border-white/10 bg-white/[0.03] px-4 py-2.5 text-xs text-purple-100/80">
                  <Info className="h-4 w-4 shrink-0 text-purple-300/80" />
                  <span>
                    Можно продолжить с доступными принтерами. Остальные сохранятся с отметкой «Подключить позже».
                  </span>
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-white/10 pt-4">
                {!physicalPrinter ? (
                  <button
                    type="button"
                    onClick={() => setStep('choose')}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.06] px-4 py-2.5 text-sm font-medium text-white hover:bg-white/10"
                  >
                    <ArrowLeft className="h-4 w-4" /> Назад
                  </button>
                ) : (
                  <span />
                )}
                <button
                  type="button"
                  disabled={anyChecking || preparingFeed}
                  onClick={() => void advanceToStep3()}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-purple-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg shadow-purple-600/25 transition hover:bg-purple-500 disabled:opacity-40"
                >
                  {preparingFeed ? 'Подготавливаем слоты…' : 'Дальше: подача и катушки'}{' '}
                  <ArrowRight className="h-4 w-4" />
                </button>
              </div>
            </div>
          )}

          {/* ================= STEP 3: ПОДАЧА И КАТУШКИ ================= */}
          {step === 'feed' && activeFeedDraft && (
            <div className="space-y-5">
              <div>
                <p className="text-[11px] font-bold uppercase tracking-wider text-purple-300">
                  КОМПЛЕКТАЦИЯ И ПЛАСТИК
                </p>
                <h3 className="mt-1 text-xl font-bold text-white sm:text-2xl">
                  Что подключено к принтерам
                </h3>
                <p className="mt-1 text-sm text-purple-100/80">
                  Проверьте подачу и, при желании, привяжите свои катушки. Это можно сделать позже.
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
                        {item.feedConfigured ? (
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
              <div className="space-y-4 rounded-2xl border border-white/15 bg-white/[0.035] p-5">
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
                        {formatFeedSummary(activeFeedDraft)}
                      </p>
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <span
                      className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] font-medium ${
                        activeFeedDraft.feedConfigured
                          ? 'border-emerald-400/35 bg-emerald-500/15 text-emerald-200'
                          : 'border-amber-400/35 bg-amber-500/15 text-amber-200'
                      }`}
                    >
                      {activeFeedDraft.feedConfigured ? (
                        <>
                          <Check className="h-3 w-3" />
                          {activeFeedDraft.feedSource === 'auto'
                            ? 'Определено автоматически'
                            : 'Подтверждено вручную'}
                        </>
                      ) : (
                        'Нужно уточнить'
                      )}
                    </span>
                    <button
                      type="button"
                      onClick={() => setTopologyDraftId(activeFeedDraft.id)}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.07] px-3 py-1.5 text-xs font-medium text-white hover:bg-white/10"
                    >
                      <Settings2 className="h-3.5 w-3.5" /> Изменить
                    </button>
                  </div>
                </div>

                {activeFeedDraft.feedConfigured ? (
                  (() => {
                    const livePrinter = activeFeedDraft.existingPrinterId
                      ? persistedPrinters[activeFeedDraft.existingPrinterId] ??
                        existingPrinters.find(
                          (p) => p.id === activeFeedDraft.existingPrinterId,
                        ) ??
                        null
                      : null;
                    if (!livePrinter) {
                      return (
                        <div className="flex items-center justify-center gap-2 rounded-2xl border border-white/10 bg-black/15 py-6 text-xs text-purple-200/80">
                          <Loader2 className="h-4 w-4 animate-spin text-purple-300" />
                          <span>Загружаем слоты принтера…</span>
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
                          Уточните систему подачи
                        </p>
                        <p className="text-xs text-purple-100/80">
                          Принтер передаёт не все сведения о комплектации. Подтвердите количество слотов или выберите одну катушку.
                        </p>
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => setTopologyDraftId(activeFeedDraft.id)}
                      className="rounded-xl bg-purple-600 px-4 py-2 text-xs font-semibold text-white hover:bg-purple-500"
                    >
                      Указать комплектацию
                    </button>
                  </div>
                )}

                {/* Live Connection, Pairing & Consumption Setup (real production adapters) */}
                {(() => {
                  const livePrinter = activeFeedDraft.existingPrinterId
                    ? persistedPrinters[activeFeedDraft.existingPrinterId] ??
                      existingPrinters.find(
                        (p) => p.id === activeFeedDraft.existingPrinterId,
                      ) ??
                      null
                    : null;
                  if (livePrinter) {
                    return (
                      <PrinterLiveConnectionPanel
                        printer={livePrinter}
                        route={activeFeedDraft.route}
                        connectionRef={activeFeedDraft.connectionRef}
                        spools={spools}
                        onConnectionObserved={() => {
                          updateDraft(activeFeedDraft.id, (d) => ({
                            ...d,
                            connectionStatus: 'ready',
                            accountingVerified: true,
                          }));
                          void refreshPersistedPrinter(livePrinter.id);
                        }}
                        onKeyIssued={(apiKey) => {
                          updateDraft(activeFeedDraft.id, (d) => ({
                            ...d,
                            accountingVerified: true,
                            issuedApiKey: apiKey,
                          }));
                        }}
                      />
                    );
                  }
                  return (
                    <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-white/10 bg-white/[0.03] p-4">
                      <div className="flex items-start gap-3">
                        <FileText className="mt-0.5 h-5 w-5 shrink-0 text-purple-300" />
                        <div>
                          <p className="text-sm font-bold text-white">Учёт расхода</p>
                          <p className="text-xs text-purple-100/80">
                            {activeFeedDraft.route === 'manual'
                              ? 'Ручной — расход можно списывать в «Мои филаменты».'
                              : 'Параметры сопряжения появятся сразу после подготовки карточки принтера.'}
                          </p>
                        </div>
                      </div>
                    </div>
                  );
                })()}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-purple-100/80">
                <span className="inline-flex items-center gap-1.5">
                  <Box className="h-4 w-4 text-purple-300" />
                  Нет катушки на полке? Её можно добавить из каталога прямо в слот.
                </span>
                {onOpenAddSpool && (
                  <button
                    type="button"
                    onClick={() => onOpenAddSpool()}
                    className="inline-flex items-center gap-1 font-semibold text-purple-200 transition hover:text-white"
                  >
                    <Plus className="h-3.5 w-3.5" /> Добавить катушку
                  </button>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-white/10 pt-4">
                <button
                  type="button"
                  onClick={() => setStep('connection')}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.06] px-4 py-2.5 text-sm font-medium text-white hover:bg-white/10"
                >
                  <ArrowLeft className="h-4 w-4" /> Назад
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
                        Следующий принтер <ChevronRight className="h-4 w-4" />
                      </button>
                    )}
                  <button
                    type="button"
                    onClick={() => setStep('review')}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-purple-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg shadow-purple-600/25 transition hover:bg-purple-500"
                  >
                    Дальше: проверка <ArrowRight className="h-4 w-4" />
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
                  ПОСЛЕДНЯЯ ПРОВЕРКА
                </p>
                <h3 className="mt-1 text-xl font-bold text-white sm:text-2xl">
                  Сохраним готовое и прогресс настройки
                </h3>
                <p className="mt-1 text-sm text-purple-100/80">
                  Проверьте каждый принтер. Катушки и незавершённые настройки можно добавить позже.
                </p>
              </div>

              <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
                {selectedDrafts.map((card) => {
                  const assignedCount = card.slots.filter(
                    (s) => s.spoolId != null,
                  ).length;
                  const connOk = card.connectionStatus === 'ready';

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
                            {pluralizeRu(
                              Math.max(1, card.profiles.length),
                              'профиль',
                              'профиля',
                              'профилей',
                            )}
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
                              ? 'Связь проверена'
                              : card.route === 'manual'
                                ? 'Ручной режим без сети'
                                : 'Связь — настроить позже'}
                          </span>
                        </li>
                        <li className="flex items-start gap-2">
                          {card.feedConfigured ? (
                            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-300" />
                          ) : (
                            <Clock className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" />
                          )}
                          <span className="text-purple-100/90">
                            {card.feedConfigured
                              ? formatFeedSummary(card)
                              : 'Подача — уточнить'}
                          </span>
                        </li>
                        <li className="flex items-start gap-2">
                          <Box className="mt-0.5 h-4 w-4 shrink-0 text-purple-300" />
                          <span className="text-purple-100/90">
                            {assignedCount > 0
                              ? `Катушки: ${assignedCount} из ${card.slots.length}`
                              : 'Катушки — можно позже'}
                          </span>
                        </li>
                        <li className="flex items-start gap-2">
                          {card.accountingVerified ? (
                            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-300" />
                          ) : (
                            <Clock className="mt-0.5 h-4 w-4 shrink-0 text-purple-200/80" />
                          )}
                          <span className="text-purple-100/90">
                            {card.route === 'manual'
                              ? 'Ручной учёт'
                              : card.accountingVerified
                                ? 'Источник учёта проверен'
                                : 'Учёт — настроить'}
                          </span>
                        </li>
                      </ul>

                      <div className="space-y-1.5 border-t border-white/10 pt-3">
                        <label className="block text-[11px] text-purple-200/75">
                          Доступ к принтеру
                        </label>
                        <select
                          value={card.scope}
                          onChange={(e) =>
                            updateDraft(card.id, (d) => ({
                              ...d,
                              scope: e.target.value as 'personal' | 'workshop',
                            }))
                          }
                          className="w-full rounded-xl border border-white/15 bg-black/25 px-3 py-2 text-xs text-white focus:border-purple-400 focus:outline-none"
                        >
                          <option value="personal">Только я</option>
                          <option value="workshop">Домашняя мастерская</option>
                        </select>
                      </div>

                      <button
                        type="button"
                        onClick={() => {
                          setActiveDraftId(card.id);
                          setStep('connection');
                        }}
                        className="mt-auto inline-flex w-fit items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.07] px-3 py-1.5 text-xs font-medium text-white hover:bg-white/10"
                      >
                        <Settings2 className="h-3.5 w-3.5" /> Изменить
                      </button>
                    </article>
                  );
                })}
              </div>

              {selectedDrafts.some((d) => d.scope === 'workshop') && (
                <div className="flex items-center gap-2 rounded-xl border border-white/10 bg-white/[0.03] px-4 py-2.5 text-xs text-purple-100/80">
                  <ShieldCheck className="h-4 w-4 shrink-0 text-purple-300" />
                  <span>
                    Общий принтер появится у участников мастерской. Личные катушки и пресеты сохраняют свой доступ.
                  </span>
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-white/10 pt-4">
                <button
                  type="button"
                  disabled={savingAll}
                  onClick={() => setStep('feed')}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.06] px-4 py-2.5 text-sm font-medium text-white hover:bg-white/10 disabled:opacity-40"
                >
                  <ArrowLeft className="h-4 w-4" /> Назад
                </button>
                <button
                  type="button"
                  disabled={savingAll || selectedDrafts.length === 0}
                  onClick={() => void persistSelectedPrinters(false)}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-purple-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg shadow-purple-600/25 transition hover:bg-purple-500 disabled:opacity-40"
                >
                  {savingAll ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <Check className="h-4 w-4" />
                  )}
                  Завершить настройку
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
          Настройки сохраняются по мере заполнения
        </span>
        <button
          type="button"
          onClick={() => setShowHelp(true)}
          className="inline-flex items-center gap-1.5 font-medium text-purple-100/85 transition hover:text-white"
        >
          <span>Как работает подключение</span>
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
          onClose={() =>
            setManualModalState({ open: false, draftId: null, initialStep: 1 })
          }
          onSubmit={(submitted) => {
            if (manualTarget) {
              updateDraft(manualTarget.id, () => submitted);
              if (step === 'connection') {
                void probeDraft(submitted);
              }
            } else {
              setDrafts((prev) => [...prev, submitted]);
              setActiveDraftId(submitted.id);
              setStep('connection');
              void probeDraft(submitted);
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
            updateDraft(topologyTarget.id, () => nextDraft);

            if (topologyTarget.existingPrinterId) {
              const live =
                persistedPrinters[topologyTarget.existingPrinterId] ??
                existingPrinters.find(
                  (p) => p.id === topologyTarget.existingPrinterId,
                );
              const payload = buildCreatePayloadFromDraft(nextDraft);
              try {
                const sys = live?.material_systems[0];
                const updated = sys
                  ? await physicalPrintersAPI.setupConnection(
                      topologyTarget.existingPrinterId,
                      {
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
                      },
                    )
                  : await physicalPrintersAPI.setupConnection(
                      topologyTarget.existingPrinterId,
                      { material_system: payload.material_system },
                    );
                setPersistedPrinters((prev) => ({
                  ...prev,
                  [updated.id]: updated,
                }));
                await queryClient.invalidateQueries({
                  queryKey: ['physical-printers'],
                });
              } catch {
                toast.error('Не удалось обновить систему подачи');
              }
            }
          }}
        />
      )}

      {accountingTarget && (
        <ConsumptionSetupModal
          draft={accountingTarget}
          onClose={() => setAccountingDraftId(null)}
          onIssueKey={async () => {
            if (!accountingTarget.existingPrinterId) return null;
            try {
              const res = await devicesAPI.regenerateKey(
                accountingTarget.existingPrinterId,
              );
              return res.api_key ?? null;
            } catch {
              return null;
            }
          }}
          onConfirmAccounting={(apiKey) => {
            updateDraft(accountingTarget.id, (d) => ({
              ...d,
              accountingVerified: true,
              issuedApiKey: apiKey ?? d.issuedApiKey,
            }));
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
