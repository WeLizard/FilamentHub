import type { TFunction } from 'i18next';

import type {
  MaterialSystemCreate,
  PhysicalPrinter,
  PrinterSetupConnection,
  UserSpool,
} from '../../api/client';
import type { Preset, PrinterProfile } from '../../types/api';
import type { PrinterSetupCandidate } from '../../utils/pluginBridge';
import type { CheckedConnection } from './connectionLink';
import { hasEverConnected } from '../../utils/deviceLink';
import { materialSlotOwnLabel } from '../../utils/materialSlotComparison';
import { adapterForConnection, feedAdapterFor } from '../presetSlots/adapters';

export type OnboardingConnectionId =
  | 'bambu'
  | 'moonraker'
  | 'octoprint'
  | 'flashforge'
  | 'creality'
  | 'prusalink'
  | 'anycubic'
  | 'sdcp'
  | 'elegoo_mqtt';

export type OnboardingRouteId = 'orca' | 'edge' | 'native' | 'manual';

export type OnboardingFeedKind =
  | 'single'
  | 'ams'
  | 'happy_hare'
  | 'cfs'
  | 'ace'
  | 'anycubic_built_in'
  | 'qidi_box'
  | 'multi_tool'
  | 'other_mmu';

export type CandidateConnectionStatus =
  | 'idle'
  | 'checking'
  /** The printer answered: a probe through OrcaSlicer, or its own data arriving. */
  | 'ready'
  /** It answered, but the plugin could not take it over: nothing reports to its card. */
  | 'link_failed'
  /** Nothing has asked the printer yet, and this step has no way to ask. */
  | 'unchecked'
  /** OrcaSlicer no longer has this printer in the list it read a while ago. */
  | 'stale'
  | 'permission'
  | 'permission_denied'
  | 'permission_timeout'
  | 'permission_cancelled'
  | 'address'
  | 'manual'
  | 'offline';

export interface WizardSlotDraft {
  slotKey: string;
  providerIndex: number;
  kind: 'slot' | 'external' | 'bypass' | 'tool';
  label: string;
  spoolId: number | null;
  presetId: number | null;
  detectedMaterial?: string | null;
  detectedColorHex?: string | null;
  materialSlotId?: number;
  expectedRevision?: number;
}

export interface WizardPrinterDraft {
  id: string;
  connectionRef?: string;
  existingPrinterId: number | null;
  alreadyAdded: boolean;
  selected: boolean;
  hidden: boolean;
  name: string;
  modelName: string;
  modelRecognized: boolean;
  connection: OnboardingConnectionId;
  route: OnboardingRouteId;
  /**
   * Nobody has said yet what this printer connects by: the card came with a name
   * only. `connection` and `route` mean nothing until the person or OrcaSlicer does.
   */
  makeUnknown?: boolean;
  endpoint: string;
  /** OrcaSlicer holds this printer's address, so the person need not type it. */
  addressKnown?: boolean;
  profiles: string[];
  nozzles: string[];
  printerProfileIds: number[];
  connectionStatus: CandidateConnectionStatus;
  /** The printer answered this check; saving the card links it. */
  checked?: CheckedConnection;
  /** The typed address the plugin has already linked the printer by. */
  linkedAddress?: string;
  printerHostname?: string;
  feedConfigured: boolean;
  /** Who named the feed system: the printer, the person, or nobody yet (an assumption). */
  feedSource: 'auto' | 'manual' | 'none';
  feedKind: OnboardingFeedKind;
  slotCount: number;
  hasExternalSlot: boolean;
  activeFeedPath: 'system' | 'external';
  slots: WizardSlotDraft[];
  accountingMode: 'plugin' | 'moonraker' | 'edge' | 'octoprint' | 'manual';
  accountingVerified: boolean;
  issuedApiKey?: string | null;
  /** Another workshop member's printer: who owns it. */
  sharedOwner?: string | null;
}

/** Whose printer this is, when it is another workshop member's. */
export function sharedOwnerOf(printer: PhysicalPrinter | undefined): string | null {
  return printer?.is_mine === false ? printer.owner_name ?? '' : null;
}

export interface ConnectionOptionMeta {
  id: OnboardingConnectionId;
  label: string;
  routes: OnboardingRouteId[];
  defaultRoute: OnboardingRouteId;
  feeds: OnboardingFeedKind[];
  defaultFeed: OnboardingFeedKind;
  placeholder: string;
}

