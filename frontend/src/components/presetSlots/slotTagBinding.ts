import { physicalPrintersAPI, spoolTagsAPI, type SpoolTagCreatePayload } from '../../api/client';
import { presentSlotTagObservation } from '../../utils/materialSlotComparison';

export interface SlotTagTarget {
  printerId: number;
  materialSystemId: number;
  slotId: number;
  uid: string;
}

export class SlotTagChanged extends Error {}

async function verifySlotTag(target: SlotTagTarget, spoolId?: number) {
  const printer = await physicalPrintersAPI.get(target.printerId);
  const system = printer.material_systems.find(
    (item) => item.id === target.materialSystemId && item.active && item.provider === 'bambu',
  );
  const slot = system?.slots.find((item) => item.id === target.slotId);
  const observation = presentSlotTagObservation(slot, Date.now());
  if (!observation || observation.tag_uid !== target.uid || (
    observation.tag_match_status !== 'unlinked'
    && (observation.tag_match_status !== 'matched' || (spoolId != null && observation.spool_id !== spoolId))
  )) throw new SlotTagChanged();
  return observation;
}

function tagPayload(
  target: SlotTagTarget, observation: Awaited<ReturnType<typeof verifySlotTag>>,
): SpoolTagCreatePayload {
  return {
    uid: target.uid,
    technology: observation.tag_technology ?? 'unknown',
    format: observation.tag_format ?? undefined,
  };
}

export async function readSlotTagForNewSpool(target: SlotTagTarget): Promise<SpoolTagCreatePayload> {
  return tagPayload(target, await verifySlotTag(target));
}

export async function linkSlotTag(target: SlotTagTarget, spoolId: number) {
  const observation = await verifySlotTag(target, spoolId);
  if (observation.tag_match_status === 'matched') return;
  await spoolTagsAPI.link(spoolId, tagPayload(target, observation));
}
