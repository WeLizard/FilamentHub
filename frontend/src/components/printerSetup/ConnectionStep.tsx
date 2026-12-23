import { useState, type ReactNode } from 'react';
import type { TFunction } from 'i18next';
import { useTranslation } from 'react-i18next';
import { ArrowLeft, ArrowRight, Check, Clock, KeyRound, Loader2, PencilLine, Wifi } from 'lucide-react';

import type { MaterialSlot, PhysicalPrinter } from '../../api/client';
import { normalizeColorHex } from '../../utils/colorHex';
import { materialSlotName } from '../../utils/materialSlotComparison';
import { LayeredPrinterIcon } from '../icons/LayeredPrinterIcon';
import type { PrinterCard } from '../presetSlots/adapters/printerLink';
import { CONNECTION_GUIDES } from './connectionGuides';
import {
  GuidedConnection,
  PRIMARY_BUTTON,
  SECONDARY_BUTTON,
  SMALL_BUTTON,
  type GuidedConnectionProps,
} from './GuidedConnection';
import {
  awaitsConnection,
  describeFeed,
  feedIsKnown,
  formatFeedSummary,
  hasReportedSlots,
  type WizardPrinterDraft,
} from './onboardingTypes';

/** "Bambu Lab · through OrcaSlicer"; a connected printer says what it feeds from instead. */
function cardSubtitle(t: TFunction, draft: WizardPrinterDraft): string {
  if (draft.makeUnknown) return t('printerWizard.connect.via.unknown');
  const { brand } = CONNECTION_GUIDES[draft.connection];
  if (draft.connectionStatus !== 'ready' || !feedIsKnown(draft)) {
    return t(`printerWizard.connect.via.${draft.route}`, { brand });
  }
  const feed = formatFeedSummary(t, draft);
  // A feed unit is often called after its maker: "Creality CFS".
  return feed.includes(brand) ? feed : `${brand} · ${feed}`;
}

/** The texts of what connects this printer: its make, or the way round it. */
function guideKey(draft: WizardPrinterDraft, inOrca: boolean): string {
  if (draft.route === 'edge') return 'edge';
  if (draft.route === 'orca' && !inOrca) return 'browser';
  return draft.connection;
}

function PrinterCardHead({ draft, children }: { draft: WizardPrinterDraft; children?: ReactNode }) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex min-w-0 items-center gap-3">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-white/15 bg-white/[0.07] text-purple-200">
          <LayeredPrinterIcon className="h-5 w-5" />
        </div>
        <div className="min-w-0">
          <h4 className="break-words text-base font-bold text-white">{draft.name}</h4>
          <p className="text-xs text-purple-200/75">{cardSubtitle(t, draft)}</p>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-2">{children}</div>
    </div>
  );
}

function ConnectionBadge({ draft }: { draft: WizardPrinterDraft }) {
  const { t } = useTranslation();
  const shape = 'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium';
  if (draft.route === 'manual' && !draft.makeUnknown) {
    return (
      <span className={`${shape} border-white/15 bg-white/[0.06] text-purple-100/85`}>
        <PencilLine className="h-3 w-3" />
        {t('printerSetup.manualTracking')}
      </span>
    );
  }
  if (draft.connectionStatus === 'ready') {
    return (
      <span className={`${shape} border-emerald-400/35 bg-emerald-500/15 text-emerald-200`}>
        <Check className="h-3 w-3" />
        {t('printerWizard.connect.badge.on')}
      </span>
    );
  }
  return (
    <span className={`${shape} border-amber-400/35 bg-amber-500/15 text-amber-200`}>
      {draft.connectionStatus === 'checking'
        ? <Loader2 className="h-3 w-3 animate-spin" /> : <Clock className="h-3 w-3" />}
      {t('printerWizard.connect.badge.off')}
    </span>
  );
}