export const CONNECTION_OPTIONS: ConnectionOptionMeta[] = [
  {
    id: 'bambu',
    label: 'Bambu Lab',
    routes: ['orca', 'edge', 'manual'],
    defaultRoute: 'orca',
    feeds: ['ams', 'single'],
    defaultFeed: 'ams',
    placeholder: '192.168.1.42',
  },
  {
    id: 'moonraker',
    label: 'Klipper / Moonraker',
    routes: ['orca', 'edge', 'manual'],
    defaultRoute: 'orca',
    feeds: ['single', 'happy_hare', 'multi_tool', 'other_mmu'],
    defaultFeed: 'single',
    placeholder: 'http://voron.local:7125',
  },
  {
    id: 'octoprint',
    label: 'OctoPrint',
    routes: ['native', 'manual'],
    defaultRoute: 'native',
    feeds: ['single', 'multi_tool', 'other_mmu'],
    defaultFeed: 'single',
    placeholder: 'http://octopi.local',
  },
  {
    id: 'creality',
    label: 'Creality',
    routes: ['orca', 'edge', 'manual'],
    defaultRoute: 'orca',
    feeds: ['cfs', 'single'],
    defaultFeed: 'cfs',
    placeholder: '192.168.1.50',
  },
  {
    id: 'anycubic',
    label: 'Anycubic',
    routes: ['orca', 'edge', 'manual'],
    defaultRoute: 'orca',
    feeds: ['ace', 'anycubic_built_in', 'single'],
    defaultFeed: 'ace',
    placeholder: '192.168.1.51',
  },
  {
    id: 'flashforge',
    label: 'FlashForge',
    routes: ['orca', 'edge', 'manual'],
    defaultRoute: 'orca',
    feeds: ['single', 'other_mmu'],
    defaultFeed: 'single',
    placeholder: '192.168.1.52',
  },
  {
    id: 'prusalink',
    label: 'PrusaLink',
    routes: ['orca', 'edge', 'manual'],
    defaultRoute: 'orca',
    feeds: ['single', 'other_mmu', 'multi_tool'],
    defaultFeed: 'single',
    placeholder: 'http://prusa.local',
  },
  {
    id: 'sdcp',
    label: 'Elegoo · SDCP',
    routes: ['orca', 'edge', 'manual'],
    defaultRoute: 'orca',
    feeds: ['single', 'other_mmu'],
    defaultFeed: 'single',
    placeholder: '192.168.1.55',
  },
  {
    id: 'elegoo_mqtt',
    label: 'Elegoo · MQTT',
    routes: ['orca', 'edge', 'manual'],
    defaultRoute: 'orca',
    feeds: ['single', 'other_mmu'],
    defaultFeed: 'single',
    placeholder: '192.168.1.56',
  },
];

/**
 * The Kobra X built-in feeder: four slots the printer reports apart from ACE
 * units. The plugin numbers them after every ACE slot (16 to 19) and names
 * them "Built-in slot N".
 */
const ANYCUBIC_BUILT_IN_SLOTS = 4;
const ANYCUBIC_BUILT_IN_FIRST_INDEX = 16;

export interface KnownModelPreset {
  name: string;
  connection: OnboardingConnectionId;
  defaultFeed: OnboardingFeedKind;
  defaultSlots: number;
  hasExternal: boolean;
}

export const KNOWN_MODELS: KnownModelPreset[] = [
  { name: 'Bambu Lab P2S', connection: 'bambu', defaultFeed: 'ams', defaultSlots: 4, hasExternal: true },
  { name: 'Bambu Lab P1S', connection: 'bambu', defaultFeed: 'ams', defaultSlots: 4, hasExternal: true },
  { name: 'Bambu Lab X1C', connection: 'bambu', defaultFeed: 'ams', defaultSlots: 4, hasExternal: true },
  { name: 'Bambu Lab A1', connection: 'bambu', defaultFeed: 'ams', defaultSlots: 4, hasExternal: true },
  { name: 'Voron 2.4 350', connection: 'moonraker', defaultFeed: 'happy_hare', defaultSlots: 4, hasExternal: true },
  { name: 'Snapmaker U1', connection: 'moonraker', defaultFeed: 'multi_tool', defaultSlots: 2, hasExternal: false },
  { name: 'QIDI Plus4', connection: 'moonraker', defaultFeed: 'qidi_box', defaultSlots: 4, hasExternal: true },
  { name: 'Original Prusa XL', connection: 'prusalink', defaultFeed: 'multi_tool', defaultSlots: 5, hasExternal: false },
  { name: 'Original Prusa MK4S', connection: 'prusalink', defaultFeed: 'single', defaultSlots: 1, hasExternal: false },
  { name: 'FlashForge AD5X', connection: 'flashforge', defaultFeed: 'other_mmu', defaultSlots: 4, hasExternal: false },
  { name: 'Creality K2 Plus', connection: 'creality', defaultFeed: 'cfs', defaultSlots: 4, hasExternal: true },
  { name: 'Anycubic Kobra S1', connection: 'anycubic', defaultFeed: 'ace', defaultSlots: 4, hasExternal: true },
];

export const FEED_KIND_META: Record<
  OnboardingFeedKind,
  {
    /** Translation keys: the module has no access to the active language. */
    titleKey: string;
    /** What the unit is called in a sentence, when its title is longer than that. */
    shortName?: string;
    subtitleKey: string;
    defaultSlots: number;
    supportsCount: boolean;
    supportsExternal: boolean;
    countLabelKey: string;
    externalLabelKey: string;
  }
