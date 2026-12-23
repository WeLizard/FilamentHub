/**
 * Arranges cards of different sizes in rows of one, two or three columns.
 *
 * Cards keep their own height. Short ones stand under each other beside a tall
 * one, and the neighbours are chosen so that the columns of a row end close to
 * the same line. Cards go from top to bottom in the given order; one card at a
 * time may let the next ones pass when that closes a gap.
 */

export interface PackedColumn {
  width: number;
  /** Indexes of the cards, from top to bottom. */
  cards: number[];
}

/** Where a row starts: the card that let others pass, if any, and the next one in order. */
interface PackingPoint {
  waiting: number | null;
  next: number;
}

export interface PackedRow {
  columns: PackedColumn[];
  start: PackingPoint;
}

export interface PackingInput {
  /** The narrowest width each card may take, in the order of the list. */
  minWidths: readonly number[];
  /** Height of a card at the given width. */
  heightAt: (card: number, width: number) => number;
  width: number;
  gap: number;
}

const COLUMN_SHARES: ReadonlyArray<readonly number[]> = [
  [1],
  [1 / 2, 1 / 2],
  [1 / 3, 1 / 3, 1 / 3],
  [0.29, 0.42, 0.29],
  [0.42, 0.29, 0.29],
  [0.29, 0.29, 0.42],
  [1 / 3, 2 / 3],
  [2 / 3, 1 / 3],
];
const MAX_CARDS_IN_ROW = 8;
// A card starts near the highest free place: at most this share of its height below it.
const MAX_START_DROP = 0.75;
// A long list is arranged part by part, so the work grows with its length and no faster.
const CARDS_AT_ONCE = 24;
// An empty area grows more noticeable with its height: this height doubles its weight.
const NOTICEABLE_GAP_PX = 20;
// Extra width does not help a card. Its weight grows the same way, so equal cards
// share a row equally instead of one of them being stretched.
const NOTICEABLE_STRETCH_PX = 100;
// Price of a card that lets others pass, in the same units as an empty area (px²).
const PASS_PRICE = 3000;
// The end of the list may be uneven, nothing stands below it.
const LAST_ROW_SHARE = 0.1;

interface Solution {
  cost: number;
  columns: PackedColumn[];
  rest: PackingPoint | null;
}

/** Column widths of every row kind that has room for at least one of the cards. */
export function columnWidths(input: Pick<PackingInput, 'minWidths' | 'width' | 'gap'>): number[][] {
  const narrowest = Math.min(input.width, ...input.minWidths);
  return COLUMN_SHARES
    .map((shares) => {
      const free = input.width - input.gap * (shares.length - 1);
      return shares.map((share) => Math.floor(free * share));
    })
    .filter((widths) => widths.length === 1 || Math.min(...widths) >= narrowest);
}

/** The rows of the list, or of its part that begins at `from`. */
export function packCards(input: PackingInput, from: PackingPoint = { waiting: null, next: 0 }): PackedRow[] {
  const count = input.minWidths.length;
  const kinds = columnWidths(input);
  const rows: PackedRow[] = [];
  let point = from;
  while (point.waiting != null || point.next < count) {
    const end = Math.min(count, point.next + CARDS_AT_ONCE);
    rows.push(...packPart(input, kinds, point, end));
    point = { waiting: null, next: end };
  }
  return rows;
}

function packPart(input: PackingInput, kinds: number[][], from: PackingPoint, end: number): PackedRow[] {
  const { minWidths, heightAt, width, gap } = input;
  const solutions = new Map<string, Solution>();

  const solve = (point: PackingPoint): Solution => {
    const key = `${point.waiting ?? ''}:${point.next}`;
    const known = solutions.get(key);
    if (known) return known;

    const queue = point.waiting == null ? [] : [point.waiting];
    for (let card = point.next; card < end && queue.length <= MAX_CARDS_IN_ROW; card += 1) queue.push(card);
    const waitingInQueue = point.waiting == null ? 0 : 1;
    let best: Solution | null = null;

    for (const widths of kinds) {
      const bottoms = widths.map(() => -gap);
      const columns: number[][] = widths.map(() => []);
      const limit = widths.length === 1 ? 1 : MAX_CARDS_IN_ROW;

      const place = (position: number, placed: number, passed: number | null, wasted: number) => {
        if (best && wasted >= best.cost) return;
        if (placed > 0 && columns.every((cards) => cards.length > 0)) {
          const rest: PackingPoint = { waiting: passed, next: point.next + position - waitingInQueue };
          const last = passed == null && rest.next >= end;
          const bottom = Math.max(...bottoms);
          let cost = wasted;
          widths.forEach((columnWidth, column) => {
            const spare = bottom - bottoms[column];
            cost += columnWidth * spare * (1 + spare / NOTICEABLE_GAP_PX) * (last ? LAST_ROW_SHARE : 1);
          });
          if (!best || cost < best.cost) {
            if (!last) cost += solve(rest).cost;
            if (!best || cost < best.cost) {
              best = {
                cost,
                columns: widths.map((columnWidth, column) => ({ width: columnWidth, cards: [...columns[column]] })),
                rest: last ? null : rest,
              };
            }
          }
        }
        if (position >= queue.length || placed >= limit) return;

        const card = queue[position];
        const shortest = Math.min(...bottoms);
        for (let column = 0; column < widths.length; column += 1) {
          // The first card of a row opens it; equal empty columns are the same choice.
          if (placed === 0 && column > 0) break;
          if (columns[column].length === 0
            && columns.some((cards, other) => other < column && cards.length === 0 && widths[other] === widths[column])) continue;
          const columnWidth = widths[column];
          if (Math.min(minWidths[card], width) > columnWidth + 1) continue;
          const height = heightAt(card, columnWidth);
          if (bottoms[column] - shortest > height * MAX_START_DROP) continue;
          bottoms[column] += height + gap;
          columns[column].push(card);
          const extra = columnWidth - Math.min(minWidths[card], columnWidth);
          place(position + 1, placed + 1, passed, wasted + extra * height * (extra / NOTICEABLE_STRETCH_PX));
          columns[column].pop();
          bottoms[column] -= height + gap;
        }
        if (placed > 0 && passed == null) place(position + 1, placed, card, wasted + PASS_PRICE);
      };
      place(0, 0, null, 0);
    }

    // A single full-width card is always possible, so there is a solution.
    const solution = best as unknown as Solution;
    solutions.set(key, solution);
    return solution;
  };

  const rows: PackedRow[] = [];
  let point: PackingPoint | null = from;
  while (point) {
    const { columns, rest }: Solution = solve(point);
    rows.push({ columns, start: point });
    point = rest;
  }
  return rows;
}

export interface PlacedCard {
  left: number;
  top: number;
  width: number;
}

/** Where every card of the rows stands, and how tall the whole list is. */
export function placeCards(
  rows: readonly PackedRow[],
  heightAt: PackingInput['heightAt'],
  gap: number,
): { cards: Map<number, PlacedCard>; height: number } {
  const cards = new Map<number, PlacedCard>();
  let top = 0;
  for (const row of rows) {
    let left = 0;
    let bottom = top;
    for (const column of row.columns) {
      let cardTop = top;
      for (const card of column.cards) {
        cards.set(card, { left, top: cardTop, width: column.width });
        cardTop += heightAt(card, column.width) + gap;
      }
      bottom = Math.max(bottom, cardTop - gap);
      left += column.width + gap;
    }
    top = bottom + gap;
  }
  return { cards, height: Math.max(0, top - gap) };
}
