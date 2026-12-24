import { useRef } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { spoolsAPI, type SpoolCatalogQuestion } from '../api/client';
import { apiErrorDetail, apiErrorStatus } from '../utils/apiErrorDetail';
import { catalogFilamentName } from '../utils/spoolCatalogNames';
import { spoolQueryKeys } from '../utils/spoolQueries';
import { translateApiError } from '../utils/translateApiError';
import { CatalogSwatch, SpoolCatalogPairView } from './SpoolCatalogPairView';
import { toast } from './Toast';

interface SpoolCatalogQuestionCardProps {
  question: SpoolCatalogQuestion;
  onAnswered: (spoolIds: number[]) => void;
}

const PLAIN_BUTTON = 'flex-1 rounded-lg border border-white/15 px-3 py-2 text-sm text-slate-200 transition hover:bg-white/10 disabled:cursor-not-allowed disabled:opacity-50 sm:flex-none';

/** Asks whether the filament an import chose for some spools is the right one. */
export function SpoolCatalogQuestionCard({ question, onAnswered }: SpoolCatalogQuestionCardProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const { filament: linked, better } = question;
  // The buttons are disabled a render later than a double click arrives.
  const inFlightRef = useRef(false);

  const answerMutation = useMutation({
    mutationFn: (filamentId: number | null) => spoolsAPI.answerCatalogQuestion({
      spool_ids: question.spool_ids,
      linked_filament_id: linked.id,
      filament_id: filamentId,
    }),
    onSuccess: ({ spool_ids: answered }, filamentId) => {
      if (answered.length === 0) {
        toast.info(t('profilePage.spoolCatalogOffers.changed'));
      } else {
        toast.success(filamentId === linked.id
          ? t('profilePage.spoolCatalogOffers.kept')
          : filamentId === null || better === null
            ? t('profilePage.spoolCatalogOffers.unlinked')
            : t('profilePage.spoolCatalogOffers.relinked', { name: catalogFilamentName(better) }));
        onAnswered(answered);
      }
      void queryClient.invalidateQueries({ queryKey: spoolQueryKeys.root });
      if (filamentId !== linked.id) void queryClient.invalidateQueries({ queryKey: ['user-presets'] });
    },
    onError: (error: unknown) => {
      if (apiErrorStatus(error) === 409 && apiErrorDetail(error) === 'ERR_CONFLICT') {
        toast.error(t('profilePage.spoolCatalogOffers.changed'));
        void queryClient.invalidateQueries({ queryKey: spoolQueryKeys.root });
        return;
      }
      toast.error(translateApiError(t, apiErrorDetail(error), t('profilePage.spoolCatalogOffers.answerError')));
    },
    onSettled: () => { inFlightRef.current = false; },
  });
  const answer = (filamentId: number | null) => {
    if (inFlightRef.current) return;
    inFlightRef.current = true;
    answerMutation.mutate(filamentId);
  };

  return (
    <article className="rounded-xl border border-white/10 bg-white/[0.035] p-3">
      <div className="flex items-center gap-3">
        <SpoolCatalogPairView
          pair={question}
          caption={t('profilePage.spoolCatalogOffers.linkedNow', { count: question.spool_ids.length })}
        />
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-white/10 pt-3">
        <p className="w-full text-sm text-amber-200 [overflow-wrap:anywhere] sm:w-auto sm:min-w-[180px] sm:flex-1">
          {t('profilePage.spoolCatalogOffers.question', { name: catalogFilamentName(linked) })}
        </p>
        <div className="flex w-full flex-wrap gap-2 sm:w-auto sm:max-w-full">
          <button
            type="button"
            onClick={() => answer(linked.id)}
            disabled={answerMutation.isPending}
            className={PLAIN_BUTTON}
          >
            {t('profilePage.spoolCatalogOffers.keep')}
          </button>
          {better ? (
            <button
              type="button"
              onClick={() => answer(better.id)}
              disabled={answerMutation.isPending}
              className="inline-flex flex-1 items-center justify-center gap-2 rounded-lg bg-cyan-400 px-3 py-2 text-sm font-semibold text-slate-950 transition hover:bg-cyan-300 disabled:cursor-not-allowed disabled:opacity-50 sm:flex-initial"
            >
              <CatalogSwatch hex={better.color_hex} />
              <span className="min-w-0 [overflow-wrap:anywhere]">
                {t('profilePage.spoolCatalogOffers.isBetter', { name: catalogFilamentName(better, false) })}
              </span>
            </button>
          ) : (
            <button
              type="button"
              onClick={() => answer(null)}
              disabled={answerMutation.isPending}
              className={PLAIN_BUTTON}
            >
              {t('profilePage.spoolCatalogOffers.unlink')}
            </button>
          )}
        </div>
      </div>
    </article>
  );
}
