import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Check, EyeOff, GitMerge, Loader2, Plus } from 'lucide-react';

import { physicalPrintersAPI, type PhysicalPrinter, type PrinterSuggestion } from '../api/client';
import { apiErrorDetail } from '../utils/apiErrorDetail';
import { translateApiError } from '../utils/translateApiError';
import { Dropdown } from './Dropdown';
import { Printer3DIcon } from './icons/Printer3DIcon';

const NEW = 'new';
const HIDE = 'hide';
const same = (printerId: number) => `same:${printerId}`;

interface Outcome {
  id: number;
  name: string;
  kind: 'added' | 'merged' | 'hidden';
  /** The card the suggestion was merged into. */
  into?: string;
}

/**
 * Printers the plugin saw in OrcaSlicer profiles but no device has answered for.
 * A profile is not yet a printer on the desk, so the person decides — for all of
 * them in one go: a new printer, the same as one they already have, or none.
 */
export function PrinterSuggestions({
  confirmed,
  userId,
  onSetUp,
  defaultOpen = false,
}: {
  confirmed: PhysicalPrinter[];
  userId: number | null | undefined;
  /** Open from the start: for a person with no printers this list is the main thing. */
  defaultOpen?: boolean;
  /** Show the printers that still need a connection and accounting. */
  onSetUp?: () => void;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const query = useQuery({
    queryKey: ['printer-suggestions', userId],
    queryFn: physicalPrintersAPI.suggestions,
    staleTime: 30_000,
    enabled: userId != null,
  });
  const [unchecked, setUnchecked] = useState<ReadonlySet<number>>(() => new Set());
  const [actions, setActions] = useState<Record<number, string>>({});
  const [outcomes, setOutcomes] = useState<Outcome[]>([]);
  const [failures, setFailures] = useState<Record<number, string>>({});
  const [applied, setApplied] = useState(0);
  const [busy, setBusy] = useState(false);
  const [toggled, setToggled] = useState<boolean | null>(null);

  const settled = new Set(outcomes.map((outcome) => outcome.id));
  const items = (query.data ?? []).filter((suggestion) => !settled.has(suggestion.id));
  if (items.length === 0 && outcomes.length === 0) return null;

  // Deciding about profiles is a one-off job: it waits in one line until asked for.
  const open = outcomes.length > 0 || (toggled ?? defaultOpen);
  if (!open) {
    return (
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-2xl border border-white/10 bg-white/[0.03] px-4 py-3">
        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-white/[0.06] text-white/65">
          <Plus className="h-4 w-4" />
        </span>
        <div className="min-w-0 flex-1 basis-48">
          <p className="text-sm text-white">{t('printerSuggestions.title', { count: items.length })}</p>
          <p className="truncate text-xs text-white/45">
            {items.map((suggestion) => suggestion.name).join(', ')}
          </p>
        </div>
        <button
          type="button"
          aria-expanded={false}
          onClick={() => setToggled(true)}
          className="h-7 rounded-lg border border-white/15 px-2.5 text-xs font-medium text-white transition-colors hover:bg-white/10"
        >
          {t('printerSuggestions.review')}
        </button>
      </div>
    );
  }

  const picked = items.filter((suggestion) => !unchecked.has(suggestion.id));
  const confirmedName = new Map(confirmed.map((printer) => [printer.id, printer.name]));
  const actionOf = (suggestion: PrinterSuggestion) => actions[suggestion.id] ?? NEW;

  const apply = async () => {
    setBusy(true);
    const done: Outcome[] = [];
    const failed: Record<number, string> = {};
    const generic = t('printerSuggestions.error');
    const direct = picked.filter((suggestion) => !actionOf(suggestion).startsWith('same:'));
    if (direct.length > 0) {
      try {
        const results = await physicalPrintersAPI.resolveSuggestions(
          direct.map((suggestion) => ({
            id: suggestion.id,
            action: actionOf(suggestion) === HIDE ? 'dismiss' : 'confirm',
          })),
        );
        const status = new Map(results.map((result) => [result.id, result.status]));
        for (const suggestion of direct) {
          const result = status.get(suggestion.id);
          if (result === 'confirmed') done.push({ id: suggestion.id, name: suggestion.name, kind: 'added' });
          else if (result === 'dismissed') done.push({ id: suggestion.id, name: suggestion.name, kind: 'hidden' });
          else failed[suggestion.id] = generic;
        }
      } catch (error) {
        const message = translateApiError(t, apiErrorDetail(error), generic);
        for (const suggestion of direct) failed[suggestion.id] = message;
      }
    }
    // A merge is checked against the current state of both cards, one pair at a time.
    for (const suggestion of picked) {
      const action = actionOf(suggestion);
      if (!action.startsWith('same:')) continue;
      const targetId = Number(action.slice('same:'.length));
      try {
        const preview = await physicalPrintersAPI.previewMerge(suggestion.id, targetId);
        if (!preview.allowed) {
          failed[suggestion.id] = t(`printerConnections.mergeReasons.${preview.reason}`, {
            defaultValue: generic,
          });
          continue;
        }
        await physicalPrintersAPI.merge(suggestion.id, targetId, preview.revision);
        done.push({
          id: suggestion.id,
          name: suggestion.name,
          kind: 'merged',
          into: confirmedName.get(targetId),
        });
      } catch (error) {
        failed[suggestion.id] = translateApiError(t, apiErrorDetail(error), generic);
      }
    }
    setOutcomes((current) => [...current, ...done]);
    setFailures(failed);
    setApplied(picked.length);
    setBusy(false);
    await Promise.all(
      ['printer-suggestions', 'physical-printers', 'printer-bindings', 'devices'].map((key) =>
        client.invalidateQueries({ queryKey: [key] }),
      ),
    );
  };

  const added = outcomes.filter((outcome) => outcome.kind !== 'hidden').length;
  const finish = () => {
    setOutcomes([]);
    setFailures({});
    setApplied(0);
  };

  return (
    <section className="rounded-2xl border border-white/10 bg-white/[0.03] p-4">
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        <div className="min-w-0 flex-1 basis-64">
          <h4 className="text-sm font-medium text-white">
            {t('printerSuggestions.title', { count: items.length + outcomes.length })}
          </h4>
          <p className="mt-0.5 text-xs text-white/65">{t('printerSuggestions.hint')}</p>
        </div>
        {items.length > 1 && (
          <label className="inline-flex shrink-0 cursor-pointer items-center gap-2 text-xs text-white/65">
            <input
              type="checkbox"
              checked={picked.length === items.length}
              disabled={busy}
              onChange={(event) =>
                setUnchecked(
                  event.target.checked ? new Set() : new Set(items.map((suggestion) => suggestion.id)),
                )
              }
              className="h-4 w-4 rounded border-white/30 bg-white/10 accent-purple-500"
            />
            {t('printerSuggestions.selectAll')}
          </label>
        )}
      </div>

      <ul className="mt-3 divide-y divide-white/10 border-y border-white/10">
        {outcomes.map((outcome) => (
          <li key={outcome.id} className="flex flex-wrap items-center gap-x-3 gap-y-1.5 py-2.5">
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-white/[0.06] text-white/65">
              <Printer3DIcon size={18} />
            </span>
            <span className="min-w-0 flex-1 basis-40 truncate text-sm font-medium text-white">
              {outcome.name}
            </span>
            <span
              className={`inline-flex h-6 items-center gap-1.5 rounded-md border px-2 text-xs ${
                outcome.kind === 'hidden'
                  ? 'border-white/15 text-white/65'
                  : 'border-emerald-400/30 text-emerald-200'
              }`}
            >
              {outcome.kind === 'hidden' ? (
                <EyeOff className="h-3 w-3" />
              ) : outcome.kind === 'merged' ? (
                <GitMerge className="h-3 w-3" />
              ) : (
                <Check className="h-3 w-3" />
              )}
              {outcome.kind === 'merged' && outcome.into
                ? t('printerSuggestions.result.mergedInto', { name: outcome.into })
                : t(`printerSuggestions.result.${outcome.kind}`)}
            </span>
          </li>
        ))}
        {items.map((suggestion) => {
          const sameModel = suggestion.same_model_printer_ids
            .map((printerId) => confirmedName.get(printerId))
            .find((name) => name != null);
          const preferred = new Set(suggestion.same_model_printer_ids);
          const options = [
            { value: NEW, label: t('printerSuggestions.action.new') },
            ...[...confirmed]
              .sort((left, right) => Number(preferred.has(right.id)) - Number(preferred.has(left.id)))
              .map((printer) => ({
                value: same(printer.id),
                label: t('printerSuggestions.action.sameAs', { name: printer.name }),
              })),
            { value: HIDE, label: t('printerSuggestions.action.hide') },
          ];
          const failure = failures[suggestion.id];
          return (
            <li key={suggestion.id} className="py-2.5">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
                <input
                  type="checkbox"
                  checked={!unchecked.has(suggestion.id)}
                  disabled={busy}
                  onChange={() =>
                    setUnchecked((current) => {
                      const next = new Set(current);
                      if (next.has(suggestion.id)) next.delete(suggestion.id);
                      else next.add(suggestion.id);
                      return next;
                    })
                  }
                  aria-label={t('printerSuggestions.select', { name: suggestion.name })}
                  className="h-4 w-4 shrink-0 cursor-pointer rounded border-white/30 bg-white/10 accent-purple-500"
                />
                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-white/[0.06] text-white/65">
                  <Printer3DIcon size={18} />
                </span>
                <div className="min-w-0 flex-1 basis-40">
                  <p className="truncate text-sm font-medium text-white" title={suggestion.name}>
                    {suggestion.name}
                  </p>
                  <p className="text-xs text-white/45">
                    {suggestion.catalog_printer_name ?? t('printerSuggestions.modelUnknown')}
                    {suggestion.profile_names.length > 0 && (
                      <>
                        {' · '}
                        {t('printerSuggestions.profiles', { count: suggestion.profile_names.length })}
                      </>
                    )}
                    {sameModel && (
                      <span className="text-amber-200/90">
                        {' · '}
                        {t('printerSuggestions.sameModel', { name: sameModel })}
                      </span>
                    )}
                  </p>
                </div>
                <Dropdown
                  size="sm"
                  className="w-full min-w-0 sm:w-64"
                  value={actionOf(suggestion)}
                  options={options}
                  disabled={busy}
                  clearable={false}
                  onChange={(value) =>
                    setActions((current) => ({ ...current, [suggestion.id]: String(value) }))
                  }
                />
              </div>
              {failure && (
                <p role="alert" className="mt-1.5 pl-7 text-xs text-red-300">
                  {t('printerSuggestions.result.failed')}: {failure}
                </p>
              )}
            </li>
          );
        })}
      </ul>

      <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
        <span className="text-xs text-white/65">
          {outcomes.length > 0
            ? t(
                outcomes.length < applied ? 'printerSuggestions.summaryRetry' : 'printerSuggestions.summary',
                { done: outcomes.length, total: applied },
              )
            : t('printerSuggestions.selected', { count: picked.length, total: items.length })}
        </span>
        <div className="flex flex-wrap items-center gap-2">
          {outcomes.length > 0 && (
            <>
              {added > 0 && onSetUp && (
                <button
                  type="button"
                  onClick={() => {
                    finish();
                    onSetUp();
                  }}
                  className="h-8 rounded-lg border border-white/15 px-3 text-xs font-medium text-white transition-colors hover:bg-white/10"
                >
                  {t('printerSuggestions.setUp', { count: added })}
                </button>
              )}
              <button
                type="button"
                onClick={finish}
                className="h-8 rounded-lg px-3 text-xs text-white/65 transition-colors hover:bg-white/10 hover:text-white"
              >
                {t('printerSuggestions.done')}
              </button>
            </>
          )}
          {outcomes.length === 0 && !defaultOpen && (
            <button
              type="button"
              onClick={() => setToggled(false)}
              className="h-8 rounded-lg px-3 text-xs text-white/65 transition-colors hover:bg-white/10 hover:text-white"
            >
              {t('printerSuggestions.collapse')}
            </button>
          )}
          {items.length > 0 && (
            <button
              type="button"
              disabled={busy || picked.length === 0}
              onClick={() => void apply()}
              className="inline-flex h-8 items-center gap-2 rounded-lg bg-purple-600 px-3 text-xs font-medium text-white transition-colors hover:bg-purple-500 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {t('printerSuggestions.apply', { count: picked.length })}
            </button>
          )}
        </div>
      </div>
    </section>
  );
}
