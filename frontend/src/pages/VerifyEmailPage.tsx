/** Страница подтверждения адреса при регистрации */

import { useEffect, useRef, useState } from 'react';
import { useSearchParams, useNavigate, Link } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { CheckCircle, XCircle, Loader, UserX } from 'lucide-react';
import { SEOHead } from '../components/SEOHead';
import { authAPI } from '../api/client';
import { translateApiError } from '../utils/translateApiError';
import { PageBackground } from '../components/PageBackground';
import { apiErrorDetail } from '../utils/apiErrorDetail';

type PageState = 'loading' | 'verified' | 'rejected' | 'error';

export function VerifyEmailPage() {
  const { t } = useTranslation();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const calledRef = useRef(false);

  const [state, setState] = useState<PageState>('loading');
  const [errorMessage, setErrorMessage] = useState('');

  useEffect(() => {
    if (calledRef.current) return;
    calledRef.current = true;

    const token = searchParams.get('token');
    if (!token) {
      navigate('/');
      return;
    }

    // The letter carries two links: confirming the address, and disowning an
    // account someone opened on a mailbox that is not theirs.
    const disowning = searchParams.get('action') === 'reject';
    const request = disowning
      ? authAPI.rejectRegistration(token)
      : authAPI.verifyEmail(token);

    request
      .then(() => setState(disowning ? 'rejected' : 'verified'))
      .catch((err: unknown) => {
        const detail = apiErrorDetail(err);
        setErrorMessage(translateApiError(t, detail, t('verifyEmail.errorFallback')));
        setState('error');
      });
  }, [navigate, searchParams, t]);

  return (
    <PageBackground className="flex items-center justify-center p-4">
      <SEOHead allowAI={false} />
      <div className="w-full max-w-md glass-panel rounded-2xl border border-white/20 shadow-xl p-8 text-center">
        <img src="/logo.svg" alt="FilamentHub" className="w-14 h-14 object-contain mx-auto mb-4" />

        {state === 'loading' && (
          <>
            <Loader className="w-10 h-10 text-purple-400 animate-spin mx-auto mb-4" />
            <p className="text-gray-300">{t('verifyEmail.loading')}</p>
          </>
        )}

        {state === 'verified' && (
          <>
            <CheckCircle className="w-14 h-14 text-green-400 mx-auto mb-4" />
            <h2 className="text-2xl font-bold text-white mb-2">{t('verifyEmail.successTitle')}</h2>
            <p className="text-gray-300 mb-6">{t('verifyEmail.successMessage')}</p>
            <Link
              to="/"
              className="inline-block px-6 py-3 bg-gradient-to-r from-purple-600 to-pink-600 hover:from-purple-700 hover:to-pink-700 text-white rounded-xl transition-all"
            >
              {t('verifyEmail.goHome')}
            </Link>
          </>
        )}

        {state === 'rejected' && (
          <>
            <UserX className="w-14 h-14 text-amber-300 mx-auto mb-4" />
            <h2 className="text-2xl font-bold text-white mb-2">{t('verifyEmail.rejectedTitle')}</h2>
            <p className="text-gray-300 mb-6">{t('verifyEmail.rejectedMessage')}</p>
            <Link
              to="/"
              className="inline-block px-6 py-3 bg-white/10 hover:bg-white/20 text-white rounded-xl transition-all border border-white/20"
            >
              {t('verifyEmail.goHome')}
            </Link>
          </>
        )}

        {state === 'error' && (
          <>
            <XCircle className="w-14 h-14 text-red-400 mx-auto mb-4" />
            <h2 className="text-2xl font-bold text-white mb-2">{t('verifyEmail.errorTitle')}</h2>
            <p className="text-gray-300 mb-6">{errorMessage}</p>
            <Link
              to="/"
              className="inline-block px-6 py-3 bg-white/10 hover:bg-white/20 text-white rounded-xl transition-all border border-white/20"
            >
              {t('verifyEmail.goHome')}
            </Link>
          </>
        )}
      </div>
    </PageBackground>
  );
}
