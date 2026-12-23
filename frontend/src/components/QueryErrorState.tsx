import { AlertTriangle, RefreshCw } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { translateApiError } from '../utils/translateApiError';

interface QueryErrorStateProps {
  /** What could not be loaded. */
  message: string;
  /** The caught error; its reason is shown when the server or the network gave one. */
  error?: unknown;
  onRetry: () => void;
  isRetrying?: boolean;
  /** A strip above data that did load, instead of a block in place of the data. */
  compact?: boolean;
}

/** A failed load says so and offers another try; it never passes for "nothing here". */
export function QueryErrorState({ message, error, onRetry, isRetrying = false, compact = false }: QueryErrorStateProps) {
  const { t } = useTranslation();
  const reason = error == null ? '' : translateApiError(t, error, '');
  const text = (
    <>
      <p className="text-sm leading-6 text-rose-100">{message}</p>
      {reason && reason !== message && <p className="text-sm leading-6 text-rose-100/75">{reason}</p>}
    </>
  );
  const retry = (
    <button
      type="button"
      onClick={onRetry}
      disabled={isRetrying}
      className="inline-flex shrink-0 items-center gap-2 rounded-xl border border-rose-300/20 bg-rose-300/10 px-4 py-2.5 text-sm font-semibold text-rose-100 transition hover:bg-rose-300/20 disabled:opacity-60"
    >
      <RefreshCw className={`h-4 w-4 ${isRetrying ? 'animate-spin' : ''}`} />
      {t('common.retry')}
    </button>
  );

  if (compact) {
    return (
      <div role="alert" className="flex flex-wrap items-center gap-x-4 gap-y-3 rounded-2xl border border-rose-400/20 bg-rose-400/[0.06] px-4 py-3">
        <AlertTriangle className="h-5 w-5 shrink-0 text-rose-200" />
        <div className="min-w-0 flex-1 basis-56">{text}</div>
        {retry}
      </div>
    );
  }

  return (
    <div role="alert" className="flex min-h-56 flex-col items-center justify-center rounded-2xl border border-rose-400/20 bg-rose-400/[0.06] px-6 py-8 text-center">
      <div className="mb-4 flex h-12 w-12 items-center justify-center rounded-2xl border border-rose-400/20 bg-rose-400/10 text-rose-200">
        <AlertTriangle className="h-6 w-6" />
      </div>
      <div className="max-w-lg">{text}</div>
      <div className="mt-4">{retry}</div>
    </div>
  );
}

interface FailableQuery {
  isError: boolean;
  isFetching: boolean;
  error: unknown;
  refetch: () => unknown;
}

/** One strip for a screen built from several requests: shown while any of them failed, retries those. */
export function FailedLoadNotice({ message, queries }: { message: string; queries: FailableQuery[] }) {
  const failed = queries.filter((query) => query.isError);
  if (failed.length === 0) return null;
  return (
    <QueryErrorState
      compact
      message={message}
      error={failed[0].error}
      onRetry={() => failed.forEach((query) => void query.refetch())}
      isRetrying={failed.some((query) => query.isFetching)}
    />
  );
}
