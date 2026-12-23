import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ArrowLeft, Check, Loader2, Plus, Search, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { filamentsAPI, type UserSpool } from '../api/client';
import { useDebounce } from '../hooks/useDebounce';
import type { Filament, Preset } from '../types/api';
import { rankSpoolMaterials } from '../utils/spoolMaterialSearch';
import { BlenderSpoolVisual } from './materials/BlenderSpoolVisual';
import { filamentMulticolor } from '../utils/spoolColors';
import { ShownName } from './ShownName';

interface SpoolMaterialPickerProps {
  selected?: Filament;
  shelfSpools: readonly UserSpool[];
  presetMaterials: readonly Filament[];
  /** Unlinked Orca draft presets (filament_id == null) that can be turned into catalog materials. */
  draftPresetsWithoutMaterial?: readonly Preset[];
  onResolveDraftPreset?: (preset: Preset) => void;
  onSelect: (material: Filament | null) => void;
  onCreate: () => void;
  /** What to search for first, e.g. the brand and material a tag names. */
  initialSearch?: string;
  /** Live remaining percentage for the 3D spool preview on step 2. */
  previewRemainingPct?: number;
}

const MAX_SHELF_SUGGESTIONS = 8;
const DEFAULT_MATERIAL_PILLS = ['PLA', 'PETG', 'ABS', 'ASA', 'TPU'];

function normalizeHex(hex: string | null | undefined): string {
  if (!hex) return '#8B5CF6';
  return hex.startsWith('#') ? hex : `#${hex}`;
}

