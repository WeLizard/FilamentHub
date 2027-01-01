import type { ReactElement, ReactNode } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render as renderBase, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { GateState, MaterialSlot, UserSpool } from '../../api/client';
import { GateMapGrid } from './GateMapGrid';

// ShownName reads the public substitutes table. Keep the grid test offline.
vi.mock('../../api/client', () => ({
  textModerationAPI: { publicSubstitutes: async () => [] },
}));

function Providers({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}
const render = (ui: ReactElement) => renderBase(ui, { wrapper: Providers });

// What the slot asks the 3D spool to draw; the spool itself is drawn as usual.
const spoolArt = vi.hoisted(() => vi.fn());
vi.mock('../materials/BlenderSpoolVisual', async (importOriginal) => {
  const { BlenderSpoolVisual } = await importOriginal<typeof import('../materials/BlenderSpoolVisual')>();
  return {
    BlenderSpoolVisual: (props: Parameters<typeof BlenderSpoolVisual>[0]) => {
      spoolArt(props.multicolor ?? null);
      return BlenderSpoolVisual(props);
    },
  };
});

const FRESH_SOURCE_TS = new Date().toISOString();

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { language: 'en' },
  }),
}));

const gate: GateState = {
  id: 30,
  gate_index: 0,
  preset_id: null,
  spool_id: 40,
  hh_material: null,
  hh_color_hex: null,
  hh_status: null,
  source: 'web_manual',
  source_ts: '2026-07-30T00:00:00Z',
  is_active: true,
  updated_at: '2026-07-30T00:00:00Z',
};

const assignedSpool: UserSpool = {
  id: 40,
  user_id: 1,
  filament_id: 50,
  filament: {
    id: 50,
    name: 'Signal Red',
    material_type: 'PLA',
    color_name: 'Red',
    color_hex: 'FF0000',
    brand_name: 'Example',
    price_per_kg: null,
    currency: null,
    required_nozzle_hrc: null,
  },
  initial_weight_g: 1000,
  used_weight_g: 100,
  remaining_weight_g: 900,
  remaining_pct: 90,
  price: null,
  currency: null,
  state: 'active',
  source: 'manual',
  lot_nr: null,
  comment: null,
  created_at: '2026-07-30T00:00:00Z',
  updated_at: '2026-07-30T00:00:00Z',
  last_used_at: null,
  extra: null,
};

function observedSlot(
  assignment: MaterialSlot['assignment'],
  status: number,
  material: string | null,
  colorHex: string | null,
): MaterialSlot {
  return {
    id: 10,
    provider_index: 0,
    label: null,
    kind: 'slot',
    active: true,
    assignment_revision: 0,
    assignment,
    legacy_projection: {
      gate_state_id: 30,
      preset_id: assignment?.preset_id ?? null,
      spool_id: assignment?.spool_id ?? null,
      source: 'hh_snapshot',
      source_ts: FRESH_SOURCE_TS,
      is_active: true,
      hh_material: material,
      hh_color_hex: colorHex,
      hh_status: status,
      updated_at: FRESH_SOURCE_TS,
    },
  };
}

