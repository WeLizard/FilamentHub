import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, ChevronDown, Copy, KeyRound, Loader2, PlugZap } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { adminAgentServiceAccountAPI } from '../../api/client';
import type { AgentServiceAccount } from '../../types/api';
import { AdminPager } from './AdminPager';
import { AgentConnectRequests } from './AgentConnectRequests';
import { ScopeChecklist } from './AgentScopeChecklist';
import { AGENT_KEYS_QUERY, DEFAULT_SCOPES, buildAgentInstructions, buildConnectInstructions } from './agentKeys';

const PAGE_SIZE = 20;

/** Agents ask for keys by code; a key issued by hand stays for agents that cannot. */
export function AgentServiceAccounts({ linkCode }: { linkCode?: string | null } = {}) {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const [page, setPage] = useState(0);
  const [name, setName] = useState('');
  const [newScopes, setNewScopes] = useState<string[]>(DEFAULT_SCOPES);
  const [issued, setIssued] = useState<{ token: string; scopes: string[] } | null>(null);
  const [confirmRevokeId, setConfirmRevokeId] = useState<number | null>(null);
  // What was last copied: the connect text, the instructions or the key itself.
  const [copied, setCopied] = useState<'connect' | 'instructions' | 'key' | null>(null);
  const [manualOpen, setManualOpen] = useState(false);
  // Read once: whether a key is still live does not need to tick while the page is open.
  const [now] = useState(() => Date.now());
  const accounts = useQuery({
    queryKey: [AGENT_KEYS_QUERY, page],
    queryFn: () => adminAgentServiceAccountAPI.list(page * PAGE_SIZE, PAGE_SIZE),
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey: [AGENT_KEYS_QUERY] });
  const create = useMutation({
    meta: { failureHandled: true },
    mutationFn: () => adminAgentServiceAccountAPI.create(name.trim(), newScopes),
    onSuccess: ({ token, account }) => {
      setIssued({ token, scopes: account.scopes });
      setCopied(null);
      setName('');
      setNewScopes(DEFAULT_SCOPES);
      void refresh();
    },
  });
  const updateScopes = useMutation({
    meta: { failureHandled: true },
    mutationFn: ({ id, scopes }: { id: number; scopes: string[] }) => adminAgentServiceAccountAPI.updateScopes(id, scopes),
    onSuccess: () => void refresh(),
  });
  const revoke = useMutation({
    meta: { failureHandled: true },
    mutationFn: (id: number) => adminAgentServiceAccountAPI.revoke(id),
    onSuccess: () => {
      setConfirmRevokeId(null);
      void refresh();
    },
  });

  const available = accounts.data?.available_scopes ?? DEFAULT_SCOPES;
  const active = (account: AgentServiceAccount) =>
    !account.revoked_at && new Date(account.expires_at).getTime() > now;
  const date = (value: string) => new Intl.DateTimeFormat(i18n.language, { dateStyle: 'medium' }).format(new Date(value));
  const dateTime = (value: string) => new Intl.DateTimeFormat(i18n.language, { dateStyle: 'short', timeStyle: 'short' }).format(new Date(value));
  const instructions = issued ? buildAgentInstructions(window.location.origin, issued.scopes) : '';
  const copy = async (what: 'connect' | 'instructions' | 'key', text: string) => {
    try { await navigator.clipboard.writeText(text); setCopied(what); }
    catch { setCopied(null); }
  };
  const copyButton = (what: 'connect' | 'instructions' | 'key', text: string, label: string) =>
    <button type="button" onClick={() => void copy(what, text)}
      className="inline-flex items-center gap-1.5 rounded-lg border border-cyan-400/40 px-3 py-2 text-sm font-semibold text-cyan-200 transition hover:bg-cyan-500/10">
      {copied === what ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
      {copied === what ? t('adminAgent.keys.copied') : label}
    </button>;
  const totalPages = Math.ceil((accounts.data?.total ?? 0) / PAGE_SIZE);
  const toggle = (scopes: string[], scope: string, enabled: boolean) =>
    enabled ? [...scopes, scope] : scopes.filter((item) => item !== scope);

  return (
    <div className="space-y-4">
      <section className="flex flex-wrap items-start justify-between gap-3 rounded-2xl border border-white/10 bg-black/15 p-4 sm:p-5">
        <div className="flex min-w-0 items-start gap-3">
          <PlugZap className="mt-0.5 h-5 w-5 shrink-0 text-cyan-300" />
          <div>
            <h3 className="text-base font-semibold text-white">{t('adminAgent.connect.title')}</h3>
            <p className="mt-1 max-w-2xl text-sm leading-5 text-gray-400">{t('adminAgent.connect.description')}</p>
          </div>
        </div>
        {copyButton('connect', buildConnectInstructions(window.location.origin), t('adminAgent.connect.copyInstructions'))}
      </section>

      <AgentConnectRequests linkCode={linkCode} />

      <section className="rounded-2xl border border-white/10 bg-black/15">
        <button type="button" aria-expanded={manualOpen || !!issued} onClick={() => setManualOpen((open) => !open)}
          className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left sm:px-5">
          <span className="flex items-center gap-2 text-sm font-semibold text-gray-200">
            <KeyRound className="h-4 w-4 text-cyan-300" />{t('adminAgent.keys.manualTitle')}
          </span>
          <ChevronDown className={`h-4 w-4 shrink-0 text-gray-400 transition ${manualOpen || issued ? 'rotate-180' : ''}`} />
        </button>
        {(manualOpen || issued) && <div className="border-t border-white/10 p-4 sm:p-5">
        {issued ? <div className="space-y-3">
          <p className="text-sm font-semibold text-amber-100">{t('adminAgent.keys.tokenOnce')}</p>
          <label className="block max-w-2xl text-xs text-gray-400">{t('adminAgent.keys.token')}
            <textarea readOnly value={issued.token} rows={2} aria-label={t('adminAgent.keys.token')}
              onFocus={(event) => event.currentTarget.select()}
              className="mt-1 block w-full resize-none break-all rounded-lg border border-amber-300/25 bg-slate-950 p-2 font-mono text-sm text-white" />
          </label>
          <div className="max-w-3xl">
            <p className="text-xs text-gray-400">{t('adminAgent.keys.connect')}</p>
            <pre aria-label={t('adminAgent.keys.connect')}
              className="mt-1 max-h-56 overflow-auto whitespace-pre-wrap break-all rounded-lg border border-white/10 bg-slate-950 p-3 text-xs leading-5 text-gray-200">{instructions}</pre>
          </div>
          <p className="max-w-2xl text-xs text-gray-400">{t('adminAgent.keys.keySeparately')}</p>
          <div className="flex flex-wrap gap-2">
            {copyButton('instructions', instructions, t('adminAgent.keys.copyForAgent'))}
            {copyButton('key', issued.token, t('adminAgent.keys.copyKey'))}
            <button type="button" onClick={() => { setIssued(null); setManualOpen(false); void refresh(); }}
              className="rounded-lg bg-cyan-400 px-4 py-2 text-sm font-semibold text-slate-950 transition hover:bg-cyan-300">
              {t('adminAgent.keys.done')}
            </button>
          </div>
        </div> : <form className="space-y-3"
          onSubmit={(event) => { event.preventDefault(); if (name.trim() && !create.isPending) create.mutate(); }}>
          <p className="max-w-2xl text-sm leading-5 text-gray-400">{t('adminAgent.keys.description')}</p>
          <label className="block w-full max-w-sm text-sm text-gray-300">
            {t('adminAgent.keys.name')}
            <input value={name} maxLength={120} onChange={(event) => setName(event.target.value)}
              placeholder={t('adminAgent.keys.namePlaceholder')}
              className="mt-1 block w-full rounded-lg border border-white/15 bg-slate-950/70 px-3 py-2 text-sm text-white placeholder:text-gray-500 focus:border-cyan-400 focus:outline-none" />
          </label>
          <fieldset>
            <legend className="mb-1.5 text-sm text-gray-300">{t('adminAgent.keys.scopes')}</legend>
            <ScopeChecklist available={available} selected={newScopes}
              onToggle={(scope, enabled) => setNewScopes((current) => toggle(current, scope, enabled))} />
          </fieldset>
          <button type="submit" disabled={!name.trim() || create.isPending}
            className="inline-flex h-[38px] items-center rounded-lg bg-cyan-400 px-4 text-sm font-semibold text-slate-950 disabled:opacity-40">
            {create.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : t('adminAgent.keys.create')}
          </button>
          {create.isError && <p role="alert" className="text-sm text-red-300">{t('adminAgent.keys.createError')}</p>}
        </form>}
        </div>}
      </section>

      <section className="space-y-2" aria-label={t('adminAgent.keys.listTitle')}>
        <h3 className="text-sm font-semibold uppercase tracking-wide text-gray-400">{t('adminAgent.keys.listTitle')}</h3>
        {accounts.isLoading && <Loader2 className="h-4 w-4 animate-spin text-gray-400" />}
        {accounts.isError && <button type="button" onClick={() => void accounts.refetch()} className="text-sm text-red-300">
          {t('adminAgent.keys.listError')}
        </button>}
        {accounts.data && accounts.data.items.length === 0 && <p className="text-sm text-gray-500">{t('adminAgent.keys.empty')}</p>}
        {accounts.data?.items.map((account) => {
          const live = active(account);
          return <article key={account.id} className="space-y-2 rounded-xl border border-white/10 bg-white/[0.03] px-4 py-3 text-sm">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0">
                <span className="font-medium text-white">{account.name}</span>
                <span className="ml-2 text-xs text-gray-500">#{account.id}</span>
                <p className="mt-0.5 text-xs text-gray-400">
                  {t('adminAgent.keys.expires', { date: date(account.expires_at) })}
                  {' · '}
                  {account.last_used_at
                    ? t('adminAgent.keys.lastUsed', { date: dateTime(account.last_used_at) })
                    : t('adminAgent.keys.neverUsed')}
                </p>
              </div>
              {live ? confirmRevokeId === account.id ? <span className="flex items-center gap-2">
                <span className="text-xs text-amber-200">{t('adminAgent.keys.confirmRevoke')}</span>
                <button type="button" disabled={revoke.isPending} onClick={() => revoke.mutate(account.id)} className="text-xs font-semibold text-red-300 disabled:opacity-40">{t('adminAgent.keys.revoke')}</button>
                <button type="button" onClick={() => setConfirmRevokeId(null)} className="text-xs text-gray-300">{t('adminAgent.keys.cancel')}</button>
              </span> : <button type="button" onClick={() => setConfirmRevokeId(account.id)} className="text-xs text-red-300 hover:text-red-200">{t('adminAgent.keys.revoke')}</button>
                : <span className="rounded-full bg-white/5 px-2 py-0.5 text-xs text-gray-500">{t(account.revoked_at ? 'adminAgent.keys.revoked' : 'adminAgent.keys.expired')}</span>}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <ScopeChecklist available={available} selected={account.scopes}
                disabled={!live || (updateScopes.isPending && updateScopes.variables?.id === account.id)}
                onToggle={(scope, enabled) => updateScopes.mutate({ id: account.id, scopes: toggle(account.scopes, scope, enabled) })} />
              {live && account.scopes.length === 0 && <span className="text-xs text-amber-200">{t('adminAgent.keys.suspended')}</span>}
            </div>
          </article>;
        })}
        {(updateScopes.isError || revoke.isError) && <p role="alert" className="text-sm text-red-300">{t('adminAgent.keys.saveError')}</p>}
        <AdminPager page={page + 1} totalPages={totalPages} onPageChange={(value) => setPage(value - 1)}
          label={t('adminAgent.keys.listTitle')}
          previousLabel={t('adminAgent.previous')} nextLabel={t('adminAgent.next')} />
      </section>
    </div>
  );
}
