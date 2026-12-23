import { useState } from 'react';
import { useTranslation } from 'react-i18next';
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
  routeTitleKey,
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
  const { t } = useTranslation();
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
            aria-label={t('common.close')}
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
  const { t } = useTranslation();
  const items = [
    {
      icon: Printer,
      title: t('printerWizard.help.profiles.title'),
      desc: t('printerWizard.help.profiles.text'),
    },
    {
      icon: ShieldCheck,
      title: t('printerWizard.help.permission.title'),
      desc: t('printerWizard.help.permission.text'),
    },
    {
      icon: Layers,
      title: t('printerWizard.help.feed.title'),
      desc: t('printerWizard.help.feed.text'),
    },
    {
      icon: Box,
      title: t('printerWizard.help.spool.title'),
      desc: t('printerWizard.help.spool.text'),
    },
  ];

  return (
    <PrototypeDialogShell
      kicker="FILAMENTHUB"
      title={t('printerWizard.help.title')}
      onClose={onClose}
      footer={
        <div className="w-full">
          <button type="button" onClick={onClose} className={BTN_PRIMARY}>
            {t('printerWizard.common.gotIt')}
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
  const { t } = useTranslation();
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
      slots:
        isBambu && draft.slots.length === 0
          ? buildSlotsForFeed('ams', 4, true)
          : draft.slots,
    });
    onClose();
  };

  return (
    <PrototypeDialogShell
      kicker={t('printerWizard.clarify.kicker')}
      title={draft.modelRecognized ? t('printerWizard.clarify.titleEdit') : t('printerWizard.clarify.titleMissing')}
      onClose={onClose}
      footer={
        <>
          <button type="button" onClick={onClose} className={BTN_SECONDARY}>
            {t('common.cancel')}
          </button>
          <button
            type="button"
            disabled={bindTargetId === 'new' && !name.trim()}
            onClick={handleConfirm}
            className={BTN_PRIMARY}
          >
            <Check className="h-4 w-4" />
            {t('printerWizard.clarify.confirm')}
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
                ? t('printerWizard.clarify.addressMissing')
                : t('printerWizard.common.addressKnown'))}
          </p>
        </div>
      </div>

      {!draft.modelRecognized && (
        <div className="flex items-start gap-2.5 rounded-xl border border-purple-400/25 bg-purple-500/10 px-3.5 py-2.5 text-xs text-purple-100">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-purple-300" />
          <span>
            {t('printerWizard.clarify.modelHint')}
          </span>
        </div>
      )}

      {existingPrinters.length > 0 && (
        <div className="space-y-1.5">
          <label className="block text-xs font-medium text-slate-300">
            {t('printerWizard.clarify.bindLabel')}
          </label>
          <select
            value={bindTargetId}
            onChange={(e) => setBindTargetId(e.target.value)}
            className={SELECT_CLS}
          >
            <option value="new">{t('printerWizard.clarify.bindNew')}</option>
            {existingPrinters.map((p) => (
              <option key={p.id} value={String(p.id)}>
                {t('printerWizard.clarify.bindTo', { name: p.name })}
              </option>
            ))}
          </select>
        </div>
      )}

      {bindTargetId === 'new' && (
        <>
          <div className="space-y-1.5">
            <label className="block text-xs font-medium text-slate-300">
              {t('printerSetup.name')} <span className="text-purple-300">*</span>
            </label>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              className={INPUT_CLS}
              placeholder={t('printerWizard.common.namePlaceholder')}
            />
          </div>

          <div className="space-y-1.5">
            <label className="block text-xs font-medium text-slate-300">
              {t('printerWizard.common.model')}
            </label>
            <select
              value={modelName}
              onChange={(e) => handleModelChange(e.target.value)}
              className={SELECT_CLS}
            >
              <option value="">{t('printerWizard.common.otherModel')}</option>
              {KNOWN_MODELS.map((m) => (
                <option key={m.name} value={m.name}>
                  {m.name}
                </option>
              ))}
            </select>
          </div>

          <div className="space-y-1.5">
            <label className="block text-xs font-medium text-slate-300">
              {t('printerWizard.clarify.firmwareLabel')}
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
                {t('printerWizard.clarify.addressLabel')}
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
  const { t } = useTranslation();
  return (
    <PrototypeDialogShell
      kicker="ORCASLICER"
      title={t('printerWizard.profiles.title', { name: printerName })}
      subtitle={t('printerWizard.profiles.subtitle')}
      onClose={onClose}
      footer={
        <button type="button" onClick={onClose} className={BTN_PRIMARY}>
          {t('common.close')}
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
                <p className="text-xs text-slate-400">{t('printerWizard.common.sourceOrca')}</p>
              </div>
            </div>
            {nozzles[idx] && (
              <span className="rounded-full border border-purple-400/30 bg-purple-500/15 px-2.5 py-0.5 text-xs font-medium text-purple-200">
                {t('printerWizard.common.nozzleMm', { value: nozzles[idx] })}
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
  const { t } = useTranslation();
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
  // A printer the plugin found needs none, and one already connected this way
  // keeps its own: the address stays on the computer.
  const connectedThisWay = initialDraft?.connectionStatus === 'ready'
    && initialDraft.route === route && initialDraft.connection === connection;
  const addressRequired = !connectedThisWay && draftNeedsAddress({
    route, connection, endpoint: '', connectionRef: initialDraft?.connectionRef,
  });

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
      setError('printerWizard.manual.errorName');
      setStep(1);
      return;
    }
    if (addressRequired && !endpoint.trim()) {
      setError('printerWizard.manual.errorAddress');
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
                : 'idle',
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
          feedSource: 'none',
          feedKind,
          slotCount,
          hasExternalSlot: hasExternal,
          activeFeedPath: 'system',
          slots:
            isBambu && route !== 'manual'
              ? buildSlotsForFeed('ams', 4, true)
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
          accountingVerified: route === 'manual',
        };

    onSubmit(result);
    onClose();
  };

  const routeDescriptions: Record<OnboardingRouteId, string> = {
    orca: t('printerWizard.routeHints.orca'),
    edge: t('printerWizard.routeHints.edge'),
    native: t('printerWizard.routeHints.native'),
    manual: t('printerWizard.routeHints.manual'),
  };

  return (
    <PrototypeDialogShell
      kicker={t('printerWizard.manual.step', { step, total: 2 })}
      title={titleOverride ?? (initialDraft ? t('printerWizard.manual.titleEdit') : t('printerWizard.manual.titleNew'))}
      subtitle={
        step === 1
          ? t('printerWizard.manual.subtitleStep1')
          : t('printerWizard.manual.subtitleStep2')
      }
      onClose={onClose}
      footer={
        step === 1 ? (
          <>
            <button type="button" onClick={onClose} className={BTN_SECONDARY}>
              {t('common.cancel')}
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
              {t('printerWizard.manual.next')} <ArrowRight className="h-4 w-4" />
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
                <ArrowLeft className="h-4 w-4" /> {t('printerSetup.back')}
              </button>
            )}
            <button type="button" onClick={onClose} className={BTN_SECONDARY}>
              {t('common.cancel')}
            </button>
            <button type="button" onClick={handleFinish} className={BTN_PRIMARY}>
              {/* Only a profile OrcaSlicer knows is checked after this button. */}
              {route === 'manual'
                ? t('printerWizard.manual.saveWithoutConnection')
                : route === 'orca' && initialDraft?.connectionRef
                  ? t('printerSetup.checkKnown')
                  : initialDraft
                    ? t('common.save')
                    : t('printerSetup.save')}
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
              {t('printerSetup.name')} <span className="text-purple-300">*</span>
            </label>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={t('printerWizard.common.namePlaceholder')}
              autoFocus
              className={INPUT_CLS}
            />
          </div>

          <div className="space-y-1.5">
            <label className="block text-xs font-medium text-slate-300">
              {t('printerWizard.common.model')}
            </label>
            <select
              value={modelName}
              onChange={(e) => handleModelChange(e.target.value)}
              className={SELECT_CLS}
            >
              <option value="">{t('printerWizard.common.otherModel')}</option>
              {KNOWN_MODELS.map((m) => (
                <option key={m.name} value={m.name}>
                  {m.name}
                </option>
              ))}
            </select>
            <p className="text-xs text-slate-400">
              {t('printerWizard.manual.anyPrinterHint')}
            </p>
          </div>

          <div className="flex items-start gap-2.5 rounded-xl border border-white/10 bg-white/[0.04] px-3.5 py-3 text-xs text-slate-300">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-purple-300" />
            <span>
              {t('printerWizard.manual.profileHint')}
            </span>
          </div>
        </>
      ) : (
        <>
          <div className="space-y-1.5">
            <label className="block text-xs font-medium text-slate-300">
              {t('printerWizard.manual.connectionLabel')}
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
              {t('printerWizard.manual.connectionHint')}
            </p>
          </div>

          <div className="space-y-2">
            <p className="text-xs font-medium text-slate-300">{t('printerWizard.manual.routeLabel')}</p>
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
                        {t(routeTitleKey(r))}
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
                {t('printerWizard.manual.addressLabel')}
                {addressRequired && <span className="text-purple-300"> *</span>}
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
          {t(error)}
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
  const { t } = useTranslation();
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
      title={t('printerWizard.topology.title')}
      subtitle={t('printerWizard.topology.subtitle')}
      onClose={onClose}
      footer={
        <>
          <button type="button" onClick={onClose} className={BTN_SECONDARY}>
            {t('common.cancel')}
          </button>
          <button
            type="button"
            onClick={() => {
              onApply({
                feedKind,
                slotCount: meta.supportsCount ? Math.max(1, Math.min(32, slotCount)) : meta.defaultSlots,
                hasExternalSlot: meta.supportsExternal ? hasExternal : false,
              });
              onClose();
            }}
            className={BTN_PRIMARY}
          >
            {wouldShrinkAssigned ? t('printerWizard.topology.applyAndUpdate') : t('printerWizard.topology.apply')}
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
                <span className="text-sm font-bold text-white">{t(item.titleKey)}</span>
                {active && <Check className="h-4 w-4 text-purple-300" />}
              </div>
              <span className="text-xs leading-snug text-slate-300">
                {t(item.subtitleKey)}
              </span>
            </button>
          );
        })}
      </div>

      {meta.supportsCount && (
        <div className="space-y-1.5">
          <label className="block text-xs font-medium text-slate-300">
            {t(meta.countLabelKey)}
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
          <span>{t(meta.externalLabelKey)}</span>
        </label>
      )}

      {feedKind === 'qidi_box' && (
        <div className="flex items-start gap-2.5 rounded-xl border border-amber-400/25 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-100">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" />
          <span>
            {t('printerWizard.topology.qidiHint')}
          </span>
        </div>
      )}

      {wouldShrinkAssigned && (
        <div className="flex items-start gap-2.5 rounded-xl border border-amber-400/30 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-100">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" />
          <span>
            {t('printerWizard.topology.shrinkHint')}
          </span>
        </div>
      )}
    </PrototypeDialogShell>
  );
}

