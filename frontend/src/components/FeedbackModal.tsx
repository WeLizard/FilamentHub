/** Модалка обратной связи для бетатестеров и пользователей */

import { useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import type { AxiosError } from 'axios';
import { X, Send, Bug, Lightbulb, HelpCircle, MessageSquare, Loader2, Paperclip, ArrowLeft, ChevronLeft, ChevronRight } from 'lucide-react';
import { feedbackAPI } from '../api/client';
import { translateApiError } from '../utils/translateApiError';
import { requestPluginDiagnosticLog } from '../utils/pluginBridge';
import { formatMediumDateTime } from '../utils/formatDate';
import type { Feedback, FeedbackType } from '../types/api';
import { useAuth } from '../contexts/AuthContext';
import { ModalOverlay } from './ModalOverlay';
import { EmojiPicker } from './EmojiPicker';
import { NeiriEmojiText } from './NeiriEmoji';
import { FeedbackImageButton, FeedbackImageDropZone, FeedbackImageList } from './FeedbackImagePicker';
import { useFeedbackImages } from '../hooks/useFeedbackImages';
import { FeedbackThreadView } from './FeedbackThreadView';

interface FeedbackModalProps {
  isOpen: boolean;
  onClose: () => void;
  /** Предзаполнение, когда обращение открывают из конкретного места. */
  initialType?: FeedbackType;
  initialSubject?: string;
  initialMessage?: string;
  source?: string;
  /** Attach the OrcaSlicer plugin log; only meaningful inside the plugin. */
  attachPluginLog?: boolean;
  /** Show the user's requests hub for a general feedback entry point. */
  showHub?: boolean;
}

type FeedbackHubView = 'list' | 'create' | 'thread';

function FeedbackHubList({
  userId,
  onSelect,
  onCreate,
}: {
  userId: number;
  onSelect: (feedbackId: number) => void;
  onCreate: () => void;
}) {
  const { t } = useTranslation();
  const [page, setPage] = useState(1);
  const query = useQuery({
    queryKey: ['my-feedback', userId, page, 50],
    queryFn: () => feedbackAPI.listMy({ page, size: 50 }),
    retry: false,
  });

  if (query.isError) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center">
        <p className="max-w-sm text-sm text-slate-300">{t('feedbackHub.loadError')}</p>
        <button
          type="button"
          onClick={() => void query.refetch()}
          className="rounded-lg border border-white/15 px-3 py-2 text-sm text-white transition hover:bg-white/10"
        >
          {t('feedbackHub.retry')}
        </button>
      </div>
    );
  }

  if (query.isLoading) {
    return (
      <div className="flex min-h-48 flex-1 items-center justify-center text-purple-200" role="status">
        <Loader2 className="h-6 w-6 animate-spin" />
        <span className="sr-only">{t('feedbackHub.loading')}</span>
      </div>
    );
  }

  const items = query.data?.items ?? [];
  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto px-4 py-4 md:px-6 custom-scrollbar">
      {items.length === 0 ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-3 py-10 text-center">
          <MessageSquare className="h-9 w-9 text-purple-300" />
          <p className="max-w-sm text-sm text-slate-300">{t('feedbackHub.empty')}</p>
          <button
            type="button"
            onClick={onCreate}
            className="rounded-lg bg-purple-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-purple-500"
          >
            {t('feedbackHub.newRequest')}
          </button>
        </div>
      ) : (
        <>
          <ul className="space-y-2">
            {items.map((item: Feedback) => {
              const fromSupport = Boolean(item.last_message_from_support);
              // A finished thread needs no nudge; an open one with an answer does.
              const answered = fromSupport && item.status !== 'resolved' && item.status !== 'closed';
              return (
                <li key={item.id}>
                  <button
                    type="button"
                    onClick={() => onSelect(item.id)}
                    className={`flex w-full flex-col gap-2 rounded-xl border p-4 text-left transition hover:bg-white/[0.07] sm:flex-row sm:items-start sm:justify-between ${
                      answered
                        ? 'border-cyan-300/30 bg-cyan-400/[0.06] hover:border-cyan-300/50'
                        : 'border-white/10 bg-white/[0.04] hover:border-purple-300/30'
                    }`}
                  >
                    <span className="min-w-0 flex-1">
                      <span className="block break-words font-medium text-white">{item.subject}</span>
                      <span className="mt-1 block line-clamp-2 text-sm leading-5 text-slate-400">
                        <span className={fromSupport ? 'text-cyan-200' : 'text-purple-200'}>
                          {fromSupport ? t('feedbackThread.support') : t('feedbackThread.you')}:
                        </span>{' '}
                        <NeiriEmojiText text={item.last_message || item.message} />
                      </span>
                      <span className="mt-2 block text-xs text-slate-500">#{item.id} · {formatMediumDateTime(item.updated_at)}</span>
                    </span>
                    <span className="flex shrink-0 flex-wrap items-center gap-2">
                      {answered && (
                        <span className="inline-flex w-fit items-center rounded-full border border-cyan-300/30 bg-cyan-400/10 px-2.5 py-1 text-xs font-medium text-cyan-100">
                          {t('feedbackHub.supportReplied')}
                        </span>
                      )}
                      <span className="inline-flex w-fit items-center rounded-full border border-white/10 bg-black/20 px-2.5 py-1 text-xs text-slate-300">
                        {t(`feedbackThread.status.${item.status}`)}
                      </span>
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
          {query.data && query.data.pages > 1 && (
            <div className="mt-4 flex items-center justify-between gap-3 border-t border-white/10 pt-3">
              <button
                type="button"
                onClick={() => setPage((current) => Math.max(1, current - 1))}
                disabled={page <= 1}
                aria-label={t('feedbackHub.previousPage')}
                className="inline-flex min-h-10 items-center gap-1 rounded-lg px-3 text-sm text-slate-200 hover:bg-white/10 disabled:opacity-40"
              >
                <ChevronLeft className="h-4 w-4" />{t('feedbackHub.previousPage')}
              </button>
              <span className="text-xs text-slate-400">{page} / {query.data.pages}</span>
              <button
                type="button"
                onClick={() => setPage((current) => Math.min(query.data?.pages ?? current, current + 1))}
                disabled={page >= query.data.pages}
                aria-label={t('feedbackHub.nextPage')}
                className="inline-flex min-h-10 items-center gap-1 rounded-lg px-3 text-sm text-slate-200 hover:bg-white/10 disabled:opacity-40"
              >
                {t('feedbackHub.nextPage')}<ChevronRight className="h-4 w-4" />
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}

type PluginLogState =
  | { status: 'idle' | 'loading' | 'unavailable' }
  | { status: 'ready'; text: string };

interface FeedbackTypeInfo {
  value: FeedbackType;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  description: string;
  subjectPlaceholder: string;
  messagePlaceholder: string;
  instructions: string;
}

export const FeedbackModal: React.FC<FeedbackModalProps> = ({
  isOpen,
  onClose,
  initialType,
  initialSubject,
  initialMessage,
  source,
  attachPluginLog = false,
  showHub = false,
}) => {
  const { t } = useTranslation();
  const { user } = useAuth();
  const [hubView, setHubView] = useState<FeedbackHubView>('create');
  const [selectedFeedbackId, setSelectedFeedbackId] = useState<number | null>(null);
  const FEEDBACK_TYPES: FeedbackTypeInfo[] = [
    {
      value: 'bug',
      label: t('feedback.types.bug.label'),
      icon: Bug,
      description: t('feedback.types.bug.description'),
      subjectPlaceholder: t('feedback.types.bug.subjectPlaceholder'),
      messagePlaceholder: t('feedback.types.bug.messagePlaceholder'),
      instructions: t('feedback.types.bug.instructions'),
    },
    {
      value: 'feature',
      label: t('feedback.types.feature.label'),
      icon: Lightbulb,
      description: t('feedback.types.feature.description'),
      subjectPlaceholder: t('feedback.types.feature.subjectPlaceholder'),
      messagePlaceholder: t('feedback.types.feature.messagePlaceholder'),
      instructions: t('feedback.types.feature.instructions'),
    },
    {
      value: 'question',
      label: t('feedback.types.question.label'),
      icon: HelpCircle,
      description: t('feedback.types.question.description'),
      subjectPlaceholder: t('feedback.types.question.subjectPlaceholder'),
      messagePlaceholder: t('feedback.types.question.messagePlaceholder'),
      instructions: t('feedback.types.question.instructions'),
    },
    {
      value: 'other',
      label: t('feedback.types.other.label'),
      icon: MessageSquare,
      description: t('feedback.types.other.description'),
      subjectPlaceholder: t('feedback.types.other.subjectPlaceholder'),
      messagePlaceholder: t('feedback.types.other.messagePlaceholder'),
      instructions: t('feedback.types.other.instructions'),
    },
  ];
  
  const [type, setType] = useState<FeedbackType>(initialType ?? 'bug');
  const [subject, setSubject] = useState(initialSubject ?? '');
  const [message, setMessage] = useState(initialMessage ?? '');
  const [images, setImages] = useState<File[]>([]);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState(false);
  const [pluginLog, setPluginLog] = useState<PluginLogState>({
    status: attachPluginLog && !showHub ? 'loading' : 'idle',
  });
  const [includePluginLog, setIncludePluginLog] = useState(attachPluginLog && !showHub);
  const [pluginLogExpanded, setPluginLogExpanded] = useState(false);
  const [pluginLogRemoved, setPluginLogRemoved] = useState(false);
  const messageRef = useRef<HTMLTextAreaElement>(null);
  const imageIntake = useFeedbackImages(images, setImages, isSubmitting);

  useEffect(() => {
    if (!isOpen || !attachPluginLog || !includePluginLog || (showHub && hubView !== 'create')) return undefined;
    let cancelled = false;
    void requestPluginDiagnosticLog().then((text) => {
      if (cancelled) return;
      setPluginLog(text ? { status: 'ready', text } : { status: 'unavailable' });
    });
    return () => {
      cancelled = true;
    };
  }, [isOpen, attachPluginLog, includePluginLog, showHub, hubView]);

  // Получаем текущий тип обратной связи
  const currentTypeInfo = FEEDBACK_TYPES.find(t => t.value === type) || FEEDBACK_TYPES[0];

  // Показываем модалку только для авторизованных пользователей
  if (!isOpen || !user) return null;

  const attachedPluginLog = includePluginLog && pluginLog.status === 'ready' && !pluginLogRemoved ? pluginLog.text : null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!user) {
      setError(t('feedbackHub.signInRequired'));
      return;
    }
    if (pluginLog.status === 'loading') return;
    setError(null);
    setIsSubmitting(true);

    try {
      const payload = {
        type,
        subject: subject.trim(),
        message: message.trim(),
        email: null, // Email не нужен для авторизованных пользователей
        source: source ?? null,
        plugin_log: attachedPluginLog,
      };
      if (images.length) await feedbackAPI.createWithImages({ payload, images });
      else await feedbackAPI.create(payload);

      setSuccess(true);
      // Очищаем форму
      setTimeout(() => {
        setSubject('');
        setMessage('');
        setImages([]);
        setType('bug');
        setSuccess(false);
        onClose();
      }, 2000);
    } catch (err: unknown) {
      console.error('Feedback submission error:', err);
      const detail = (err as AxiosError<{ detail?: unknown }>).response?.data?.detail;
      setError(translateApiError(t, detail, t('feedback.sendError')));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleTypeChange = (newType: FeedbackType) => {
    setType(newType);
    // Очищаем сообщение при смене типа, чтобы показать новый плейсхолдер
    if (message.trim() === '') {
      setMessage('');
    }
  };

  return (
    <ModalOverlay onClose={onClose} className="!bg-black/60">
      <div
        className={`bg-gradient-to-br from-gray-900 to-gray-800 rounded-t-2xl md:rounded-2xl shadow-2xl border-t md:border border-white/20 w-full ${showHub ? 'md:max-w-3xl' : 'md:max-w-2xl'} ${showHub && hubView === 'thread' ? 'h-[min(760px,90dvh)] max-h-[90dvh]' : 'max-h-[90vh]'} overflow-hidden flex flex-col`}
        onClick={(e) => e.stopPropagation()}
      >
          {/* Header */}
          <div className={`flex items-center justify-between gap-3 border-b border-white/10 px-4 md:px-6 ${showHub && hubView === 'thread' ? 'min-h-12 py-1.5' : 'items-start pt-4 pb-3 md:pt-6 md:pb-4'}`}>
            {showHub && hubView === 'thread' ? (
              <button
                type="button"
                onClick={() => setHubView('list')}
                className="inline-flex min-h-10 items-center gap-2 rounded-lg px-2 text-sm text-purple-200 hover:bg-white/10"
              >
                <ArrowLeft className="h-4 w-4" />{t('feedbackHub.backToList')}
              </button>
            ) : (
              <div>
                <h2 className="text-lg md:text-2xl font-semibold text-white">
                  {showHub ? t('feedbackHub.title') : t('feedback.title')}
                </h2>
                <p className="mt-0.5 text-xs text-gray-400 md:mt-1 md:text-sm">
                  {showHub ? t('feedbackHub.subtitle') : t('feedback.subtitle')}
                </p>
              </div>
            )}
            <button
              type="button"
              onClick={onClose}
              aria-label={t('common.close')}
              className="grid h-10 w-10 flex-none place-items-center rounded-lg text-gray-400 transition-colors hover:bg-white/10 hover:text-white"
              disabled={isSubmitting}
            >
              <X className="h-5 w-5" />
            </button>
          </div>

          {showHub && hubView !== 'thread' && (
            <div role="tablist" aria-label={t('feedbackHub.navigation')} className="flex gap-2 border-b border-white/10 px-4 py-2 md:px-6">
              <button
                type="button"
                role="tab"
                aria-selected={hubView === 'create'}
                onClick={() => setHubView('create')}
                className={`min-h-10 rounded-lg px-3 py-2 text-sm font-medium transition ${hubView === 'create' ? 'bg-purple-500/20 text-white' : 'text-slate-300 hover:bg-white/10'}`}
              >
                {t('feedbackHub.newRequest')}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={hubView === 'list'}
                onClick={() => setHubView('list')}
                className={`min-h-10 rounded-lg px-3 py-2 text-sm font-medium transition ${hubView === 'list' ? 'bg-purple-500/20 text-white' : 'text-slate-300 hover:bg-white/10'}`}
              >
                {t('feedbackHub.myRequests')}
              </button>
            </div>
          )}

          {showHub && user && hubView === 'list' && (
            <FeedbackHubList
              userId={user.id}
              onSelect={(feedbackId) => {
                setSelectedFeedbackId(feedbackId);
                setHubView('thread');
              }}
              onCreate={() => setHubView('create')}
            />
          )}

          {showHub && hubView === 'thread' && selectedFeedbackId !== null && (
            <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
              <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
                <FeedbackThreadView
                  feedbackId={selectedFeedbackId}
                  compact
                  attachPluginLog={attachPluginLog}
                />
              </div>
            </div>
          )}

          {(!showHub || hubView === 'create') && (
          <>
          {/* Content */}
          <form onSubmit={handleSubmit} className="flex-1 overflow-y-auto px-4 md:px-6 py-3 md:py-4 space-y-3 md:space-y-4 custom-scrollbar">
            {success ? (
              <div className="bg-green-500/20 border border-green-500/40 rounded-xl p-4 text-center">
                <div className="text-green-400 font-medium mb-1">{t('feedback.thankYou')}</div>
                <div className="text-sm text-gray-300">{t('feedback.messageSent')}</div>
              </div>
            ) : (
              <>
                {/* Type Selection */}
                <div>
                  <label className="block text-xs md:text-sm font-medium text-gray-300 mb-2">
                    {t('feedback.typeLabel')} *
                  </label>
                  {/* Мобильная версия: компактные кнопки 2x2 */}
                  <div className="grid grid-cols-2 gap-2 md:hidden">
                    {FEEDBACK_TYPES.map(({ value, label, icon: Icon }) => (
                      <button
                        key={value}
                        type="button"
                        onClick={() => handleTypeChange(value)}
                        className={`flex items-center justify-center gap-2 p-2.5 rounded-lg border transition-all ${
                          type === value
                            ? 'border-purple-500 bg-purple-500/20 text-white'
                            : 'border-white/10 bg-white/5 text-gray-300 hover:bg-white/10 active:bg-white/15'
                        }`}
                      >
                        <Icon className={`w-4 h-4 flex-shrink-0 ${type === value ? 'text-purple-400' : 'text-gray-400'}`} />
                        <span className="font-medium text-xs">{label}</span>
                      </button>
                    ))}
                  </div>
                  {/* Десктопная версия: полные кнопки с описаниями */}
                  <div className="hidden md:grid grid-cols-2 gap-2">
                    {FEEDBACK_TYPES.map(({ value, label, icon: Icon, description }) => (
                      <button
                        key={value}
                        type="button"
                        onClick={() => handleTypeChange(value)}
                        className={`flex items-start gap-3 p-3 rounded-lg border transition-all text-left ${
                          type === value
                            ? 'border-purple-500 bg-purple-500/20 text-white'
                            : 'border-white/10 bg-white/5 text-gray-300 hover:bg-white/10 hover:border-white/20'
                        }`}
                      >
                        <Icon className={`w-5 h-5 mt-0.5 flex-shrink-0 ${type === value ? 'text-purple-400' : 'text-gray-400'}`} />
                        <div>
                          <div className="font-medium text-sm">{label}</div>
                          <div className="text-xs text-gray-400 mt-0.5">{description}</div>
                        </div>
                      </button>
                    ))}
                  </div>
                  
                  {/* Инструкции для выбранного типа */}
                  {currentTypeInfo.instructions && (
                    <div className="mt-2 p-3 bg-blue-500/10 border border-blue-500/30 rounded-lg">
                      <p className="text-xs text-blue-300">{currentTypeInfo.instructions}</p>
                    </div>
                  )}
                </div>

                {/* Subject */}
                <div>
                  <label htmlFor="feedback-subject" className="block text-xs md:text-sm font-medium text-gray-300 mb-1.5 md:mb-2">
                    {t('feedback.subjectLabel')} *
                  </label>
                  <input
                    id="feedback-subject"
                    type="text"
                    value={subject}
                    onChange={(e) => setSubject(e.target.value)}
                    required
                    maxLength={200}
                    placeholder={currentTypeInfo.subjectPlaceholder}
                    className="w-full px-3 md:px-4 py-2.5 md:py-2 bg-white/5 border border-white/10 rounded-lg text-sm md:text-base text-white placeholder-gray-500 focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent"
                    disabled={isSubmitting}
                  />
                </div>

                {/* Message */}
                <FeedbackImageDropZone intake={imageIntake} className="space-y-3 md:space-y-4">
                  <div>
                    <label htmlFor="feedback-message" className="block text-xs md:text-sm font-medium text-gray-300 mb-1.5 md:mb-2">
                      {t('feedback.messageLabel')} *
                    </label>
                    <textarea
                      ref={messageRef}
                      id="feedback-message"
                      value={message}
                      onChange={(e) => setMessage(e.target.value)}
                      required
                      maxLength={10000}
                      rows={5}
                      placeholder={currentTypeInfo.messagePlaceholder}
                      className="w-full px-3 md:px-4 py-2.5 md:py-2 bg-white/5 border border-white/10 rounded-lg text-sm md:text-base text-white placeholder-gray-500 focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent resize-none custom-scrollbar md:font-mono"
                      disabled={isSubmitting}
                    />
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <FeedbackImageButton files={images} intake={imageIntake} />
                    <EmojiPicker
                      textareaRef={messageRef}
                      value={message}
                      onChange={setMessage}
                      maxLength={10000}
                      disabled={isSubmitting}
                    />
                    <span className="text-xs text-gray-500">
                      {t('feedback.imageTypes')} {t('feedback.imagePasteHint')}
                    </span>
                  </div>
                  <FeedbackImageList files={images} intake={imageIntake} />
                </FeedbackImageDropZone>

                {showHub && attachPluginLog && (
                  <div className="space-y-1 rounded-lg border border-white/10 bg-white/5 px-3 py-2">
                    <label htmlFor="feedback-plugin-log" className="inline-flex min-h-10 cursor-pointer items-center gap-2 text-sm text-gray-200">
                      <input
                        id="feedback-plugin-log"
                        type="checkbox"
                        checked={includePluginLog}
                        disabled={isSubmitting}
                        onChange={(event) => {
                          const checked = event.currentTarget.checked;
                          setIncludePluginLog(checked);
                          setPluginLog((current) => {
                            if (!checked && current.status === 'loading') return { status: 'idle' };
                            if (checked && (current.status === 'idle' || current.status === 'unavailable')) return { status: 'loading' };
                            return current;
                          });
                        }}
                        className="h-4 w-4 accent-purple-500"
                      />
                      {t('feedbackThread.attachPluginLog')}
                    </label>
                    {includePluginLog && pluginLog.status === 'loading' && (
                      <p className="text-xs text-slate-400">{t('feedback.pluginLog.loading')}</p>
                    )}
                    {includePluginLog && pluginLog.status === 'ready' && (
                      <p className="text-xs text-slate-400">{t('feedback.pluginLog.privacy')}</p>
                    )}
                    {includePluginLog && pluginLog.status === 'unavailable' && (
                      <p className="text-xs text-slate-400">{t('feedback.pluginLog.unavailable')}</p>
                    )}
                  </div>
                )}

                {attachPluginLog && !showHub && (
                  <div className="rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-xs text-gray-300">
                    {pluginLog.status === 'loading' ? (
                      <span className="inline-flex items-center gap-2">
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        {t('feedback.pluginLog.loading')}
                      </span>
                    ) : pluginLog.status !== 'ready' ? (
                      <span>{t('feedback.pluginLog.unavailable')}</span>
                    ) : pluginLogRemoved ? (
                      <span className="flex items-center justify-between gap-2">
                        {t('feedback.pluginLog.removed')}
                        <button
                          type="button"
                          onClick={() => setPluginLogRemoved(false)}
                          className="shrink-0 font-medium text-purple-300 hover:text-purple-200"
                        >
                          {t('feedback.pluginLog.restore')}
                        </button>
                      </span>
                    ) : (
                      <>
                        <div className="flex items-center gap-2">
                          <Paperclip className="h-3.5 w-3.5 shrink-0 text-gray-400" />
                          <span className="min-w-0 flex-1 truncate">
                            {t('feedback.pluginLog.attached', {
                              size: Math.max(1, Math.round(new Blob([pluginLog.text]).size / 1024)),
                            })}
                          </span>
                          <button
                            type="button"
                            onClick={() => setPluginLogExpanded((expanded) => !expanded)}
                            className="shrink-0 font-medium text-purple-300 hover:text-purple-200"
                          >
                            {pluginLogExpanded ? t('feedback.pluginLog.hide') : t('feedback.pluginLog.show')}
                          </button>
                          <button
                            type="button"
                            onClick={() => setPluginLogRemoved(true)}
                            aria-label={t('feedback.pluginLog.remove')}
                            title={t('feedback.pluginLog.remove')}
                            className="shrink-0 text-gray-400 hover:text-white"
                          >
                            <X className="h-3.5 w-3.5" />
                          </button>
                        </div>
                        <p className="mt-1 text-[11px] text-gray-500">{t('feedback.pluginLog.privacy')}</p>
                        {pluginLogExpanded && (
                          <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap break-words rounded bg-black/30 p-2 font-mono text-[11px] text-gray-400 custom-scrollbar">
                            {pluginLog.text}
                          </pre>
                        )}
                      </>
                    )}
                  </div>
                )}

                {/* Error */}
                {error && (
                  <div className="bg-red-500/20 border border-red-500/40 rounded-lg p-3 text-red-400 text-sm">
                    {error}
                  </div>
                )}
              </>
            )}
          </form>

          {/* Footer */}
          {!success && (
            <div className="flex flex-col-reverse sm:flex-row items-stretch sm:items-center justify-end gap-2 sm:gap-3 px-4 md:px-6 py-3 md:py-4 border-t border-white/10">
              <button
                type="button"
                onClick={onClose}
                className="px-4 py-2.5 sm:py-2 rounded-lg border border-white/20 text-sm text-gray-300 hover:bg-white/10 active:bg-white/15 transition-all"
                disabled={isSubmitting}
              >
                {t('feedback.cancel')}
              </button>
              <button
                type="submit"
                onClick={handleSubmit}
                disabled={
                  isSubmitting
                  || !user
                  || !subject.trim()
                  || !message.trim()
                  || pluginLog.status === 'loading'
                }
                className="px-4 py-2.5 sm:py-2 rounded-lg bg-purple-600 hover:bg-purple-700 active:bg-purple-800 text-white text-sm font-medium transition-all disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-2"
              >
                {isSubmitting ? (
                  <>
                    <div className="w-4 h-4 border-2 border-white/30 border-t-white rounded-full animate-spin" />
                    <span>{t('feedback.sending')}</span>
                  </>
                ) : (
                  <>
                    <Send className="w-4 h-4" />
                    <span>{t('feedback.send')}</span>
                  </>
                )}
              </button>
            </div>
          )}
          </>
          )}
        </div>
    </ModalOverlay>
  );
};
