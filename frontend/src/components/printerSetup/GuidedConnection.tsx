import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import {
  AlertTriangle,
  Download,
  Info,
  KeyRound,
  Loader2,
  Plug,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';

import type { PhysicalPrinter } from '../../api/client';
import type { PrinterCard } from '../presetSlots/adapters/printerLink';
import { hasEverConnected } from '../../utils/deviceLink';
import { openSitePathInBrowser } from '../../utils/pluginBridge';
import { adapterForConnection } from '../presetSlots/adapters';
import { useBambuLink } from '../presetSlots/adapters/useBambuLink';
import { useLanBridgeLink } from '../presetSlots/adapters/useLanBridgeLink';
import type { LanBridgeRoute } from '../presetSlots/adapters/useLanBridgeLink';
import { useConnectionObserved } from '../presetSlots/useConnectionObserved';
import {
  CONNECTION_GUIDES,
  problemFrom,
  type ConnectionProblem,
} from './connectionGuides';
import {
  savedConnection,
  type CandidateConnectionStatus,
  type WizardPrinterDraft,
} from './onboardingTypes';
import { PrinterLiveConnectionPanel } from './PrinterLiveConnectionPanel';
import { PrinterScreenSketch, StepNumber } from './PrinterScreenSketch';

export const PRIMARY_BUTTON =
  'inline-flex items-center justify-center gap-1.5 rounded-xl bg-purple-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg shadow-purple-600/25 transition hover:bg-purple-500 disabled:opacity-40';
export const SECONDARY_BUTTON =
  'inline-flex items-center justify-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.06] px-4 py-2.5 text-sm font-medium text-white transition hover:bg-white/10 disabled:opacity-40';
export const SMALL_BUTTON =
  'inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-white/[0.07] px-3 py-1.5 text-xs font-medium text-white transition hover:bg-white/10 disabled:opacity-40';
const QUIET_BUTTON =
  'text-xs font-medium text-purple-200 underline-offset-2 transition hover:text-white hover:underline';

export interface GuidedConnectionProps {
  draft: WizardPrinterDraft;
  /** The saved printer behind the card, once there is one. */
  printer: PhysicalPrinter | null;
  /** The page is open inside OrcaSlicer, where the plugin can reach a printer. */
  inOrca: boolean;
  /** The plugin finds and checks printers (`printer-setup-v1`); null until it has said so. */
  pluginReady: boolean | null;
  /** The plugin takes an address typed on the page. */
  typedAddressReady: boolean;
  /**
   * Other printers are being checked right now. OrcaSlicer may ask permission
   * for each, so nothing else starts by itself meanwhile.
   */
  waitForOthers: boolean;
  prepareCard: () => Promise<PrinterCard | null>;
  onAddress: (address: string) => void;
  onAddressLinked: (address: string) => void;
  /** The printer's own data has arrived just now. */
  onObserved: () => void;
  /** The attempt just made linked the printer. */
  onLinked: () => void;
  /** Ask a Klipper printer. */
  onProbe: () => void;
  /** OrcaSlicer wants the person's permission first. */
  onAllow: () => void;
  onRefreshList: () => void;
  onOtherWay: () => void;
  /** Connecting a printer that is already connected: nothing starts by itself. */
  reconnecting: boolean;
}

function ProblemBox({ problem }: { problem: ConnectionProblem }) {
  return (
    <div role="alert" className="flex items-start gap-3 rounded-2xl border border-amber-400/35 bg-amber-500/10 px-4 py-3">
      <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-amber-300" />
      <div className="min-w-0">
        <p className="text-sm font-bold text-white">{problem.title}</p>
        {problem.text && <p className="mt-0.5 text-xs text-amber-100/85">{problem.text}</p>}
      </div>
    </div>
  );
}

interface GuideAction {
  label: string;
  icon: typeof Plug;
  busy?: boolean;
  disabled?: boolean;
  onPress: () => void;
}

/** The steps beside the drawn printer screen, and the one button that acts on them. */
function GuideBody({
  draft,
  problem = null,
  hiddenStep,
  fields = {},
  hints = {},
  action,
  progress = null,
  onOtherWay,
  children,
}: {
  draft: WizardPrinterDraft;
  problem?: ConnectionProblem | null;
  /** A step this printer does not need after all. */
  hiddenStep?: string;
  fields?: StepFields;
  /** What to say at a step instead of its usual hint. */
  hints?: Record<string, string>;
  action: GuideAction;
  /** What is happening right now, said next to the button. */
  progress?: string | null;
  onOtherWay: () => void;
  children?: ReactNode;
}) {
  const { t } = useTranslation();
  const fieldId = useId();
  const guide = CONNECTION_GUIDES[draft.connection];
  const text = `printerWizard.guide.${draft.connection}`;
  // Numbered before anything is left out: the drawn screen carries the same numbers.
  const steps = guide.steps
    .map((step, index) => ({ step, number: index + 1 }))
    .filter(({ step }) => step.id !== hiddenStep);
  const shown = new Set(steps.map(({ number }) => number));
  const ActionIcon = action.icon;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!action.busy && !action.disabled) action.onPress();
  };

  return (
    <>
      {problem && <ProblemBox problem={problem} />}
      <form
        onSubmit={submit}
        className="flex flex-wrap justify-between gap-x-7 gap-y-5 border-t border-white/10 pt-4"
      >
        <div className="min-w-0 flex-[1_1_320px] space-y-4">
          {steps.map(({ step, number }) => {
            const id = `${fieldId}-${step.id}`;
            const field = fields[step.id]?.(id);
            const title = t(`${text}.steps.${step.id}.title`);
            return (
              <div key={step.id} className="flex items-start gap-3">
                <StepNumber value={number} />
                <div className="min-w-0 pt-0.5">
                  {field ? (
                    <label htmlFor={id} className="block text-sm font-bold text-white">{title}</label>
                  ) : (
                    <p className="text-sm font-bold text-white">{title}</p>
                  )}
                  {field && <div className="mt-1.5">{field}</div>}
                  <p className="mt-1 max-w-prose text-xs text-purple-100/80">
                    {hints[step.id] ?? t(`${text}.steps.${step.id}.hint`)}
                  </p>
                </div>
              </div>
            );
          })}
          {children}
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <button type="submit" disabled={action.busy || action.disabled} className={PRIMARY_BUTTON}>
              {action.busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <ActionIcon className="h-4 w-4" />}
              {action.label}
            </button>
            <button type="button" onClick={onOtherWay} className={QUIET_BUTTON}>
              {t('printerWizard.connect.otherWay')}
            </button>
          </div>
          {progress && (
            <p role="status" className="text-xs text-purple-100/85">{progress}</p>
          )}
          <p className="flex max-w-prose items-start gap-2 text-xs text-purple-100/80">
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span>{t(`${text}.note`)}</span>
          </p>
        </div>
        {guide.screen && (
          <PrinterScreenSketch connection={draft.connection} screen={guide.screen} steps={shown} />
        )}
      </form>
    </>
  );
}

