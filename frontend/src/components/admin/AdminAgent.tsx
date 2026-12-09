import { useState } from 'react';
import { Bot, KeyRound, ScrollText } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { AgentAccessLog } from './AgentAccessLog';
import { AgentServiceAccounts } from './AgentServiceAccounts';

type AgentSection = 'keys' | 'log';

/** Keys an agent works with, what each may do, and what it has done. */
export function AdminAgent() {
  const { t } = useTranslation();
  const [section, setSection] = useState<AgentSection>('keys');
  const sections = [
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
          {sections.map(({ id, icon: Icon, label }) => (
            <button key={id} type="button" onClick={() => setSection(id)} aria-pressed={section === id}
              className={`flex min-w-0 flex-1 items-center justify-center gap-2 rounded-lg px-3 py-2 text-xs font-medium transition md:flex-none ${
                section === id ? 'bg-cyan-400 text-slate-950 shadow-lg shadow-cyan-950/20' : 'text-gray-300 hover:bg-white/10 hover:text-white'
              }`}>
              <Icon className="h-4 w-4 shrink-0" />
              <span className="truncate">{label}</span>
            </button>
          ))}
        </nav>
      </header>

      {section === 'keys' && <AgentServiceAccounts />}
      {section === 'log' && <AgentAccessLog />}
    </div>
  );
}
