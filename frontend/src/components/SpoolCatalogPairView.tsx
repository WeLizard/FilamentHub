import { useTranslation } from 'react-i18next';
import { ArrowRight } from 'lucide-react';

import type { SpoolCatalogPair } from '../api/client';
import { normalizeColorHex } from '../utils/colorHex';
import { catalogFilamentName, colorWord, joinName } from '../utils/spoolCatalogNames';

export function CatalogSwatch({ hex }: { hex: string | null }) {
  const color = normalizeColorHex(hex);
  return (
    <span
      aria-hidden
      className={`h-5 w-5 shrink-0 rounded-full border ${color ? 'border-white/20' : 'border-dashed border-white/30'}`}
      style={color ? { backgroundColor: color } : undefined}
    />
  );
}

/** A person's spools on the left, a catalogue filament on the right. */
export function SpoolCatalogPairView({ pair, caption }: { pair: SpoolCatalogPair; caption?: string }) {
  const { t } = useTranslation();
  const colorName = colorWord(pair.color_name);
  const title = pair.names.join(', ') || joinName([pair.material, colorName]) || pair.vendor;
  const said = title?.toLowerCase() ?? '';
  const details = [
    pair.vendor,
    pair.material,
    colorName && !said.includes(colorName.toLowerCase()) ? colorName : null,
    pair.spool_ids.length > 1
      ? t('profilePage.spoolCatalogOffers.spools', { count: pair.spool_ids.length })
      : null,
  ].filter(Boolean).join(' · ');
  return (
    <>
      <CatalogSwatch hex={pair.color_hex} />
      <span className="min-w-0 flex-1">
        <span className="line-clamp-3 text-sm text-white [overflow-wrap:anywhere]">{title}</span>
        <span className="block text-xs text-slate-400 [overflow-wrap:anywhere]">{details}</span>
      </span>
      <ArrowRight aria-hidden className="h-4 w-4 shrink-0 text-slate-400" />
      <CatalogSwatch hex={pair.filament.color_hex} />
      <span className="min-w-0 flex-1 text-sm text-slate-200 [overflow-wrap:anywhere]">
        {catalogFilamentName(pair.filament)}
        {caption && <span className="block text-xs text-slate-400">{caption}</span>}
      </span>
    </>
  );
}
