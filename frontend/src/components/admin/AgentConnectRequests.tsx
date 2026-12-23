import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CircleCheck, Loader2, PlugZap } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { adminAgentConnectAPI } from '../../api/client';
import type { AgentConnectRequest } from '../../types/api';
import { apiErrorDetail } from '../../utils/apiErrorDetail';
import { translateApiError } from '../../utils/translateApiError';
import { ScopeChecklist } from './AgentScopeChecklist';
import { AGENT_KEYS_QUERY } from './agentKeys';

export const AGENT_CONNECT_QUERY = 'agent-connect-requests';
const KEY_DAYS = [30, 90, 365] as const;

/** '4f7k 9qx2' and '4F7K-9QX2' are the same code. */
const normalizeCode = (value: string) => value.toUpperCase().replace(/[^A-Z0-9]/g, '');

function RequestCard({ request, available, matchesLink, onDecided }: {
  request: AgentConnectRequest;
  available: string[];
  matchesLink: boolean;
  onDecided: (approvedName: string | null) => void;
}) {
  const { t, i18n } = useTranslation();
  const [scopes, setScopes] = useState(() => request.requested_scopes.filter((scope) => available.includes(scope)));
  const [days, setDays] = useState<number>(KEY_DAYS[0]);
  const [noScopes, setNoScopes] = useState(false);
  // Read once: the countdown does not need to tick while the page is open.
  const [now] = useState(() => Date.now());
  const approve = useMutation({
    meta: { failureHandled: true },
    mutationFn: () => adminAgentConnectAPI.approve(request.id, scopes, days),
    onSuccess: () => onDecided(request.name),
  });
  const reject = useMutation({
    meta: { failureHandled: true },
    mutationFn: () => adminAgentConnectAPI.reject(request.id),
    onSuccess: () => onDecided(null),
  });
  const failure = approve.error ?? reject.error;
  const minutesLeft = Math.max(0, Math.ceil((new Date(request.expires_at).getTime() - now) / 60_000));
  const minutesAgo = Math.max(0, Math.round((now - new Date(request.created_at).getTime()) / 60_000));
  const country = request.country_code
    ? new Intl.DisplayNames([i18n.language], { type: 'region' }).of(request.country_code) ?? request.country_code
    : null;
  const busy = approve.isPending || reject.isPending;

  return <article aria-label={request.user_code}
    className={`space-y-3 rounded-2xl border p-4 sm:p-5 ${matchesLink ? 'border-cyan-300/70 bg-cyan-400/[0.08]' : 'border-cyan-400/35 bg-cyan-400/[0.04]'}`}>
    <div className="flex items-start gap-3">
      <PlugZap className="mt-0.5 h-5 w-5 shrink-0 text-cyan-300" />
      <div>
        <h3 className="text-base font-semibold text-white">{t('adminAgent.connect.requestTitle')}</h3>
        <p className="mt-0.5 text-sm text-gray-400">{t('adminAgent.connect.compare')}</p>
      </div>
    </div>
    <div className="flex flex-wrap gap-x-8 gap-y-3">
      <div>
        <p className="text-xs text-gray-400">{t('adminAgent.connect.code')}</p>
        <p className="mt-1 inline-block rounded-lg border border-amber-300/30 bg-slate-950 px-3 py-1 font-mono text-xl tracking-[0.2em] text-white">
          {request.user_code}
        </p>
        {matchesLink && <p className="mt-1 flex items-center gap-1 text-xs text-cyan-200">
          <CircleCheck className="h-3.5 w-3.5" />{t('adminAgent.connect.matchesLink')}
        </p>}
      </div>
      <div className="min-w-0 max-w-xs">
        <p className="text-xs text-gray-400">{t('adminAgent.connect.name')}</p>
        <p className="mt-1 break-words text-sm text-white">{request.name}</p>
        <p className="text-xs text-gray-500">{t('adminAgent.connect.nameUntrusted')}</p>
      </div>
      <div>
        <p className="text-xs text-gray-400">{t('adminAgent.connect.origin')}</p>
        <p className="mt-1 text-sm text-white">{[request.client_ip, country].filter(Boolean).join(' · ') || '—'}</p>
        <p className="text-xs text-gray-500">{t('adminAgent.connect.timing', { ago: minutesAgo, left: minutesLeft })}</p>
      </div>
    </div>
    <fieldset>
      <legend className="mb-1.5 text-sm text-gray-300">{t('adminAgent.connect.scopes')}</legend>
      <ScopeChecklist available={available} selected={scopes} disabled={busy}
        onToggle={(scope, enabled) => {
          setNoScopes(false);
          setScopes((current) => (enabled ? [...current, scope] : current.filter((item) => item !== scope)));
        }} />
    </fieldset>
    <div className="flex flex-wrap items-end gap-2">
      <label className="text-xs text-gray-400">{t('adminAgent.connect.keyTerm')}
        <select value={days} onChange={(event) => setDays(Number(event.target.value))} disabled={busy}
          className="mt-1 block rounded-lg border border-white/15 bg-slate-950/70 px-3 py-2 text-sm text-white focus:border-cyan-400 focus:outline-none">
          {KEY_DAYS.map((value) => <option key={value} value={value}>{t('adminAgent.connect.days', { count: value })}</option>)}
        </select>
      </label>
      <div className="flex gap-2">
      <button type="button" disabled={busy}
        onClick={() => { if (scopes.length === 0) setNoScopes(true); else approve.mutate(); }}
        className="inline-flex h-[38px] items-center rounded-lg bg-cyan-400 px-4 text-sm font-semibold text-slate-950 transition hover:bg-cyan-300 disabled:opacity-40">
        {approve.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : t('adminAgent.connect.approve')}
      </button>
      <button type="button" disabled={busy} onClick={() => reject.mutate()}
        className="inline-flex h-[38px] items-center rounded-lg border border-red-400/40 px-4 text-sm text-red-200 transition hover:bg-red-500/10 disabled:opacity-40">
        {t('adminAgent.connect.reject')}
      </button>
      </div>
    </div>
    {noScopes && <p role="alert" className="text-sm text-amber-200">{t('adminAgent.connect.noScopes')}</p>}
    {failure && <p role="alert" className="text-sm text-red-300">{translateApiError(t, apiErrorDetail(failure), t('adminAgent.connect.decideError'))}</p>}
  </article>;
}

