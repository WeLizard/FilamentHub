import { useId, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { Loader2, Search, X } from 'lucide-react';

import { printJobsAPI, type PhysicalPrinter } from '../api/client';
import type { PrintJob, PrintJobChargeOption, PrintJobUsageIssue } from '../types/api';
import { apiErrorDetail, apiErrorStatus } from '../utils/apiErrorDetail';
import { isHexColorName, normalizeColorHex } from '../utils/colorHex';
import { formatDecimalInput, parseDecimalInput } from '../utils/decimalInput';
import { clearIdempotencyAttempt, idempotencyKeyForAttempt } from '../utils/idempotencyAttempt';
import { printerSlotName } from '../utils/materialSlotComparison';
import { formatNetWeight } from '../utils/packaging';
import { translateApiError } from '../utils/translateApiError';
import { usageGrams } from '../utils/usageIssues';
import { ModalOverlay } from './ModalOverlay';
import { spoolGroupName } from '../utils/spoolCatalogNames';
import { toast } from './Toast';

interface PrintChargeDialogProps {
  printer: PhysicalPrinter;
  job: PrintJob;
  issue: PrintJobUsageIssue;
  onClose: () => void;
}

/** Shown before "all spools" when nothing stands out. */
const FIRST_SPOOLS = 3;
/** A list longer than this is searched, not read through. */
const SEARCHED_FROM = 8;
/** Less than this is what a spool is left with when its print took all of it. */
const LEAST_GRAMS = 0.05;

/** The owner says which spool a print used when the printer could not. */
export function PrintChargeDialog({ printer, job, issue, onClose }: PrintChargeDialogProps) {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const titleId = useId();
  const [chosenId, setChosenId] = useState<number | null>(null);
  const [typedAmount, setTypedAmount] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);
  const [search, setSearch] = useState('');

  const optionsQuery = useQuery({
    queryKey: ['print-jobs', 'charge-options', job.id, issue.reason, issue.slot_index],
    queryFn: ({ signal }) => printJobsAPI.chargeOptions(job.id, issue, signal),
    // What is left on the spools and where they are has to be of this moment.
    gcTime: 0,
  });
  const options = useMemo(() => optionsQuery.data?.items ?? [], [optionsQuery.data]);

  const nameOf = (option: PrintJobChargeOption) => {
    const { spool } = option;
    const name = spoolGroupName(spool, t('printJobs.fields.unknownSpool', { id: spool.id }));
    const color = spool.filament?.color_name;
    return color && !isHexColorName(color) && !name.toLowerCase().includes(color.toLowerCase()) ? `${name} · ${color}` : name;
  };
  const placeOf = (option: PrintJobChargeOption) => {
    if (option.in_this_printer && option.slot_index != null) {
      return t('printJobs.charge.inThisPrinter', { slot: printerSlotName(printer, option.slot_index, t) });
    }
    if (option.printer_name) return t('printJobs.charge.inPrinter', { printer: option.printer_name });
    return t('printJobs.charge.onShelf');
  };
  const detailsOf = (option: PrintJobChargeOption) => [
    option.spool.filament?.brand_name ?? option.spool.extra?.vendor,
    placeOf(option),
    option.spool.owner_name,
  ].filter(Boolean).join(' · ');

  // The spool in that very slot is most likely the one; anything else is a guess.
  const preselected = options.find((option) => option.in_this_slot)
    ?? (options.length === 1 ? options[0] : undefined);
  const chosen = options.find((option) => option.spool.id === chosenId) ?? preselected;

  const firstCount = Math.max(optionsQuery.data?.likely ?? 0, FIRST_SPOOLS);
  const folded = !showAll && options.length > firstCount + 1;
  const needle = search.trim().toLowerCase();
  const visible = folded
    ? options.slice(0, firstCount)
    : needle
      ? options.filter((option) => (
        [nameOf(option), detailsOf(option), option.spool.filament?.material_type ?? option.spool.extra?.material]
          .join(' ').toLowerCase().includes(needle)
      ))
      : options;

  const known = chosen?.weight_g ?? issue.used_weight_g ?? issue.estimated_weight_g ?? null;
  const shownAmount = typedAmount ?? (known == null ? '' : formatDecimalInput(known, known < 10 ? 1 : 0));
  const amount = typedAmount == null ? known : parseDecimalInput(typedAmount);
  const amountIsValid = amount != null && Number.isFinite(amount) && amount > 0 && amount <= 100_000;
  const left = chosen ? Math.max(0, chosen.spool.remaining_weight_g) : 0;
  const due = chosen && amountIsValid ? amount * chosen.share_to_deduct : 0;
  const deducted = Math.min(due, left);
  const alreadyCounted = chosen?.share_to_deduct === 0;
  const nothingLeft = chosen != null && !alreadyCounted && left < LEAST_GRAMS;
  const grams = (value: number) => usageGrams(value, i18n.language);

  let note: string | null = null;
  if (chosen && alreadyCounted) note = t('printJobs.charge.alreadyCounted');
  else if (nothingLeft) note = t('printJobs.charge.nothingLeft');
  else if (chosen && due - deducted >= 1) {
    note = t('printJobs.charge.notEnough', { left: grams(left), rest: grams(due - deducted) });
  } else if (chosen && chosen.share_to_deduct < 1) note = t('printJobs.charge.partlyCounted');

  const attemptKey = `fh:print-job:charge:${job.id}:${issue.reason}:${issue.slot_index ?? ''}`;
  const refresh = () => Promise.all(
    [['print-jobs'], ['spools'], ['user-spools'], ['spool-usage']].map((queryKey) => (
      queryClient.invalidateQueries({ queryKey })
    )),
  );
  const chargeMutation = useMutation({
    mutationFn: ({ option, weight }: { option: PrintJobChargeOption; weight: number }) => {
      const payload = {
        reason: issue.reason,
        slot_index: issue.slot_index,
        spool_id: option.spool.id,
        weight_g: weight,
      };
      return printJobsAPI.charge(job.id, {
        ...payload,
        idempotency_key: idempotencyKeyForAttempt(attemptKey, `web-${job.id}`, payload),
      });
    },
    onSuccess: (result, { option }) => {
      clearIdempotencyAttempt(attemptKey);
      toast.success(
        result.deducted_weight_g > 0
          ? t('printJobs.charge.done', { value: grams(result.deducted_weight_g), name: nameOf(option) })
          : t('printJobs.charge.recorded'),
      );
      void refresh();
      onClose();
    },
    onError: (error: unknown) => {
      toast.error(translateApiError(t, apiErrorDetail(error), t('printJobs.charge.error')));
      if (apiErrorStatus(error) === 409) {
        // Charged elsewhere meanwhile, or the spool has changed: show it as it is now.
        clearIdempotencyAttempt(attemptKey);
        void refresh();
      }
    },
  });
  const canSubmit = chosen != null && amountIsValid && !nothingLeft && !chargeMutation.isPending;

  return (
    <ModalOverlay
      onClose={onClose}
      dialogLabelledBy={titleId}
      contentClassName="flex min-h-full items-end justify-center sm:items-center sm:p-4"
    >
      <section className="flex max-h-[100dvh] w-full flex-col overflow-hidden rounded-t-3xl border border-white/10 bg-slate-950 shadow-2xl sm:max-h-[90dvh] sm:max-w-lg sm:rounded-3xl">
        <header className="flex items-start gap-3 border-b border-white/10 px-4 py-4 sm:px-6">
          <div className="min-w-0 flex-1">
            <h2 id={titleId} className="text-lg font-semibold text-white">{t('printJobs.charge.title')}</h2>
            <p className="mt-0.5 truncate text-xs text-slate-400">
              {[
                job.file_name ?? job.title,
                issue.slot_index == null ? null : printerSlotName(printer, issue.slot_index, t),
              ].filter(Boolean).join(' · ')}
            </p>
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

        {optionsQuery.isPending ? (
          <div className="flex justify-center py-14" role="status" aria-label={t('common.loading')}>
            <Loader2 className="h-6 w-6 animate-spin text-cyan-300" />
          </div>
        ) : optionsQuery.isError ? (
          <div className="m-4 rounded-xl border border-rose-400/20 bg-rose-400/10 p-4 text-sm text-rose-100 sm:m-6" role="alert">
            <p>{translateApiError(t, apiErrorDetail(optionsQuery.error), t('printJobs.charge.loadError'))}</p>
            <button
              type="button"
              onClick={() => void optionsQuery.refetch()}
              className="mt-3 rounded-lg border border-rose-300/25 px-3 py-1.5 text-xs font-medium transition hover:bg-rose-300/10"
            >
              {t('common.retry')}
            </button>
          </div>
        ) : options.length === 0 ? (
          <div className="p-4 text-sm text-slate-300 sm:p-6">
            <p>{t('printJobs.charge.empty')}</p>
            <Link
              to="/profile?tab=spools&add_spool=1"
              onClick={onClose}
              className="mt-4 inline-flex rounded-xl bg-cyan-400 px-4 py-2.5 text-sm font-semibold text-slate-950 transition hover:bg-cyan-300"
            >
              {t('printJobs.charge.addSpool')}
            </Link>
          </div>
        ) : (
          <form
            className="flex min-h-0 flex-1 flex-col"
            onSubmit={(event) => {
              event.preventDefault();
              if (canSubmit) chargeMutation.mutate({ option: chosen, weight: amount as number });
            }}
          >
            <div className="min-h-0 flex-1 overflow-y-auto p-4 sm:px-6">
              {issue.reason === 'spool_empty' && (
                <p className="mb-4 text-xs text-amber-200">{t('printJobs.charge.sameSpool')}</p>
              )}
              <fieldset>
                <legend className="text-sm text-slate-300">{t('printJobs.charge.question')}</legend>
                {!folded && options.length > SEARCHED_FROM && (
                  <label className="relative mt-3 block">
                    <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" />
                    <input
                      type="search"
                      value={search}
                      onChange={(event) => setSearch(event.target.value)}
                      placeholder={t('printJobs.charge.search')}
                      aria-label={t('printJobs.charge.search')}
                      className="w-full rounded-xl border border-white/10 bg-slate-900 py-2.5 pl-9 pr-3 text-sm text-white outline-none transition focus:border-cyan-400/40"
                    />
                  </label>
                )}
                <div className="mt-3 space-y-2">
                  {visible.map((option) => {
                    const selected = option === chosen;
                    const { spool } = option;
                    return (
                      <label
                        key={spool.id}
                        className={`flex cursor-pointer items-center gap-3 rounded-xl border px-3 py-2.5 transition focus-within:ring-2 focus-within:ring-cyan-300/60 ${
                          selected
                            ? 'border-cyan-400/60 bg-cyan-400/10'
                            : 'border-white/10 bg-white/[0.035] hover:bg-white/[0.06]'
                        }`}
                      >
                        <input
                          type="radio"
                          name="print-charge-spool"
                          checked={selected}
                          onChange={() => setChosenId(spool.id)}
                          className="sr-only"
                        />
                        <span
                          aria-hidden
                          className="h-5 w-5 shrink-0 rounded-full border border-white/20"
                          style={{
                            backgroundColor: normalizeColorHex(
                              spool.filament?.color_hex ?? spool.extra?.color_hex,
                            ) ?? '#64748b',
                          }}
                        />
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-sm text-white">{nameOf(option)}</span>
                          <span className="block truncate text-xs text-slate-400">{detailsOf(option)}</span>
                        </span>
                        <span className="shrink-0 text-xs tabular-nums text-slate-300">
                          {t('printJobs.charge.left', {
                            weight: formatNetWeight(Math.max(0, spool.remaining_weight_g), t, i18n.language),
                          })}
                        </span>
                      </label>
                    );
                  })}
                  {visible.length === 0 && (
                    <p className="py-2 text-xs text-slate-400">{t('printJobs.charge.notFound')}</p>
                  )}
                </div>
                {folded && (
                  <button
                    type="button"
                    onClick={() => setShowAll(true)}
                    className="mt-3 text-xs text-cyan-200 transition hover:text-white"
                  >
                    {t('printJobs.charge.showAll')}
                  </button>
                )}
              </fieldset>
            </div>

            <div className="border-t border-white/10 p-4 sm:px-6">
              <div className="flex flex-wrap items-end justify-between gap-x-4 gap-y-3">
                <label className="block text-sm text-slate-300">
                  {t('printJobs.charge.amount')}
                  <span className="mt-1.5 flex items-center gap-2">
                    <input
                      value={shownAmount}
                      onChange={(event) => setTypedAmount(event.target.value)}
                      inputMode="decimal"
                      aria-invalid={shownAmount !== '' && !amountIsValid}
                      className="w-24 rounded-xl border border-white/10 bg-slate-900 px-3 py-2.5 text-sm tabular-nums text-white outline-none transition focus:border-cyan-400/40 aria-[invalid=true]:border-rose-400/60"
                    />
                    <span className="text-sm text-slate-400">{t('catalogPage.units.g')}</span>
                  </span>
                </label>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={onClose}
                    className="rounded-xl border border-white/10 px-4 py-2.5 text-sm text-slate-200 transition hover:bg-white/10"
                  >
                    {t('common.cancel')}
                  </button>
                  <button
                    type="submit"
                    disabled={!canSubmit}
                    className="inline-flex items-center gap-2 rounded-xl bg-cyan-400 px-4 py-2.5 text-sm font-semibold text-slate-950 transition hover:bg-cyan-300 disabled:cursor-not-allowed disabled:bg-slate-700 disabled:text-slate-400"
                  >
                    {chargeMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
                    {chosen && alreadyCounted
                      ? t('printJobs.charge.record')
                      : canSubmit || chargeMutation.isPending
                        ? t('printJobs.charge.submit', { value: grams(deducted) })
                        : t('printJobs.charge.submitPlain')}
                  </button>
                </div>
              </div>
              {known == null && typedAmount == null && (
                <p className="mt-3 text-xs text-slate-400">{t('printJobs.charge.amountHint')}</p>
              )}
              {note && <p className="mt-3 text-xs text-amber-200" role="status">{note}</p>}
            </div>
          </form>
        )}
      </section>
    </ModalOverlay>
  );
}
