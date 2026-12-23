import { describe, it, expect } from 'vitest';
import { translateApiError } from '../utils/translateApiError';
import type { TFunction } from 'i18next';
import serverCodes from '../../../backend/app/core/errors.py?raw';
import en from '../locales/en/translation.json';
import ru from '../locales/ru/translation.json';
import zh from '../locales/zh/translation.json';

/** Create a mock t() that looks up keys from a flat dictionary. */
function createMockT(translations: Record<string, string> = {}): TFunction {
  return ((key: string, params?: Record<string, unknown>) => {
    const val = translations[key];
    if (!val) return key; // i18next returns key when missing
    if (!params) return val;
    // Simple interpolation: {{param}}
    return val.replace(/\{\{(\w+)\}\}/g, (_, k) => String(params[k] ?? `{{${k}}}`));
  }) as unknown as TFunction;
}

const defaultTranslations: Record<string, string> = {
  'apiErrors.UNKNOWN_ERROR': 'Unknown error',
  'apiErrors.ERR_USER_NOT_FOUND': 'User not found',
  'apiErrors.ERR_FIELD_TOO_SHORT': 'Field "{{field_name}}" is too short (min {{min_length}})',
  'apiErrors.ERR_ACCESS_DENIED': 'Access denied',
  'apiErrors.ERR_TOO_MANY_REQUESTS': 'Too many attempts',
  'apiErrors.ERR_INTERNAL_ERROR': 'The server failed',
  'apiErrors.ERR_REQUEST_TIMEOUT': 'The server is not responding',
  'apiErrors.ERR_PASSWORD_NEEDS_DIGIT': 'The password needs a digit',
  'apiErrors.validation.message': '{{field}}: {{reason}}',
  'apiErrors.validation.required': 'required',
  'apiErrors.validation.tooLong': 'at most {{max_length}} characters',
  'apiErrors.validation.email': 'not a valid address',
  'apiErrors.validation.invalid': 'not allowed',
  'apiErrors.validation.form': 'Check the form',
  'fieldNames.field': 'Field',
  'fieldNames.username': 'Username',
};

describe('translateApiError', () => {
  const t = createMockT(defaultTranslations);

  describe('null / undefined', () => {
    it('returns fallback when detail is null', () => {
      expect(translateApiError(t, null, 'my fallback')).toBe('my fallback');
    });

    it('returns UNKNOWN_ERROR when null and no fallback', () => {
      expect(translateApiError(t, null)).toBe('Unknown error');
    });

    it('returns UNKNOWN_ERROR for undefined', () => {
      expect(translateApiError(t, undefined)).toBe('Unknown error');
    });
  });

  describe('structured error { code, params }', () => {
    it('translates code without params', () => {
      expect(translateApiError(t, { code: 'ERR_USER_NOT_FOUND' })).toBe('User not found');
    });

    it('translates code with params', () => {
      const result = translateApiError(t, {
        code: 'ERR_FIELD_TOO_SHORT',
        params: { field_name: 'username', min_length: 3 },
      });
      expect(result).toBe('Field "Username" is too short (min 3)');
    });

    it('falls back to code when translation missing', () => {
      expect(translateApiError(t, { code: 'ERR_UNKNOWN_CODE_XYZ' })).toBe('ERR_UNKNOWN_CODE_XYZ');
    });

    it('uses provided fallback when translation missing', () => {
      expect(translateApiError(t, { code: 'ERR_UNKNOWN_CODE_XYZ' }, 'custom')).toBe('custom');
    });
  });

  describe('string error', () => {
    it('translates ERR_ prefixed string', () => {
      expect(translateApiError(t, 'ERR_ACCESS_DENIED')).toBe('Access denied');
    });

    it('returns ERR_ code as-is when no translation', () => {
      expect(translateApiError(t, 'ERR_SOMETHING_NEW')).toBe('ERR_SOMETHING_NEW');
    });

    it('returns legacy Russian text as-is', () => {
      expect(translateApiError(t, 'Пользователь не найден')).toBe('Пользователь не найден');
    });
  });

  describe('the caught error itself', () => {
    const refused = (status: number, data: unknown) =>
      Object.assign(new Error('Request failed'), { code: 'ERR_BAD_REQUEST', response: { status, data } });

    it('gives the reason of the server, not the fallback', () => {
      const error = refused(403, { detail: { code: 'ERR_ACCESS_DENIED' } });
      expect(translateApiError(t, error, 'Could not save')).toBe('Access denied');
    });

    it('explains a rate limit that came without a reason', () => {
      expect(translateApiError(t, refused(429, { error: 'Rate limit exceeded' }), 'Could not save'))
        .toBe('Too many attempts');
    });

    it('keeps the fallback for a failure without a reason', () => {
      expect(translateApiError(t, refused(502, '<html>'), 'Could not save')).toBe('Could not save');
      expect(translateApiError(t, new Error('boom'), 'Could not save')).toBe('Could not save');
    });

    it('never shows what a crashed server says about itself', () => {
      const crash = refused(500, { detail: 'Internal Server Error' });
      expect(translateApiError(t, crash, 'Could not save')).toBe('Could not save');
      expect(translateApiError(t, crash, '')).toBe('The server failed');
      expect(translateApiError(t, refused(502, '<html>'), '')).toBe('The server is not responding');
    });
  });

  describe('field checks of the server', () => {
    const field = (issue: Record<string, unknown>) => translateApiError(t, [issue], undefined);

    it('names the field and the reason instead of the English text', () => {
      expect(field({ loc: ['body', 'username'], type: 'missing', msg: 'Field required' }))
        .toBe('Username: required');
      expect(field({
        loc: ['body', 'username'], type: 'string_too_long',
        msg: 'String should have at most 100 characters', ctx: { max_length: 100 },
      })).toBe('Username: at most 100 characters');
      expect(field({
        loc: ['body', 'backup_mailbox'], type: 'value_error', msg: 'value is not a valid email address: x',
      })).toBe('Field: not a valid address');
      expect(field({ loc: ['body', 'lines', 0, 'kind'], type: 'literal_error', msg: "Input should be 'x'" }))
        .toBe('Field: not allowed');
    });

    it('reads a code a check was raised with', () => {
      expect(field({
        loc: ['body', 'password'], type: 'value_error', msg: 'Value error, ERR_PASSWORD_NEEDS_DIGIT',
      })).toBe('The password needs a digit');
    });

    it('does not show a developer text about the whole form', () => {
      const issue = { loc: ['body'], type: 'value_error', msg: 'Value error, brand_id is required' };
      expect(field(issue)).toBe('Check the form');
      expect(translateApiError(t, [issue], 'Could not save')).toBe('Could not save');
    });

    it('returns fallback for empty array', () => {
      expect(translateApiError(t, [], 'fallback')).toBe('fallback');
    });
  });

  it.each([['ru', ru], ['en', en], ['zh', zh]])('has a text in %s for every server code', (_language, texts) => {
    const codes = [...serverCodes.matchAll(/^ERR_\w+ = "(ERR_\w+)"/gm)].map((match) => match[1]);
    expect(codes.length).toBeGreaterThan(400);
    expect(codes.filter((code) => !(code in texts.apiErrors))).toEqual([]);
  });

  describe('unexpected types', () => {
    it('returns UNKNOWN_ERROR for number', () => {
      expect(translateApiError(t, 42)).toBe('Unknown error');
    });

    it('returns UNKNOWN_ERROR for boolean', () => {
      expect(translateApiError(t, true)).toBe('Unknown error');
    });
  });
});
