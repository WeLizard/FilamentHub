import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Loader2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { adminAgentServiceAccountAPI } from '../../api/client';
import { AdminPager } from './AdminPager';
import { AGENT_KEYS_QUERY } from './agentKeys';

const PAGE_SIZE = 50;

function statusTone(code: number): string {
  if (code >= 500) return 'bg-red-500/15 text-red-200';
  if (code === 401 || code === 403) return 'bg-amber-400/15 text-amber-200';
  if (code >= 400) return 'bg-white/10 text-gray-300';
  return 'bg-emerald-400/15 text-emerald-200';
}

export function AgentAccessLog() {
  const { t, i18n } = useTranslation();
  const [accountId, setAccountId] = useState<number | undefined>();
  const [page, setPage] = useState(0);
  const keys = useQuery({
    queryKey: [AGENT_KEYS_QUERY, 'filter'],
    queryFn: () => adminAgentServiceAccountAPI.list(0, 100),
  });
  const log = useQuery({
    queryKey: ['agent-access-log', accountId, page],
    queryFn: () => adminAgentServiceAccountAPI.accessLog({ accountId, offset: page * PAGE_SIZE, size: PAGE_SIZE }),
  });
  const time = (value: string) => new Intl.DateTimeFormat(i18n.language, { dateStyle: 'short', timeStyle: 'medium' }).format(new Date(value));
  const totalPages = Math.ceil((log.data?.total ?? 0) / PAGE_SIZE);

  return (
    <section className="space-y-3" aria-label={t('adminAgent.log.title')}>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <p className="max-w-2xl text-sm leading-5 text-gray-400">{t('adminAgent.log.description')}</p>
        <label className="text-xs text-gray-400">
          {t('adminAgent.log.key')}
          <select value={accountId ?? ''} onChange={(event) => { setAccountId(event.target.value ? Number(event.target.value) : undefined); setPage(0); }}
            className="mt-1 block w-56 rounded-lg border border-white/15 bg-slate-950/70 px-2.5 py-1.5 text-sm text-white focus:border-cyan-400 focus:outline-none">
            <option value="">{t('adminAgent.log.allKeys')}</option>
            {keys.data?.items.map((account) => <option key={account.id} value={account.id}>{account.name} · #{account.id}</option>)}
          </select>
        </label>
      </div>

      {log.isLoading && <Loader2 className="h-4 w-4 animate-spin text-gray-400" />}
      {log.isError && <button type="button" onClick={() => void log.refetch()} className="text-sm text-red-300">{t('adminAgent.log.loadError')}</button>}
      {log.data && log.data.items.length === 0 && <p className="text-sm text-gray-500">{t('adminAgent.log.empty')}</p>}
      {log.data && log.data.items.length > 0 && <div className="overflow-x-auto rounded-xl border border-white/10">
        <table className="min-w-full text-left text-sm">
          <thead className="bg-white/[0.04] text-xs uppercase tracking-wide text-gray-400">
            <tr>
              <th className="px-3 py-2 font-medium">{t('adminAgent.log.time')}</th>
              <th className="px-3 py-2 font-medium">{t('adminAgent.log.key')}</th>
              <th className="px-3 py-2 font-medium">{t('adminAgent.log.request')}</th>
              <th className="px-3 py-2 font-medium">{t('adminAgent.log.object')}</th>
              <th className="px-3 py-2 font-medium">{t('adminAgent.log.result')}</th>
              <th className="px-3 py-2 text-right font-medium">{t('adminAgent.log.rows')}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-white/5">
            {log.data.items.map((entry) => <tr key={entry.id} className="text-gray-200">
              <td className="whitespace-nowrap px-3 py-2 text-xs text-gray-400">{time(entry.occurred_at)}</td>
              <td className="whitespace-nowrap px-3 py-2">{entry.account_name}</td>
              <td className="px-3 py-2 font-mono text-xs"><span className="mr-2 text-cyan-300">{entry.method}</span>{entry.route.replace(/^\/api\/v1/, '')}</td>
              <td className="whitespace-nowrap px-3 py-2 font-mono text-xs text-gray-400">{entry.object_ref ?? '—'}</td>
              <td className="px-3 py-2"><span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${statusTone(entry.status_code)}`}>{entry.status_code}</span></td>
              <td className="px-3 py-2 text-right text-xs text-gray-400">{entry.row_count ?? '—'}</td>
            </tr>)}
          </tbody>
        </table>
      </div>}
      <AdminPager page={page + 1} totalPages={totalPages} onPageChange={(value) => setPage(value - 1)}
        label={t('adminAgent.log.title')} previousLabel={t('adminAgent.previous')} nextLabel={t('adminAgent.next')} />
    </section>
  );
}
