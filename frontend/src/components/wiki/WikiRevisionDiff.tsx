import { useMemo } from 'react';
import { FileDiff } from 'lucide-react';
import { buildWikiLineDiff } from './wikiLineDiff';

export interface WikiMetadataDiffItem {
  label: string;
  before: string;
  after: string;
}

interface WikiRevisionDiffProps {
  before: string;
  after: string;
  title: string;
  emptyLabel: string;
}

export function WikiRevisionDiff({ before, after, title, emptyLabel }: WikiRevisionDiffProps) {
  const lines = useMemo(() => buildWikiLineDiff(before, after), [before, after]);
  const changed = lines.some((line) => line.kind !== 'equal');

  return (
    <section className="overflow-hidden rounded-2xl border border-white/10 bg-[#09111f]">
      <header className="flex items-center gap-2 border-b border-white/10 bg-white/[0.03] px-4 py-3 text-sm font-medium text-slate-200">
        <FileDiff className="h-4 w-4 text-cyan-300" />
        {title}
      </header>
      {!changed ? (
        <div className="px-5 py-10 text-center text-sm text-slate-500">{emptyLabel}</div>
      ) : (
        <div className="max-h-[46vh] overflow-auto font-mono text-xs leading-5" role="table" aria-label={title}>
          {lines.map((line, index) => {
            const tone = line.kind === 'added'
              ? 'border-emerald-400/20 bg-emerald-500/10 text-emerald-100'
              : line.kind === 'removed'
                ? 'border-red-400/20 bg-red-500/10 text-red-100'
                : 'border-transparent text-slate-400';
            const marker = line.kind === 'added' ? '+' : line.kind === 'removed' ? '−' : ' ';
            return (
              <div key={`${index}-${line.kind}`} className={`grid min-w-max grid-cols-[3.5rem_3.5rem_1.5rem_minmax(32rem,1fr)] border-l-2 ${tone}`} role="row">
                <span className="select-none border-r border-white/[0.06] px-2 text-right text-slate-600">{line.beforeLine ?? ''}</span>
                <span className="select-none border-r border-white/[0.06] px-2 text-right text-slate-600">{line.afterLine ?? ''}</span>
                <span className="select-none px-1 text-center">{marker}</span>
                <span className="whitespace-pre-wrap break-words px-2">{line.text || ' '}</span>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}

export function WikiRevisionMetadataDiff({
  items,
  title,
}: {
  items: WikiMetadataDiffItem[];
  title: string;
}) {
  const changed = items.filter((item) => item.before !== item.after);
  if (!changed.length) return null;

  return (
    <section className="mb-4 overflow-hidden rounded-2xl border border-white/10 bg-white/[0.025]">
      <header className="border-b border-white/10 px-4 py-3 text-sm font-medium text-slate-200">{title}</header>
      <div className="divide-y divide-white/[0.06]">
        {changed.map((item) => (
          <div key={item.label} className="grid gap-2 px-4 py-3 md:grid-cols-[9rem_minmax(0,1fr)]">
            <div className="text-xs font-semibold uppercase tracking-[0.12em] text-slate-500">{item.label}</div>
            <div className="grid min-w-0 gap-2 lg:grid-cols-2">
              <div className="min-w-0 rounded-lg border border-red-400/15 bg-red-500/[0.07] px-3 py-2 text-sm text-red-100/80 line-through decoration-red-300/50">
                {item.before || '—'}
              </div>
              <div className="min-w-0 rounded-lg border border-emerald-400/15 bg-emerald-500/[0.07] px-3 py-2 text-sm text-emerald-100">
                {item.after || '—'}
              </div>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}
