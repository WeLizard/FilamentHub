import { Suspense, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { AxiosError } from 'axios';
import { AlertTriangle, Copy, ExternalLink, GitMerge, Loader2, Pencil, ScanSearch, X } from 'lucide-react';
import { adminAPI, filamentsAPI } from '../../api/client';
import type { Filament, FilamentDuplicateReview, MergeFilamentSummary } from '../../types/api';
import { translateApiError } from '../../utils/translateApiError';
import { nameColorIssue } from '../../utils/filamentMergeHints';
import { FilamentMergeModal, MergeContributions } from '../FilamentMergeModal';
import { toast } from '../Toast';
import { lazyPart } from '../../utils/loadPart';

const CreateFilamentModal = lazyPart(() =>
  import('../CreateFilamentModal').then((m) => ({ default: m.CreateFilamentModal }))
);

const PAGE_SIZE = 20;

const FieldRow: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <div className="grid grid-cols-[5.5rem_minmax(0,1fr)] items-baseline gap-2">
    <dt className="text-xs text-gray-500">{label}</dt>
    <dd className="min-w-0 text-sm text-white">{children}</dd>
  </div>
);

const DuplicateSide: React.FC<{
  title: string;
  filament: MergeFilamentSummary;
  note?: string;
  editing: boolean;
  onEdit: () => void;
}> = ({ title, filament, note, editing, onEdit }) => {
  const { t } = useTranslation();
  const issue = nameColorIssue(filament);
  return (
    <div className="flex min-w-0 flex-col rounded-lg border border-white/10 bg-black/15 px-3 py-2">
      <div className="mb-2 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs">
        <span className="font-semibold uppercase tracking-wide text-gray-400">{title}</span>
        <a
          href={`/filaments/${filament.id}`}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-1 text-gray-400 hover:text-white"
        >
          #{filament.id}
          <ExternalLink className="h-3 w-3" />
        </a>
        {note && <span className="min-w-0 truncate text-gray-500">· {note}</span>}
      </div>
      <dl className="space-y-1">
        <FieldRow label={t('adminMaterials.duplicates.field.name')}>
          <span className="break-words">{filament.name}</span>
          {issue && (
            <span className="ml-2 inline-flex items-center gap-1 whitespace-nowrap rounded bg-amber-500/15 px-1.5 py-0.5 text-[11px] text-amber-200">
              <AlertTriangle className="h-3 w-3" />
              {t(`adminMaterials.duplicates.issue.${issue}`)}
            </span>
          )}
        </FieldRow>
        <FieldRow label={t('adminMaterials.duplicates.field.color')}>
          {filament.color_name || filament.color_hex ? (
            <span className="inline-flex min-w-0 items-center gap-2">
              {filament.color_hex && (
                <span
                  className="h-3 w-3 shrink-0 rounded-full border border-white/20"
                  style={{ backgroundColor: filament.color_hex }}
                />
              )}
              <span className="truncate">{filament.color_name || '—'}</span>
              {filament.color_hex && <span className="shrink-0 text-xs text-gray-500">{filament.color_hex}</span>}
            </span>
          ) : (
            <span className="text-gray-500">{t('adminMaterials.duplicates.noColor')}</span>
          )}
        </FieldRow>
        <FieldRow label={t('adminMaterials.duplicates.field.type')}>
          {filament.material_type} · {t('adminMaterials.duplicates.diameter', { value: filament.diameter })}
        </FieldRow>
        <FieldRow label={t('adminMaterials.duplicates.field.linked')}>
          <MergeContributions filament={filament} />
        </FieldRow>
      </dl>
      <div className="mt-2 flex justify-end">
        <button
          type="button"
          onClick={onEdit}
          disabled={editing}
          className="inline-flex items-center gap-1.5 rounded-lg bg-white/10 px-2.5 py-1 text-xs text-gray-200 transition-all hover:bg-white/20 disabled:opacity-50"
        >
          {editing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Pencil className="h-3.5 w-3.5" />}
          {t('adminMaterials.duplicates.edit')}
        </button>
      </div>
    </div>
  );
};

