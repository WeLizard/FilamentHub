import type { SpoolCatalogPair, SpoolManagerFilamentMatch, UserSpool } from '../api/client';
import { isHexColorName } from './colorHex';

/** Joins the parts of a name, leaving out what an earlier part already says. */
export function joinName(parts: Array<string | null | undefined>): string {
  return parts.reduce<string>((name, part) => {
    const text = part?.trim();
    if (!text || name.toLowerCase().includes(text.toLowerCase())) return name;
    return name ? `${name} ${text}` : text;
  }, '');
}

/** The colour as a word: some catalogue entries keep a hex code in its place. */
export function colorWord(name: string | null): string | null {
  return name && !isHexColorName(name) ? name : null;
}

export function catalogFilamentName(filament: SpoolManagerFilamentMatch, withBrand = true): string {
  return joinName([withBrand ? filament.brand_name : null, filament.name, colorWord(filament.color_name)]);
}

export const spoolGroupName = (spool: UserSpool, fallback: string) => (
  spool.filament?.name || spool.extra?.display_name || fallback
);

/** Spools and the filament beside them: what a person's answer is about. */
export const catalogPairs = (item: SpoolCatalogPair) => (
  item.spool_ids.map((spoolId) => `${spoolId}:${item.filament.id}`)
);

export const countCatalogSpools = (items: SpoolCatalogPair[]) => (
  items.reduce((sum, item) => sum + item.spool_ids.length, 0)
);