> = {
  single: {
    titleKey: 'printerWizard.feedKinds.single.title',
    subtitleKey: 'printerWizard.feedKinds.single.subtitle',
    defaultSlots: 1,
    supportsCount: false,
    supportsExternal: false,
    countLabelKey: 'printerWizard.feedCount.slots',
    externalLabelKey: 'printerWizard.feedExternal.external',
  },
  ams: {
    titleKey: 'printerWizard.feedKinds.ams.title',
    shortName: 'AMS',
    subtitleKey: 'printerWizard.feedKinds.ams.subtitle',
    defaultSlots: 4,
    supportsCount: true,
    supportsExternal: true,
    countLabelKey: 'printerWizard.feedCount.ams',
    externalLabelKey: 'printerWizard.feedExternal.separate',
  },
  happy_hare: {
    titleKey: 'printerWizard.feedKinds.happy_hare.title',
    subtitleKey: 'printerWizard.feedKinds.happy_hare.subtitle',
    defaultSlots: 4,
    supportsCount: true,
    supportsExternal: true,
    countLabelKey: 'printerWizard.feedCount.gates',
    externalLabelKey: 'printerWizard.feedExternal.bypass',
  },
  cfs: {
    titleKey: 'printerWizard.feedKinds.cfs.title',
    shortName: 'CFS',
    subtitleKey: 'printerWizard.feedKinds.cfs.subtitle',
    defaultSlots: 4,
    supportsCount: true,
    supportsExternal: true,
    countLabelKey: 'printerWizard.feedCount.cfs',
    externalLabelKey: 'printerWizard.feedExternal.external',
  },
  ace: {
    titleKey: 'printerWizard.feedKinds.ace.title',
    shortName: 'ACE',
    subtitleKey: 'printerWizard.feedKinds.ace.subtitle',
    defaultSlots: 4,
    supportsCount: true,
    supportsExternal: true,
    countLabelKey: 'printerWizard.feedCount.ace',
    externalLabelKey: 'printerWizard.feedExternal.external',
  },
  anycubic_built_in: {
    titleKey: 'printerWizard.feedKinds.anycubic_built_in.title',
    subtitleKey: 'printerWizard.feedKinds.anycubic_built_in.subtitle',
    defaultSlots: ANYCUBIC_BUILT_IN_SLOTS,
    supportsCount: false,
    supportsExternal: true,
    countLabelKey: 'printerWizard.feedCount.slots',
    externalLabelKey: 'printerWizard.feedExternal.external',
  },
  qidi_box: {
    titleKey: 'printerWizard.feedKinds.qidi_box.title',
    subtitleKey: 'printerWizard.feedKinds.qidi_box.subtitle',
    defaultSlots: 4,
    supportsCount: true,
    supportsExternal: true,
    countLabelKey: 'printerWizard.feedCount.slots',
    externalLabelKey: 'printerWizard.feedExternal.external',
  },
  multi_tool: {
    titleKey: 'printerWizard.feedKinds.multi_tool.title',
    subtitleKey: 'printerWizard.feedKinds.multi_tool.subtitle',
    defaultSlots: 2,
    supportsCount: true,
    supportsExternal: false,
    countLabelKey: 'printerWizard.feedCount.heads',
    externalLabelKey: 'printerWizard.feedExternal.external',
  },
  other_mmu: {
    titleKey: 'printerWizard.feedKinds.other_mmu.title',
    subtitleKey: 'printerWizard.feedKinds.other_mmu.subtitle',
    defaultSlots: 4,
    supportsCount: true,
    supportsExternal: true,
    countLabelKey: 'printerWizard.feedCount.slots',
    externalLabelKey: 'printerWizard.feedExternal.externalOrBypass',
  },
};

export function connectionMetaFor(id: OnboardingConnectionId): ConnectionOptionMeta {
  return CONNECTION_OPTIONS.find((item) => item.id === id) ?? CONNECTION_OPTIONS[1];
}

/**
 * What the connection step can honestly say about a printer before asking it.
 *
 * A printer can be asked only through the plugin, and only for the connections
 * the plugin probes at this step (Klipper; the adapter says so with
 * `orcaProbe`): by its OrcaSlicer profile, or by the address the person typed
 * when the plugin takes one (`typedAddressReady`). Bambu, Prusa, Flashforge and the rest are
 * found by the plugin but connected on the next step — asking it to probe
 * them is answered "not found", which used to read "printer not responding".
 * Everything unprobed is "unchecked" and never "ready": that word is kept for
 * a printer that has answered.
 */
