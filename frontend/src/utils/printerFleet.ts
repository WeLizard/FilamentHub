/**
 * The fleet view of a person's printers: what each one is doing and where the
 * filament accounting needs a hand. Read-only; it never controls a printer.
 */

import type {
  MaterialSlot,
  MaterialSystem,
  PhysicalPrinter,
  PhysicalPrinterStatusObservation,
  StockAlertRules,
  UserSpool,
} from '../api/client';
import type { PrintJob } from '../types/api';
import {
  latestFreshStatusConnector,
  linkFromChannels,
  type DeviceLinkState,
} from './deviceLink';

/**
 * One place for each printer in the summary. "silent" is the link, not the
 * power switch; "unset" is a printer that cannot count filament yet.
 */
export type FleetGroup = 'printing' | 'idle' | 'silent' | 'manual' | 'unset';

export const FLEET_ATTENTION_KINDS = [
  'print_failed',
  'link_action',
  'lost_while_printing',
  'usage_not_counted',
  'spoolman_disconnected',
  'printing_without_spool',
  'low_filament',
] as const;
/** Ordered from the most to the least urgent. */
export type FleetAttentionKind = (typeof FLEET_ATTENTION_KINDS)[number];

/** What a person may switch on and off in a row. */
export const FLEET_DETAILS = ['time', 'layers', 'temperatures', 'lastPrint'] as const;
export type FleetDetail = (typeof FLEET_DETAILS)[number];
export const DEFAULT_FLEET_DETAILS: readonly FleetDetail[] = ['time'];

export interface FleetAttention {
  kind: FleetAttentionKind;
  /** The slot of this printer the note is about, when it is about one. */
  slotId?: number;
  remainingG?: number;
  /** A reason code of `printJobs.usageIssues.reason.*`; absent when tracking stopped before the end. */
  reason?: string;
  errorCode?: string | null;
}

export interface FleetSlot {
  slot: MaterialSlot;
  system: MaterialSystem;
  spoolId: number | null;
  /** Null while the spool is assigned but its card has not loaded. */
  spool: UserSpool | null;
  low: boolean;
  feeding: boolean;
}

export interface FleetRow {
  printer: PhysicalPrinter;
  group: FleetGroup;
  link: DeviceLinkState;
  lastContactAt: string | null;
  /** A status that is fresh right now. */
  live: PhysicalPrinterStatusObservation | null;
  slots: FleetSlot[];
  lastJob: PrintJob | null;
  attention: FleetAttention[];
}

export interface FleetSummary {
  total: number;
  printing: number;
  idle: number;
  silent: number;
  manual: number;
  unset: number;
  attention: number;
}

const BUSY_STATES = new Set(['printing', 'preparing', 'paused', 'attention']);
// A print that vanished days ago is no longer "lost in the middle of a print".
const LOST_PRINT_WINDOW_MS = 24 * 60 * 60 * 1000;
const FALLBACK_LOW_THRESHOLD_G = 100;
// Printers read by a protocol of their own: whoever reads them says whether usage
// is charged. Klipper and OctoPrint are not here, their usage may come through a
// link of their own that no connection announces.
const SELF_READ_PROVIDERS = new Set([
  'anycubic', 'bambu', 'creality', 'elegoo_mqtt', 'flashforge', 'prusalink', 'sdcp',
]);
const GROUP_ORDER: FleetGroup[] = ['printing', 'idle', 'silent', 'manual', 'unset'];

/** Where the chosen row details are remembered; the plugin window keeps its own. */
export function fleetDetailsPreferenceKey(pluginEmbedded: boolean): string {
  return `${pluginEmbedded ? 'plugin' : 'profile'}.printersDetails`;
}

/** Which printers the list is narrowed to; "all" shows every one. */
export type FleetFocus = 'all' | 'attention' | Exclude<FleetGroup, 'manual'>;

