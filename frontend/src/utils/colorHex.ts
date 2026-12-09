/** Normalize a six-digit RGB hex color for browser controls and API payloads. */
export function normalizeColorHex(value: string | null | undefined): string | null {
  const trimmed = value?.trim() ?? '';
  if (!trimmed) return null;
  const digits = trimmed.startsWith('#') ? trimmed.slice(1) : trimmed;
  if (!/^[0-9a-fA-F]{6}$/.test(digits)) return null;
  return `#${digits.toUpperCase()}`;
}

/** True when a colour "name" is really a HEX code ("#7D26D9", "474950"), not a name a person would read. */
export function isHexColorName(value: string | null | undefined): boolean {
  const trimmed = value?.trim() ?? '';
  if (/^#[0-9a-fA-F]{3,8}$/.test(trimmed)) return true;
  // Six bare hex letters alone ("Facade") are still a word; one digit makes it a code.
  return /^[0-9a-fA-F]{6}$/.test(trimmed) && /\d/.test(trimmed);
}
