/** Поле плотности (г/см³). Пустое поле остаётся пустым: типичная плотность
 *  материала видна только подсказкой и в каталог не записывается.
 *  `locked` — для обычного юзера на известном материале плотность нельзя править;
 *  производитель (`locked=false`) знает свою реальную плотность и правит. */

import { useTranslation } from 'react-i18next';

import type { TypicalMaterialValues } from '../api/client';
import { InfoHint } from './InfoHint';

interface DensityFieldProps {
  value: number | '';
  onChange: (value: number | '') => void;
  locked?: boolean;
  label?: string;
  typical?: TypicalMaterialValues | null;
}

export function DensityField({ value, onChange, locked = false, label, typical }: DensityFieldProps) {
  const { t } = useTranslation();
  const hint = typical?.density != null
    ? t('createFilament.densityTypical', {
      value: typical.density,
      group: typical.density_group ?? typical.material_type,
    })
    : undefined;
  return (
    <div>
      <label className="block text-gray-300 mb-2 text-sm font-medium">{label ?? t('createFilament.densityLabel')} <InfoHint text={t('paramHints.density')} /></label>
      <input
        aria-label={label ?? t('createFilament.densityLabel')}
        type="number"
        value={value}
        onChange={(e) => onChange(e.target.value === '' ? '' : Number(e.target.value))}
        disabled={locked}
        min={0.1}
        max={25}
        step="0.01"
        className={`w-full px-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all ${locked ? 'opacity-60 cursor-not-allowed' : ''}`}
        placeholder={hint}
      />
      {locked && <p className="text-gray-500 text-xs mt-1">{t('createFilament.densityLockedHint')}</p>}
    </div>
  );
}
