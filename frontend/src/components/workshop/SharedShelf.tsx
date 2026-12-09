import { useState, type FormEvent } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Loader2, Scale, Users, X } from 'lucide-react';

import { workshopAPI, type UserSpool, type WorkshopShelf } from '../../api/client';
import { apiErrorDetail } from '../../utils/apiErrorDetail';
import { formatDecimalInput, parseDecimalInput } from '../../utils/decimalInput';
import { translateApiError } from '../../utils/translateApiError';
import { ModalOverlay } from '../ModalOverlay';
import { toast } from '../Toast';
import { WORKSHOP_OVERVIEW_KEY, WORKSHOP_SHELF_KEY } from './workshopQueries';

/** Names of the other members by account, to say whose a spool is. */
export type OwnerNames = Record<number, string>;

function spoolColor(spool: UserSpool): string | null {
  return spool.filament?.color_hex ?? spool.extra?.color_hex ?? null;
}

function spoolName(spool: UserSpool, fallback: string): string {
  const filament = spool.filament;
  const parts = filament
    ? [filament.brand_name, filament.material_type, filament.color_name ?? filament.name]
    : [spool.extra?.vendor, spool.extra?.material, spool.extra?.display_name];
  return parts.filter(Boolean).join(' · ') || fallback;
}

/** One spool in a line: colour, name, what is left and, if given, whose it is. */
export function SpoolLine({ spool, owners }: { spool: UserSpool; owners?: OwnerNames }) {
  const { t } = useTranslation();
  const color = spoolColor(spool);
  const owner = owners?.[spool.user_id];
  return (
    <span className="flex min-w-0 items-center gap-2">
      <span
        aria-hidden="true"
        className="h-4 w-4 shrink-0 rounded-full border border-white/25"
        style={{ backgroundColor: color ? `#${color.replace(/^#/, '')}` : 'transparent' }}
      />
      <span className="min-w-0 truncate text-sm text-gray-100">
        {spoolName(spool, t('workshop.spoolUnnamed', { id: spool.id }))}
      </span>
      <span className="shrink-0 text-xs text-gray-400">
        {t('workshop.grams', { count: Math.round(spool.remaining_weight_g) })}
      </span>
      {owner && (
        <span className="max-w-[9rem] shrink-0 truncate rounded-full border border-white/15 px-2 py-0.5 text-xs text-gray-300">
          {owner}
        </span>
      )}
    </span>
  );
}

function CorrectRemainingModal({
  spool,
  ownerName,
  onClose,
}: {
  spool: UserSpool;
  ownerName: string;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [value, setValue] = useState(formatDecimalInput(spool.remaining_weight_g));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const parsed = parseDecimalInput(value);
  const valid = Number.isFinite(parsed) && parsed >= 0 && parsed <= spool.initial_weight_g;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!valid || saving) return;
    setSaving(true);
    setError(null);
    try {
      await workshopAPI.correctSpool(spool, parsed);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: WORKSHOP_SHELF_KEY }),
        queryClient.invalidateQueries({ queryKey: ['workshop', 'held-spools'] }),
        queryClient.invalidateQueries({ queryKey: ['physical-printers'] }),
      ]);
      toast.success(t('workshop.shelf.correct.saved', { name: ownerName }));
      onClose();
    } catch (requestError) {
      setError(translateApiError(t, apiErrorDetail(requestError), t('workshop.error')));
      // Someone else changed it meanwhile: show what is there now.
      void queryClient.invalidateQueries({ queryKey: WORKSHOP_SHELF_KEY });
    } finally {
      setSaving(false);
    }
  };

  return (
    <ModalOverlay onClose={onClose}>
      <form
        onSubmit={(event) => void submit(event)}
        className="w-full max-w-sm rounded-2xl border border-white/15 bg-gray-900 p-6 text-white"
      >
        <div className="flex items-start justify-between gap-3">
          <h3 className="text-base font-bold">{t('workshop.shelf.correct.title')}</h3>
          <button
            type="button"
            onClick={onClose}
            aria-label={t('common.close')}
            className="rounded-lg p-1 text-gray-400 transition hover:bg-white/10 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="mt-3 rounded-xl border border-white/10 px-3 py-2">
          <SpoolLine spool={spool} />
        </div>
        <label className="mt-4 block text-sm text-gray-300" htmlFor={`shared-spool-${spool.id}`}>
          {t('workshop.shelf.correct.label', { max: Math.round(spool.initial_weight_g) })}
        </label>
        <div className="mt-1.5 flex items-center gap-2">
          <input
            id={`shared-spool-${spool.id}`}
            type="text"
            inputMode="decimal"
            autoFocus
            value={value}
            onChange={(event) => setValue(event.target.value)}
            className="w-28 rounded-xl border border-white/15 bg-black/30 px-3 py-2 text-sm text-white focus:border-purple-400 focus:outline-none"
          />
          <span className="text-sm text-gray-400">{t('workshop.shelf.correct.unit')}</span>
        </div>
        <p className="mt-3 text-xs text-gray-400">{t('workshop.shelf.correct.note', { name: ownerName })}</p>
        {error && <p className="mt-3 text-sm text-rose-300">{error}</p>}
        <div className="mt-5 flex justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            className="rounded-xl border border-white/15 px-4 py-2 text-sm text-gray-200 transition hover:bg-white/10"
          >
            {t('common.cancel')}
          </button>
          <button
            type="submit"
            disabled={!valid || saving}
            className="inline-flex items-center gap-2 rounded-xl bg-purple-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-purple-500 disabled:opacity-40"
          >
            {saving && <Loader2 className="h-4 w-4 animate-spin" />}
            {t('common.save')}
          </button>
        </div>
      </form>
    </ModalOverlay>
  );
}