function ReportedSlot({ slot, provider }: { slot: MaterialSlot; provider: string }) {
  const { t } = useTranslation();
  const seen = slot.observation;
  const empty = seen?.present === false;
  const colors = empty ? [] : (seen?.color_hexes?.length ? seen.color_hexes : [seen?.color_hex])
    .map(normalizeColorHex)
    .filter((color): color is string => color !== null);
  const share = 100 / colors.length;
  return (
    <li className="flex min-w-[110px] max-w-[200px] flex-[1_1_110px] items-center gap-2.5 rounded-xl border border-white/10 bg-black/15 px-3 py-2">
      <span
        aria-hidden="true"
        className={`h-[22px] w-[22px] shrink-0 rounded-full border border-white/35 ${colors.length ? '' : 'border-dashed'}`}
        style={colors.length > 1 ? {
          background: `linear-gradient(90deg, ${colors.map((color, index) => (
            `${color} ${index * share}% ${(index + 1) * share}%`)).join(', ')})`,
        } : { background: colors[0] }}
      />
      <span className="min-w-0">
        <span className="block text-[11px] text-purple-200/75">{materialSlotName(slot, provider, t)}</span>
        <span className="block break-words text-xs font-semibold text-white">
          {empty ? t('presetSlots.gateEmpty')
            : seen?.material_name || seen?.material || t('printerWizard.connect.materialUnknown')}
        </span>
      </span>
    </li>
  );
}

/** What a connected printer has said about itself. */
function ConnectedBody({
  draft, printer, onReconnect, onOtherWay,
}: {
  draft: WizardPrinterDraft;
  printer: PhysicalPrinter | null;
  /** Absent where there is nothing to repeat: OctoPrint is paired from its own side. */
  onReconnect?: () => void;
  onOtherWay: () => void;
}) {
  const { t } = useTranslation();
  const system = printer?.material_systems[0];
  const slots = printer && hasReportedSlots(printer)
    ? system!.slots
      .filter((slot) => slot.active && slot.displayed !== false && slot.observation)
      .sort((left, right) => left.provider_index - right.provider_index)
    : [];
  const named = slots.length > 0 || draft.feedSource === 'auto';
  return (
    <div className="space-y-3 border-t border-white/10 pt-4">
      {named ? (
        <p className="text-sm font-bold text-white">
          {t('printerWizard.connect.reported', { feed: describeFeed(t, draft) })}
        </p>
      ) : (
        <p className="text-sm text-purple-100/90">{t('printerWizard.connect.notReported')}</p>
      )}
      {slots.length > 0 && (
        <ul className="flex flex-wrap gap-2.5">
          {slots.map((slot) => (
            <ReportedSlot key={slot.id} slot={slot} provider={system!.provider} />
          ))}
        </ul>
      )}
      <div className="flex flex-wrap gap-2">
        {onReconnect && (
          <button type="button" onClick={onReconnect} className={SMALL_BUTTON}>
            {t('printerWizard.connect.reconnect')}
          </button>
        )}
        <button type="button" onClick={onOtherWay} className={SMALL_BUTTON}>
          {t('printerWizard.connect.otherWay')}
        </button>
      </div>
    </div>
  );
}

function ManualBody({ onOtherWay }: { onOtherWay: () => void }) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 border-t border-white/10 pt-4">
      <p className="min-w-0 max-w-prose flex-[1_1_320px] text-sm text-purple-100/90">
        {t('printerWizard.connect.manualText')}
      </p>
      <button type="button" onClick={onOtherWay} className={SECONDARY_BUTTON}>
        {t('printerWizard.connect.chooseWay')}
      </button>
    </div>
  );
}

/** A card that came with a name only: how to connect it depends on its make. */
function MakeBody({ recognizing, onAsk }: { recognizing: boolean; onAsk: () => void }) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 border-t border-white/10 pt-4">
      <p role="status" className="flex min-w-0 max-w-prose flex-[1_1_320px] items-center gap-2 text-sm text-purple-100/90">
        {recognizing && <Loader2 className="h-4 w-4 shrink-0 animate-spin text-purple-300" />}
        {t(`printerWizard.connect.${recognizing ? 'recognizing' : 'makeText'}`)}
      </p>
      <button type="button" onClick={onAsk} className={recognizing ? SECONDARY_BUTTON : PRIMARY_BUTTON}>
        {t('printerWizard.connect.chooseMake')}
      </button>
    </div>
  );
}