const FIELD =
  'w-full max-w-[12rem] rounded-xl border bg-black/20 px-3 py-2 text-sm text-white placeholder-slate-400 focus:outline-none';

/** The address as the printer shows it; it goes to the plugin and nowhere else. */
function AddressField({
  id, draft, missing, onAddress,
}: {
  id: string;
  draft: WizardPrinterDraft;
  /** The person pressed connect with nothing here and nothing known. */
  missing: boolean;
  onAddress: (address: string) => void;
}) {
  const { t } = useTranslation();
  const input = useRef<HTMLInputElement>(null);
  const klipper = draft.connection === 'moonraker';
  useEffect(() => {
    if (missing) input.current?.focus();
  }, [missing]);

  return (
    <>
      <input
        ref={input}
        id={id}
        type="text"
        inputMode={klipper ? 'url' : 'decimal'}
        value={draft.endpoint}
        onChange={(event) => onAddress(event.target.value)}
        placeholder={t(klipper
          ? 'printerWizard.guide.moonraker.placeholder' : 'printerWizard.guide.common.placeholder')}
        autoComplete="off"
        spellCheck={false}
        aria-invalid={missing}
        // Fluidd's address may be a whole URL; the others show four numbers.
        className={`${FIELD} ${klipper ? 'max-w-[18rem]' : ''} ${
          missing ? 'border-amber-300/80' : 'border-white/15 focus:border-purple-400'
        }`}
      />
      {missing && (
        <p role="alert" className="mt-1 text-xs font-medium text-amber-200">
          {t(klipper
            ? 'printerWizard.guide.moonraker.addressMissing' : 'printerWizard.guide.common.addressMissing')}
        </p>
      )}
    </>
  );
}

