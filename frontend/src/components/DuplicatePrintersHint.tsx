import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import type { AxiosError } from 'axios';
import { GitMerge, Loader2 } from 'lucide-react';

import {
  physicalPrintersAPI,
  type DuplicatePrinterPair,
  type PhysicalPrinter,
  type PrinterMergePreview,
} from '../api/client';
import { translateApiError } from '../utils/translateApiError';
import { ConfirmModal } from './ConfirmModal';

const pairKey = (pair: DuplicatePrinterPair) => pair.printer_ids.join('-');

/**
 * Two cards of the workshop that recorded the same prints at the same time are
 * most likely one machine set up twice. The person picks the card to keep; the
 * other one is merged into it after the usual preview. "Different printers" is
 * kept on the server: nobody in the workshop is asked about the pair again.
 */
export function DuplicatePrintersHint({ userId }: { userId: number | null | undefined }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [preview, setPreview] = useState<PrinterMergePreview | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busyPair, setBusyPair] = useState<string | null>(null);

  const duplicates = useQuery({
    queryKey: ['printer-duplicates', userId],
    queryFn: ({ signal }) => physicalPrintersAPI.listDuplicates(signal),
    enabled: userId != null,
    staleTime: 60_000,
  });
  const pairs = duplicates.data ?? [];
  const printers = useQuery({
    queryKey: ['physical-printers'],
    queryFn: ({ signal }) => physicalPrintersAPI.list(signal),
    enabled: pairs.length > 0,
  });

  const fail = (key: string, err: AxiosError<{ detail: unknown }>) => setErrors((current) => ({
    ...current,
    [key]: translateApiError(t, err.response?.data?.detail, t('printerConnections.failed')),
  }));
  const check = useMutation({
    mutationFn: ({ keep, drop }: { keep: number; drop: number; key: string }) =>
      physicalPrintersAPI.previewMerge(drop, keep),
    onMutate: ({ key }) => setBusyPair(key),
    onSettled: () => setBusyPair(null),
    onSuccess: (result, { key }) => {
      if (result.allowed) {
        setErrors((current) => ({ ...current, [key]: '' }));
        setPreview(result);
      } else {
        setErrors((current) => ({
          ...current,
          [key]: t(`printerConnections.mergeReasons.${result.reason}`),
        }));
      }
    },
    onError: (err: AxiosError<{ detail: unknown }>, { key }) => fail(key, err),
  });
  const merge = useMutation({
    mutationFn: (result: PrinterMergePreview) =>
      physicalPrintersAPI.merge(result.source_id, result.target_id, result.revision),
    onSuccess: async () => {
      setPreview(null);
      await Promise.all(
        ['physical-printers', 'printer-duplicates', 'printer-bindings', 'devices', 'print-jobs']
          .map((key) => queryClient.invalidateQueries({ queryKey: [key] })),
      );
    },
    onError: (err: AxiosError<{ detail: unknown }>, result) => {
      setPreview(null);
      fail(`${Math.min(result.source_id, result.target_id)}-${Math.max(result.source_id, result.target_id)}`, err);
    },
  });
  const differ = useMutation({
    mutationFn: (pair: DuplicatePrinterPair) => physicalPrintersAPI.answerDifferent(pair.printer_ids),
    onSuccess: async (_, pair) => {
      const queryKey = ['printer-duplicates', userId];
      await queryClient.cancelQueries({ queryKey });
      queryClient.setQueryData<DuplicatePrinterPair[]>(queryKey, (current) => (
        current?.filter((item) => pairKey(item) !== pairKey(pair))
      ));
    },
    onError: (err: AxiosError<{ detail: unknown }>, pair) => fail(pairKey(pair), err),
  });
  const busy = busyPair !== null || merge.isPending || differ.isPending;

  if (pairs.length === 0 || !printers.data) return null;
  const byId = new Map<number, PhysicalPrinter>(printers.data.map((printer) => [printer.id, printer]));
  const label = (printer: PhysicalPrinter) => (
    printer.is_mine === false && printer.owner_name
      ? t('printerDuplicates.cardOf', { name: printer.name, owner: printer.owner_name })
      : t('printerDuplicates.card', { name: printer.name })
  );

  return (
    <>
      {pairs.map((pair) => {
        const key = pairKey(pair);
        const [first, second] = pair.printer_ids.map((id) => byId.get(id));
        if (!first || !second) return null;
        return (
          <div
            key={key}
            className="flex flex-wrap items-start gap-x-3 gap-y-3 rounded-2xl border border-amber-300/25 bg-amber-400/[0.06] px-4 py-3"
          >
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-amber-300/10 text-amber-200">
              <GitMerge className="h-4 w-4" />
            </span>
            <div className="min-w-0 flex-1 basis-64 space-y-1">
              <p className="text-sm font-medium text-white">{t('printerDuplicates.title')}</p>
              <p className="text-xs text-white/65">
                {t('printerDuplicates.body', {
                  first: label(first),
                  second: label(second),
                  count: pair.shared_prints,
                })}
              </p>
              {errors[key] && <p className="text-xs text-rose-300">{errors[key]}</p>}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {[first, second].map((keep) => {
                const drop = keep.id === first.id ? second : first;
                return (
                  <button
                    key={keep.id}
                    type="button"
                    disabled={busy}
                    onClick={() => check.mutate({ keep: keep.id, drop: drop.id, key })}
                    className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-white/15 px-3 text-xs font-medium text-white transition-colors hover:bg-white/10 disabled:opacity-50"
                  >
                    {busyPair === key && check.variables?.keep === keep.id && (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    )}
                    {t('printerDuplicates.keep', { name: keep.name })}
                  </button>
                );
              })}
              <button
                type="button"
                disabled={busy}
                onClick={() => differ.mutate(pair)}
                className="h-8 rounded-lg px-3 text-xs text-white/60 transition-colors hover:bg-white/10 hover:text-white disabled:opacity-50"
              >
                {t('printerDuplicates.different')}
              </button>
            </div>
          </div>
        );
      })}
      <ConfirmModal
        isOpen={preview !== null}
        onClose={() => setPreview(null)}
        onConfirm={() => preview && merge.mutate(preview)}
        isLoading={merge.isPending}
        title={t('printerConnections.mergeTitle')}
        message={preview ? t('printerConnections.mergeConfirm', {
          source: `${preview.source_name} · #${preview.source_id}`,
          target: `${preview.target_name} · #${preview.target_id}`,
          configurations: preview.configurations,
          connections: preview.connections,
          history: preview.history,
          repeated: preview.repeated_prints > 0
            ? ` ${t('printerConnections.mergeRepeated', { count: preview.repeated_prints })}`
            : '',
        }) : ''}
        confirmText={t('printerConnections.mergeAction')}
        cancelText={t('common.cancel')}
      />
    </>
  );
}
