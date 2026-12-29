import { useEffectEvent, useLayoutEffect, useRef, type ReactNode } from 'react';

import { columnWidths, packCards, placeCards, type PackedRow } from '../utils/cardPacking';

export interface PackedCard {
  id: number;
  /** The narrowest width the card may take. */
  minWidthRem: number;
  /** A card folded by the person: the rows from it on are arranged again. */
  folded: boolean;
  content: ReactNode;
}

const GAP_PX = 16;
// The last pieces (icons, a dependent request) may still change a height after the
// data has loaded: the rows follow until nothing has changed for this long.
const SETTLING_MS = 5000;
const SLIDE_MS = 300;

const rootFontSizePx = () => parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;

const listKeyOf = (cards: readonly PackedCard[]) =>
  cards.map((card) => `${card.id}:${card.minWidthRem}`).join();

/** The arrangement on screen; it is applied to the elements directly, before the browser paints. */
interface Arrangement {
  width: number;
  list: string;
  folded: Map<number, boolean>;
  rows: PackedRow[];
  /** Until this time a changed height arranges the cards anew; Infinity while their data loads. */
  settledAt: number;
  /** The first row that is arranged anew then: 0 for a new list, the row of a folded card later. */
  unsettledRow: number;
}

/**
 * Cards of different sizes without holes between them. How many stand in a row
 * follows from their sizes and the width of the list. A card keeps its place
 * while its content changes: only another set of cards, another width of the
 * list or folding a card arranges the rows anew. An opened card and a new list
 * load their data after they appear, so the rows follow the heights until then.
 */
