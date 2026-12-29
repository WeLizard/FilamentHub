export interface DropdownPosition {
  top?: number;
  bottom?: number;
  left: number;
  width: number;
  maxHeight: number;
}

const DROPDOWN_GAP = 8; // mt-2
const DROPDOWN_MAX_HEIGHT = 240; // max-h-60
const DROPDOWN_OPTION_HEIGHT = 49; // py-3 + text line + divider
const VIEWPORT_MARGIN = 8;

/**
 * Opens the list below the button, or above it when the space below is too
 * small for the list and the space above is larger; the list never leaves the
 * viewport.
 */
export const computeDropdownPosition = (
  rect: Pick<DOMRect, 'top' | 'bottom' | 'left' | 'width'>,
  viewportHeight: number,
  optionCount: number,
): DropdownPosition => {
  const wanted = Math.min(DROPDOWN_MAX_HEIGHT, Math.max(1, optionCount) * DROPDOWN_OPTION_HEIGHT);
  const spaceBelow = Math.max(0, viewportHeight - rect.bottom - DROPDOWN_GAP - VIEWPORT_MARGIN);
  const spaceAbove = Math.max(0, rect.top - DROPDOWN_GAP - VIEWPORT_MARGIN);
  const base = { left: rect.left, width: rect.width };
  if (spaceBelow < wanted && spaceAbove > spaceBelow) {
    return {
      ...base,
      bottom: viewportHeight - rect.top + DROPDOWN_GAP,
      maxHeight: Math.min(DROPDOWN_MAX_HEIGHT, spaceAbove),
    };
  }
  return {
    ...base,
    top: rect.bottom + DROPDOWN_GAP,
    maxHeight: Math.min(DROPDOWN_MAX_HEIGHT, spaceBelow),
  };
};
