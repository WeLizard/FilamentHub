/**
 * Display-time substitutes for words that read differently across languages.
 *
 * "negro" is "black" in Spanish and Portuguese and a slur in English. The
 * stored name never changes; when it is shown, the word stays as is for a
 * reader whose browser languages include one of its native languages, and
 * anyone else sees the substitute in the interface language. The backend
 * applies the same rule to server-rendered pages
 * (backend/app/services/word_substitutes.py).
 */

export interface WordSubstitute {
  id: number;
  word: string;
  native_languages: string[];
  substitute_ru: string;
  substitute_en: string;
  substitute_zh: string;
}

export interface ShownText {
  shown: string;
  original: string;
  replaced: boolean;
}

export function browserLanguages(): string[] {
  if (typeof navigator === 'undefined') return [];
  const list = navigator.languages?.length ? navigator.languages : [navigator.language];
  const codes: string[] = [];
  for (const tag of list) {
    const code = (tag || '').toLowerCase().split('-')[0];
    if (code && !codes.includes(code)) codes.push(code);
  }
  return codes;
}

function substituteFor(item: WordSubstitute, interfaceLanguage: string): string {
  const language = interfaceLanguage.toLowerCase().split('-')[0];
  if (language === 'ru') return item.substitute_ru;
  if (language === 'zh') return item.substitute_zh;
  return item.substitute_en;
}

function matchCase(source: string, replacement: string): string {
  if (source.length > 1 && source === source.toLocaleUpperCase() && source !== source.toLocaleLowerCase()) {
    return replacement.toLocaleUpperCase();
  }
  if (source === source.toLocaleLowerCase()) return replacement.toLocaleLowerCase();
  return replacement;
}

const escapeForPattern = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

export function substituteText(
  text: string | null | undefined,
  substitutes: readonly WordSubstitute[],
  readerLanguages: readonly string[],
  interfaceLanguage: string,
): ShownText {
  const original = text ?? '';
  if (!original || substitutes.length === 0) {
    return { shown: original, original, replaced: false };
  }
  let shown = original;
  for (const item of substitutes) {
    if (item.native_languages.some((code) => readerLanguages.includes(code))) continue;
    const replacement = substituteFor(item, interfaceLanguage);
    const pattern = new RegExp(
      `(?<![\\p{L}\\p{N}_])${escapeForPattern(item.word)}(?![\\p{L}\\p{N}_])`,
      'giu',
    );
    shown = shown.replace(pattern, (match) => matchCase(match, replacement));
  }
  return { shown, original, replaced: shown !== original };
}
