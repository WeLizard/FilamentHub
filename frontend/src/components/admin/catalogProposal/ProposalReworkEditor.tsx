import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { ArrowLeft, ChevronRight, Flag, Search } from 'lucide-react';
import type { AxiosError } from 'axios';

import { adminCatalogCurationAPI } from '../../../api/client';
import type { CatalogCurationProposal, CatalogReworkField, CatalogReworkRequest } from '../../../types/api';
import { cellText, rowKey } from '../../../utils/catalogProposalEdit';
import { translateApiError } from '../../../utils/translateApiError';
import { ConfirmModal } from '../../ConfirmModal';
import { ColorSample, ColorSwatch, inputClass } from './ProposalFieldControl';
import { editedValues, reworkFields, skippedMaterials, type EditValues, type ReworkMaterial } from './proposalRework';

const p = 'adminCatalogImport.curation.rework';
const button = 'inline-flex items-center gap-1 rounded-lg border border-white/15 px-3 py-2 text-sm font-medium hover:bg-white/10 disabled:opacity-45';
const check = 'size-4 shrink-0 cursor-pointer rounded accent-violet-400 disabled:cursor-default disabled:opacity-50';

interface Props {
  source: CatalogCurationProposal;
  initialKey: string;
  onBack: () => void;
  onOpen: (id: number) => void;
  onSaved: (draft: CatalogCurationProposal) => void;
}

