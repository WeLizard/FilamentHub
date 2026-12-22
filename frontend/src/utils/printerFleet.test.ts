import { describe, expect, it } from 'vitest';

import type { PhysicalPrinter, UserSpool } from '../api/client';
import type { PrintJob } from '../types/api';
import {
  fleetRows,
  fleetSummary,
  latestJobByPrinter,
  usageIsNotCounted,
  type FleetContext,
} from './printerFleet';

const NOW = Date.parse('2026-12-02T12:00:00Z');
const ago = (minutes: number) => new Date(NOW - minutes * 60_000).toISOString();

interface PrinterSketch {
  id: number;
  /** Minutes since the status arrived; omit for a printer that reports no status. */
  status?: { state: string; minutesAgo: number; spoolmanConnected?: boolean | null };
  channel?: 'live' | 'silent' | 'needs_action' | null;
  /** Spool ids by slot; null is an empty slot. */
  slots?: Array<number | null>;
  feedingSlot?: number;
}

function printer({ id, status, channel = 'live', slots = [1], feedingSlot }: PrinterSketch): PhysicalPrinter {
  return {
    id,
    name: `Printer ${id}`,
    reports_feed: true,
    printer_profile_ids: [],
    material_systems: [
      {
        id: id * 10,
        name: 'Feed',
        kind: 'mmu',
        provider: 'bambu',
        active: true,
        slots: slots.map((spoolId, index) => ({
          id: id * 100 + index,
          provider_index: index,
          label: null,
          kind: 'slot',
          active: true,
          assignment: spoolId == null ? null : { spool_id: spoolId },
          observation: feedingSlot === index ? { active_feed: true } : null,
          legacy_projection: null,
        })),
      },
    ],
    connectors: channel == null
      ? []
      : [
          {
            id,
            active: true,
            last_seen_at: ago(status?.minutesAgo ?? 0),
            status_observation: status
              ? {
                  state: status.state,
                  received_at: ago(status.minutesAgo),
                  error_code: null,
                  spoolman_connected: status.spoolmanConnected ?? null,
                }
              : null,
          },
        ],
    contact_channels: channel == null
      ? []
      : [{ kind: 'connector', connector_id: id, state: channel, last_contact_at: ago(status?.minutesAgo ?? 0) }],
  } as unknown as PhysicalPrinter;
}

const spool = (id: number, remaining: number, initial = 1000) =>
  ({ id, filament_id: null, initial_weight_g: initial, remaining_weight_g: remaining }) as UserSpool;

const job = (printerId: number, issues: string[] = []) =>
  ({
    id: printerId,
    physical_printer_id: printerId,
    usage_issues: issues.map((reason) => ({ reason, slot_index: null })),
    tracking_interrupted: false,
  }) as unknown as PrintJob;

function context(patch: Partial<FleetContext> = {}): FleetContext {
  return {
    spoolsById: new Map([[1, spool(1, 800)]]),
    lastJobs: new Map(),
    now: NOW,
    ...patch,
  };
}

const kinds = (printers: PhysicalPrinter[], patch?: Partial<FleetContext>) =>
  Object.fromEntries(
    fleetRows(printers, context(patch)).map((row) => [
      row.printer.id,
      { group: row.group, attention: row.attention.map((item) => item.kind) },
    ]),
  );

