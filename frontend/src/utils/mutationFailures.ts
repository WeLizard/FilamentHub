import { MutationCache } from '@tanstack/react-query';

import { toast } from '../components/Toast';
import i18n from '../i18n';
import { apiErrorStatus } from './apiErrorDetail';
import { translateApiError } from './translateApiError';

declare module '@tanstack/react-query' {
  interface Register {
    mutationMeta: {
      /** The screen shows this failure itself, or nobody asked for the action. */
      failureHandled?: boolean;
    };
  }
}

/** An action that failed without a handler of its own still tells the person why. */
export function createMutationCache(): MutationCache {
  return new MutationCache({
    onError: (error, _variables, _context, mutation) => {
      if (mutation.options.onError || mutation.meta?.failureHandled) return;
      // An ended session has its own dialog.
      if (apiErrorStatus(error) === 401) return;
      toast.error(translateApiError(i18n.t, error));
    },
  });
}