type StepFields = Record<string, (id: string) => ReactNode>;

/** Whether this step has a field for the address, and what to say when it has not. */
function useAddressStep(
  { draft, typedAddressReady, onAddress }: GuidedConnectionProps,
  known: boolean,
  hintWithoutField: string,
) {
  const { t } = useTranslation();
  const [asked, setAsked] = useState(false);
  const missing = asked && !draft.endpoint.trim();
  const hint = !typedAddressReady ? t(hintWithoutField)
    : known ? t('printerWizard.guide.common.addressKnown') : undefined;
  const fields: StepFields = typedAddressReady ? {
    address: (id) => (
      <AddressField id={id} draft={draft} missing={missing} onAddress={onAddress} />
    ),
  } : {};
  const hints: Record<string, string> = hint ? { address: hint } : {};
  return {
    /** False, and the field says so, when nobody knows where the printer is. */
    ready: () => {
      const enough = !typedAddressReady || known || Boolean(draft.endpoint.trim());
      setAsked(!enough);
      return enough;
    },
    fields,
    hints,
  };
}

function UpdatePlugin({ onOtherWay }: Pick<GuidedConnectionProps, 'onOtherWay'>) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 border-t border-white/10 pt-4">
      <div className="min-w-0 flex-[1_1_320px]">
        <p className="text-sm font-bold text-white">{t('printerWizard.connect.updatePlugin')}</p>
        <p className="mt-0.5 max-w-prose text-xs text-purple-100/80">
          {t('printerWizard.connect.updatePluginHint')}
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <DownloadPluginLink />
        <button type="button" onClick={onOtherWay} className={QUIET_BUTTON}>
          {t('printerWizard.connect.otherWay')}
        </button>
      </div>
    </div>
  );
}

function DownloadPluginLink() {
  const { t } = useTranslation();
  return (
    <a
      href="/download"
      target="_blank"
      rel="noopener noreferrer"
      onClick={(event) => {
        // Inside OrcaSlicer the link opens in the person's own browser.
        if (openSitePathInBrowser('/download')) event.preventDefault();
      }}
      className={SECONDARY_BUTTON}
    >
      <Download className="h-4 w-4" />
      {t('printerWizard.connect.downloadPlugin')}
    </a>
  );
}

