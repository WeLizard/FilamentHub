import { useTranslation } from 'react-i18next';
import { AlertTriangle, CheckCircle2, Radio } from 'lucide-react';
import type { GateState, MaterialSlot, UserSpool } from '../../api/client';
import type { Preset } from '../../types/api';
import { isUnidentifiedHHFilament } from '../../utils/hhGateState';
import { compareMaterialSlot, presentSlotTagObservation } from '../../utils/materialSlotComparison';
import { formatLastSeen, useNow } from '../../utils/deviceLink';
import { NozzleRequirementBadge } from '../NozzleRequirementBadge';

interface GateMapGridProps {
  provider?: string;
  slots: MaterialSlot[];
  gates: GateState[];
  presets: Record<number, Pick<Preset, 'id' | 'name' | 'extruder_temp' | 'bed_temp'>>;
  spools: UserSpool[];
  nozzleHrc?: number | null;
  onGateClick: (gate: GateState | null, slot: MaterialSlot) => void;
  onLinkSpool?: (slot: MaterialSlot, uid: string, label: string) => void;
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
  t: (key: string) => string,
): string {
  if (slot.kind === 'bypass') return t('presetSlots.route.bypassTooltip');
  if (state === 'empty') return t('presetSlots.hhStatus.emptyTooltip');
  if (state === 'buffer') return t('presetSlots.hhStatus.bufferTooltip');
  if (state === 'loaded') return t('presetSlots.hhStatus.spoolTooltip');
  if (state === 'unknown') return t('presetSlots.hhStatus.unknownTooltip');
  return t('presetSlots.observation.noData');
}

export function GateMapGrid({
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

  return (
    <div className="min-w-0 pb-1">
      <div
        className="grid min-w-0 justify-center gap-1.5"
        style={{
          gridTemplateColumns: `repeat(${columnCount}, minmax(0, 7rem))`,
        }}
      >
        {sortedSlots.map((slot, index) => {
        const slotLabel = slot.kind === 'bypass'
          ? t('presetSlots.route.bypass')
          : slot.kind === 'external' && (!slot.label || /^External spool(?: \d+)?$/.test(slot.label))
            ? t('presetSlots.route.external')
            : slot.label ?? String(slot.provider_index);
        const routeKind = slot.kind === 'external' || slot.kind === 'bypass' ? slot.kind : null;
        const externalSlots = sortedSlots.filter((item) => item.kind === 'external');
        const displaySlotLabel = provider === 'bambu' && slot.kind === 'slot'
          && /^AMS\s+\d+\s*[·-]\s*\d+$/.test(slotLabel)
          ? String(sortedSlots.filter((item) => item.kind === 'slot').findIndex((item) => item.id === slot.id) + 1)
          : slotLabel;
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
        const isUnidentified = isUnidentifiedHHFilament(gate);
        const displayColor = spoolColor
          ?? (comparison.observationState === 'loaded' ? observedColor : null)
          ?? (isUnidentified ? '#F59E0B' : null);
        const displayMaterial = spool?.filament?.material_type
          ?? (comparison.observationState === 'loaded' ? comparison.observedMaterial : null);
        const hasContent = comparison.desiredPresetId != null || comparison.desiredSpoolId != null;
        const hasObservation = comparison.observationState !== 'none';
        const observedSpool = hasObservation && slot.observation?.spool_identity_known
          && slot.observation.spool_id != null ? spoolMap.get(slot.observation.spool_id) : null;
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
                {routeKind ? <span className="inline-flex min-w-0 max-w-full items-center gap-0.5">
                  <FeedRouteIcon kind={routeKind} />
                  {routeKind === 'external' && externalSlots.length > 1
                    && <span>{externalSlots.findIndex((item) => item.id === slot.id) + 1}</span>}
                </span> : slot.kind === 'tool' ? <span className="inline-flex min-w-0 max-w-full items-center gap-1">
                  <FeedRouteIcon kind="tool" />
                  <span className="truncate">{displaySlotLabel}</span>
                </span> : <span className="line-clamp-2 whitespace-normal break-words leading-tight @max-[5rem]:line-clamp-1">
                  {displaySlotLabel}
                </span>}
              </span>
              {hasObservation ? (
                <span
                  aria-label={hasSourceConflict
                    ? t('presetSlots.sourceConflict.slotIndicator')
                    : undefined}
                  title={[
                    hasSourceConflict
                      ? t('presetSlots.sourceConflict.slotIndicator')
                      : hasConflict
                        ? t(`presetSlots.observation.conflict.${comparison.conflict}`)
                      : null,
                    observationTooltip(slot, comparison.observationState, t),
                  ].filter(Boolean).join(' ')}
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
                  {observedColor && comparison.observationState !== 'empty' && (
                    <span
                      className="h-2 w-2 shrink-0 rounded-full border border-white/20 @max-[5rem]:hidden"
                      style={{ backgroundColor: observedColor }}
                    />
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

            <div className="w-14 max-w-full py-0.5">
              <SpoolIcon
                color={displayColor}
                remainingPct={spool?.remaining_pct ?? slot.observation?.remaining_percent}
                isEmpty={
                  !hasContent
                  && !isUnidentified
                  && comparison.observationState !== 'loaded'
                }
                isUnknown={isUnidentified}
              />
            </div>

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
                <p className="truncate text-[10px] font-medium text-purple-300">{preset.name}</p>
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