describe('printer fleet', () => {
  it('does not turn a closed OrcaSlicer into an alarm, but notices a print that went silent', () => {
    const rows = kinds([
      // Idle when it was last heard: silence is ordinary.
      printer({ id: 1, status: { state: 'idle', minutesAgo: 30 }, channel: 'silent' }),
      // Printing when it was last heard: the end of this print may never be counted.
      printer({ id: 2, status: { state: 'printing', minutesAgo: 30 }, channel: 'silent' }),
      // The same, but days ago: no longer news.
      printer({ id: 3, status: { state: 'printing', minutesAgo: 3 * 24 * 60 }, channel: 'silent' }),
      printer({ id: 4, channel: 'needs_action' }),
    ]);

    expect(rows[1]).toEqual({ group: 'silent', attention: [] });
    expect(rows[2]).toEqual({ group: 'silent', attention: ['lost_while_printing'] });
    expect(rows[3]).toEqual({ group: 'silent', attention: [] });
    expect(rows[4]).toEqual({ group: 'silent', attention: ['link_action'] });
  });

  it('warns while a print can still be saved from going uncounted', () => {
    const printing = { state: 'printing', minutesAgo: 0 };
    const rows = kinds([
      // Feeding from the slot that has a spool: fine, whatever the other slot holds.
      printer({ id: 1, status: printing, slots: [1, null], feedingSlot: 0 }),
      printer({ id: 2, status: printing, slots: [1, null], feedingSlot: 1 }),
      // The printer does not say which slot feeds: only "no spool anywhere" is certain.
      printer({ id: 3, status: printing, slots: [null, 1] }),
      printer({ id: 4, status: printing, slots: [null, null] }),
      // Nothing is being printed, so an empty slot is nobody's problem.
      printer({ id: 5, status: { state: 'idle', minutesAgo: 0 }, slots: [null] }),
      // Waiting for an answer on the printer's screen is still the print's business.
      printer({ id: 6, status: { state: 'attention', minutesAgo: 0 }, slots: [null] }),
    ]);

    expect(rows[1].attention).toEqual([]);
    expect(rows[2].attention).toEqual(['printing_without_spool']);
    expect(rows[3].attention).toEqual([]);
    expect(rows[4].attention).toEqual(['printing_without_spool']);
    expect(rows[5]).toEqual({ group: 'idle', attention: [] });
    expect(rows[6]).toEqual({ group: 'printing', attention: ['printing_without_spool'] });
  });

  it('promises no usage from a printer whose reader learns none, and asks for no spool there', () => {
    const readBy = (provider: string, capabilities: string[], lastObservationAt: string | null = ago(0)) => {
      const base = printer({ id: 1, status: { state: 'printing', minutesAgo: 0 }, slots: [null] });
      return {
        ...base,
        connectors: base.connectors.map((connector) => ({
          ...connector, active: true, provider, capabilities, last_observation_at: lastObservationAt,
        })),
      } as PhysicalPrinter;
    };
    const edgePrusa = readBy('prusalink', ['read', 'presence']);
    expect(usageIsNotCounted(edgePrusa)).toBe(true);
    expect(kinds([edgePrusa])[1].attention).toEqual([]);

    const edgeCreality = readBy('creality', ['read', 'presence', 'consumption']);
    expect(usageIsNotCounted(edgeCreality)).toBe(false);
    expect(kinds([edgeCreality])[1].attention).toEqual(['printing_without_spool']);

    // Not read yet: nothing is known. Klipper may be charged through its own Spoolman link.
    expect(usageIsNotCounted(readBy('prusalink', [], null))).toBe(false);
    expect(usageIsNotCounted(readBy('happy_hare', ['read', 'presence']))).toBe(false);
  });

  it('warns that nobody deducts while Klipper cannot reach FilamentHub', () => {
    const rows = kinds([
      printer({ id: 1, status: { state: 'idle', minutesAgo: 0, spoolmanConnected: false } }),
      printer({ id: 2, status: { state: 'idle', minutesAgo: 0, spoolmanConnected: true } }),
      // Unknown: the person's own Spoolman, or a printer that cannot say.
      printer({ id: 3, status: { state: 'idle', minutesAgo: 0 } }),
      // A printer gone silent already says the link is lost; this would be old news.
      printer({ id: 4, status: { state: 'idle', minutesAgo: 30, spoolmanConnected: false }, channel: 'silent' }),
    ]);

    expect(rows[1]).toEqual({ group: 'idle', attention: ['spoolman_disconnected'] });
    expect(rows[2].attention).toEqual([]);
    expect(rows[3].attention).toEqual([]);
    expect(rows[4].attention).toEqual([]);
  });

  it('calls a spool low by the person\'s own threshold and never by an unknown size', () => {
    const printers = [printer({ id: 1, slots: [1, 2, 3] })];
    const spoolsById = new Map([
      [1, spool(1, 150)],
      [2, spool(2, 150)],
      [3, spool(3, 0, 0)],
    ]);

    expect(kinds(printers, { spoolsById })[1].attention).toEqual([]);
    const rules = {
      default_threshold_g: 100,
      rules: [
        { id: 1, scope: 'spool' as const, spool_id: 2, material_key: null, threshold_g: 200, enabled: true },
      ],
    };
    const [row] = fleetRows(printers, context({ spoolsById, rules }));
    expect(row.attention).toEqual([
      { kind: 'low_filament', slotId: row.slots[1].slot.id, remainingG: 150 },
    ]);
  });

  it('puts what needs a hand first and counts every printer once', () => {
    const rows = fleetRows(
      [
        printer({ id: 1, status: { state: 'idle', minutesAgo: 0 } }),
        printer({ id: 2, status: { state: 'printing', minutesAgo: 0 }, feedingSlot: 0 }),
        printer({ id: 3, channel: null }),
        printer({ id: 4, status: { state: 'finished', minutesAgo: 0 } }),
        printer({ id: 5, status: { state: 'failed', minutesAgo: 0 } }),
      ],
      context({
        // Jobs arrive newest first: the older, clean job of printer 4 does not hide the new one.
        lastJobs: latestJobByPrinter([job(4, ['no_spool_assigned']), job(4), job(1)]),
      }),
    );

    expect(rows.map((row) => row.printer.id)).toEqual([5, 4, 2, 1, 3]);
    expect(fleetSummary(rows)).toEqual({
      total: 5,
      printing: 1,
      idle: 3,
      silent: 0,
      manual: 1,
      unset: 0,
      attention: 2,
    });
  });
});
