import { useTranslation } from 'react-i18next';
import { AlertTriangle, CheckCircle2, Radio } from 'lucide-react';
import type { GateState, MaterialSlot, UserSpool } from '../../api/client';
import type { Preset } from '../../types/api';
import { isUnidentifiedHHFilament } from '../../utils/hhGateState';
import { classifyFilamentColorGroup } from '../../utils/filamentColorGroups';
import {
  compareMaterialSlot,
  materialSlotLabel,
  materialSlotShortLabel,
  presentSlotTagObservation,
} from '../../utils/materialSlotComparison';
import { formatLastSeen, useNow } from '../../utils/deviceLink';
import { NozzleRequirementBadge } from '../NozzleRequirementBadge';
import { ShownName } from '../ShownName';
import { BlenderSpoolVisual } from '../materials/BlenderSpoolVisual';
import { filamentMulticolor, observedMulticolor } from '../../utils/spoolColors';

interface GateMapGridProps {
  /** "strip" is one line of small slots for a row of a list; "grid" says everything about each slot. */
  layout?: 'grid' | 'strip';
  spoolDisplay?: 'ring' | '3d';
  provider?: string;
  slots: MaterialSlot[];
  gates: GateState[];
  presets: Record<number, Pick<Preset, 'id' | 'name' | 'extruder_temp' | 'bed_temp'>>;
  spools: UserSpool[];
  nozzleHrc?: number | null;
  onGateClick: (gate: GateState | null, slot: MaterialSlot) => void;
  onLinkSpool?: (slot: MaterialSlot, uid: string, label: string) => void;
}

/** Dashed outline of an empty slot: there is no spool to draw. */
function EmptySlotOutline({ size = 52 }: { size?: number }) {
  const center = size / 2;
  return (
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} className="h-auto max-w-full">
      <circle cx={center} cy={center} r={size / 2 - 2} fill="none" stroke="rgba(255,255,255,0.07)" strokeWidth="1" strokeDasharray="3 3" />
      <circle cx={center} cy={center} r={size * 0.36} fill="none" stroke="rgba(255,255,255,0.04)" strokeWidth="7" strokeDasharray="3 3" />
      <circle cx={center} cy={center} r={size / 7} fill="rgba(255,255,255,0.02)" stroke="rgba(255,255,255,0.07)" strokeWidth="0.75" />
    </svg>
  );
}

function SpoolIcon({
  color,
  remainingPct,
  isEmpty,
  isUnknown,
  size = 56,
}: {
  color?: string | null;
  remainingPct?: number | null;
  isEmpty?: boolean;
  isUnknown?: boolean;
  size?: number;
}) {
  const center = size / 2;
  const outerR = size / 2 - 2;
  const filamentR = size * 0.36;
  const innerR = size / 7;
  const circumference = 2 * Math.PI * filamentR;
  const pct = remainingPct != null ? Math.max(0, Math.min(100, remainingPct)) : 100;
  const dashOffset = circumference * (1 - pct / 100);
  const fillColor = color || 'rgba(168, 85, 247, 0.5)';

  if (isEmpty) {
    return (
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} className="h-auto max-w-full">
        <circle cx={center} cy={center} r={outerR} fill="none" stroke="rgba(255,255,255,0.07)" strokeWidth="1" strokeDasharray="3 3" />
        <circle cx={center} cy={center} r={filamentR} fill="none" stroke="rgba(255,255,255,0.04)" strokeWidth="7" strokeDasharray="3 3" />
        <circle cx={center} cy={center} r={innerR} fill="rgba(255,255,255,0.02)" stroke="rgba(255,255,255,0.07)" strokeWidth="0.75" />
      </svg>
    );
  }

  return (
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} className="h-auto max-w-full drop-shadow">
      {/* Outer flange */}
      <circle cx={center} cy={center} r={outerR} fill="none" stroke="rgba(255,255,255,0.1)" strokeWidth="1.5" />
      {/* Filament track background */}
      <circle cx={center} cy={center} r={filamentR} fill="none" stroke="rgba(255,255,255,0.05)" strokeWidth="8" />
      {/* Filament remaining (colored arc) */}
      <circle
        cx={center} cy={center} r={filamentR}
        fill="none"
        stroke={fillColor}
        strokeWidth="8"
        strokeDasharray={circumference}
        strokeDashoffset={dashOffset}
        strokeLinecap="round"
        transform={`rotate(-90 ${center} ${center})`}
        opacity={0.9}
      />
      {/* Inner hub */}
      <circle cx={center} cy={center} r={innerR} fill="rgba(0,0,0,0.35)" stroke="rgba(255,255,255,0.1)" strokeWidth="0.75" />
      {/* Hub cross marks */}
      <line x1={center - innerR + 2} y1={center} x2={center + innerR - 2} y2={center} stroke="rgba(255,255,255,0.08)" strokeWidth="0.5" />
      <line x1={center} y1={center - innerR + 2} x2={center} y2={center + innerR - 2} stroke="rgba(255,255,255,0.08)" strokeWidth="0.5" />
      {isUnknown && (
        <text
          x={center}
          y={center + 1}
          dominantBaseline="middle"
          textAnchor="middle"
          fill="rgb(253 230 138)"
          fontSize={size * 0.32}
          fontWeight="700"
        >
          ?
        </text>
      )}
    </svg>
  );
}

