import React from 'react';
import { useTranslation } from 'react-i18next';
import { Lightbulb, Moon, Sun } from 'lucide-react';
import { SegmentedToggle } from './SegmentedToggle';
import type { RodView } from '../hooks/useRodView';

/** Light / heat / angle controls for a rod preview; renders nothing when the material reacts to none of them. */
export const RodViewControls: React.FC<{ view: RodView; className?: string }> = ({ view, className = '' }) => {
  const { t } = useTranslation();
  if (!view.hasControls) return null;
  const { heatTempC } = view;

  return (
    <div className={`flex flex-wrap items-center gap-x-6 gap-y-3 text-xs text-gray-400 ${className}`}>
      {view.reactsToLight && (
        <div className="flex items-center gap-3">
          <span>{t('colorMaterial.view.light')}</span>
          <SegmentedToggle
            value={view.scene}
            onChange={view.setScene}
            options={[
              { value: 'studio', label: t('colorMaterial.view.studio'), icon: Lightbulb },
              { value: 'dark', label: t('colorMaterial.view.dark'), icon: Moon },
              { value: 'uv', label: t('colorMaterial.view.uv'), icon: Sun },
            ]}
            ariaLabel={t('colorMaterial.view.light')}
            showLabels
            labelClassName="hidden sm:inline"
          />
        </div>
      )}
      {view.isThermochromic && (
        <label
          className="flex items-center gap-3"
          title={heatTempC == null ? t('colorMaterial.view.heatHint') : t('colorMaterial.view.heatHintKnown', { temp: heatTempC })}
        >
          <span>{t('colorMaterial.view.heat')} {Math.round(view.heat * 100)}%</span>
          <input
            type="range"
            min={0}
            max={100}
            value={Math.round(view.heat * 100)}
            onChange={(event) => view.setHeat(Number(event.target.value) / 100)}
            className="w-40 accent-purple-500"
          />
          <span>{heatTempC == null ? t('colorMaterial.view.heatEnds') : t('colorMaterial.view.heatEndsAt', { temp: heatTempC })}</span>
        </label>
      )}
      {view.reactsToAngle && (
        <label className="flex items-center gap-3">
          <span>{t('colorMaterial.view.angle')}</span>
          <input
            type="range"
            min={-100}
            max={100}
            value={Math.round(view.lightAngle * 100)}
            onChange={(event) => view.setLightAngle(Number(event.target.value) / 100)}
            className="w-40 accent-purple-500"
          />
        </label>
      )}
    </div>
  );
};