/** A Bambu Lab printer: the access code is typed in the plugin's own window. */
function BambuGuide(props: GuidedConnectionProps) {
  const { draft, printer, prepareCard, onObserved, onLinked, onOtherWay } = props;
  const { t } = useTranslation();
  const typed = draft.endpoint.trim();
  const address = useAddressStep(props, false, 'printerWizard.guide.bambu.steps.address.hintWindow');
  const {
    supported, setupProblem, awaitingFirstData, lastObservationAt, freshData, issuing, windowOpen,
    configure,
  } = useBambuLink({
    printer,
    system: printer?.material_systems[0] ?? null,
    prepareCard,
    connectionRef: draft.connectionRef,
    address: typed || undefined,
    onLinked,
  });
  useConnectionObserved(freshData ? lastObservationAt : null, onObserved);

  if (supported === false) return <UpdatePlugin onOtherWay={onOtherWay} />;

  const own = 'printerWizard.guide.bambu.problem';
  const problem: ConnectionProblem | null = !setupProblem || windowOpen ? null
    : setupProblem === 'cancelled' ? {
      title: t(`${own}.cancelled.title`),
      text: t(typed ? `${own}.cancelled.text` : `${own}.cancelled.textNoAddress`),
    } : setupProblem === 'bambuLanAuthRejected' ? {
      title: t(`${own}.codeRejected.title`), text: t(`${own}.codeRejected.text`),
    } : problemFrom(t(`presetSlots.bambu.setupReasons.${setupProblem}`, {
      defaultValue: t('presetSlots.bambu.setupReasons.unknown'),
    }));

  return (
    <GuideBody
      draft={draft}
      problem={problem}
      fields={address.fields}
      hints={address.hints}
      action={{
        icon: KeyRound,
        label: t(!problem ? 'printerWizard.guide.bambu.connect'
          : setupProblem === 'cancelled' ? 'printerWizard.guide.bambu.resume'
            : setupProblem === 'bambuLanAuthRejected' ? 'printerWizard.guide.bambu.codeAgain'
              : 'printerWizard.connect.again'),
        busy: issuing,
        disabled: !supported,
        onPress: () => void configure(),
      }}
      progress={windowOpen ? t('printerWizard.guide.bambu.windowOpen')
        : awaitingFirstData ? t('presetSlots.bambu.awaitingFirstDataDescription') : null}
      onOtherWay={onOtherWay}
    />
  );
}

/** A printer the plugin reads over the local network by its address. */
function LanGuide({ route, ...props }: GuidedConnectionProps & { route: LanBridgeRoute }) {
  const {
    draft, printer, typedAddressReady, prepareCard, onAddressLinked, onObserved, onLinked,
    onOtherWay, reconnecting, waitForOthers,
  } = props;
  const { t } = useTranslation();
  const typed = draft.endpoint.trim();
  const {
    supported, canAct, connector, busy, outcome, choices, secret, setSecret, lastObservationAt,
    freshData, connect,
  } = useLanBridgeLink({
    route,
    printer,
    system: printer?.material_systems[0] ?? null,
    prepareCard,
    // OrcaSlicer has everything it takes: the person need not press anything.
    autoConnect: Boolean(draft.connectionRef) && !reconnecting && !waitForOthers,
    connectionRef: draft.connectionRef,
    address: typed && typed !== draft.linkedAddress ? typed : undefined,
    onAddressLinked,
    onLinked,
    refreshOnOpen: false,
  });
  useConnectionObserved(freshData ? lastObservationAt : null, onObserved);
  const asksAddress = CONNECTION_GUIDES[draft.connection].steps.some((step) => step.input === 'address');
  const addressKnown = Boolean(draft.addressKnown || (connector && hasEverConnected(connector)));
  const address = useAddressStep(props, addressKnown, 'printerWizard.guide.common.addressInOrca');
  const { secret: secretRule } = route;
  // OrcaSlicer may hold the code as well; it is asked for when it does not.
  const asksSecret = Boolean(secretRule)
    && (!addressKnown || (outcome != null && secretRule!.outcomes.has(outcome)));

  if (supported === false) return <UpdatePlugin onOtherWay={onOtherWay} />;

  const problem = outcome && outcome !== 'choose' && !busy
    ? problemFrom(t(`presetSlots.${route.textKey}.result.${outcome}`, {
      defaultValue: t(`presetSlots.${route.textKey}.result.invalid`),
    })) : null;

  return (
    <GuideBody
      draft={draft}
      problem={problem}
      hiddenStep={secretRule && !asksSecret ? 'secret' : undefined}
      fields={{
        ...(asksAddress ? address.fields : {}),
        ...(asksSecret ? {
          // Room for the printer's eight-character code, not the whole row.
          secret: (id: string) => (
            <input
              id={id}
              type="text"
              value={secret}
              onChange={(event) => setSecret(event.target.value)}
              maxLength={secretRule!.maxLength}
              autoComplete="off"
              spellCheck={false}
              className={`${FIELD} border-white/15 font-mono focus:border-purple-400`}
            />
          ),
        } : {}),
      }}
      hints={address.hints}
      action={{
        icon: Plug,
        label: t(busy ? 'printerWizard.connect.connecting'
          : problem ? 'printerWizard.connect.again' : 'printerWizard.connect.connect'),
        busy,
        disabled: !canAct,
        onPress: () => {
          if (asksAddress && typedAddressReady && !address.ready()) return;
          void connect(undefined, (asksSecret && secret.trim()) || undefined);
        },
      }}
      progress={busy ? t('printerWizard.connect.permissionMayAppear') : null}
      onOtherWay={onOtherWay}
    >
      {choices.length > 0 && !busy && (
        <div role="alert" className="rounded-xl border border-purple-300/30 bg-purple-500/10 px-3.5 py-3">
          <p className="text-xs font-medium text-white">{t(`presetSlots.${route.textKey}.choose`)}</p>
          <div className="mt-2 flex flex-wrap gap-2">
            {choices.map((choice) => (
              <button
                key={choice.connectionRef}
                type="button"
                onClick={() => void connect(choice.connectionRef)}
                className={SMALL_BUTTON}
              >
                {choice.label}
              </button>
            ))}
          </div>
        </div>
      )}
    </GuideBody>
  );
}

