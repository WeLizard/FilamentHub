import type { GateState, MaterialSlot, PhysicalPrinter, UserSpool } from '../api/client';

export type MaterialSlotConflict =
  | 'assigned_but_observed_empty'
  | 'observed_loaded_without_spool'
  | 'observed_details_differ'
  | 'observed_spool_differs'
  | 'observed_spool_unknown'
  | null;

export type MaterialSlotObservationState = 'none' | 'unknown' | 'empty' | 'loaded' | 'buffer';

export const MATERIAL_SLOT_OBSERVATION_FRESH_MS = 5 * 60_000;

type SlotIdentity = Pick<MaterialSlot, 'kind' | 'label' | 'provider_index'>;
type Translate = (key: string, options?: Record<string, unknown>) => string;

/**
 * The slot's number as the printer itself shows it. Every feed is stored by an
 * index from 0, but only Happy Hare counts its gates that way and tool heads are
 * T0, T1; all other printers count their slots from 1.
 */
export function materialSlotNumber(slot: SlotIdentity, provider: string | undefined): string {
  const named = /^(?:(?:Slot|Gate) )?(\d+)$/.exec(slot.label?.trim() ?? '');
  if (provider === 'happy_hare' || slot.kind === 'gate') return String(slot.provider_index);
  if (named) return named[1];
  // Prusa XL numbers its heads from 1 on the screen.
  if (slot.kind === 'tool' && provider !== 'prusalink') return `T${slot.provider_index}`;
  return String(slot.provider_index + 1);
}

/** The slot's own name when it has one, otherwise its number. */
export function materialSlotOwnLabel(slot: SlotIdentity, provider: string | undefined): string {
  const label = slot.label?.trim();
  return label && !/^(?:(?:Slot|Gate) )?\d+$/.test(label) ? label : materialSlotNumber(slot, provider);
}

// A slot of a feed unit, as the readers name it: "CFS 1 slot 2".
const UNIT_SLOT = /^(CFS|ACE|CANVAS|Box) (\d+) slot (\d+)$/;
const BUILT_IN_SLOT = /^Built-in slot (\d+)$/;

/** What a slot's cell shows; readers name units and outer paths in English. */
export function materialSlotLabel(
  slot: SlotIdentity,
  provider: string | undefined,
  t: Translate,
): string {
  if (slot.kind === 'bypass') return t('presetSlots.route.bypass');
  const unit = slot.label ? UNIT_SLOT.exec(slot.label) : null;
  if (unit) return `${unit[1]} ${unit[2]} · ${unit[3]}`;
  const builtIn = slot.label ? BUILT_IN_SLOT.exec(slot.label) : null;
  if (builtIn) return t('presetSlots.route.builtInSlot', { n: Number(builtIn[1]) });
  if (slot.kind === 'external' && (!slot.label || /^(?:External spool(?: \d+)?|Spool)$/.test(slot.label))) {
    return t('presetSlots.route.external');
  }
  return materialSlotOwnLabel(slot, provider);
}

/** The slot named in a sentence: a bare number needs the word "slot" before it. */
export function materialSlotName(
  slot: SlotIdentity,
  provider: string | undefined,
  t: Translate,
): string {
  const label = materialSlotLabel(slot, provider, t);
  return /^\d+$/.test(label) ? t('printJobs.usageSegments.slot', { index: label }) : label;
}

/** The name of the slot a print report refers to by its index. */
export function printerSlotName(
  printer: Pick<PhysicalPrinter, 'material_systems'>,
  slotIndex: number,
  t: Translate,
): string {
  for (const system of printer.material_systems) {
    const slot = system.slots.find((item) => item.provider_index === slotIndex);
    if (slot) return materialSlotName(slot, system.provider, t);
  }
  // The feed was changed after that print: its slot is gone, its number is not.
  return materialSlotName(
    { kind: 'slot', label: null, provider_index: slotIndex },
    printer.material_systems[0]?.provider,
    t,
  );
}

type LabelledSlot = Pick<MaterialSlot, 'id' | 'kind' | 'label' | 'provider_index'>;

/**
 * The label for a tight place. Slots of a unit are named "AMS 1 · 2"; among the
 * slots of one feed system the running number says the same in one character.
 */
export function materialSlotShortLabel(
  slot: LabelledSlot,
  systemSlots: readonly LabelledSlot[],
  provider: string | undefined,
  t: Translate,
): string {
  const label = materialSlotLabel(slot, provider, t);
  // A cell is too narrow for "Built-in · N": like an AMS slot it shows the
  // number, and the full name stays in the slot dialog.
  const builtIn = provider === 'anycubic' && slot.kind === 'slot'
    ? BUILT_IN_SLOT.exec(slot.label ?? '')
    : null;
  if (builtIn) return builtIn[1];
  if (slot.kind !== 'slot' || !/^(?:AMS|CFS|ACE|CANVAS|Box)\s+\d+\s*[·-]\s*\d+$/.test(label)) {
    return label;
  }
  const regular = systemSlots
    .filter((item) => item.kind === 'slot')
    .sort((left, right) => left.provider_index - right.provider_index || left.id - right.id);
  // A Kobra X with an ACE has two slots number 1: there the unit is named too.
  if (regular.some((item) => BUILT_IN_SLOT.test(item.label ?? ''))) return label;
  return String(regular.findIndex((item) => item.id === slot.id) + 1);
}

