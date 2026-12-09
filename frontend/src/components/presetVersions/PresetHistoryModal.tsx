/** Preset version history — timeline + human-readable diff + restore.
 *
 * Unobtrusive addition: opened from a preset's detail view, not a top-level
 * route. Lets the owner browse versions, compare a selected version against
 * the latest, and restore.
 */

import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';

import { ModalOverlay } from '../ModalOverlay';
import { toast } from '../Toast';
import { formatDateTime } from '../../utils/formatDate';
import { apiErrorDetail } from '../../utils/apiErrorDetail';
import { translateApiError } from '../../utils/translateApiError';
import {
  presetVersionsAPI,
  savedPresetsAPI,
  type PresetVersionListItem,
} from '../../api/client';
import { useAuth } from '../../contexts/AuthContext';
import { notifyProfileChanged } from '../../utils/pluginBridge';

interface Props {
  presetId: number;
  /** Whether the current user may restore (owner/admin). */
  canRestore?: boolean;
  onClose: () => void;
}

const SOURCE_COLORS: Record<string, string> = {
  web_edit: 'bg-blue-500/15 text-blue-300',
  orca_sync: 'bg-purple-500/15 text-purple-300',
  restore: 'bg-amber-500/15 text-amber-300',
  admin: 'bg-red-500/15 text-red-300',
  enrichment: 'bg-emerald-500/15 text-emerald-300',
  migration: 'bg-gray-500/15 text-gray-400',
  service_fix: 'bg-teal-500/15 text-teal-300',
};

