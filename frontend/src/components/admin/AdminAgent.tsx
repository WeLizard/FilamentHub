import { useState } from 'react';
import { Bot, Inbox, KeyRound, ScrollText } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { AgentAccessLog } from './AgentAccessLog';
import { AgentProposals } from './AgentProposals';
import type { AgentDraft } from './agentDrafts';
import { AgentServiceAccounts } from './AgentServiceAccounts';

type AgentSection = 'proposals' | 'keys' | 'log';

/** What the agent proposes, the keys it works with, and what it has done. */
export function AdminAgent({ onOpenDraft, pendingCount = 0, connectCode = null }: {
  onOpenDraft: (draft: AgentDraft) => void;
  pendingCount?: number;
  /** Code from the link an agent sent: opens the keys with its request marked. */
  connectCode?: string | null;
}) {
  const { t } = useTranslation();
  const [section, setSection] = useState<AgentSection>(connectCode ? 'keys' : 'proposals');
  const sections = [
    { id: 'proposals' as const, icon: Inbox, label: t('adminAgent.sections.proposals'), count: pendingCount },
    { id: 'keys' as const, icon: KeyRound, label: t('adminAgent.sections.keys') },
    { id: 'log' as const, icon: ScrollText, label: t('adminAgent.sections.log') },
  ];

  return (
    <div className="space-y-5">
      <header className="flex flex-col justify-between gap-4 md:flex-row md:items-end">
        <div>
          <div className="mb-2 flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.18em] text-cyan-300">
            <Bot className="h-4 w-4" />
            {t('adminAgent.eyebrow')}
          </div>
          <h2 className="text-2xl font-bold text-white">{t('adminAgent.title')}</h2>
          <p className="mt-1 max-w-2xl text-sm leading-6 text-gray-400">{t('adminAgent.description')}</p>
        </div>
        <nav className="flex w-full gap-1 rounded-xl border border-white/10 bg-black/15 p-1 md:w-auto" aria-label={t('adminAgent.title')}>
          {sections.map(({ id, icon: Icon, label, ...rest }) => (
            <button key={id} type="button" onClick={() => setSection(id)} aria-pressed={section === id}
              className={`flex min-w-0 flex-1 items-center justify-center gap-1.5 rounded-lg px-2 py-2 sm:gap-2 sm:px-3 text-xs font-medium transition md:flex-none ${
                section === id ? 'bg-cyan-400 text-slate-950 shadow-lg shadow-cyan-950/20' : 'text-gray-300 hover:bg-white/10 hover:text-white'
              }`}>
              <Icon className="hidden h-4 w-4 shrink-0 sm:block" />
              <span className="min-w-0 text-center leading-tight sm:truncate">{label}</span>
              {'count' in rest && (rest.count ?? 0) > 0 && (
                <span className={`rounded-full px-1.5 py-0.5 text-[10px] font-bold ${section === id ? 'bg-slate-950/20 text-slate-950' : 'bg-cyan-400 text-slate-950'}`}>{rest.count}</span>
              )}
            </button>
          ))}
        </nav>
      </header>

      {section === 'proposals' && <AgentProposals onOpenDraft={onOpenDraft} />}
      {section === 'keys' && <AgentServiceAccounts linkCode={connectCode} />}
      {section === 'log' && <AgentAccessLog />}
    </div>
  );
}
