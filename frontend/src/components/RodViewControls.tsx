import React from 'react';
import { useTranslation } from 'react-i18next';
import { Lightbulb, Moon, Sun } from 'lucide-react';
import { SegmentedToggle } from './SegmentedToggle';
import type { RodView } from '../hooks/useRodView';

/** Heat slider of a thermochromic sample: the temperature scale runs from 0 °C to the colour-change temperature. */
export const RodHeatSlider: React.FC<{ view: RodView; className?: string }> = ({ view, className = '' }) => {
  const { t } = useTranslation();
  const { heatTempC } = view;
  if (!view.isThermochromic) return null;
  const reading = heatTempC == null ? `${Math.round(view.heat * 100)}%` : `${Math.round(view.heat * heatTempC)} °C`;

  return (
    <label
      className={`flex w-44 flex-col gap-1 text-xs text-gray-400 ${className}`}
      title={heatTempC == null ? t('colorMaterial.view.heatHint') : t('colorMaterial.view.heatHintKnown', { temp: heatTempC })}
    >
      <span className="text-center">{t('colorMaterial.view.heat')} {reading}</span>
      <input
        type="range"
        min={0}
        max={100}
        value={Math.round(view.heat * 100)}
        onChange={(event) => view.setHeat(Number(event.target.value) / 100)}
        className="w-full accent-purple-500"
      />
      {heatTempC != null && (
        <span className="flex justify-between">
          <span>0 °C</span>
          <span>{heatTempC} °C</span>
        </span>
      )}
    </label>
  );
};

/**
 * Light and angle controls for a rod preview. The heat slider is part of the row unless the page
 * places it under the rod itself (`withHeat={false}`); renders nothing when nothing is left to show.
 */
export const RodViewControls: React.FC<{ view: RodView; withHeat?: boolean; className?: string }> = ({
  view,
  withHeat = true,
  className = '',
}) => {
  const { t } = useTranslation();
  const showHeat = withHeat && view.isThermochromic;
  if (!view.reactsToLight && !view.reactsToAngle && !showHeat) return null;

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
      {showHeat && <RodHeatSlider view={view} />}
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