export function connectionCheckPlan(
  draft: Pick<WizardPrinterDraft, 'route' | 'endpoint' | 'connectionRef' | 'connection'>,
  pluginReady: boolean,
  typedAddressReady = false,
): 'probe' | 'manual' | 'address' | 'unchecked' {
  if (draft.route === 'manual') return 'manual';
  const probed = adapterForConnection(draft.connection)?.onboarding?.orcaProbe === true;
  if (draft.connectionRef && draft.route === 'orca') {
    // Found by the plugin, which keeps the address on the computer: the page
    // never needs it and must not ask for it.
    return pluginReady && probed ? 'probe' : 'unchecked';
  }
  if (draft.route !== 'native' && !draft.endpoint.trim()) return 'address';
  if (draft.route === 'orca' && pluginReady && probed && typedAddressReady) return 'probe';
  return 'unchecked';
}

/** Whether the page has to ask the person for this printer's address. */
export function draftNeedsAddress(
  draft: Pick<WizardPrinterDraft, 'route' | 'endpoint' | 'connectionRef' | 'connection'>,
): boolean {
  return connectionCheckPlan(draft, true) === 'address';
}

/** What charges the spools of a printer connected this way. */
export function accountingModeFor(
  connection: OnboardingConnectionId, route: OnboardingRouteId,
): WizardPrinterDraft['accountingMode'] {
  if (route === 'manual' || route === 'edge') return route;
  if (connection === 'octoprint') return 'octoprint';
  return connection === 'moonraker' ? 'moonraker' : 'plugin';
}

/** What a printer of this kind usually feeds from; only the printer itself knows for sure. */
export function usualFeed(
  connection: OnboardingConnectionId, route: OnboardingRouteId, modelName: string,
): Pick<
  WizardPrinterDraft,
  'feedConfigured' | 'feedSource' | 'feedKind' | 'slotCount' | 'hasExternalSlot' | 'slots'
> {
  const preset = KNOWN_MODELS.find(
    (model) => model.name === modelName && model.connection === connection,
  );
  const isBambu = connection === 'bambu';
  const assumed = isBambu && route !== 'manual';
  return {
    feedConfigured: assumed,
    feedSource: 'none',
    feedKind: preset?.defaultFeed ?? connectionMetaFor(connection).defaultFeed,
    slotCount: preset?.defaultSlots ?? (isBambu ? 4 : 1),
    hasExternalSlot: preset?.hasExternal ?? isBambu,
    slots: assumed ? buildSlotsForFeed('ams', 4, true) : [],
  };
}

// Feed units that exist only with one make's protocol.
const BRAND_FEEDS: ReadonlySet<OnboardingFeedKind> = new Set([
  'ams', 'happy_hare', 'cfs', 'ace', 'anycubic_built_in',
]);

/**
 * The card connected another way. What OrcaSlicer knew about the old protocol
 * does not lead to the new one, and neither does its feed unit; spools already
 * in the slots stay where they are. The same way again changes nothing.
 */
export function withConnection(
  draft: WizardPrinterDraft, connection: OnboardingConnectionId, route: OnboardingRouteId,
): WizardPrinterDraft {
  if (connection === draft.connection && route === draft.route && !draft.makeUnknown) return draft;
  const next: WizardPrinterDraft = {
    ...draft,
    connection,
    route,
    makeUnknown: undefined,
    connectionStatus: route === 'manual' ? 'manual' : 'idle',
    accountingMode: accountingModeFor(connection, route),
  };
  if (connection === draft.connection) return next;
  // OrcaSlicer lists Klipper and OctoPrint under one connection type.
  const sameEntry = [connection, draft.connection]
    .every((id) => id === 'moonraker' || id === 'octoprint');
  const moved: WizardPrinterDraft = {
    ...next,
    checked: undefined,
    linkedAddress: undefined,
    ...(sameEntry ? {} : { connectionRef: undefined, addressKnown: undefined }),
  };
  const ownUnit = BRAND_FEEDS.has(draft.feedKind);
  if (draft.slots.some((slot) => slot.spoolId != null || slot.presetId != null)) {
    return ownUnit ? { ...moved, feedKind: 'other_mmu' } : moved;
  }
  // A feed the person described themselves fits any protocol.
  if (draft.feedSource !== 'none' && !ownUnit) return moved;
  return { ...moved, ...usualFeed(connection, route, draft.modelName) };
}

/** Translation key for the name of a connection route. */
export function routeTitleKey(route: OnboardingRouteId): string {
  switch (route) {
    case 'orca': return 'printerWizard.routes.orca';
    case 'edge': return 'printerWizard.routes.edge';
    case 'native': return 'printerWizard.routes.native';
    case 'manual': return 'printerWizard.routes.manual';
  }
}

