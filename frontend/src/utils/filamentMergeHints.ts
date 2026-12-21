import type { MergeFilamentSummary } from '../types/api';

const escapeRegExp = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/** Spots a card whose name carries its colour: "Red" named "Red", or "PLA Basic (Red)". */
export function nameColorIssue(filament: Pick<MergeFilamentSummary, 'name' | 'color_name'>): 'sameAsColor' | 'colorInName' | null {
  const name = filament.name.trim().toLowerCase();
  const color = filament.color_name?.trim().toLowerCase();
  if (!color) return null;
  if (name === color) return 'sameAsColor';
  const asWord = new RegExp(`(?<![\\p{L}\\p{N}])${escapeRegExp(color)}(?![\\p{L}\\p{N}])`, 'iu');
  return asWord.test(name) ? 'colorInName' : null;
}

/** The name with its colour cut off, so a merged card can keep the colour in its own field. */
export function nameWithoutColor(name: string, colorName?: string | null): string {
  const color = colorName?.trim();
  if (!color) return name.trim();
  const pattern = new RegExp(`\\s*[(\\[]\\s*${escapeRegExp(color)}\\s*[)\\]]|\\s*[-–—·,]?\\s*(?<![\\p{L}\\p{N}])${escapeRegExp(color)}\\s*$`, 'iu');
  const cleaned = name.replace(pattern, '').trim();
  return cleaned || name.trim();
}

const linkedCount = (filament: MergeFilamentSummary) => filament.presets + filament.spools + filament.reviews;

/** The card worth keeping: the one more people already rely on; on a tie, the older one. */
export function recommendedKeep(pair: { filament: MergeFilamentSummary; candidate: MergeFilamentSummary }): {
  id: number;
  reason: 'moreData' | 'older';
} {
  const newer = linkedCount(pair.filament);
  const older = linkedCount(pair.candidate);
  if (newer > older) return { id: pair.filament.id, reason: 'moreData' };
  return { id: pair.candidate.id, reason: older > newer ? 'moreData' : 'older' };
}

export interface MergeDraft {
  name: string;
  colorName: string;
  colorHex: string;
  /** Card ids a value was taken from because the kept card had none. */
  borrowed: { colorName?: number; colorHex?: number };
}

/** Starting values for the card that stays: its own, with gaps filled from the card that goes. */
export function mergeDraft(kept?: MergeFilamentSummary, gone?: MergeFilamentSummary): MergeDraft {
  if (!kept) return { name: '', colorName: '', colorHex: '', borrowed: {} };
  const borrowed: MergeDraft['borrowed'] = {};
  let colorName = kept.color_name?.trim() ?? '';
  if (!colorName && gone?.color_name?.trim()) {
    colorName = gone.color_name.trim();
    borrowed.colorName = gone.id;
  }
  let colorHex = kept.color_hex?.trim() ?? '';
  if (!colorHex && gone?.color_hex?.trim()) {
    colorHex = gone.color_hex.trim();
    borrowed.colorHex = gone.id;
  }
  return { name: nameWithoutColor(kept.name, colorName || kept.color_name), colorName, colorHex, borrowed };
}

export const isHexColor = (value: string) => /^#[0-9a-f]{6}$/i.test(value);
