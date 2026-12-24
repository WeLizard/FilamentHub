import { useId, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { ArrowRight, Check, Loader2, X } from 'lucide-react';

import { spoolsAPI, type SpoolCatalogOffer } from '../api/client';
import { apiErrorDetail, apiErrorStatus } from '../utils/apiErrorDetail';
import { isHexColorName, normalizeColorHex } from '../utils/colorHex';
import { spoolQueryKeys } from '../utils/spoolQueries';
import { safeStorage } from '../utils/storage';
import { translateApiError } from '../utils/translateApiError';
import { ModalOverlay } from './ModalOverlay';
import { toast } from './Toast';

/** An offer is refused as a pair: the same spools may fit another filament later. */
const offerPairs = (offer: SpoolCatalogOffer) => (
  offer.spool_ids.map((spoolId) => `${spoolId}:${offer.filament.id}`)
);
const offerKey = (offer: SpoolCatalogOffer) => offerPairs(offer)[0];
const countSpools = (offers: SpoolCatalogOffer[]) => (
  offers.reduce((sum, offer) => sum + offer.spool_ids.length, 0)
);

function readRefused(storageKey: string): string[] {
  try {
    const stored: unknown = JSON.parse(safeStorage.get(storageKey) ?? '[]');
    return Array.isArray(stored) ? stored.filter((pair): pair is string => typeof pair === 'string') : [];
  } catch {
    return [];
  }
}

/** Joins the parts of a name, leaving out what an earlier part already says. */
function joinName(parts: Array<string | null | undefined>): string {
  return parts.reduce<string>((name, part) => {
    const text = part?.trim();
    if (!text || name.toLowerCase().includes(text.toLowerCase())) return name;
    return name ? `${name} ${text}` : text;
  }, '');
}

function Swatch({ hex }: { hex: string | null }) {
  const color = normalizeColorHex(hex);
  return (
    <span
      aria-hidden
      className={`h-5 w-5 shrink-0 rounded-full border ${color ? 'border-white/20' : 'border-dashed border-white/30'}`}
      style={color ? { backgroundColor: color } : undefined}
    />
  );
}

/** Tells the owner that imported spools are in the catalogue now, and links them. */
export function SpoolCatalogOffers({ userId }: { userId: number }) {
  const { t } = useTranslation();
  const storageKey = `fh:spool-catalog-offers:refused:${userId}`;
  const [refused, setRefused] = useState(() => readRefused(storageKey));
  const [isOpen, setIsOpen] = useState(false);
  const { data } = useQuery({
    queryKey: spoolQueryKeys.catalogOffers(userId),
    queryFn: ({ signal }) => spoolsAPI.catalogOffers(signal),
    staleTime: 5 * 60_000,
  });

  const offers = (data?.items ?? []).filter((offer) => (
    offerPairs(offer).some((pair) => !refused.includes(pair))
  ));
  const refuse = (declined: SpoolCatalogOffer[]) => {
    if (declined.length === 0) return;
    // Pairs that are not offered any more have nothing left to hide.
    const offered = new Set((data?.items ?? []).flatMap(offerPairs));
    const next = [...new Set([...refused.filter((pair) => offered.has(pair)), ...declined.flatMap(offerPairs)])];
    safeStorage.set(storageKey, JSON.stringify(next));
    setRefused(next);
  };

  if (offers.length === 0) return null;
  const count = countSpools(offers);
  return (
    <section className="glass-panel relative flex flex-wrap items-center gap-3 rounded-2xl border border-cyan-400/40 p-4 pr-12">
      <div className="min-w-[220px] flex-1">
        <h4 className="text-sm font-semibold text-white">{t('profilePage.spoolCatalogOffers.found', { count })}</h4>
        <p className="mt-1 text-xs text-gray-300">{t('profilePage.spoolCatalogOffers.benefit')}</p>
      </div>
      <button
        type="button"
        onClick={() => setIsOpen(true)}
        className="rounded-xl bg-cyan-400 px-4 py-2.5 text-sm font-semibold text-slate-950 transition hover:bg-cyan-300"
      >
        {t('profilePage.spoolCatalogOffers.open')}
      </button>
      <button
        type="button"
        onClick={() => refuse(offers)}
        title={t('profilePage.spoolCatalogOffers.hide')}
        aria-label={t('profilePage.spoolCatalogOffers.hide')}
        className="absolute right-3 top-3 rounded-lg p-1.5 text-gray-400 transition hover:bg-white/10 hover:text-white"
      >
        <X className="h-4 w-4" />
      </button>
      {isOpen && (
        <SpoolCatalogOffersDialog
          offers={offers}
          onClose={() => setIsOpen(false)}
          onLinked={(declined) => {
            setIsOpen(false);
            refuse(declined);
          }}
        />
      )}
    </section>
  );
}

interface SpoolCatalogOffersDialogProps {
  offers: SpoolCatalogOffer[];
  onClose: () => void;
  /** Called with the offers the person left unticked. */
  onLinked: (declined: SpoolCatalogOffer[]) => void;
}

function SpoolCatalogOffersDialog({ offers, onClose, onLinked }: SpoolCatalogOffersDialogProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const titleId = useId();
  const [answers, setAnswers] = useState<Record<string, boolean>>({});
  const isPicked = (offer: SpoolCatalogOffer) => answers[offerKey(offer)] ?? offer.certain;
  const picked = offers.filter(isPicked);
  const count = countSpools(picked);
  // The button is disabled a render later than a double click arrives.
  const inFlightRef = useRef(false);

  const linkMutation = useMutation({
    mutationFn: (chosen: SpoolCatalogOffer[]) => spoolsAPI.linkCatalogOffers(
      chosen.map((offer) => ({ filament_id: offer.filament.id, spool_ids: offer.spool_ids })),
    ),
    onSuccess: ({ linked_spool_ids: linked }, chosen) => {
      const total = countSpools(chosen);
      if (linked.length === total) {
        toast.success(t('profilePage.spoolCatalogOffers.done', { count: total }));
      } else {
        toast.info(t('profilePage.spoolCatalogOffers.partlyDone', { linked: linked.length, total }));
      }
      onLinked(offers.filter((offer) => !chosen.includes(offer)));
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

  const row = (offer: SpoolCatalogOffer) => {
    const { filament } = offer;
    const colorName = offer.color_name && !isHexColorName(offer.color_name) ? offer.color_name : null;
    const title = offer.names.join(', ') || joinName([offer.material, colorName]) || offer.vendor;
    const said = title?.toLowerCase() ?? '';
    const details = [
      offer.vendor,
      offer.material,
      colorName && !said.includes(colorName.toLowerCase()) ? colorName : null,
      offer.spool_ids.length > 1
        ? t('profilePage.spoolCatalogOffers.spools', { count: offer.spool_ids.length })
        : null,
    ].filter(Boolean).join(' · ');
    return (
      <label
        key={offerKey(offer)}
        className="flex cursor-pointer items-center gap-3 rounded-xl border border-white/10 bg-white/[0.035] px-3 py-2.5 transition focus-within:ring-2 focus-within:ring-cyan-300/60 hover:bg-white/[0.06]"
      >
        <input
          type="checkbox"
          checked={isPicked(offer)}
          disabled={linkMutation.isPending}
          onChange={(event) => setAnswers({ ...answers, [offerKey(offer)]: event.target.checked })}
          className="peer sr-only"
        />
        <span
          aria-hidden
          className="flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-[5px] border border-white/30 text-transparent peer-checked:border-cyan-400 peer-checked:bg-cyan-400 peer-checked:text-slate-950"
        >
          <Check className="h-3.5 w-3.5" strokeWidth={3} />
        </span>
        <Swatch hex={offer.color_hex} />
        <span className="min-w-0 flex-1">
          <span className="line-clamp-3 text-sm text-white [overflow-wrap:anywhere]">{title}</span>
          <span className="block text-xs text-slate-400 [overflow-wrap:anywhere]">{details}</span>
        </span>
        <ArrowRight aria-hidden className="h-4 w-4 shrink-0 text-slate-400" />
        <Swatch hex={filament.color_hex} />
        <span className="min-w-0 flex-1 text-sm text-slate-200 [overflow-wrap:anywhere]">
          {joinName([filament.brand_name, filament.name, isHexColorName(filament.color_name) ? null : filament.color_name])}
        </span>
      </label>
    );
  };
  const certain = offers.filter((offer) => offer.certain);
  const doubtful = offers.filter((offer) => !offer.certain);

  return (
    <ModalOverlay
      onClose={onClose}
      dialogLabelledBy={titleId}
      contentClassName="flex min-h-full items-end justify-center sm:items-center sm:p-4"
    >
      <section className="flex max-h-[100dvh] w-full flex-col overflow-hidden rounded-t-3xl border border-white/10 bg-slate-950 shadow-2xl sm:max-h-[90dvh] sm:max-w-2xl sm:rounded-3xl">
        <header className="flex items-start gap-3 border-b border-white/10 px-4 py-4 sm:px-6">
          <div className="min-w-0 flex-1">
            <h2 id={titleId} className="text-lg font-semibold text-white">{t('profilePage.spoolCatalogOffers.title')}</h2>
            <p className="mt-0.5 text-xs text-slate-400">{t('profilePage.spoolCatalogOffers.intro')}</p>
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
          {certain.map(row)}
          {doubtful.length > 0 && (
            <p className={`text-xs text-amber-200 ${certain.length > 0 ? 'pt-3' : ''}`}>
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
        </footer>
      </section>
    </ModalOverlay>
  );
}