export function buildSlotsForFeed(
  feedKind: OnboardingFeedKind,
  slotCount: number,
  hasExternal: boolean,
  existingSlots: WizardSlotDraft[] = [],
): WizardSlotDraft[] {
  const prevByKey = new Map(existingSlots.map((s) => [s.slotKey, s]));
  const result: WizardSlotDraft[] = [];

  if (feedKind === 'single') {
    const key = 'ext-0';
    const prev = prevByKey.get(key);
    result.push({
      slotKey: key,
      providerIndex: 0,
      kind: 'external',
      label: 'External spool',
      spoolId: prev?.spoolId ?? null,
      presetId: prev?.presetId ?? null,
    });
    return result;
  }

  if (feedKind === 'anycubic_built_in') {
    for (let i = 0; i < ANYCUBIC_BUILT_IN_SLOTS; i += 1) {
      const key = `slot-${i}`;
      const prev = prevByKey.get(key);
      result.push({
        slotKey: key,
        providerIndex: ANYCUBIC_BUILT_IN_FIRST_INDEX + i,
        kind: 'slot',
        label: `Built-in slot ${i + 1}`,
        spoolId: prev?.spoolId ?? null,
        presetId: prev?.presetId ?? null,
        detectedMaterial: prev?.detectedMaterial ?? null,
        detectedColorHex: prev?.detectedColorHex ?? null,
      });
    }
  }

  const count = feedKind === 'anycubic_built_in' ? 0 : Math.max(1, Math.min(32, Math.round(slotCount || 4)));
  for (let i = 0; i < count; i += 1) {
    const key = `slot-${i}`;
    const prev = prevByKey.get(key);
    const label =
      feedKind === 'happy_hare'
        ? String(i)
        : feedKind === 'multi_tool'
          ? `T${i}`
          : String(i + 1);
    result.push({
      slotKey: key,
      providerIndex: i,
      kind: feedKind === 'multi_tool' ? 'tool' : 'slot',
      label,
      spoolId: prev?.spoolId ?? null,
      presetId: prev?.presetId ?? null,
      detectedMaterial: prev?.detectedMaterial ?? null,
      detectedColorHex: prev?.detectedColorHex ?? null,
    });
  }

  if (hasExternal) {
    const isBypass = feedKind === 'happy_hare';
    const providerIndex = isBypass ? 1023 : 255;
    const key = isBypass ? 'bypass' : 'external';
    const prev = prevByKey.get(key);
    result.push({
      slotKey: key,
      providerIndex,
      kind: isBypass ? 'bypass' : 'external',
      label: isBypass ? 'Bypass' : 'External spool',
      spoolId: prev?.spoolId ?? null,
      presetId: prev?.presetId ?? null,
    });
  }

  return result;
}

function feedUnits(
  t: TFunction,
  { feedKind, slotCount: count }: Pick<WizardPrinterDraft, 'feedKind' | 'slotCount'>,
): string {
  if (feedKind === 'happy_hare') return t('printerWizard.feedSummary.gates', { count });
  if (feedKind === 'multi_tool') return t('printerWizard.feedSummary.heads', { count });
  return t('printerWizard.feedSummary.slots', { count });
}

export function formatFeedSummary(
  t: TFunction,
  draft: Pick<WizardPrinterDraft, 'feedConfigured' | 'feedKind' | 'slotCount' | 'hasExternalSlot'>,
): string {
  if (!draft.feedConfigured) return t('printerWizard.feedSummary.notDefined');
  if (draft.feedKind === 'single') return t(FEED_KIND_META.single.titleKey);
  const meta = FEED_KIND_META[draft.feedKind];
  const unit = feedUnits(t, draft);
  const ext = draft.hasExternalSlot
    ? draft.feedKind === 'happy_hare'
      ? ` + ${t('printerWizard.feedSummary.bypass')}`
      : ` + ${t('printerWizard.feedSummary.external')}`
    : '';
  return `${t(meta.titleKey)} · ${unit}${ext}`;
}

/** The same said in a sentence: "AMS, 4 slots and an external spool". */
export function describeFeed(
  t: TFunction,
  draft: Pick<WizardPrinterDraft, 'feedKind' | 'slotCount' | 'hasExternalSlot'>,
): string {
  const meta = FEED_KIND_META[draft.feedKind];
  if (draft.feedKind === 'single') return t('printerWizard.feedSummary.oneSpool');
  const outside = !draft.hasExternalSlot ? ''
    : t(draft.feedKind === 'happy_hare'
      ? 'printerWizard.feedSummary.andBypass'
      : 'printerWizard.feedSummary.andExternal');
  const slots = `${feedUnits(t, draft)}${outside}`;
  // A unit nobody has named is told by its slots alone.
  if (draft.feedKind === 'other_mmu') return slots;
  return `${meta.shortName ?? t(meta.titleKey)}, ${slots}`;
}

/** Whether the feed system on the card is a fact rather than what the brand usually has. */
export function feedIsKnown(
  draft: Pick<WizardPrinterDraft, 'feedConfigured' | 'feedSource' | 'connectionStatus'>,
): boolean {
  return draft.feedConfigured && (draft.feedSource !== 'none' || draft.connectionStatus === 'ready');
}

