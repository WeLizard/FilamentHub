import { useState, type ReactNode } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { AxiosError } from 'axios';
import { Bug, Check, ClipboardList, ExternalLink, Image, Loader2, MessageCircle, ScanSearch, Send, X, type LucideIcon } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { adminAgentProposalAPI } from '../../api/client';
import type { AgentProposal, AgentProposalKind, AgentProposalStatus } from '../../types/api';
import { externalUrl, externalUrlHost } from '../../utils/externalUrl';
import { formatMediumDateTime } from '../../utils/formatDate';
import { translateApiError } from '../../utils/translateApiError';
import { BrandLogoFrame } from '../BrandLogoFrame';
import { toast } from '../Toast';
import { AdminPager } from './AdminPager';
import { AGENT_PROPOSALS_QUERY, draftFromProposal, type AgentDraft } from './agentDrafts';

const PAGE_SIZE = 20;
const KINDS: AgentProposalKind[] = ['feedback_reply', 'campaign', 'correction_resolution', 'orca_schema_placement', 'log_issue', 'brand_logo'];
const STATUSES: AgentProposalStatus[] = ['pending', 'accepted', 'rejected', 'superseded', 'expired'];

const KIND_ICONS: Record<AgentProposalKind, LucideIcon> = {
  feedback_reply: MessageCircle,
  campaign: Send,
  correction_resolution: ClipboardList,
  orca_schema_placement: ScanSearch,
  log_issue: Bug,
  brand_logo: Image,
};

const STATUS_TONES: Record<AgentProposalStatus, string> = {
  pending: 'bg-amber-400/15 text-amber-200',
  accepted: 'bg-emerald-400/15 text-emerald-200',
  rejected: 'bg-red-500/15 text-red-200',
  superseded: 'bg-white/10 text-gray-400',
  expired: 'bg-white/10 text-gray-400',
};

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-[11px] font-semibold uppercase tracking-wide text-gray-500">{label}</dt>
      <dd className="mt-0.5 break-words text-sm text-gray-100">{children}</dd>
    </div>
  );
}

function SourceLink({ source }: { source: string }) {
  const href = externalUrl(source);
  return href ? (
    <a href={href} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-cyan-200 underline decoration-cyan-200/40 underline-offset-2 hover:text-cyan-100">
      <ExternalLink className="h-3 w-3" />{externalUrlHost(source)}
    </a>
  ) : <span className="break-all text-gray-400">{source}</span>;
}

const quote = 'whitespace-pre-wrap break-words rounded-lg border border-white/10 bg-black/20 px-3 py-2 text-sm leading-6 text-gray-100';