// What each answer to a Klipper check is called on the screen.
const PROBE_PROBLEMS: Partial<Record<CandidateConnectionStatus, { title: string; text: string }>> = {
  offline: { title: 'offline', text: 'offlineHint' },
  stale: { title: 'stale', text: 'staleHint' },
  link_failed: { title: 'linkFailed', text: 'linkFailedHint' },
  permission: { title: 'permission', text: 'permissionHint' },
  permission_denied: { title: 'denied', text: 'permissionHint' },
  permission_timeout: { title: 'timeout', text: 'permissionHint' },
  permission_cancelled: { title: 'cancelled', text: 'cancelledHint' },
};

/** A Klipper printer: checked through the plugin, which asks for a key itself. */
function KlipperGuide(props: GuidedConnectionProps) {
  const { draft, pluginReady, typedAddressReady, onProbe, onAllow, onRefreshList, onOtherWay } = props;
  const { t } = useTranslation();
  const status = draft.connectionStatus;
  const checking = status === 'checking';
  const address = useAddressStep(
    props, Boolean(draft.connectionRef), 'printerWizard.guide.common.addressInOrca',
  );
  if (pluginReady === false) return <UpdatePlugin onOtherWay={onOtherWay} />;

  const words = PROBE_PROBLEMS[status];
  const canAsk = typedAddressReady || Boolean(draft.connectionRef);
  const ask = {
    icon: Plug, disabled: !pluginReady, onPress: () => { if (address.ready()) onProbe(); },
  };

  return (
    <GuideBody
      draft={draft}
      problem={words ? {
        title: t(`printerWizard.connect.status.${words.title}`),
        text: t(`printerWizard.connect.status.${words.text}`),
      } : null}
      fields={address.fields}
      hints={address.hints}
      action={checking ? { ...ask, busy: true, label: t('printerWizard.connect.connecting') }
        : status === 'stale' || !canAsk
          ? { icon: RefreshCw, onPress: onRefreshList, label: t('printerWizard.connect.refreshList') }
          : status === 'permission' || status === 'permission_denied' || status === 'permission_timeout'
            ? { icon: ShieldCheck, onPress: onAllow, label: t('printerWizard.connect.allowInOrca') }
            : { ...ask, label: t(words ? 'printerWizard.connect.again' : 'printerWizard.connect.connect') }}
      progress={checking ? t('printerWizard.connect.permissionMayAppear') : null}
      onOtherWay={onOtherWay}
    />
  );
}

