import { useTranslation } from 'react-i18next';

import { scopeKey } from './agentKeys';

/** Scope boxes shared by key issue, key edit and connect approval. */
export function ScopeChecklist({ available, selected, disabled, onToggle }: {
  available: string[];
  selected: string[];
  disabled?: boolean;
  onToggle: (scope: string, enabled: boolean) => void;
}) {
  const { t } = useTranslation();
  return <div className="flex flex-wrap gap-2">
    {available.map((scope) => {
      const checked = selected.includes(scope);
      return <label key={scope} title={t(`adminAgent.scopes.${scopeKey(scope)}.hint`, { defaultValue: scope })}
        className={`inline-flex cursor-pointer items-center gap-2 rounded-lg border px-2.5 py-1.5 text-xs transition ${
          checked ? 'border-cyan-400/50 bg-cyan-400/10 text-cyan-100' : 'border-white/10 bg-white/[0.03] text-gray-400 hover:text-gray-200'
        } ${disabled ? 'pointer-events-none opacity-50' : ''}`}>
        <input type="checkbox" className="h-3.5 w-3.5 accent-cyan-400" checked={checked} disabled={disabled}
          onChange={(event) => onToggle(scope, event.target.checked)} />
        {t(`adminAgent.scopes.${scopeKey(scope)}.label`, { defaultValue: scope })}
      </label>;
    })}
  </div>;
}
