import type { FilamentAdditive, FilamentVisualSettings } from '../types/api';

export interface BlenderRenderOptions {
  kind: 'spool' | 'rod';
  colorHex?: string | null;
  remainingWeightG?: number | null;
  fullWeightG?: number | null;
  pct?: number | null;
  additives?: Array<Pick<FilamentAdditive, 'code' | 'content_percent' | 'content_basis'>> | null;
  visualSettings?: FilamentVisualSettings | null;
  context?: {
    heat?: number;
    uv?: number;
    dark?: number;
    lightAngle?: number;
  };
  /** Scales the lit colour term; 1 is the package's own brightness. */
  exposure?: number;
  resolutionScale?: number;
  forceFallback?: boolean;
}

export interface FHBlenderAssetsAPI {
  configure: (manifest: unknown, assetBase?: string) => void;
  render: (element: HTMLElement, options: BlenderRenderOptions) => Promise<{ state: string; reason?: string; fill?: number }>;
  cacheInfo: () => { images: number; pixels: number; renders: number };
}

declare global {
  interface Window {
    FHBlenderAssets?: FHBlenderAssetsAPI;
    FHMaterialEngine?: unknown;
    FHMaterialProfiles?: unknown;
  }
}

/** Hash of the scripts and the manifest, set by vite.config.ts; tests run without it. */
declare const __MATERIAL_ASSETS_VERSION__: string | undefined;

const BASE_PATH = '/assets/materials/';
const VERSION = typeof __MATERIAL_ASSETS_VERSION__ === 'string' ? `?v=${__MATERIAL_ASSETS_VERSION__}` : '';
let loaderPromise: Promise<FHBlenderAssetsAPI | null> | null = null;

export function canUseBlenderAssets(): boolean {
  if (typeof window === 'undefined' || typeof document === 'undefined') return false;
  if (typeof navigator !== 'undefined' && /jsdom/i.test(navigator.userAgent)) return false;
  try {
    const canvas = document.createElement('canvas');
    return Boolean(canvas && typeof canvas.getContext === 'function' && canvas.getContext('2d'));
  } catch {
    return false;
  }
}

function loadScript(src: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const existing = document.querySelector<HTMLScriptElement>(`script[data-fh-blender="${src}"]`);
    if (existing) {
      if (existing.dataset.loaded === '1') {
        resolve();
        return;
      }
      existing.addEventListener('load', () => resolve(), { once: true });
      existing.addEventListener('error', () => reject(new Error(`failed to load ${src}`)), { once: true });
      return;
    }
    const script = document.createElement('script');
    script.src = src;
    script.async = false;
    script.dataset.fhBlender = src;
    script.addEventListener('load', () => {
      script.dataset.loaded = '1';
      resolve();
    }, { once: true });
    script.addEventListener('error', () => reject(new Error(`failed to load ${src}`)), { once: true });
    document.head.appendChild(script);
  });
}

/**
 * Lazily loads the Blender v3 Canvas 2D material scripts and manifest once.
 * Returns null in non-browser/jsdom environments or on asset failure so callers
 * cleanly keep their original SVG fallback.
 */
export function loadBlenderAssets(): Promise<FHBlenderAssetsAPI | null> {
  if (!canUseBlenderAssets()) return Promise.resolve(null);
  if (loaderPromise) return loaderPromise;

  loaderPromise = (async () => {
    try {
      await loadScript(`${BASE_PATH}material-profiles.js${VERSION}`);
      await loadScript(`${BASE_PATH}material-engine.js${VERSION}`);
      await loadScript(`${BASE_PATH}renderer.js${VERSION}`);
      const response = await fetch(`${BASE_PATH}manifest.json${VERSION}`, { cache: 'force-cache' });
      if (!response.ok) throw new Error(`manifest HTTP ${response.status}`);
      const manifest = await response.json();
      if (!window.FHBlenderAssets) throw new Error('FHBlenderAssets missing');
      window.FHBlenderAssets.configure(manifest, BASE_PATH);
      return window.FHBlenderAssets;
    } catch {
      loaderPromise = null;
      return null;
    }
  })();

  return loaderPromise;
}
