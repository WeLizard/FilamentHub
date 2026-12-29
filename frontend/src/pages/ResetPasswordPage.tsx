/** Страница восстановления пароля */

import { useEffect } from 'react';
import { useSearchParams, useNavigate } from 'react-router-dom';
import { ResetPasswordModal } from '../components/ResetPasswordModal';
import { SEOHead } from '../components/SEOHead';
import { useTranslation } from 'react-i18next';
import { PageBackground } from '../components/PageBackground';

export function ResetPasswordPage() {
  const { t } = useTranslation();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const token = searchParams.get('token');

  useEffect(() => {
    if (!token) navigate('/');
  }, [token, navigate]);

  if (!token) {
    return (
      <PageBackground className="flex items-center justify-center">
        <div className="text-center">
          <div className="text-white text-xl">{t('resetPasswordPage.loading')}</div>
        </div>
      </PageBackground>
    );
  }

  return (
    <PageBackground className="flex items-center justify-center p-4">
      <SEOHead allowAI={false} />
      <ResetPasswordModal
        isOpen={true}
        onClose={() => navigate('/')}
        token={token}
      />
    </PageBackground>
  );
}
