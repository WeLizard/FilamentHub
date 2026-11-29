import { describe, expect, it } from 'vitest';
import { normalizeColorHex } from './colorHex';

describe('normalizeColorHex', () => {
  it.each(['000000', '#000000', ' 000000 ', ' #000000 '])('normalizes %s to canonical uppercase RGB HEX', (value) => {
    expect(normalizeColorHex(value)).toBe('#000000');
  });

  it.each(['', '   ', '#000', '00000', '#GG0000', '##000000'])('rejects invalid RGB HEX %j', (value) => {
    expect(normalizeColorHex(value)).toBeNull();
  });
});
