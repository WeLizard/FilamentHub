import { describe, expect, it } from 'vitest';
import { isHexColorName, normalizeColorHex } from './colorHex';

describe('normalizeColorHex', () => {
  it.each(['000000', '#000000', ' 000000 ', ' #000000 '])('normalizes %s to canonical uppercase RGB HEX', (value) => {
    expect(normalizeColorHex(value)).toBe('#000000');
  });

  it.each(['', '   ', '#000', '00000', '#GG0000', '##000000'])('rejects invalid RGB HEX %j', (value) => {
    expect(normalizeColorHex(value)).toBeNull();
  });
});

describe('isHexColorName', () => {
  it.each(['#7D26D9', '#fff', '474950', ' #FF0000 '])('treats %j as a HEX code', (value) => {
    expect(isHexColorName(value)).toBe(true);
  });

  it.each(['Red', 'Shiny Gold', 'Facade', 'Decade', '', null])('keeps %j as a colour name', (value) => {
    expect(isHexColorName(value)).toBe(false);
  });
});
