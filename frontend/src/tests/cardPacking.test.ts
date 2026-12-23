import { describe, expect, it } from 'vitest';

import { packCards, placeCards, type PackingInput } from '../utils/cardPacking';

const GAP = 16;
// Heights of 21 real printer cards at every column width of a 1178 px list.
const MIN_WIDTHS = [
  320, 444, 320, 444, 320, 546, 444, 444, 546, 320, 444, 444, 444, 320, 444, 320, 320, 320, 546, 320, 546,
];
const HEIGHTS: Record<number, number[]> = {
  332: [620, 212, 289, 278, 253, 213, 395, 546, 240, 286, 254, 254, 254, 309, 468, 115, 277, 455, 572, 461, 401],
  481: [534, 289, 289, 322, 253, 212, 397, 474, 254, 286, 309, 309, 309, 309, 450, 115, 277, 387, 463, 393, 365],
  581: [494, 289, 289, 306, 253, 251, 397, 458, 309, 286, 309, 309, 309, 309, 434, 115, 277, 387, 485, 393, 425],
  774: [449, 260, 260, 294, 225, 223, 356, 394, 280, 258, 280, 280, 280, 280, 386, 86, 248, 342, 397, 348, 383],
  1178: [417, 260, 260, 277, 225, 223, 356, 370, 280, 258, 280, 280, 280, 280, 370, 86, 248, 342, 397, 348, 383],
};
const printers: PackingInput = {
  minWidths: MIN_WIDTHS,
  heightAt: (card, width) => (HEIGHTS[width] ?? HEIGHTS[332])[card],
  width: 1178,
  gap: GAP,
};

const boxesOf = (input: PackingInput) => {
  const { cards } = placeCards(packCards(input), input.heightAt, input.gap);
  return [...cards].map(([card, { left, top, width }]) => ({
    card, left, top, right: left + width, bottom: top + input.heightAt(card, width), width,
  }));
};

describe('packing of cards of different sizes', () => {
  it('shows every card once, wide enough and without overlaps', () => {
    const boxes = boxesOf(printers);

    expect(boxes.map(({ card }) => card).sort((a, b) => a - b)).toEqual(MIN_WIDTHS.map((_, card) => card));
    for (const box of boxes) {
      expect(box.width).toBeGreaterThanOrEqual(MIN_WIDTHS[box.card]);
      expect(box.right).toBeLessThanOrEqual(1178);
      expect(boxes.filter((other) => other !== box
        && other.left < box.right && box.left < other.right
        && other.top < box.bottom && box.top < other.bottom)).toEqual([]);
    }
  });

  it('leaves no holes under short cards that stand beside tall ones', () => {
    const boxes = boxesOf(printers);
    const holes = boxes.flatMap((box) => {
      const below = boxes.filter((other) => other.top >= box.bottom && other.left < box.right && box.left < other.right);
      return below.length ? [Math.min(...below.map(({ top }) => top)) - box.bottom - GAP] : [];
    });

    expect(Math.max(...holes)).toBeLessThanOrEqual(80);
  });

  it.each([[1178, [382, 382, 382]], [816, [400, 400, 400]]])(
    'gives three equal cards the same width in a list of %i px',
    (width, expected) => {
      const boxes = boxesOf({ minWidths: [320, 320, 320], heightAt: (_, w) => (w > 608 ? 260 : 289), width, gap: GAP });

      expect(boxes.map((box) => box.width)).toEqual(expected);
    },
  );

  it('keeps the order of the list in one column where only one card fits', () => {
    const boxes = boxesOf({ ...printers, width: 332 });

    expect(boxes.every(({ left, width }) => left === 0 && width === 332)).toBe(true);
    expect([...boxes].sort((a, b) => a.top - b.top).map(({ card }) => card)).toEqual(MIN_WIDTHS.map((_, card) => card));
  });

  it('continues from any row as if the rows before it had just been arranged', () => {
    const rows = packCards(printers);

    expect(packCards(printers, rows[2].start)).toEqual(rows.slice(2));
  });

  it('arranges a farm of a hundred equal folded cards without a long wait', () => {
    const count = 100;
    const boxes = boxesOf({ minWidths: Array(count).fill(320), heightAt: () => 111, width: 1178, gap: GAP });

    expect(boxes).toHaveLength(count);
    expect(Math.max(...boxes.map(({ bottom }) => bottom))).toBe(Math.ceil(count / 3) * (111 + GAP) - GAP);
  });
});