export function PackedCards({ cards, loading }: { cards: PackedCard[]; loading: boolean }) {
  const listRef = useRef<HTMLDivElement>(null);
  const loadingRef = useRef(loading);
  const cardsRef = useRef(cards);
  const heightsRef = useRef(new Map<number, Map<number, number>>());
  const arrangementRef = useRef<Arrangement | null>(null);
  const slideTimerRef = useRef(0);

  const elementsOf = (list: HTMLDivElement) => Array.from(list.children) as HTMLElement[];

  const heightAt = (card: number, width: number) =>
    heightsRef.current.get(cardsRef.current[card].id)?.get(width) ?? 0;

  const place = (list: HTMLDivElement, rows: PackedRow[]) => {
    const elements = elementsOf(list);
    const { cards: places, height } = placeCards(rows, heightAt, GAP_PX);
    places.forEach(({ left, top, width }, card) => {
      const { style } = elements[card];
      style.left = `${left}px`;
      style.top = `${top}px`;
      style.width = `${width}px`;
    });
    list.style.height = `${height}px`;
  };

  const measure = (list: HTMLDivElement, width: number, minWidths: number[]) => {
    const elements = elementsOf(list);
    const widths = new Set(columnWidths({ minWidths, width, gap: GAP_PX }).flat());
    heightsRef.current = new Map(cardsRef.current.map((card) => [card.id, new Map<number, number>()]));
    // One pass per width: all cards take it, then all heights are read.
    for (const columnWidth of widths) {
      const wanted = cardsRef.current.flatMap((card, index) =>
        Math.min(minWidths[index], width) > columnWidth + 1 ? [] : [{ card, element: elements[index] }],
      );
      for (const { element } of wanted) element.style.width = `${columnWidth}px`;
      for (const { card, element } of wanted) {
        heightsRef.current.get(card.id)!.set(columnWidth, element.offsetHeight);
      }
    }
  };

  /** Rows before `fromRow` stay as they are. */
  const arrange = (list: HTMLDivElement, fromRow: number) => {
    const width = list.clientWidth;
    if (width === 0) return;
    const current = cardsRef.current;
    const rem = rootFontSizePx();
    const minWidths = current.map((card) => card.minWidthRem * rem);
    measure(list, width, minWidths);
    const input = { minWidths, heightAt, width, gap: GAP_PX };
    const shownRows = arrangementRef.current?.rows ?? [];
    const rows = fromRow > 0
      ? [...shownRows.slice(0, fromRow), ...packCards(input, shownRows[fromRow].start)]
      : packCards(input);
    arrangementRef.current = {
      width,
      list: listKeyOf(current),
      folded: new Map(current.map((card) => [card.id, card.folded])),
      rows,
      settledAt: loadingRef.current ? Infinity : Date.now() + SETTLING_MS,
      unsettledRow: fromRow,
    };
    place(list, rows);
  };

  /** Moves the neighbours of a folded card so that the eye keeps them. */
  const slide = (list: HTMLDivElement, fromRow: number) => {
    list.dataset.sliding = '';
    arrange(list, fromRow);
    window.clearTimeout(slideTimerRef.current);
    slideTimerRef.current = window.setTimeout(() => delete list.dataset.sliding, SLIDE_MS);
  };

  const follow = (list: HTMLDivElement, { unsettledRow }: Arrangement) => {
    if (unsettledRow > 0) slide(list, unsettledRow);
    else arrange(list, 0);
  };

  const listKey = listKeyOf(cards);
  // Runs after every render: an unchanged list costs one comparison.
  useLayoutEffect(() => {
    cardsRef.current = cards;
    const loaded = loadingRef.current && !loading;
    loadingRef.current = loading;
    const list = listRef.current;
    if (!list) return;
    const shown = arrangementRef.current;
    if (!shown || shown.list !== listKey) {
      arrange(list, 0);
      return;
    }
    // A request that starts right after another one belongs to the same loading.
    if (loading && Date.now() < shown.settledAt) shown.settledAt = Infinity;
    const changed = cards.findIndex((card) => shown.folded.get(card.id) !== card.folded);
    if (changed >= 0) {
      const row = shown.rows.findIndex(({ columns }) => columns.some((column) => column.cards.includes(changed)));
      slide(list, Date.now() < shown.settledAt ? Math.min(row, shown.unsettledRow) : row);
    } else if (loaded && shown.settledAt === Infinity) {
      follow(list, shown);
    }
  });

  useLayoutEffect(() => () => window.clearTimeout(slideTimerRef.current), []);

  // The observed elements change with the list. Their size can change much
  // later, when the content and the current arrangement are already different.
  const onResize = useEffectEvent((list: HTMLDivElement, schedule: (callback: FrameRequestCallback) => void) => {
    const shown = arrangementRef.current;
    if (list.clientWidth === 0) return;
    if (!shown || shown.width !== list.clientWidth) {
      schedule(() => arrange(list, 0));
      return;
    }
    const elements = elementsOf(list);
    let resized = false;
    cardsRef.current.forEach((card, index) => {
      const height = elements[index].offsetHeight;
      const width = elements[index].offsetWidth;
      if (heightsRef.current.get(card.id)?.get(width) === height) return;
      heightsRef.current.set(card.id, new Map([[width, height]]));
      resized = true;
    });
    if (!resized) return;
    place(list, shown.rows);
    if (Date.now() >= shown.settledAt) return;
    schedule(() => {
      if (arrangementRef.current === shown && shown.settledAt > 0) follow(list, shown);
    });
  });

  useLayoutEffect(() => {
    const list = listRef.current;
    if (!list || typeof ResizeObserver === 'undefined') return;
    let frame = 0;
    const schedule = (callback: FrameRequestCallback) => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(callback);
    };
    const observer = new ResizeObserver(() => onResize(list, schedule));
    const settle = () => {
      if (arrangementRef.current) arrangementRef.current.settledAt = 0;
    };
    list.addEventListener('pointerdown', settle, true);
    list.addEventListener('keydown', settle, true);
    observer.observe(list);
    for (const element of elementsOf(list)) observer.observe(element);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      list.removeEventListener('pointerdown', settle, true);
      list.removeEventListener('keydown', settle, true);
    };
  }, [listKey]);

  return (
    <div ref={listRef} className="group/cards relative">
      {cards.map((card) => (
        <div
          key={card.id}
          className="absolute w-full motion-safe:group-data-sliding/cards:transition-[left,top] motion-safe:group-data-sliding/cards:duration-300"
        >
          {card.content}
        </div>
      ))}
    </div>
  );
}
