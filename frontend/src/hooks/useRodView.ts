import { useMemo, useState } from 'react';
import type { FilamentVisualSettings } from '../types/api';
import { rodContextFor, STUDIO_RENDER_CONTEXT, type RodScene } from '../utils/rodRenderContext';

const LIGHT_REACTIVE_EFFECTS = ['luminescent', 'fluorescent', 'uv_reactive', 'photochromic'];
const ANGLE_REACTIVE_EFFECTS = ['pearlescent', 'color_shift'];

/**
 * Viewing conditions of a filament rod (light, heat, angle) and which of them the chosen
 * material actually reacts to. Only those are offered, so a plain colour shows no controls.
 */
export function useRodView(visualSettings: FilamentVisualSettings | null | undefined) {
  const [scene, setScene] = useState<RodScene>('studio');
  const [heat, setHeat] = useState(STUDIO_RENDER_CONTEXT.heat ?? 0.24);
  const [lightAngle, setLightAngle] = useState(0);

  const effects = visualSettings?.effects?.length
    ? visualSettings.effects
    : (visualSettings?.filler ? [visualSettings.filler] : []);
  const reactsToLight = effects.some((effect) => LIGHT_REACTIVE_EFFECTS.includes(effect));
  const reactsToAngle = effects.some((effect) => ANGLE_REACTIVE_EFFECTS.includes(effect));
  const isThermochromic = visualSettings?.color_type === 'thermochromic';
  const heatTempC = isThermochromic ? visualSettings?.thermochromic_temp_c ?? null : null;

  const context = useMemo(
    () => rodContextFor(reactsToLight ? scene : 'studio', heat, lightAngle),
    [reactsToLight, scene, heat, lightAngle],
  );

  return {
    context,
    scene, setScene,
    heat, setHeat,
    lightAngle, setLightAngle,
    reactsToLight, reactsToAngle, isThermochromic, heatTempC,
    hasControls: reactsToLight || reactsToAngle || isThermochromic,
  };
}

export type RodView = ReturnType<typeof useRodView>;