export function presentSlotTagObservation(slot: MaterialSlot | undefined, now: number) {
  const observation = slot?.observation;
  if (!slot?.active || slot.kind === 'external' || slot.kind === 'bypass' || slot.displayed === false
    || slot.source_conflict || !observation?.tag_uid || observation.present !== true) return null;
  const receivedAt = Date.parse(observation.received_at);
  const age = now - receivedAt;
  return age >= -60_000 && age <= MATERIAL_SLOT_OBSERVATION_FRESH_MS ? observation : null;
}

export interface MaterialSlotComparison {
  desiredPresetId: number | null;
  desiredSpoolId: number | null;
  observationState: MaterialSlotObservationState;
  observedMaterial: string | null;
  observedColorHex: string | null;
  conflict: MaterialSlotConflict;
}

function normalizeMaterial(value: string | null | undefined): string | null {
  const normalized = value?.trim().replace(/\s+/g, ' ').toLocaleUpperCase();
  return normalized || null;
}

function normalizeHex(value: string | null | undefined): string | null {
  const normalized = value?.trim().replace(/^#/, '').toLocaleUpperCase();
  return normalized && /^[0-9A-F]{6}$/.test(normalized) ? normalized : null;
}

function observationState(
  slot: MaterialSlot,
  now: number,
): MaterialSlotObservationState {
  const normalized = slot.observation;
  if (normalized) {
    const receivedAt = new Date(normalized.received_at).getTime();
    const age = now - receivedAt;
    if (
      !Number.isFinite(receivedAt)
      || age > MATERIAL_SLOT_OBSERVATION_FRESH_MS
      || age < -60_000
    ) {
      return 'none';
    }
    if (normalized.present === false) return 'empty';
    if (
      normalized.present === true
      || normalized.material != null
      || normalized.color_hex != null
    ) {
      return 'loaded';
    }
    return 'unknown';
  }
  const observation = slot.legacy_projection;
  if (observation?.source !== 'hh_snapshot') return 'none';

  const observedAt = new Date(observation.source_ts).getTime();
  const age = now - observedAt;
  if (
    !Number.isFinite(observedAt)
    || age > MATERIAL_SLOT_OBSERVATION_FRESH_MS
    || age < -60_000
  ) {
    return 'none';
  }

  if (
    observation?.hh_status == null
    && observation?.hh_material == null
    && observation?.hh_color_hex == null
  ) {
    // A provider-side spool association is evidence about an assignment, not
    // proof that hardware currently has filament loaded or that a gate is empty.
    return 'none';
  }
  if (observation.hh_status === 0) return 'empty';
  if (observation.hh_status === 2) return 'buffer';
  if (
    observation.hh_status === 1
    || observation.hh_material != null
    || observation.hh_color_hex != null
  ) {
    return 'loaded';
  }
  return 'unknown';
}

/**
 * Compares the user's desired assignment with adapter telemetry.
 *
 * Material and color are only supporting evidence. They may flag a review,
 * but they never identify or assign a physical spool automatically.
 */
export function compareMaterialSlot(
  slot: MaterialSlot,
  gate: GateState | null,
  desiredSpool: UserSpool | null,
  now: number = Date.now(),
): MaterialSlotComparison {
  const desiredPresetId = slot.assignment?.preset_id ?? gate?.preset_id ?? null;
  const desiredSpoolId = slot.assignment?.spool_id ?? gate?.spool_id ?? null;
  const observation = slot.legacy_projection;
  const normalizedObservation = slot.observation;
  const state = observationState(slot, now);
  const observedMaterialValue = normalizedObservation?.material ?? observation?.hh_material ?? null;
  const observedColorValue = normalizedObservation?.color_hex ?? observation?.hh_color_hex ?? null;

  let conflict: MaterialSlotConflict = null;
  if (state === 'empty' && (desiredPresetId != null || desiredSpoolId != null)) {
    conflict = 'assigned_but_observed_empty';
  } else if ((state === 'loaded' || state === 'buffer') && desiredSpoolId == null) {
    conflict = 'observed_loaded_without_spool';
  } else if ((state === 'loaded' || state === 'buffer') && normalizedObservation?.spool_identity_known) {
    if (normalizedObservation.spool_id == null) conflict = 'observed_spool_unknown';
    else if (normalizedObservation.spool_id !== desiredSpoolId) conflict = 'observed_spool_differs';
  }
  if (conflict == null && (state === 'loaded' || state === 'buffer') && desiredSpool?.filament) {
    const desiredMaterial = normalizeMaterial(desiredSpool.filament.material_type);
    const observedMaterial = normalizeMaterial(observedMaterialValue);
    const desiredColor = normalizeHex(desiredSpool.filament.color_hex);
    const observedColor = normalizeHex(observedColorValue);
    if (
      (desiredMaterial != null && observedMaterial != null && desiredMaterial !== observedMaterial)
      || (desiredColor != null && observedColor != null && desiredColor !== observedColor)
    ) {
      conflict = 'observed_details_differ';
    }
  }

  return {
    desiredPresetId,
    desiredSpoolId,
    observationState: state,
    observedMaterial: observedMaterialValue,
    observedColorHex: normalizeHex(observedColorValue),
    conflict,
  };
}
