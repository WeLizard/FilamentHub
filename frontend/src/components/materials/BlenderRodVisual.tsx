import type { ReactNode } from 'react';
import { useEffect, useRef, useState } from 'react';
import type { FilamentAdditive, FilamentVisualSettings } from '../../types/api';
import { canUseBlenderAssets, loadBlenderAssets } from '../../utils/blenderAssetsLoader';
import type { BlenderRenderOptions } from '../../utils/blenderAssetsLoader';
import { ROD_EXPOSURE, STUDIO_RENDER_CONTEXT } from '../../utils/rodRenderContext';

export interface BlenderRodVisualProps {
  colorHex?: string | null;
  visualSettings?: FilamentVisualSettings | null;
  additives?: Array<Pick<FilamentAdditive, 'code' | 'content_percent' | 'content_basis'>> | null;
  /** Viewing conditions (heat, UV, darkness, light angle); studio light when omitted. */
  context?: BlenderRenderOptions['context'];
  /** Drawn only while the original SVG stands in for the artwork. */
  fallbackOverlay?: ReactNode;
  width: number;
  height: number;
  className?: string;
  children: ReactNode;
}

/**
 * Wraps the existing SVG FilamentPreview with lazy Blender v3 Canvas 2D rod
 * rendering (CF/GF relief, silk/glossy/matte/satin, glow/fluorescent halo,
 * transparency, gradients, coextrusion). Keeps children as [data-fallback].
 */
export function BlenderRodVisual({
  colorHex,
  visualSettings,
  additives,
  context = STUDIO_RENDER_CONTEXT,
  fallbackOverlay,
  width,
  height,
  className = '',
  children,
}: BlenderRodVisualProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const [visible, setVisible] = useState(() => (
    typeof window !== 'undefined' && typeof IntersectionObserver === 'undefined'
  ));
  const [renderPhase, setRenderPhase] = useState<'loading' | 'ready' | 'fallback'>(() =>
    canUseBlenderAssets() ? 'loading' : 'fallback',
  );

  const settingsKey = JSON.stringify({
    colorHex: colorHex ?? null,
    visualSettings: visualSettings ?? null,
    additives: additives ?? null,
    context,
  });

  useEffect(() => {
    const el = hostRef.current;
    if (!el || visible) return;
    if (typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setVisible(true);
          observer.disconnect();
        }
      },
      { rootMargin: '120px' },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [visible]);

  useEffect(() => {
    const el = hostRef.current;
    if (!el || !visible || !canUseBlenderAssets()) return;
    const renderSettings = JSON.parse(settingsKey) as {
      colorHex?: string | null;
      visualSettings?: FilamentVisualSettings | null;
      additives?: BlenderRodVisualProps['additives'];
      context: BlenderRenderOptions['context'];
    };
    let cancelled = false;
    void loadBlenderAssets().then(async (api) => {
      if (cancelled) return;
      if (!api || !hostRef.current) {
        setRenderPhase('fallback');
        return;
      }
      const result = await api.render(hostRef.current, {
        kind: 'rod',
        colorHex: renderSettings.colorHex,
        visualSettings: renderSettings.visualSettings,
        additives: renderSettings.additives,
        context: renderSettings.context,
        exposure: ROD_EXPOSURE,
        resolutionScale: width <= 100 ? 0.5 : 0.75,
      });
      if (!cancelled) {
        const canvas = hostRef.current?.querySelector<HTMLCanvasElement>('canvas[data-baked-canvas]');
        if (canvas) {
          canvas.style.position = 'absolute';
          canvas.style.inset = '0';
          canvas.style.width = '100%';
          canvas.style.height = '100%';
          canvas.style.objectFit = 'contain';
          canvas.style.pointerEvents = 'none';
        }
        setRenderPhase(result.state === 'ready' ? 'ready' : 'fallback');
      }
    });
    return () => { cancelled = true; };
  }, [visible, settingsKey, width]);

  const showFallback = renderPhase === 'fallback';

  return (
    <div
      ref={hostRef}
      className={`fh-blender-art relative inline-flex items-center justify-center ${className}`}
      style={{ width, height }}
    >
      {renderPhase === 'loading' && (
        <div
          aria-hidden="true"
          className="h-[68%] w-[88%] animate-pulse rounded-full bg-white/[0.06]"
        />
      )}
      <div
        data-fallback=""
        className={`inline-flex items-center justify-center transition-opacity duration-150 ${showFallback ? 'opacity-100' : 'pointer-events-none absolute inset-0 opacity-0'}`}
      >
        {children}
      </div>
      {showFallback && fallbackOverlay}
    </div>
  );
}
