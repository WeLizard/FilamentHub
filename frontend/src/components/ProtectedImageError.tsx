import { useTranslation } from 'react-i18next';

export function ProtectedImageError({ onRetry }: { onRetry: () => void }) {
  const { t } = useTranslation();
  return (
    <span className="inline-flex max-w-full flex-wrap items-center gap-2 rounded-lg border border-white/10 bg-black/20 p-3 text-sm">
      <span role="status">{t('protectedImage.error')}</span>
      <button type="button" onClick={onRetry} className="rounded-lg border border-white/20 px-3 py-2 hover:bg-white/10 focus:outline-none focus:ring-2 focus:ring-purple-500">
        {t('protectedImage.retry')}
      </button>
    </span>
  );
}