/** Which feed choice a saved material system stands for. */
export function feedKindOfSystem(sys: PhysicalPrinter['material_systems'][number] | undefined): OnboardingFeedKind {
  const provider = sys?.provider ?? 'manual';
  // Several slots mean a feed unit even before the person has said so: the
  // card starts as a single spool, and the printer then lists what it has.
  const hasUnit = sys?.kind !== 'direct_feed'
    || sys.slots.filter((s) => s.active && s.kind === 'slot').length > 1;
  if (provider === 'bambu') return hasUnit ? 'ams' : 'single';
  if (provider === 'happy_hare') return 'happy_hare';
  if (provider === 'creality' && hasUnit) return 'cfs';
  if (provider === 'anycubic' && hasUnit) {
    const builtIn = (sys?.slots ?? []).some((s) => s.active && s.kind === 'slot'
      && s.provider_index >= ANYCUBIC_BUILT_IN_FIRST_INDEX
      && s.provider_index < ANYCUBIC_BUILT_IN_FIRST_INDEX + ANYCUBIC_BUILT_IN_SLOTS);
    return builtIn ? 'anycubic_built_in' : 'ace';
  }
  if (sys?.kind === 'multi_tool' || sys?.kind === 'toolchanger') return 'multi_tool';
  return sys && sys.slots.length > 1 ? 'other_mmu' : 'single';
}

/** What a saved printer feeds from, by the slots of its material system. */
export function feedOfPrinter(
  printer: PhysicalPrinter,
): Pick<WizardPrinterDraft, 'feedKind' | 'slotCount' | 'hasExternalSlot'> {
  const system = printer.material_systems[0];
  const shown = (system?.slots ?? []).filter((s) => s.active && s.displayed !== false);
  const outside = shown.filter((s) => s.kind === 'external' || s.kind === 'bypass').length;
  return {
    feedKind: feedKindOfSystem(system),
    slotCount: shown.length - outside || 1,
    hasExternalSlot: outside > 0,
  };
}

/** The printer itself has said what its slots hold. */
export function hasReportedSlots(printer: PhysicalPrinter): boolean {
  return Boolean(printer.material_systems[0]?.slots.some((s) => s.active && s.observation));
}

/** The card with the feed system the printer itself has named, once it has. */
export function withReportedFeed(
  draft: WizardPrinterDraft,
  printer: PhysicalPrinter,
): WizardPrinterDraft {
  if (!hasReportedSlots(printer)) return draft;
  const feed = feedOfPrinter(printer);
  return {
    ...draft,
    ...feed,
    feedConfigured: true,
    feedSource: 'auto',
    slots: buildSlotsForFeed(feed.feedKind, feed.slotCount, feed.hasExternalSlot, draft.slots),
  };
}

/** The protocol of a printer that already exists, and what connects it to the site. */
export function savedConnection(
  printer: PhysicalPrinter,
): Pick<WizardPrinterDraft, 'connection' | 'route'> {
  const provider = printer.material_systems[0]?.provider ?? 'manual';
  const connection = CONNECTION_OPTIONS.find((option) => option.id === provider)?.id ?? 'moonraker';
  const throughEdge = (printer.connectors ?? []).some(
    (connector) => connector.transport === 'edge_agent' && connector.active,
  );
  if (throughEdge) return { connection, route: 'edge' };
  if (provider === 'manual') return { connection, route: 'manual' };
  return { connection, route: connection === 'octoprint' ? 'native' : 'orca' };
}

/**
 * Whether the printer has already answered as its make, so another make can no
 * longer be put on the same card. The server refuses such a change as well.
 */
export function makeIsSettled(printer: PhysicalPrinter): boolean {
  const system = printer.material_systems[0];
  if (!system) return false;
  const links = (printer.connectors ?? []).filter(
    (connector) => connector.material_system_id === system.id && hasEverConnected(connector),
  );
  return links.some((connector) => connector.active)
    || (system.provider !== 'manual' && (links.length > 0 || Boolean(printer.reports_feed)));
}

/** The make a known model's name gives away, to start the question from. */
export function makeOfModel(name: string): OnboardingConnectionId | null {
  const words = name.toLowerCase();
  return KNOWN_MODELS.find((model) => words.includes(model.name.toLowerCase()))?.connection ?? null;
}

/** What charges the spools of a printer that already exists. */
export function savedAccountingMode(printer: PhysicalPrinter): WizardPrinterDraft['accountingMode'] {
  const provider = printer.material_systems[0]?.provider ?? 'manual';
  if (provider === 'manual' || provider === 'octoprint') return provider;
  if (provider === 'happy_hare') return 'moonraker';
  return savedConnection(printer).route === 'edge' ? 'edge' : 'plugin';
}

