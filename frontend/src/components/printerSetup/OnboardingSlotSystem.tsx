import { useMemo, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import type {
  GateState,
  MaterialSlot,
  MaterialSystem,
  PhysicalPrinter,
  UserSpool,
} from '../../api/client';
import type { Preset } from '../../types/api';
import { GateMapGrid } from '../presetSlots/GateMapGrid';
import { PresetAssignModal } from '../presetSlots/PresetAssignModal';
import type { SlotSpoolRequest } from '../presetSlots/PresetSlotsPanel';
import { SlotTagLinkModal } from '../presetSlots/SlotTagLinkModal';
import type { SlotTagTarget } from '../presetSlots/slotTagBinding';

function gateSource(value: string | undefined): GateState['source'] {
  if (
    value === 'hh_snapshot' ||
    value === 'manual_orca' ||
    value === 'web_manual' ||
    value === 'provider_report'
  ) {
    return value;
  }
  return 'web_manual';
}

function materialSlotGateState(slot: MaterialSlot): GateState | null {
  const assignment = slot.assignment;
  const projection = slot.legacy_projection;
  if (!assignment && !projection) return null;
  return {
    id: projection?.gate_state_id ?? assignment!.id,
    gate_index: slot.provider_index,
    preset_id: assignment?.preset_id ?? projection?.preset_id ?? null,
    spool_id: assignment?.spool_id ?? projection?.spool_id ?? null,
    hh_material: projection?.hh_material ?? null,
    hh_color_hex: projection?.hh_color_hex ?? null,
    hh_status: projection?.hh_status ?? null,
    source: gateSource(assignment?.source ?? projection?.source),
    source_ts: assignment?.source_ts ?? projection!.source_ts,
    is_active: assignment?.active ?? projection?.is_active ?? true,
    updated_at: projection?.updated_at ?? assignment!.source_ts,
  };
}

export interface ProductionPrinterSlotsProps {
  printer: PhysicalPrinter;
  /** The person's own shelf: what the slot pickers offer. */
  spools: UserSpool[];
  /** What the slots show: the shelf plus workshop spools already sitting in them. */
  slotSpools?: UserSpool[];
  presets: Preset[];
  onOpenAddSpool?: (request?: SlotSpoolRequest) => void;
  onUpdated?: () => void;
}

/**
 * Production "Катушки в слотах" block: wraps the exact prod GateMapGrid,
 * updated single-screen PresetAssignModal, and SlotTagLinkModal directly
 * against the real PhysicalPrinter & MaterialSystem records.
 */
export function ProductionPrinterSlots({
  printer,
  spools,
  slotSpools,
  presets,
  onOpenAddSpool,
  onUpdated,
}: ProductionPrinterSlotsProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [modalState, setModalState] = useState<{
    open: boolean;
    gate: GateState | null;
    slot: MaterialSlot | null;
    system: MaterialSystem | null;
  }>({ open: false, gate: null, slot: null, system: null });
  const [tagLink, setTagLink] = useState<{
    target: SlotTagTarget;
    slotLabel: string;
    search: string;
  } | null>(null);

  const presetsMap = useMemo(() => {
    const map: Record<number, Pick<Preset, 'id' | 'name' | 'extruder_temp' | 'bed_temp'>> = {};
    presets.forEach((p) => {
      map[p.id] = p;
    });
    return map;
  }, [presets]);

  const activeSystems = useMemo(
    () => printer.material_systems.filter((sys) => sys.active),
    [printer.material_systems],
  );

  const totalVisibleSlots = useMemo(
    () =>
      activeSystems.reduce(
        (sum, sys) =>
          sum + sys.slots.filter((slot) => slot.active && slot.displayed !== false).length,
        0,
      ),
    [activeSystems],
  );

  const assignedCount = useMemo(
    () =>
      activeSystems.reduce(
        (sum, sys) =>
          sum +
          sys.slots.filter(
            (slot) =>
              slot.active &&
              slot.displayed !== false &&
              (slot.assignment?.spool_id ?? slot.legacy_projection?.spool_id) != null,
          ).length,
        0,
      ),
    [activeSystems],
  );

  const handleAssigned = () => {
    setModalState((prev) => ({ ...prev, open: false }));
    void queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
    void queryClient.invalidateQueries({
      queryKey: ['physical-printer-detail', printer.id],
    });
    onUpdated?.();
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-xs">
          <span className="font-bold text-white">{t('printerWizard.slots.title')}</span>
          <span className="text-purple-200/75">
            {t('printerWizard.slots.assigned', { assigned: assignedCount, total: totalVisibleSlots })}
          </span>
        </div>
      </div>

      <div className="space-y-3">
        {activeSystems.map((system) => {
          const visibleSlots = system.slots.filter(
            (slot) => slot.active && slot.displayed !== false,
          );
          const gates = visibleSlots
            .map(materialSlotGateState)
            .filter((g): g is GateState => g !== null);

          return (
            <div
              key={system.id}
              className="rounded-2xl border border-white/10 bg-black/15 p-3"
            >
              {activeSystems.length > 1 && (
                <p className="mb-2 text-xs font-semibold text-purple-200">
                  {system.name}
                </p>
              )}
              <GateMapGrid
                provider={system.provider}
                slots={visibleSlots}
                gates={gates}
                presets={presetsMap}
                spools={slotSpools ?? spools}
                onGateClick={(gate, slot) =>
                  setModalState({ open: true, gate, slot, system })
                }
                onLinkSpool={(slot, uid, label) =>
                  setTagLink({
                    target: {
                      printerId: printer.id,
                      materialSystemId: system.id,
                      slotId: slot.id,
                      uid,
                    },
                    slotLabel: `${printer.name} · ${label}`,
                    search: slot.observation?.material ?? '',
                  })
                }
              />
            </div>
          );
        })}
      </div>

      {tagLink && (
        <SlotTagLinkModal
          target={tagLink.target}
          spools={spools}
          slotLabel={tagLink.slotLabel}
          onClose={() => setTagLink(null)}
          onCreate={
            onOpenAddSpool &&
            (() => {
              const { target, search } = tagLink;
              setTagLink(null);
              onOpenAddSpool({
                search,
                targetKey: `${target.printerId}:${target.materialSystemId}`,
                slotId: target.slotId,
                tag: target,
              });
            })
          }
        />
      )}

      {modalState.system && modalState.slot && (
        <PresetAssignModal
          isOpen={modalState.open}
          gateIndex={modalState.slot.provider_index}
          gate={modalState.gate}
          slotKind={modalState.slot.kind}
          slotLabel={modalState.slot.label}
          slotObservation={modalState.slot.observation}
          sourceConflict={modalState.slot.source_conflict}
          physicalPrinterId={printer.id}
          materialSystemId={modalState.system.id}
          materialSlotId={modalState.slot.id}
          assignmentRevision={modalState.slot.assignment_revision}
          expectedSpoolId={
            modalState.slot.assignment?.spool_id ??
            modalState.slot.legacy_projection?.spool_id ??
            null
          }
          deviceName={printer.name}
          systemName={modalState.system.name}
          provider={modalState.system.provider}
          spools={spools}
          onClose={() => setModalState((prev) => ({ ...prev, open: false }))}
          onAssigned={handleAssigned}
          onCreateSpool={
            onOpenAddSpool &&
            ((search) => {
              const { system, slot } = modalState;
              setModalState((prev) => ({ ...prev, open: false }));
              if (system && slot) {
                onOpenAddSpool({
                  search,
                  targetKey: `${printer.id}:${system.id}`,
                  slotId: slot.id,
                });
              }
            })
          }
        />
      )}
    </div>
  );
}