/**
 * The other members' open shelves, by owner. Any member may correct what is
 * left on a spool; the owner's history says who did it.
 */
export function SharedShelfOwners({ owners }: { owners: WorkshopShelf['owners'] }) {
  const { t } = useTranslation();
  const [correcting, setCorrecting] = useState<{ spool: UserSpool; ownerName: string } | null>(
    null,
  );
  return (
    <>
      {owners.map((owner) => (
        <div key={owner.user_id} className="mt-4">
          <p className="text-xs text-gray-400">
            {t('workshop.shelf.of', { name: owner.name, count: owner.spools.length })}
          </p>
          {owner.spools.length === 0 ? (
            <p className="mt-1 text-sm text-gray-500">{t('workshop.shelf.empty')}</p>
          ) : (
            <ul className="mt-2 grid grid-cols-1 gap-1.5 sm:grid-cols-2 xl:grid-cols-3">
              {owner.spools.map((spool) => (
                <li
                  key={spool.id}
                  className="flex min-w-0 items-center justify-between gap-2 rounded-xl border border-white/10 py-1.5 pl-3 pr-1.5"
                >
                  <SpoolLine spool={spool} />
                  <button
                    type="button"
                    onClick={() => setCorrecting({ spool, ownerName: owner.name })}
                    title={t('workshop.shelf.correct.action')}
                    aria-label={t('workshop.shelf.correct.actionFor', {
                      name: spoolName(spool, t('workshop.spoolUnnamed', { id: spool.id })),
                    })}
                    className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-gray-400 transition hover:bg-white/10 hover:text-white"
                  >
                    <Scale className="h-3.5 w-3.5" />
                  </button>
                </li>
              ))}
            </ul>
          )}
          {owner.truncated && (
            <p className="mt-1 text-xs text-gray-500">{t('workshop.shelf.truncated')}</p>
          )}
        </div>
      ))}
      {correcting && (
        <CorrectRemainingModal
          spool={correcting.spool}
          ownerName={correcting.ownerName}
          onClose={() => setCorrecting(null)}
        />
      )}
    </>
  );
}

/**
 * "My filaments": the spools other workshop members opened to the person, so
 * shared filament is found where one's own is. Nothing outside a workshop.
 */
export function SharedShelfSection() {
  const { t } = useTranslation();
  const overview = useQuery({
    queryKey: WORKSHOP_OVERVIEW_KEY,
    queryFn: ({ signal }) => workshopAPI.overview(signal),
    staleTime: 60_000,
  });
  const inWorkshop = Boolean(overview.data?.workshop);
  const shelf = useQuery({
    queryKey: WORKSHOP_SHELF_KEY,
    queryFn: ({ signal }) => workshopAPI.shelf(signal),
    enabled: inWorkshop,
  });
  const owners = shelf.data?.owners ?? [];
  if (!inWorkshop || owners.length === 0) return null;
  return (
    <section className="rounded-2xl border border-white/10 bg-white/[0.03] p-5">
      <div className="flex items-start gap-3">
        <div className="shrink-0 rounded-xl bg-cyan-400/10 p-2 text-cyan-300">
          <Users className="h-5 w-5" />
        </div>
        <div className="min-w-0">
          <h3 className="text-base font-bold text-white">{t('workshop.shelf.inFilamentsTitle')}</h3>
          <p className="mt-0.5 text-sm text-gray-400">{t('workshop.shelf.inFilamentsNote')}</p>
        </div>
      </div>
      <SharedShelfOwners owners={owners} />
    </section>
  );
}
