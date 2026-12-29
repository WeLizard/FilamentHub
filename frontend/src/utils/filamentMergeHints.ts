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

const colourKey = (value?: string | null) => value?.trim().toLowerCase() ?? '';

/** The same rule the server applies: gaps are filled only when the two cards do not name different colours. */
function canShareColour(kept: MergeFilamentSummary, gone: MergeFilamentSummary): boolean {
  const [keptHex, goneHex] = [colourKey(kept.color_hex), colourKey(gone.color_hex)];
  const [keptName, goneName] = [colourKey(kept.color_name), colourKey(gone.color_name)];
  if (keptHex && goneHex) return keptHex === goneHex;
  if (keptName && goneName) return keptName === goneName;
  return !keptName && !keptHex;
}

/** Starting values for the card that stays: its own, with gaps filled from the card that goes. */
export function mergeDraft(kept?: MergeFilamentSummary, gone?: MergeFilamentSummary): MergeDraft {
  if (!kept) return { name: '', colorName: '', colorHex: '', borrowed: {} };
  const borrowed: MergeDraft['borrowed'] = {};
  let colorName = kept.color_name?.trim() ?? '';
  const donor = gone && canShareColour(kept, gone) ? gone : undefined;
  if (!colorName && donor?.color_name?.trim()) {
    colorName = donor.color_name.trim();
    borrowed.colorName = donor.id;
  }
  let colorHex = kept.color_hex?.trim() ?? '';
  if (!colorHex && donor?.color_hex?.trim()) {
    colorHex = donor.color_hex.trim();
    borrowed.colorHex = donor.id;
  }
  return { name: nameWithoutColor(kept.name, colorName || kept.color_name), colorName, colorHex, borrowed };
}

export const isHexColor = (value: string) => /^#[0-9a-f]{6}$/i.test(value);

export function mergeFilamentLabel(filament: MergeFilamentSummary): string {
  return filament.color_name ? `${filament.name} · ${filament.color_name}` : filament.name;
}
