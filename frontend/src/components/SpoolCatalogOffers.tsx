import { useId, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Check, Loader2, X } from 'lucide-react';

import { spoolsAPI, type SpoolCatalogOffer, type SpoolCatalogPair, type SpoolCatalogQuestion } from '../api/client';
import { apiErrorDetail, apiErrorStatus } from '../utils/apiErrorDetail';
import { catalogPairs, countCatalogSpools } from '../utils/spoolCatalogNames';
import { spoolQueryKeys } from '../utils/spoolQueries';
import { safeStorage } from '../utils/storage';
import { translateApiError } from '../utils/translateApiError';
import { ModalOverlay } from './ModalOverlay';
import { SpoolCatalogPairView } from './SpoolCatalogPairView';
import { SpoolCatalogQuestionCard } from './SpoolCatalogQuestionCard';
import { toast } from './Toast';

const itemKey = (item: SpoolCatalogPair) => catalogPairs(item)[0];

function readRefused(storageKey: string): string[] {
  try {
    const stored: unknown = JSON.parse(safeStorage.get(storageKey) ?? '[]');
    return Array.isArray(stored) ? stored.filter((pair): pair is string => typeof pair === 'string') : [];
  } catch {
    return [];
  }
}

/**
 * Tells the owner that imported spools are in the catalogue now, and links
 * them; asks about the ones an import linked to a filament they are not.
 */
export function SpoolCatalogOffers({ userId }: { userId: number }) {
  const { t } = useTranslation();
  const storageKey = `fh:spool-catalog-offers:refused:${userId}`;
  // Kept as pairs: the same spools may fit another filament later.
  const [refused, setRefused] = useState(() => readRefused(storageKey));
  // Answered already, but the list from the server still has them.
  const [answered, setAnswered] = useState<string[]>([]);
  const [isOpen, setIsOpen] = useState(false);
  const { data } = useQuery({
    queryKey: spoolQueryKeys.catalogOffers(userId),
    queryFn: ({ signal }) => spoolsAPI.catalogOffers(signal),
    staleTime: 5 * 60_000,
  });

  const isOpenItem = (item: SpoolCatalogPair) => (
    catalogPairs(item).some((pair) => !refused.includes(pair) && !answered.includes(pair))
  );
  const offers = (data?.items ?? []).filter(isOpenItem);
  const questions = (data?.questions ?? []).filter(isOpenItem);
  const settle = (items: SpoolCatalogPair[], spoolIds: number[]) => {
    const done = new Set(spoolIds);
    setAnswered((pairs) => [...pairs, ...items.flatMap((item) => (
      catalogPairs(item).filter((_, index) => done.has(item.spool_ids[index]))
    ))]);
  };
  const refuse = (declined: SpoolCatalogPair[]) => {
    if (declined.length === 0) return;
    // Pairs that are not shown any more have nothing left to hide.
    const shown = new Set([...(data?.items ?? []), ...(data?.questions ?? [])].flatMap(catalogPairs));
    const next = [...new Set([...refused.filter((pair) => shown.has(pair)), ...declined.flatMap(catalogPairs)])];
    safeStorage.set(storageKey, JSON.stringify(next));
    setRefused(next);
  };

  if (offers.length === 0 && questions.length === 0) {
    // Otherwise the window would open by itself for the next find.
    if (isOpen) setIsOpen(false);
    return null;
  }
  const toCheck = countCatalogSpools(questions);
  return (
    <section className="glass-panel relative flex flex-wrap items-center gap-3 rounded-2xl border border-cyan-400/40 p-4 pr-12">
      <div className="min-w-[220px] flex-1">
        <h4 className="text-sm font-semibold text-white">
          {offers.length > 0
            ? t('profilePage.spoolCatalogOffers.found', { count: countCatalogSpools(offers) })
            : t('profilePage.spoolCatalogOffers.wrong', { count: toCheck })}
        </h4>
        <p className="mt-1 text-xs text-gray-300">
          {offers.length > 0
            ? t('profilePage.spoolCatalogOffers.benefit')
            : t('profilePage.spoolCatalogOffers.whyCheck')}
        </p>
        {offers.length > 0 && questions.length > 0 && (
          <p className="mt-1 text-xs text-amber-200">{t('profilePage.spoolCatalogOffers.alsoWrong', { count: toCheck })}</p>
        )}
      </div>
      <button
        type="button"
        onClick={() => setIsOpen(true)}
        className="rounded-xl bg-cyan-400 px-4 py-2.5 text-sm font-semibold text-slate-950 transition hover:bg-cyan-300"
      >
        {offers.length > 0
          ? t('profilePage.spoolCatalogOffers.open')
          : t('profilePage.spoolCatalogOffers.check')}
      </button>
      <button
        type="button"
        onClick={() => refuse([...questions, ...offers])}
        title={t('profilePage.spoolCatalogOffers.hide')}
        aria-label={t('profilePage.spoolCatalogOffers.hide')}
        className="absolute right-3 top-3 rounded-lg p-1.5 text-gray-400 transition hover:bg-white/10 hover:text-white"
      >
        <X className="h-4 w-4" />
      </button>
      {isOpen && (
        <SpoolCatalogOffersDialog
          offers={offers}
          questions={questions}
          onAnswered={settle}
          onClose={() => setIsOpen(false)}
          onLinked={(chosen, spoolIds, declined) => {
            if (questions.length === 0) setIsOpen(false);
            settle(chosen, spoolIds);
            refuse(declined);
          }}
        />
      )}
    </section>
  );
}

