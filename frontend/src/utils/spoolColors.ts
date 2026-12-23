import type { FilamentVisualSettings } from '../types/api';
import { MULTICOLOR_TYPES } from './filamentColorGroups';

/** The colours of a spool that has more than one, and how they lie on it. */
export type SpoolMulticolor = Required<Pick<FilamentVisualSettings, 'color_type' | 'colors'>>;

/** What the catalog says about the filament; null for a spool of one colour. */
export function filamentMulticolor(
  settings: FilamentVisualSettings | null | undefined,
): SpoolMulticolor | null {
  const type = MULTICOLOR_TYPES.find((item) => item === settings?.color_type);
  const colors = settings?.colors ?? [];
  return type && colors.length > 1 ? { color_type: type, colors } : null;
}

/** A printer lists the colours without saying how they lie: they are drawn side by side in the strand. */
export function observedMulticolor(colors: string[]): SpoolMulticolor | null {
  if (colors.length < 2) return null;
  const type = ({ 2: 'two', 3: 'three', 4: 'four' } as const)[colors.length] ?? 'gradient';
  return { color_type: type, colors };
}
