import { useTranslation } from 'react-i18next';
import { AlertTriangle, CheckCircle2, Clock, Loader2, RefreshCw, ShieldAlert } from 'lucide-react';
import type { OrcaPermissionState } from './batchSetup';

interface PermissionStateCardProps {
  state: OrcaPermissionState;
  busy?: boolean;
  onContinue: () => void;
  onManualFallback?: () => void;
  compact?: boolean;
}

/**
 * Displays honest OrcaSlicer host-permission states without losing form input
 * or hiding real host denials.
 */
export function PermissionStateCard({
  state,
  busy = false,
  onContinue,
  onManualFallback,
  compact = false,
}: PermissionStateCardProps) {
  const { t } = useTranslation();

  if (state.status === 'idle') return null;

  if (state.status === 'pending') {
    return (
      <div
        role="status"
        className={`rounded-lg border border-purple-400/30 bg-purple-500/10 text-purple-100 ${compact ? 'p-2.5 text-xs' : 'p-3 text-sm'}`}
      >
        <div className="flex items-start gap-2">
          <Loader2 className="mt-0.5 h-4 w-4 shrink-0 animate-spin text-purple-300" />
          <div className="min-w-0 space-y-1">
            <p className="font-medium">{t('printerSetup.permission.pendingTitle')}</p>
            <p className="text-xs text-purple-200/80">{t('printerSetup.permission.pendingHint')}</p>
          </div>
        </div>
      </div>
    );
  }

  if (state.status === 'granted') {
    return (
      <div
        role="status"
        className={`rounded-lg border border-emerald-400/30 bg-emerald-500/10 text-emerald-100 ${compact ? 'p-2.5 text-xs' : 'p-3 text-sm'}`}
      >
        <div className="flex items-center gap-2">
          <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
          <span className="font-medium">{t('printerSetup.permission.grantedTitle')}</span>
        </div>
      </div>
    );
  }

  const isDenied = state.status === 'denied';
  const isExpired = state.status === 'expired';
  const Icon = isDenied ? ShieldAlert : isExpired ? Clock : AlertTriangle;
  const toneClass = isDenied
    ? 'border-amber-400/40 bg-amber-500/10 text-amber-100'
    : 'border-white/20 bg-white/5 text-gray-100';

  const titleKey = isDenied
    ? 'printerSetup.permission.deniedTitle'
    : isExpired
      ? 'printerSetup.permission.expiredTitle'
      : 'printerSetup.permission.cancelledTitle';

  const hintKey = isDenied
    ? 'printerSetup.permission.deniedHint'
    : isExpired
      ? 'printerSetup.permission.expiredHint'
      : 'printerSetup.permission.cancelledHint';

  return (
    <div
      role={isDenied ? 'alert' : 'status'}
      className={`space-y-2 rounded-lg border ${toneClass} ${compact ? 'p-2.5 text-xs' : 'p-3 text-sm'}`}
    >
      <div className="flex items-start gap-2">
        <Icon className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" />
        <div className="min-w-0 space-y-1">
          <p className="font-medium">{t(titleKey)}</p>
          <p className="text-xs text-gray-300">{t(hintKey)}</p>
        </div>
      </div>
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          disabled={busy}
          onClick={onContinue}
          className="inline-flex items-center gap-1.5 rounded-lg bg-purple-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-purple-500 disabled:opacity-40"
        >
          <RefreshCw className="h-3.5 w-3.5" />
          {t('printerSetup.permission.continueAction')}
        </button>
        {onManualFallback && (
          <button
            type="button"
            disabled={busy}
            onClick={onManualFallback}
            className="rounded-lg border border-white/20 px-3 py-1.5 text-xs text-gray-200 hover:bg-white/10 disabled:opacity-40"
          >
            {t('printerSetup.permission.manualAction')}
          </button>
        )}
      </div>
    </div>
  );
}
