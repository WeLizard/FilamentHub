import { describe, expect, it } from 'vitest';

import { quoteMarketRules, resolveQuoteMarket } from '../utils/quoteMarket';

describe('which market a quote follows', () => {
  it('follows the currency when nothing was chosen', () => {
    expect(resolveQuoteMarket('', 'RUB')).toBe('ru');
    expect(resolveQuoteMarket('', 'KZT')).toBe('ru');
    expect(resolveQuoteMarket('', 'CNY')).toBe('cn');
    expect(resolveQuoteMarket('', 'EUR')).toBe('intl');
    expect(resolveQuoteMarket('', 'USD')).toBe('intl');
  });

  it('lets a person overrule the currency', () => {
    expect(resolveQuoteMarket('intl', 'RUB')).toBe('intl');
    expect(resolveQuoteMarket('ru', 'EUR')).toBe('ru');
  });

  it('falls back to the international layout on nonsense', () => {
    expect(resolveQuoteMarket(null, null)).toBe('intl');
    expect(resolveQuoteMarket('mars', 'XYZ')).toBe('intl');
  });
});

describe('what each market shows', () => {
  it('asks for the details Russia expects', () => {
    const rules = quoteMarketRules('ru');

    expect(rules.showTaxCode).toBe(true);
    expect(rules.registrationIdKey).toBeTruthy();
    expect(rules.showTaxLine).toBe(false);
    expect(rules.numberPrefix).toBe('КП');
  });

  it('asks for a registration number and shows tax separately abroad', () => {
    const rules = quoteMarketRules('intl');

    expect(rules.showTaxCode).toBe(false);
    expect(rules.registrationIdKey).toBeTruthy();
    expect(rules.showTaxLine).toBe(true);
  });

  it('uses the one unified code in China', () => {
    const rules = quoteMarketRules('cn');

    expect(rules.registrationIdKey).toBeNull();
    expect(rules.showTaxCode).toBe(false);
    expect(rules.showTaxLine).toBe(true);
  });
});
