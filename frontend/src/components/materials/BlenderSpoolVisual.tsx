import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { canUseBlenderAssets, loadBlenderAssets } from '../../utils/blenderAssetsLoader';
import type { SpoolMulticolor } from '../../utils/spoolColors';
import { SpoolIcon } from '../icons/SpoolIcon';

export interface BlenderSpoolVisualProps {
  color: string;
  /** Every colour of a spool that has several; `color` alone otherwise. */
  multicolor?: SpoolMulticolor | null;
  pct: number | null;
  remainingWeightG?: number | null;
  fullWeightG?: number | null;
  unknownRemaining?: boolean;
  /** Width of the spool itself in CSS px; the baked picture is cropped to it. */
  size?: number;
  showMetrics?: boolean;
  className?: string;
}

/**
 * Where the spool sits inside the baked square frame, as fractions of the frame.
 * The frames carry transparent margins (and the spool is a little left of centre),
 * so the picture is cropped to the spool instead of being scaled up and left to overflow.
 */
const ART = { x: 0.138, y: 0.135, w: 0.685, h: 0.729 } as const;
/** Width of the spool in a full-resolution baked frame, in px: picks the render resolution. */
const FULL_RES_SPOOL_PX = 350;
/** The neutral renders are dim; this brings the colour close to the real spool. */
const SPOOL_EXPOSURE = 1.7;
/**
 * Pauses before drawing again after a frame failed to load (a dropped request,
 * a server restart): the flat icon stands in meanwhile, and stays if all fail.
 */
const RETRY_DELAYS_MS = [2000, 6000];
const RETRYABLE_REASONS = new Set(['asset_unavailable', 'canvas_unavailable', 'render_failed']);

/**
 * Absolute box of the whole baked frame, placed so that the spool fills the art box.
 * In fractions of that box, so a slot narrower than the spool shrinks it instead of cutting it.
 */
const FRAME_STYLE = {
  position: 'absolute',
  width: `${100 / ART.w}%`,
  height: `${100 / ART.h}%`,
  left: `${(-100 * ART.x) / ART.w}%`,
  top: `${(-100 * ART.y) / ART.h}%`,
  maxWidth: 'none',
  pointerEvents: 'none',
} as const;

function renderScaleFor(size: number) {
  const dpr = typeof window === 'undefined' ? 1 : Math.min(window.devicePixelRatio || 1, 2);
  const wanted = Math.min(1, (size * dpr) / FULL_RES_SPOOL_PX);
  return Math.max(0.25, Math.ceil(wanted * 4) / 4);
}

/**
 * Blender v3 baked 3D spool visual for spool cards and printer feed slots, with lazy
 * loading, neutral unknown-remaining ghost state, and byte-faithful SpoolIcon SVG fallback.
 */
export function BlenderSpoolVisual({
  color,
  multicolor = null,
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
  const [visible, setVisible] = useState(() => (
    typeof window !== 'undefined' && typeof IntersectionObserver === 'undefined'
  ));
  const [unknownImgFailed, setUnknownImgFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [renderPhase, setRenderPhase] = useState<'loading' | 'ready' | 'fallback'>(() =>
    canUseBlenderAssets() ? 'loading' : 'fallback',
  );

  const isUnknown = unknownRemaining || (remainingWeightG == null && pct == null);
  const safePct = pct != null && Number.isFinite(pct) ? Math.max(0, Math.min(100, pct)) : 0;
  const artBox = { width: '100%', aspectRatio: `${ART.w} / ${ART.h}` };
  const multicolorKey = multicolor ? JSON.stringify(multicolor) : null;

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
    if (!el || !visible || isUnknown || !canUseBlenderAssets()) {
      return;
    }
    let cancelled = false;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    const fallBack = (retryable: boolean) => {
      setRenderPhase('fallback');
      const delay = retryable ? RETRY_DELAYS_MS[attempt] : undefined;
      if (delay !== undefined) retryTimer = setTimeout(() => setAttempt(attempt + 1), delay);
    };
    void loadBlenderAssets().then(async (api) => {
      if (cancelled) return;
      if (!api || !hostRef.current) {
        // The scripts did not load; the loader tries them again next time.
        fallBack(!api);
        return;
      }
      const result = await api.render(hostRef.current, {
        kind: 'spool',
        colorHex: color,
        visualSettings: multicolorKey ? JSON.parse(multicolorKey) as SpoolMulticolor : undefined,
        remainingWeightG: remainingWeightG ?? undefined,
        fullWeightG: fullWeightG ?? undefined,
        pct: remainingWeightG == null ? safePct : undefined,
        exposure: SPOOL_EXPOSURE,
        resolutionScale: renderScaleFor(size),
      });
      if (!cancelled) {
        const canvas = hostRef.current?.querySelector<HTMLCanvasElement>('canvas[data-baked-canvas]');
        if (canvas) {
          canvas.style.inset = 'auto';
          Object.assign(canvas.style, FRAME_STYLE);
        }
        if (result.state === 'ready') setRenderPhase('ready');
        else if (result.state !== 'superseded') fallBack(RETRYABLE_REASONS.has(result.reason ?? ''));
      }
    });
    return () => {
      cancelled = true;
      clearTimeout(retryTimer);
    };
  }, [visible, isUnknown, color, multicolorKey, remainingWeightG, fullWeightG, safePct, size, attempt]);

  if (isUnknown) {
    return (
      <div
        className={`relative flex flex-col items-center select-none ${className}`}
        style={{ width: size, maxWidth: '100%' }}
        data-render-state="unknown_remaining"
      >
        <div className="relative" style={artBox}>
          {!unknownImgFailed && (
            <img
              src="/assets/materials/assets/spool/f100-white.webp"
              alt=""
              aria-hidden="true"
              style={{ ...FRAME_STYLE, opacity: 0.18, filter: 'grayscale(1) brightness(1.4)' }}
              onError={() => setUnknownImgFailed(true)}
            />
          )}
          <span
            aria-label={t('common.unknown', { defaultValue: '?' })}
            className="pointer-events-none absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 font-semibold leading-none"
            style={{
              fontSize: Math.max(24, Math.round(size * 0.4)),
              color: '#e5ddf0',
              textShadow: '0 2px 8px #171225, 0 0 2px #171225',
            }}
          >
            ?
          </span>
        </div>
      </div>
    );
  }

  const ready = renderPhase === 'ready';
  const showFallback = renderPhase === 'fallback';
  const hasMass = remainingWeightG != null && Number.isFinite(remainingWeightG);

  return (
    <div className={`relative flex flex-col items-center select-none ${className}`} style={{ width: size, maxWidth: '100%' }}>
      <div
        ref={hostRef}
        className="fh-blender-art relative flex items-center justify-center"
        style={artBox}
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
      </div>
      {showMetrics && ready && (
        <div className="mt-1.5 flex items-center gap-1.5 whitespace-nowrap rounded-full bg-black/45 px-2.5 py-0.5 text-[11px] font-semibold leading-tight text-white ring-1 ring-white/10">
          {hasMass && (
            <>
              <span>{Math.round(remainingWeightG)} {t('common.unitGram')}</span>
              <span aria-hidden="true" className="h-2.5 w-px bg-white/25" />
            </>
          )}
          <span className="text-purple-200">{Math.round(safePct)}%</span>
        </div>
      )}
    </div>
  );
}