/** 6. "Учёт через Moonraker" / "Источник расхода" modal (`Qy` + `accounting` in prototype) */
export function ConsumptionSetupModal({
  draft,
  usageNotCounted = false,
  onIssueKey,
  onConfirmAccounting,
  onClose,
}: {
  draft: WizardPrinterDraft;
  /** The printer is read but reports no filament used: nothing is charged by itself. */
  usageNotCounted?: boolean;
  onIssueKey?: () => Promise<string | null>;
  onConfirmAccounting: (apiKey?: string | null) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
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
      toast.error(t('printerWizard.consumption.issueFailed'));
    } finally {
      setIssuing(false);
    }
  };

  const baseUrl =
    typeof window !== 'undefined'
      ? `${window.location.origin}/api/v1/spool_compat`
      : 'https://filamenthub.ru/api/v1/spool_compat';

  const moonrakerSnippet = apiKey
    ? `[spoolman]\nserver: ${baseUrl}/${apiKey}\nsync_rate: 5\n\n# ${t('printerWizard.consumption.snippetMmuComment')}\nspoolman_support: pull\nt_macro_color: gatemap`
    : `# ${t('printerWizard.consumption.snippetPlaceholder')}`;

  if (!isMoonraker) {
    return (
      <PrototypeDialogShell
        kicker={draft.name}
        title={t('printerWizard.consumption.sourceTitle')}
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
            {t('printerWizard.common.gotIt')}
          </button>
        }
      >
        <div className="space-y-3 text-sm leading-relaxed text-slate-300">
          {draft.route === 'manual' ? (
            <p>
              {t('printerWizard.consumption.manualText')}
            </p>
          ) : usageNotCounted ? (
            <div className="rounded-xl border border-amber-400/30 bg-amber-500/10 px-4 py-3 text-xs text-amber-100">
              {t('printerSetup.usageNotCounted')}
            </div>
          ) : (
            <>
              <div className="rounded-xl border border-emerald-400/25 bg-emerald-500/10 px-4 py-3 text-xs text-emerald-100">
                {t('printerWizard.consumption.sourceText')}
              </div>
              <p>
                {t('printerWizard.consumption.assignmentsText')}
              </p>
            </>
          )}
        </div>
      </PrototypeDialogShell>
    );
  }

  return (
    <PrototypeDialogShell
      kicker={t('printerWizard.consumption.moonrakerKicker')}
      title={t('printerWizard.consumption.moonrakerTitle')}
      subtitle={t('printerWizard.consumption.moonrakerSubtitle')}
      onClose={onClose}
      footer={
        <>
          <span className="mr-auto text-xs text-slate-400">
            {t('printerWizard.consumption.finishLater')}
          </span>
          <button type="button" onClick={onClose} className={BTN_SECONDARY}>
            {t('common.cancel')}
          </button>
          <button
            type="button"
            onClick={() => {
              onConfirmAccounting(apiKey);
              onClose();
            }}
            className={BTN_PRIMARY}
          >
            {t('printerWizard.consumption.saveAndClose')}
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
              {t('printerWizard.consumption.step1Title')}
            </p>
          </div>
          <p className="text-xs text-slate-300">
            {t('printerWizard.consumption.step1Hint')}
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
            {apiKey ? t('printerWizard.consumption.keyReady') : t('printerWizard.common.getKey')}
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
                {t('printerWizard.consumption.step2Title')}
              </p>
            </div>
            {apiKey && (
              <button
                type="button"
                onClick={() => {
                  void navigator.clipboard?.writeText(moonrakerSnippet);
                  toast.success(t('printerWizard.consumption.copied'));
                }}
                className="inline-flex items-center gap-1.5 rounded-lg border border-white/15 bg-white/5 px-2.5 py-1 text-xs font-medium text-purple-200 hover:bg-white/10"
              >
                <Copy className="h-3.5 w-3.5" /> {t('printerWizard.consumption.copy')}
              </button>
            )}
          </div>
          <p className="text-xs text-slate-300">
            {t('printerWizard.consumption.step2Hint')}
          </p>
          <pre className="overflow-x-auto rounded-xl border border-white/10 bg-[#10131b] p-3 text-xs leading-relaxed text-purple-100">
            {moonrakerSnippet}
          </pre>
          {apiKey && (
            <p className="text-xs text-amber-200/80">
              {t('presetSlots.happyHare.guide.pullWhy')}
            </p>
          )}
        </div>

        {/* Step 3 */}
        <div className="rounded-xl border border-white/10 bg-white/[0.03] p-4 space-y-2.5">
          <div className="flex items-center gap-2.5">
            <span className="flex h-6 w-6 items-center justify-center rounded-full bg-purple-600 text-xs font-bold text-white">
              3
            </span>
            <p className="text-sm font-bold text-white">{t('printerWizard.consumption.step3Title')}</p>
          </div>
          <label className="flex cursor-pointer items-center gap-2.5 text-xs text-slate-200">
            <input
              type="checkbox"
              checked={appliedCheck}
              onChange={(e) => setAppliedCheck(e.target.checked)}
              className="h-4 w-4 rounded border-white/30 bg-white/10 accent-purple-500"
            />
            <span>{t('printerWizard.consumption.appliedLabel')}</span>
          </label>
          {appliedCheck && (
            <p className="text-xs text-emerald-300">
              {t('printerWizard.consumption.appliedHint')}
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
  const { t } = useTranslation();
  return (
    <PrototypeDialogShell
      kicker={t('printerWizard.permission.kicker', { index: index + 1, total })}
      title={t('printerWizard.permission.title')}
      onClose={() => onDecision('cancelled')}
      footer={
        <>
          <button
            type="button"
            onClick={() => onDecision('denied')}
            className={BTN_SECONDARY}
          >
            {t('printerWizard.permission.deny')}
          </button>
          <button
            type="button"
            onClick={() => onDecision('granted')}
            className={BTN_PRIMARY}
          >
            <ShieldCheck className="h-4 w-4" />
            {t('printerWizard.permission.allow')}
          </button>
        </>
      }
    >
      <div className="flex flex-col items-center gap-1.5 rounded-xl border border-purple-400/25 bg-purple-500/10 py-5 text-center">
        <ShieldCheck className="h-9 w-9 text-purple-300" />
        <p className="text-base font-bold text-white">{printerName}</p>
        <p className="text-xs text-purple-200/80">{endpoint || t('printerWizard.permission.localAddress')}</p>
      </div>
      <p className="text-sm text-slate-300">
        {t('printerWizard.permission.text')}
      </p>
      <div className="flex items-start gap-2.5 rounded-xl border border-white/10 bg-white/[0.04] px-3.5 py-2.5 text-xs text-slate-300">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-purple-300" />
        <span>
          {t('printerWizard.permission.hint')}
        </span>
      </div>
      <button
        type="button"
        onClick={() => onDecision('timeout')}
        className="text-xs text-purple-300 underline underline-offset-2 hover:text-white"
      >
        {t('printerWizard.permission.simulateTimeout')}
      </button>
    </PrototypeDialogShell>
  );
}
export { MODAL_SURFACE };
