import { describe, expect, it } from 'vitest';

type Texts = { [key: string]: string | Texts };

const sources = import.meta.glob<string>(
  ['../**/*.{ts,tsx}', '!../**/*.test.{ts,tsx}', '!./**'],
  { query: '?raw', import: 'default', eager: true },
);
const localeFiles = import.meta.glob<Texts>('../locales/*/*.json', { import: 'default', eager: true });

/** Literal keys only: `t('a.b')`. A key built at run time is the business of the screen's own test. */
const LITERAL_KEY = /(?<![\w.$])(?:i18n\.)?t\(\s*(['"])([A-Za-z]\w*(?:\.[\w-]+)+)\1/g;
const PLURAL_SUFFIXES = ['', '_zero', '_one', '_two', '_few', '_many', '_other'];

const hasText = (texts: Texts, key: string) => {
  const parts = key.split('.');
  const last = parts.pop() as string;
  let node: string | Texts | undefined = texts;
  for (const part of parts) {
    node = typeof node === 'object' ? node[part] : undefined;
  }
  return typeof node === 'object' && PLURAL_SUFFIXES.some((suffix) => last + suffix in (node as Texts));
};

describe('texts of the interface', () => {
  it.each(['ru', 'en', 'zh'])('has every text the screens ask for in %s', (locale) => {
    const texts: Texts = Object.assign(
      {},
      ...Object.entries(localeFiles)
        .filter(([path]) => path.includes(`/locales/${locale}/`))
        .map(([, content]) => content),
    );
    const missing = Object.entries(sources).flatMap(([path, source]) =>
      [...source.matchAll(LITERAL_KEY)]
        .map((match) => match[2])
        .filter((key) => !hasText(texts, key))
        .map((key) => `${path}: ${key}`),
    );

    expect(missing).toEqual([]);
  });
});
