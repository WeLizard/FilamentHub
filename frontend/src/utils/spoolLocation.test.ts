import { describe, expect, it } from 'vitest';

import type { PhysicalPrinter } from '../api/client';
import { spoolSlotPlaces } from './spoolLocation';

const printer = (id: number, name: string, slots: Array<{ spool: number | null; active?: boolean }>) =>
  ({
    id,
    name,
    material_systems: [
      {
        id: id * 10,
        provider: 'manual',
        slots: slots.map((slot, index) => ({
          id: id * 100 + index,
          provider_index: index,
          kind: 'slot',
          label: String(index + 1),
          active: slot.active ?? true,
          assignment: slot.spool == null ? null : { spool_id: slot.spool },
        })),
      },
    ],
  }) as unknown as PhysicalPrinter;

describe('spoolSlotPlaces', () => {
  it('finds the slot of a spool on any printer, not only on a Happy Hare one', () => {
    const places = spoolSlotPlaces([
      printer(1, 'P1S', [{ spool: 7 }, { spool: null }, { spool: 8, active: false }]),
      printer(2, 'Voron', [{ spool: 9 }]),
    ]);

    expect(places.get(7)).toMatchObject({ printerId: 1, printer: 'P1S', slot: { label: '1' } });
    expect(places.get(9)).toMatchObject({ printerId: 2, printer: 'Voron' });
    // A switched-off slot does not hold a spool, and neither does an empty one.
    expect([...places.keys()].sort()).toEqual([7, 9]);
    expect(spoolSlotPlaces(undefined).size).toBe(0);
  });
});
