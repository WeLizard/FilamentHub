import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { canUseBlenderAssets, loadBlenderAssets } from '../../utils/blenderAssetsLoader';
import { SpoolIcon } from '../icons/SpoolIcon';

export interface BlenderSpoolVisualProps {
  color: string;
  pct: number | null;
  remainingWeightG?: number | null;
  fullWeightG?: number | null;
  unknownRemaining?: boolean;
  size?: number;
  showMetrics?: boolean;
  className?: string;
}

/**
 * Blender v3 baked 3D spool visual for physical spool cards, with lazy loading,
 * neutral unknown-remaining ghost state, and byte-faithful SpoolIcon SVG fallback.
 * Never used inside flat MMU feed slots.
 */
export function BlenderSpoolVisual({
  color,
  pct,
  remainingWeightG,
  fullWeightG,
  unknownRemaining = false,
  size = 112,
  showMetrics = true,
  className = '',
}: BlenderSpoolVisualProps) {
  const { t } = useTranslation();
  const hostRef = useRef<HTMLDivElement | null>(null);
  const [visible, setVisible] = useState(false);
  const [unknownImgFailed, setUnknownImgFailed] = useState(false);
  const [renderPhase, setRenderPhase] = useState<'loading' | 'ready' | 'fallback'>(() =>
    canUseBlenderAssets() ? 'loading' : 'fallback',
  );

  const isUnknown = unknownRemaining || (remainingWeightG == null && pct == null);
  const safePct = pct != null && Number.isFinite(pct) ? Math.max(0, Math.min(100, pct)) : 0;

  useEffect(() => {
    const el = hostRef.current;
    if (!el || visible) return;
    if (typeof IntersectionObserver === 'undefined') {
      setVisible(true);
      return;
    }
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
    if (!el || !visible || isUnknown || !canUseBlenderAssets()) {
      return;
    }
    let cancelled = false;
    void loadBlenderAssets().then(async (api) => {
      if (cancelled) return;
      if (!api || !hostRef.current) {
        setRenderPhase('fallback');
        return;
      }
      const result = await api.render(hostRef.current, {
        kind: 'spool',
        colorHex: color,
        remainingWeightG: remainingWeightG ?? undefined,
        fullWeightG: fullWeightG ?? undefined,
        pct: remainingWeightG == null ? safePct : undefined,
        resolutionScale: size <= 128 ? 0.5 : 0.75,
      });
      if (!cancelled) {
        const canvas = hostRef.current?.querySelector<HTMLCanvasElement>('canvas[data-baked-canvas]');
        if (canvas) {
          canvas.style.position = 'absolute';
          canvas.style.inset = '0';
          canvas.style.width = '100%';
          canvas.style.height = '100%';
          canvas.style.objectFit = 'contain';
          canvas.style.transform = 'scale(1.22)';
          canvas.style.pointerEvents = 'none';
        }
        setRenderPhase(result.state === 'ready' ? 'ready' : 'fallback');
      }
    });
    return () => { cancelled = true; };
  }, [visible, isUnknown, color, remainingWeightG, fullWeightG, safePct, size]);

  if (isUnknown) {
    return (
      <div
        className={`relative flex flex-col items-center justify-center select-none ${className}`}
        style={{ width: size, minHeight: size }}
        data-render-state="unknown_remaining"
      >
        <span
          className="relative flex items-center justify-center"
          style={{ width: size, height: size }}
        >
          {!unknownImgFailed && (
            <img
              src="/assets/materials/assets/spool/f100-white.webp"
              alt=""
              aria-hidden="true"
              className="h-full w-full object-contain"
              style={{ opacity: 0.18, filter: 'grayscale(1) brightness(1.4)' }}
              onError={() => setUnknownImgFailed(true)}
            />
          )}
          <span
            aria-label={t('common.unknown', { defaultValue: '?' })}
            className="pointer-events-none absolute left-1/2 top-[48%] -translate-x-1/2 -translate-y-1/2 font-semibold leading-none"
            style={{
              fontSize: Math.max(28, Math.round(size * 0.4)),
              color: '#e5ddf0',
              textShadow: '0 2px 8px #171225, 0 0 2px #171225',
            }}
          >
            ?
          </span>
        </span>
      </div>
    );
  }

  const ready = renderPhase === 'ready';
  const showFallback = renderPhase === 'fallback';

  return (
    <div
      className={`relative flex flex-col items-center justify-center select-none ${className}`}
      style={{ width: size }}
    >
      <div
        ref={hostRef}
        className="fh-blender-art relative flex items-center justify-center"
        style={{ width: size, height: size }}
      >
        {renderPhase === 'loading' && (
          <div
            aria-hidden="true"
            className="h-[82%] w-[82%] animate-pulse rounded-full border border-purple-200/15 bg-white/[0.06]"
          />
        )}
        <div
          data-fallback=""
          className={`flex h-full w-full items-center justify-center transition-opacity duration-150 ${showFallback ? 'opacity-100' : 'pointer-events-none absolute inset-0 opacity-0'}`}
        >
          <SpoolIcon
            pct={safePct}
            color={color}
            remainingWeightG={remainingWeightG ?? undefined}
            showMetrics={showMetrics && showFallback}
            size={size}
            viewBox="8 12 78 72"
          />
        </div>
        {showMetrics && ready && (
          <div className="pointer-events-none absolute inset-x-0 bottom-0.5 z-10 flex items-center justify-center gap-1">
            {remainingWeightG != null && Number.isFinite(remainingWeightG) && (
              <span className="rounded-md bg-black/85 px-1.5 py-0.5 text-[11px] font-bold leading-tight text-white shadow-md ring-1 ring-white/15">
                {Math.round(remainingWeightG)} {t('common.unitGram')}
              </span>
            )}
            <span className="rounded-md bg-black/85 px-1.5 py-0.5 text-[11px] font-bold leading-tight text-purple-200 shadow-md ring-1 ring-white/15">
              {Math.round(safePct)}%
            </span>
          </div>
        )}
      </div>
    </div>
  );
}
