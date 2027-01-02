/** Модальное окно авторизации */

import { useState, useEffect, useRef, FormEvent } from 'react';
import { Mail, Lock, LogIn, UserPlus, User, X, Check, Eye, EyeOff, AlertCircle, KeyRound, Loader2 } from 'lucide-react';
import { useAuth } from '../contexts/AuthContext';
import { authAPI } from '../api/client';
import { Recaptcha } from './Captcha';
import { getRecaptchaToken } from '../utils/recaptcha';
import { ForgotPasswordModal } from './ForgotPasswordModal';
import { ModalOverlay } from './ModalOverlay';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { translateApiError } from '../utils/translateApiError';
import { rememberAuthReturnTo } from '../utils/authReturn';
import { isPluginEmbed, startPluginOAuth } from '../utils/pluginBridge';
import type { AuthMethods, LegalRequirements } from '../types/api';
import { GoogleOAuthIcon, YandexOAuthIcon } from './serviceIcons';
import { apiErrorDetail, asApiError } from '../utils/apiErrorDetail';

interface AuthModalProps {
  isOpen: boolean;
  onClose: () => void;
  onAuthenticated?: () => void;
  initialMode?: 'login' | 'register';
  brandInviteToken?: string;
}

export const AuthModal: React.FC<AuthModalProps> = ({ isOpen, onClose, onAuthenticated, initialMode = 'login', brandInviteToken }) => {
  const { t, i18n } = useTranslation();
  const [authMode, setAuthMode] = useState<'login' | 'register'>(initialMode);
  const [oauthLoading, setOauthLoading] = useState<'google' | 'yandex' | null>(null);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const [username, setUsername] = useState('');
  const [termsAccepted, setTermsAccepted] = useState(false);
  const [personalDataConsent, setPersonalDataConsent] = useState(false);
  const language = i18n.resolvedLanguage || i18n.language;
  const [legal, setLegal] = useState<{ language: string; data: LegalRequirements } | null>(null);
  const legalRequirements = legal?.language === language ? legal.data : null;
  const [authMethods, setAuthMethods] = useState<AuthMethods | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [isForgotPasswordModalOpen, setIsForgotPasswordModalOpen] = useState(false);
  // Встроенный WebView блокирует страницы согласия Google/Yandex, поэтому в
  // плагине OAuth уходит в системный браузер; сайт ждёт одноразовый server handoff.
  const [oauthExternalPending, setOauthExternalPending] = useState(false);
  const oauthAbortRef = useRef<AbortController | null>(null);

  const { login, loginWithToken, register, user } = useAuth();
  const isOauthBusy = oauthLoading !== null;

  // Проверка сложности пароля
  const getPasswordStrength = (pwd: string): { strength: number; label: string; color: string } => {
    if (!pwd) return { strength: 0, label: '', color: '' };
    
    let strength = 0;
    if (pwd.length >= 8) strength++;
    if (pwd.length >= 12) strength++;
    if (/[a-z]/.test(pwd)) strength++;
    if (/[A-Z]/.test(pwd)) strength++;
    if (/[0-9]/.test(pwd)) strength++;
    if (/[^a-zA-Z0-9]/.test(pwd)) strength++;

    if (strength <= 2) return { strength, label: t('authModal.password_strength_weak'), color: 'text-red-400' };
    if (strength <= 4) return { strength, label: t('authModal.password_strength_medium'), color: 'text-yellow-400' };
    return { strength, label: t('authModal.password_strength_strong'), color: 'text-green-400' };
  };

  const passwordStrength = getPasswordStrength(password);

  // Some pages keep this component mounted between openings. Preserve the
  // draft, but never reuse an old request or a previous provider list.
  const [wasOpen, setWasOpen] = useState(isOpen);
  if (wasOpen !== isOpen) {
    setWasOpen(isOpen);
    setError(null);
    setIsLoading(false);
    setOauthLoading(null);
    setOauthExternalPending(false);
    setAuthMethods(null);
    setLegal(null);
  }

  useEffect(() => {
    if (!isOpen) return;
    let cancelled = false;
    void authAPI.getAuthMethods()
      .then((methods) => {
        if (!cancelled) {
          setAuthMethods(methods);
        }
      })
      .catch(() => {
        // Local login remains available. OAuth stays fail-closed when the
        // server capability document cannot be loaded.
      });
    return () => {
      cancelled = true;
      oauthAbortRef.current?.abort();
      oauthAbortRef.current = null;
    };
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen || authMode !== 'register') {
      return;
    }

    let cancelled = false;
    void authAPI.getLegalRequirements()
      .then((requirements) => {
        if (!cancelled) {
          setLegal({ language, data: requirements });
        }
      })
      .catch(() => {
        if (!cancelled) {
          setError(t('authModal.error_legal_documents_unavailable'));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [isOpen, authMode, language, t]);

  // Внешний OAuth завершился и server handoff вернул сессию — закрываем модалку.
  useEffect(() => {
    if (oauthExternalPending && user) {
      (onAuthenticated ?? onClose)();
    }
  }, [oauthExternalPending, user, onClose, onAuthenticated]);

  if (!isOpen) return null;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setIsLoading(true);

    try {
      if (authMode === 'login') {
        await login(email, password);
        // Закрываем модалку только при успешном логине
        (onAuthenticated ?? onClose)();
        setEmail('');
        setPassword('');
        setIsLoading(false);
        setError(null); // Очищаем ошибки при успехе
      } else {
        // Валидация без очистки полей
        if (!termsAccepted || !personalDataConsent) {
          setError(t('authModal.error_agree_terms'));
          setIsLoading(false);
          return;
        }
        if (!legalRequirements) {
          setError(t('authModal.error_legal_documents_unavailable'));
          setIsLoading(false);
          return;
        }
        if (password !== confirmPassword) {
          setError(t('authModal.error_passwords_mismatch'));
          setIsLoading(false);
          return;
        }
        if (password.length < 8) {
          setError(t('authModal.error_password_too_short'));
          setIsLoading(false);
          return;
        }
        if (!/[a-zA-Zа-яА-ЯёЁ]/.test(password)) {
          setError(t('authModal.error_password_no_letter'));
          setIsLoading(false);
          return;
        }
        if (!/\d/.test(password)) {
          setError(t('authModal.error_password_no_digit'));
          setIsLoading(false);
          return;
        }
        
        // Re-read the server policy at submit time so an already open modal
        // observes an operational Google-services shutdown immediately.
        const currentAuthMethods = await authAPI.getAuthMethods();
        setAuthMethods(currentAuthMethods);
        const freshRecaptchaToken = currentAuthMethods.registration_captcha === 'recaptcha'
          ? await getRecaptchaToken('register')
          : null;

        // Все проверки пройдены - регистрируем со свежим reCAPTCHA токеном
        await register({
          ...(brandInviteToken && { brand_invite_token: brandInviteToken }),
          email,
          username,
          password,
          role: 'user',
          recaptcha_token: freshRecaptchaToken ?? undefined,
          terms_accepted: true,
          personal_data_consent: true,
          terms_version: legalRequirements.terms_version,
          personal_data_consent_version: legalRequirements.personal_data_consent_version,
          privacy_policy_version: legalRequirements.privacy_policy_version,
          legal_language: (i18n.resolvedLanguage || i18n.language || 'en').slice(0, 2).toLowerCase(),
          legal_pack: legalRequirements.legal_pack,
        });
        
        // Успешная регистрация - закрываем модальное окно
        (onAuthenticated ?? onClose)();
        
        // Очищаем поля только после успешной регистрации
        setEmail('');
        setPassword('');
        setConfirmPassword('');
        setUsername('');
        setTermsAccepted(false);
        setPersonalDataConsent(false);
        setIsLoading(false);
      }
    } catch (err) {
      const apiErr = asApiError(err);
      if (apiErr?.registrationSucceeded) {
        setAuthMode('login');
        setLegal(null);
        setConfirmPassword('');
        setTermsAccepted(false);
        setPersonalDataConsent(false);
        setError(t('authModal.registration_succeeded_login_required'));
        setIsLoading(false);
        return;
      }
      const fallback = authMode === 'login'
        ? t('authModal.error_login_failed')
        : t('authModal.error_register_failed');

      let errorMessage = fallback;

      if (apiErr.response) {
        const status = apiErr.response.status;
        const detail = apiErr.response.data?.detail;

        errorMessage = translateApiError(t, detail, fallback);

        if (status === 401) {
          setPassword('');
        }
      } else if (apiErr.request) {
        errorMessage = t('authModal.error_no_connection');
      } else if (apiErr.message) {
        errorMessage = apiErr.message;
      }

      setError(errorMessage);
      setIsLoading(false);
    }
  };

  const handleOAuthLogin = async (provider: 'google' | 'yandex') => {
    setError(null);
    if (isPluginEmbed()) {
      oauthAbortRef.current?.abort();
      const controller = new AbortController();
      oauthAbortRef.current = controller;
      setOauthExternalPending(true);
      setOauthLoading(provider);
      try {
        const tokens = await startPluginOAuth(provider, authAPI, controller.signal);
        await loginWithToken(tokens.accessToken, tokens.refreshToken);
      } catch (err) {
        const apiErr = asApiError(err);
        if (apiErr?.name !== 'AbortError' && apiErr?.code !== 'ERR_CANCELED') {
          const detail = apiErrorDetail(err);
          setError(translateApiError(t, detail, t('authModal.error_login_failed')));
        }
        setOauthExternalPending(false);
      } finally {
        if (oauthAbortRef.current === controller) {
          oauthAbortRef.current = null;
          setOauthLoading(null);
        }
      }
      return;
    }
    setOauthLoading(provider);
    try {
      rememberAuthReturnTo();
      const { url } = await authAPI.getOAuthUrl(provider);
      window.location.href = url;
    } catch (err) {
      const detail = apiErrorDetail(err);
      setError(translateApiError(t, detail, t('authModal.error_login_failed')));
      setOauthLoading(null);
    }
  };

  return (
    <ModalOverlay onClose={onClose} closeOnOverlayClick={!isLoading && !error} className="!bg-black/60">
      {/* Modal */}
      <div className="relative w-full max-w-md max-h-[90vh] glass-panel rounded-xl sm:rounded-2xl border border-white/20 shadow-xl overflow-hidden flex flex-col mx-2 sm:mx-0" onClick={(e) => e.stopPropagation()}>
        {/* Header */}
        <div className="relative p-4 sm:p-8 pb-0 flex-shrink-0">
          {/* Close Button */}
          <button
            aria-label={t('common.close')}
            onClick={() => {
              // Закрываем модалку только если не идет загрузка
              if (!isLoading) {
                onClose();
              }
            }}
            disabled={isLoading}
            className="absolute top-3 right-3 sm:top-4 sm:right-4 p-2 text-gray-400 hover:text-white transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <X className="w-5 h-5" />
          </button>

          <div className="flex flex-col items-center gap-2 mb-3 sm:mb-4">
            <img src="/logo.svg" alt="FilamentHub Logo" className="w-12 h-12 sm:w-14 sm:h-14 object-contain" />
            <h2 className="text-xl sm:text-2xl font-bold text-white tracking-tight">FilamentHub</h2>
          </div>
        </div>

        {/* Scrollable Content */}
        <div className="flex-1 overflow-y-auto px-4 sm:px-8 pb-4 sm:pb-8">

        {/* Tabs */}
        <div className="flex mb-6">
          <button
            onClick={() => {
              setAuthMode('login');
              setLegal(null);
              setError(null);
            }}
            className={`flex-1 py-3 px-4 rounded-l-xl transition-all ${
              authMode === 'login'
                ? 'bg-purple-600 text-white'
                : 'bg-white/10 text-gray-300 hover:bg-white/20'
            }`}
          >
            {t('authModal.tab_login')}
          </button>
          <button
            onClick={() => {
              setAuthMode('register');
              setError(null);
            }}
            className={`flex-1 py-3 px-4 rounded-r-xl transition-all ${
              authMode === 'register'
                ? 'bg-purple-600 text-white'
                : 'bg-white/10 text-gray-300 hover:bg-white/20'
            }`}
          >
            {t('authModal.tab_register')}
          </button>
        </div>

        {/* Error Message */}
        {error && (
          <div className="mb-4 p-3 bg-red-500/20 border border-red-500/30 rounded-xl text-red-300 text-sm">
            {error}
          </div>
        )}

        {/* Внешний OAuth: вход идёт в системном браузере */}
        {oauthExternalPending && (
          <div className="mb-4 p-3 bg-purple-500/15 border border-purple-500/30 rounded-xl text-purple-200 text-sm flex items-start gap-2">
            <Loader2 className="w-4 h-4 mt-0.5 flex-shrink-0 animate-spin" />
            <span>{t('pluginOAuth.continueInBrowser')}</span>
          </div>
        )}

        <form onSubmit={handleSubmit}>
          <div className="space-y-4">
            <div>
              <label className="block text-gray-300 mb-2">
                {authMode === 'login' ? t('authModal.label_email_or_login') : t('authModal.label_email')}
              </label>
              <div className="relative">
                <Mail className="absolute left-3 top-1/2 transform -translate-y-1/2 text-gray-400 w-5 h-5 pointer-events-none" />
                <input
                  aria-label={authMode === 'login' ? t('authModal.label_email_or_login') : t('authModal.label_email')}
                  type={authMode === 'login' ? 'text' : 'email'}
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  required
                  className="fh-dark-autofill w-full pl-10 pr-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
                  placeholder={authMode === 'login' ? t('authModal.placeholder_email_or_login') : t('authModal.placeholder_email')}
                />
              </div>
              {authMode === 'register' && (
                <p className="mt-1 text-xs text-gray-400 flex items-start">
                  <AlertCircle className="w-3.5 h-3.5 text-yellow-400 mr-1.5 flex-shrink-0 mt-0.5" />
                  <span>{t(brandInviteToken ? 'brandInvite.registrationEmail' : 'authModal.corporate_email_tip')}</span>
                </p>
              )}
            </div>

            {authMode === 'register' && (
              <div>
                <label className="block text-gray-300 mb-2">{t('authModal.label_username')}</label>
                <div className="relative">
                  <User className="absolute left-3 top-1/2 transform -translate-y-1/2 text-gray-400 w-5 h-5" />
                  <input
                    aria-label={t('authModal.label_username')}
                    type="text"
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    required
                    minLength={3}
                    maxLength={100}
                    className="fh-dark-autofill w-full pl-10 pr-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
                    placeholder={t('authModal.placeholder_username')}
                  />
                </div>
                {username && username.length < 3 && (
                  <p className="mt-1 text-xs text-red-400">{t('authModal.username_too_short')}</p>
                )}
                {username && username.length > 100 && (
                  <p className="mt-1 text-xs text-red-400">{t('authModal.username_too_long')}</p>
                )}
                {username && !/^[a-zA-Z0-9_-]+$/.test(username) && (
                  <p className="mt-1 text-xs text-red-400">{t('authModal.username_invalid_chars')}</p>
                )}
              </div>
            )}

            <div>
              <div className="flex items-center justify-between mb-2">
                <label className="block text-gray-300">{t('authModal.label_password')}</label>
                {authMode === 'login' && (
                  <button
                    type="button"
                    onClick={(e) => {
                      e.preventDefault();
                      setIsForgotPasswordModalOpen(true);
                    }}
                    className="text-sm text-purple-400 hover:text-purple-300 transition-colors flex items-center space-x-1"
                  >
                    <KeyRound className="w-3.5 h-3.5" />
                    <span>{t('authModal.forgot_password')}</span>
                  </button>
                )}
              </div>
              <div className="relative">
                <Lock className="absolute left-3 top-1/2 transform -translate-y-1/2 text-gray-400 w-5 h-5" />
                <input
                  aria-label={t('authModal.label_password')}
                  type={showPassword ? 'text' : 'password'}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                  className="fh-dark-autofill w-full pl-10 pr-12 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all"
                  placeholder={t('authModal.placeholder_password')}
                />
                <button
                  aria-label={t('common.showPassword')}
                  aria-pressed={showPassword}
                  type="button"
                  onClick={() => setShowPassword(!showPassword)}
                  className="absolute right-3 top-1/2 transform -translate-y-1/2 text-gray-400 hover:text-white transition-colors"
                >
                  {showPassword ? <EyeOff className="w-5 h-5" /> : <Eye className="w-5 h-5" />}
                </button>
              </div>
              {/* Индикатор сложности пароля */}
              {authMode === 'register' && password && (
                <div className="mt-2">
                  <div className="flex items-center space-x-2 mb-1">
                    <div className="flex-1 h-1 bg-white/10 rounded-full overflow-hidden">
                      <div
                        className={`h-full transition-all ${
                          passwordStrength.strength <= 2
                            ? 'bg-red-500'
                            : passwordStrength.strength <= 4
                              ? 'bg-yellow-500'
                              : 'bg-green-500'
                        }`}
                        style={{ width: `${(passwordStrength.strength / 6) * 100}%` }}
                      ></div>
                    </div>
                    <span className={`text-xs font-medium ${passwordStrength.color}`}>
                      {passwordStrength.label}
                    </span>
                  </div>
                  <p className="text-xs text-gray-400">
                    {t('authModal.password_tip')}
                  </p>
                </div>
              )}
            </div>

            {/* Поле подтверждения пароля (только для регистрации) */}
            {authMode === 'register' && (
              <div>
                <label className="block text-gray-300 mb-2">{t('authModal.label_confirm_password')}</label>
                <div className="relative">
                  <Lock className="absolute left-3 top-1/2 transform -translate-y-1/2 text-gray-400 w-5 h-5" />
                  <input
                    aria-label={t('authModal.label_confirm_password')}
                    type={showConfirmPassword ? 'text' : 'password'}
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    required
                    className={`fh-dark-autofill w-full pl-10 pr-12 py-3 bg-white/10 border rounded-xl text-white placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-purple-500 focus:border-transparent transition-all ${
                      confirmPassword && password !== confirmPassword
                        ? 'border-red-500/50'
                        : confirmPassword && password === confirmPassword
                          ? 'border-green-500/50'
                          : 'border-white/20'
                    }`}
                    placeholder={t('authModal.placeholder_password')}
                  />
                  <button
                    aria-label={t('common.showPassword')}
                    aria-pressed={showConfirmPassword}
                    type="button"
                    onClick={() => setShowConfirmPassword(!showConfirmPassword)}
                    className="absolute right-3 top-1/2 transform -translate-y-1/2 text-gray-400 hover:text-white transition-colors"
                  >
                    {showConfirmPassword ? <EyeOff className="w-5 h-5" /> : <Eye className="w-5 h-5" />}
                  </button>
                </div>
                {confirmPassword && password !== confirmPassword && (
                  <p className="mt-1 text-xs text-red-400">{t('authModal.error_passwords_mismatch')}</p>
                )}
                {confirmPassword && password === confirmPassword && (
                  <p className="mt-1 text-xs text-green-400">{t('authModal.passwords_match')}</p>
                )}
              </div>
            )}

            {authMode === 'register' && (
              <>
                <div className="flex items-start space-x-2">
                  <button
                    aria-label={`${t('authModal.accept_terms')} ${t('authModal.agree_terms_user_agreement')}`}
                    type="button"
                    role="checkbox"
                    aria-checked={termsAccepted}
                    onClick={() => setTermsAccepted(!termsAccepted)}
                    className={`mt-1 w-5 h-5 flex items-center justify-center rounded ${
                      termsAccepted
                        ? 'bg-purple-600 text-white'
                        : 'bg-white/10 border border-white/20 text-transparent'
                    } transition-all`}
                  >
                    {termsAccepted && <Check className="w-4 h-4" />}
                  </button>
                  <label className="text-gray-300 text-sm cursor-pointer flex-1">
                    {t('authModal.accept_terms')}{' '}
                    <Link
                      to={legalRequirements?.terms_url || '/user-agreement'}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-purple-400 hover:text-purple-300 underline"
                    >
                      {t('authModal.agree_terms_user_agreement')}
                    </Link>
                  </label>
                </div>
                <div className="flex items-start space-x-2">
                  <button
                    aria-label={`${t('authModal.accept_personal_data')} ${t('authModal.agree_terms_personal_data')}`}
                    type="button"
                    role="checkbox"
                    aria-checked={personalDataConsent}
                    onClick={() => setPersonalDataConsent(!personalDataConsent)}
                    className={`mt-1 w-5 h-5 flex items-center justify-center rounded ${
                      personalDataConsent
                        ? 'bg-purple-600 text-white'
                        : 'bg-white/10 border border-white/20 text-transparent'
                    } transition-all`}
                  >
                    {personalDataConsent && <Check className="w-4 h-4" />}
                  </button>
                  <label className="text-gray-300 text-sm cursor-pointer flex-1">
                    {t('authModal.accept_personal_data')}{' '}
                    <Link
                      to={legalRequirements?.personal_data_consent_url || '/personal-data-consent'}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-purple-400 hover:text-purple-300 underline"
                    >
                      {t('authModal.agree_terms_personal_data')}
                    </Link>
                  </label>
                </div>
                <p className="text-xs text-gray-400">
                  {t('authModal.privacy_notice')}{' '}
                  <Link
                    to={legalRequirements?.privacy_policy_url || '/privacy-policy'}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-purple-400 hover:text-purple-300 underline"
                  >
                    {t('layout.footer_privacy')}
                  </Link>
                </p>

                {/* reCAPTCHA v3 — скрипт прогревается заранее, токен берём перед submit */}
                {authMethods?.registration_captcha === 'recaptcha' && (
                  <Recaptcha action="register" />
                )}
              </>
            )}

            <button
              type="submit"
              disabled={isLoading || isOauthBusy || (authMode === 'register' && (!termsAccepted || !personalDataConsent || !legalRequirements))}
              className="w-full mt-4 bg-gradient-to-r from-purple-600 to-pink-600 hover:from-purple-700 hover:to-pink-700 text-white py-3 px-6 rounded-xl transition-all shadow-lg shadow-purple-500/25 hover:shadow-purple-500/40 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {isLoading ? (
                t('authModal.loading')
              ) : (
                <>
                  {authMode === 'login' ? (
                    <>
                      <LogIn className="w-5 h-5 inline mr-2" />
                      {t('authModal.login_button')}
                    </>
                  ) : (
                    <>
                      <UserPlus className="w-5 h-5 inline mr-2" />
                      {t('authModal.register_button')}
                    </>
                  )}
                </>
              )}
            </button>

            {/* OAuth buttons */}
            {authMethods && authMethods.oauth_providers.length > 0 && (
            <div className="mt-4">
              <div className="relative flex items-center my-3">
                <div className="flex-1 border-t border-white/10" />
                <span className="mx-3 text-xs text-gray-500">{t('authModal.or_via')}</span>
                <div className="flex-1 border-t border-white/10" />
              </div>
              <div className="flex gap-2">
                {authMethods.oauth_providers.includes('google') && (
                <button
                  type="button"
                  onClick={() => handleOAuthLogin('google')}
                  disabled={isLoading || isOauthBusy || oauthExternalPending}
                  className="flex-1 flex items-center justify-center gap-2 py-2.5 px-4 bg-white/10 hover:bg-white/20 border border-white/20 rounded-xl text-white text-sm transition-all disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  {oauthLoading === 'google' ? (
                    <Loader2 className="w-4 h-4 animate-spin" />
                  ) : (
                    <GoogleOAuthIcon className="w-4 h-4 flex-shrink-0" />
                  )}
                  <span>Google</span>
                </button>
                )}
                {/* Yandex */}
                {authMethods.oauth_providers.includes('yandex') && (
                <button
                  type="button"
                  onClick={() => handleOAuthLogin('yandex')}
                  disabled={isLoading || isOauthBusy || oauthExternalPending}
                  className="flex-1 flex items-center justify-center gap-2 py-2.5 px-4 bg-white/10 hover:bg-white/20 border border-white/20 rounded-xl text-white text-sm transition-all disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  {oauthLoading === 'yandex' ? (
                    <Loader2 className="w-4 h-4 animate-spin" />
                  ) : (
                    <YandexOAuthIcon className="w-4 h-4 flex-shrink-0" />
                  )}
                  <span>{t('authModal.yandex')}</span>
                </button>
                )}
              </div>
            </div>
            )}
          </div>
        </form>
        </div>
      </div>

      {/* Forgot Password Modal */}
      <ForgotPasswordModal
        isOpen={isForgotPasswordModalOpen}
        onClose={() => setIsForgotPasswordModalOpen(false)}
        onSuccess={() => {
          setIsForgotPasswordModalOpen(false);
        }}
      />
    </ModalOverlay>
  );
};
