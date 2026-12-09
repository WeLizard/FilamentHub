/** Text review queue, administrators' own words and the word substitutes table. */

import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ExternalLink, Pencil, Trash2 } from 'lucide-react';
import {
  textModerationAPI,
  type ModerationWord,
  type ModerationWordInput,
  type TextReviewFlag,
  type WordSubstituteInput,
} from '../../api/client';
import type { WordSubstitute } from '../../utils/wordSubstitutes';
import { wordSubstitutesQueryKey } from '../../hooks/useShownText';
import { ConfirmModal } from '../ConfirmModal';
import { Dropdown } from '../Dropdown';
import { toast } from '../Toast';
import { translateApiError } from '../../utils/translateApiError';
import { apiErrorDetail } from '../../utils/apiErrorDetail';
import { formatDateTime } from '../../utils/formatDate';

type Section = 'flags' | 'words' | 'substitutes';
type FlagStatus = TextReviewFlag['status'];

const tabClass = (active: boolean) =>
  `px-4 py-2 rounded-lg transition-all text-sm ${
    active ? 'bg-purple-600 text-white' : 'bg-white/5 text-gray-300 hover:bg-white/10'
  }`;

export function AdminTextModeration() {
  const { t } = useTranslation();
  const [section, setSection] = useState<Section>('flags');
  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-2xl font-bold text-white mb-2">{t('adminTextModeration.title')}</h2>
        <p className="text-gray-400 max-w-3xl">{t('adminTextModeration.intro')}</p>
      </div>
      <div className="flex flex-wrap gap-2">
        <button type="button" className={tabClass(section === 'flags')} onClick={() => setSection('flags')}>
          {t('adminTextModeration.sectionFlags')}
        </button>
        <button type="button" className={tabClass(section === 'words')} onClick={() => setSection('words')}>
          {t('adminTextModeration.sectionWords')}
        </button>
        <button type="button" className={tabClass(section === 'substitutes')} onClick={() => setSection('substitutes')}>
          {t('adminTextModeration.sectionSubstitutes')}
        </button>
      </div>
      {section === 'flags' && <FlagQueue />}
      {section === 'words' && <WordsTable />}
      {section === 'substitutes' && <SubstitutesTable />}
    </div>
  );
}