export interface ConnectionStepProps
  extends Pick<
    GuidedConnectionProps,
    'inOrca' | 'pluginReady' | 'typedAddressReady' | 'waitForOthers' | 'onRefreshList'
  > {
  drafts: WizardPrinterDraft[];
  printerOf: (draft: WizardPrinterDraft) => PhysicalPrinter | null;
  /** The printer the person came here for, when they named one. */
  initialId?: string | null;
  /** The printer is being looked up in OrcaSlicer, which may know its make. */
  recognizing?: boolean;
  /** The cards are being saved before the next step. */
  leaving: boolean;
  onBack?: () => void;
  onNext: () => void;
  prepareCard: (draft: WizardPrinterDraft) => Promise<PrinterCard | null>;
  onAddress: (draft: WizardPrinterDraft, address: string) => void;
  onAddressLinked: (draft: WizardPrinterDraft, address: string) => void;
  onObserved: (draft: WizardPrinterDraft) => void;
  onProbe: (draft: WizardPrinterDraft) => void;
  onAllow: (draft: WizardPrinterDraft) => void;
  onOtherWay: (draft: WizardPrinterDraft) => void;
}

/**
 * Step 2: one printer at a time, with what to find on its screen and one button
 * to press. The next step opens by itself only when everything is connected;
 * until then leaving is called what it is.
 */
