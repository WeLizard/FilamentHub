import { useState, type ReactNode } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, ExternalLink, Loader2, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { AxiosError } from 'axios';
import { adminFilamentCorrectionsAPI } from '../../api/client';
import { translateApiError } from '../../utils/translateApiError';
import type { AgentCorrectionPayload, FilamentCorrectionRequest, FilamentCorrectionResolution, FilamentCorrectionStatus } from '../../types/api';
import { normalizeColorHex } from '../../utils/colorHex';
import { AgentDraftBanner } from './AgentDraftBanner';
import { AGENT_PROPOSALS_QUERY, type AgentDraftHandoff } from './agentDrafts';

const PAGE_SIZE = 20;

function safeSourceUrl(value: string): string | null {
  try {
    const parsed = new URL(value);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:' ? parsed.href : null;
  } catch {
    return null;
  }
}

function safeFilamentPath(value: string | null): string | null {
  return value?.startsWith('/') && !value.startsWith('//') ? value : null;
}

function formatDate(value: string, language: string): string {
  return new Intl.DateTimeFormat(language, { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value));
}

function CorrectionCard({ request, onResolve, busy, initial, banner }: {
  request: FilamentCorrectionRequest;
  onResolve: (request: FilamentCorrectionRequest, resolution: FilamentCorrectionResolution) => void;
  busy: boolean;
  /** An agent's proposed decision, prefilled for the administrator to check. */
  initial?: AgentCorrectionPayload;
  banner?: ReactNode;
}) {
  const { t, i18n } = useTranslation();
  const [colorHex, setColorHex] = useState(initial?.color_hex ?? '');
  const [transparency, setTransparency] = useState(initial?.transparency == null ? '' : String(initial.transparency));
  const [reason, setReason] = useState(initial?.reason ?? '');
  const normalizedHex = normalizeColorHex(colorHex);
  const validHex = Boolean(normalizedHex);
  const invalidHex = colorHex.trim().length > 0 && !validHex;
  const sourceUrls = request.source_urls
    .map(safeSourceUrl)
    .filter((url): url is string => Boolean(url));
  const filamentPath = safeFilamentPath(request.link);

  return (
    <article className={`rounded-xl border p-4 md:p-5 ${banner ? 'border-cyan-400/30 bg-cyan-400/[0.03]' : 'border-white/15 bg-white/[0.04]'}`}>
      {banner && <div className="mb-4">{banner}</div>}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="text-base font-semibold text-white">{request.filament_name}</h3>
          <p className="mt-1 text-sm text-gray-300">
            {t('adminFilamentCorrections.requester', { name: request.requester_name || t('adminFilamentCorrections.unknownRequester') })}
            <span className="mx-2 text-gray-500">·</span>{formatDate(request.created_at, i18n.language)}
          </p>
        </div>
        {filamentPath && (
          <a href={filamentPath} target="_blank" rel="noopener noreferrer" className="inline-flex min-h-10 items-center gap-2 rounded-lg border border-white/15 px-3 py-2 text-sm text-purple-200 hover:bg-white/10">
            <ExternalLink className="h-4 w-4" />{t('adminFilamentCorrections.openFilament')}
          </a>
        )}
      </div>

      <section className="mt-4">
        <h4 className="text-xs font-semibold uppercase tracking-wide text-gray-400">{t('adminFilamentCorrections.requestText')}</h4>
        <p className="mt-2 whitespace-pre-wrap break-words text-sm leading-6 text-gray-100">{request.request_message}</p>
      </section>

      {sourceUrls.length > 0 && (
        <section className="mt-4">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-gray-400">{t('adminFilamentCorrections.sources')}</h4>
          <ul className="mt-2 space-y-1.5">
            {sourceUrls.map((url) => (
              <li key={url} className="break-all text-sm">
                <a href={url} target="_blank" rel="noopener noreferrer" className="text-cyan-200 underline decoration-cyan-200/40 underline-offset-2 hover:text-cyan-100">
                  {url}
                </a>
              </li>
            ))}
          </ul>
        </section>
      )}

      {request.status === 'pending' ? (
        <div className="mt-5 border-t border-white/10 pt-4">
          {request.filament_id !== null && <h4 className="text-sm font-semibold text-white">{t('adminFilamentCorrections.applyTitle')}</h4>}
          {request.filament_id === null && <p className="text-sm text-amber-200">{t('adminFilamentCorrections.filamentUnavailable')}</p>}
          {request.filament_id !== null && <>
          <div className="mt-3 flex flex-wrap items-end gap-3">
            <label className="flex flex-col gap-1 text-sm text-gray-300">
              <span>{t('adminFilamentCorrections.colorHex')}</span>
              <input value={colorHex} onChange={(event) => setColorHex(event.target.value)} placeholder="#RRGGBB" maxLength={7} inputMode="text" className="h-10 w-[12ch] rounded-lg border border-white/20 bg-slate-950/60 px-3 font-mono text-white placeholder:text-gray-500 focus:border-purple-400 focus:outline-none" />
              {invalidHex && <span className="text-xs text-red-200">{t('adminFilamentCorrections.invalidHex')}</span>}
            </label>
            <label className="flex flex-col gap-1 text-sm text-gray-300">
              <span>{t('adminFilamentCorrections.transparency')}</span>
              <select value={transparency} onChange={(event) => setTransparency(event.target.value)} className="h-10 rounded-lg border border-white/20 bg-slate-950/60 px-3 text-white focus:border-purple-400 focus:outline-none">
                <option value="">{t('adminFilamentCorrections.keepCurrent')}</option>
                <option value="true">{t('adminFilamentCorrections.transparent')}</option>
                <option value="false">{t('adminFilamentCorrections.opaque')}</option>
              </select>
            </label>
            <button
              type="button"
              disabled={busy || invalidHex || (!validHex && transparency === '')}
              onClick={() => onResolve(request, {
                action: 'apply',
                ...(normalizedHex ? { color_hex: normalizedHex } : {}),
                ...(transparency !== '' ? { transparency: transparency === 'true' } : {}),
                ...(reason.trim() ? { reason: reason.trim() } : {}),
              })}
              className="inline-flex min-h-10 items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Check className="h-4 w-4" />}{t('adminFilamentCorrections.apply')}
            </button>
          </div>
          </>}
          <label className="mt-3 flex max-w-2xl flex-col gap-1 text-sm text-gray-300">
            <span>{t('adminFilamentCorrections.decisionNote')}</span>
            <textarea value={reason} onChange={(event) => setReason(event.target.value)} rows={2} maxLength={1000} className="w-full rounded-lg border border-white/20 bg-slate-950/60 px-3 py-2 text-white focus:border-purple-400 focus:outline-none" />
          </label>
          <button
            type="button"
            disabled={busy || reason.trim().length === 0}
            onClick={() => onResolve(request, { action: 'reject', reason: reason.trim() })}
            className="mt-3 inline-flex min-h-10 items-center gap-2 rounded-lg border border-red-300/30 px-4 py-2 text-sm font-semibold text-red-200 hover:bg-red-500/10 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <X className="h-4 w-4" />{t('adminFilamentCorrections.reject')}
          </button>
        </div>
      ) : (
        <p className="mt-4 border-t border-white/10 pt-3 text-sm text-gray-300">
          {t(`adminFilamentCorrections.status.${request.status}`)}
          {request.resolution_reason && <span className="mt-2 block whitespace-pre-wrap text-gray-400">{t('adminFilamentCorrections.decisionNote')}: {request.resolution_reason}</span>}
        </p>
      )}
    </article>
  );
}