interface SpoolCatalogOffersDialogProps {
  offers: SpoolCatalogOffer[];
  questions: SpoolCatalogQuestion[];
  onAnswered: (questions: SpoolCatalogQuestion[], spoolIds: number[]) => void;
  onClose: () => void;
  /** ``declined`` are the offers the person left unticked. */
  onLinked: (chosen: SpoolCatalogOffer[], spoolIds: number[], declined: SpoolCatalogOffer[]) => void;
}

function SpoolCatalogOffersDialog({
  offers, questions, onAnswered, onClose, onLinked,
}: SpoolCatalogOffersDialogProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const titleId = useId();
  const [answers, setAnswers] = useState<Record<string, boolean>>({});
  const isPicked = (offer: SpoolCatalogOffer) => answers[itemKey(offer)] ?? offer.certain;
  const picked = offers.filter(isPicked);
  const count = countCatalogSpools(picked);
  // The button is disabled a render later than a double click arrives.
  const inFlightRef = useRef(false);

  const linkMutation = useMutation({
    mutationFn: (chosen: SpoolCatalogOffer[]) => spoolsAPI.linkCatalogOffers(
      chosen.map((offer) => ({ filament_id: offer.filament.id, spool_ids: offer.spool_ids })),
    ),
    onSuccess: ({ linked_spool_ids: linked }, chosen) => {
      const total = countCatalogSpools(chosen);
      if (linked.length === total) {
        toast.success(t('profilePage.spoolCatalogOffers.done', { count: total }));
      } else {
        toast.info(t('profilePage.spoolCatalogOffers.partlyDone', { linked: linked.length, total }));
      }
      onLinked(chosen, linked, offers.filter((offer) => !chosen.includes(offer)));
      void queryClient.invalidateQueries({ queryKey: spoolQueryKeys.root });
      void queryClient.invalidateQueries({ queryKey: ['user-presets'] });
    },
    onError: (error: unknown) => {
      if (apiErrorStatus(error) === 409) {
        toast.error(t('profilePage.spoolCatalogOffers.changed'));
        void queryClient.invalidateQueries({ queryKey: spoolQueryKeys.root });
        return;
      }
      toast.error(translateApiError(t, apiErrorDetail(error), t('profilePage.spoolCatalogOffers.error')));
    },
    onSettled: () => { inFlightRef.current = false; },
  });
  const submit = () => {
    if (inFlightRef.current) return;
    inFlightRef.current = true;
    linkMutation.mutate(picked);
  };

  const row = (offer: SpoolCatalogOffer) => (
    <label
      key={itemKey(offer)}
      className="flex cursor-pointer items-center gap-3 rounded-xl border border-white/10 bg-white/[0.035] px-3 py-2.5 transition focus-within:ring-2 focus-within:ring-cyan-300/60 hover:bg-white/[0.06]"
    >
      <input
        type="checkbox"
        checked={isPicked(offer)}
        disabled={linkMutation.isPending}
        onChange={(event) => setAnswers({ ...answers, [itemKey(offer)]: event.target.checked })}
        className="peer sr-only"
      />
      <span
        aria-hidden
        className="flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-[5px] border border-white/30 text-transparent peer-checked:border-cyan-400 peer-checked:bg-cyan-400 peer-checked:text-slate-950"
      >
        <Check className="h-3.5 w-3.5" strokeWidth={3} />
      </span>
      <SpoolCatalogPairView pair={offer} />
    </label>
  );
  const certain = offers.filter((offer) => offer.certain);
  const doubtful = offers.filter((offer) => !offer.certain);
  const [title, intro] = questions.length === 0
    ? ['title', 'intro']
    : offers.length === 0 ? ['checkTitle', 'checkIntro'] : ['bothTitle', 'bothIntro'];

  return (
    <ModalOverlay
      onClose={onClose}
      dialogLabelledBy={titleId}
      contentClassName="flex min-h-full items-end justify-center sm:items-center sm:p-4"
    >
      <section className="flex max-h-[100dvh] w-full flex-col overflow-hidden rounded-t-3xl border border-white/10 bg-slate-950 shadow-2xl sm:max-h-[90dvh] sm:max-w-2xl sm:rounded-3xl">
        <header className="flex items-start gap-3 border-b border-white/10 px-4 py-4 sm:px-6">
          <div className="min-w-0 flex-1">
            <h2 id={titleId} className="text-lg font-semibold text-white">{t(`profilePage.spoolCatalogOffers.${title}`)}</h2>
            <p className="mt-0.5 text-xs text-slate-400">{t(`profilePage.spoolCatalogOffers.${intro}`)}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-2 text-slate-400 transition hover:bg-white/10 hover:text-white"
            aria-label={t('common.close')}
          >
            <X className="h-5 w-5" />
          </button>
        </header>
        <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-4 sm:px-6">
          {questions.length > 0 && offers.length > 0 && (
            <p className="text-xs text-slate-300">{t('profilePage.spoolCatalogOffers.checkNote')}</p>
          )}
          {questions.map((question) => (
            <SpoolCatalogQuestionCard
              key={itemKey(question)}
              question={question}
              onAnswered={(spoolIds) => onAnswered([question], spoolIds)}
            />
          ))}
          {questions.length > 0 && certain.length > 0 && (
            <p className="pt-3 text-xs text-slate-300">{t('profilePage.spoolCatalogOffers.linkNote')}</p>
          )}
          {certain.map(row)}
          {doubtful.length > 0 && (
            <p className={`text-xs text-amber-200 ${certain.length + questions.length > 0 ? 'pt-3' : ''}`}>
              {t('profilePage.spoolCatalogOffers.doubtful')}
            </p>
          )}
          {doubtful.map(row)}
        </div>
        <footer className="flex flex-wrap justify-end gap-2 border-t border-white/10 p-4 sm:px-6">
          <button
            type="button"
            onClick={onClose}
            className="rounded-xl border border-white/10 px-4 py-2.5 text-sm text-slate-200 transition hover:bg-white/10"
          >
            {t('profilePage.spoolCatalogOffers.later')}
          </button>
          {offers.length > 0 && (
            <button
              type="button"
              onClick={submit}
              disabled={count === 0 || linkMutation.isPending}
              className="inline-flex items-center gap-2 rounded-xl bg-cyan-400 px-4 py-2.5 text-sm font-semibold text-slate-950 transition hover:bg-cyan-300 disabled:cursor-not-allowed disabled:bg-slate-700 disabled:text-slate-400"
            >
              {linkMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
              {count === 0
                ? t('profilePage.spoolCatalogOffers.submitPlain')
                : t('profilePage.spoolCatalogOffers.submit', { count })}
            </button>
          )}
        </footer>
      </section>
    </ModalOverlay>
  );
}
