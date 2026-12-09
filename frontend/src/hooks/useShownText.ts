import { useCallback, useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { browserLanguages, substituteText, type ShownText } from '../utils/wordSubstitutes';

export const wordSubstitutesQueryKey = ['word-substitutes'] as const;

/**
 * How a stored name is shown to this reader: words from the substitutes table
 * are replaced unless the reader's browser languages include a language where
 * the word is ordinary. The table is small and fetched once per session.
 */
export function useShownText(): (text: string | null | undefined) => ShownText {
  const { i18n } = useTranslation();
  const { data: substitutes = [] } = useQuery({
    queryKey: wordSubstitutesQueryKey,
    // Loaded inside the query: a name component must not pull the API client
    // into every module that shows a name, and without the table names are
    // simply shown as stored.
    queryFn: async () => (await import('../api/client')).textModerationAPI.publicSubstitutes(),
    staleTime: 10 * 60_000,
    gcTime: 60 * 60_000,
    retry: 1,
  });
  const readers = useMemo(() => browserLanguages(), []);
  const language = i18n?.resolvedLanguage || i18n?.language || 'en';
  return useCallback(
    (text) => substituteText(text, substitutes, readers, language),
    [substitutes, readers, language],
  );
}
