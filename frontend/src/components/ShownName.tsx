import { Languages } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { useShownText } from '../hooks/useShownText';

interface ShownNameProps {
  text: string | null | undefined;
  /** Hide the marker where space is tight; the original stays in the tooltip. */
  compact?: boolean;
}

/**
 * A stored name as this reader should see it. A replaced word gets a small
 * marker; the author's original name is in its tooltip.
 */
export function ShownName({ text, compact = false }: ShownNameProps) {
  const { t } = useTranslation();
  const shownText = useShownText();
  const { shown, original, replaced } = shownText(text);
  if (!replaced) return <>{shown}</>;
  const hint = t('wordSubstitutes.originalName', { name: original });
  return (
    <span title={hint}>
      {shown}
      {!compact && (
        <Languages
          aria-label={hint}
          className="ml-1 inline-block h-3 w-3 align-baseline opacity-60"
        />
      )}
    </span>
  );
}
