import { describe, expect, it } from 'vitest';

import type { PhysicalPrinter } from '../../api/client';
import {
  buildSlotsForFeed,
  candidateToDraft,
  connectionCheckPlan,
  draftFromPhysicalPrinter,
  draftNeedsAddress,
  makeIsSettled,
} from './onboardingTypes';

const typed = { connection: 'moonraker', endpoint: '192.168.1.60' } as const;

describe('what the connection step may say about a printer', () => {
  it('never calls a printer checked when nothing could ask it', () => {
    // An address typed by hand has no profile in OrcaSlicer to probe through.
    expect(connectionCheckPlan({ ...typed, route: 'orca' }, true)).toBe('unchecked');
    // FH Edge and the OctoPrint bridge connect on the next step.
    expect(connectionCheckPlan({ ...typed, route: 'edge' }, true)).toBe('unchecked');
    expect(connectionCheckPlan({ connection: 'octoprint', route: 'native', endpoint: '' }, true)).toBe('unchecked');
    // A plain browser has no plugin to ask through.
    expect(connectionCheckPlan({ ...typed, route: 'orca', connectionRef: 'ref-1' }, false)).toBe('unchecked');
  });

  it('probes only the connections the plugin probes at this step', () => {
    expect(connectionCheckPlan({ ...typed, route: 'orca', connectionRef: 'ref-1' }, true)).toBe('probe');
    // The plugin finds these printers but answers a probe for them "not
    // found", which the screen used to show as "printer not responding".
    for (const connection of ['bambu', 'prusalink', 'flashforge', 'creality', 'anycubic', 'sdcp', 'elegoo_mqtt'] as const) {
      expect(
        connectionCheckPlan({ connection, route: 'orca', endpoint: '', connectionRef: 'ref-1' }, true),
      ).toBe('unchecked');
    }
  });

  it('checks Klipper at a typed address when the plugin can look there', () => {
    expect(connectionCheckPlan({ ...typed, route: 'orca' }, true, true)).toBe('probe');
    // The other brands are linked after the card is saved, FH Edge is not the plugin.
    expect(connectionCheckPlan({ connection: 'anycubic', route: 'orca', endpoint: '192.168.1.60' }, true, true))
      .toBe('unchecked');
    expect(connectionCheckPlan({ ...typed, route: 'edge' }, true, true)).toBe('unchecked');
    expect(connectionCheckPlan({ ...typed, route: 'orca' }, false, true)).toBe('unchecked');
  });

  it('asks for an address only where a person types one', () => {
    expect(connectionCheckPlan({ connection: 'moonraker', route: 'orca', endpoint: ' ' }, true)).toBe('address');
    expect(connectionCheckPlan({ connection: 'moonraker', route: 'edge', endpoint: '' }, true)).toBe('address');
    expect(connectionCheckPlan({ connection: 'moonraker', route: 'manual', endpoint: '' }, true)).toBe('manual');
    // The plugin never sends the address of a printer it found: it stays on
    // the computer, so the page must neither show "address needed" nor wait
    // for one before the check.
    const found = candidateToDraft(
      { connectionRef: 'ref-1', label: 'Voron', physicalPrinterId: null, provider: 'moonraker' },
      [],
    );
    expect(found.endpoint).toBe('');
    expect(draftNeedsAddress(found)).toBe(false);
    expect(connectionCheckPlan(found, true)).toBe('probe');
  });
});