export function AdminFilamentDuplicates() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const [merging, setMerging] = useState<FilamentDuplicateReview | null>(null);
  const [loadingEditId, setLoadingEditId] = useState<number | null>(null);
  const [editingFilament, setEditingFilament] = useState<Filament | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: ['admin-filament-duplicates', page],
    queryFn: () => adminAPI.listFilamentDuplicates({ page, size: PAGE_SIZE }),
  });

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['admin-filament-duplicates'] });
    queryClient.invalidateQueries({ queryKey: ['admin-filament-duplicates-count'] });
  };

  const dismissMutation = useMutation({
    mutationFn: (reviewId: number) => adminAPI.dismissFilamentDuplicate(reviewId),
    onSuccess: () => {
      refresh();
      toast.success(t('adminMaterials.duplicates.dismissed'));
    },
    onError: (err: AxiosError<{ detail: unknown }>) => {
      toast.error(translateApiError(t, err.response?.data?.detail, t('adminMaterials.duplicates.actionFailed')));
    },
  });

  const scanMutation = useMutation({
    mutationFn: () => adminAPI.scanFilamentDuplicates(),
    onSuccess: ({ added }) => {
      refresh();
      toast.success(
        added > 0
          ? t('adminMaterials.duplicates.scanFound', { count: added })
          : t('adminMaterials.duplicates.scanNothing'),
      );
    },
    onError: (err: AxiosError<{ detail: unknown }>) => {
      toast.error(translateApiError(t, err.response?.data?.detail, t('adminMaterials.duplicates.actionFailed')));
    },
  });

  const openEditor = async (filamentId: number) => {
    setLoadingEditId(filamentId);
    try {
      setEditingFilament(await filamentsAPI.get(filamentId));
    } catch (err) {
      const detail = (err as AxiosError<{ detail: unknown }>).response?.data?.detail;
      toast.error(translateApiError(t, detail, t('adminMaterials.duplicates.actionFailed')));
    } finally {
      setLoadingEditId(null);
    }
  };

  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  // Resolving the last pair of the last page must not leave an empty page.
  useEffect(() => {
    if (page > pages) setPage(pages);
  }, [page, pages]);

  return (
    <section
      className={`rounded-xl border p-4 ${
        total > 0 ? 'border-amber-400/30 bg-amber-500/[0.07]' : 'border-white/10 bg-white/5'
      }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-2">
          <Copy className={`h-5 w-5 shrink-0 ${total > 0 ? 'text-amber-300' : 'text-gray-400'}`} />
          <h3 className="font-semibold text-white">{t('adminMaterials.duplicates.title')}</h3>
          {total > 0 && (
            <span className="rounded-full bg-amber-500/20 px-2 py-0.5 text-xs font-semibold text-amber-200">
              {total}
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={() => scanMutation.mutate()}
          disabled={scanMutation.isPending}
          className="inline-flex items-center gap-2 rounded-lg bg-white/10 px-3 py-1.5 text-sm text-white transition-all hover:bg-white/20 disabled:opacity-50"
        >
          {scanMutation.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <ScanSearch className="h-4 w-4" />}
          {t('adminMaterials.duplicates.scan')}
        </button>
      </div>

      {isLoading ? (
        <div className="flex justify-center py-4">
          <Loader2 className="h-5 w-5 animate-spin text-purple-400" />
        </div>
      ) : items.length === 0 ? (
        <p className="mt-2 text-sm text-gray-400">{t('adminMaterials.duplicates.empty')}</p>
      ) : (
        <>
          <p className="mt-1 text-xs leading-5 text-gray-400">{t('adminMaterials.duplicates.hint')}</p>
          <ul className="mt-3 space-y-2">
            {items.map((review) => (
              <li key={review.id} className="rounded-lg border border-white/10 bg-white/5 p-3">
                <div className="mb-2 text-sm font-semibold text-white">{review.brand_name}</div>
                <div className="grid gap-2 md:grid-cols-2">
                  <DuplicateSide
                    title={t('adminMaterials.duplicates.newer')}
                    filament={review.filament}
                    note={
                      review.created_by
                        ? t('adminMaterials.duplicates.addedBy', { name: review.created_by.username })
                        : undefined
                    }
                    editing={loadingEditId === review.filament.id}
                    onEdit={() => openEditor(review.filament.id)}
                  />
                  <DuplicateSide
                    title={t('adminMaterials.duplicates.older')}
                    filament={review.candidate}
                    editing={loadingEditId === review.candidate.id}
                    onEdit={() => openEditor(review.candidate.id)}
                  />
                </div>
                <div className="mt-2 flex flex-wrap justify-end gap-2">
                  <button
                    type="button"
                    onClick={() => dismissMutation.mutate(review.id)}
                    disabled={dismissMutation.isPending}
                    className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-white/10 px-3 py-1.5 text-sm text-gray-200 transition-all hover:bg-white/20 disabled:opacity-50"
                  >
                    <X className="h-4 w-4" />
                    {t('adminMaterials.duplicates.notDuplicate')}
                  </button>
                  <button
                    type="button"
                    onClick={() => setMerging(review)}
                    className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-purple-500/20 px-3 py-1.5 text-sm text-purple-100 transition-all hover:bg-purple-500/30"
                  >
                    <GitMerge className="h-4 w-4" />
                    {t('adminMaterials.duplicates.merge')}
                  </button>
                </div>
              </li>
            ))}
          </ul>
          {pages > 1 && (
            <div className="mt-3 flex items-center justify-center gap-2 text-sm">
              <button
                type="button"
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                disabled={page === 1}
                className="rounded-lg bg-white/5 px-3 py-1 text-gray-300 hover:bg-white/10 disabled:opacity-50"
              >
                {t('adminMaterials.prev')}
              </button>
              <span className="text-gray-400">
                {t('adminMaterials.page')} {page} {t('adminMaterials.of')} {pages}
              </span>
              <button
                type="button"
                onClick={() => setPage((p) => Math.min(pages, p + 1))}
                disabled={page === pages}
                className="rounded-lg bg-white/5 px-3 py-1 text-gray-300 hover:bg-white/10 disabled:opacity-50"
              >
                {t('adminMaterials.next')}
              </button>
            </div>
          )}
        </>
      )}

      {merging && (
        <FilamentMergeModal
          filament={merging.filament}
          reviewPair={{ filament: merging.filament, candidate: merging.candidate }}
          onClose={() => setMerging(null)}
          onMerged={refresh}
        />
      )}

      {editingFilament && (
        <Suspense fallback={null}>
          <CreateFilamentModal
            isOpen
            filament={editingFilament}
            onClose={() => {
              setEditingFilament(null);
              refresh();
            }}
          />
        </Suspense>
      )}
    </section>
  );
}