/** The wizard's card for a printer that already exists (changing its connection). */
export function draftFromPhysicalPrinter(physicalPrinter: PhysicalPrinter): WizardPrinterDraft {
  const sys = physicalPrinter.material_systems[0];
  const provider = sys?.provider ?? 'manual';
  const saved = savedConnection(physicalPrinter);
  // A Klipper printer without a feed unit stays "manual" even when the plugin reads it.
  const readByPlugin = provider === 'manual' && (physicalPrinter.connectors ?? []).some(
    (connector) => connector.transport === 'orca_plugin_lan' && connector.active,
  );
  const normalSlots = (sys?.slots ?? []).filter(
    (s) => s.active && s.displayed !== false,
  );
  const singleDraft: WizardPrinterDraft = {
    id: `existing:${physicalPrinter.id}`,
    existingPrinterId: physicalPrinter.id,
    alreadyAdded: true,
    selected: true,
    hidden: false,
    name: physicalPrinter.name,
    modelName: physicalPrinter.name,
    modelRecognized: true,
    connection: saved.connection,
    route: readByPlugin ? 'orca' : saved.route,
    makeUnknown: (!sys && !readByPlugin && saved.route === 'manual') || undefined,
    endpoint: '',
    profiles: [],
    nozzles: ['0.4'],
    printerProfileIds: physicalPrinter.printer_profile_ids,
    connectionStatus: physicalPrinter.reports_feed || readByPlugin
      ? 'ready'
      : provider === 'manual' && saved.route === 'manual'
        ? 'manual'
        : 'idle',
    feedConfigured: Boolean(sys),
    feedSource: hasReportedSlots(physicalPrinter)
      ? 'auto'
      // Nobody but the person can name what these two feed from.
      : sys && (provider === 'manual' || provider === 'octoprint') ? 'manual' : 'none',
    ...feedOfPrinter(physicalPrinter),
    activeFeedPath: 'system',
    slots: normalSlots.map((s) => ({
      slotKey: `slot-${s.id}`,
      providerIndex: s.provider_index,
      kind: s.kind === 'bypass' ? 'bypass' : s.kind === 'external' ? 'external' : 'slot',
      label: materialSlotOwnLabel(s, provider),
      spoolId: s.assignment?.spool_id ?? null,
      presetId: s.assignment?.preset_id ?? null,
      materialSlotId: s.id,
      expectedRevision: s.assignment_revision,
    })),
    accountingMode: savedAccountingMode(physicalPrinter),
    accountingVerified: Boolean(physicalPrinter.reports_feed),
    sharedOwner: sharedOwnerOf(physicalPrinter),
  };
  return singleDraft;
}

export function candidateToDraft(
  candidate: PrinterSetupCandidate,
  existingPrinters: PhysicalPrinter[],
): WizardPrinterDraft {
  const matchedExisting =
    (candidate.physicalPrinterId != null
      ? existingPrinters.find((p) => p.id === candidate.physicalPrinterId)
      : undefined) ??
    existingPrinters.find(
      (p) => p.name.trim().toLowerCase() === candidate.label.trim().toLowerCase(),
    );

  const rawProvider = (candidate.provider ?? 'moonraker') as OnboardingConnectionId;
  const conn = CONNECTION_OPTIONS.some((c) => c.id === rawProvider) ? rawProvider : 'moonraker';
  const modelRecognized = Boolean(candidate.printerModel);
  const modelName = candidate.printerModel || '';
  const preset = KNOWN_MODELS.find(
    (m) => m.name.toLowerCase() === modelName.toLowerCase(),
  );

  const isBambu = conn === 'bambu';
  const route = connectionMetaFor(conn).defaultRoute;
  const feedKind: OnboardingFeedKind = preset?.defaultFeed ?? (isBambu ? 'ams' : 'single');
  const slotCount = preset?.defaultSlots ?? (isBambu ? 4 : 1);
  const hasExternal = preset?.hasExternal ?? isBambu;
  // The plugin names the printer and nothing about its nozzles or how many
  // Orca profiles stand behind it. The card says what is known — the name —
  // and invents neither a nozzle nor a profile name.
  const nozzles: string[] = [];
  const profiles = [candidate.label];

  return {
    id: `cand:${candidate.connectionRef}`,
    connectionRef: candidate.connectionRef,
    existingPrinterId: matchedExisting?.id ?? null,
    alreadyAdded: Boolean(matchedExisting),
    selected: !matchedExisting && modelRecognized,
    hidden: false,
    name: candidate.label,
    modelName,
    modelRecognized,
    connection: conn,
    route,
    endpoint: '',
    addressKnown: true,
    profiles,
    nozzles,
    printerProfileIds: matchedExisting?.printer_profile_ids ?? [],
    connectionStatus: 'idle',
    feedConfigured: isBambu,
    feedSource: 'none',
    feedKind,
    slotCount,
    hasExternalSlot: hasExternal,
    activeFeedPath: 'system',
    slots: isBambu ? buildSlotsForFeed('ams', 4, true) : [],
    accountingMode: accountingModeFor(conn, route),
    accountingVerified: false,
    sharedOwner: sharedOwnerOf(matchedExisting),
  };
}

/**
 * A saved printer as OrcaSlicer knows it, so that nothing it already holds is
 * asked for again. Only one certain match counts: the card the plugin has
 * linked it to, or the only printer under the same name.
 */
