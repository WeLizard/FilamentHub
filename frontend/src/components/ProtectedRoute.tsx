/** Защищенный роут - требует аутентификации */

import { useAuth } from '../contexts/AuthContext';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { useState, useEffect } from 'react';
import { User, Lock, LogIn, Home, Clock3, Package, Settings, Calculator, Eye } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { PageBackground } from './PageBackground';
import { SEOHead } from './SEOHead';
import { demoWasChosen } from '../demo/demoTransport';

interface ProtectedRouteProps {
  children: React.ReactNode;
  requiredRole?: 'admin' | 'brand';
  /** Set when rendered inside Layout, which already provides the page background. */
  insideLayout?: boolean;
  /** Where a guest can see this section with sample data. With it the guest chooses; nothing redirects. */
  demoPath?: string;
}

interface ProtectedStateProps {
  insideLayout: boolean;
  className: string;
  children: React.ReactNode;
}

function ProtectedState({ insideLayout, className, children }: ProtectedStateProps) {
  if (insideLayout) {
    return <div className={`py-10 ${className}`}>{children}</div>;
  }
  return <PageBackground className={className}>{children}</PageBackground>;
}

export const ProtectedRoute: React.FC<ProtectedRouteProps> = ({ children, requiredRole, insideLayout = false, demoPath }) => {
  const { t } = useTranslation();
  const { isAuthenticated, isLoading, user, unauthenticatedReason } = useAuth();
  const sessionExpired = unauthenticatedReason === 'session_expired';
  const navigate = useNavigate();
  const location = useLocation();
  const [countdown, setCountdown] = useState(5);

  const handleLogin = () => {
    const currentPath = `${location.pathname}${location.search}${location.hash}`;
    navigate(`/?auth=login&return_url=${encodeURIComponent(currentPath)}`, { replace: true });
  };

  const handleGoToCatalog = () => {
    navigate('/');
  };

  // Автоматическая переадресация на главную
  useEffect(() => {
    if (!isAuthenticated && !isLoading && !sessionExpired && !demoPath) {
      setCountdown(5);
      let remaining = 5;
      const timer = setInterval(() => {
        remaining -= 1;
        setCountdown(remaining);
        if (remaining <= 0) {
          clearInterval(timer);
          navigate('/');
        }
      }, 1000);

      return () => clearInterval(timer);
    }
  }, [isAuthenticated, isLoading, sessionExpired, demoPath, navigate, location.pathname, location.search, location.hash]);

  if (isLoading) {
    return (
      <ProtectedState insideLayout={insideLayout} className="flex items-center justify-center">
        <div className="text-center">
          <div className="w-16 h-16 bg-gradient-to-r from-purple-500 to-pink-500 rounded-xl flex items-center justify-center mx-auto mb-4">
            <User className="w-8 h-8 text-white" />
          </div>
          <div className="text-white text-xl">{t('protectedRoute.loading')}</div>
        </div>
      </ProtectedState>
    );
  }

  if (!isAuthenticated && demoPath && !sessionExpired && demoWasChosen()) {
    // The guest is looking around with sample data: keep the section they asked for.
    const tab = new URLSearchParams(location.search).get('tab');
    return <Navigate to={tab && !demoPath.includes('?') ? `${demoPath}?tab=${encodeURIComponent(tab)}` : demoPath} replace />;
  }

  if (!isAuthenticated) {
    return (
      <ProtectedState insideLayout={insideLayout} className="flex items-center justify-center">
        <SEOHead title={t(sessionExpired ? 'protectedRoute.session_expired_title' : 'protectedRoute.auth_required_title')} allowAI={false} />
        <div className="w-full max-w-2xl px-6">
          <div className="rounded-3xl border border-white/15 bg-black/25 p-8 shadow-2xl shadow-black/30 backdrop-blur-md">
            <div className="mx-auto mb-6 flex h-20 w-20 items-center justify-center rounded-2xl bg-gradient-to-r from-purple-500/20 to-pink-500/20 ring-1 ring-purple-400/35">
              <Lock className="w-10 h-10 text-white" />
            </div>
            <div className="text-center">
              <h2 className="text-3xl font-bold text-white mb-3">{t(sessionExpired ? 'protectedRoute.session_expired_title' : 'protectedRoute.auth_required_title')}</h2>
              <p className="text-gray-300 mb-6">
                {t(sessionExpired ? 'protectedRoute.session_expired_subtitle' : 'protectedRoute.auth_required_subtitle')}
              </p>
            </div>

            <div className="grid gap-3 sm:grid-cols-2 mb-6">
              <div className="rounded-2xl border border-white/10 bg-white/5 p-4">
                <div className="flex items-start gap-3">
                  <Package className="mt-0.5 h-5 w-5 text-purple-300" />
                  <p className="text-sm text-gray-200">{t('protectedRoute.feature_presets')}</p>
                </div>
              </div>
              <div className="rounded-2xl border border-white/10 bg-white/5 p-4">
                <div className="flex items-start gap-3">
                  <Settings className="mt-0.5 h-5 w-5 text-cyan-300" />
                  <p className="text-sm text-gray-200">{t('protectedRoute.feature_profile')}</p>
                </div>
              </div>
              <div className="rounded-2xl border border-white/10 bg-white/5 p-4">
                <div className="flex items-start gap-3">
                  <Calculator className="mt-0.5 h-5 w-5 text-pink-300" />
                  <p className="text-sm text-gray-200">{t('protectedRoute.feature_calculator')}</p>
                </div>
              </div>
              <div className="rounded-2xl border border-white/10 bg-white/5 p-4">
                <div className="flex items-start gap-3">
                  <User className="mt-0.5 h-5 w-5 text-emerald-300" />
                  <p className="text-sm text-gray-200">{t('protectedRoute.feature_account')}</p>
                </div>
              </div>
            </div>

            {!sessionExpired && !demoPath && <div className="mb-6 rounded-2xl border border-purple-400/20 bg-purple-500/10 p-4">
              <div className="flex items-center justify-center gap-2 text-sm text-purple-100">
                <Clock3 className="h-4 w-4" />
                <span>{t('protectedRoute.redirect_countdown', { count: countdown })}</span>
              </div>
            </div>}

            <div className="flex flex-col flex-wrap sm:flex-row gap-3 justify-center mb-4">
              <button
                onClick={handleLogin}
                className="flex items-center justify-center space-x-2 px-6 py-3 bg-gradient-to-r from-purple-600 to-pink-600 hover:from-purple-700 hover:to-pink-700 text-white rounded-xl transition-all shadow-lg shadow-purple-500/25 font-medium"
              >
                <LogIn className="w-5 h-5" />
                <span>{t('protectedRoute.login_button')}</span>
              </button>
              {demoPath && !sessionExpired && (
                <button
                  onClick={() => navigate(demoPath)}
                  className="flex items-center justify-center space-x-2 whitespace-nowrap px-6 py-3 bg-white/10 hover:bg-white/20 text-white rounded-xl transition-all border border-white/20 font-medium"
                >
                  <Eye className="w-5 h-5" />
                  <span>{t('demo.open')}</span>
                </button>
              )}
              <button
                onClick={handleGoToCatalog}
                className="flex items-center justify-center space-x-2 px-6 py-3 bg-white/10 hover:bg-white/20 text-white rounded-xl transition-all border border-white/20 font-medium"
              >
                <Home className="w-5 h-5" />
                <span>{t('protectedRoute.home_button')}</span>
              </button>
            </div>

          </div>
        </div>
      </ProtectedState>
    );
  }

  // Проверка роли
  if (requiredRole && user?.role !== requiredRole) {
    return (
      <ProtectedState insideLayout={insideLayout} className="flex items-center justify-center">
        <SEOHead title={t('protectedRoute.access_denied_title')} allowAI={false} />
        <div className="text-center max-w-md mx-auto px-6">
          <div className="w-20 h-20 bg-gradient-to-r from-red-500 to-orange-500 rounded-2xl flex items-center justify-center mx-auto mb-6 shadow-lg shadow-red-500/25">
            <Lock className="w-10 h-10 text-white" />
          </div>
          <h2 className="text-3xl font-bold text-white mb-4">{t('protectedRoute.access_denied_title')}</h2>
          <p className="text-gray-300 mb-6">
            {requiredRole === 'admin' ? t('protectedRoute.access_denied_admin') : t('protectedRoute.access_denied_brand')}
          </p>
        </div>
      </ProtectedState>
    );
  }

  return <>{children}</>;
};