const SLOT_SPOOL_SIZE = 52;
const STRIP_SPOOL_SIZE = 28;
const FALLBACK_SPOOL_COLOR = '#9333ea';

function FeedRouteIcon({ kind }: { kind: 'external' | 'bypass' | 'tool' }) {
  return <svg width="16" height="16" viewBox="0 0 24 24" fill="none"
    stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"
    aria-hidden="true" className="h-auto max-w-full">
    {kind === 'external' ? <>
      <circle cx="12" cy="9" r="6" /><circle cx="12" cy="9" r="2" />
      <path d="M7 13 5 21h14l-2-8M3 21h18" />
    </> : kind === 'tool' ? <>
      <rect x="6" y="3" width="12" height="9" rx="2" />
      <path d="M9 12v3l3 5 3-5v-3" />
      <path d="M9 7h6" />
    </> : <>
      <path d="M3 5h4a4 4 0 0 1 4 4v6a4 4 0 0 0 4 4h6M17 15l4 4-4 4M3 19h3" />
    </>}
  </svg>;
}

function observationLabel(
  slot: MaterialSlot,
  state: ReturnType<typeof compareMaterialSlot>['observationState'],
  material: string | null,
  t: (key: string) => string,
): string {
  if (slot.kind === 'bypass') {
    if (slot.observation?.active_feed === true) {
      if (state === 'loaded') return t('presetSlots.route.bypassSelectedLoaded');
      if (state === 'empty') return t('presetSlots.route.bypassSelectedEmpty');
      return t('presetSlots.route.bypassSelected');
    }
    if (slot.observation?.active_feed === false) {
      return t('presetSlots.route.bypassIdle');
    }
  }
  if (state === 'empty') return t('presetSlots.hhStatus.empty');
  if (state === 'buffer' || state === 'loaded') {
    return material ?? t('presetSlots.hhStatus.loaded');
  }
  if (state === 'unknown') return t('presetSlots.hhStatus.unknown');
  return t('presetSlots.observation.noData');
}

function observationTooltip(
  slot: MaterialSlot,
  state: ReturnType<typeof compareMaterialSlot>['observationState'],
  provider: string | undefined,
  t: (key: string) => string,
): string {
  if (slot.kind === 'bypass') return t('presetSlots.route.bypassTooltip');
  // Only a Happy Hare printer is named as such; any other speaks as "the printer".
  if (provider !== 'happy_hare') {
    if (state === 'empty') return t('presetSlots.observation.emptyTooltip');
    if (state === 'buffer' || state === 'loaded') return t('presetSlots.observation.loadedTooltip');
    if (state === 'unknown') return t('presetSlots.observation.unknownTooltip');
    return t('presetSlots.observation.noData');
  }
  if (state === 'empty') return t('presetSlots.hhStatus.emptyTooltip');
  if (state === 'buffer') return t('presetSlots.hhStatus.bufferTooltip');
  if (state === 'loaded') return t('presetSlots.hhStatus.spoolTooltip');
  if (state === 'unknown') return t('presetSlots.hhStatus.unknownTooltip');
  return t('presetSlots.observation.noData');
}