/** What the agent wants done, in the terms of the screen that would do it. */
function ProposalPayload({ proposal }: { proposal: AgentProposal }) {
  const { t } = useTranslation();
  const p = 'adminAgent.proposals.payload';
  switch (proposal.kind) {
    case 'feedback_reply':
      return (
        <div className="space-y-2">
          <p className={quote}>{proposal.payload.message}</p>
          {proposal.payload.status && (
            <p className="text-xs text-gray-400">{t(`${p}.suggestedStatus`, { status: t(`adminFeedback.filter_${proposal.payload.status}`) })}</p>
          )}
        </div>
      );
    case 'campaign':
      return (
        <div className="space-y-2">
          <dl className="flex flex-wrap gap-x-6 gap-y-2">
            <Field label={t(`${p}.recipients`)}>{proposal.payload.user_ids.length}</Field>
            {proposal.payload.language && <Field label={t(`${p}.language`)}>{proposal.payload.language.toUpperCase()}</Field>}
            {proposal.payload.link && <Field label={t(`${p}.link`)}><span className="font-mono text-xs">{proposal.payload.link}</span></Field>}
          </dl>
          <div className={quote}>
            <p className="font-semibold text-white">{proposal.payload.title}</p>
            <p className="mt-1">{proposal.payload.message}</p>
          </div>
        </div>
      );
    case 'correction_resolution': {
      const { action, color_hex: hex, transparency, reason, sources = [] } = proposal.payload;
      return (
        <div className="space-y-2">
          <dl className="flex flex-wrap gap-x-6 gap-y-2">
            <Field label={t(`${p}.decision`)}>{t(`${p}.decisions.${action}`)}</Field>
            {hex && (
              <Field label={t(`${p}.color`)}>
                <span className="inline-flex items-center gap-2 font-mono text-xs">
                  <span className="h-4 w-4 rounded border border-white/30" style={{ backgroundColor: hex }} aria-hidden="true" />{hex}
                </span>
              </Field>
            )}
            {transparency != null && (
              <Field label={t('adminFilamentCorrections.transparency')}>
                {t(transparency ? 'adminFilamentCorrections.transparent' : 'adminFilamentCorrections.opaque')}
              </Field>
            )}
          </dl>
          {reason && <p className={quote}>{reason}</p>}
          {sources.length > 0 && (
            <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
              {sources.map((source) => <li key={source} className="min-w-0"><SourceLink source={source} /></li>)}
            </ul>
          )}
        </div>
      );
    }
    case 'orca_schema_placement':
      return (
        <dl className="flex flex-wrap gap-x-6 gap-y-2">
          <Field label={t(`${p}.field`)}><span className="font-mono text-xs">{proposal.payload.field_name}</span></Field>
          <Field label={t(`${p}.section`)}>{proposal.payload.editor_section}</Field>
          <Field label={t(`${p}.valueType`)}><span className="font-mono text-xs">{proposal.payload.value_type}</span></Field>
          {proposal.payload.default != null && <Field label={t(`${p}.default`)}><span className="font-mono text-xs">{proposal.payload.default}</span></Field>}
        </dl>
      );
    case 'log_issue':
      return (
        <div className="space-y-2">
          <p className="text-sm font-medium text-white">{proposal.payload.summary}</p>
          {proposal.payload.suspected_cause && <p className={quote}>{proposal.payload.suspected_cause}</p>}
          <div className="flex flex-wrap gap-1.5">
            {proposal.payload.fingerprints.map((fingerprint) => (
              <span key={fingerprint} className="rounded bg-white/[0.06] px-1.5 py-0.5 font-mono text-[11px] text-gray-300">{fingerprint}</span>
            ))}
          </div>
        </div>
      );
    case 'brand_logo': {
      const pending = proposal.status === 'pending';
      const name = proposal.payload.brand_name;
      return (
        <div>
          <div className="flex flex-wrap items-end gap-4">
            {pending && proposal.preview_url && (
              <figure>
                <figcaption className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-gray-500">{t(`${p}.proposedLogo`)}</figcaption>
                <BrandLogoFrame src={proposal.preview_url} backgroundColor={proposal.preview_background} alt={name} size="settings" />
              </figure>
            )}
            {proposal.current_logo_url && (
              <figure>
                <figcaption className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-gray-500">{t(`${p}.currentLogo`)}</figcaption>
                <BrandLogoFrame src={proposal.current_logo_url} backgroundColor={proposal.current_logo_background} alt={name} size={pending ? 'preview' : 'settings'} />
              </figure>
            )}
            <div className="min-w-[14rem] flex-1 space-y-1.5 pb-1">
              {pending && !proposal.preview_url && <p className="text-xs text-red-300">{t(`${p}.imageMissing`)}</p>}
              {pending && proposal.current_logo_url && <p className="text-xs text-amber-200">{t(`${p}.replacesLogo`)}</p>}
              {proposal.payload.source_url && (
                <p className="text-xs text-gray-400">{t(`${p}.source`)}: <SourceLink source={proposal.payload.source_url} /></p>
              )}
            </div>
          </div>
        </div>
      );
    }
  }
}

