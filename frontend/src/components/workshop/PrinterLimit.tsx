import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Info, Loader2 } from 'lucide-react';

import { subscriptionAPI, type PrinterLimit } from '../../api/client';
import type { User } from '../../types/api';
import { Printer3DIcon } from '../icons/Printer3DIcon';

const LIMIT_KEY = ['subscription', 'printer-limit'] as const;

function usePrinterLimit() {
  return useQuery({
    queryKey: LIMIT_KEY,
    queryFn: ({ signal }) => subscriptionAPI.printerLimit(signal),
    staleTime: 60_000,
  });
}

/**
 * Where the person stands against the free tier's number of live printers.
 * Observation only: it restricts nothing. Hidden while the boundary is off.
 */
export function PrinterLimitCard() {
  const { t } = useTranslation();
  const { data } = usePrinterLimit();
  if (!data || data.mode === 'off') return null;
  const { free_printers: free, live_printers: live } = data;
  const beyond = Math.max(0, live - free);
  const withinShare = live === 0 ? 0 : (Math.min(live, free) / Math.max(live, free)) * 100;
  const beyondShare = beyond === 0 ? 0 : (beyond / live) * 100;

  return (
    <section className="rounded-[1.75rem] border border-white/10 bg-slate-950/55 p-5 shadow-2xl shadow-black/20 md:p-6">
      <div className="flex flex-wrap items-center gap-3">
        <div className="shrink-0 rounded-xl bg-cyan-400/10 p-2 text-cyan-300">
          <Printer3DIcon size={20} />
        </div>
        <div className="min-w-0 flex-1 basis-48">
          <h3 className="text-base font-bold text-white">
            {t('workshop.limit.live', { count: live })}
          </h3>
          <p className="mt-0.5 text-sm text-gray-400">
            {t('workshop.limit.meantFor', { count: free })}
          </p>
        </div>
        <span className="rounded-full border border-white/15 px-2.5 py-0.5 text-xs text-gray-300">
          {t('workshop.limit.observing')}
        </span>
      </div>
      <div
        className="mt-4 flex h-2 overflow-hidden rounded-full bg-white/10"
        role="img"
        aria-label={t('workshop.limit.barLabel', { live, free })}
      >
        <div className="bg-emerald-400/80" style={{ width: `${withinShare}%` }} />
        <div className="bg-amber-400/80" style={{ width: `${beyondShare}%` }} />
      </div>
      <div className="mt-1.5 flex flex-wrap justify-between gap-x-4 text-xs text-gray-500">
        <span>{t('workshop.limit.basic', { count: free })}</span>
        {beyond > 0 && <span>{t('workshop.limit.beyond', { count: beyond })}</span>}
      </div>
      <p className="mt-3 text-xs leading-5 text-gray-500">{t('workshop.limit.whatCounts')}</p>
    </section>
  );
}

interface PrinterLimitNoticeProps {
  user: User;
  onUserUpdate: () => void | Promise<void>;
}

/** Said once, when the person's live printers first exceed the free tier's number. */
export function PrinterLimitNotice({ user, onUserUpdate }: PrinterLimitNoticeProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const { data } = usePrinterLimit();
  const seen = useMutation({
    mutationFn: async (wantsWorkshop: boolean) => {
      if (wantsWorkshop) {
        // The same waitlist as on the Workshop tab; an account that already
        // has access or is on the list is simply not added again.
        await subscriptionAPI.joinWorkshopInterest().catch(() => undefined);
      }
      return subscriptionAPI.markPrinterLimitNoticeSeen();
    },
    onSuccess: async (limit: PrinterLimit, wantsWorkshop) => {
      queryClient.setQueryData(LIMIT_KEY, limit);
      if (wantsWorkshop) await onUserUpdate();
    },
  });
  if (!data || !data.notice_pending) return null;
  const onWaitlist = user.subscription?.status === 'interested';

  return (
    <aside
      aria-live="polite"
      className="mx-auto mb-4 flex max-w-6xl items-start gap-3 rounded-2xl border border-cyan-400/20 bg-cyan-400/[0.06] p-4"
    >
      <Info className="mt-0.5 h-5 w-5 shrink-0 text-cyan-300" />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-semibold text-white">
          {t('workshop.limit.noticeTitle', { count: data.live_printers })}
        </p>
        <p className="mt-1 text-sm leading-6 text-gray-300">
          {t('workshop.limit.noticeBody', { count: data.free_printers })}
        </p>
        <div className="mt-3 flex flex-wrap gap-2">
          {!onWaitlist && (
            <button
              type="button"
              disabled={seen.isPending}
              onClick={() => seen.mutate(true)}
              className="inline-flex items-center gap-2 rounded-xl border border-cyan-400/30 bg-cyan-400/10 px-4 py-2 text-sm font-medium text-cyan-50 transition hover:bg-cyan-400/20 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {seen.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
              {t('workshop.limit.want')}
            </button>
          )}
          <button
            type="button"
            disabled={seen.isPending}
            onClick={() => seen.mutate(false)}
            className="rounded-xl px-4 py-2 text-sm text-gray-200 transition hover:bg-white/10 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {t('workshop.limit.gotIt')}
          </button>
        </div>
      </div>
    </aside>
  );
}
