import { useMemo, useState } from 'react';
import { Boxes, ChevronLeft, CircleMinus, Loader2, Table2, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import type {
  CatalogCurationApplication, CatalogCurationListItem, CatalogCurationProposal,
} from '../../../types/api';
import { cellText, rowKey } from '../../../utils/catalogProposalEdit';
import { AdminPager } from '../AdminPager';
import { ColorSample } from './ProposalFieldControl';
import { applicationStatusKey, applicationTotals } from './proposalRework';

const prefix = 'adminCatalogImport.curation.application';
const resultsKey = 'adminCatalogImport.curation.results';
type Row = CatalogCurationApplication['rows'][number];
type Tab = 'excluded' | 'included' | 'existing';
type Proposal = CatalogCurationProposal;
type Item = CatalogCurationListItem;

interface Props {
  proposal: Proposal;
  items: Item[];
  total: number;
  onSelect: (id: number) => void;
  onEdit: (proposal: Proposal, key: string) => void;
  showDraft: boolean;
  onToggleDraft: () => void;
  brandResults?: Proposal[] | null;
  onBrand?: (ids: number[]) => void;
  onClose?: () => void;
  busy?: boolean;
}

function category(row: Row): Tab {
  if (row.status === 'noop') return 'existing';
  return row.status === 'skipped' || row.status === 'error' ? 'excluded' : 'included';
}

function materialRows(source: Proposal) {
  const materials = source.draft.filaments;
  const byKey = new Map(materials.map((row) => [rowKey('filaments', row), row]));
  const links = new Map(source.reworks?.flatMap((link) => link.rework.keys.map((key) => [key, link] as const)));
  return (source.application?.rows ?? []).map((row) => {
    const record = row.key ? byKey.get(row.key) : materials[row.row - 2];
    const name = cellText(record?.name) || row.key || '#' + row.row;
    const line = cellText(record?.line) || cellText(record?.material_type) || name;
    const color = cellText(record?.color_name) || (line !== name ? name : '');
    const link = row.key ? links.get(row.key) : undefined;
    const hex = cellText(record?.color_hex);
    const key = record && category(row) === 'excluded' ? row.key : null;
    return { source, row, name, line, color, hex, key, link, id: source.id + ':' + row.row };
  });
}
type Material = ReturnType<typeof materialRows>[number];

function groupBy<T>(rows: T[], keyOf: (row: T) => string) {
  const groups = new Map<string, T[]>();
  for (const row of rows) {
    const key = keyOf(row);
    const group = groups.get(key) ?? [];
    group.push(row);
    groups.set(key, group);
  }
  return [...groups.entries()];
}

function OutcomeNav({ items, total, proposal, onBrand, onSelect, brandResults }: Props) {
  const { t } = useTranslation();
  const brands = groupBy(items.filter((item) => item.status === 'applied'),
    (item) => item.brand_count === 1 && item.brand_name ? item.brand_name : item.title);
  const grid = 'grid min-w-0 w-full grid-cols-[minmax(0,1fr)_5.5rem_5.3rem] items-center px-2 py-2 text-right';
  const complete = items.length === total;
  return <>
    <div className={`${grid} text-xs text-gray-300`}>
      <span className="text-left">{t(`${resultsKey}.brand`)}</span>
      <span>{t(`${resultsKey}.appliedColumn`)}</span><span>{t(`${resultsKey}.skippedColumn`)}</span>
    </div>
    <div className="max-h-[55vh] divide-y divide-white/10 overflow-y-auto md:max-h-[38rem]">
      {brands.map(([brand, entries]) => {
        const exact = complete && entries.every((item) => item.brand_count === 1 && item.application_summary);
        const counts = entries.reduce((sum, item) => {
          if (!item.application_summary) return sum;
          const values = applicationTotals(item.application_summary);
          return { applied: sum.applied + values.applied, missed: sum.missed + values.notApplied, total: sum.total + values.total };
        }, { applied: 0, missed: 0, total: 0 });
        const aggregate = exact && entries.length > 1 && onBrand;
        const currentBrand = entries.some((item) => item.id === proposal.id) && (brandResults || entries.length === 1);
        return <div key={brand} className="py-1">
          <button type="button" disabled={!aggregate && entries.length !== 1}
            aria-current={currentBrand ? 'page' : undefined}
            onClick={() => aggregate ? aggregate(entries.map((item) => item.id)) : onSelect(entries[0].id)}
            className={`${grid} rounded-lg text-sm font-bold enabled:hover:bg-white/10 aria-[current=page]:bg-violet-400/20`}>
            <span className="break-words text-left">{brand}</span>
            <span className="text-emerald-200">{exact ? <>{counts.applied}<span className="text-xs font-normal text-gray-300"> / {counts.total}</span></> : '—'}</span>
            <span className="text-amber-200">{exact ? counts.missed : '—'}</span>
          </button>
          {(!exact || entries.length > 1) && [...entries].sort((a, b) => a.id - b.id).map((item) => {
            const values = item.application_summary && applicationTotals(item.application_summary);
            const current = item.id === proposal.id && !brandResults;
            return <button type="button" key={item.id} aria-current={current ? 'page' : undefined}
              onClick={() => onSelect(item.id)}
              className={`${grid} rounded-lg text-sm ${current ? 'bg-violet-400/20 ring-1 ring-inset ring-violet-300/40' : 'hover:bg-white/5'}`}>
              <span className="pl-2 text-left">{t(`${resultsKey}.proposalShort`, { id: item.id })}</span>
              <span className="text-emerald-200">{values ? <>{values.applied}<span className="text-xs text-gray-300"> / {values.total}</span></> : '—'}</span>
              <span className="text-amber-200">{values?.notApplied ?? '—'}</span>
            </button>;
          })}
        </div>;
      })}
    </div>
    {!complete && <p className="mt-1 px-2 text-xs text-gray-300">{t(`${resultsKey}.pageTotals`)}</p>}
  </>;
}

export function ProposalApplicationResults(props: Props) {
  const { proposal, brandResults, onEdit, showDraft, onToggleDraft, busy } = props;
  const { t } = useTranslation();
  const groups = useMemo(() => {
    const byStatus: Record<Tab, Material[]> = { excluded: [], included: [], existing: [] };
    for (const item of (brandResults ?? [proposal]).flatMap(materialRows)) byStatus[category(item.row)].push(item);
    return byStatus;
  }, [proposal, brandResults]);
  const [tab, setTab] = useState<Tab>(groups.excluded.length ? 'excluded' : groups.included.length ? 'included' : 'existing');
  const [table, setTable] = useState(false);
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(1);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [showNav, setShowNav] = useState(false);
  const current = groups[tab];
  const search = query.trim().toLocaleLowerCase().split(/\s+/);
  const filtered = current.filter(({ name, line, color, hex }) =>
    search.every((term) => [name, line, color, hex].join(' ').toLocaleLowerCase().includes(term)));
  const lines = groupBy(filtered, (item) => item.line);
  const count = table ? filtered.length : lines.length;
  const size = table ? 12 : 6;
  const start = (page - 1) * size;
  const summary = proposal.application?.summary;
  const single = tab === 'excluded' && current.length === 1 && current[0].key ? current[0] : null;
  const brand = proposal.draft.brands.length === 1 ? cellText(proposal.draft.brands[0].name) : '';
  const rowStatus = (row: Row) => {
    if (row.message === 'Disabled by administrator') return t(`${prefix}.disabled`);
    return category(row) === 'excluded' ? (row.message?.trim() || t(`${resultsKey}.noReason`)) : t(`${prefix}.rowStatus.${row.status}`);
  };
  const shared = current.length && current.every((item) => rowStatus(item.row) === rowStatus(current[0].row))
    ? rowStatus(current[0].row) : '';
  const disabled = shared && current[0].row.message === 'Disabled by administrator';
  const edit = (item: Material) => { if (item.key) onEdit(item.source, item.key); };
  const statusMark = ({ link }: Material) => link && <span className="text-xs text-violet-200" title={link.rework.comment}>
    {t(`adminCatalogImport.curation.rework.${link.status === 'applied' ? 'finished' : link.rework.state}`)} #{link.id}
  </span>;
  const tableGrid = 'grid grid-cols-2 items-center gap-2 px-2 py-2 text-left sm:grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)_minmax(0,1fr)_minmax(0,1fr)]';

  return <section aria-label={t(`${prefix}.title`)} className="min-w-0 space-y-3 text-white">
    <div className="flex items-center justify-between gap-2">
      <h3 className="text-lg font-semibold">{t(`${prefix}.title`)}</h3>
      {busy && <Loader2 className="size-4 animate-spin" />}
      {props.onClose && <button type="button" disabled={busy} onClick={props.onClose}
        className="rounded-lg border border-white/15 p-2 hover:bg-white/10" aria-label={t('adminCatalogImport.curation.close')}><X className="size-4" /></button>}
    </div>
    <fieldset disabled={busy} className="grid min-w-0 overflow-hidden rounded-2xl border border-white/15 bg-slate-950/30 md:grid-cols-[17.5rem_minmax(0,1fr)]">
      <aside className={`min-w-0 border-white/10 bg-white/[.04] p-2.5 md:block md:border-r ${showNav ? '' : 'hidden'}`}>
        <OutcomeNav {...props} onBrand={props.onBrand && ((ids) => { setShowNav(false); props.onBrand?.(ids); })} onSelect={(id) => { setShowNav(false); props.onSelect(id); }} />
      </aside>
      <div className={`min-w-0 p-3 sm:p-5 md:block ${showNav ? 'hidden' : ''}`}>
        <button type="button" onClick={() => setShowNav(true)} className="mb-3 inline-flex items-center gap-1 text-sm text-violet-200 md:hidden">
          <ChevronLeft className="size-4" />{t(`${resultsKey}.all`)}
        </button>
        <div className="flex flex-wrap items-baseline gap-2">
          <h3 className="break-words text-lg font-bold">{brand || proposal.title}</h3>
          <span className="text-sm text-gray-300">{brandResults ? t(`${resultsKey}.all`) : t(`${resultsKey}.proposal`, { id: proposal.id })}</span>
          {!brandResults && summary && <span className="ml-auto text-xs text-gray-300">{t(applicationStatusKey(summary))}</span>}
        </div>
        {!summary ? <p className="py-5 text-gray-300">{t(`${prefix}.unavailable`)}</p> : <>
          <nav aria-label={t(`${resultsKey}.tabs`)} className="mb-3 flex flex-wrap gap-x-4 border-b border-white/15 text-sm">
            {(['excluded', 'included', 'existing'] as Tab[]).filter((type) => type !== 'existing' || groups.existing.length > 0).map((type) =>
              <button type="button" key={type} aria-pressed={tab === type}
                onClick={() => { setTab(type); setPage(1); setQuery(''); }}
                className={`flex items-center gap-2 border-b-2 py-3 font-semibold ${tab !== type ? 'border-transparent text-gray-300' : type === 'excluded' ? 'border-amber-300' : 'border-emerald-300'}`}>
                {t(`${resultsKey}.tab.${type}`)}
                <span className={`rounded px-1.5 py-0.5 text-xs ${type === 'excluded' ? 'bg-amber-400/10 text-amber-200' : 'bg-white/10 text-gray-100'}`}>{groups[type].length}</span>
              </button>)}
          </nav>
          {!single && current.length > 0 && <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <input aria-label={t(`${resultsKey}.search`)} value={query} onChange={(e) => { setQuery(e.target.value); setPage(1); }}
              placeholder={t(`${resultsKey}.search`)} className="h-9 w-full max-w-72 rounded-lg border border-white/15 bg-black/15 px-3 text-sm" />
            <div role="group" aria-label={t(`${resultsKey}.layout`)} className="flex rounded-lg border border-white/15 p-0.5 text-xs">
              {([['byLine', Boxes], ['table', Table2]] as const).map(([id, Icon]) =>
                <button key={id} type="button" aria-pressed={table === (id === 'table')} onClick={() => { setTable(id === 'table'); setPage(1); }}
                  className="flex items-center gap-1.5 rounded-md px-2 py-1.5 aria-pressed:bg-purple-500/60">
                  <Icon className="size-4" />{t(`${resultsKey}.${id}`)}
                </button>)}
            </div>
          </div>}
          {tab === 'excluded' && shared && <div className="mb-2 flex items-start gap-2 rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm text-amber-100">
            <CircleMinus className="mt-0.5 size-4 shrink-0" />
            <div>{disabled ? <><b>{t(`${resultsKey}.disabledSummary`, { count: current.length })}</b> <span className="text-gray-300">{t(`${resultsKey}.noReason`)}</span></> : shared}</div>
          </div>}
          {tab === 'included' && <p className="mb-2 text-sm text-emerald-200">
            {t(`${resultsKey}.created`)} {current.filter((item) => item.row.status === 'create').length}
            {' · '}{t(`${resultsKey}.updated`)} {current.filter((item) => item.row.status === 'update').length}
          </p>}
          {single ? <div className="space-y-3 py-2">
            <h4 className="break-words font-semibold">{single.name}</h4>
            <div className="flex flex-wrap items-center gap-2 text-sm text-gray-300">
              <ColorSample value={single.hex} />{single.color && <span>{single.color}</span>}
              {single.hex && <code>{single.hex}</code>}
              <span>{t(`${resultsKey}.rowShort`, { row: single.row.row })}</span>{statusMark(single)}
            </div>
            <button type="button" onClick={() => edit(single)} className="rounded-lg border border-purple-200/30 bg-purple-400/10 px-3 py-2 text-sm hover:bg-purple-400/20">
              {t(`${resultsKey}.editRow`)}
            </button>
          </div> : !count ? <p className="py-5 text-gray-300">{t(`${resultsKey}.noMatches`)}</p> : <>
            <div className="divide-y divide-white/10">
              {table ? <>
                <div className={`${tableGrid} hidden text-xs text-gray-300 sm:grid`}>
                  {['line', 'color', 'source', 'result'].map((id) => <span key={id}>{t(`${resultsKey}.${id}`)}</span>)}
                </div>
                {filtered.slice(start, start + size).map((item) =>
                  <button type="button" key={item.id} disabled={!item.key} onClick={() => edit(item)}
                    className={`${tableGrid} w-full break-words text-sm enabled:hover:bg-white/5`}>
                    <b>{item.line}</b><span className="flex items-center gap-2"><ColorSample value={item.hex} />{item.color || item.name}</span>
                    <span className="text-xs text-gray-300">#{item.source.id} · {t(`${resultsKey}.rowShort`, { row: item.row.row })}</span>
                    <span className="text-xs">{rowStatus(item.row)} {statusMark(item)}</span>
                  </button>)}
              </> : lines.slice(start, start + size).map(([line, variants]) => {
                const open = expanded.has(line);
                return <div key={line} className="grid min-w-0 gap-2 py-3 sm:grid-cols-[minmax(6rem,8rem)_minmax(0,1fr)]">
                  <div className="flex items-baseline gap-2 sm:justify-between">
                    <b className="break-words text-sm">{line}</b><span className="text-xs text-gray-300">{variants.length}</span>
                  </div>
                  <div className="flex min-w-0 flex-wrap gap-1.5">
                    {variants.slice(0, open ? undefined : 4).map((item) =>
                      <button type="button" key={item.id} disabled={!item.key} onClick={() => edit(item)}
                        title={item.name + ' · #' + item.source.id + ' · ' + rowStatus(item.row)}
                        className="inline-flex max-w-full flex-wrap items-center gap-1.5 rounded-md border border-white/15 bg-white/5 px-2 py-1 text-xs enabled:hover:border-purple-300/60">
                        <ColorSample value={item.hex} /><span className="break-words">{item.color || t('adminCatalogImport.curation.rework.noColor')}</span>
                        {brandResults && <span className="text-gray-300">#{item.source.id}</span>}{statusMark(item)}
                        {!shared && <span className={tab === 'excluded' ? 'text-amber-200' : 'text-emerald-200'}>{rowStatus(item.row)}</span>}
                      </button>)}
                    {variants.length > 4 && <button type="button" aria-expanded={open}
                      onClick={() => {
                        const next = new Set(expanded);
                        if (open) next.delete(line); else next.add(line);
                        setExpanded(next);
                      }} className="rounded-md border border-violet-300/25 bg-violet-400/10 px-2 py-1 text-xs text-violet-200">
                      {t(`${resultsKey}.${open ? 'collapse' : 'more'}`, { count: variants.length - 4 })}
                    </button>}
                  </div>
                </div>;
              })}
            </div>
            <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-xs text-gray-300">
              <span>{t(`${resultsKey}.${table ? 'rowRange' : 'lineRange'}`, { start: start + 1, end: Math.min(start + size, count), total: count, rows: filtered.length })}</span>
              {count > size && <AdminPager page={page} totalPages={Math.ceil(count / size)} onPageChange={setPage} disabled={false}
                label={t(`${resultsKey}.tab.${tab}`)} previousLabel={t('adminCatalogImport.curation.previous')} nextLabel={t('adminCatalogImport.curation.next')} />}
            </div>
          </>}
        </>}
        {!brandResults && <button type="button" aria-expanded={showDraft} onClick={onToggleDraft}
          className="mt-4 rounded-lg border border-white/15 px-3 py-2 text-sm text-gray-200 hover:bg-white/10">
          {t(`${prefix}.${showDraft ? 'hideOriginal' : 'showOriginal'}`)}
        </button>}
      </div>
    </fieldset>
  </section>;
}