export function withKnownConnection(
  draft: WizardPrinterDraft, candidates: PrinterSetupCandidate[],
): WizardPrinterDraft {
  if (draft.route === 'edge' || draft.connectionRef) return draft;
  const protocolOf = (candidate: PrinterSetupCandidate) => candidate.provider ?? 'moonraker';
  // A printer kept by hand has no protocol yet; any other keeps the one it has.
  const fitting = candidates.filter(
    (candidate) => draft.route === 'manual' || protocolOf(candidate) === draft.connection,
  );
  const name = draft.name.trim().toLowerCase();
  const own = fitting.filter((candidate) => candidate.physicalPrinterId === draft.existingPrinterId);
  const named = fitting.filter((candidate) => candidate.physicalPrinterId == null
    && candidate.label.trim().toLowerCase() === name);
  const found = own[0] ?? (named.length === 1 ? named[0] : undefined);
  if (!found) {
    return draft.route === 'orca' && fitting.length > 0 ? { ...draft, addressKnown: true } : draft;
  }
  const connection = protocolOf(found);
  return {
    ...(draft.route === 'manual'
      ? withConnection(draft, connection, connectionMetaFor(connection).defaultRoute) : draft),
    connectionRef: found.connectionRef,
    addressKnown: true,
  };
}

/** A printer the person wants on the network and that has not answered yet. */
export function awaitsConnection(
  draft: Pick<WizardPrinterDraft, 'route' | 'connectionStatus'>,
): boolean {
  return draft.route !== 'manual' && draft.connectionStatus !== 'ready';
}

/**
 * The change that gives a saved feed system what the payload describes. The
 * server compares the slots with what the page has seen, so a spool put into a
 * slot meanwhile is never lost.
 */
export function materialSystemUpdate(
  system: PhysicalPrinter['material_systems'][number],
  next: Pick<MaterialSystemCreate, 'name' | 'provider' | 'kind' | 'slots'>,
) {
  return {
    material_system_id: system.id,
    material_system_update: {
      name: next.name,
      provider: next.provider,
      kind: next.kind,
      slots: next.slots,
      expected_slots: system.slots.map((slot) => ({
        material_slot_id: slot.id,
        expected_revision: slot.assignment_revision,
        expected_spool_id:
          slot.assignment?.spool_id ?? slot.legacy_projection?.spool_id ?? null,
      })),
    },
  };
}

/** The names it stores are written in the language of the person creating the printer. */
export function buildCreatePayloadFromDraft(t: TFunction, draft: WizardPrinterDraft): {
  name: string;
  printer_profile_ids?: number[];
  material_system: MaterialSystemCreate;
  connection?: PrinterSetupConnection;
} {
  const provider =
    draft.route === 'manual'
      ? 'manual'
      : draft.feedKind === 'happy_hare'
        ? 'happy_hare'
        : draft.connection === 'bambu'
          ? 'bambu'
          : draft.connection === 'octoprint'
            ? 'octoprint'
            : draft.connection === 'creality'
              ? 'creality'
              : draft.connection === 'anycubic'
                ? 'anycubic'
                : draft.connection === 'flashforge'
                  ? 'flashforge'
                  : draft.connection === 'prusalink'
                    ? 'prusalink'
                    : draft.connection === 'sdcp'
                      ? 'sdcp'
                      : draft.connection === 'elegoo_mqtt'
                        ? 'elegoo_mqtt'
                        : 'manual';

  const systemKind =
    !draft.feedConfigured || draft.feedKind === 'single'
      ? 'direct_feed'
      : draft.feedKind === 'ams'
        ? 'ams'
        : draft.feedKind === 'multi_tool'
          ? 'multi_tool'
          : 'mmu';

  const sourceSlots =
    draft.slots.length > 0
      ? draft.slots
      : buildSlotsForFeed(
          draft.feedConfigured ? draft.feedKind : 'single',
          draft.feedConfigured ? draft.slotCount : 1,
          draft.feedConfigured ? draft.hasExternalSlot : false,
        );

  const slots = sourceSlots.map((s, idx) => ({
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

  const adapter = feedAdapterFor(provider);
  const capabilities: MaterialSystemCreate['capabilities'] = [...adapter.capabilities];

  return {
    name: draft.name.trim() || t('printerWizard.defaults.printerName'),
    ...(draft.printerProfileIds.length > 0
      ? { printer_profile_ids: draft.printerProfileIds }
      : {}),
    // Without it the server does not know which of the plugin's connections
    // this card is, and a printer that answered stays unlinked.
    ...(draft.route === 'orca' && draft.checked ? { connection: draft.checked.connection } : {}),
    material_system: {
      name: draft.feedConfigured
        ? t(FEED_KIND_META[draft.feedKind].titleKey)
        : t('printerWizard.defaults.directFeed'),
      provider,
      kind: systemKind,
      capabilities,
      slots,
    },
  };
}

export type { PhysicalPrinter, UserSpool, Preset, PrinterProfile };
