import { useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Box,
  Check,
  Copy,
  FileText,
  Info,
  KeyRound,
  Layers,
  Loader2,
  Printer,
  ShieldCheck,
  X,
} from 'lucide-react';
import { ModalOverlay } from '../ModalOverlay';
import { toast } from '../Toast';
import {
  buildSlotsForFeed,
  CONNECTION_OPTIONS,
  connectionMetaFor,
  draftNeedsAddress,
  FEED_KIND_META,
  KNOWN_MODELS,
  routeTitle,
  type OnboardingConnectionId,
  type OnboardingFeedKind,
  type OnboardingRouteId,
  type PhysicalPrinter,
  type WizardPrinterDraft,
} from './onboardingTypes';

const MODAL_SURFACE =
  'w-full max-w-[570px] overflow-hidden rounded-2xl border border-white/15 bg-[#1b1f2a] text-white shadow-2xl';
const INPUT_CLS =
  'w-full rounded-xl border border-white/15 bg-[#12151e] px-3.5 py-2.5 text-sm text-white placeholder-slate-400 focus:border-purple-400 focus:outline-none';
const SELECT_CLS =
  'w-full rounded-xl border border-white/15 bg-[#12151e] px-3.5 py-2.5 text-sm text-white focus:border-purple-400 focus:outline-none';
const BTN_SECONDARY =
  'inline-flex items-center justify-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.06] px-4 py-2.5 text-sm font-medium text-slate-100 transition hover:bg-white/10 disabled:opacity-40';
const BTN_PRIMARY =
  'inline-flex items-center justify-center gap-1.5 rounded-xl bg-purple-600 px-4 py-2.5 text-sm font-semibold text-white shadow-lg shadow-purple-600/20 transition hover:bg-purple-500 disabled:opacity-40';

interface BaseShellProps {
  kicker: string;
  title: string;
  subtitle?: string;
  onClose: () => void;
  footer: React.ReactNode;
  children: React.ReactNode;
  maxWidthClass?: string;
}