function FlagQueue() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<FlagStatus>('open');
  const [hideTarget, setHideTarget] = useState<TextReviewFlag | null>(null);
  const { data, isLoading, isError } = useQuery({
    queryKey: ['admin-text-review-flags', status],
    queryFn: () => textModerationAPI.listFlags(status),
  });
  const resolve = useMutation({
    mutationFn: ({ id, decision }: { id: number; decision: 'keep' | 'hide' }) =>
      textModerationAPI.resolveFlag(id, decision),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-text-review-flags'] });
      queryClient.invalidateQueries({ queryKey: ['admin-text-review-open-count'] });
      setHideTarget(null);
    },
    onError: (error: unknown) => {
      toast.error(translateApiError(t, apiErrorDetail(error), t('adminTextModeration.resolveError')));
    },
  });

  const items = data?.items ?? [];
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-2">
        {(['open', 'cleared', 'removed'] as const).map((value) => (
          <button key={value} type="button" className={tabClass(status === value)} onClick={() => setStatus(value)}>
            {t(`adminTextModeration.status.${value}`)}
          </button>
        ))}
      </div>
      {isLoading && <div className="py-8 text-gray-400">{t('common.loading')}</div>}
      {isError && <div className="py-8 text-red-400">{t('adminTextModeration.loadError')}</div>}
      {!isLoading && !isError && items.length === 0 && (
        <div className="py-8 text-gray-400">{t(`adminTextModeration.empty.${status}`)}</div>
      )}
      <ul className="space-y-3">
        {items.map((flag) => (
          <li key={flag.id} className="glass-panel rounded-xl border border-white/10 p-4">
            <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
              <div className="min-w-0 space-y-1">
                <div className="flex flex-wrap items-center gap-2 text-sm text-gray-400">
                  <span className="rounded bg-white/10 px-2 py-0.5 text-gray-200">
                    {t(`adminTextModeration.entity.${flag.entity_type}`, { defaultValue: flag.entity_type })}
                  </span>
                  {flag.entity_url ? (
                    <a href={flag.entity_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-purple-300 hover:text-purple-200">
                      {flag.entity_label ?? `#${flag.entity_id}`}
                      <ExternalLink className="h-3 w-3" />
                    </a>
                  ) : (
                    <span className="text-gray-200">{flag.entity_label ?? `#${flag.entity_id}`}</span>
                  )}
                  <span>· {t(`adminTextModeration.field.${flag.field_name}`, { defaultValue: flag.field_name })}</span>
                </div>
                <p className="break-words text-white">{flag.text_snapshot}</p>
                <p className="text-sm text-gray-400">
                  {flag.reason === 'repeated_chars'
                    ? t('adminTextModeration.reasonRepeated')
                    : t('adminTextModeration.reasonWord', { word: flag.matched_word ?? '', language: flag.language ?? '' })}
                  {flag.author_username && ` · ${t('adminTextModeration.author', { name: flag.author_username })}`}
                  {` · ${formatDateTime(flag.created_at)}`}
                </p>
              </div>
              {flag.status === 'open' && (
                <div className="flex shrink-0 flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={resolve.isPending}
                    onClick={() => resolve.mutate({ id: flag.id, decision: 'keep' })}
                    className="rounded-lg bg-green-600/80 px-4 py-2 text-sm text-white hover:bg-green-600 disabled:opacity-50"
                  >
                    {t('adminTextModeration.keep')}
                  </button>
                  {flag.can_hide && (
                    <button
                      type="button"
                      disabled={resolve.isPending}
                      onClick={() => setHideTarget(flag)}
                      className="rounded-lg bg-red-600/80 px-4 py-2 text-sm text-white hover:bg-red-600 disabled:opacity-50"
                    >
                      {t(`adminTextModeration.hide.${flag.entity_type}`, { defaultValue: t('adminTextModeration.hide.default') })}
                    </button>
                  )}
                </div>
              )}
            </div>
          </li>
        ))}
      </ul>
      <ConfirmModal
        isOpen={hideTarget !== null}
        onClose={() => setHideTarget(null)}
        onConfirm={() => hideTarget && resolve.mutate({ id: hideTarget.id, decision: 'hide' })}
        title={t('adminTextModeration.hideConfirmTitle')}
        message={t('adminTextModeration.hideConfirmMessage', { name: hideTarget?.entity_label ?? '' })}
        confirmText={hideTarget ? t(`adminTextModeration.hide.${hideTarget.entity_type}`, { defaultValue: t('adminTextModeration.hide.default') }) : undefined}
        isLoading={resolve.isPending}
        variant="danger"
      />
    </div>
  );
}

const WORD_LANGUAGES = ['ru', 'en', 'zh'] as const;
const EMPTY_WORD: ModerationWordInput = { word: '', language: 'ru', severity: 'hard' };
const fieldClass =
  'rounded-lg border border-white/15 bg-white/5 px-3 text-sm text-white placeholder:text-gray-500 focus:border-purple-400 focus:outline-none';
const inputClass = `${fieldClass} py-2`;