/** The printer cannot count filament yet: no feed is described, or nothing reports it. */
export function printerNeedsSetup(printer: PhysicalPrinter): boolean {
  return (
    printer.material_systems.length === 0 ||
    (!printer.reports_feed && printer.material_systems[0]?.provider !== 'manual')
  );
}

/** The printer is read, but nobody who reads it learns the filament used: no spool is charged. */
export function usageIsNotCounted(printer: PhysicalPrinter): boolean {
  const readers = (printer.connectors ?? []).filter(
    (connector) => connector.active && connector.last_observation_at,
  );
  return readers.length > 0 && readers.every(
    (connector) =>
      SELF_READ_PROVIDERS.has(connector.provider) &&
      !connector.capabilities.includes('consumption'),
  );
}

export function slotSpoolId(slot: MaterialSlot): number | null {
  return slot.assignment?.spool_id ?? slot.legacy_projection?.spool_id ?? null;
}

/** Spool rule, then material rule, then the account's own number, then the default. */
export function lowFilamentThreshold(
  spool: UserSpool,
  rules: StockAlertRules | undefined,
): number {
  const enabled = (rules?.rules ?? []).filter((rule) => rule.enabled);
  const own = enabled.find((rule) => rule.scope === 'spool' && rule.spool_id === spool.id);
  if (own) return own.threshold_g;
  if (spool.filament_id != null) {
    const material = enabled.find(
      (rule) => rule.scope === 'material' && rule.material_key === `f:${spool.filament_id}`,
    );
    if (material) return material.threshold_g;
  }
  const account = enabled.find((rule) => rule.scope === 'all');
  return account?.threshold_g ?? rules?.default_threshold_g ?? FALLBACK_LOW_THRESHOLD_G;
}

function isLow(spool: UserSpool, rules: StockAlertRules | undefined): boolean {
  // A spool of unknown size is never treated as empty.
  return spool.initial_weight_g > 0 && spool.remaining_weight_g < lowFilamentThreshold(spool, rules);
}

/**
 * The fresh status in which Klipper says Moonraker cannot reach FilamentHub.
 * Moonraker deducts for the site through its [spoolman] section; while it
 * cannot reach the site, nobody deducts this printer's prints.
 */
export function spoolmanLinkLost(
  printer: PhysicalPrinter,
  now: number,
): PhysicalPrinterStatusObservation | null {
  const live = latestFreshStatusConnector(printer.connectors ?? [], now)?.status_observation;
  return live?.spoolman_connected === false ? live : null;
}

function lastStatus(printer: PhysicalPrinter): PhysicalPrinterStatusObservation | null {
  return (
    (printer.connectors ?? [])
      .filter((connector) => connector.active && connector.status_observation != null)
      .map((connector) => connector.status_observation!)
      .sort((left, right) => Date.parse(right.received_at) - Date.parse(left.received_at))[0] ?? null
  );
}

/** The newest job of every printer; `jobs` come newest first. */
export function latestJobByPrinter(jobs: readonly PrintJob[]): Map<number, PrintJob> {
  const byPrinter = new Map<number, PrintJob>();
  for (const job of jobs) {
    if (job.physical_printer_id != null && !byPrinter.has(job.physical_printer_id)) {
      byPrinter.set(job.physical_printer_id, job);
    }
  }
  return byPrinter;
}

export interface FleetContext {
  spoolsById: ReadonlyMap<number, UserSpool>;
  lastJobs: ReadonlyMap<number, PrintJob>;
  rules?: StockAlertRules;
  now: number;
}

