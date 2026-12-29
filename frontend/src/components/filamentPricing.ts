export interface FilamentPricing {
  priceMode: 'per_kg' | 'per_spool';
  pricePerKg: number;
  pricePerSpool: number;
  spoolWeight: number;
}

/** Catalog prices are stored per kilogram, regardless of the preferred display unit. */
export function createFilamentPricing(
  priceMode: FilamentPricing['priceMode'],
  pricePerKg: number,
  spoolWeight: number,
): FilamentPricing {
  return {
    priceMode,
    pricePerKg,
    pricePerSpool: pricePerKg > 0 && spoolWeight > 0 ? (pricePerKg * spoolWeight) / 1000 : 0,
    spoolWeight,
  };
}

/** Only the price in the selected unit is editable; a change updates its counterpart. */
export function updateFilamentPricing(
  previous: FilamentPricing,
  change: Partial<FilamentPricing>,
  clearZero: boolean,
): FilamentPricing {
  const next = { ...previous, ...change };
  const perKg = next.priceMode === 'per_kg';
  const primary = perKg ? next.pricePerKg : next.pricePerSpool;
  const secondary = perKg ? 'pricePerSpool' : 'pricePerKg';
  if (next.spoolWeight > 0 && primary > 0) {
    const ratio = next.spoolWeight / 1000;
    const converted = perKg ? primary * ratio : primary / ratio;
    if (!clearZero || Math.abs(converted - next[secondary]) > 0.01) next[secondary] = converted;
  } else if (clearZero && primary === 0) {
    next[secondary] = 0;
  }
  return next;
}