describe('a printer opened again', () => {
  const reopened = (provider: string, kind: string, slotKind: string) => draftFromPhysicalPrinter({
    id: 4, name: 'Printer', printer_profile_ids: [], reports_feed: false,
    material_systems: [{ provider, kind, slots: [0, 1, 2, 3].map((index) => ({
      id: index, provider_index: index, kind: slotKind, label: null, active: true,
      assignment: null, assignment_revision: 0,
    })) }],
  } as unknown as PhysicalPrinter);

  it('keeps the numbers the printer shows: these labels are saved back', () => {
    expect(reopened('happy_hare', 'mmu', 'slot').slots.map((slot) => slot.label)).toEqual(['0', '1', '2', '3']);
    expect(reopened('flashforge', 'mmu', 'slot').slots.map((slot) => slot.label)).toEqual(['1', '2', '3', '4']);
  });

  it('is shown with its own protocol, and through FH Edge when Edge reads it', () => {
    expect(reopened('sdcp', 'mmu', 'slot')).toMatchObject({ connection: 'sdcp', route: 'orca' });
    expect(draftFromPhysicalPrinter({
      id: 4, name: 'K1C', printer_profile_ids: [], reports_feed: true,
      material_systems: [{ provider: 'creality', kind: 'mmu', slots: [] }],
      connectors: [{ transport: 'edge_agent', active: true }],
    } as unknown as PhysicalPrinter)).toMatchObject({ connection: 'creality', route: 'edge' });
  });

  it('is known by its feed unit once the printer has listed the slots', () => {
    // The card was added as a single spool; the printer then listed a CFS.
    expect(reopened('creality', 'direct_feed', 'slot')).toMatchObject({ feedKind: 'cfs', slotCount: 4 });
    expect(reopened('bambu', 'direct_feed', 'slot').feedKind).toBe('ams');
    expect(reopened('creality', 'direct_feed', 'external').feedKind).not.toBe('cfs');
  });

  it('counts gates and tool heads as slots', () => {
    expect(reopened('happy_hare', 'mmu', 'gate').slotCount).toBe(4);
    expect(reopened('manual', 'multi_tool', 'tool').slotCount).toBe(4);
  });
});

describe('what charges the spools of a saved printer', () => {
  const saved = (provider: string, transport: string) => ({
    id: 5, name: 'Printer', printer_profile_ids: [], reports_feed: true,
    material_systems: [{ provider, kind: 'direct_feed', slots: [] }],
    connectors: [{ transport, active: true }],
  } as unknown as PhysicalPrinter);

  it('is named by the program that reads the printer', () => {
    expect(draftFromPhysicalPrinter(saved('creality', 'edge_agent')).accountingMode).toBe('edge');
    expect(draftFromPhysicalPrinter(saved('creality', 'orca_plugin_lan')).accountingMode).toBe('plugin');
  });
});

describe('the make of a saved printer', () => {
  const printer = (provider: string, connectors: object[], reports_feed = false) => ({
    id: 5, name: 'Printer', reports_feed, material_systems: [{ id: 9, provider, slots: [] }],
    connectors: connectors.map((connector) => ({
      material_system_id: 9, active: true, source_instance_id: null, last_seen_at: null, ...connector,
    })),
  } as unknown as PhysicalPrinter);

  it('can be put right until the printer has answered, and not after', () => {
    // The site records the link when it issues the one-time code; a failed
    // attempt leaves such a link behind.
    expect(makeIsSettled(printer('creality', [{}]))).toBe(false);
    expect(makeIsSettled(printer('creality', [{ source_instance_id: 'orca-1' }]))).toBe(true);
    expect(makeIsSettled(printer('creality', [{ last_seen_at: '2026-12-23T10:00:00Z', active: false }]))).toBe(true);
    expect(makeIsSettled(printer('creality', [], true))).toBe(true);
    // A printer kept by hand may become any make once its old link is gone.
    expect(makeIsSettled(printer('manual', [{ source_instance_id: 'orca-1', active: false }]))).toBe(false);
  });
});

describe('the Kobra X built-in feeder', () => {
  it('takes the slot numbers the plugin reports and is recognised when opened again', () => {
    const slots = buildSlotsForFeed('anycubic_built_in', 1, false);
    expect(slots.map((slot) => [slot.providerIndex, slot.label])).toEqual([
      [16, 'Built-in slot 1'], [17, 'Built-in slot 2'], [18, 'Built-in slot 3'], [19, 'Built-in slot 4'],
    ]);
    const printer = {
      id: 3, name: 'Kobra X', printer_profile_ids: [], reports_feed: false,
      material_systems: [{ provider: 'anycubic', slots: slots.map((slot, id) => ({
        id, provider_index: slot.providerIndex, kind: 'slot', label: slot.label, active: true,
        assignment: null, assignment_revision: 0,
      })) }],
    } as unknown as PhysicalPrinter;
    const draft = draftFromPhysicalPrinter(printer);
    expect(draft.feedKind).toBe('anycubic_built_in');
    expect(draft.slotCount).toBe(4);
  });
});
