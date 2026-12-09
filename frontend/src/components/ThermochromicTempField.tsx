import React from 'react';
import { useTranslation } from 'react-i18next';
import { parseThermochromicTemp } from '../utils/thermochromicTemp';

interface ThermochromicTempFieldProps {
  value: number | null;
  onChange: (value: number | null) => void;
}

/** Optional colour-change temperature of a thermochromic filament, as the manufacturer states it. */
export const ThermochromicTempField: React.FC<ThermochromicTempFieldProps> = ({ value, onChange }) => {
  const { t } = useTranslation();
  // Text being typed; null when the field shows the stored value.
  const [draft, setDraft] = React.useState<string | null>(null);

  return (
    <label
      className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/10 bg-black/10 px-3 py-2 text-sm font-medium text-gray-200"
      title={t('colorMaterial.thermochromicTempHint')}
    >
      <span>{t('colorMaterial.thermochromicTemp')}</span>
      <input
        type="text"
        inputMode="numeric"
        value={draft ?? (value == null ? '' : String(value))}
        placeholder="—"
        onChange={(event) => {
          setDraft(event.target.value);
          onChange(parseThermochromicTemp(event.target.value));
        }}
        onBlur={() => setDraft(null)}
        className="w-24 rounded-lg border border-white/15 bg-white/10 px-2 py-1 text-right text-sm text-white placeholder:text-gray-500 focus:border-purple-400 focus:outline-none"
      />
    </label>
  );
};