describe('GateMapGrid material slots', () => {
  it('draws the remaining portion as a ring while keeping the slot clickable', () => {
    const onGateClick = vi.fn();
    const slot = observedSlot(null, 1, null, null);
    const { container } = render(
      <GateMapGrid
        spoolDisplay="ring"
        slots={[slot]}
        gates={[gate]}
        presets={{}}
        spools={[{ ...assignedSpool, remaining_weight_g: 418, remaining_pct: 42 }]}
        onGateClick={onGateClick}
      />,
    );

    const arc = container.querySelector('circle[stroke-dashoffset]');
    expect(arc).not.toBeNull();
    expect(Number(arc?.getAttribute('stroke-dashoffset')) / Number(arc?.getAttribute('stroke-dasharray')))
      .toBeCloseTo(0.58);
    expect(screen.getByText('418g · 42%')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button'));
    expect(onGateClick).toHaveBeenCalledWith(gate, slot);
  });

  it('lets eight gates and bypass share a centered wide row without changing their order', () => {
    const slots = Array.from({ length: 8 }, (_, provider_index): MaterialSlot => ({
      id: provider_index + 1,
      provider_index,
      label: null,
      kind: 'gate',
      active: true,
      assignment_revision: 0,
      assignment: null,
      legacy_projection: null,
    }));
    slots.push({
      id: 99,
      provider_index: 1023,
      label: null,
      kind: 'bypass',
      active: true,
      assignment_revision: 0,
      assignment: null,
      legacy_projection: null,
    });

    const { container } = render(
      <GateMapGrid
        slots={slots}
        gates={[]}
        presets={{}}
        spools={[]}
        onGateClick={vi.fn()}
      />,
    );

    const scroller = container.firstElementChild as HTMLElement;
    const grid = scroller.firstElementChild as HTMLElement;
    expect(scroller).toHaveClass('min-w-0');
    expect(scroller).not.toHaveClass('overflow-x-auto');
    expect(grid.style.gridTemplateColumns).toBe('repeat(9, minmax(0, 7rem))');
    expect(grid).toHaveClass('justify-center');
    expect(grid.style.minWidth).toBe('');
    expect(grid).not.toHaveClass('xl:grid-cols-8', 'xl:grid-cols-9');
    expect(Array.from(container.querySelectorAll('button'), (button) => button.title)).toEqual([
      '0', '1', '2', '3', '4', '5', '6', '7', 'presetSlots.route.bypass',
    ]);
  });

  it('starts a centered second row only after the ninth slot', () => {
    const slots = Array.from({ length: 10 }, (_, provider_index): MaterialSlot => ({
      id: provider_index + 1,
      provider_index,
      label: null,
      kind: 'gate',
      active: true,
      assignment_revision: 0,
      assignment: null,
      legacy_projection: null,
    }));
    const { container } = render(
      <GateMapGrid
        slots={slots}
        gates={[]}
        presets={{}}
        spools={[]}
        onGateClick={vi.fn()}
      />,
    );

    const grid = container.firstElementChild?.firstElementChild as HTMLElement;
    const buttons = container.querySelectorAll('button');
    expect(grid.style.gridTemplateColumns).toBe('repeat(9, minmax(0, 7rem))');
    expect(buttons[8].style.gridColumnStart).toBe('');
    expect(buttons[9].style.gridColumnStart).toBe('5');
  });

  it('contains a long external-spool name inside its card', () => {
    const label = 'External spool with a deliberately long user-visible name';
    render(
      <GateMapGrid
        slots={[{
          id: 99,
          provider_index: 255,
          label,
          kind: 'external',
          active: true,
          assignment_revision: 0,
          assignment: null,
          legacy_projection: null,
        }]}
        gates={[]}
        presets={{}}
        spools={[]}
        onGateClick={vi.fn()}
      />,
    );

    const route = screen.getByRole('button', { name: label });
    expect(route).toHaveAttribute('title', label);
    expect(route.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
  });

  it('shows Happy Hare bypass as a named observed route instead of gate 1023', () => {
    const onGateClick = vi.fn();
    const bypass: MaterialSlot = {
      id: 99,
      provider_index: 1023,
      label: null,
      kind: 'bypass',
      active: true,
      assignment_revision: 0,
      assignment: null,
      observation: {
        source: 'happy_hare_moonraker',
        observed_at: FRESH_SOURCE_TS,
        received_at: FRESH_SOURCE_TS,
        present: true,
        active_feed: true,
        material: null,
        color_hex: null,
        remaining_percent: null,
        remaining_grams: null,
      },
      legacy_projection: null,
    };

    render(
      <GateMapGrid
        slots={[bypass]}
        gates={[]}
        presets={{}}
        spools={[]}
        onGateClick={onGateClick}
      />,
    );

    expect(screen.getByRole('button', { name: 'presetSlots.route.bypass' })).toBeInTheDocument();
    expect(screen.getByText('presetSlots.route.bypassSelectedLoaded')).toBeInTheDocument();
    expect(screen.queryByText('1023')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'presetSlots.route.bypass' }));
    expect(onGateClick).toHaveBeenCalledWith(null, bypass);
  });

  it('keeps the assigned spool visible when Happy Hare has no separate snapshot', () => {
    const onGateClick = vi.fn();
    const slot: MaterialSlot = {
      id: 10,
      provider_index: 0,
      label: null,
      kind: 'slot',
      active: true,
      assignment_revision: 0,
      assignment: {
        id: 20,
        preset_id: null,
        spool_id: 40,
        source: 'web_manual',
        source_ts: '2026-07-30T00:00:00Z',
        active: true,
      },
      legacy_projection: {
        gate_state_id: 30,
        preset_id: null,
        spool_id: 40,
        source: 'web_manual',
        source_ts: '2026-07-30T00:00:00Z',
        is_active: true,
        hh_material: null,
        hh_color_hex: null,
        hh_status: null,
        updated_at: '2026-07-30T00:00:00Z',
      },
    };

    render(
      <GateMapGrid
        slots={[slot]}
        gates={[gate]}
        presets={{}}
        spools={[assignedSpool]}
        onGateClick={onGateClick}
      />,
    );

    expect(screen.getByText('PLA')).toBeInTheDocument();
    expect(screen.getByText('Example Signal Red')).toBeInTheDocument();
    expect(screen.queryByText('Happy Hare')).not.toBeInTheDocument();
    expect(screen.queryByText('presetSlots.observation.noData')).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('PLA'));
    expect(onGateClick).toHaveBeenCalledWith(gate, slot);
  });

  it('does not repeat a printer-reported spool that is already the desired spool', () => {
    const slot: MaterialSlot = {
      id: 10,
      provider_index: 0,
      label: null,
      kind: 'gate',
      active: true,
      assignment_revision: 0,
      assignment: {
        id: 20,
        preset_id: null,
        spool_id: 40,
        source: 'web_manual',
        source_ts: FRESH_SOURCE_TS,
        active: true,
      },
      observation: {
        source: 'happy_hare_moonraker',
        observed_at: FRESH_SOURCE_TS,
        received_at: FRESH_SOURCE_TS,
        present: true,
        active_feed: true,
        spool_id: 40,
        spool_identity_known: true,
        material: 'PLA',
        color_hex: 'FF0000',
        remaining_percent: null,
        remaining_grams: null,
      },
      legacy_projection: null,
    };

    render(
      <GateMapGrid
        slots={[slot]}
        gates={[]}
        presets={{}}
        spools={[assignedSpool]}
        onGateClick={vi.fn()}
      />,
    );

    expect(screen.getByText('Example Signal Red')).toBeInTheDocument();
    expect(screen.queryByText('presetSlots.happyHare.observedSpool')).not.toBeInTheDocument();
  });

  it('keeps a different identified printer spool visible as conflict evidence', () => {
    const observedSpool = { ...assignedSpool, id: 41 };
    const slot: MaterialSlot = {
      id: 10,
      provider_index: 0,
      label: null,
      kind: 'gate',
      active: true,
      assignment_revision: 0,
      assignment: {
        id: 20,
        preset_id: null,
        spool_id: 40,
        source: 'web_manual',
        source_ts: FRESH_SOURCE_TS,
        active: true,
      },
      observation: {
        source: 'happy_hare_moonraker',
        observed_at: FRESH_SOURCE_TS,
        received_at: FRESH_SOURCE_TS,
        present: true,
        active_feed: true,
        spool_id: 41,
        spool_identity_known: true,
        material: 'PLA',
        color_hex: 'FF0000',
        remaining_percent: null,
        remaining_grams: null,
      },
      legacy_projection: null,
    };

    render(
      <GateMapGrid
        slots={[slot]}
        gates={[]}
        presets={{}}
        spools={[assignedSpool, observedSpool]}
        onGateClick={vi.fn()}
      />,
    );

    expect(screen.getByText('presetSlots.happyHare.observedSpool')).toBeInTheDocument();
  });

  it('shows provider-neutral tag evidence without turning it into desired state', () => {
    const slot: MaterialSlot = {
      id: 11,
      provider_index: 0,
      label: 'Gate 0',
      kind: 'gate',
      active: true,
      assignment_revision: 0,
      assignment: null,
      legacy_projection: null,
      observation: {
        source: 'edge_happy_hare',
        observed_at: FRESH_SOURCE_TS,
        received_at: FRESH_SOURCE_TS,
        present: true,
        active_feed: false,
        spool_id: null,
        spool_identity_known: false,
        tag_uid: 'DEADBEEF',
        tag_technology: 'unknown',
        tag_format: null,
        tag_match_status: 'unlinked',
        material: null,
        color_hex: null,
        remaining_percent: null,
        remaining_grams: null,
      },
    };

    const onLinkSpool = vi.fn();
    const onGateClick = vi.fn();
    const view = render(
      <GateMapGrid
        slots={[slot]}
        gates={[]}
        presets={{}}
        spools={[]}
        onGateClick={onGateClick}
        onLinkSpool={onLinkSpool}
      />,
    );

    expect(screen.getByText(/spoolTags\.observation\.unlinked/).closest('[title]')).toHaveAttribute(
      'title',
      'DEADBEEF',
    );
    expect(slot.assignment).toBeNull();
    expect(screen.queryByRole('button', { name: 'spoolTags.linkSlot' })).not.toBeInTheDocument();

    const bambuSlot = { ...slot, label: 'AMS 1 · 1', kind: 'slot' };
    view.rerender(<GateMapGrid provider="bambu" slots={[bambuSlot]} gates={[]} presets={{}}
      spools={[]} onGateClick={onGateClick} onLinkSpool={onLinkSpool} />);
    fireEvent.click(screen.getByRole('button', { name: 'spoolTags.linkSlot' }));
    expect(onLinkSpool).toHaveBeenCalledWith(bambuSlot, 'DEADBEEF', '1');
    expect(onGateClick).not.toHaveBeenCalled();

    const oldSlot = { ...bambuSlot, observation: {
      ...bambuSlot.observation!, received_at: '2025-01-01T00:00:00Z',
    } };
    view.rerender(<GateMapGrid provider="bambu" slots={[oldSlot]} gates={[]} presets={{}}
      spools={[]} onGateClick={onGateClick} onLinkSpool={onLinkSpool} />);
    expect(screen.queryByRole('button', { name: 'spoolTags.linkSlot' })).not.toBeInTheDocument();
  });

  it('shows a printer-reported empty state without hiding the desired spool', () => {
    const onGateClick = vi.fn();
    const observedEmptyGate: GateState = {
      ...gate,
      hh_status: 0,
      source: 'hh_snapshot',
      source_ts: FRESH_SOURCE_TS,
    };
    const slot = observedSlot(
      {
        id: 20,
        preset_id: 77,
        spool_id: 40,
        source: 'web_manual',
        source_ts: '2026-07-30T00:00:00Z',
        active: true,
      },
      0,
      null,
      null,
    );

    render(
      <GateMapGrid
        provider="happy_hare"
        slots={[slot]}
        gates={[observedEmptyGate]}
        presets={{
          77: {
            id: 77,
            name: 'Voron PETG 0.20',
            extruder_temp: 240,
            bed_temp: 80,
          },
        }}
        spools={[assignedSpool]}
        onGateClick={onGateClick}
      />,
    );

    expect(screen.getByText('presetSlots.hhStatus.empty')).toBeInTheDocument();
    expect(screen.getByText('presetSlots.hhStatus.empty').closest('[title]')).toHaveAttribute(
      'title',
      'presetSlots.observation.conflict.assigned_but_observed_empty presetSlots.hhStatus.emptyTooltip',
    );
    expect(screen.getByText('Example Signal Red')).toBeInTheDocument();
    expect(screen.getByText('Voron PETG 0.20')).toBeInTheDocument();
    fireEvent.click(screen.getByText('presetSlots.hhStatus.empty'));
    expect(onGateClick).toHaveBeenCalledWith(observedEmptyGate, slot);
  });

  it('offers spool identification for material reported without a known spool', () => {
    const unassignedGate: GateState = {
      ...gate,
      spool_id: null,
      hh_material: 'PETG',
      hh_color_hex: '00FF00',
      hh_status: 1,
      source: 'hh_snapshot',
      source_ts: FRESH_SOURCE_TS,
    };
    const slot = observedSlot(null, 1, 'PETG', '00FF00');

    render(
      <GateMapGrid
        slots={[slot]}
        gates={[unassignedGate]}
        presets={{}}
        spools={[]}
        onGateClick={vi.fn()}
      />,
    );

    expect(screen.getByText('PETG')).toBeInTheDocument();
    expect(screen.getByText('presetSlots.assignment.unknownSpool')).toBeInTheDocument();
    expect(screen.queryByText('presetSlots.observation.action.observed_loaded_without_spool'))
      .not.toBeInTheDocument();
    expect(screen.queryByText('presetSlots.assignment.notAssigned')).not.toBeInTheDocument();
    expect(screen.queryByText('presetSlots.identifySpool')).not.toBeInTheDocument();
    expect(screen.queryByText('presetSlots.hhStatus.spool')).not.toBeInTheDocument();
  });

  it('shows the printer\'s own filament name under the spool and keeps the type in the badge', () => {
    const slot: MaterialSlot = {
      ...observedSlot(null, 1, null, null),
      legacy_projection: null,
      observation: {
        source: 'bambu_lan_mqtt',
        observed_at: FRESH_SOURCE_TS,
        received_at: FRESH_SOURCE_TS,
        present: true,
        active_feed: false,
        material: 'PLA',
        material_name: 'PLA Matte',
        color_hex: '2E7D32',
        remaining_percent: 70,
        remaining_grams: null,
      },
    };

    render(
      <GateMapGrid slots={[slot]} gates={[]} presets={{}} spools={[]} onGateClick={vi.fn()} />,
    );

    expect(screen.getByText('PLA')).toBeInTheDocument();
    expect(screen.getByText('PLA Matte')).toBeInTheDocument();
  });

  it('names Happy Hare in a slot tooltip only on a Happy Hare printer', () => {
    const slot: MaterialSlot = {
      ...observedSlot(null, 1, null, null),
      legacy_projection: null,
      observation: {
        source: 'bambu_lan_mqtt',
        observed_at: FRESH_SOURCE_TS,
        received_at: FRESH_SOURCE_TS,
        present: true,
        active_feed: false,
        material: 'PLA',
        color_hex: '2E7D32',
        remaining_percent: null,
        remaining_grams: null,
      },
    };
    const grid = (provider: string) => (
      <GateMapGrid provider={provider} slots={[slot]} gates={[]} presets={{}} spools={[]} onGateClick={vi.fn()} />
    );

    const view = render(grid('bambu'));
    expect(screen.getByText('PLA').closest('[title]')?.getAttribute('title')).toContain(
      'presetSlots.observation.loadedTooltip',
    );
    view.rerender(grid('happy_hare'));
    expect(screen.getByText('PLA').closest('[title]')?.getAttribute('title')).toContain(
      'presetSlots.hhStatus.spoolTooltip',
    );
  });

  it('draws an assigned spool in the colours of its filament, not in those the printer lists', () => {
    const catalog = { color_type: 'gradient' as const, colors: ['#FF0000', '#00FF00', '#0000FF'] };
    render(
      <GateMapGrid
        slots={[{
          ...observedSlot(null, 1, null, null),
          legacy_projection: null,
          assignment: {
            id: 20, preset_id: null, spool_id: 40, source: 'web_manual', source_ts: FRESH_SOURCE_TS, active: true,
          },
          observation: {
            source: 'moonraker', observed_at: FRESH_SOURCE_TS, received_at: FRESH_SOURCE_TS, present: true,
            active_feed: false, material: 'PLA', color_hex: 'FFD54F', color_hexes: ['FFD54F', '1E88E5'],
            remaining_percent: null, remaining_grams: null,
          },
        }]}
        gates={[]}
        presets={{}}
        spools={[{
          ...assignedSpool,
          filament: { ...assignedSpool.filament!, visual_settings: { ...catalog, finish: 'silk' } },
        }]}
        onGateClick={vi.fn()}
      />,
    );

    expect(spoolArt).toHaveBeenLastCalledWith(catalog);
  });

  it('shows every colour of a spool of several colours in the badge', () => {
    const slot = (colorHex: string, colorHexes: string[] | null, index = 1): MaterialSlot => ({
      ...observedSlot(null, index, null, null),
      id: 10 + index,
      provider_index: index,
      legacy_projection: null,
      observation: {
        source: 'moonraker',
        observed_at: FRESH_SOURCE_TS,
        received_at: FRESH_SOURCE_TS,
        present: true,
        active_feed: false,
        material: 'PLA',
        color_hex: colorHex,
        color_hexes: colorHexes,
        remaining_percent: null,
        remaining_grams: null,
      },
    });

    const { container } = render(
      <GateMapGrid
        slots={[
          slot('FFD54F', ['FFD54F', '1E88E5'], 1),
          // A list that does not start with the slot's colour is not shown.
          slot('E53935', ['003776', 'FFFFFF'], 2),
        ]}
        gates={[]}
        presets={{}}
        spools={[]}
        onGateClick={vi.fn()}
      />,
    );
    expect(spoolArt.mock.calls.slice(-2).map(([multicolor]) => multicolor)).toEqual([
      { color_type: 'two', colors: ['#FFD54F', '#1E88E5'] },
      null,
    ]);

    const dots = [...container.querySelectorAll('[data-slot-colour]')].map(
      (dot) => (dot as HTMLElement).dataset.slotColour,
    );
    expect(dots).toEqual(['#FFD54F', '#1E88E5', '#E53935']);
  });

  it('shows user-facing availability without exposing the internal Happy Hare buffer state', () => {
    const bufferedGate: GateState = {
      ...gate,
      spool_id: null,
      hh_material: 'PLA',
      hh_status: 2,
      source: 'hh_snapshot',
      source_ts: FRESH_SOURCE_TS,
    };
    const view = render(
      <GateMapGrid
        provider="happy_hare"
        slots={[observedSlot(null, 2, 'PLA', null)]}
        gates={[bufferedGate]}
        presets={{}}
        spools={[]}
        onGateClick={vi.fn()}
      />,
    );

    expect(screen.getByText('PLA')).toBeInTheDocument();
    expect(screen.queryByText('presetSlots.hhStatus.buffer')).not.toBeInTheDocument();
    expect(screen.getByText('PLA').closest('[title]')).toHaveAttribute(
      'title',
      'presetSlots.observation.conflict.observed_loaded_without_spool presetSlots.hhStatus.bufferTooltip',
    );

    view.rerender(
      <GateMapGrid
        slots={[observedSlot(null, 2, null, null)]}
        gates={[{ ...bufferedGate, hh_material: null }]}
        presets={{}}
        spools={[]}
        onGateClick={vi.fn()}
      />,
    );
    expect(screen.getByText('presetSlots.hhStatus.loaded')).toBeInTheDocument();
  });

  it('does not invent provider telemetry from a Spoolman-compatible assignment', () => {
    const slot: MaterialSlot = {
      id: 10,
      provider_index: 0,
      label: null,
      kind: 'slot',
      active: true,
      assignment_revision: 0,
      assignment: {
        id: 20,
        preset_id: null,
        spool_id: 40,
        source: 'hh_snapshot',
        source_ts: FRESH_SOURCE_TS,
        active: true,
      },
      legacy_projection: {
        gate_state_id: 30,
        preset_id: null,
        spool_id: 40,
        source: 'hh_snapshot',
        source_ts: FRESH_SOURCE_TS,
        is_active: true,
        hh_material: null,
        hh_color_hex: null,
        hh_status: null,
        updated_at: FRESH_SOURCE_TS,
      },
    };

    render(
      <GateMapGrid
        slots={[slot]}
        gates={[{ ...gate, source: 'hh_snapshot' }]}
        presets={{}}
        spools={[assignedSpool]}
        onGateClick={vi.fn()}
      />,
    );

    expect(screen.queryByText('presetSlots.hhStatus.spool')).not.toBeInTheDocument();
    expect(screen.queryByText('presetSlots.observation.noData')).not.toBeInTheDocument();
  });

  it('marks a slot when fresh sources disagree before it is opened', () => {
    const slot: MaterialSlot = {
      ...observedSlot(null, 1, 'PLA', '3366FF'),
      observation: {
        source: 'happy_hare_edge',
        observed_at: FRESH_SOURCE_TS,
        received_at: FRESH_SOURCE_TS,
        present: true,
        active_feed: false,
        material: 'PLA',
        color_hex: '3366FF',
        remaining_percent: null,
        remaining_grams: null,
      },
      source_conflict: {
        code: 'sources_disagree',
        fields: ['material'],
        sources: ['happy_hare_edge', 'happy_hare_moonraker'],
      },
    };

    render(
      <GateMapGrid
        provider="happy_hare"
        slots={[slot]}
        gates={[]}
        presets={{}}
        spools={[]}
        onGateClick={vi.fn()}
      />,
    );

    const indicator = screen.getByTitle(
      'presetSlots.sourceConflict.slotIndicator presetSlots.hhStatus.spoolTooltip',
    );
    expect(indicator).toHaveAttribute('aria-label', 'presetSlots.sourceConflict.slotIndicator');
    expect(indicator).not.toHaveClass('@max-[5rem]:hidden');
    expect(indicator.querySelector('.lucide-triangle-alert')).toBeInTheDocument();
  });
});
