import { describe, expect, it } from 'vitest';
import { parseThermochromicTemp } from './thermochromicTemp';

describe('parseThermochromicTemp', () => {
  it.each([['31', 31], [' 45 ', 45], ['-5', -5], ['300', 300]])('accepts %j', (text, expected) => {
    expect(parseThermochromicTemp(text)).toBe(expected);
  });

  it.each(['', '  ', 'abc', '31.5', '301', '-21', '3 1'])('rejects %j', (text) => {
    expect(parseThermochromicTemp(text)).toBeNull();
  });
});
