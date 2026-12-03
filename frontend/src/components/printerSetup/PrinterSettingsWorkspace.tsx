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
  User,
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
import type { PrinterProfile } from '../../types/api';
import { ConfirmModal } from '../ConfirmModal';
import { toast } from '../Toast';
import {
  buildCreatePayloadFromDraft,
  buildSlotsForFeed,
  connectionMetaFor,
  FEED_KIND_META,
  formatFeedSummary,
  pluralizeRu,
  type OnboardingConnectionId,
  type OnboardingFeedKind,
  type OnboardingRouteId,
  type WizardPrinterDraft,
  type WizardSlotDraft,
} from './onboardingTypes';
import {
  CandidateProfilesModal,
  ConsumptionSetupModal,
  FeedTopologyModal,
  ManualPrinterModal,
} from './PrinterOnboardingModals';
import { ProductionPrinterSlots } from './OnboardingSlotSystem';
import { PrinterLiveConnectionPanel } from './PrinterLiveConnectionPanel';
import { feedAdapterFor } from '../presetSlots/adapters';
import type { SlotSpoolRequest } from '../presetSlots/PresetSlotsPanel';

export type PrinterSettingsTab =
  | 'connection'
  | 'feed'
  | 'profiles'
  | 'accounting'
  | 'access';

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
  const hasEdge = (printer.connectors ?? []).some(
    (c) => c.transport === 'edge_agent' && c.active,
  );
  const conn: OnboardingConnectionId =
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
                : provider === 'sdcp'
                  ? 'sdcp'
                  : provider === 'elegoo_mqtt'
                    ? 'elegoo_mqtt'
                    : 'moonraker';

  const feedKind: OnboardingFeedKind =
    provider === 'bambu'
      ? sys?.kind === 'direct_feed'
        ? 'single'
        : 'ams'
      : provider === 'happy_hare'
        ? 'happy_hare'
        : provider === 'creality' && sys?.kind !== 'direct_feed'
          ? 'cfs'
          : provider === 'anycubic' && sys?.kind !== 'direct_feed'
            ? 'ace'
            : sys?.kind === 'multi_tool' || sys?.kind === 'toolchanger'
              ? 'multi_tool'
              : sys && sys.slots.length > 1
                ? 'other_mmu'
                : 'single';

  const activeSlots = (sys?.slots ?? []).filter(
    (s) => s.active && s.displayed !== false,
  );
  const hasExternal = activeSlots.some(
    (s) => s.kind === 'external' || s.kind === 'bypass',
  );
  const mainCount = activeSlots.filter((s) => s.kind === 'slot').length || 1;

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
          ? 'Внешняя'
          : s.kind === 'bypass'
            ? 'Обход'
            : s.label || String(s.provider_index + 1),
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
    connection: conn,
    route: hasEdge
      ? 'edge'
      : provider === 'manual'
        ? 'manual'
        : conn === 'octoprint'
          ? 'native'
          : 'orca',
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
    feedKind,
    slotCount: mainCount,
    hasExternalSlot: hasExternal,
    activeFeedPath: 'system',
    slots: mappedSlots,
    accountingMode:
      provider === 'manual'
        ? 'manual'
        : provider === 'happy_hare'
          ? 'moonraker'
          : provider === 'octoprint'
            ? 'octoprint'
            : 'plugin',
    accountingVerified: Boolean(printer.reports_feed || printer.has_api_key),
    scope: 'personal',
  };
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
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<PrinterSettingsTab>(initialTab);
  const [nameInput, setNameInput] = useState(printer.name);
  const [savingName, setSavingName] = useState(false);
  const [checkingConn, setCheckingConn] = useState(false);
  const [selectedNozzle, setSelectedNozzle] = useState('0.4');
  const [scope, setScope] = useState<'personal' | 'workshop'>('personal');

  // Local override when the user switches route (e.g. to 'edge') before the first connector appears
  const [selectedRouteOverride, setSelectedRouteOverride] =
    useState<OnboardingRouteId | null>(null);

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

  // Another printer, or this one renamed elsewhere: start from what is saved.
  const savedIdentity = `${livePrinter.id}:${livePrinter.name}`;
  const [shownIdentity, setShownIdentity] = useState(savedIdentity);
  if (shownIdentity !== savedIdentity) {
    setShownIdentity(savedIdentity);
    setNameInput(livePrinter.name);
    setSelectedRouteOverride(null);
  }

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

  const draft = printerToDraft(livePrinter);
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
      toast.success('Название принтера сохранено');
    } catch {
      toast.error('Не удалось обновить название принтера');
    } finally {
      setSavingName(false);
    }
  };

  const handleCheckConnection = async () => {
    setCheckingConn(true);
    try {
      await detailQuery.refetch();
      toast.info('Состояние принтера обновлено');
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
            : feedKind === 'ace'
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
            name: FEED_KIND_META[feedKind].title,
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
            name: FEED_KIND_META[feedKind].title,
            provider,
            kind,
            capabilities: [...capabilities],
            slots: slotsPayload,
          },
        });
      }
      queryClient.setQueryData(['physical-printer-detail', livePrinter.id], updated);
      await queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
      toast.success('Комплектация подачи сохранена');
    } catch {
      toast.error('Не удалось обновить систему подачи');
    }
  };

  const handleDeletePrinter = async () => {
    setDeleting(true);
    try {
      await physicalPrintersAPI.remove(livePrinter.id);
      await queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
      toast.success('Принтер удалён');
      setConfirmDelete(false);
      onBack();
    } catch {
      toast.error('Не удалось удалить принтер');
    } finally {
      setDeleting(false);
    }
  };

  const navItems: Array<{
    id: PrinterSettingsTab;
    label: string;
    icon: React.ComponentType<{ className?: string }>;
  }> = [
    { id: 'connection', label: 'Подключение', icon: Link2 },
    { id: 'feed', label: 'Подача и катушки', icon: Layers },
    { id: 'profiles', label: 'Профили и сопла', icon: FileText },
    { id: 'accounting', label: 'Учёт расхода', icon: SlidersHorizontal },
    { id: 'access', label: 'Доступ', icon: Users },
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
            НАСТРОЙКИ ПРИНТЕРА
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
              ? 'Связь активна'
              : draft.route === 'manual'
                ? 'Ручной учёт'
                : 'Ожидает связи'}
          </span>
          <span className="inline-flex items-center gap-1.5 rounded-full border border-white/15 bg-white/[0.06] px-3 py-1 text-xs font-medium text-purple-100">
            <User className="h-3.5 w-3.5" />
            {scope === 'workshop' ? 'Общий' : 'Личный'}
          </span>
        </div>
      </div>

      {/* 210px Sidebar + Content Grid */}
      <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-[210px_minmax(0,1fr)]">
        {/* Sticky Left Nav */}
        <nav
          aria-label="Разделы настроек принтера"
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
                  <h3 className="text-lg font-bold text-white">Подключение</h3>
                  <p className="mt-0.5 text-xs text-purple-100/75">
                    Название, адрес и способ получения данных.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setShowEditConn(true)}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.07] px-3.5 py-2 text-xs font-medium text-white hover:bg-white/10"
                >
                  <Pencil className="h-3.5 w-3.5" /> Изменить подключение
                </button>
              </div>

              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                {/* Box 1: Ваш принтер */}
                <div className="space-y-3.5 rounded-2xl border border-white/10 bg-black/15 p-4">
                  <h4 className="text-sm font-bold text-white">Ваш принтер</h4>
                  <div className="space-y-1.5">
                    <label className="block text-xs text-purple-200/75">
                      Название в FilamentHub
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
                    <Save className="h-3.5 w-3.5" /> Сохранить имя
                  </button>

                  <dl className="space-y-2 border-t border-white/10 pt-3 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <dt className="text-purple-200/70">Адаптер</dt>
                      <dd className="font-medium text-white">
                        {connectionMetaFor(draft.connection).label}
                      </dd>
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <dt className="text-purple-200/70">Адрес</dt>
                      <dd className="font-medium text-white">
                        {draft.endpoint || 'Локальное подключение'}
                      </dd>
                    </div>
                  </dl>
                </div>

                {/* Box 2: Способ связи */}
                <div className="flex flex-col gap-3 rounded-2xl border border-white/10 bg-black/15 p-4">
                  <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-white/15 bg-white/[0.06] text-purple-200">
                    <Monitor className="h-4 w-4" />
                  </div>
                  <div>
                    <p className="text-[10px] font-bold uppercase tracking-wider text-purple-300">
                      СПОСОБ СВЯЗИ
                    </p>
                    <h4 className="mt-0.5 text-base font-bold text-white">
                      {draft.route === 'manual'
                        ? 'Ручной режим'
                        : draft.route === 'native'
                          ? 'OctoPrint Bridge'
                          : 'OrcaSlicer'}
                    </h4>
                    <p className="mt-1 text-xs text-purple-100/80">
                      {draft.route === 'manual'
                        ? 'Учёт остатков и назначение катушек без сетевого опроса.'
                        : 'Связь работает, пока открыта OrcaSlicer или активен локальный мост.'}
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
                    {isLiveConnected ? 'Связь активна' : 'Готов к подключению'}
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
                      Проверить связь
                    </button>
                  </div>
                </div>
              </div>

              {/* Live adapter pairing / Edge / LAN bridge / Moonraker key setup */}
              <PrinterLiveConnectionPanel
                printer={livePrinter}
                route={selectedRouteOverride ?? draft.route}
                spools={spools}
                onConnectionObserved={() => void detailQuery.refetch()}
              />

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 text-xs">
                <div className="flex items-start gap-2.5">
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-300" />
                  <div>
                    <p className="font-bold text-white">Доступ к принтеру</p>
                    <p className="text-purple-200/75">
                      {isLiveConnected
                        ? 'Проверка подключения пройдена'
                        : 'Карточка принтера сохранена'}
                    </p>
                  </div>
                </div>
                <div className="flex items-start gap-2.5">
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-300" />
                  <div>
                    <p className="font-bold text-white">Комплектация</p>
                    <p className="text-purple-200/75">
                      {formatFeedSummary(draft)}
                    </p>
                  </div>
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-white/[0.03] px-4 py-3 text-xs text-purple-100/80">
                <span className="inline-flex items-center gap-2">
                  <Info className="h-4 w-4 shrink-0 text-purple-300" />
                  При повторном импорте другие профили сопел можно привязать к этому же устройству.
                </span>
                <span className="inline-flex flex-wrap items-center gap-x-4 gap-y-2">
                  {onOpenAdvanced && (
                    <button
                      type="button"
                      onClick={onOpenAdvanced}
                      className="inline-flex items-center gap-1 text-purple-100 transition hover:text-white"
                    >
                      <SlidersHorizontal className="h-3.5 w-3.5" /> {t('printerSettings.openAdvanced')}
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => setConfirmDelete(true)}
                    className="inline-flex items-center gap-1 text-rose-300 transition hover:text-rose-200"
                  >
                    <Trash2 className="h-3.5 w-3.5" /> Удалить принтер
                  </button>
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
                    Подача и катушки
                  </h3>
                  <p className="mt-0.5 text-xs text-purple-100/75">
                    Комплектация принтера и назначения в каждой позиции.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setShowTopology(true)}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.07] px-3.5 py-2 text-xs font-medium text-white hover:bg-white/10"
                >
                  <Settings2 className="h-3.5 w-3.5" /> Изменить комплектацию
                </button>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-white/10 bg-black/15 px-4 py-3.5">
                <div className="flex items-center gap-3">
                  <Layers className="h-5 w-5 text-purple-300" />
                  <div>
                    <p className="text-sm font-bold text-white">
                      {formatFeedSummary(draft)}
                    </p>
                    <p className="text-xs text-purple-200/75">
                      {isLiveConnected ? 'Получено от принтера' : 'Настроено в профиле'}
                    </p>
                  </div>
                </div>
                <span className="text-xs font-medium text-purple-100/85">
                  {assignedSpoolsCount} из {draft.slots.length} назначено
                </span>
              </div>

              <ProductionPrinterSlots
                printer={livePrinter}
                spools={spools}
                presets={presets}
                onOpenAddSpool={onOpenAddSpool}
                onUpdated={() => void detailQuery.refetch()}
              />

              <div className="flex items-center gap-2 rounded-xl border border-white/10 bg-white/[0.03] px-4 py-3 text-xs text-purple-100/80">
                <Info className="h-4 w-4 shrink-0 text-purple-300" />
                <span>
                  Нажмите ячейку, чтобы выбрать физическую катушку и пресет печати. Эти же назначения видны в «Моих филаментах».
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
                    Профили и сопла
                  </h3>
                  <p className="mt-0.5 text-xs text-purple-100/75">
                    Несколько профилей могут относиться к одному устройству.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setShowAllProfiles(true)}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.07] px-3.5 py-2 text-xs font-medium text-white hover:bg-white/10"
                >
                  <FileText className="h-3.5 w-3.5" /> Все профили
                </button>
                {onOpenAdvanced && (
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
                    Установленное сопло
                  </h4>
                  <div className="space-y-1.5">
                    <label className="block text-xs text-purple-200/75">
                      Диаметр
                    </label>
                    <select
                      value={selectedNozzle}
                      onChange={(e) => setSelectedNozzle(e.target.value)}
                      className="w-full rounded-xl border border-white/15 bg-black/25 px-3.5 py-2 text-sm text-white focus:border-purple-400 focus:outline-none"
                    >
                      {nozzleOptions.map((noz) => (
                        <option key={noz} value={noz}>
                          {noz} мм
                        </option>
                      ))}
                    </select>
                  </div>
                  <p className="text-xs text-purple-200/75">
                    Выберите сопло, которое сейчас стоит на принтере. Остальные профили сохранятся.
                  </p>
                </div>

                <div className="flex flex-col gap-2.5 rounded-2xl border border-white/10 bg-black/15 p-4">
                  <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-white/15 bg-white/[0.06] text-purple-200">
                    <FileText className="h-4 w-4" />
                  </div>
                  <h4 className="text-sm font-bold text-white">
                    {pluralizeRu(
                      linkedProfiles.length,
                      'профиль Orca',
                      'профиля Orca',
                      'профилей Orca',
                    )}
                  </h4>
                  <p className="text-xs leading-relaxed text-purple-100/80">
                    Все профили ниже принадлежат этой физической карточке. Они не создают дополнительные принтеры.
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
                            Источник: OrcaSlicer
                          </p>
                        </div>
                      </div>
                      {idx === 0 && (
                        <CheckCircle2 className="h-4 w-4 shrink-0 text-purple-200" />
                      )}
                    </button>
                  ))}
                </div>
              ) : (
                <div className="rounded-xl border border-dashed border-white/15 bg-white/[0.02] p-5 text-xs text-purple-100/80">
                  Профили машины из OrcaSlicer ещё не прикреплены к этому принтеру — они подтянутся при синхронизации плагина.
                </div>
              )}
            </div>
          )}

          {/* TAB 4: УЧЁТ РАСХОДА */}
          {tab === 'accounting' && (
            <div className="space-y-5">
              <div>
                <h3 className="text-lg font-bold text-white">Учёт расхода</h3>
                <p className="mt-0.5 text-xs text-purple-100/75">
                  Один источник списания для одного физического принтера.
                </p>
              </div>

              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <div className="flex flex-col gap-3 rounded-2xl border border-white/10 bg-black/15 p-4">
                  <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-white/15 bg-white/[0.06] text-purple-200">
                    <SlidersHorizontal className="h-4 w-4" />
                  </div>
                  <div>
                    <p className="text-[10px] font-bold uppercase tracking-wider text-purple-300">
                      ТЕКУЩИЙ ИСТОЧНИК
                    </p>
                    <h4 className="mt-0.5 text-base font-bold text-white">
                      {draft.accountingMode === 'moonraker'
                        ? 'Moonraker / Happy Hare'
                        : draft.accountingMode === 'octoprint'
                          ? 'OctoPrint Bridge'
                          : draft.accountingMode === 'manual'
                            ? 'Ручной учёт в профиле'
                            : 'Плагин FilamentHub в Orca'}
                    </h4>
                  </div>
                  <span
                    className={`inline-flex w-fit items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
                      draft.accountingVerified
                        ? 'border-emerald-400/35 bg-emerald-500/15 text-emerald-200'
                        : 'border-amber-400/35 bg-amber-500/15 text-amber-200'
                    }`}
                  >
                    <Check className="h-3 w-3" />
                    {draft.accountingVerified
                      ? 'Источник подтверждён'
                      : 'Требуется настройка ключа'}
                  </span>
                  <div className="mt-auto pt-1">
                    <button
                      type="button"
                      onClick={() => setShowAccounting(true)}
                      className="inline-flex items-center gap-1.5 rounded-xl bg-purple-600 px-4 py-2 text-xs font-semibold text-white hover:bg-purple-500"
                    >
                      <Settings2 className="h-3.5 w-3.5" /> Параметры источника
                    </button>
                  </div>
                </div>

                <div className="space-y-3 rounded-2xl border border-white/10 bg-black/15 p-4">
                  <h4 className="text-sm font-bold text-white">Что уже готово</h4>
                  <ul className="space-y-2 text-xs">
                    <li className="flex items-center gap-2">
                      {isLiveConnected ? (
                        <CheckCircle2 className="h-4 w-4 text-emerald-300" />
                      ) : (
                        <Clock className="h-4 w-4 text-amber-300" />
                      )}
                      <span className="text-purple-100">Связь с принтером</span>
                    </li>
                    <li className="flex items-center gap-2">
                      {assignedSpoolsCount > 0 ? (
                        <CheckCircle2 className="h-4 w-4 text-emerald-300" />
                      ) : (
                        <Clock className="h-4 w-4 text-purple-200/80" />
                      )}
                      <span className="text-purple-100">
                        Назначены катушки: {assignedSpoolsCount}
                      </span>
                    </li>
                    <li className="flex items-center gap-2">
                      {draft.accountingVerified ? (
                        <CheckCircle2 className="h-4 w-4 text-emerald-300" />
                      ) : (
                        <Clock className="h-4 w-4 text-amber-300" />
                      )}
                      <span className="text-purple-100">
                        Источник событий расхода
                      </span>
                    </li>
                  </ul>
                  <p className="text-xs leading-relaxed text-purple-200/75">
                    Успешное чтение состояния принтера ещё не означает, что расход поступает автоматически.
                  </p>
                </div>
              </div>

              <PrinterLiveConnectionPanel
                printer={livePrinter}
                route={selectedRouteOverride ?? draft.route}
                spools={spools}
                onConnectionObserved={() => void detailQuery.refetch()}
              />

              <div className="flex items-center gap-2 rounded-xl border border-white/10 bg-white/[0.03] px-4 py-3 text-xs text-purple-100/80">
                <Info className="h-4 w-4 shrink-0 text-purple-300" />
                <span>
                  Все профили сопел используют один источник расхода этого устройства.
                </span>
              </div>
            </div>
          )}

          {/* TAB 5: ДОСТУП */}
          {tab === 'access' && (
            <div className="space-y-5">
              <div>
                <h3 className="text-lg font-bold text-white">
                  Доступ к принтеру
                </h3>
                <p className="mt-0.5 text-xs text-purple-100/75">
                  Выберите, кто видит устройство и общие назначения.
                </p>
              </div>

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <button
                  type="button"
                  onClick={() => {
                    setScope('personal');
                    toast.info('Установлен личный доступ к принтеру');
                  }}
                  className={`flex flex-col gap-2 rounded-2xl border p-4 text-left transition ${
                    scope === 'personal'
                      ? 'border-purple-400 bg-purple-500/20'
                      : 'border-white/15 bg-black/15 hover:border-white/25'
                  }`}
                >
                  <div className="flex w-full items-center justify-between">
                    <User className="h-5 w-5 text-purple-200" />
                    {scope === 'personal' && (
                      <CheckCircle2 className="h-4 w-4 text-purple-200" />
                    )}
                  </div>
                  <p className="text-sm font-bold text-white">Только я</p>
                  <p className="text-xs text-purple-100/80">
                    Принтер доступен только в вашем профиле.
                  </p>
                </button>

                <button
                  type="button"
                  onClick={() => {
                    setScope('workshop');
                    toast.info('Выбран доступ для участников мастерской');
                  }}
                  className={`flex flex-col gap-2 rounded-2xl border p-4 text-left transition ${
                    scope === 'workshop'
                      ? 'border-purple-400 bg-purple-500/20'
                      : 'border-white/15 bg-black/15 hover:border-white/25'
                  }`}
                >
                  <div className="flex w-full items-center justify-between">
                    <Users className="h-5 w-5 text-purple-200" />
                    {scope === 'workshop' && (
                      <CheckCircle2 className="h-4 w-4 text-purple-200" />
                    )}
                  </div>
                  <p className="text-sm font-bold text-white">
                    Домашняя мастерская
                  </p>
                  <p className="text-xs text-purple-100/80">
                    Один общий принтер для разрешённых участников.
                  </p>
                </button>
              </div>

              <div className="flex items-center gap-2 rounded-xl border border-white/10 bg-white/[0.03] px-4 py-3 text-xs text-purple-100/80">
                <Info className="h-4 w-4 shrink-0 text-purple-300" />
                <span>
                  Личные катушки и пресеты остаются личными. Доступ к ним выбирается отдельно; общий принтер не открывает всю вашу библиотеку.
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
          titleOverride="Изменить подключение"
          onClose={() => setShowEditConn(false)}
          onSubmit={async (submitted) => {
            try {
              if (submitted.name.trim() !== livePrinter.name) {
                await physicalPrintersAPI.update(livePrinter.id, {
                  name: submitted.name.trim(),
                });
              }
              const trimmedEndpoint = submitted.endpoint.trim();
              if (trimmedEndpoint !== (livePrinter.printer_hostname ?? '')) {
                await devicesAPI.update(livePrinter.id, {
                  printer_hostname: trimmedEndpoint || null,
                });
              }
              const payload = buildCreatePayloadFromDraft(submitted);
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
              await detailQuery.refetch();
              await queryClient.invalidateQueries({
                queryKey: ['physical-printers'],
              });
              toast.success('Параметры подключения обновлены');
            } catch {
              toast.error('Не удалось обновить параметры подключения');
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
            toast.success('Настройки учёта сохранены');
          }}
        />
      )}

      {showAllProfiles && (
        <CandidateProfilesModal
          printerName={livePrinter.name}
          profiles={
            linkedProfiles.length > 0
              ? linkedProfiles.map((p) => p.name)
              : ['Профили OrcaSlicer ещё не прикреплены']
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
        title="Удалить принтер?"
        message={`Принтер «${livePrinter.name}» будет удалён из профиля. Катушки останутся на вашей полке.`}
        confirmText="Удалить"
      />
    </div>
  );
}