function WordsTable() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const [searchText, setSearchText] = useState('');
  const [search, setSearch] = useState('');
  const [form, setForm] = useState<ModerationWordInput>(EMPTY_WORD);
  const [deleteTarget, setDeleteTarget] = useState<ModerationWord | null>(null);
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setSearch(searchText.trim());
      setPage(1);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [searchText]);
  const { data, isLoading, isError } = useQuery({
    queryKey: ['admin-moderation-words', page, search],
    queryFn: () => textModerationAPI.listWords({ page, search: search || undefined }),
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['admin-moderation-words'] });
  const onError = (error: unknown) =>
    toast.error(translateApiError(t, apiErrorDetail(error), t('adminTextModeration.words.saveError')));
  const create = useMutation({
    mutationFn: (payload: ModerationWordInput) => textModerationAPI.createWord(payload),
    onSuccess: () => {
      refresh();
      setForm(EMPTY_WORD);
    },
    onError,
  });
  const update = useMutation({
    mutationFn: ({ id, severity }: { id: number; severity: ModerationWord['severity'] }) =>
      textModerationAPI.updateWord(id, { severity }),
    onSuccess: refresh,
    onError,
  });
  const remove = useMutation({
    mutationFn: (id: number) => textModerationAPI.deleteWord(id),
    onSuccess: () => {
      refresh();
      setDeleteTarget(null);
    },
    onError,
  });

  const items = data?.items ?? [];
  const pages = data?.pages ?? 0;
  const languageOptions = WORD_LANGUAGES.map((value) => ({
    value,
    label: t(`adminTextModeration.words.language.${value}`),
  }));
  const severityOptions = (['hard', 'soft'] as const).map((value) => ({
    value,
    label: t(`adminTextModeration.words.severity.${value}`),
  }));

  return (
    <div className="space-y-4">
      <p className="max-w-3xl text-sm text-gray-400">{t('adminTextModeration.words.hint')}</p>
      <input
        type="search"
        className={`${inputClass} w-64`}
        value={searchText}
        onChange={(e) => setSearchText(e.target.value)}
        placeholder={t('adminTextModeration.words.searchPlaceholder')}
        aria-label={t('adminTextModeration.words.searchPlaceholder')}
      />
      <div className="overflow-x-auto rounded-xl border border-white/10">
        <table className="min-w-full text-sm">
          <thead className="bg-white/5 text-left text-gray-400">
            <tr>
              <th className="px-3 py-2 font-medium">{t('adminTextModeration.columns.word')}</th>
              <th className="px-3 py-2 font-medium">{t('adminTextModeration.words.languageColumn')}</th>
              <th className="px-3 py-2 font-medium">{t('adminTextModeration.words.severityColumn')}</th>
              <th className="px-3 py-2" />
            </tr>
          </thead>
          <tbody>
            {isLoading && (
              <tr><td colSpan={4} className="px-3 py-4 text-gray-400">{t('common.loading')}</td></tr>
            )}
            {isError && (
              <tr><td colSpan={4} className="px-3 py-4 text-red-400">{t('adminTextModeration.loadError')}</td></tr>
            )}
            {!isLoading && !isError && items.length === 0 && (
              <tr><td colSpan={4} className="px-3 py-4 text-gray-400">{t('adminTextModeration.words.empty')}</td></tr>
            )}
            {items.map((item) => {
              const other = item.severity === 'hard' ? 'soft' : 'hard';
              return (
                <tr key={item.id} className="border-t border-white/10 text-white">
                  <td className="px-3 py-2 font-medium">{item.word}</td>
                  <td className="px-3 py-2 text-gray-300">{t(`adminTextModeration.words.language.${item.language}`)}</td>
                  <td className="px-3 py-2">
                    <span className={item.severity === 'hard' ? 'text-red-300' : 'text-amber-300'}>
                      {t(`adminTextModeration.words.severity.${item.severity}`)}
                    </span>
                  </td>
                  <td className="px-3 py-2">
                    <div className="flex justify-end gap-1">
                      <button
                        type="button"
                        disabled={update.isPending}
                        onClick={() => update.mutate({ id: item.id, severity: other })}
                        className="rounded-lg bg-white/5 px-3 py-1.5 text-xs text-gray-200 hover:bg-white/10 disabled:opacity-50"
                      >
                        {t(`adminTextModeration.words.makeSeverity.${other}`)}
                      </button>
                      <button type="button" onClick={() => setDeleteTarget(item)} title={t('adminTextModeration.delete')} className="rounded p-1.5 text-red-300 hover:bg-white/10">
                        <Trash2 className="h-4 w-4" />
                      </button>
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {pages > 1 && (
        <div className="flex items-center gap-2 text-sm text-gray-300">
          <button type="button" disabled={page <= 1} onClick={() => setPage(page - 1)} className="rounded-lg bg-white/5 px-3 py-1.5 hover:bg-white/10 disabled:opacity-40">
            {t('adminTextModeration.words.previous')}
          </button>
          <span>{t('adminTextModeration.words.pageOf', { page, pages })}</span>
          <button type="button" disabled={page >= pages} onClick={() => setPage(page + 1)} className="rounded-lg bg-white/5 px-3 py-1.5 hover:bg-white/10 disabled:opacity-40">
            {t('adminTextModeration.words.next')}
          </button>
        </div>
      )}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          create.mutate({ ...form, word: form.word.trim() });
        }}
        className="glass-panel space-y-3 rounded-xl border border-white/10 p-4"
      >
        <h3 className="font-semibold text-white">{t('adminTextModeration.words.addTitle')}</h3>
        <div className="flex flex-wrap items-end gap-3">
          <label className="flex flex-col gap-1 text-xs text-gray-400">
            {t('adminTextModeration.columns.word')}
            <input required maxLength={100} className={`${fieldClass} w-48 py-1.5`} value={form.word} onChange={(e) => setForm({ ...form, word: e.target.value })} />
          </label>
          <Dropdown
            className="w-36"
            label={t('adminTextModeration.words.languageColumn')}
            labelClassName="mb-1 block text-xs text-gray-400"
            size="sm"
            clearable={false}
            value={form.language}
            options={languageOptions}
            onChange={(value) => setForm({ ...form, language: value as ModerationWordInput['language'] })}
          />
          <Dropdown
            className="w-56"
            label={t('adminTextModeration.words.severityColumn')}
            labelClassName="mb-1 block text-xs text-gray-400"
            size="sm"
            clearable={false}
            value={form.severity}
            options={severityOptions}
            onChange={(value) => setForm({ ...form, severity: value as ModerationWordInput['severity'] })}
          />
          <button type="submit" disabled={create.isPending} className="rounded-lg bg-purple-600 px-4 py-1.5 text-sm text-white hover:bg-purple-500 disabled:opacity-50">
            {t('adminTextModeration.add')}
          </button>
        </div>
      </form>
      <ConfirmModal
        isOpen={deleteTarget !== null}
        onClose={() => setDeleteTarget(null)}
        onConfirm={() => deleteTarget && remove.mutate(deleteTarget.id)}
        title={t('adminTextModeration.words.deleteConfirmTitle')}
        message={t('adminTextModeration.words.deleteConfirmMessage', { word: deleteTarget?.word ?? '' })}
        isLoading={remove.isPending}
        variant="danger"
      />
    </div>
  );
}

const EMPTY_FORM: WordSubstituteInput = {
  word: '',
  native_languages: [],
  substitute_ru: '',
  substitute_en: '',
  substitute_zh: '',
};

function SubstitutesTable() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [form, setForm] = useState<WordSubstituteInput>(EMPTY_FORM);
  const [languagesText, setLanguagesText] = useState('');
  const [editingId, setEditingId] = useState<number | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<WordSubstitute | null>(null);
  const { data = [], isLoading } = useQuery({
    queryKey: ['admin-word-substitutes'],
    queryFn: textModerationAPI.listSubstitutes,
  });
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['admin-word-substitutes'] });
    queryClient.invalidateQueries({ queryKey: wordSubstitutesQueryKey });
  };
  const reset = () => {
    setForm(EMPTY_FORM);
    setLanguagesText('');
    setEditingId(null);
  };
  const onError = (error: unknown) =>
    toast.error(translateApiError(t, apiErrorDetail(error), t('adminTextModeration.saveError')));
  const save = useMutation({
    mutationFn: (payload: WordSubstituteInput) =>
      editingId === null
        ? textModerationAPI.createSubstitute(payload)
        : textModerationAPI.updateSubstitute(editingId, payload),
    onSuccess: () => {
      refresh();
      reset();
    },
    onError,
  });
  const remove = useMutation({
    mutationFn: (id: number) => textModerationAPI.deleteSubstitute(id),
    onSuccess: () => {
      refresh();
      setDeleteTarget(null);
    },
    onError,
  });

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    save.mutate({
      ...form,
      native_languages: languagesText.split(/[\s,]+/).map((code) => code.trim().toLowerCase()).filter(Boolean),
    });
  };
  const edit = (item: WordSubstitute) => {
    setEditingId(item.id);
    setForm({
      word: item.word,
      native_languages: item.native_languages,
      substitute_ru: item.substitute_ru,
      substitute_en: item.substitute_en,
      substitute_zh: item.substitute_zh,
    });
    setLanguagesText(item.native_languages.join(', '));
  };
  const input = inputClass;

  return (
    <div className="space-y-4">
      <p className="max-w-3xl text-sm text-gray-400">{t('adminTextModeration.substitutesHint')}</p>
      <div className="overflow-x-auto rounded-xl border border-white/10">
        <table className="min-w-full text-sm">
          <thead className="bg-white/5 text-left text-gray-400">
            <tr>
              <th className="px-3 py-2 font-medium">{t('adminTextModeration.columns.word')}</th>
              <th className="px-3 py-2 font-medium">{t('adminTextModeration.columns.native')}</th>
              <th className="px-3 py-2 font-medium">ru</th>
              <th className="px-3 py-2 font-medium">en</th>
              <th className="px-3 py-2 font-medium">zh</th>
              <th className="px-3 py-2" />
            </tr>
          </thead>
          <tbody>
            {isLoading && (
              <tr><td colSpan={6} className="px-3 py-4 text-gray-400">{t('common.loading')}</td></tr>
            )}
            {data.map((item) => (
              <tr key={item.id} className="border-t border-white/10 text-white">
                <td className="px-3 py-2 font-medium">{item.word}</td>
                <td className="px-3 py-2 text-gray-300">{item.native_languages.join(', ') || '—'}</td>
                <td className="px-3 py-2">{item.substitute_ru}</td>
                <td className="px-3 py-2">{item.substitute_en}</td>
                <td className="px-3 py-2">{item.substitute_zh}</td>
                <td className="px-3 py-2">
                  <div className="flex justify-end gap-1">
                    <button type="button" onClick={() => edit(item)} title={t('adminTextModeration.edit')} className="rounded p-1.5 text-gray-300 hover:bg-white/10">
                      <Pencil className="h-4 w-4" />
                    </button>
                    <button type="button" onClick={() => setDeleteTarget(item)} title={t('adminTextModeration.delete')} className="rounded p-1.5 text-red-300 hover:bg-white/10">
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <form onSubmit={submit} className="glass-panel space-y-3 rounded-xl border border-white/10 p-4">
        <h3 className="font-semibold text-white">
          {editingId === null ? t('adminTextModeration.addTitle') : t('adminTextModeration.editTitle', { word: form.word })}
        </h3>
        <div className="flex flex-wrap gap-3">
          <label className="flex flex-col gap-1 text-xs text-gray-400">
            {t('adminTextModeration.columns.word')}
            <input required maxLength={100} className={`${input} w-40`} value={form.word} onChange={(e) => setForm({ ...form, word: e.target.value })} placeholder="negro" />
          </label>
          <label className="flex flex-col gap-1 text-xs text-gray-400">
            {t('adminTextModeration.columns.native')}
            <input className={`${input} w-32`} value={languagesText} onChange={(e) => setLanguagesText(e.target.value)} placeholder="es, pt" />
          </label>
          {(['ru', 'en', 'zh'] as const).map((language) => (
            <label key={language} className="flex flex-col gap-1 text-xs text-gray-400">
              {t(`adminTextModeration.columns.${language}`)}
              <input
                required
                maxLength={100}
                className={`${input} w-36`}
                value={form[`substitute_${language}`]}
                onChange={(e) => setForm({ ...form, [`substitute_${language}`]: e.target.value })}
              />
            </label>
          ))}
        </div>
        <div className="flex gap-2">
          <button type="submit" disabled={save.isPending} className="rounded-lg bg-purple-600 px-4 py-2 text-sm text-white hover:bg-purple-500 disabled:opacity-50">
            {editingId === null ? t('adminTextModeration.add') : t('common.save')}
          </button>
          {editingId !== null && (
            <button type="button" onClick={reset} className="rounded-lg bg-white/5 px-4 py-2 text-sm text-gray-300 hover:bg-white/10">
              {t('common.cancel')}
            </button>
          )}
        </div>
      </form>
      <ConfirmModal
        isOpen={deleteTarget !== null}
        onClose={() => setDeleteTarget(null)}
        onConfirm={() => deleteTarget && remove.mutate(deleteTarget.id)}
        title={t('adminTextModeration.deleteConfirmTitle')}
        message={t('adminTextModeration.deleteConfirmMessage', { word: deleteTarget?.word ?? '' })}
        isLoading={remove.isPending}
        variant="danger"
      />
    </div>
  );
}
