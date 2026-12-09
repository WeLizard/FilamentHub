/** Range the catalog accepts; mirrors `thermochromic_temp_c` in the backend visual settings. */
export const THERMOCHROMIC_TEMP_MIN_C = -20;
export const THERMOCHROMIC_TEMP_MAX_C = 300;

/** Parse input text into a whole degree inside the accepted range, or null when empty or out of range. */
export function parseThermochromicTemp(text: string): number | null {
  const trimmed = text.trim();
  if (!/^-?\d+$/.test(trimmed)) return null;
  const value = Number(trimmed);
  return value >= THERMOCHROMIC_TEMP_MIN_C && value <= THERMOCHROMIC_TEMP_MAX_C ? value : null;
}
