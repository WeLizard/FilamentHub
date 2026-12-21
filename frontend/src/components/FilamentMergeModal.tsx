import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import type { AxiosError } from 'axios';
import { CheckCircle2, GitMerge, Loader2 } from 'lucide-react';
import { filamentsAPI } from '../api/client';
import type { Filament, MergeFilamentSummary } from '../types/api';
import { isHexColor, mergeDraft, recommendedKeep } from '../utils/filamentMergeHints';
import { translateApiError } from '../utils/translateApiError';
import { Dropdown } from './Dropdown';
import { HSLColorPicker } from './HSLColorPicker';
import { ModalOverlay } from './ModalOverlay';
import { toast } from './Toast';

export function mergeFilamentLabel(filament: MergeFilamentSummary): string {
  return filament.color_name ? `${filament.name} · ${filament.color_name}` : filament.name;
}

export const MergeFilamentOption: React.FC<{ filament: MergeFilamentSummary; likelySame?: boolean }> = ({
  filament,
  likelySame = false,
}) => {
  const { t } = useTranslation();
  return (
    <span className="flex min-w-0 items-center gap-2">
      {filament.color_hex && (
        <span
          className="h-3 w-3 shrink-0 rounded-full border border-white/20"
          style={{ backgroundColor: filament.color_hex }}
        />
      )}
      <span className="truncate">{mergeFilamentLabel(filament)}</span>
      {likelySame && (
        <span className="shrink-0 rounded bg-green-500/20 px-1.5 py-0.5 text-[10px] text-green-300">
          {t('catalogMerge.likelySame')}
        </span>
      )}
    </span>
  );
};

export const MergeContributions: React.FC<{ filament: MergeFilamentSummary }> = ({ filament }) => {
  const { t } = useTranslation();
  return (
    <span className="text-xs text-gray-400">
      {t('catalogMerge.contributions', {
        presets: filament.presets,
        spools: filament.spools,
        reviews: filament.reviews,
      })}
    </span>
  );
};

interface FilamentMergeModalProps {
  filament: Pick<Filament, 'id' | 'name'>;
  onClose: () => void;
  onMerged?: (target: Filament) => void;
  initialTargetId?: number;
  reviewPair?: { filament: MergeFilamentSummary; candidate: MergeFilamentSummary };
}

