import { describe, expect, it } from 'vitest';
import { createFilamentPricing, updateFilamentPricing, type FilamentPricing } from './filamentPricing';

const initial: FilamentPricing = {
  priceMode: 'per_kg',
  pricePerKg: 80,
  pricePerSpool: 40,
  spoolWeight: 500,
};

describe('filament pricing draft', () => {
  it('initializes the price of a cloned spool before the first change of units', () => {
    const cloned = createFilamentPricing('per_kg', 80, 500);
    expect(updateFilamentPricing(cloned, { priceMode: 'per_spool' }, false)).toMatchObject({
      pricePerKg: 80,
      pricePerSpool: 40,
    });
    expect(createFilamentPricing('per_spool', 80, 500)).toMatchObject({ pricePerSpool: 40 });
  });

  it('keeps the active amount when weight changes and uses the converted price when switching units', () => {
    const newWeight = updateFilamentPricing(initial, { spoolWeight: 750 }, true);
    expect(newWeight).toMatchObject({ pricePerKg: 80, pricePerSpool: 60 });
    const perSpool = updateFilamentPricing(newWeight, { priceMode: 'per_spool' }, true);
    const smallerSpool = updateFilamentPricing(perSpool, { spoolWeight: 250 }, true);
    expect(smallerSpool).toMatchObject({ pricePerKg: 240, pricePerSpool: 60 });
  });

  it('preserves the separate clearing behavior of the single material and palette forms', () => {
    expect(updateFilamentPricing(initial, { pricePerKg: 0 }, true).pricePerSpool).toBe(0);
    expect(updateFilamentPricing(initial, { pricePerKg: 0 }, false).pricePerSpool).toBe(40);
  });
});