/** Agents waiting for a key; the one from the link the agent sent is marked. */
export function AgentConnectRequests({ linkCode }: { linkCode?: string | null }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [approvedName, setApprovedName] = useState<string | null>(null);
  // Once decided here, the linked request is gone for a known reason: no warning.
  const [decidedHere, setDecidedHere] = useState(false);
  const requests = useQuery({ queryKey: [AGENT_CONNECT_QUERY], queryFn: () => adminAgentConnectAPI.list() });
  const wanted = linkCode ? normalizeCode(linkCode) : '';
  const items = requests.data?.items ?? [];
  const linked = wanted ? items.find((item) => normalizeCode(item.user_code) === wanted) : undefined;
  // The linked request first: that is the one the administrator came for.
  const ordered = linked ? [linked, ...items.filter((item) => item !== linked)] : items;

  const decided = (name: string | null) => {
    setDecidedHere(true);
    if (name) setApprovedName(name);
    void queryClient.invalidateQueries({ queryKey: [AGENT_CONNECT_QUERY] });
    void queryClient.invalidateQueries({ queryKey: [AGENT_KEYS_QUERY] });
  };

  return <div className="space-y-3">
    {approvedName && <section role="status" className="flex items-start gap-3 rounded-2xl border border-emerald-400/35 bg-emerald-400/[0.05] p-4">
      <CircleCheck className="mt-0.5 h-5 w-5 shrink-0 text-emerald-300" />
      <div>
        <p className="text-sm font-semibold text-white">{t('adminAgent.connect.approved', { name: approvedName })}</p>
        <p className="mt-0.5 text-sm text-gray-400">{t('adminAgent.connect.approvedHint')}</p>
      </div>
    </section>}
    {wanted && requests.isSuccess && !linked && !decidedHere && <p role="status"
      className="rounded-xl border border-amber-300/30 bg-amber-300/[0.06] px-4 py-3 text-sm text-amber-100">
      {t('adminAgent.connect.linkMissing', { code: linkCode })}
    </p>}
    {ordered.map((request) => <RequestCard key={request.id} request={request}
      available={requests.data?.available_scopes ?? []}
      matchesLink={request === linked} onDecided={decided} />)}
  </div>;
}