export function SpoolMaterialPicker({
  selected,
  shelfSpools,
  presetMaterials,
  draftPresetsWithoutMaterial = [],
  onResolveDraftPreset,
  onSelect,
  onCreate,
  initialSearch = '',
  previewRemainingPct = 100,
}: SpoolMaterialPickerProps) {
  const { t, i18n } = useTranslation();
  const [input, setInput] = useState(initialSearch);
  const [materialFilter, setMaterialFilter] = useState<string>('ALL');
  const search = useDebounce(input.trim());

  const shelfIds = useMemo(
    () => [
      ...new Set(
        shelfSpools
          .filter((spool) => spool.state === 'shelf' || spool.state === 'active')
          .sort(
            (left, right) =>
              right.updated_at.localeCompare(left.updated_at) || right.id - left.id,
          )
          .map((spool) => spool.filament_id)
          .filter((id): id is number => typeof id === 'number'),
      ),
    ],
    [shelfSpools],
  );
  const shelfIdSet = useMemo(() => new Set(shelfIds), [shelfIds]);
  const suggestedShelfIds = shelfIds.slice(0, MAX_SHELF_SUGGESTIONS);

  const shelf = useQuery({
    queryKey: ['spool-material-suggestions', suggestedShelfIds],
    queryFn: async () => {
      const results = await Promise.allSettled(
        suggestedShelfIds.map((id) => filamentsAPI.get(id)),
      );
      return results.flatMap((result) =>
        result.status === 'fulfilled' ? [result.value] : [],
      );
    },
    enabled: !selected && suggestedShelfIds.length > 0,
    staleTime: 60_000,
  });

  // The material buttons narrow the catalogue on the server: narrowing only the
  // loaded page showed "no matches" for PLA while the first page was all ABS.
  const materialBase = materialFilter === 'ALL' ? undefined : materialFilter;
  const catalog = useQuery({
    queryKey: ['spool-material-search', search, materialBase ?? null],
    queryFn: ({ signal }) =>
      filamentsAPI.list(
        {
          active_only: true,
          page: 1,
          size: 40,
          search: search || undefined,
          search_mode: 'identity',
          material_base: materialBase,
        },
        { signal },
      ),
    enabled: !selected,
    staleTime: 30_000,
  });

  const pending =
    input.trim() !== search || catalog.isLoading || (!search && shelf.isLoading);

  const rankedMatches = useMemo(() => {
    if (pending) return [];
    return rankSpoolMaterials(
      search,
      shelfIds,
      shelf.data ?? [],
      presetMaterials,
      catalog.data?.items ?? [],
    );
  }, [
    pending,
    presetMaterials,
    search,
    shelfIds,
    shelf.data,
    catalog.data?.items,
  ]);

  const materialPills = useMemo(() => {
    const found = new Set<string>(DEFAULT_MATERIAL_PILLS);
    if (materialFilter !== 'ALL') found.add(materialFilter);
    rankedMatches.forEach(({ item }) => {
      const mat = (item.base_material_type || item.material_type || '').trim().toUpperCase();
      if (mat && mat.length <= 12) found.add(mat);
    });
    return Array.from(found).slice(0, 7);
  }, [rankedMatches, materialFilter]);

  const filteredMatches = useMemo(() => {
    if (materialFilter === 'ALL') return rankedMatches;
    return rankedMatches.filter(({ item }) => {
      const base = (item.base_material_type || item.material_type || '').toUpperCase();
      return base === materialFilter || base.startsWith(materialFilter);
    });
  }, [rankedMatches, materialFilter]);

  if (selected) {
    const colorHex = normalizeHex(selected.color_hex);
    const diameter =
      selected.diameter != null
        ? `${selected.diameter.toLocaleString(i18n.resolvedLanguage ?? i18n.language)} ${t('labelStudio.mm')}`
        : null;
    return (
      <div className="space-y-3">
        <button
          type="button"
          onClick={() => onSelect(null)}
          className="inline-flex items-center gap-1.5 text-xs font-medium text-purple-300 transition hover:text-white"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          <span>{t('profilePage.spoolAddModal.catalogChange')}</span>
        </button>

        <div className="flex items-center gap-4 rounded-2xl border border-white/15 bg-white/[0.04] p-4">
          <div className="shrink-0">
            <BlenderSpoolVisual
              color={colorHex}
              multicolor={filamentMulticolor(selected.visual_settings)}
              pct={previewRemainingPct}
              size={56}
              showMetrics={false}
            />
          </div>
          <div className="min-w-0 flex-1">
            <h4 className="truncate text-base font-bold text-white">
              <ShownName text={selected.name} />
            </h4>
            <p className="mt-0.5 truncate text-xs text-purple-200/80">
              {[selected.brand_name, selected.line_name, selected.color_name, diameter]
                .filter(Boolean)
                .join(' · ')}
            </p>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              {selected.material_type && (
                <span className="inline-flex items-center rounded-md border border-white/15 bg-white/[0.06] px-2 py-0.5 text-[11px] font-semibold text-white">
                  {selected.material_type}
                </span>
              )}
              {selected.color_hex && (
                <span className="inline-flex items-center gap-1.5 text-[11px] text-purple-200/75">
                  <span
                    className="h-3.5 w-3.5 rounded border border-white/25"
                    style={{ backgroundColor: colorHex }}
                  />
                  <span>{colorHex.toUpperCase()}</span>
                </span>
              )}
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-3.5">
      {/* Single-border search input */}
      <div className="relative">
        <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-purple-200/60" />
        <input
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder={t('profilePage.spoolAddModal.catalogPlaceholder')}
          aria-label={t('profilePage.spoolAddModal.catalogLabel')}
          className="w-full rounded-xl border border-white/15 bg-[#12151e] py-2.5 pl-10 pr-9 text-sm text-white placeholder-purple-200/55 outline-none transition focus:border-purple-400"
        />
        {input && (
          <button
            type="button"
            onClick={() => setInput('')}
            aria-label={t('profilePage.spoolAddModal.catalogClear')}
            className="absolute right-3 top-1/2 -translate-y-1/2 text-purple-200/60 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        )}
      </div>

      {/* Material filter pills */}
      <div className="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          onClick={() => setMaterialFilter('ALL')}
          className={`rounded-lg px-2.5 py-1 text-xs font-medium transition ${
            materialFilter === 'ALL'
              ? 'bg-purple-600 text-white'
              : 'border border-white/12 bg-white/[0.04] text-purple-100/80 hover:bg-white/10 hover:text-white'
          }`}
        >
          {t('profilePage.spoolAddModal.catalogAll')}
        </button>
        {materialPills.map((mat) => (
          <button
            key={mat}
            type="button"
            onClick={() => setMaterialFilter(mat)}
            className={`rounded-lg px-2.5 py-1 text-xs font-medium transition ${
              materialFilter === mat
                ? 'bg-purple-600 text-white'
                : 'border border-white/12 bg-white/[0.04] text-purple-100/80 hover:bg-white/10 hover:text-white'
            }`}
          >
            {mat}
          </button>
        ))}
      </div>

      {/* Section subtitle */}
      <div className="flex items-center justify-between gap-2 text-xs">
        <span className="font-semibold text-white">
          {t('profilePage.spoolAddModal.catalogHeading')}
        </span>
        <span className="text-purple-200/70">
          {t('profilePage.spoolAddModal.selectThenWeight')}
        </span>
      </div>

      {/* 2-column visual material card grid */}
      <div className="max-h-[300px] overflow-y-auto pr-1">
        {pending ? (
          <div className="flex items-center justify-center gap-2 py-10 text-xs text-purple-200/75">
            <Loader2 className="h-4 w-4 animate-spin text-purple-400" />
            <span>{t('profilePage.spoolAddModal.catalogSearching')}</span>
          </div>
        ) : catalog.isError ? (
          <div className="rounded-xl border border-amber-400/25 bg-amber-500/10 p-4 text-center text-xs text-amber-200">
            {t('profilePage.spoolAddModal.catalogUnavailable')}
          </div>
        ) : filteredMatches.length === 0 ? (
          <div className="rounded-xl border border-dashed border-white/15 bg-white/[0.02] p-6 text-center">
            <p className="text-xs text-purple-100/80">
              {t('profilePage.spoolAddModal.catalogNoMatches')}
            </p>
            <button
              type="button"
              onClick={onCreate}
              className="mt-3 inline-flex items-center gap-1.5 rounded-xl bg-purple-600 px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-purple-500"
            >
              <Plus className="h-3.5 w-3.5" />
              <span>{t('profilePage.spoolAddModal.catalogCreate')}</span>
            </button>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            {filteredMatches.map(({ item, origin, similar }) => {
              const colorHex = normalizeHex(item.color_hex);
              const alreadyOnShelf = shelfIdSet.has(item.id);
              const diameterText =
                item.diameter != null
                  ? `${item.diameter.toLocaleString(i18n.resolvedLanguage ?? i18n.language)} ${t('labelStudio.mm')}`
                  : null;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => onSelect(item)}
                  className="group flex flex-col justify-between gap-3 rounded-xl border border-white/12 bg-white/[0.04] p-3.5 text-left transition hover:border-purple-400/50 hover:bg-purple-500/10"
                >
                  <div className="flex items-start gap-3">
                    <span
                      aria-hidden="true"
                      className="h-9 w-9 shrink-0 rounded-xl border border-white/20 shadow-inner"
                      style={{ backgroundColor: colorHex }}
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-start justify-between gap-2">
                        <p className="truncate text-sm font-semibold text-white">
                          <ShownName text={item.name} />
                        </p>
                        {item.material_type && (
                          <span className="shrink-0 rounded-md border border-white/15 bg-white/[0.06] px-1.5 py-0.5 text-[10px] font-semibold text-purple-100">
                            {item.material_type}
                          </span>
                        )}
                      </div>
                      <p className="mt-0.5 truncate text-xs text-purple-200/75">
                        {[item.brand_name, item.color_name, diameterText]
                          .filter(Boolean)
                          .join(' · ') || '—'}
                      </p>
                      {similar && (
                        <span className="mt-1 inline-block text-[10px] text-amber-200/80">
                          {t('profilePage.spoolAddModal.catalogSimilar')}
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="flex items-center justify-between border-t border-white/10 pt-2 text-xs">
                    {alreadyOnShelf ? (
                      <>
                        <span className="text-purple-200/75">
                          {t('profilePage.spoolAddModal.catalogShelf')}
                        </span>
                        <Check className="h-3.5 w-3.5 text-emerald-300" />
                      </>
                    ) : origin === 'preset' ? (
                      <>
                        <span className="font-medium text-purple-300 group-hover:text-white">
                          {t('profilePage.spoolAddModal.catalogPreset')}
                        </span>
                        <Plus className="h-3.5 w-3.5 text-purple-300 group-hover:text-white" />
                      </>
                    ) : (
                      <>
                        <span className="font-medium text-purple-300 group-hover:text-white">
                          {t('profilePage.spoolsAdd')}
                        </span>
                        <Plus className="h-3.5 w-3.5 text-purple-300 group-hover:text-white" />
                      </>
                    )}
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </div>

      {/* Unlinked Orca draft presets callout (only shown if drafts exist) */}
      {draftPresetsWithoutMaterial.length > 0 && onResolveDraftPreset && (
          <div className="space-y-2 rounded-xl border border-amber-400/25 bg-amber-500/[0.07] p-3">
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-semibold text-amber-100">
                {t('profilePage.spoolAddModal.draftsHeading')}
              </span>
              <span className="text-[11px] text-amber-200/80">
                {draftPresetsWithoutMaterial.length}
              </span>
            </div>
            <div className="max-h-32 space-y-1.5 overflow-y-auto pr-1">
              {draftPresetsWithoutMaterial.map((draft) => (
                <div
                  key={draft.id}
                  className="flex items-center justify-between gap-2 rounded-lg border border-white/10 bg-black/20 px-3 py-2"
                >
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-xs font-medium text-white">
                      {draft.name}
                    </p>
                    <p className="text-[11px] text-amber-200/75">
                      {draft.extruder_temp}°C / {draft.bed_temp}°C
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => onResolveDraftPreset(draft)}
                    className="shrink-0 rounded-lg border border-purple-400/40 bg-purple-600/30 px-2.5 py-1 text-[11px] font-semibold text-purple-100 transition hover:bg-purple-600/50 hover:text-white"
                  >
                    {t('profilePage.spoolAddModal.draftResolve')}
                  </button>
                </div>
              ))}
            </div>
          </div>
        )}

      {/* Create custom material action */}
      <div className="flex items-center justify-between border-t border-white/10 pt-2.5">
        <button
          type="button"
          onClick={onCreate}
          className="inline-flex items-center gap-1.5 text-xs font-medium text-purple-300 transition hover:text-white"
        >
          <Plus className="h-3.5 w-3.5" />
          <span>{t('profilePage.spoolAddModal.catalogCreate')}</span>
        </button>
      </div>
    </div>
  );
}