export function fleetRow(printer: PhysicalPrinter, context: FleetContext): FleetRow {
  const { spoolsById, lastJobs, rules, now } = context;
  const live =
    latestFreshStatusConnector(printer.connectors ?? [], now)?.status_observation ?? null;
  const channels = (printer.contact_channels ?? []).filter(
    (channel) => channel.state !== 'not_configured',
  );
  const { state: link, lastContactAt } = linkFromChannels(channels);
  const busy = live != null && BUSY_STATES.has(live.state);
  const group: FleetGroup = busy
    ? 'printing'
    : printerNeedsSetup(printer)
      ? 'unset'
      : channels.length === 0 && live == null
        ? 'manual'
        : live != null || link === 'active'
          ? 'idle'
          : 'silent';

  const slots: FleetSlot[] = printer.material_systems
    .filter((system) => system.active !== false)
    .flatMap((system) => system.slots.map((slot) => ({ slot, system })))
    .filter(({ slot }) => slot.active && slot.displayed !== false)
    .map(({ slot, system }) => {
      const spoolId = slotSpoolId(slot);
      const spool = spoolId != null ? spoolsById.get(spoolId) ?? null : null;
      return {
        slot,
        system,
        spoolId,
        spool,
        low: spool != null && isLow(spool, rules),
        feeding: slot.observation?.active_feed === true,
      };
    });
  const lastJob = lastJobs.get(printer.id) ?? null;

  const attention: FleetAttention[] = [];
  if (live?.state === 'failed') {
    attention.push({ kind: 'print_failed', errorCode: live.error_code });
  }
  if (link === 'action') attention.push({ kind: 'link_action' });
  if (group === 'silent') {
    const stale = lastStatus(printer);
    if (
      stale != null &&
      BUSY_STATES.has(stale.state) &&
      now - Date.parse(stale.received_at) < LOST_PRINT_WINDOW_MS
    ) {
      attention.push({ kind: 'lost_while_printing' });
    }
  }
  if (
    lastJob != null
    && (lastJob.tracking_interrupted || lastJob.outcome_unknown || (lastJob.usage_issues?.length ?? 0) > 0)
  ) {
    attention.push({ kind: 'usage_not_counted', reason: lastJob.usage_issues?.[0]?.reason });
  }
  if (spoolmanLinkLost(printer, now) != null) {
    attention.push({ kind: 'spoolman_disconnected' });
  }
  // Where usage is not counted at all, assigning a spool would change nothing.
  if (group === 'printing' && slots.length > 0 && !usageIsNotCounted(printer)) {
    const feeding = slots.filter((slot) => slot.feeding);
    const unaccounted = feeding.length > 0
      ? feeding.find((slot) => slot.spoolId == null)
      : slots.every((slot) => slot.spoolId == null)
        ? slots[0]
        : undefined;
    if (unaccounted) {
      attention.push({
        kind: 'printing_without_spool',
        slotId: feeding.length > 0 && slots.length > 1 ? unaccounted.slot.id : undefined,
      });
    }
  }
  for (const slot of slots) {
    if (slot.low && slot.spool) {
      attention.push({
        kind: 'low_filament',
        slotId: slot.slot.id,
        remainingG: slot.spool.remaining_weight_g,
      });
    }
  }

  return { printer, group, link, lastContactAt, live, slots, lastJob, attention };
}

function urgency(row: FleetRow): number {
  return row.attention.length === 0
    ? FLEET_ATTENTION_KINDS.length
    : Math.min(...row.attention.map((item) => FLEET_ATTENTION_KINDS.indexOf(item.kind)));
}

/** What needs a hand comes first, then printing, free, silent and manual printers. */
export function fleetRows(
  printers: readonly PhysicalPrinter[],
  context: FleetContext,
  locale?: string,
): FleetRow[] {
  return printers
    .map((printer) => fleetRow(printer, context))
    .sort(
      (left, right) =>
        urgency(left) - urgency(right) ||
        GROUP_ORDER.indexOf(left.group) - GROUP_ORDER.indexOf(right.group) ||
        left.printer.name.localeCompare(right.printer.name, locale, { numeric: true }),
    );
}

export function fleetSummary(rows: readonly FleetRow[]): FleetSummary {
  const summary: FleetSummary = {
    total: rows.length,
    printing: 0,
    idle: 0,
    silent: 0,
    manual: 0,
    unset: 0,
    attention: 0,
  };
  for (const row of rows) {
    summary[row.group] += 1;
    if (row.attention.length > 0) summary.attention += 1;
  }
  return summary;
}