export const FilamentMergeModal: React.FC<FilamentMergeModalProps> = ({
  filament,
  onClose,
  onMerged,
  initialTargetId,
  reviewPair,
}) => {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [targetId, setTargetId] = useState<number | null>(null);
  const recommendation = reviewPair ? recommendedKeep(reviewPair) : null;
  const recommendedId = recommendation?.id ?? null;
  const [selectedKeepId, setSelectedKeepId] = useState<number | null>(recommendedId);
  const [draft, setDraft] = useState(() => {
    if (!reviewPair) return mergeDraft();
    const kept = reviewPair.filament.id === recommendedId ? reviewPair.filament : reviewPair.candidate;
    const gone = kept === reviewPair.filament ? reviewPair.candidate : reviewPair.filament;
    return mergeDraft(kept, gone);
  });
  const [colorPickerOpen, setColorPickerOpen] = useState(false);
  const reviewMode = reviewPair !== undefined;
  const mergeSourceId = reviewMode
    ? selectedKeepId === reviewPair.filament.id
      ? reviewPair.candidate.id
      : reviewPair.filament.id
    : filament.id;
  const includedTargetId = reviewMode ? selectedKeepId ?? undefined : initialTargetId;

  const { data, isLoading, error } = useQuery({
    queryKey: ['filament-merge-candidates', mergeSourceId, includedTargetId ?? null],
    queryFn: () => filamentsAPI.getMergeCandidates(mergeSourceId, includedTargetId),
  });

  const defaultTargetId = initialTargetId === undefined
    ? data?.candidates.find((item) => item.likely_same)?.id ?? null
    : data?.candidates.find((item) => item.id === initialTargetId)?.id ?? null;
  const selectedTargetId = reviewMode ? selectedKeepId : targetId ?? defaultTargetId;
  const target = useMemo(
    () => data?.candidates.find((item) => item.id === selectedTargetId) ?? null,
    [data, selectedTargetId],
  );

  const keepChoices = reviewPair
    ? [reviewPair.filament, reviewPair.candidate].map((item) =>
      data?.source.id === item.id
        ? data.source
        : data?.candidates.find((candidate) => candidate.id === item.id) ?? item,
    )
    : [];
  const mergeSource = reviewMode && selectedKeepId !== null
    ? keepChoices.find((item) => item.id !== selectedKeepId) ?? null
    : data?.source;
  const mergeTarget = reviewMode
    ? keepChoices.find((item) => item.id === selectedKeepId) ?? null
    : target;

  const chooseKeep = (choice: MergeFilamentSummary) => {
    setSelectedKeepId(choice.id);
    setDraft(mergeDraft(choice, keepChoices.find((item) => item.id !== choice.id)));
  };

  const draftName = draft.name.trim();
  const draftColor = draft.colorName.trim();
  const draftHex = draft.colorHex.trim();
  const hexInvalid = draftHex !== '' && !isHexColor(draftHex);
  const correction = reviewMode && mergeTarget
    ? {
      ...(draftName && draftName !== mergeTarget.name ? { name: draftName } : {}),
      ...(draftColor && draftColor !== (mergeTarget.color_name ?? '') ? { color_name: draftColor } : {}),
      ...(draftHex && !hexInvalid && draftHex.toLowerCase() !== (mergeTarget.color_hex ?? '').toLowerCase()
        ? { color_hex: draftHex.toUpperCase() }
        : {}),
    }
    : {};
  const correctionPending = Object.keys(correction).length > 0;

  const mergeMutation = useMutation({
    mutationFn: async (id: number) => {
      const merged = await filamentsAPI.merge(mergeSourceId, id);
      if (!correctionPending) return merged;
      try {
        return await filamentsAPI.update(merged.id, correction);
      } catch (err) {
        toast.error(
          translateApiError(
            t,
            (err as AxiosError<{ detail: unknown }>).response?.data?.detail,
            t('catalogMerge.correctionFailed'),
          ),
          12000,
        );
        return merged;
      }
    },
    onSuccess: (merged) => {
      queryClient.invalidateQueries({ queryKey: ['brand-filaments'] });
      queryClient.invalidateQueries({ queryKey: ['filaments'] });
      queryClient.invalidateQueries({ queryKey: ['admin-materials'] });
      toast.success(t('catalogMerge.filamentMerged', { name: merged.name }));
      onMerged?.(merged);
      onClose();
    },
    onError: (err: AxiosError<{ detail: unknown }>) => {
      toast.error(translateApiError(t, err.response?.data?.detail, t('catalogMerge.mergeFailed')), 12000);
    },
  });

  const qrPreserved = Boolean(mergeSource?.has_qr_code && mergeTarget?.has_qr_code);

  return (
    <ModalOverlay
      onClose={onClose}
      closeOnOverlayClick={!mergeMutation.isPending}
      closeOnEscape={!mergeMutation.isPending}
    >
      <div className="w-full max-w-lg rounded-2xl border border-white/20 bg-gradient-to-br from-gray-900 via-gray-800 to-gray-900 p-6 shadow-2xl">
        <div className="mb-4 flex items-center gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-purple-500/20">
            <GitMerge className="h-5 w-5 text-purple-300" />
          </div>
          <h3 className="text-lg font-bold text-white">{t('catalogMerge.filamentTitle', { name: mergeSource?.name ?? filament.name })}</h3>
        </div>

        {isLoading && (
          <div className="flex items-center gap-2 py-6 text-gray-300">
            <Loader2 className="h-4 w-4 animate-spin" />
            <span>{t('catalogMerge.loading')}</span>
          </div>
        )}

        {error && (
          <p className="text-sm text-red-300">
            {translateApiError(t, (error as AxiosError<{ detail: unknown }>).response?.data?.detail, t('catalogMerge.loadFailed'))}
          </p>
        )}

        {reviewPair && (
          <fieldset disabled={mergeMutation.isPending} className="space-y-2">
            <legend className="mb-2 text-sm font-medium text-gray-200">{t('catalogMerge.keepFilament')}</legend>
            {keepChoices.map((choice) => (
              <label
                key={choice.id}
                className={`flex min-h-11 cursor-pointer items-start gap-3 rounded-xl border p-3 transition-colors ${
                  selectedKeepId === choice.id
                    ? 'border-purple-400 bg-purple-500/15'
                    : 'border-white/15 bg-white/[0.03] hover:bg-white/[0.07]'
                }`}
              >
                <input
                  type="radio"
                  name="filament-merge-keep"
                  value={choice.id}
                  checked={selectedKeepId === choice.id}
                  onChange={() => chooseKeep(choice)}
                  className="mt-1 accent-purple-500"
                />
                <span className="min-w-0 flex-1">
                  <span className="flex items-center justify-between gap-2 text-sm text-white">
                    <MergeFilamentOption filament={choice} />
                    <span className="shrink-0 text-xs text-purple-200">#{choice.id}</span>
                  </span>
                  <span className="mt-1 flex flex-wrap items-center gap-2">
                    <MergeContributions filament={choice} />
                    {choice.id === recommendedId && (
                      <span className="rounded bg-green-500/20 px-1.5 py-0.5 text-[10px] text-green-300">
                        {t(`catalogMerge.recommended.${recommendation?.reason ?? 'moreData'}`)}
                      </span>
                    )}
                  </span>
                </span>
              </label>
            ))}
          </fieldset>
        )}

        {mergeSource && data && (
          <div className={`space-y-4 ${reviewMode ? 'mt-4' : ''}`}>
            {reviewMode && mergeTarget ? (
              <>
                <fieldset disabled={mergeMutation.isPending} className="space-y-2">
                  <legend className="mb-2 text-sm font-medium text-gray-200">{t('catalogMerge.fixKept')}</legend>
                  <div className="flex flex-wrap gap-3">
                    <label className="flex min-w-0 flex-[2_1_14rem] flex-col gap-1 text-xs text-gray-400">
                      {t('catalogMerge.fixName')}
                      <input
                        value={draft.name}
                        onChange={(event) => setDraft((current) => ({ ...current, name: event.target.value }))}
                        maxLength={255}
                        className="rounded-lg border border-white/15 bg-black/30 px-3 py-1.5 text-sm text-white focus:border-purple-400 focus:outline-none"
                      />
                    </label>
                    <label className="flex min-w-0 flex-[1_1_9rem] flex-col gap-1 text-xs text-gray-400">
                      {t('catalogMerge.fixColor')}
                      <input
                        value={draft.colorName}
                        onChange={(event) => setDraft((current) => ({ ...current, colorName: event.target.value }))}
                        maxLength={100}
                        className="rounded-lg border border-white/15 bg-black/30 px-3 py-1.5 text-sm text-white focus:border-purple-400 focus:outline-none"
                      />
                      {draft.borrowed.colorName !== undefined && (
                        <span className="text-[11px] text-green-300">
                          {t('catalogMerge.borrowedFrom', { id: draft.borrowed.colorName })}
                        </span>
                      )}
                    </label>
                    <div className="flex flex-col gap-1 text-xs text-gray-400">
                      <label htmlFor="filament-merge-color-hex">{t('catalogMerge.fixColorHex')}</label>
                      <div className="flex items-center gap-2">
                        <HSLColorPicker
                          color={isHexColor(draftHex) ? draftHex : '#FFFFFF'}
                          onChange={(hex) => setDraft((current) => ({ ...current, colorHex: hex.toUpperCase() }))}
                          isOpen={colorPickerOpen}
                          onToggle={setColorPickerOpen}
                          showTrigger
                          triggerClassName="h-8 w-8 shrink-0 cursor-pointer rounded-lg border border-white/20 shadow-inner"
                        />
                        <input
                          id="filament-merge-color-hex"
                          value={draft.colorHex}
                          onChange={(event) => setDraft((current) => ({ ...current, colorHex: event.target.value }))}
                          maxLength={7}
                          placeholder="#RRGGBB"
                          aria-invalid={hexInvalid}
                          className={`w-24 rounded-lg border bg-black/30 px-3 py-1.5 font-mono text-sm text-white focus:outline-none ${
                            hexInvalid ? 'border-red-400' : 'border-white/15 focus:border-purple-400'
                          }`}
                        />
                      </div>
                      {draft.borrowed.colorHex !== undefined && (
                        <span className="text-[11px] text-green-300">
                          {t('catalogMerge.borrowedFrom', { id: draft.borrowed.colorHex })}
                        </span>
                      )}
                    </div>
                  </div>
                </fieldset>
                <p className="rounded-xl border border-white/10 bg-white/5 p-3 text-sm text-gray-200">
                  {t('catalogMerge.result', {
                    keptId: mergeTarget.id,
                    kept: mergeFilamentLabel({
                      ...mergeTarget,
                      name: draftName || mergeTarget.name,
                      color_name: draftColor || mergeTarget.color_name,
                    }),
                    goneId: mergeSource.id,
                  })}
                </p>
              </>
            ) : reviewMode ? null : (
              <p className="text-sm text-gray-300">{t('catalogMerge.filamentExplanation')}</p>
            )}
            {!reviewMode && <div>
              <span className="text-sm text-gray-400">{t('catalogMerge.duplicateHas')} </span>
              <MergeContributions filament={mergeSource} />
            </div>}

            {data.candidates.length === 0 && !reviewMode ? (
              <p className="rounded-xl border border-white/10 bg-white/5 p-3 text-sm text-gray-300">
                {t('catalogMerge.noCandidates')}
              </p>
            ) : !reviewMode ? (
              <Dropdown
                label={t('catalogMerge.keepFilament')}
                value={selectedTargetId ?? ''}
                placeholder={t('catalogMerge.chooseFilament')}
                options={data.candidates.map((item) => ({ value: item.id, label: mergeFilamentLabel(item) }))}
                renderOption={(option) => {
                  const item = data.candidates.find((candidate) => candidate.id === option.value);
                  return item ? <MergeFilamentOption filament={item} likelySame={item.likely_same} /> : option.label;
                }}
                onChange={(value) => setTargetId(value === '' ? null : Number(value))}
              />
            ) : null}

            {qrPreserved && (
              <p className="flex items-start gap-2 rounded-xl border border-green-500/30 bg-green-500/10 p-3 text-sm text-green-200">
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
                <span>{t('catalogMerge.qrPreserved')}</span>
              </p>
            )}
          </div>
        )}

        <div className="mt-6 flex flex-wrap justify-end gap-3">
          <button
            type="button"
            onClick={onClose}
            disabled={mergeMutation.isPending}
            className="rounded-xl bg-white/10 px-4 py-2 text-white transition-all hover:bg-white/20 disabled:opacity-50"
          >
            {t('catalogMerge.cancel')}
          </button>
          <button
            type="button"
            onClick={() => selectedTargetId && target && mergeMutation.mutate(selectedTargetId)}
            disabled={!selectedTargetId || !target || mergeMutation.isPending || hexInvalid}
            className="flex items-center gap-2 rounded-xl bg-purple-600 px-4 py-2 text-white transition-all hover:bg-purple-700 disabled:opacity-50"
          >
            {mergeMutation.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <GitMerge className="h-4 w-4" />}
            <span>{t('catalogMerge.merge')}</span>
          </button>
        </div>
      </div>
    </ModalOverlay>
  );
};