/** FH Edge and OctoPrint: their own cards show the steps and the one-time code. */
function PanelGuide({
  draft, printer, prepareCard, onObserved, onOtherWay,
}: GuidedConnectionProps) {
  const { t } = useTranslation();
  const [failed, setFailed] = useState(false);
  const started = useRef(false);
  // A card saved as another make has to follow the choice before it gets a code.
  const ready = printer && savedConnection(printer).connection === draft.connection
    ? printer : null;

  // The code belongs to a saved printer, so the card is saved first.
  const prepare = async () => {
    setFailed(false);
    setFailed(!(await prepareCard()));
  };
  useEffect(() => {
    if (ready || started.current) return;
    started.current = true;
    void prepare();
  });

  return (
    <div className="space-y-4 border-t border-white/10 pt-4">
      {ready ? (
        <PrinterLiveConnectionPanel
          printer={ready} route={draft.route} parts="setup" onConnectionObserved={onObserved}
        />
      ) : failed ? (
        <button type="button" onClick={() => void prepare()} className={PRIMARY_BUTTON}>
          <RefreshCw className="h-4 w-4" />
          {t('printerSetup.retry')}
        </button>
      ) : (
        <p role="status" className="flex items-center gap-2 text-sm text-purple-100/85">
          <Loader2 className="h-4 w-4 animate-spin text-purple-300" />
          {t('printerWizard.connect.preparing')}
        </p>
      )}
      <button type="button" onClick={onOtherWay} className={QUIET_BUTTON}>
        {t('printerWizard.connect.otherWay')}
      </button>
    </div>
  );
}

/** The site is open in a browser: only OrcaSlicer's plugin can reach the printer. */
function OpenInOrca({ draft, onOtherWay }: Pick<GuidedConnectionProps, 'draft' | 'onOtherWay'>) {
  const { t } = useTranslation();
  const text = 'printerWizard.guide.browser';
  return (
    <div className="space-y-4 border-t border-white/10 pt-4">
      {['install', 'open', 'connect'].map((step, index) => (
        <div key={step} className="flex items-start gap-3">
          <StepNumber value={index + 1} />
          <div className="min-w-0 pt-0.5">
            <p className="text-sm font-bold text-white">{t(`${text}.steps.${step}.title`)}</p>
            <p className="mt-1 max-w-prose text-xs text-purple-100/80">{t(`${text}.steps.${step}.hint`)}</p>
          </div>
        </div>
      ))}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <DownloadPluginLink />
        <button type="button" onClick={onOtherWay} className={QUIET_BUTTON}>
          {t('printerWizard.connect.otherWay')}
        </button>
      </div>
      {draft.connection === 'moonraker' && (
        <p className="flex max-w-prose items-start gap-2 text-xs text-purple-100/80">
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>{t(`${text}.happyHare`)}</span>
        </p>
      )}
    </div>
  );
}

/** How this printer is connected, step by step, whatever its make and route. */
export function GuidedConnection(props: GuidedConnectionProps) {
  const { draft, inOrca } = props;
  if (draft.route === 'edge' || draft.route === 'native') return <PanelGuide {...props} />;
  if (!inOrca) return <OpenInOrca draft={draft} onOtherWay={props.onOtherWay} />;
  if (draft.connection === 'bambu') return <BambuGuide {...props} />;
  const lanBridge = adapterForConnection(draft.connection)?.lanBridge;
  if (lanBridge) return <LanGuide {...props} route={lanBridge} />;
  return <KlipperGuide {...props} />;
}
