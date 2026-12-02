import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Eye, EyeOff, Loader2 } from 'lucide-react';

import { subscriptionAPI, type PrinterLimitSettings } from '../../api/client';
import { apiErrorDetail } from '../../utils/apiErrorDetail';
import { translateApiError } from '../../utils/translateApiError';
import { SegmentedToggle } from '../SegmentedToggle';

const SETTINGS_KEY = ['admin', 'printer-limit'] as const;

/** The free tier's printer boundary: whether people see it, and its number. */
export function AdminPrinterLimit() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState<PrinterLimitSettings | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { data } = useQuery({
    queryKey: SETTINGS_KEY,
    queryFn: ({ signal }) => subscriptionAPI.adminPrinterLimit(signal),
  });
  const save = useMutation({
    mutationFn: (settings: PrinterLimitSettings) => subscriptionAPI.setAdminPrinterLimit(settings),
    onSuccess: async (saved) => {
      setDraft(null);
      setError(null);
      queryClient.setQueryData(SETTINGS_KEY, saved);
      // The dashboard counts people above this number.
      await queryClient.invalidateQueries({ queryKey: ['admin-stats'] });
    },
    onError: (requestError: unknown) => {
      setError(translateApiError(t, apiErrorDetail(requestError), t('adminStats.printerLimit.error')));
    },
  });
  if (!data) return null;
  const shown = draft ?? data;
  const valid = Number.isInteger(shown.free_printers) && shown.free_printers >= 1 && shown.free_printers <= 1000;
  const changed = shown.mode !== data.mode || shown.free_printers !== data.free_printers;

  return (
    <section className="rounded-xl border border-white/10 bg-white/5 p-4">
      <h3 className="text-sm font-semibold text-white">{t('adminStats.printerLimit.title')}</h3>
      <p className="mt-1 text-xs text-gray-400">{t(`adminStats.printerLimit.hint.${shown.mode}`)}</p>
      <div className="mt-3 flex flex-wrap items-end gap-3">
        <SegmentedToggle
          value={shown.mode}
          onChange={(mode) => setDraft({ ...shown, mode })}
          ariaLabel={t('adminStats.printerLimit.title')}
          showLabels
          options={[
            { value: 'off', label: t('adminStats.printerLimit.mode.off'), icon: EyeOff },
            { value: 'observe', label: t('adminStats.printerLimit.mode.observe'), icon: Eye },
          ]}
        />
        <label className="text-xs text-gray-400">
          {t('adminStats.printerLimit.freePrinters')}
          <input
            type="number"
            min={1}
            max={1000}
            value={Number.isNaN(shown.free_printers) ? '' : shown.free_printers}
            onChange={(event) => setDraft({ ...shown, free_printers: event.target.valueAsNumber })}
            className="mt-1 block w-24 rounded-lg border border-white/15 bg-white/5 px-3 py-2 text-sm text-white focus:outline-none focus:ring-2 focus:ring-purple-500"
          />
        </label>
        <button
          type="button"
          disabled={!changed || !valid || save.isPending}
          onClick={() => save.mutate(shown)}
          className="inline-flex items-center gap-2 rounded-lg border border-cyan-400/30 bg-cyan-400/10 px-4 py-2 text-sm font-medium text-cyan-50 transition hover:bg-cyan-400/20 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {save.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
          {t('adminStats.printerLimit.save')}
        </button>
      </div>
      {error && (
        <p role="alert" className="mt-2 text-sm text-red-300">
          {error}
        </p>
      )}
    </section>
  );
}