function PrototypeDialogShell({
  kicker,
  title,
  subtitle,
  onClose,
  footer,
  children,
  maxWidthClass = 'max-w-[570px]',
}: BaseShellProps) {
  return (
    <ModalOverlay onClose={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        className={`w-full ${maxWidthClass} overflow-hidden rounded-2xl border border-white/15 bg-[#1b1f2a] text-white shadow-2xl`}
      >
        <div className="flex items-start justify-between gap-4 border-b border-white/10 px-6 py-5">
          <div>
            <p className="text-[11px] font-bold uppercase tracking-wider text-purple-300">
              {kicker}
            </p>
            <h3 className="mt-1 text-xl font-bold text-white">{title}</h3>
            {subtitle && (
              <p className="mt-1 text-sm text-slate-300">{subtitle}</p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Закрыть"
            className="rounded-lg p-1.5 text-slate-400 transition hover:bg-white/10 hover:text-white"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="max-h-[70dvh] space-y-4 overflow-y-auto px-6 py-5">
          {children}
        </div>

        <div className="flex flex-wrap items-center justify-end gap-2.5 border-t border-white/10 px-6 py-4">
          {footer}
        </div>
      </div>
    </ModalOverlay>
  );
}

/** 1. "Как работает подключение" modal (`help` in prototype) */
export function ConnectionHelpModal({ onClose }: { onClose: () => void }) {
  const items = [
    {
      icon: Printer,
      title: 'Профили → физический принтер',
      desc: 'У одного устройства может быть несколько профилей сопел. Вы подтверждаете, к какой карточке их привязать.',
    },
    {
      icon: ShieldCheck,
      title: 'Разрешение в Orca',
      desc: 'Подтвердите доступ в окне OrcaSlicer. При отказе или закрытии запроса введённое сохраняется; можно повторить позже.',
    },
    {
      icon: Layers,
      title: 'Система подачи',
      desc: 'Когда принтер передаёт комплектацию, она появится автоматически. Если данных нет, укажите одну катушку, MMU или независимые головы.',
    },
    {
      icon: Box,
      title: 'Личная катушка и материал',
      desc: 'В слот назначается физическая катушка с остатком. Пресет описывает материал и настройки; сам по себе он не означает, что катушка уже есть.',
    },
  ];

  return (
    <PrototypeDialogShell
      kicker="FILAMENTHUB"
      title="Подключение без лишних шагов"
      onClose={onClose}
      footer={
        <div className="w-full">
          <button type="button" onClick={onClose} className={BTN_PRIMARY}>
            Понятно
          </button>
        </div>
      }
    >
      <div className="space-y-5">
        {items.map((item) => {
          const Icon = item.icon;
          return (
            <div key={item.title} className="flex items-start gap-3.5">
              <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-purple-300">
                <Icon className="h-5 w-5" />
              </div>
              <div className="space-y-1">
                <p className="text-sm font-bold text-white">{item.title}</p>
                <p className="text-sm leading-relaxed text-slate-300">
                  {item.desc}
                </p>
              </div>
            </div>
          );
        })}
      </div>
    </PrototypeDialogShell>
  );
}

/** 2. "Изменить привязку" / "Уточнить" modal (`Vy` in prototype) */
export function ClarifyCandidateModal({
  draft,
  existingPrinters,
  onSave,
  onClose,
}: {
  draft: WizardPrinterDraft;
  existingPrinters: PhysicalPrinter[];
  onSave: (updated: WizardPrinterDraft) => void;
  onClose: () => void;
}) {
  const [name, setName] = useState(draft.name);
  const [modelName, setModelName] = useState(draft.modelName || '');
  const [connection, setConnection] = useState<OnboardingConnectionId>(draft.connection);
  const [endpoint, setEndpoint] = useState(draft.endpoint);
  const [bindTargetId, setBindTargetId] = useState<string>(
    draft.existingPrinterId ? String(draft.existingPrinterId) : 'new',
  );

  const handleModelChange = (nextModel: string) => {
    setModelName(nextModel);
    const preset = KNOWN_MODELS.find((m) => m.name === nextModel);
    if (preset) {
      setConnection(preset.connection);
    }
  };

  const handleConfirm = () => {
    const chosenExisting =
      bindTargetId !== 'new'
        ? existingPrinters.find((p) => String(p.id) === bindTargetId) ?? null
        : null;
    const preset = KNOWN_MODELS.find((m) => m.name === modelName);
    const nextFeed = preset?.defaultFeed ?? draft.feedKind;
    const nextSlots = preset?.defaultSlots ?? draft.slotCount;
    const nextExt = preset?.hasExternal ?? draft.hasExternalSlot;
    const isBambu = connection === 'bambu';

    onSave({
      ...draft,
      selected: true,
      existingPrinterId: chosenExisting?.id ?? null,
      alreadyAdded: false,
      name: chosenExisting ? chosenExisting.name : name.trim() || draft.name,
      modelName,
      modelRecognized: Boolean(modelName),
      connection,
      endpoint: endpoint.trim(),
      // The connection step decides what can be checked and what is missing.
      connectionStatus: 'idle',
      feedKind: nextFeed,
      slotCount: nextSlots,
      hasExternalSlot: nextExt,
      feedConfigured: isBambu || draft.feedConfigured,
      feedSource: isBambu ? 'auto' : draft.feedSource,
      slots:
        isBambu && draft.slots.length === 0
          ? buildSlotsForFeed('ams', 4, true, [], true)
          : draft.slots,
    });
    onClose();
  };

  return (
    <PrototypeDialogShell
      kicker="Профиль из OrcaSlicer"
      title={draft.modelRecognized ? 'Изменить привязку принтера' : 'Уточним только недостающее'}
      onClose={onClose}
      footer={
        <>
          <button type="button" onClick={onClose} className={BTN_SECONDARY}>
            Отмена
          </button>
          <button
            type="button"
            disabled={bindTargetId === 'new' && !name.trim()}
            onClick={handleConfirm}
            className={BTN_PRIMARY}
          >
            <Check className="h-4 w-4" />
            Подтвердить принтер
          </button>
        </>
      }
    >
      <div className="flex items-center gap-3 rounded-xl border border-white/10 bg-white/[0.04] px-4 py-3">
        <FileText className="h-5 w-5 shrink-0 text-purple-300" />
        <div className="min-w-0">
          <p className="truncate text-sm font-semibold text-white">
            {draft.profiles.join(' · ')}
          </p>
          <p className="truncate text-xs text-slate-400">
            {draft.endpoint ||
              (draftNeedsAddress(draft)
                ? 'Адрес подключения не указан'
                : 'Адрес известен OrcaSlicer')}
          </p>
        </div>
      </div>

      {!draft.modelRecognized && (
        <div className="flex items-start gap-2.5 rounded-xl border border-purple-400/25 bg-purple-500/10 px-3.5 py-2.5 text-xs text-purple-100">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-purple-300" />
          <span>
            Модель не определилась по названию профиля. Выберите её или оставьте «Другая / самосборный» — это не помешает подключению.
          </span>
        </div>
      )}

      {existingPrinters.length > 0 && (
        <div className="space-y-1.5">
          <label className="block text-xs font-medium text-slate-300">
            К какой карточке привязать профиль?
          </label>
          <select
            value={bindTargetId}
            onChange={(e) => setBindTargetId(e.target.value)}
            className={SELECT_CLS}
          >
            <option value="new">Создать новую карточку принтера</option>
            {existingPrinters.map((p) => (
              <option key={p.id} value={String(p.id)}>
                Привязать к «{p.name}»
              </option>
            ))}
          </select>
        </div>
      )}

      {bindTargetId === 'new' && (
        <>
          <div className="space-y-1.5">
            <label className="block text-xs font-medium text-slate-300">
              Название принтера <span className="text-purple-300">*</span>
            </label>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              className={INPUT_CLS}
              placeholder="Например, Voron 2.4 350"
            />
          </div>

          <div className="space-y-1.5">
            <label className="block text-xs font-medium text-slate-300">
              Модель
            </label>
            <select
              value={modelName}
              onChange={(e) => handleModelChange(e.target.value)}
              className={SELECT_CLS}
            >
              <option value="">Другая / самосборный</option>
              {KNOWN_MODELS.map((m) => (
                <option key={m.name} value={m.name}>
                  {m.name}
                </option>
              ))}
            </select>
          </div>

          <div className="space-y-1.5">
            <label className="block text-xs font-medium text-slate-300">
              Что установлено на принтере?
            </label>
            <select
              value={connection}
              onChange={(e) => setConnection(e.target.value as OnboardingConnectionId)}
              className={SELECT_CLS}
            >
              {CONNECTION_OPTIONS.map((opt) => (
                <option key={opt.id} value={opt.id}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          {/* A printer the plugin found keeps its address on the computer. */}
          {draftNeedsAddress({ ...draft, endpoint: '' }) && (
            <div className="space-y-1.5">
              <label className="block text-xs font-medium text-slate-300">
                Адрес принтера в локальной сети
              </label>
              <input
                type="text"
                value={endpoint}
                onChange={(e) => setEndpoint(e.target.value)}
                placeholder={connectionMetaFor(connection).placeholder}
                className={INPUT_CLS}
              />
            </div>
          )}
        </>
      )}
    </PrototypeDialogShell>
  );
}

/** 3. "Посмотреть профили" modal (`profiles` in prototype) */
export function CandidateProfilesModal({
  printerName,
  profiles,
  nozzles,
  onClose,
}: {
  printerName: string;
  profiles: string[];
  nozzles: string[];
  onClose: () => void;
}) {
  return (
    <PrototypeDialogShell
      kicker="ORCASLICER"
      title={`Профили: ${printerName}`}
      subtitle="Все профили сопел ниже принадлежат одной физической карточке принтера и не создают дублей."
      onClose={onClose}
      footer={
        <button type="button" onClick={onClose} className={BTN_PRIMARY}>
          Закрыть
        </button>
      }
    >
      <div className="space-y-2.5">
        {profiles.map((prof, idx) => (
          <div
            key={prof}
            className="flex items-center justify-between gap-3 rounded-xl border border-white/10 bg-white/[0.04] px-4 py-3"
          >
            <div className="flex items-center gap-3 min-w-0">
              <FileText className="h-4 w-4 shrink-0 text-purple-300" />
              <div className="min-w-0">
                <p className="truncate text-sm font-semibold text-white">{prof}</p>
                <p className="text-xs text-slate-400">Источник: OrcaSlicer</p>
              </div>
            </div>
            {nozzles[idx] && (
              <span className="rounded-full border border-purple-400/30 bg-purple-500/15 px-2.5 py-0.5 text-xs font-medium text-purple-200">
                {nozzles[idx]} мм
              </span>
            )}
          </div>
        ))}
      </div>
    </PrototypeDialogShell>
  );
}

/** 4. 2-step "+ Добавить вручную" / "Параметры подключения" modal (`Xy` in prototype) */
export function ManualPrinterModal({
  initialDraft,
  initialStep = 1,
  titleOverride,
  onSubmit,
  onClose,
}: {
  initialDraft?: WizardPrinterDraft | null;
  initialStep?: 1 | 2;
  titleOverride?: string;
  onSubmit: (draft: WizardPrinterDraft) => void;
  onClose: () => void;
}) {
  const [step, setStep] = useState<1 | 2>(initialStep);
  const [name, setName] = useState(initialDraft?.name ?? '');
  const [modelName, setModelName] = useState(initialDraft?.modelName ?? '');
  const [connection, setConnection] = useState<OnboardingConnectionId>(
    initialDraft?.connection ?? 'moonraker',
  );
  const [route, setRoute] = useState<OnboardingRouteId>(
    initialDraft?.route ?? 'orca',
  );
  const [endpoint, setEndpoint] = useState(initialDraft?.endpoint ?? '');
  const [error, setError] = useState<string | null>(null);

  const connMeta = connectionMetaFor(connection);

  const handleModelChange = (nextModel: string) => {
    setModelName(nextModel);
    const preset = KNOWN_MODELS.find((m) => m.name === nextModel);
    if (preset) {
      setConnection(preset.connection);
      const nextMeta = connectionMetaFor(preset.connection);
      if (!nextMeta.routes.includes(route)) {
        setRoute(nextMeta.defaultRoute);
      }
      if (!name.trim()) {
        setName(preset.name);
      }
    }
  };

  const handleConnectionChange = (nextConn: OnboardingConnectionId) => {
    setConnection(nextConn);
    const nextMeta = connectionMetaFor(nextConn);
    if (!nextMeta.routes.includes(route)) {
      setRoute(nextMeta.defaultRoute);
    }
  };

  const handleFinish = () => {
    if (!name.trim()) {
      setError('Укажите название принтера.');
      setStep(1);
      return;
    }
    if (route !== 'manual' && route !== 'native' && !endpoint.trim()) {
      setError('Укажите IP-адрес или URL принтера, либо выберите «Без подключения».');
      return;
    }
    setError(null);
    const preset = KNOWN_MODELS.find((m) => m.name === modelName);
    const isBambu = connection === 'bambu';
    const feedKind = preset?.defaultFeed ?? connMeta.defaultFeed;
    const slotCount = preset?.defaultSlots ?? (isBambu ? 4 : 1);
    const hasExternal = preset?.hasExternal ?? isBambu;

    const result: WizardPrinterDraft = initialDraft
      ? {
          ...initialDraft,
          name: name.trim(),
          modelName,
          modelRecognized: Boolean(modelName),
          connection,
          route,
          endpoint: route === 'manual' ? '' : endpoint.trim(),
          connectionStatus:
            route === 'manual'
              ? 'manual'
              : route === 'native'
                ? 'unchecked'
                : endpoint.trim()
                  ? 'idle'
                  : 'address',
          accountingMode:
            route === 'manual'
              ? 'manual'
              : route === 'edge'
                ? 'edge'
                : connection === 'octoprint'
                  ? 'octoprint'
                  : connection === 'bambu'
                    ? 'plugin'
                    : 'moonraker',
        }
      : {
          id: `manual:${Date.now()}`,
          existingPrinterId: null,
          alreadyAdded: false,
          selected: true,
          hidden: false,
          name: name.trim(),
          modelName,
          modelRecognized: Boolean(modelName),
          connection,
          route,
          endpoint: route === 'manual' ? '' : endpoint.trim(),
          profiles: [],
          nozzles: ['0.4'],
          printerProfileIds: [],
          connectionStatus:
            route === 'manual'
              ? 'manual'
              : route === 'native'
                ? 'unchecked'
                : 'idle',
          feedConfigured: isBambu && route !== 'manual',
          feedSource: isBambu && route !== 'manual' ? 'auto' : 'none',
          feedKind,
          slotCount,
          hasExternalSlot: hasExternal,
          activeFeedPath: 'system',
          slots:
            isBambu && route !== 'manual'
              ? buildSlotsForFeed('ams', 4, true, [], false)
              : [],
          accountingMode:
            route === 'manual'
              ? 'manual'
              : route === 'edge'
                ? 'edge'
                : connection === 'octoprint'
                  ? 'octoprint'
                  : connection === 'bambu'
                    ? 'plugin'
                    : 'moonraker',
          accountingVerified: route === 'manual' || isBambu,
          scope: 'personal',
        };

    onSubmit(result);
    onClose();
  };

  const routeDescriptions: Record<OnboardingRouteId, string> = {
    orca: 'Данные поступают через плагин, пока открыта OrcaSlicer на этом компьютере.',
    edge: 'Локальный узел FH Edge держит связь с принтером постоянно, даже когда слайсер закрыт.',
    native: 'Подключение через плагин FilamentHub Bridge внутри вашего OctoPrint по одноразовому коду.',
    manual: 'Учёт остатков и слотов вручную в профиле, без сетевого подключения к принтеру.',
  };

  return (
    <PrototypeDialogShell
      kicker={`Шаг ${step} из 2`}
      title={titleOverride ?? (initialDraft ? 'Параметры подключения' : 'Добавить принтер вручную')}
      subtitle={
        step === 1
          ? 'Начнём с имени и модели. Остальное проверим при подключении.'
          : 'Выберите протокол и удобный способ связи с устройством.'
      }
      onClose={onClose}
      footer={
        step === 1 ? (
          <>
            <button type="button" onClick={onClose} className={BTN_SECONDARY}>
              Отмена
            </button>
            <button
              type="button"
              disabled={!name.trim()}
              onClick={() => {
                setError(null);
                setStep(2);
              }}
              className={BTN_PRIMARY}
            >
              Дальше <ArrowRight className="h-4 w-4" />
            </button>
          </>
        ) : (
          <>
            {initialStep === 1 && (
              <button
                type="button"
                onClick={() => setStep(1)}
                className={`${BTN_SECONDARY} mr-auto`}
              >
                <ArrowLeft className="h-4 w-4" /> Назад
              </button>
            )}
            <button type="button" onClick={onClose} className={BTN_SECONDARY}>
              Отмена
            </button>
            <button type="button" onClick={handleFinish} className={BTN_PRIMARY}>
              {/* Only a profile OrcaSlicer knows is checked after this button. */}
              {route === 'manual'
                ? 'Сохранить без связи'
                : route === 'orca' && initialDraft?.connectionRef
                  ? 'Проверить подключение'
                  : initialDraft
                    ? 'Сохранить'
                    : 'Добавить принтер'}
              <ArrowRight className="h-4 w-4" />
            </button>
          </>
        )
      }
    >
      {step === 1 ? (
        <>
          <div className="space-y-1.5">
            <label className="block text-xs font-medium text-slate-300">
              Название принтера <span className="text-purple-300">*</span>
            </label>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Например, Voron 2.4 350"
              autoFocus
              className={INPUT_CLS}
            />
          </div>

          <div className="space-y-1.5">
            <label className="block text-xs font-medium text-slate-300">
              Модель
            </label>
            <select
              value={modelName}
              onChange={(e) => handleModelChange(e.target.value)}
              className={SELECT_CLS}
            >
              <option value="">Другая / самосборный</option>
              {KNOWN_MODELS.map((m) => (
                <option key={m.name} value={m.name}>
                  {m.name}
                </option>
              ))}
            </select>
            <p className="text-xs text-slate-400">
              Можно настроить любой принтер, даже если его ещё нет в каталоге.
            </p>
          </div>

          <div className="flex items-start gap-2.5 rounded-xl border border-white/10 bg-white/[0.04] px-3.5 py-3 text-xs text-slate-300">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-purple-300" />
            <span>
              Профиль сопла и физический принтер сохраняются отдельно. Другой профиль того же устройства можно привязать позже.
            </span>
          </div>
        </>
      ) : (
        <>
          <div className="space-y-1.5">
            <label className="block text-xs font-medium text-slate-300">
              Система подключения
            </label>
            <select
              value={connection}
              onChange={(e) =>
                handleConnectionChange(e.target.value as OnboardingConnectionId)
              }
              className={SELECT_CLS}
            >
              {CONNECTION_OPTIONS.map((opt) => (
                <option key={opt.id} value={opt.id}>
                  {opt.label}
                </option>
              ))}
            </select>
            <p className="text-xs text-slate-400">
              Зависит от прошивки и способа связи, а не только от названия модели.
            </p>
          </div>

          <div className="space-y-2">
            <p className="text-xs font-medium text-slate-300">Как подключить?</p>
            <div className="space-y-2">
              {connMeta.routes.map((r) => {
                const selected = route === r;
                return (
                  <button
                    key={r}
                    type="button"
                    onClick={() => setRoute(r)}
                    className={`flex w-full items-start gap-3 rounded-xl border p-3.5 text-left transition ${
                      selected
                        ? 'border-purple-400 bg-purple-500/15'
                        : 'border-white/15 bg-white/[0.03] hover:border-white/25'
                    }`}
                  >
                    <span
                      className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border ${
                        selected
                          ? 'border-purple-300 bg-purple-500'
                          : 'border-slate-500'
                      }`}
                    >
                      {selected && (
                        <span className="h-1.5 w-1.5 rounded-full bg-white" />
                      )}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block text-sm font-semibold text-white">
                        {routeTitle(r)}
                      </span>
                      <span className="mt-0.5 block text-xs leading-relaxed text-slate-300">
                        {routeDescriptions[r]}
                      </span>
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          {route !== 'manual' && route !== 'native' && (
            <div className="space-y-1.5">
              <label className="block text-xs font-medium text-slate-300">
                Адрес принтера <span className="text-purple-300">*</span>
              </label>
              <input
                type="text"
                value={endpoint}
                onChange={(e) => setEndpoint(e.target.value)}
                placeholder={connMeta.placeholder}
                className={INPUT_CLS}
              />
            </div>
          )}
        </>
      )}
      {error && (
        <p role="alert" className="rounded-xl bg-rose-500/15 px-3.5 py-2.5 text-xs text-rose-200">
          {error}
        </p>
      )}
    </PrototypeDialogShell>
  );
}

/** 5. "Система подачи" modal (`jy` in prototype) */
export function FeedTopologyModal({
  draft,
  onApply,
  onClose,
}: {
  draft: WizardPrinterDraft;
  onApply: (next: {
    feedKind: OnboardingFeedKind;
    slotCount: number;
    hasExternalSlot: boolean;
  }) => void;
  onClose: () => void;
}) {
  const connMeta = connectionMetaFor(draft.connection);
  const allowedFeeds: OnboardingFeedKind[] = Array.from(
    new Set(['single', ...connMeta.feeds, 'qidi_box', 'multi_tool', 'other_mmu'] as OnboardingFeedKind[]),
  );

  const [feedKind, setFeedKind] = useState<OnboardingFeedKind>(
    draft.feedConfigured ? draft.feedKind : connMeta.defaultFeed,
  );
  const [slotCount, setSlotCount] = useState<number>(
    draft.feedConfigured ? draft.slotCount : FEED_KIND_META[connMeta.defaultFeed].defaultSlots,
  );
  const [hasExternal, setHasExternal] = useState<boolean>(
    draft.feedConfigured
      ? draft.hasExternalSlot
      : FEED_KIND_META[connMeta.defaultFeed].supportsExternal,
  );

  const meta = FEED_KIND_META[feedKind];
  const assignedCount = draft.slots.filter((s) => s.spoolId != null).length;
  const wouldShrinkAssigned =
    assignedCount > 0 &&
    (feedKind !== draft.feedKind ||
      (meta.supportsCount && slotCount < draft.slotCount));

  const selectFeed = (kind: OnboardingFeedKind) => {
    setFeedKind(kind);
    const nextMeta = FEED_KIND_META[kind];
    setSlotCount(nextMeta.defaultSlots);
    setHasExternal(nextMeta.supportsExternal);
  };

  return (
    <PrototypeDialogShell
      kicker={draft.name}
      title="Система подачи"
      subtitle="Выберите, как пластик подаётся в экструдер. Количество слотов можно изменить в любой момент."
      onClose={onClose}
      footer={
        <>
          <button type="button" onClick={onClose} className={BTN_SECONDARY}>
            Отмена
          </button>
          <button
            type="button"
            onClick={() => {
              onApply({
                feedKind,
                slotCount: meta.supportsCount ? Math.max(1, Math.min(32, slotCount)) : 1,
                hasExternalSlot: meta.supportsExternal ? hasExternal : false,
              });
              onClose();
            }}
            className={BTN_PRIMARY}
          >
            {wouldShrinkAssigned ? 'Применить и обновить слоты' : 'Применить'}
          </button>
        </>
      }
    >
      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
        {allowedFeeds.map((kind) => {
          const item = FEED_KIND_META[kind];
          const active = feedKind === kind;
          return (
            <button
              key={kind}
              type="button"
              onClick={() => selectFeed(kind)}
              className={`flex flex-col gap-1 rounded-xl border p-3.5 text-left transition ${
                active
                  ? 'border-purple-400 bg-purple-500/15 shadow-md shadow-purple-500/10'
                  : 'border-white/15 bg-white/[0.03] hover:border-white/25'
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-sm font-bold text-white">{item.title}</span>
                {active && <Check className="h-4 w-4 text-purple-300" />}
              </div>
              <span className="text-xs leading-snug text-slate-300">
                {item.subtitle}
              </span>
            </button>
          );
        })}
      </div>

      {meta.supportsCount && (
        <div className="space-y-1.5">
          <label className="block text-xs font-medium text-slate-300">
            {meta.countLabel}
          </label>
          <input
            type="number"
            min={1}
            max={32}
            value={slotCount}
            onChange={(e) => setSlotCount(Number(e.target.value) || 1)}
            className={INPUT_CLS}
          />
        </div>
      )}

      {meta.supportsExternal && (
        <label className="flex cursor-pointer items-center gap-2.5 rounded-xl border border-white/10 bg-white/[0.03] px-3.5 py-3 text-sm text-slate-200">
          <input
            type="checkbox"
            checked={hasExternal}
            onChange={(e) => setHasExternal(e.target.checked)}
            className="h-4 w-4 rounded border-white/30 bg-white/10 accent-purple-500"
          />
          <span>{meta.externalLabel}</span>
        </label>
      )}

      {feedKind === 'qidi_box' && (
        <div className="flex items-start gap-2.5 rounded-xl border border-amber-400/25 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-100">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" />
          <span>
            QIDI не передаёт состав слотов автоматически — укажите количество позиций вручную, чтобы назначать катушки.
          </span>
        </div>
      )}

      {wouldShrinkAssigned && (
        <div className="flex items-start gap-2.5 rounded-xl border border-amber-400/30 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-100">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" />
          <span>
            При уменьшении числа позиций катушки из удалённых слотов останутся на вашей полке в «Моих филаментах».
          </span>
        </div>
      )}
    </PrototypeDialogShell>
  );
}

/** 6. "Учёт через Moonraker" / "Источник расхода" modal (`Qy` + `accounting` in prototype) */
export function ConsumptionSetupModal({
  draft,
  onIssueKey,
  onConfirmAccounting,
  onClose,
}: {
  draft: WizardPrinterDraft;
  onIssueKey?: () => Promise<string | null>;
  onConfirmAccounting: (apiKey?: string | null) => void;
  onClose: () => void;
}) {
  const isMoonraker =
    draft.connection === 'moonraker' && draft.route !== 'manual';
  const [apiKey, setApiKey] = useState<string | null>(draft.issuedApiKey ?? null);
  const [issuing, setIssuing] = useState(false);
  const [appliedCheck, setAppliedCheck] = useState(draft.accountingVerified);

  const handleGenerateKey = async () => {
    setIssuing(true);
    try {
      if (onIssueKey) {
        const realKey = await onIssueKey();
        if (realKey) {
          setApiKey(realKey);
          return;
        }
      }
      toast.error('Не удалось выпустить API-ключ. Сохраните принтер и попробуйте ещё раз.');
    } finally {
      setIssuing(false);
    }
  };

  const baseUrl =
    typeof window !== 'undefined'
      ? `${window.location.origin}/api/v1/spool_compat`
      : 'https://filamenthub.ru/api/v1/spool_compat';

  const moonrakerSnippet = apiKey
    ? `[spoolman]\nserver: ${baseUrl}/${apiKey}\nsync_rate: 5\n\n# В секции [mmu] файла mmu_parameters.cfg / mmu.cfg:\nspoolman_support: pull\nt_macro_color: gatemap`
    : '# Сначала нажмите «Получить ключ» выше';

  if (!isMoonraker) {
    return (
      <PrototypeDialogShell
        kicker={draft.name}
        title="Источник расхода"
        onClose={onClose}
        footer={
          <button
            type="button"
            onClick={() => {
              onConfirmAccounting();
              onClose();
            }}
            className={BTN_PRIMARY}
          >
            Понятно
          </button>
        }
      >
        <div className="space-y-3 text-sm leading-relaxed text-slate-300">
          {draft.route === 'manual' ? (
            <p>
              Выбран ручной учёт: вы сможете списывать граммы в «Моих филаментах» после печати или подключить автоматический источник позже в настройках принтера.
            </p>
          ) : (
            <>
              <div className="rounded-xl border border-emerald-400/25 bg-emerald-500/10 px-4 py-3 text-xs text-emerald-100">
                Этот источник передаёт события расхода для принтера. Все профили сопел используют один общий учёт без двойного списания.
              </div>
              <p>
                Назначения физических катушек в слотах связывают расход принтера с конкретной катушкой на вашей полке.
              </p>
            </>
          )}
        </div>
      </PrototypeDialogShell>
    );
  }

  return (
    <PrototypeDialogShell
      kicker="Happy Hare · один раз для принтера"
      title="Учёт через Moonraker"
      subtitle="Один источник списания — Moonraker. Дополнительное списание через плагин для этого принтера выключено."
      onClose={onClose}
      footer={
        <>
          <span className="mr-auto text-xs text-slate-400">
            Изменения можно завершить позже
          </span>
          <button type="button" onClick={onClose} className={BTN_SECONDARY}>
            Отмена
          </button>
          <button
            type="button"
            onClick={() => {
              onConfirmAccounting(apiKey);
              onClose();
            }}
            className={BTN_PRIMARY}
          >
            Сохранить и закрыть
          </button>
        </>
      }
    >
      <div className="space-y-4">
        {/* Step 1 */}
        <div className="rounded-xl border border-white/10 bg-white/[0.03] p-4 space-y-2.5">
          <div className="flex items-center gap-2.5">
            <span className="flex h-6 w-6 items-center justify-center rounded-full bg-purple-600 text-xs font-bold text-white">
              1
            </span>
            <p className="text-sm font-bold text-white">
              Получите ключ для этого принтера
            </p>
          </div>
          <p className="text-xs text-slate-300">
            Ключ связывает учёт Moonraker и Happy Hare с вашим профилем FilamentHub.
          </p>
          <button
            type="button"
            disabled={issuing}
            onClick={() => void handleGenerateKey()}
            className={apiKey ? BTN_SECONDARY : BTN_PRIMARY}
          >
            {issuing ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <KeyRound className="h-4 w-4" />
            )}
            {apiKey ? 'Ключ готов (выпустить заново)' : 'Получить ключ'}
          </button>
        </div>

        {/* Step 2 */}
        <div className="rounded-xl border border-white/10 bg-white/[0.03] p-4 space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2.5">
              <span className="flex h-6 w-6 items-center justify-center rounded-full bg-purple-600 text-xs font-bold text-white">
                2
              </span>
              <p className="text-sm font-bold text-white">
                Внесите настройки на принтере
              </p>
            </div>
            {apiKey && (
              <button
                type="button"
                onClick={() => {
                  void navigator.clipboard?.writeText(moonrakerSnippet);
                  toast.success('Настройки скопированы в буфер обмена');
                }}
                className="inline-flex items-center gap-1.5 rounded-lg border border-white/15 bg-white/5 px-2.5 py-1 text-xs font-medium text-purple-200 hover:bg-white/10"
              >
                <Copy className="h-3.5 w-3.5" /> Скопировать настройки
              </button>
            )}
          </div>
          <p className="text-xs text-slate-300">
            Добавьте блок в `moonraker.conf` и параметры в секцию `[mmu]` Happy Hare.
          </p>
          <pre className="overflow-x-auto rounded-xl border border-white/10 bg-[#10131b] p-3 text-xs leading-relaxed text-purple-100">
            {moonrakerSnippet}
          </pre>
        </div>

        {/* Step 3 */}
        <div className="rounded-xl border border-white/10 bg-white/[0.03] p-4 space-y-2.5">
          <div className="flex items-center gap-2.5">
            <span className="flex h-6 w-6 items-center justify-center rounded-full bg-purple-600 text-xs font-bold text-white">
              3
            </span>
            <p className="text-sm font-bold text-white">Проверьте связь учёта</p>
          </div>
          <label className="flex cursor-pointer items-center gap-2.5 text-xs text-slate-200">
            <input
              type="checkbox"
              checked={appliedCheck}
              onChange={(e) => setAppliedCheck(e.target.checked)}
              className="h-4 w-4 rounded border-white/30 bg-white/10 accent-purple-500"
            />
            <span>Настройки внесены, Moonraker перезапущен</span>
          </label>
          {appliedCheck && (
            <p className="text-xs text-emerald-300">
              ✓ Отмечено готовым — при первом обращении принтера статус обновится автоматически.
            </p>
          )}
        </div>
      </div>
    </PrototypeDialogShell>
  );
}

/** 7. Interactive Orca permission dialog (`Vs` in prototype) for dev-mock / permission prompt testing */
export function OrcaPermissionSimulationModal({
  printerName,
  endpoint,
  index,
  total,
  onDecision,
}: {
  printerName: string;
  endpoint: string;
  index: number;
  total: number;
  onDecision: (outcome: 'granted' | 'denied' | 'timeout' | 'cancelled') => void;
}) {
  return (
    <PrototypeDialogShell
      kicker={`Запрос OrcaSlicer · ${index + 1} из ${total}`}
      title="Разрешить подключение к принтеру?"
      onClose={() => onDecision('cancelled')}
      footer={
        <>
          <button
            type="button"
            onClick={() => onDecision('denied')}
            className={BTN_SECONDARY}
          >
            Отклонить
          </button>
          <button
            type="button"
            onClick={() => onDecision('granted')}
            className={BTN_PRIMARY}
          >
            <ShieldCheck className="h-4 w-4" />
            Разрешить
          </button>
        </>
      }
    >
      <div className="flex flex-col items-center gap-1.5 rounded-xl border border-purple-400/25 bg-purple-500/10 py-5 text-center">
        <ShieldCheck className="h-9 w-9 text-purple-300" />
        <p className="text-base font-bold text-white">{printerName}</p>
        <p className="text-xs text-purple-200/80">{endpoint || 'Локальный адрес'}</p>
      </div>
      <p className="text-sm text-slate-300">
        FilamentHub запрашивает доступ для чтения состояния и настройки подачи пластика.
      </p>
      <div className="flex items-start gap-2.5 rounded-xl border border-white/10 bg-white/[0.04] px-3.5 py-2.5 text-xs text-slate-300">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-purple-300" />
        <span>
          Внутри OrcaSlicer это окно показывает сам слайсер. После подтверждения мастер продолжит проверку без потери введённых данных.
        </span>
      </div>
      <button
        type="button"
        onClick={() => onDecision('timeout')}
        className="text-xs text-purple-300 underline underline-offset-2 hover:text-white"
      >
        Проверить истечение ожидания
      </button>
    </PrototypeDialogShell>
  );
}
export { MODAL_SURFACE };