export function ProposalReworkEditor({ source, initialKey, onBack, onOpen, onSaved }: Props) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const materials = useMemo(() => skippedMaterials(source), [source]);
  const [selected, setSelected] = useState([initialKey]);
  const [input, setInput] = useState<EditValues>({});
  const [fields, setFields] = useState<CatalogReworkField[]>([]);
  const [comment, setComment] = useState('');
  const [url, setUrl] = useState('');
  const [quote, setQuote] = useState('');
  const [search, setSearch] = useState('');
  const [showList, setShowList] = useState(false);
  const [confirm, setConfirm] = useState<CatalogReworkRequest | null>(null);
  const [discard, setDiscard] = useState<(() => void) | null>(null);
  const [saved, setSaved] = useState<CatalogCurationProposal | null>(null);
  const [error, setError] = useState('');
  const linked = useMemo(() => new Map(source.reworks?.flatMap((link) =>
    link.rework.keys.map((key) => [key, link] as const))), [source.reworks]);
  const chosen = materials.filter((m) => selected.includes(m.key));
  const first = chosen[0];
  const bulk = selected.length > 1;
  const link = !bulk ? linked.get(selected[0]) : undefined;
  const draftQuery = useQuery({
    queryKey: ['catalog-rework', link?.id, link?.revision],
    queryFn: () => adminCatalogCurationAPI.get(link!.id),
    enabled: !!link && !saved,
    staleTime: Infinity,
  });
  const draft = draftQuery.data;
  const working = draft?.draft.filaments.find((row) => rowKey('filaments', row) === selected[0]);
  const row = working ?? first?.row ?? {};
  const { changes, diff, error: validation } = editedValues(row, input);
  const hasChanges = Boolean(diff.length || validation || url.trim() || quote.trim());
  const hasFeedback = Boolean(fields.length || comment.trim());
  const canReturn = Boolean(source.created_by_service_account_id);
  const groups = useMemo(() => {
    const result = new Map<string, ReworkMaterial[]>();
    const words = search.toLocaleLowerCase().trim().split(/\s+/);
    for (const m of materials) {
      const match = [m.line, m.name, m.color, m.row.color_hex].join(' ').toLocaleLowerCase();
      if (!words.every((word) => match.includes(word))) continue;
      const group = result.get(m.line) ?? [];
      group.push(m);
      result.set(m.line, group);
    }
    return result;
  }, [materials, search]);

  const mutation = useMutation({
    mutationFn: (request: CatalogReworkRequest) => adminCatalogCurationAPI.rework(source.id, request),
    onSuccess: (draft) => {
      queryClient.setQueryData(['catalog-rework', draft.id, draft.revision], draft);
      onSaved(draft);
      setSaved(draft);
      setConfirm(null);
    },
    onError: (reason: AxiosError<{ detail: unknown }>) => {
      setError(translateApiError(t, reason.response?.data?.detail, t('adminCatalogImport.curation.requestError')));
      setConfirm(null);
    },
  });
  const busy = mutation.isPending;
  const guard = (next: () => void, preserveFeedback = false) => {
    if (!saved && (hasChanges || (!preserveFeedback && hasFeedback))) setDiscard(() => next);
    else next();
  };
  const pick = (keys: string[], preserveFeedback = false) => {
    if (!keys.length) return;
    if (keys.length === 1 && keys[0] === selected[0] && !bulk && !saved) { setShowList(false); return; }
    guard(() => {
      const current = linked.get(keys[0]);
      if (current && (current.status !== 'draft' || current.rework.state !== 'draft' || current.rework.keys.length !== 1)) {
        onOpen(current.id); return;
      }
      setSelected(keys);
      if (!preserveFeedback || saved) { setFields([]); setComment(''); }
      setInput({}); setQuote(''); setUrl(''); setError(''); setSaved(null);
      if (!preserveFeedback) setShowList(false);
    }, preserveFeedback);
  };
  const toggle = (keys: string[]) => {
    const previous = saved || link ? [] : selected;
    const all = keys.every((key) => previous.includes(key));
    const next = all ? previous.filter((key) => !keys.includes(key)) : [...new Set([...previous, ...keys])];
    pick(next.length ? next : keys.slice(0, 1), true);
  };
  const review = (action: CatalogReworkRequest['action']) => {
    setError('');
    if (validation) { setError(t(`${p}.${validation}`)); return; }
    if (Boolean(quote.trim()) !== Boolean(url.trim())) { setError(t(`${p}.missingUrl`)); return; }
    if (url.trim() && !Object.values(changes).some((value) => value != null)) {
      setError(t(`${p}.sourceNeedsValue`)); return;
    }
    if (url.trim()) {
      try {
        const parsed = new URL(url.trim());
        if (!['http:', 'https:'].includes(parsed.protocol) || parsed.username || parsed.password) throw new Error();
      } catch { setError(t(`${p}.badUrl`)); return; }
    }
    setConfirm({
      revision: source.revision, action, keys: selected,
      ...(link && { draft_id: link.id, draft_revision: link.revision }),
      ...(bulk ? {} : {
        ...(diff.length && { changes }),
        ...(url.trim() && { source_url: url.trim() }),
        ...(quote.trim() && { quote: quote.trim() }),
      }),
      ...(action === 'return' && { fields, comment: comment.trim() }),
    });
  };
  const label = (m: ReworkMaterial) => m.color || t(`${p}.noColor`);
  if (!first) return <button type="button" onClick={onBack} className={button}>{t(`${p}.back`)}</button>;
  const caption = t(`${p}.selected`, { count: selected.length });
  const hex = input.color_hex ?? cellText(row.color_hex);

  return <section className="space-y-3 text-white" aria-label={t(`${p}.title`)}>
    <div className="flex flex-wrap items-center gap-3">
      <button type="button" disabled={busy} className={button} onClick={() => guard(onBack)}>
        <ArrowLeft className="size-4" />{t(`${p}.back`)}
      </button>
      <h2 className="min-w-0 break-words text-sm font-semibold">
        {cellText(source.draft.brands.find((row) => row.brand_key === first.row.brand_key)?.name) || source.title}
        {' · '}{t(`${p}.proposal`, { id: source.id })}
      </h2>
    </div>
    <div className="overflow-hidden rounded-2xl border border-white/15 bg-slate-950/30 md:grid md:grid-cols-[minmax(13rem,25%)_minmax(0,1fr)]">
      <aside className={`min-w-0 border-white/10 bg-white/[.04] p-3 md:block md:border-r ${showList ? '' : 'hidden'}`}>
        <div className="mb-3 flex items-center justify-between gap-2 font-semibold">
          <span>{t(`${p}.skipped`)} <span className="rounded-md bg-amber-400/10 px-1.5 py-0.5 text-xs text-amber-200">{materials.length}</span></span>
          <button type="button" className={`${button} md:hidden`} onClick={() => setShowList(false)}>{t(`${p}.done`)}</button>
        </div>
        <label className="mb-2 flex items-center gap-1.5 rounded-lg border border-white/15 bg-black/15 px-2">
          <Search className="size-4 shrink-0 text-gray-300" />
          <input type="search" value={search} onChange={(e) => setSearch(e.target.value)}
            aria-label={t(`${p}.search`)} placeholder={t(`${p}.search`)} className="h-9 min-w-0 flex-1 bg-transparent text-sm" />
        </label>
        <div className="max-h-[min(60vh,33rem)] space-y-3 overflow-y-auto pr-1">
          {!groups.size && <p className="py-3 text-sm text-gray-300">{t(`${p}.empty`)}</p>}
          {[...groups].map(([line, entries]) => {
            const keys = entries.filter((m) => !linked.has(m.key)).map((m) => m.key);
            const all = keys.every((k) => selected.includes(k));
            return <div key={line}>
              <div className="flex flex-wrap items-center justify-between gap-1 px-1 py-1.5 text-xs">
                <b className="break-all">{line}</b>
                {canReturn && keys.length > 1 && <button type="button" disabled={busy} className="text-violet-200 hover:underline"
                  onClick={() => toggle(keys)}>
                  {t(`${p}.${all ? (keys.length === selected.length ? 'keepOne' : 'clear') : 'selectAll'}`, { count: keys.length })}
                </button>}
              </div>
              {entries.map((m) => {
                const active = selected.includes(m.key);
                const link = linked.get(m.key);
                return <div key={m.key} className={`flex items-center gap-2 rounded-lg border px-2 text-sm ${active ? 'border-violet-400/50 bg-violet-500/25' : 'border-transparent hover:bg-white/5'}`}>
                  {canReturn && <input type="checkbox" className={check} checked={active} disabled={busy || !!link || (active && !bulk)}
                    aria-label={`${t('adminCatalogImport.curation.selectRecord')} ${m.name} ${label(m)}`} onChange={() => toggle([m.key])} />}
                  <button type="button" disabled={busy} className="flex min-w-0 flex-1 items-center gap-2 py-2 text-left" onClick={() => pick([m.key])}>
                    <ColorSample value={active && !bulk ? hex : cellText(m.row.color_hex)} />
                    <span className="min-w-0 break-words">{label(m)}</span>
                    {link && <Flag className="ml-auto size-3.5 shrink-0 text-amber-200" aria-label={t(`${p}.${link.status === 'applied' ? 'finished' : link.rework.state}`)} />}
                  </button>
                </div>;
              })}
            </div>;
          })}
        </div>
      </aside>
      <div className={`min-w-0 p-3 md:block md:p-5 ${showList ? 'hidden' : ''}`}>
        {materials.length > 1 && <button type="button" className={`${button} mb-4 md:hidden`} onClick={() => setShowList(true)}>{t(`${p}.choose`)}</button>}
        <div className="mb-4 flex items-center gap-3">
          {!bulk && <ColorSample value={hex} size="size-9" />}
          <div className="min-w-0">
            <h3 className="break-words text-lg font-bold">{bulk ? caption : first.name}</h3>
            <p className="break-words text-sm text-gray-300">{bulk ? t(`${p}.bulkHint`) : <>
              {t(`${p}.row`, { number: first.number })} · {first.message === 'Disabled by administrator'
                ? t('adminCatalogImport.curation.application.disabled') : first.message || t(`${p}.skipped`)}
            </>}</p>
          </div>
        </div>
        {bulk && <div className="mb-3 flex max-h-28 flex-wrap gap-1 overflow-y-auto">{chosen.map((m) =>
          <span key={m.key} className="rounded-md bg-white/10 px-2 py-1 text-xs">{m.line} · {label(m)}</span>)}</div>}
        {saved ? <div className="space-y-4 rounded-lg border border-white/15 p-4">
          <p role="status" className="font-medium text-emerald-200">{t(`${p}.${saved.rework?.state === 'returned' ? 'returned' : 'draft'}`)} · #{saved.id}</p>
          <p className="text-sm text-gray-300">{t(`${p}.noPublish`)}</p>
          <button type="button" className={button} onClick={() => onOpen(saved.id)}>{t(`${p}.openDraft`)}<ChevronRight className="size-4" /></button>
          {saved.rework?.state === 'draft' && <button type="button" className={button} onClick={() => {
            setInput({}); setQuote(''); setUrl(''); setSaved(null);
          }}>{t(`${p}.continue`)}</button>}
        </div> : link && (!working || draft?.revision !== link.revision || draft.status !== 'draft' || draft.rework?.state !== 'draft')
          ? <p role="status">{t(draftQuery.isLoading ? 'common.loading' : `${p}.stale`)}</p> : <>
          <div className="flex items-center justify-between gap-2 rounded-t-lg bg-white/5 px-2 py-2 text-xs text-gray-300">
            <span className="flex-1">{t(`${p}.field`)}</span>
            {!bulk && <span className="hidden flex-[2] sm:inline">{t(`${p}.value`)}</span>}
            {canReturn && <span className="w-24 text-center">{t(`${p}.mark`)}</span>}
          </div>
          {reworkFields.map(({ id, columns }) => {
            const fieldLabel = t(`${p}.${id}`);
            const marked = fields.includes(id);
            if (id === 'source' && bulk && !canReturn) return null;
            return <div key={id} className={`grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-1 gap-y-1.5 border-b border-white/10 px-2 py-2 text-sm sm:gap-x-2 ${bulk ? '' : 'sm:grid-cols-[minmax(5rem,1fr)_minmax(0,2fr)_auto]'} ${marked ? 'bg-amber-400/5' : ''}`}>
              <label htmlFor={canReturn ? 'request-' + id : undefined} className={`font-medium ${marked ? 'text-amber-200' : ''}`}>{fieldLabel}</label>
              {!bulk && <div className="col-start-1 row-start-2 flex min-w-0 items-center gap-1.5 sm:col-start-2 sm:row-start-1">
                {id === 'hex' && <ColorSwatch showIcon label={t('colorMaterial.pickColor')} value={hex} disabled={busy}
                  onChange={(value) => setInput({ ...input, color_hex: value })} />}
                {columns.map((col, i) => <div key={col} className="flex min-w-0 items-center gap-1.5">
                  {i > 0 && <span aria-hidden>–</span>}
                  <input aria-label={columns.length > 1 ? fieldLabel + ' ' + t(`${p}.${i ? 'max' : 'min'}`) : fieldLabel}
                    disabled={busy} type="text" maxLength={id === 'color' ? 100 : id === 'hex' ? 7 : undefined}
                    inputMode={id === 'diameter' ? 'decimal' : columns.length > 1 ? 'numeric' : 'text'}
                    placeholder={id === 'hex' ? '#RRGGBB' : '—'} value={input[col] ?? cellText(row[col])}
                    onChange={(e) => setInput({ ...input, [col]: e.target.value })}
                    className={`${inputClass} ${id === 'color' ? 'max-w-56' : id === 'hex' ? 'max-w-28 font-mono' : 'max-w-[4.25rem] text-center'} ${col in changes ? 'ring-1 ring-emerald-300' : ''}`} />
                </div>)}
                {id === 'diameter' && <span className="text-gray-300">{t(`${p}.mm`)}</span>}
                {columns.length > 1 && <span className="text-gray-300">°C</span>}
                {id === 'source' && <details className="w-full min-w-0">
                  <summary className="cursor-pointer text-violet-200">{t(`${p}.evidence`)}</summary>
                  <input type="url" aria-label={t(`${p}.url`)} placeholder={t(`${p}.url`)} className={`${inputClass} mt-2`}
                    value={url} onChange={(e) => setUrl(e.target.value)} />
                  <textarea rows={3} maxLength={500} aria-label={t(`${p}.quote`)} placeholder={t(`${p}.quote`)}
                    className="mt-1 w-full rounded-lg border border-white/15 bg-slate-950/70 p-2" value={quote} onChange={(e) => setQuote(e.target.value)} />
                </details>}
              </div>}
              {canReturn && <label className={`flex min-h-8 w-24 cursor-pointer items-center justify-center ${bulk ? '' : 'col-start-2 row-start-1 row-span-2 sm:col-start-3 sm:row-span-1'}`}>
                <input type="checkbox" className="size-[18px] accent-amber-300" disabled={busy} id={'request-' + id}
                  aria-label={`${t(`${p}.mark`)} · ${fieldLabel}`} checked={marked}
                  onChange={() => setFields(marked ? fields.filter((value) => value !== id) : [...fields, id])} />
              </label>}
            </div>;
          })}
          {canReturn ? <label className="mt-4 block text-sm">
            {t(`${p}.comment`)}
            <textarea rows={2} maxLength={2000} className="mt-1.5 block w-full rounded-lg border border-white/15 bg-black/20 p-2 outline-violet-400"
              placeholder={t(`${p}.commentHint`)} value={comment} onChange={(e) => setComment(e.target.value)} />
          </label> : <p className="mt-3 text-sm text-gray-300">{t(`${p}.noAuthor`)}</p>}
          {error && <p role="alert" className="mt-3 text-sm text-red-200">{error}</p>}
          <div className="mt-3 flex flex-wrap justify-end gap-2">
            {!bulk && <button type="button" className={button} disabled={busy || !hasChanges}
              onClick={() => review('save')}>{t(`${p}.save`)}</button>}
            {canReturn && <button type="button" className={`${button} bg-violet-600 hover:bg-violet-500`}
              disabled={busy || !hasFeedback} onClick={() => review('return')}>
              {t(`${p}.send`)}{bulk ? ' · ' + selected.length : fields.length ? ' · ' + fields.length : ''}
            </button>}
          </div>
          <p className="mt-2 text-xs text-gray-300">{t(`${p}.${bulk ? 'bulkNote' : 'noPublish'}`)}</p>
        </>}
      </div>
    </div>
    <ConfirmModal isOpen={!!discard} title={t('adminCatalogImport.curation.discardTitle')}
      message={t('adminCatalogImport.curation.discardChanges')} confirmText={t('adminCatalogImport.curation.discardConfirm')}
      onClose={() => setDiscard(null)} onConfirm={() => { discard?.(); setDiscard(null); }} />
    <ConfirmModal isOpen={!!confirm} onClose={() => { if (!busy) setConfirm(null); }}
      onConfirm={() => { if (confirm && !busy) mutation.mutate(confirm); }} isLoading={busy}
      title={t(`${p}.${confirm?.action === 'save' ? 'saveTitle' : 'returnTitle'}`)}
      message={`${t(`${p}.proposal`, { id: source.id })} · ${caption}`} confirmText={t(`${p}.confirm`)} variant="info">
      <div className="mb-4 max-h-[35vh] space-y-3 overflow-y-auto break-words text-sm text-white">
        <p>{chosen.map((m) => m.line + ' · ' + label(m)).join(', ')}</p>
        {diff.map((change) => <p key={change.id}>{t(`${p}.${change.id}`)} · {change.before} → <b>{change.after}</b></p>)}
        {url && <p>{url} {quote}</p>}
        {confirm?.action === 'return' && <>
          <p className="text-amber-200">{fields.map((id) => t(`${p}.${id}`)).join(' · ')}</p>
          <p className="whitespace-pre-wrap">{comment}</p>
        </>}
        {confirm?.action === 'save' && hasFeedback && <p className="text-amber-200">{t(`${p}.onlyValues`)}</p>}
        <p className="text-gray-300">{t(`${p}.noPublish`)}</p>
      </div>
    </ConfirmModal>
  </section>;
}
