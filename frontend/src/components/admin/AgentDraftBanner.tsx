import type { ReactNode } from 'react';
import { Bot, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';

/** Marks a form prefilled from an agent proposal; sending it accepts the proposal. */
export function AgentDraftBanner({ proposalId, onDismiss, children }: {
  proposalId: number;
  onDismiss: () => void;
  children?: ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <div className="flex items-start gap-2.5 rounded-xl border border-cyan-400/25 bg-cyan-400/[0.07] px-3 py-2.5 text-xs leading-5 text-cyan-100">
      <Bot className="mt-0.5 h-4 w-4 shrink-0 text-cyan-300" />
      <div className="min-w-0 flex-1">
        <p className="font-semibold">{t('adminAgent.proposals.draft.title', { id: proposalId })}</p>
        <p className="text-cyan-100/75">{t('adminAgent.proposals.draft.hint')}</p>
        {children}
      </div>
      <button
        type="button"
        onClick={onDismiss}
        title={t('adminAgent.proposals.draft.dismiss')}
        aria-label={t('adminAgent.proposals.draft.dismiss')}
        className="shrink-0 rounded-md p-1 text-cyan-200/70 transition hover:bg-white/10 hover:text-white"
      >
        <X className="h-3.5 w-3.5" />
      </button>
    </div>
  );
}
