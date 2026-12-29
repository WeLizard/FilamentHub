import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { PackedCards } from '../components/PackedCards';

const card = (id: number, height: number, folded = false) => ({
  id, minWidthRem: 20, folded, content: <div data-height={height}>card {id}</div>,
});
const placeOf = (id: number) => {
  const { left, top } = (screen.getByText(`card ${id}`).parentElement as HTMLElement).style;
  return [left, top];
};

describe('cards without holes between them', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(816);
    vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockImplementation(function (this: HTMLElement) {
      return Number(this.querySelector<HTMLElement>('[data-height]')?.dataset.height ?? 0);
    });
  });
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('arranges the cards by the heights they have once their data has loaded', () => {
    const { rerender } = render(<PackedCards loading cards={[card(1, 100), card(2, 100), card(3, 100)]} />);
    expect(placeOf(3)).toEqual(['0px', '116px']);

    rerender(<PackedCards loading={false} cards={[card(1, 316), card(2, 150), card(3, 150)]} />);
    expect(placeOf(3)).toEqual(['416px', '166px']);
  });

  it('waits for the data of an opened card and leaves the rows above it in place', () => {
    const above = [card(1, 100), card(2, 100)];
    const { rerender } = render(
      <PackedCards loading={false} cards={[...above, card(3, 80, true), card(4, 80), card(5, 80)]} />,
    );
    fireEvent.pointerDown(screen.getByText('card 3'));
    rerender(<PackedCards loading={false} cards={[...above, card(3, 80), card(4, 80), card(5, 80)]} />);
    rerender(<PackedCards loading cards={[...above, card(3, 80), card(4, 80), card(5, 80)]} />);
    expect(placeOf(5)).toEqual(['0px', '212px']);

    rerender(<PackedCards loading={false} cards={[...above, card(3, 176), card(4, 80), card(5, 80)]} />);
    expect(placeOf(1)).toEqual(['0px', '0px']);
    expect(placeOf(2)).toEqual(['416px', '0px']);
    expect(placeOf(5)).toEqual(['416px', '212px']);
  });

  it('keeps the observer on content updates and cancels its pending layout when the list changes', () => {
    const disconnect = vi.fn();
    const observe = vi.fn();
    const observer = vi.fn();
    let resize!: () => void;
    vi.stubGlobal('ResizeObserver', class {
      constructor(callback: () => void) {
        observer();
        resize = callback;
      }
      observe = observe;
      disconnect = disconnect;
    });
    const cancel = vi.fn();
    vi.stubGlobal('requestAnimationFrame', vi.fn(() => 23));
    vi.stubGlobal('cancelAnimationFrame', cancel);
    const { rerender, unmount } = render(<PackedCards loading cards={[card(1, 100)]} />);
    rerender(<PackedCards loading={false} cards={[card(1, 150)]} />);
    expect(observer).toHaveBeenCalledTimes(1);
    expect(observe).toHaveBeenCalledTimes(2);
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(400);
    resize();
    rerender(<PackedCards loading={false} cards={[card(2, 80)]} />);
    expect(cancel).toHaveBeenCalledWith(23);
    expect(disconnect).toHaveBeenCalledTimes(1);
    expect(observer).toHaveBeenCalledTimes(2);
    expect(placeOf(2)).toEqual(['0px', '0px']);
    unmount();
    expect(disconnect).toHaveBeenCalledTimes(2);
  });

  it('does not move the cards a person already works with', () => {
    const { rerender } = render(
      <PackedCards loading={false} cards={[card(1, 100), card(2, 100), card(3, 100)]} />,
    );
    fireEvent.pointerDown(screen.getByText('card 1'));
    rerender(<PackedCards loading cards={[card(1, 316), card(2, 150), card(3, 150)]} />);
    rerender(<PackedCards loading={false} cards={[card(1, 316), card(2, 150), card(3, 150)]} />);

    expect(placeOf(3)).toEqual(['0px', '116px']);
  });
});
