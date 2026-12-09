import type { BlenderRenderOptions } from './blenderAssetsLoader';

export type RodRenderContext = NonNullable<BlenderRenderOptions['context']>;

/** The v3 artwork's default light: plain studio, thermochromic slightly warm. */
export const STUDIO_RENDER_CONTEXT: RodRenderContext = { heat: 0.24, uv: 0, dark: 0, lightAngle: 0 };

export type RodScene = 'studio' | 'dark' | 'uv';

/** The viewing conditions of the artwork for a scene, as the v3 reference page sets them. */
export function rodContextFor(scene: RodScene, heat = STUDIO_RENDER_CONTEXT.heat ?? 0.24, lightAngle = 0): RodRenderContext {
  return {
    heat,
    uv: scene === 'uv' ? 1 : 0,
    dark: scene === 'dark' ? 1 : scene === 'uv' ? 0.3 : 0,
    lightAngle,
  };
}

/** The neutral Blender renders are dim: at 1 a pure red comes out near (138, 22, 23). 2 brings colours close to the hex. */
export const ROD_EXPOSURE = 2;