export function ConnectionStep({
  drafts, printerOf, initialId = null, recognizing = false, leaving, onBack, onNext, prepareCard, onAddress,
  onAddressLinked, onObserved, onProbe, onAllow, onOtherWay, ...plugin
}: ConnectionStepProps) {
  const { t } = useTranslation();
  // A card the person opened stays open until its printer connects; one opened
  // when it was already connected stays until another is chosen.
  const [chosen, setChosen] = useState<{ id: string; connected: boolean } | null>(() => {
    const draft = drafts.find((item) => item.id === initialId);
    return draft ? { id: draft.id, connected: draft.connectionStatus === 'ready' } : null;
  });
  const [reconnectingId, setReconnectingId] = useState<string | null>(null);

  const wanted = drafts.filter((draft) => draft.route !== 'manual' || draft.makeUnknown);
  const ready = wanted.filter((draft) => draft.connectionStatus === 'ready');
  const allReady = ready.length === wanted.length;
  const several = drafts.length > 1;
  const chosenDraft = drafts.find((draft) => draft.id === chosen?.id
    && (chosen.connected || draft.connectionStatus !== 'ready'));
  const open = chosenDraft ?? drafts.find(awaitsConnection) ?? (several ? undefined : drafts[0]);
  const only = drafts[0];
  const heading = 'printerWizard.connect.heading';

  const title = wanted.length === 0 ? t(`${heading}.manual`)
    : allReady ? t(`${heading}.${several ? 'connectedAll' : 'connected'}`)
      : t(`${heading}.${several ? 'connectAll' : 'connect'}`);
  const subtitle = wanted.length === 0 ? t(`${heading}.manualHint`)
    : allReady
      ? several ? t(`${heading}.connectedAllHint`)
        : t(`${heading}.${feedIsKnown(only) && printerReports(printerOf(only)) ? 'connectedHint' : 'connectedSilentHint'}`)
      : several ? t(`${heading}.connectAllHint`)
        : only.makeUnknown ? t(`${heading}.makeHint`)
          : t(`printerWizard.guide.${guideKey(only, plugin.inOrca)}.subtitle`);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-[11px] font-bold uppercase tracking-wider text-purple-300">
            {t('printerWizard.connect.eyebrow')}
          </p>
          <h3 className="mt-1 text-xl font-bold text-white sm:text-2xl">{title}</h3>
          <p className="mt-1 text-sm text-purple-100/80">{subtitle}</p>
        </div>
        {several && wanted.length > 0 && (
          <span className="inline-flex items-center gap-1.5 rounded-full border border-white/15 bg-white/[0.06] px-3 py-1 text-xs font-semibold text-purple-100/85">
            <Wifi className="h-3.5 w-3.5" />
            {t('printerWizard.connect.onlineCount', { ready: ready.length, total: wanted.length })}
          </span>
        )}
      </div>

      <div className="space-y-3">
        {drafts.map((draft) => {
          const expanded = draft.id === open?.id;
          const connected = draft.connectionStatus === 'ready';
          const reconnecting = reconnectingId === draft.id;
          const show = () => setChosen({ id: draft.id, connected });
          return (
            <article
              key={draft.id}
              className={`rounded-2xl border border-white/15 bg-white/[0.045] ${expanded ? 'space-y-5 p-5' : 'p-4'}`}
            >
              <PrinterCardHead draft={draft}>
                <ConnectionBadge draft={draft} />
                {!expanded && (
                  <button type="button" onClick={show} className={SMALL_BUTTON}>
                    {t(awaitsConnection(draft)
                      ? 'printerWizard.connect.connect' : 'printerSetup.batch.editItem')}
                  </button>
                )}
              </PrinterCardHead>
              {!expanded ? null : draft.makeUnknown ? (
                <MakeBody recognizing={recognizing} onAsk={() => onOtherWay(draft)} />
              ) : draft.route === 'manual' ? (
                <ManualBody onOtherWay={() => onOtherWay(draft)} />
              ) : connected && !reconnecting ? (
                <ConnectedBody
                  draft={draft}
                  printer={printerOf(draft)}
                  onReconnect={draft.route === 'native' ? undefined : () => setReconnectingId(draft.id)}
                  onOtherWay={() => onOtherWay(draft)}
                />
              ) : (
                <GuidedConnection
                  {...plugin}
                  // Another way of connecting is another guide, not the same one changed.
                  key={`${draft.connection}:${draft.route}`}
                  draft={draft}
                  printer={printerOf(draft)}
                  reconnecting={reconnecting}
                  prepareCard={() => prepareCard(draft)}
                  onAddress={(address) => onAddress(draft, address)}
                  onAddressLinked={(address) => onAddressLinked(draft, address)}
                  onObserved={() => onObserved(draft)}
                  onLinked={() => setReconnectingId((id) => (id === draft.id ? null : id))}
                  onProbe={() => {
                    setReconnectingId(null);
                    onProbe(draft);
                  }}
                  onAllow={() => onAllow(draft)}
                  onOtherWay={() => onOtherWay(draft)}
                />
              )}
            </article>
          );
        })}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-white/10 pt-4">
        {onBack ? (
          <button type="button" onClick={onBack} className={SECONDARY_BUTTON}>
            <ArrowLeft className="h-4 w-4" /> {t('printerSetup.back')}
          </button>
        ) : <span />}
        <button
          type="button"
          disabled={leaving}
          onClick={onNext}
          className={allReady ? PRIMARY_BUTTON : SECONDARY_BUTTON}
        >
          {leaving ? t('printerWizard.connect.preparingSlots')
            : allReady ? t('printerWizard.connect.next')
              : t(ready.length > 0 ? 'printerWizard.connect.laterRest' : 'printerWizard.connect.later')}
          <ArrowRight className="h-4 w-4" />
        </button>
      </div>
    </div>
  );
}

function printerReports(printer: PhysicalPrinter | null): boolean {
  return printer != null && hasReportedSlots(printer);
}

/** A printer left without a connection, on the last step: what is missing and where to get it. */
export function UnconnectedPrinterCard({
  draft, inOrca, onConnect,
}: {
  draft: WizardPrinterDraft;
  inOrca: boolean;
  onConnect: () => void;
}) {
  const { t } = useTranslation();
  return (
    <article className="space-y-4 rounded-2xl border border-white/15 bg-white/[0.045] p-5">
      <PrinterCardHead draft={draft}>
        <ConnectionBadge draft={draft} />
      </PrinterCardHead>
      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-white/10 pt-4">
        <p className="min-w-0 max-w-prose flex-[1_1_260px] text-sm text-purple-100/90">
          {t(`printerWizard.guide.${guideKey(draft, inOrca)}.need`)}
        </p>
        <button type="button" onClick={onConnect} className={PRIMARY_BUTTON}>
          <KeyRound className="h-4 w-4" />
          {t('printerWizard.review.connectNow')}
        </button>
      </div>
    </article>
  );
}