export function AdminFilamentCorrections({ draft = null, onDraftDone }: AgentDraftHandoff<'correction_resolution'> = {}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<FilamentCorrectionStatus>('pending');
  const [offset, setOffset] = useState(0);
  const [actionError, setActionError] = useState<string | null>(null);
  const query = useQuery({
    queryKey: ['admin-filament-corrections', status, offset],
    queryFn: () => adminFilamentCorrectionsAPI.list(status, offset, PAGE_SIZE),
  });
  // The request an agent draft points at may be past the first page.
  const draftRequest = useQuery({
    queryKey: ['admin-filament-correction', draft?.requestId],
    queryFn: () => adminFilamentCorrectionsAPI.get(draft!.requestId),
    enabled: draft !== null,
  });
  const pinned = draft && draftRequest.data?.status === 'pending' ? draftRequest.data : null;
  const resolution = useMutation({
    mutationFn: ({ id, value }: { id: number; value: FilamentCorrectionResolution }) => adminFilamentCorrectionsAPI.resolve(id, value),
    onSuccess: async (_, { value }) => {
      setActionError(null);
      if (value.agent_proposal_id) {
        queryClient.invalidateQueries({ queryKey: [AGENT_PROPOSALS_QUERY] });
        onDraftDone?.();
      }
      await queryClient.invalidateQueries({ queryKey: ['admin-filament-corrections'] });
      await queryClient.invalidateQueries({ queryKey: ['admin-filament-correction'] });
    },
    onError: (error: AxiosError<{ detail: unknown }>) =>
      setActionError(translateApiError(t, error.response?.data?.detail, t('adminFilamentCorrections.actionFailed'))),
  });

  const items = (query.data?.items ?? []).filter((item) => item.id !== pinned?.id);
  const pageNumber = Math.floor(offset / PAGE_SIZE) + 1;
  const pageCount = Math.max(1, Math.ceil((query.data?.total ?? 0) / PAGE_SIZE));

  return (
    <section className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold text-white">{t('adminFilamentCorrections.title')}</h2>
          <p className="mt-1 text-sm text-gray-300">{t('adminFilamentCorrections.description')}</p>
        </div>
        <label className="flex flex-col gap-1 text-sm text-gray-300">
          <span>{t('adminFilamentCorrections.filter')}</span>
          <select value={status} onChange={(event) => { setStatus(event.target.value as FilamentCorrectionStatus); setOffset(0); }} className="h-10 rounded-lg border border-white/20 bg-slate-950/60 px-3 text-white focus:border-purple-400 focus:outline-none">
            {(['pending', 'applied', 'rejected'] as const).map((value) => <option key={value} value={value}>{t(`adminFilamentCorrections.status.${value}`)}</option>)}
          </select>
        </label>
      </div>

      {pinned && draft && (
        <CorrectionCard
          key={`agent-${draft.proposalId}`}
          request={pinned}
          initial={draft.payload}
          busy={resolution.isPending && resolution.variables?.id === pinned.id}
          onResolve={(item, value) => resolution.mutate({ id: item.id, value: { ...value, agent_proposal_id: draft.proposalId } })}
          banner={<AgentDraftBanner proposalId={draft.proposalId} onDismiss={() => onDraftDone?.()} />}
        />
      )}
      {draft && draftRequest.data && draftRequest.data.status !== 'pending' && (
        <AgentDraftBanner proposalId={draft.proposalId} onDismiss={() => onDraftDone?.()}>
          <p className="text-amber-200">{t('adminAgent.proposals.draft.targetClosed')}</p>
        </AgentDraftBanner>
      )}
      {actionError && <p role="alert" className="rounded-lg border border-red-300/20 bg-red-500/10 px-3 py-2 text-sm text-red-200">{actionError}</p>}
      {query.isPending ? (
        <div className="flex min-h-32 items-center justify-center"><Loader2 className="h-6 w-6 animate-spin text-purple-300" /></div>
      ) : query.isError ? (
        <p role="alert" className="rounded-lg border border-red-300/20 bg-red-500/10 px-3 py-2 text-sm text-red-200">{t('adminFilamentCorrections.loadFailed')}</p>
      ) : items.length === 0 ? (
        <p className="rounded-xl border border-white/10 px-4 py-8 text-center text-gray-300">{t('adminFilamentCorrections.empty')}</p>
      ) : (
        <>
          <p className="text-sm text-gray-400">{t('adminFilamentCorrections.count', { count: query.data.total })}</p>
          <div className="space-y-4">
            {items.map((request) => <CorrectionCard key={request.id} request={request} busy={resolution.isPending && resolution.variables?.id === request.id} onResolve={(item, value) => resolution.mutate({ id: item.id, value })} />)}
          </div>
          {pageCount > 1 && (
            <div className="flex items-center justify-between gap-3">
              <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))} className="min-h-10 rounded-lg border border-white/15 px-4 py-2 text-sm text-white hover:bg-white/10 disabled:opacity-50">{t('adminFilamentCorrections.previous')}</button>
              <span className="text-sm text-gray-300">{t('adminFilamentCorrections.page', { page: pageNumber, pages: pageCount })}</span>
              <button type="button" disabled={offset + PAGE_SIZE >= (query.data?.total ?? 0)} onClick={() => setOffset(offset + PAGE_SIZE)} className="min-h-10 rounded-lg border border-white/15 px-4 py-2 text-sm text-white hover:bg-white/10 disabled:opacity-50">{t('adminFilamentCorrections.next')}</button>
            </div>
          )}
        </>
      )}
    </section>
  );
}