export function GateMapGrid({
  layout = 'grid',
  spoolDisplay = '3d',
  provider,
  slots,
  gates,
  presets,
  spools,
  nozzleHrc = null,
  onGateClick,
  onLinkSpool,
}: GateMapGridProps) {
  const { t, i18n } = useTranslation();
  const now = useNow();

  const gateMap = new Map<number, GateState>(gates.map((g) => [g.gate_index, g]));
  const spoolMap = new Map<number, UserSpool>(spools.map((s) => [s.id, s]));

  const sortedSlots = [...slots].sort(
    (left, right) => left.provider_index - right.provider_index || left.id - right.id,
  );
  const columnCount = Math.min(Math.max(sortedSlots.length, 1), 9);
  const lastRowCount = sortedSlots.length % columnCount;
  const centeredLastRowStart = lastRowCount > 0
    ? Math.floor((columnCount - lastRowCount) / 2) + 1
    : 1;

  const gapWidthRem = (columnCount - 1) * 0.375;
  const gridStyle = spoolDisplay === 'ring' ? {
    // At narrow widths, wrap the cards before their labels and rings disappear.
    maxWidth: `${columnCount * 7 + gapWidthRem}rem`,
    gridTemplateColumns: `repeat(auto-fit, minmax(min(100%, max(5.25rem, calc((100% - ${gapWidthRem}rem) / ${columnCount}))), 1fr))`,
  } : {
    gridTemplateColumns: `repeat(${columnCount}, minmax(0, 7rem))`,
  };

  return (
    <div className={layout === 'strip' ? 'min-w-0' : 'min-w-0 pb-1'}>
      <div
        className={layout === 'strip' ? 'flex min-w-0 flex-wrap gap-1.5' : 'mx-auto grid min-w-0 justify-center gap-1.5'}
        style={layout === 'strip' ? undefined : gridStyle}
      >
        {sortedSlots.map((slot, index) => {
        const slotLabel = materialSlotLabel(slot, provider, t);
        const routeKind = slot.kind === 'external' || slot.kind === 'bypass' ? slot.kind : null;
        const externalSlots = sortedSlots.filter((item) => item.kind === 'external');
        const displaySlotLabel = materialSlotShortLabel(slot, sortedSlots, provider, t);
        const gate = gateMap.get(slot.provider_index) ?? null;
        const desiredSpoolId = slot.assignment?.spool_id ?? gate?.spool_id ?? null;
        const spool = desiredSpoolId != null ? spoolMap.get(desiredSpoolId) ?? null : null;
        const comparison = compareMaterialSlot(slot, gate, spool);
        const preset = comparison.desiredPresetId != null
          ? presets[comparison.desiredPresetId]
          : null;

        const spoolColor = spool?.filament?.color_hex
          ? `#${spool.filament.color_hex.replace(/^#/, '')}`
          : null;
        const observedColor = comparison.observedColorHex
          ? `#${comparison.observedColorHex}`
          : null;
        // A spool of several colours shows each of them; a list that does not
        // start with the slot's own colour describes some other spool.
        const multiColors = slot.observation?.color_hexes;
        const observedColors = observedColor
          && multiColors && multiColors.length > 1
          && multiColors[0].toUpperCase() === comparison.observedColorHex?.toUpperCase()
          ? multiColors.map((color) => `#${color.toUpperCase()}`)
          : observedColor ? [observedColor] : [];
        const isUnidentified = isUnidentifiedHHFilament(gate);
        const displayColor = spoolColor
          ?? (comparison.observationState === 'loaded' ? observedColor : null)
          ?? (isUnidentified ? '#F59E0B' : null);
        const displayMulticolor = filamentMulticolor(spool?.filament?.visual_settings)
          ?? (!spoolColor && comparison.observationState === 'loaded' ? observedMulticolor(observedColors) : null);
        const displayMaterial = spool?.filament?.material_type
          ?? (comparison.observationState === 'loaded' ? comparison.observedMaterial : null);
        const hasContent = comparison.desiredPresetId != null || comparison.desiredSpoolId != null;
        const hasObservation = comparison.observationState !== 'none';
        const observedSpool = hasObservation && slot.observation?.spool_identity_known
          && slot.observation.spool_id != null ? spoolMap.get(slot.observation.spool_id) : null;
        // The name the printer itself gives the filament ("PLA Matte"). It sits
        // under the spool; an assigned spool's own name takes that place, and
        // the printer's name moves to the badge tooltip.
        const printerMaterialName = comparison.observationState === 'loaded'
          ? slot.observation?.material_name?.trim() || null
          : null;
        const hasConflict = comparison.conflict != null;
        const hasSourceConflict = slot.source_conflict?.code === 'sources_disagree';
        // An observation older than the freshness window stops describing the
        // hardware, but it is still the last thing the printer told us. Keeping
        // it visible and dated beats showing the slot as if nothing was known.
        const staleObservation = !hasObservation
          && slot.observation
          && (slot.observation.present === true || slot.observation.material != null)
          ? slot.observation
          : null;

        const tag = provider === 'bambu' && onLinkSpool ? presentSlotTagObservation(slot, now) : null;
        const linkUid = tag?.tag_match_status === 'unlinked' ? tag.tag_uid : null;
        const isEmpty = !hasContent && !isUnidentified && comparison.observationState !== 'loaded';
        const observationTitle = [
          spool?.filament && printerMaterialName ? `${printerMaterialName}.` : null,
          observedColors.length > 1 && comparison.observationState !== 'empty'
            ? t('presetSlots.observation.spoolColors', {
              colors: observedColors
                .map((color) => {
                  const group = classifyFilamentColorGroup(color);
                  return group ? t(`colorGroups.${group}`).toLocaleLowerCase() : color;
                })
                .join(', '),
            })
            : null,
          hasSourceConflict
            ? t('presetSlots.sourceConflict.slotIndicator')
            : hasConflict
              ? t(`presetSlots.observation.conflict.${comparison.conflict}`)
            : null,
          observationTooltip(slot, comparison.observationState, provider, t),
        ].filter(Boolean).join(' ');
        const slotMarker = routeKind ? <span className="inline-flex min-w-0 max-w-full items-center gap-0.5">
          <FeedRouteIcon kind={routeKind} />
          {routeKind === 'external' && externalSlots.length > 1
            && <span>{externalSlots.findIndex((item) => item.id === slot.id) + 1}</span>}
        </span> : slot.kind === 'tool' ? <span className="inline-flex min-w-0 max-w-full items-center gap-1">
          <FeedRouteIcon kind="tool" />
          <span className="truncate">{displaySlotLabel}</span>
        </span> : <span className="line-clamp-2 whitespace-normal break-words leading-tight @max-[5rem]:line-clamp-1">
          {displaySlotLabel}
        </span>;
        const spoolVisual = (size: number) => (
          <BlenderSpoolVisual
            color={displayColor || FALLBACK_SPOOL_COLOR}
            multicolor={displayMulticolor}
            pct={spool?.remaining_pct ?? slot.observation?.remaining_percent ?? 100}
            remainingWeightG={spool && spool.remaining_weight_g > 0 ? spool.remaining_weight_g : null}
            fullWeightG={spool?.initial_weight_g ?? null}
            unknownRemaining={isUnidentified}
            showMetrics={false}
            size={size}
          />
        );

        if (layout === 'strip') {
          const grams = spool?.remaining_weight_g ?? slot.observation?.remaining_grams ?? null;
          const needsLook = hasConflict || hasSourceConflict;
          return (
            <button
              key={slot.id}
              type="button"
              onClick={() => onGateClick(gate, slot)}
              aria-label={slotLabel}
              title={[
                slotLabel,
                isEmpty ? t('presetSlots.assignment.empty') : null,
                spool?.filament
                  ? [spool.filament.brand_name, spool.filament.name].filter(Boolean).join(' ')
                  : printerMaterialName,
                hasObservation ? observationTitle : null,
              ].filter(Boolean).join(' · ')}
              className={[
                'flex h-11 min-w-0 max-w-full items-center gap-1.5 rounded-lg border px-1.5 text-left transition',
                'hover:border-purple-500/50 hover:bg-purple-500/8 focus:outline-none focus:ring-2 focus:ring-purple-500/40',
                needsLook
                  ? 'border-amber-400/40 bg-amber-500/[0.04]'
                  : hasContent ? 'border-purple-500/25 bg-purple-500/[0.04]' : 'border-white/10 bg-white/[0.015]',
              ].join(' ')}
            >
              <span className="flex min-w-4 shrink-0 justify-center text-[11px] font-bold text-purple-100/80">
                {slotMarker}
              </span>
              <span className="shrink-0">
                {isEmpty ? <EmptySlotOutline size={STRIP_SPOOL_SIZE} /> : spoolVisual(STRIP_SPOOL_SIZE)}
              </span>
              {!isEmpty && (
                <span className="min-w-0 max-w-24 text-[10px] leading-tight">
                  <span className="block truncate font-medium text-gray-200">
                    {displayMaterial ?? preset?.name ?? t('presetSlots.assignment.unknownSpool')}
                  </span>
                  {grams != null && (
                    <span className="block whitespace-nowrap tabular-nums text-gray-300">
                      {grams.toFixed(0)}g{spool && <> &middot; {spool.remaining_pct.toFixed(0)}%</>}
                    </span>
                  )}
                </span>
              )}
              {needsLook && <AlertTriangle className="h-3 w-3 shrink-0 text-amber-300" />}
            </button>
          );
        }

        const startColumn = index === sortedSlots.length - lastRowCount && lastRowCount > 0
          ? { gridColumnStart: centeredLastRowStart }
          : undefined;
        const card = (
          <button
            key={slot.id}
            type="button"
            onClick={() => onGateClick(gate, slot)}
            title={slotLabel}
            aria-label={slotLabel}
            style={linkUid ? undefined : startColumn}
            className={[
              '@container group relative flex min-w-0 flex-col items-center gap-1 overflow-hidden rounded-xl border p-1.5 text-center transition',
              linkUid ? 'flex-1' : 'h-full',
              'hover:border-purple-500/50 hover:bg-purple-500/8 focus:outline-none focus:ring-2 focus:ring-purple-500/40',
              hasContent
                ? 'border-purple-500/25 bg-purple-500/[0.04]'
                : 'border-white/[0.06] bg-white/[0.015]',
            ].join(' ')}
          >
            <div className="flex min-h-5 w-full min-w-0 items-start justify-between gap-1">
              <span
                className={[
                  'flex min-h-5 min-w-0 max-w-full items-center justify-start rounded-[5px] px-1.5 text-left text-[11px] font-bold @max-[3rem]:px-0',
                  hasContent ? 'bg-purple-500/20 text-purple-200' : 'bg-white/10 text-purple-100/80',
                ].join(' ')}
              >
                {slotMarker}
              </span>
              {hasObservation ? (
                <span
                  aria-label={hasSourceConflict
                    ? t('presetSlots.sourceConflict.slotIndicator')
                    : undefined}
                  title={observationTitle}
                  className={[
                    'inline-flex min-h-5 min-w-0 max-w-full items-center justify-center gap-1 rounded-[5px] px-1.5 text-[9px]',
                    hasSourceConflict ? '@max-[5rem]:px-1' : '@max-[5rem]:hidden',
                    hasConflict || hasSourceConflict
                      ? 'bg-amber-500/[0.08] text-amber-200/80'
                      : 'bg-emerald-500/[0.08] text-emerald-200/80',
                  ].join(' ')}
                >
                  {hasConflict || hasSourceConflict
                    ? <AlertTriangle className="h-2.5 w-2.5 shrink-0" />
                    : <CheckCircle2 className="h-2.5 w-2.5 shrink-0" />}
                  {observedColors.length > 0 && comparison.observationState !== 'empty' && (
                    <span className="flex shrink-0 @max-[5rem]:hidden">
                      {observedColors.map((color, colorIndex) => (
                        <span
                          key={`${colorIndex}-${color}`}
                          data-slot-colour={color}
                          className={`h-2 w-2 shrink-0 rounded-full border border-white/20${colorIndex > 0 ? ' -ml-[3px]' : ''}`}
                          style={{ backgroundColor: color }}
                        />
                      ))}
                    </span>
                  )}
                  <span className="truncate @max-[5rem]:hidden">
                    {observationLabel(
                      slot,
                      comparison.observationState,
                      comparison.observedMaterial,
                      t,
                    )}
                  </span>
                </span>
              ) : displayMaterial ? (
                <span className="max-w-[7rem] truncate text-[9px] font-medium uppercase tracking-wide text-gray-400 @max-[5rem]:hidden">
                  {displayMaterial}
                </span>
              ) : <span aria-hidden="true" className="h-3 @max-[5rem]:hidden" />}
            </div>

            {spoolDisplay === 'ring' ? (
              <div className="w-14 max-w-full py-0.5">
                <SpoolIcon
                  color={displayColor}
                  remainingPct={spool?.remaining_pct ?? slot.observation?.remaining_percent}
                  isEmpty={isEmpty}
                  isUnknown={isUnidentified}
                />
              </div>
            ) : (
              <div className="flex max-w-full justify-center overflow-hidden py-0.5">
                {isEmpty ? <EmptySlotOutline size={SLOT_SPOOL_SIZE} /> : spoolVisual(SLOT_SPOOL_SIZE)}
              </div>
            )}

            {spool != null && spool.remaining_weight_g <= 0 && (
              <span
                className="max-w-full truncate text-[10px] leading-tight text-amber-200 @max-[5rem]:hidden"
                title={t('presetSlots.assignment.outByEstimateHint')}
              >
                {t('presetSlots.assignment.outByEstimate')}
              </span>
            )}

            {!hasContent && (isUnidentified || !displayMaterial) && (
              <span className="text-[10px] leading-tight text-purple-100/75 @max-[5rem]:hidden">
                {t(isUnidentified
                  ? 'presetSlots.assignment.unknownSpool'
                  : 'presetSlots.assignment.empty')}
              </span>
            )}

            {staleObservation && (
              <span className="max-w-full truncate text-[9px] leading-tight text-gray-500 @max-[5rem]:hidden">
                {t('presetSlots.observation.lastSeen', {
                  detail: staleObservation.material
                    ?? t('presetSlots.observation.lastSeenSpool'),
                  age: formatLastSeen(staleObservation.received_at, t, i18n.language, now),
                })}
              </span>
            )}

            {observedSpool && observedSpool.id !== desiredSpoolId && (
              <span className="max-w-full truncate text-[10px] text-emerald-200/80 @max-[5rem]:hidden">
                {t('presetSlots.happyHare.observedSpool', {
                  name: observedSpool.filament?.name ?? `#${observedSpool.id}`,
                })}
              </span>
            )}

            {slot.observation?.tag_uid && (
              <span
                title={slot.observation.tag_uid}
                className={[
                  'inline-flex max-w-full items-center gap-1 rounded px-1.5 py-0.5 text-[9px] @max-[5rem]:hidden',
                  slot.observation.tag_match_status === 'matched'
                    ? 'bg-emerald-500/10 text-emerald-200/80'
                    : 'bg-amber-500/10 text-amber-200/80',
                ].join(' ')}
              >
                <Radio className="h-2.5 w-2.5 shrink-0" />
                <span className="truncate">
                  {t(`spoolTags.observation.${slot.observation.tag_match_status ?? 'unlinked'}`)}
                  {' · '}
                  {slot.observation.tag_uid}
                </span>
              </span>
            )}

            {spool?.filament && (
              <p className="max-w-full truncate text-[10px] leading-tight text-gray-300 @max-[5rem]:hidden">
                {[spool.filament.brand_name, spool.filament.name].filter(Boolean).join(' ')}
              </p>
            )}

            {!spool?.filament && printerMaterialName && (
              <p className="max-w-full truncate text-[10px] leading-tight text-gray-300 @max-[5rem]:hidden">
                {printerMaterialName}
              </p>
            )}

            <span className="@max-[5rem]:hidden">
              <NozzleRequirementBadge
                requiredHrc={spool?.filament?.required_nozzle_hrc}
                configuredHrc={nozzleHrc}
                size="tight"
                compact
              />
            </span>

            {spool && (
              <span className="text-[10px] tabular-nums text-gray-300 @max-[5rem]:hidden">
                {spool.remaining_weight_g.toFixed(0)}g &middot; {spool.remaining_pct.toFixed(0)}%
              </span>
            )}

            {!spool && slot.observation?.remaining_grams != null && (
              <span className="text-[10px] tabular-nums text-cyan-200/75 @max-[5rem]:hidden">
                {slot.observation.remaining_grams.toFixed(0)}g
              </span>
            )}

            {preset && (
              <div className="w-full min-w-0 border-t border-white/5 pt-1 @max-[5rem]:hidden">
                <p className="truncate text-[10px] font-medium text-purple-300"><ShownName text={preset.name} compact /></p>
                <p className="text-[9px] tabular-nums text-gray-400">
                  {preset.extruder_temp}&deg;C / {preset.bed_temp}&deg;C
                </p>
              </div>
            )}

          </button>
        );
        if (!linkUid || !onLinkSpool) return card;
        return (
          <div key={slot.id} style={startColumn} className="flex min-w-0 flex-col items-stretch gap-1">
            {card}
            <button
              type="button"
              onClick={() => onLinkSpool(slot, linkUid, displaySlotLabel)}
              className="min-h-8 self-center rounded-md border border-violet-400/30 px-1.5 py-1 text-[10px] leading-tight text-violet-200 hover:bg-violet-500/15 focus-visible:ring-2 focus-visible:ring-violet-400"
            >
              {t('spoolTags.linkSlot')}
            </button>
          </div>
        );
        })}
      </div>
    </div>
  );
}
