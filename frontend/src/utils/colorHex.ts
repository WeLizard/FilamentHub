/** Normalize a six-digit RGB hex color for browser controls and API payloads. */
export function normalizeColorHex(value: string | null | undefined): string | null {
  const trimmed = value?.trim() ?? '';
  if (!trimmed) return null;
  const digits = trimmed.startsWith('#') ? trimmed.slice(1) : trimmed;
  if (!/^[0-9a-fA-F]{6}$/.test(digits)) return null;
  return `#${digits.toUpperCase()}`;
}