/** Proposals the administrator accepts with a button here, not in another screen. */
function acceptsHere(proposal: AgentProposal) {
  return proposal.status === 'pending' && draftFromProposal(proposal) === null;
}

interface ProposalCardProps {
  proposal: AgentProposal;
  onOpenDraft: (draft: AgentDraft) => void;
  selected: boolean;
  onSelect: (selected: boolean) => void;
}

function ProposalCard({ proposal, onOpenDraft, selected, onSelect }: ProposalCardProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [rejecting, setRejecting] = useState(false);
  const [note, setNote] = useState('');
  const Icon = KIND_ICONS[proposal.kind];
  const draft = draftFromProposal(proposal);
  const pending = proposal.status === 'pending';

  const onError = (error: AxiosError<{ detail: unknown }>) =>
    toast.error(translateApiError(t, error.response?.data?.detail, t('adminAgent.proposals.actionError')));
  const done = () => Promise.all([
    queryClient.invalidateQueries({ queryKey: [AGENT_PROPOSALS_QUERY] }),
    queryClient.invalidateQueries({ queryKey: ['admin-brands'] }),
  ]);
  const accept = useMutation({ mutationFn: () => adminAgentProposalAPI.accept(proposal.id), onSuccess: done, onError });
  const reject = useMutation({ mutationFn: () => adminAgentProposalAPI.reject(proposal.id, note.trim()), onSuccess: done, onError });
  const busy = accept.isPending || reject.isPending;

  return (
    <article className="rounded-xl border border-white/10 bg-white/[0.03] p-4">
      <header className="flex flex-wrap items-start gap-3">
        {acceptsHere(proposal) && (
          <input type="checkbox" checked={selected} onChange={(event) => onSelect(event.target.checked)}
            aria-label={t('adminAgent.proposals.select', { id: proposal.id })}
            className="mt-2.5 h-4 w-4 shrink-0 accent-emerald-500" />
        )}
        <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg border border-cyan-400/20 bg-cyan-400/10 text-cyan-300">
          <Icon className="h-4 w-4" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="font-semibold text-white">{t(`adminAgent.proposals.kinds.${proposal.kind}`)}</h3>
            <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${STATUS_TONES[proposal.status]}`}>
              {t(`adminAgent.proposals.statuses.${proposal.status}`)}
            </span>
          </div>
          <p className="mt-0.5 break-words text-xs text-gray-400">
            {proposal.target_label && <span className="text-gray-200">{proposal.target_label}</span>}
            {proposal.target_label && <span className="mx-1.5 text-gray-600">·</span>}
            #{proposal.id} · {proposal.agent_name} · {formatMediumDateTime(proposal.created_at)}
          </p>
        </div>
      </header>

      <div className="mt-3 space-y-3">
        <ProposalPayload proposal={proposal} />
        <div>
          <h4 className="text-[11px] font-semibold uppercase tracking-wide text-gray-500">{t('adminAgent.proposals.rationale')}</h4>
          <p className="mt-1 whitespace-pre-wrap break-words text-sm leading-6 text-gray-300">{proposal.rationale}</p>
        </div>
        {proposal.evidence.length > 0 && (
          <details className="group text-sm">
            <summary className="cursor-pointer text-xs font-medium text-gray-400 hover:text-gray-200">
              {t('adminAgent.proposals.evidence', { count: proposal.evidence.length })}
            </summary>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-xs leading-5 text-gray-400">
              {proposal.evidence.map((item, index) => <li key={index} className="whitespace-pre-wrap break-words">{item}</li>)}
            </ul>
          </details>
        )}
      </div>

      {!pending && proposal.reviewed_at && (
        <p className="mt-3 border-t border-white/10 pt-3 text-xs text-gray-400">
          {t('adminAgent.proposals.reviewed', { name: proposal.reviewed_by_name ?? '—', date: formatMediumDateTime(proposal.reviewed_at) })}
          {proposal.review_note && <span className="mt-1 block whitespace-pre-wrap text-gray-300">{proposal.review_note}</span>}
        </p>
      )}

      {pending && (
        <div className="mt-4 border-t border-white/10 pt-3">
          {rejecting ? (
            <div className="space-y-2">
              <label className="block max-w-2xl text-xs text-gray-400">
                {t('adminAgent.proposals.rejectReason')}
                <textarea value={note} onChange={(event) => setNote(event.target.value)} rows={2} maxLength={1000} autoFocus
                  className="mt-1 block w-full rounded-lg border border-white/15 bg-slate-950/70 px-3 py-2 text-sm text-white focus:border-cyan-400 focus:outline-none" />
              </label>
              <div className="flex flex-wrap gap-2">
                <button type="button" disabled={busy || !note.trim()} onClick={() => reject.mutate()}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-red-300/30 px-3 py-1.5 text-sm font-medium text-red-200 hover:bg-red-500/10 disabled:cursor-not-allowed disabled:opacity-50">
                  {reject.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <X className="h-4 w-4" />}{t('adminAgent.proposals.rejectConfirm')}
                </button>
                <button type="button" disabled={busy} onClick={() => { setRejecting(false); setNote(''); }}
                  className="rounded-lg px-3 py-1.5 text-sm text-gray-300 hover:bg-white/10">{t('adminAgent.keys.cancel')}</button>
              </div>
            </div>
          ) : (
            <div className="flex flex-wrap gap-2">
              {draft ? (
                <button type="button" onClick={() => onOpenDraft(draft)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-400 px-3 py-1.5 text-sm font-semibold text-slate-950 hover:bg-cyan-300">
                  <Icon className="h-4 w-4" />{t(`adminAgent.proposals.open.${draft.kind}`)}
                </button>
              ) : (
                <button type="button" disabled={busy} onClick={() => accept.mutate()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-sm font-semibold text-white hover:bg-emerald-500 disabled:opacity-50">
                  {accept.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Check className="h-4 w-4" />}{t('adminAgent.proposals.accept')}
                </button>
              )}
              <button type="button" disabled={busy} onClick={() => setRejecting(true)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-white/15 px-3 py-1.5 text-sm text-gray-200 hover:bg-white/10 disabled:opacity-50">
                <X className="h-4 w-4" />{t('adminAgent.proposals.reject')}
              </button>
            </div>
          )}
        </div>
      )}
    </article>
  );
}

/** The agent's proposals: an admin opens, accepts or declines each one. */
export function AgentProposals({ onOpenDraft }: { onOpenDraft: (draft: AgentDraft) => void }) {
  const { t } = useTranslation();
  const [kind, setKind] = useState<AgentProposalKind | ''>('');
  const [status, setStatus] = useState<AgentProposalStatus | 'all'>('pending');
  const [page, setPage] = useState(0);
  const list = useQuery({
    queryKey: [AGENT_PROPOSALS_QUERY, kind, status, page],
    queryFn: () => adminAgentProposalAPI.list({
      kind: kind || undefined,
      status,
      offset: page * PAGE_SIZE,
      size: PAGE_SIZE,
    }),
  });
  const totalPages = Math.ceil((list.data?.total ?? 0) / PAGE_SIZE);
  const queryClient = useQueryClient();
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const selectable = (list.data?.items ?? []).filter(acceptsHere).map((proposal) => proposal.id);
  const chosen = selectable.filter((id) => selected.has(id));
  const allChosen = selectable.length > 0 && chosen.length === selectable.length;
  const choose = (ids: number[], on: boolean) => setSelected((current) => {
    const next = new Set(current);
    ids.forEach((id) => (on ? next.add(id) : next.delete(id)));
    return next;
  });
  const acceptMany = useMutation({
    mutationFn: () => adminAgentProposalAPI.acceptMany(chosen),
    onSuccess: ({ accepted, failed }) => {
      setSelected(new Set());
      void queryClient.invalidateQueries({ queryKey: [AGENT_PROPOSALS_QUERY] });
      void queryClient.invalidateQueries({ queryKey: ['admin-brands'] });
      if (accepted.length) toast.success(t('adminAgent.proposals.batchAccepted', { count: accepted.length }));
      if (failed.length) {
        const reason = translateApiError(t, { code: failed[0].code }, t('adminAgent.proposals.actionError'));
        toast.error(t('adminAgent.proposals.batchFailed', { count: failed.length, ids: failed.map(({ id }) => `#${id}`).join(', '), reason }));
      }
    },
    onError: (error: AxiosError<{ detail: unknown }>) =>
      toast.error(translateApiError(t, error.response?.data?.detail, t('adminAgent.proposals.actionError'))),
  });
  const select = 'mt-1 block rounded-lg border border-white/15 bg-slate-950/70 px-2.5 py-1.5 text-sm text-white focus:border-cyan-400 focus:outline-none';

  return (
    <section className="space-y-3" aria-label={t('adminAgent.sections.proposals')}>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <p className="max-w-2xl text-sm leading-5 text-gray-400">{t('adminAgent.proposals.description')}</p>
        <div className="flex flex-wrap gap-3">
          <label className="text-xs text-gray-400">
            {t('adminAgent.proposals.kind')}
            <select value={kind} onChange={(event) => { setKind(event.target.value as AgentProposalKind | ''); setPage(0); }} className={select}>
              <option value="">{t('adminAgent.proposals.allKinds')}</option>
              {KINDS.map((value) => <option key={value} value={value}>{t(`adminAgent.proposals.kinds.${value}`)}</option>)}
            </select>
          </label>
          <label className="text-xs text-gray-400">
            {t('adminAgent.proposals.status')}
            <select value={status} onChange={(event) => { setStatus(event.target.value as AgentProposalStatus | 'all'); setPage(0); }} className={select}>
              {STATUSES.map((value) => <option key={value} value={value}>{t(`adminAgent.proposals.statuses.${value}`)}</option>)}
              <option value="all">{t('adminAgent.proposals.allStatuses')}</option>
            </select>
          </label>
        </div>
      </div>

      {list.isLoading && <Loader2 className="h-4 w-4 animate-spin text-gray-400" />}
      {list.isError && <button type="button" onClick={() => void list.refetch()} className="text-sm text-red-300">{t('adminAgent.proposals.loadError')}</button>}
      {list.data && list.data.items.length === 0 && (
        <p className="rounded-xl border border-white/10 px-4 py-8 text-center text-sm text-gray-500">{t('adminAgent.proposals.empty')}</p>
      )}
      {selectable.length > 0 && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-white/10 bg-white/[0.03] px-4 py-2.5">
          <label className="inline-flex items-center gap-2 text-sm text-gray-200">
            <input type="checkbox" checked={allChosen} onChange={(event) => choose(selectable, event.target.checked)} className="h-4 w-4 accent-emerald-500" />
            {t('adminAgent.proposals.selectPage', { count: selectable.length })}
          </label>
          <button type="button" disabled={chosen.length === 0 || acceptMany.isPending} onClick={() => acceptMany.mutate()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-sm font-semibold text-white hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-50">
            {acceptMany.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Check className="h-4 w-4" />}
            {t('adminAgent.proposals.acceptSelected', { count: chosen.length })}
          </button>
        </div>
      )}
      <div className="space-y-3">
        {list.data?.items.map((proposal) => (
          <ProposalCard key={proposal.id} proposal={proposal} onOpenDraft={onOpenDraft}
            selected={selected.has(proposal.id)} onSelect={(on) => choose([proposal.id], on)} />
        ))}
      </div>
      <AdminPager page={page + 1} totalPages={totalPages} onPageChange={(value) => setPage(value - 1)}
        label={t('adminAgent.sections.proposals')} previousLabel={t('adminAgent.previous')} nextLabel={t('adminAgent.next')} />
    </section>
  );
}
