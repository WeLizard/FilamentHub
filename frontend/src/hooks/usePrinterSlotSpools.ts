import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';

import {
  spoolsAPI,
  workshopAPI,
  type PhysicalPrinter,
  type UserSpool,
} from '../api/client';

const NONE: UserSpool[] = [];

interface PrinterSlotSpools {
  /** The person's own shelf: what they may choose from. */
  spools: UserSpool[];
  /** The shelf plus other workshop members' spools that sit in the person's printers. */
  slotSpools: UserSpool[];
}

/**
 * Spools to show in printer slots. A printer shared with a workshop may hold
 * another member's spool; those are asked for only when a slot names a spool
 * that is not on the person's shelf.
 */
export function usePrinterSlotSpools(
  printers: readonly PhysicalPrinter[],
  { ownSpools, enabled = true }: { ownSpools?: UserSpool[]; enabled?: boolean } = {},
): PrinterSlotSpools {
  const fetchOwn = ownSpools == null;
  const { data: fetched = NONE, isSuccess: ownLoaded } = useQuery({
    queryKey: ['spools'],
    queryFn: ({ signal }) => spoolsAPI.list(signal),
    staleTime: 60_000,
    enabled: enabled && printers.length > 0 && fetchOwn,
  });
  const spools = ownSpools ?? fetched;
  const ownIds = new Set(spools.map((spool) => spool.id));
  const holdsForeignSpool = printers.some((printer) =>
    printer.material_systems.some((system) =>
      system.slots.some(
        (slot) => slot.assignment?.spool_id != null && !ownIds.has(slot.assignment.spool_id),
      ),
    ),
  );
  const { data: held = NONE } = useQuery({
    queryKey: ['workshop', 'held-spools'],
    queryFn: ({ signal }) => workshopAPI.heldSpools(signal),
    staleTime: 60_000,
    // Until the person's own shelf has loaded every slot looks foreign.
    enabled: enabled && holdsForeignSpool && (!fetchOwn || ownLoaded),
  });
  const slotSpools = useMemo(
    () => (held.length > 0 ? [...spools, ...held] : spools),
    [held, spools],
  );
  return { spools, slotSpools };
}