export const PresetHistoryModal: React.FC<Props> = ({ presetId, canRestore = false, onClose }) => {
  const { t } = useTranslation();
  const { user } = useAuth();
  const queryClient = useQueryClient();

  const [labeledOnly, setLabeledOnly] = useState(false);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [confirmRestore, setConfirmRestore] = useState(false);
  const [editingLabel, setEditingLabel] = useState(false);
  const [labelValue, setLabelValue] = useState('');
  const [labelDescValue, setLabelDescValue] = useState('');

  const versionsQuery = useQuery({
    queryKey: ['preset-versions', presetId, labeledOnly],
    queryFn: () => presetVersionsAPI.list(presetId, { labeled_only: labeledOnly, limit: 100 }),
  });

  const versions = useMemo(() => versionsQuery.data?.items ?? [], [versionsQuery.data]);
  const savedPresetsQuery = useQuery({
    queryKey: ['saved-presets', user?.id],
    queryFn: ({ signal }) => savedPresetsAPI.list(signal),
    enabled: !!user,
  });
  const savedPreset = savedPresetsQuery.data?.items.find(
    (item) => item.preset_id === presetId,
  );
  const latest = useMemo(
    () => versions.reduce<PresetVersionListItem | null>(
      (acc, v) => (acc === null || v.version_number > acc.version_number ? v : acc),
      null,
    ),
    [versions],
  );

  // Effective selection: explicit, else the second-newest (so the modal opens
  // showing "what changed in the latest version").
  const effectiveSelectedId =
    selectedId ??
    (savedPreset?.update_available && savedPreset.selected_version_id
      ? savedPreset.selected_version_id
      : versions.length > 1
      ? [...versions].sort((a, b) => b.version_number - a.version_number)[1]?.id ?? null
      : null);

  const selected = versions.find((v) => v.id === effectiveSelectedId) ?? null;
  const isLatestSelected = selected !== null && latest !== null && selected.id === latest.id;

  const diffQuery = useQuery({
    queryKey: ['preset-version-diff', presetId, selected?.id, latest?.id],
    queryFn: () => presetVersionsAPI.diff(presetId, selected!.id, latest!.id),
    enabled: selected !== null && latest !== null && selected.id !== latest.id,
  });

  const restoreMutation = useMutation({
    mutationFn: (versionId: number) => presetVersionsAPI.restore(presetId, versionId),
    onSuccess: () => {
      toast.success(t('presetVersions.restore.success'));
      queryClient.invalidateQueries({ queryKey: ['preset-versions', presetId] });
      // The restore moves the author's own installation to the new version.
      queryClient.invalidateQueries({ queryKey: ['saved-presets', user?.id] });
      queryClient.invalidateQueries({ queryKey: ['presets'] });
      queryClient.invalidateQueries({ queryKey: ['preset', presetId] });
      setConfirmRestore(false);
      setSelectedId(null);
    },
    onError: (err: unknown) => {
      toast.error(translateApiError(t, apiErrorDetail(err), t('common.error')));
      setConfirmRestore(false);
    },
  });

  const labelMutation = useMutation({
    mutationFn: ({ versionId, label, description }: { versionId: number; label: string; description: string | null }) =>
      presetVersionsAPI.setLabel(presetId, versionId, label, description),
    onSuccess: () => {
      toast.success(t('presetVersions.label.saved'));
      queryClient.invalidateQueries({ queryKey: ['preset-versions', presetId] });
      setEditingLabel(false);
    },
    onError: (err: unknown) => {
      toast.error(translateApiError(t, apiErrorDetail(err), t('common.error')));
    },
  });

  const selectionMutation = useMutation({
    mutationFn: ({ action, versionId }: { action: 'select' | 'keep_current'; versionId: number }) =>
      savedPresetsAPI.updateVersion(presetId, action, versionId),
    onSuccess: (updated, variables) => {
      queryClient.invalidateQueries({ queryKey: ['saved-presets', user?.id] });
      queryClient.invalidateQueries({ queryKey: ['my-presets'] });
      notifyProfileChanged();
      toast.success(
        variables.action === 'keep_current'
          ? t('presetVersions.selection.kept')
          : t('presetVersions.selection.selected', {
              version: updated.selected_version_number,
            }),
      );
    },
    onError: (err: unknown) => {
      toast.error(translateApiError(t, apiErrorDetail(err), t('common.error')));
    },
  });

  const startEditLabel = (item: PresetVersionListItem) => {
    setLabelValue(item.label);
    setLabelDescValue(item.label_description ?? '');
    setEditingLabel(true);
  };

  return (
    <ModalOverlay onClose={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="preset-history-title"
        className="flex max-h-[calc(100dvh-2rem)] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-white/20 bg-gray-900 sm:max-h-[85vh]"
      >
        {/* Header */}
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-white/10 px-4 py-3 sm:px-6 sm:py-4">
          <h2 id="preset-history-title" className="min-w-0 break-words text-lg font-semibold text-white">{t('presetVersions.title')}</h2>
          <div className="flex w-full min-w-0 flex-wrap items-center justify-between gap-2 sm:w-auto sm:justify-end">
            <label className="flex min-h-11 min-w-0 flex-1 cursor-pointer items-center gap-2 text-sm text-gray-400 sm:flex-none">
              <input
                type="checkbox"
                checked={labeledOnly}
                onChange={(e) => setLabeledOnly(e.target.checked)}
                className="h-5 w-5 shrink-0 accent-purple-500"
              />
              <span className="min-w-0 break-words">{t('presetVersions.timeline.labeledOnly')}</span>
            </label>
            <button
              type="button"
              onClick={onClose}
              aria-label={t('common.close')}
              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-xl leading-none text-gray-400 transition-colors hover:bg-white/10 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-purple-400"
            >
              ×
            </button>
          </div>
        </div>

        <div data-testid="preset-history-layout" className="flex min-h-0 flex-1 flex-col overflow-hidden md:flex-row">
          {/* Timeline */}
          <div data-testid="preset-history-timeline" className="min-h-0 w-full flex-1 overflow-y-auto border-b border-white/10 md:w-2/5 md:flex-none md:border-b-0 md:border-r">
            {versionsQuery.isLoading && (
              <div className="p-6 text-gray-500 text-sm">{t('common.loading')}</div>
            )}
            {!versionsQuery.isLoading && versions.length === 0 && (
              <div className="p-6 text-gray-500 text-sm">{t('presetVersions.timeline.empty')}</div>
            )}
            <ul>
              {[...versions]
                .sort((a, b) => b.version_number - a.version_number)
                .map((v) => {
                  const isSel = v.id === effectiveSelectedId;
                  const isLat = latest !== null && v.id === latest.id;
                  return (
                    <li key={v.id}>
                      <button
                        type="button"
                        onClick={() => {
                          setSelectedId(v.id);
                          setEditingLabel(false);
                        }}
                        className={`min-h-11 w-full min-w-0 border-b border-white/5 px-4 py-3 text-left transition-colors ${
                          isSel ? 'bg-purple-500/10' : 'hover:bg-white/5'
                        }`}
                      >
                        <div className="mb-1 flex min-w-0 flex-wrap items-center gap-2">
                          <span className="text-white font-medium text-sm">v{v.version_number}</span>
                          {isLat && (
                            <span className="text-[10px] uppercase tracking-wide text-emerald-400">
                              {t('presetVersions.timeline.current')}
                            </span>
                          )}
                          {savedPreset?.selected_version_id === v.id && (
                            <span className="text-[10px] uppercase tracking-wide text-cyan-300">
                              {t('presetVersions.timeline.selected')}
                            </span>
                          )}
                          <span
                            className={`text-[10px] px-1.5 py-0.5 rounded ${
                              SOURCE_COLORS[v.change_source] ?? SOURCE_COLORS.migration
                            }`}
                          >
                            {t(`presetVersions.source.${v.change_source}`, v.change_source)}
                          </span>
                          {v.squash_count > 1 && (
                            <span className="text-[10px] text-gray-500">
                              {t('presetVersions.squash.editedNtimes', { count: v.squash_count })}
                            </span>
                          )}
                        </div>
                        {v.label && (
                          <div className="min-w-0 break-words text-xs font-medium text-amber-300">🏷 {v.label}</div>
                        )}
                        <div className="text-[11px] text-gray-500">{formatDateTime(v.created_at) || v.created_at}</div>
                      </button>
                    </li>
                  );
                })}
            </ul>
          </div>

          {/* Diff panel */}
          <div data-testid="preset-history-diff" className="min-h-0 w-full min-w-0 flex-1 overflow-y-auto p-4 sm:p-5">
            {selected === null && (
              <div className="text-gray-500 text-sm">{t('presetVersions.diff.selectPrompt')}</div>
            )}

            {/* Label management for the selected version (owner/admin) */}
            {selected !== null && canRestore && (
              <div className="mb-4 pb-4 border-b border-white/10">
                {editingLabel ? (
                  <div className="space-y-2">
                    <input
                      type="text"
                      value={labelValue}
                      onChange={(e) => setLabelValue(e.target.value)}
                      maxLength={120}
                      placeholder={t('presetVersions.label.placeholder')}
                      className="h-11 w-full rounded-lg border border-white/15 bg-white/5 px-3 text-sm text-white placeholder-gray-500 focus:border-purple-500 focus:outline-none"
                    />
                    <textarea
                      value={labelDescValue}
                      onChange={(e) => setLabelDescValue(e.target.value)}
                      maxLength={2000}
                      rows={2}
                      placeholder={t('presetVersions.label.descPlaceholder')}
                      className="w-full bg-white/5 border border-white/15 rounded-lg px-3 py-1.5 text-sm text-white placeholder-gray-500 focus:outline-none focus:border-purple-500 resize-none"
                    />
                    <div className="flex flex-wrap gap-2">
                      <button
                        onClick={() =>
                          labelMutation.mutate({
                            versionId: selected.id,
                            label: labelValue.trim(),
                            description: labelDescValue.trim() || null,
                          })
                        }
                        disabled={labelMutation.isPending || !labelValue.trim()}
                        className="min-h-11 rounded-lg bg-purple-600 px-3 py-2 text-xs font-medium text-white hover:bg-purple-500 disabled:opacity-50"
                      >
                        {t('presetVersions.label.save')}
                      </button>
                      <button
                        onClick={() => setEditingLabel(false)}
                        className="min-h-11 rounded-lg bg-white/10 px-3 py-2 text-xs text-gray-200 hover:bg-white/20"
                      >
                        {t('common.cancel')}
                      </button>
                    </div>
                  </div>
                ) : selected.label ? (
                  <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                    <div className="min-w-0">
                      <div className="min-w-0 break-words text-sm font-medium text-amber-300">🏷 {selected.label}</div>
                      {selected.label_description && (
                        <div className="mt-0.5 min-w-0 break-all text-xs text-gray-400">{selected.label_description}</div>
                      )}
                    </div>
                    <div className="flex w-full flex-wrap gap-1 sm:w-auto sm:shrink-0">
                      <button
                        onClick={() => startEditLabel(selected)}
                        className="min-h-11 rounded px-3 py-2 text-xs text-gray-300 hover:bg-white/10 hover:text-white"
                      >
                        {t('presetVersions.label.edit')}
                      </button>
                      <button
                        onClick={() =>
                          labelMutation.mutate({ versionId: selected.id, label: '', description: null })
                        }
                        disabled={labelMutation.isPending}
                        className="min-h-11 rounded px-3 py-2 text-xs text-gray-400 hover:bg-white/10 hover:text-red-300 disabled:opacity-50"
                      >
                        {t('presetVersions.label.remove')}
                      </button>
                    </div>
                  </div>
                ) : (
                  <button
                    onClick={() => startEditLabel(selected)}
                    className="min-h-11 rounded px-3 py-2 text-xs text-gray-400 transition-colors hover:bg-white/10 hover:text-white"
                  >
                    {t('presetVersions.label.add')}
                  </button>
                )}
              </div>
            )}

            {selected !== null && isLatestSelected && (
              <div className="text-gray-500 text-sm">{t('presetVersions.diff.isCurrent')}</div>
            )}

            {selected !== null && !isLatestSelected && (
              <>
                <div className="text-xs text-gray-400 mb-3">
                  {t('presetVersions.diff.comparing', {
                    from: selected.version_number,
                    to: latest?.version_number,
                  })}
                </div>

                {diffQuery.isLoading && (
                  <div className="text-gray-500 text-sm">{t('common.loading')}</div>
                )}

                {diffQuery.data && (
                  <div className="space-y-1.5">
                    {diffQuery.data.changes.length === 0 &&
                      diffQuery.data.unmapped_changes.length === 0 &&
                      !diffQuery.data.material && (
                        <div className="text-gray-500 text-sm">{t('presetVersions.diff.noChanges')}</div>
                      )}

                    {diffQuery.data.material && (
                      <div className="flex min-w-0 flex-wrap items-baseline gap-2 text-sm">
                        <span className="w-full min-w-0 break-words text-gray-300 md:w-[11.25rem] md:shrink-0">
                          {t('presetVersions.diff.material')}
                        </span>
                        {/* Material names are long: both stay in the value column when they wrap. */}
                        <span className="min-w-0 flex-1 break-words">
                          <span className="text-red-400 line-through">{diffQuery.data.material.old ?? '—'}</span>
                          <span className="text-gray-500"> → </span>
                          <span className="text-emerald-400">{diffQuery.data.material.new ?? '—'}</span>
                        </span>
                      </div>
                    )}

                    {diffQuery.data.changes.map((c) => (
                      <div key={c.key} className="flex min-w-0 flex-wrap items-baseline gap-2 text-sm">
                        <span className="w-full min-w-0 break-words text-gray-300 md:w-[11.25rem] md:shrink-0">{c.label}</span>
                        <span className="min-w-0 break-all text-red-400 line-through">
                          {c.old ?? '—'}
                          {c.unit && c.old != null ? ` ${c.unit}` : ''}
                        </span>
                        <span className="text-gray-500">→</span>
                        <span className="min-w-0 break-all text-emerald-400">
                          {c.new ?? '—'}
                          {c.unit && c.new != null ? ` ${c.unit}` : ''}
                        </span>
                      </div>
                    ))}

                    {diffQuery.data.unmapped_changes.length > 0 && (
                      <details className="mt-3">
                        <summary className="flex min-h-11 cursor-pointer items-center text-xs text-gray-500">
                          {t('presetVersions.diff.technicalFields', {
                            count: diffQuery.data.unmapped_changes.length,
                          })}
                        </summary>
                        <div className="mt-2 space-y-1">
                          {diffQuery.data.unmapped_changes.map((c) => (
                            <div key={c.key} className="flex min-w-0 flex-wrap gap-2 text-[11px] text-gray-500">
                              <span className="w-full min-w-0 break-all font-mono md:w-[11.25rem] md:shrink-0">{c.key}</span>
                              <span className="min-w-0 break-all text-red-400/70 line-through">{c.old ?? '—'}</span>
                              <span>→</span>
                              <span className="min-w-0 break-all text-emerald-400/70">{c.new ?? '—'}</span>
                            </div>
                          ))}
                        </div>
                      </details>
                    )}
                  </div>
                )}

                {savedPreset && latest && selected && (
                  <div className="mt-6 pt-4 border-t border-white/10 flex flex-wrap gap-2">
                    {selected.id !== savedPreset.selected_version_id && (
                      <button
                        onClick={() =>
                          selectionMutation.mutate({
                            action: 'select',
                            versionId: selected.id,
                          })
                        }
                        disabled={selectionMutation.isPending}
                        className="min-h-11 rounded-lg bg-cyan-600 px-4 py-2 text-sm font-medium text-white hover:bg-cyan-500 disabled:opacity-50"
                      >
                        {t('presetVersions.selection.useVersion', {
                          version: selected.version_number,
                        })}
                      </button>
                    )}
                    {savedPreset.update_available &&
                      selected.id === savedPreset.selected_version_id && (
                        <>
                          <button
                            onClick={() =>
                              selectionMutation.mutate({
                                action: 'select',
                                versionId: latest.id,
                              })
                            }
                            disabled={selectionMutation.isPending}
                            className="min-h-11 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
                          >
                            {t('presetVersions.selection.acceptUpdate', {
                              version: latest.version_number,
                            })}
                          </button>
                          <button
                            onClick={() =>
                              selectionMutation.mutate({
                                action: 'keep_current',
                                versionId: latest.id,
                              })
                            }
                            disabled={selectionMutation.isPending}
                            className="min-h-11 rounded-lg bg-white/10 px-4 py-2 text-sm text-gray-200 hover:bg-white/20 disabled:opacity-50"
                          >
                            {t('presetVersions.selection.keepVersion', {
                              version: savedPreset.selected_version_number,
                            })}
                          </button>
                        </>
                      )}
                  </div>
                )}

                {canRestore && (
                  <div className="mt-6 pt-4 border-t border-white/10">
                    {!confirmRestore ? (
                      <button
                        onClick={() => setConfirmRestore(true)}
                        className="min-h-11 rounded-lg bg-amber-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-amber-500"
                      >
                        {t('presetVersions.restore.button', { version: selected.version_number })}
                      </button>
                    ) : (
                      <div className="space-y-2">
                        <p className="text-sm text-gray-300">
                          {t('presetVersions.restore.confirmBody', { version: selected.version_number })}
                        </p>
                        <div className="flex flex-wrap gap-2">
                          <button
                            onClick={() => restoreMutation.mutate(selected.id)}
                            disabled={restoreMutation.isPending}
                            className="min-h-11 rounded-lg bg-amber-600 px-4 py-2 text-sm font-medium text-white hover:bg-amber-500 disabled:opacity-50"
                          >
                            {t('presetVersions.restore.confirm')}
                          </button>
                          <button
                            onClick={() => setConfirmRestore(false)}
                            className="min-h-11 rounded-lg bg-white/10 px-4 py-2 text-sm text-gray-200 hover:bg-white/20"
                          >
                            {t('common.cancel')}
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      </div>
    </ModalOverlay>
  );
};
