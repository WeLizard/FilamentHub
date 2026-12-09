import { describe, expect, it } from 'vitest';
import { substituteText, type WordSubstitute } from './wordSubstitutes';

const NEGRO: WordSubstitute = {
  id: 1,
  word: 'negro',
  native_languages: ['es', 'pt'],
  substitute_ru: 'Чёрный',
  substitute_en: 'Black',
  substitute_zh: '黑色',
};

// The backend applies the same rule to server-rendered pages
// (backend/tests/text_moderation_test.py); the two must agree.
describe('substituteText', () => {
  it.each([
    [['en'], 'en', 'Kingroon PLA Black'],
    [['ru', 'en'], 'ru', 'Kingroon PLA Чёрный'],
    [['zh'], 'zh', 'Kingroon PLA 黑色'],
    [['es', 'en'], 'en', 'Kingroon PLA Negro'],
    [['pt'], 'ru', 'Kingroon PLA Negro'],
  ])('readers %j on the %s interface see %s', (readers, language, shown) => {
    expect(substituteText('Kingroon PLA Negro', [NEGRO], readers, language).shown).toBe(shown);
  });

  it('keeps the original, the case and other words', () => {
    expect(substituteText('PLA NEGRO', [NEGRO], ['en'], 'en')).toEqual({
      shown: 'PLA BLACK',
      original: 'PLA NEGRO',
      replaced: true,
    });
    expect(substituteText('Negroni Red', [NEGRO], ['en'], 'en').replaced).toBe(false);
  });
});
