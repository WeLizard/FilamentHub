import { Navigate, Routes, Route, useNavigate, useLocation } from 'react-router-dom';
import { Loader2 } from 'lucide-react';
import { AuthProvider } from './contexts/AuthProvider';
import { ProtectedRoute } from './components/ProtectedRoute';
import { Layout } from './components/Layout';
import { CatalogPage } from './pages/CatalogPage';
import { ConfirmDialogHost } from './components/ConfirmDialogHost';
import { ToastContainer } from './components/ToastContainer';
import { toast } from './components/Toast';
import { useCurrencyCatalogue } from './hooks/useCurrencyCatalogue';
import { usePreventFileDropNavigation } from './hooks/usePreventFileDropNavigation';
import { useTokenRefresh } from './hooks/useTokenRefresh';
import { Suspense, useEffect, useState, type ReactNode } from 'react';
import {
  isPluginEmbed,
  preserveDirectPluginBridgeBinding,
  subscribeToPluginExternalLinks,
  subscribeToPluginNavigation,
  subscribeToPluginNotice,
  subscribeToPluginSyncResult,
  subscribeToPluginRecoverList,
  subscribeToPluginSliceReports,
  watchPendingPluginSliceReports,
  sendPluginSliceReportResult,
  sendRecoverImport,
  type RecoverItem,
} from './utils/pluginBridge';
import { orcaSlicesAPI } from './api/client';
import {
  openProblemReport,
  subscribeToProblemReport,
  type ProblemReportRequest,
} from './utils/problemReport';
import { useAuth } from './contexts/AuthContext';
import { usePluginDeveloperMode } from './hooks/usePluginDeveloperMode';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { lazyPart } from './utils/loadPart';

// Lazy-loaded pages (code splitting)
const FilamentDetailPage = lazyPart(() => import('./pages/FilamentDetailPage').then(m => ({ default: m.FilamentDetailPage })));
const TermsPage = lazyPart(() => import('./pages/TermsPage').then(m => ({ default: m.TermsPage })));
const ConsentPage = lazyPart(() => import('./pages/ConsentPage').then(m => ({ default: m.ConsentPage })));
const AboutPage = lazyPart(() => import('./pages/AboutPage').then(m => ({ default: m.AboutPage })));
const DemoSession = lazyPart(() => import('./demo/DemoSession').then(m => ({ default: m.DemoSession })));
const ForBrandsPage = lazyPart(() => import('./pages/ForBrandsPage').then(m => ({ default: m.ForBrandsPage })));
const FeaturesPage = lazyPart(() => import('./pages/FeaturesPage').then(m => ({ default: m.FeaturesPage })));
const ResetPasswordPage = lazyPart(() => import('./pages/ResetPasswordPage').then(m => ({ default: m.ResetPasswordPage })));
const OAuthCallbackPage = lazyPart(() => import('./pages/OAuthCallbackPage').then(m => ({ default: m.OAuthCallbackPage })));
const OAuthPluginStartPage = lazyPart(() => import('./pages/OAuthPluginStartPage').then(m => ({ default: m.OAuthPluginStartPage })));
const VerifyEmailPage = lazyPart(() => import('./pages/VerifyEmailPage').then(m => ({ default: m.VerifyEmailPage })));
const ConfirmEmailChangePage = lazyPart(() => import('./pages/ConfirmEmailChangePage').then(m => ({ default: m.ConfirmEmailChangePage })));
const BrandInvitePage = lazyPart(() => import('./pages/BrandInvitePage').then(m => ({ default: m.BrandInvitePage })));
const DownloadPage = lazyPart(() => import('./pages/DownloadPage').then(m => ({ default: m.DownloadPage })));
const NotFoundPage = lazyPart(() => import('./pages/NotFoundPage').then(m => ({ default: m.NotFoundPage })));
const ProfilePage = lazyPart(() => import('./pages/ProfilePage').then(m => ({ default: m.ProfilePage })));
const CalculatorPage = lazyPart(() => import('./pages/CalculatorPage').then(m => ({ default: m.CalculatorPage })));
const CrmWorkspacePage = lazyPart(() => import('./pages/CrmWorkspacePage').then(m => ({ default: m.CrmWorkspacePage })));
const BrandDetailPage = lazyPart(() => import('./pages/BrandDetailPage').then(m => ({ default: m.BrandDetailPage })));
const AdminPanel = lazyPart(() => import('./pages/AdminPanel').then(m => ({ default: m.AdminPanel })));
const WikiPage = lazyPart(() => import('./pages/WikiPage').then(m => ({ default: m.WikiPage })));
const WikiWorkspacePage = lazyPart(() => import('./pages/WikiWorkspacePage').then(m => ({ default: m.WikiWorkspacePage })));
const WikiCategoryPage = lazyPart(() => import('./pages/WikiCategoryPage').then(m => ({ default: m.WikiCategoryPage })));
const WikiArticlePage = lazyPart(() => import('./pages/WikiArticlePage').then(m => ({ default: m.WikiArticlePage })));
const PrivacyPolicyPage = lazyPart(() => import('./pages/PrivacyPolicyPage').then(m => ({ default: m.PrivacyPolicyPage })));
const SharedQuotePage = lazyPart(() => import('./pages/SharedQuotePage').then(m => ({ default: m.SharedQuotePage })));
const FeedbackThreadPage = lazyPart(() => import('./pages/FeedbackThreadPage').then(m => ({ default: m.FeedbackThreadPage })));
const Notifications = lazyPart(() => import('./components/Notifications').then(m => ({ default: m.Notifications })));
const RecoverPresetsModal = lazyPart(() => import('./components/RecoverPresetsModal').then(m => ({ default: m.RecoverPresetsModal })));
const FeedbackModal = lazyPart(() => import('./components/FeedbackModal').then(m => ({ default: m.FeedbackModal })));
const LegalOnboardingModal = lazyPart(() => import('./components/LegalOnboardingModal').then(m => ({ default: m.LegalOnboardingModal })));
const MaintenancePage = lazyPart(() => import('./components/MaintenancePage').then(m => ({ default: m.MaintenancePage })));
const DevUiKitPage = import.meta.env.DEV
  ? lazyPart(() => import('./pages/dev/UiKitPage').then(m => ({ default: m.UiKitPage })))
  : null;

function PageLoader() {
  return (
    <div className="flex items-center justify-center min-h-[50vh]">
      <Loader2 className="w-8 h-8 text-purple-400 animate-spin" />
    </div>
  );
}

const LEGAL_PATHS = ['/user-agreement', '/privacy-policy', '/personal-data-consent'];

function withEmbedToolbar(node: ReactNode) {
  return isPluginEmbed() ? <Layout>{node}</Layout> : node;
}

function AppContent() {
  useCurrencyCatalogue();
  usePreventFileDropNavigation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { t } = useTranslation();
  const location = useLocation();
  const { user, isMaintenanceMode, maintenanceMessage, clearMaintenanceMode } = useAuth();
  useTokenRefresh(Boolean(user));
  useEffect(() => {
    preserveDirectPluginBridgeBinding();
  }, [location.pathname, location.search]);
  // The onboarding modal links to these pages; covering them makes the documents
  // a person is asked to accept unreadable.
  const onLegalPage = LEGAL_PATHS.includes(location.pathname);
  
  // Проверяем, запущен ли frontend внутри OrcaSlicer
  const isInOrcaSlicer = typeof window !== 'undefined' && (
    window.filamenthub?.importProfile ||
    window.wx?.postMessage
  );
  
  // Добавляем глобальную функцию для навигации из OrcaSlicer без перезагрузки страницы
  useEffect(() => {
    if (typeof window !== 'undefined') {
      // Создаём объект filamenthub если его нет, добавляем функцию навигации
      window.filamenthub = window.filamenthub ?? {};
      window.filamenthub.navigate = (path: string) => {
        navigate(path);
      };
    }
  }, [navigate]);

  // Compatibility navigation from already installed iframe-shell plugin builds.
  useEffect(() => {
    if (!isPluginEmbed()) {
      return;
    }
    return subscribeToPluginNavigation(navigate);
  }, [navigate]);

  const signedIn = Boolean(user);
  const pluginDeveloperMode = usePluginDeveloperMode();
  const canReportProblem = signedIn && pluginDeveloperMode;

  useEffect(() => subscribeToPluginExternalLinks(() => {
    toast.error(t('layout.externalLinkOpenFailed'), undefined, 'orca-external-link-open');
  }), [t]);

  useEffect(() => {
    if (!isPluginEmbed() || !signedIn) return;
    let deliveryInFlight = false;
    const unsubscribe = subscribeToPluginSliceReports((batch) => {
      if (deliveryInFlight) return;
      deliveryInFlight = true;
      const sourceKeys = batch.slices
        .map((item) => item.source_key)
        .filter((key): key is string => typeof key === 'string');
      void orcaSlicesAPI.report(batch.slices).then((result) => {
        deliveryInFlight = false;
        if (result.accepted + result.duplicates !== batch.slices.length) {
          sendPluginSliceReportResult(batch.requestId, sourceKeys, false);
          return;
        }
        sendPluginSliceReportResult(batch.requestId, sourceKeys, true);
        void queryClient.invalidateQueries({ queryKey: ['orca-slices'] });
      }).catch(() => {
        deliveryInFlight = false;
        sendPluginSliceReportResult(batch.requestId, sourceKeys, false);
      });
    });
    // A failed batch stays queued in the plugin and is offered again on the next
    // load, focus or pushed slice, so no retry timer is needed.
    const stopWatching = watchPendingPluginSliceReports();
    return () => {
      unsubscribe();
      stopWatching();
    };
  }, [signedIn, queryClient]);

  useEffect(() => {
    if (!isPluginEmbed()) {
      return;
    }
    return subscribeToPluginSyncResult((result) => {
      if (result.notify) {
        const action = result.draftCount > 0
          ? {
              label: t('profilePage.openDraftQueue'),
              onClick: () => navigate('/profile?tab=presets&preset_filter=drafts'),
            }
          : result.connectionReview
            ? {
                label: t('layout.plugin_open_printers'),
                onClick: () => navigate('/profile?tab=printer-profiles'),
              }
            : undefined;
        const failed = result.status === 'error';
        toast.show(
          result.text,
          result.status,
          action || failed ? 10_000 : undefined,
          'sync',
          action,
          failed && canReportProblem
            ? () => openProblemReport({
                subject: t('feedback.pluginReportSubject'),
                message: result.text,
              })
            : undefined,
        );
      }
      const kinds = new Set(result.contours.map((item) => item.kind));
      if (kinds.has('machine') || kinds.has('process')) {
        void queryClient.invalidateQueries({ queryKey: ['physical-printers'] });
      }
      if (kinds.has('filament') || result.contours.length === 0) {
        void queryClient.invalidateQueries({ queryKey: ['user-presets'] });
        void queryClient.invalidateQueries({ queryKey: ['preset-draft-queue'] });
        void queryClient.invalidateQueries({ queryKey: ['preset-stats'] });
      }
    });
  }, [navigate, queryClient, t, canReportProblem]);

  useEffect(() => {
    if (!isPluginEmbed()) return;
    return subscribeToPluginNotice(({ text, status }) => {
      const failed = status === 'error';
      toast.show(
        text,
        status,
        failed ? 10_000 : undefined,
        'plugin-notice',
        undefined,
        failed && canReportProblem
          ? () => openProblemReport({ subject: t('feedback.pluginReportSubject'), message: text })
          : undefined,
      );
    });
  }, [t, canReportProblem]);

  const [problemReport, setProblemReport] = useState<
    (ProblemReportRequest & { id: number }) | null
  >(null);
  useEffect(() => {
    if (!isPluginEmbed()) return;
    return subscribeToProblemReport((request) => setProblemReport({ ...request, id: Date.now() }));
  }, []);

  const [recoverItems, setRecoverItems] = useState<RecoverItem[] | null>(null);
  useEffect(() => {
    if (!isPluginEmbed()) {
      return;
    }
    return subscribeToPluginRecoverList((items) => setRecoverItems(items));
  }, []);

  // Показываем страницу технических работ если включён maintenance mode
  // НО: если пользователь уже авторизован как админ — показываем сайт
  if (isMaintenanceMode && (!user || user.role !== 'admin')) {
    return (
      <>
        <ToastContainer />
        <ConfirmDialogHost />
        <Suspense fallback={<PageLoader />}>
          <MaintenancePage
            message={maintenanceMessage || undefined}
            onLoginSuccess={() => {
              // После успешного входа — обновляем состояние
              clearMaintenanceMode();
            }}
          />
        </Suspense>
      </>
    );
  }

  return (
    <>
      <ToastContainer />
      <ConfirmDialogHost />
      {user?.legal_onboarding_required && !onLegalPage && (
        <Suspense fallback={null}>
          <LegalOnboardingModal />
        </Suspense>
      )}
      {recoverItems && (
        <Suspense fallback={null}>
          <RecoverPresetsModal
            items={recoverItems}
            onClose={() => setRecoverItems(null)}
            onImport={(names) => {
              sendRecoverImport(names);
              setRecoverItems(null);
            }}
          />
        </Suspense>
      )}
      {problemReport && (
        <Suspense fallback={null}>
          <FeedbackModal
            key={problemReport.id}
            isOpen
            onClose={() => setProblemReport(null)}
            initialType="bug"
            initialSubject={problemReport.subject}
            initialMessage={problemReport.message}
            source="orca_plugin"
            attachPluginLog
            showHub={!problemReport.subject && !problemReport.message}
          />
        </Suspense>
      )}
      {/* Плавающая кнопка уведомлений для OrcaSlicer (когда нет хедера) */}
      {isInOrcaSlicer && user && (
        <Suspense fallback={null}>
          <Notifications floating={true} />
        </Suspense>
      )}
      <Routes>
        <Route
          path="/"
          element={
            <Layout>
              <CatalogPage />
            </Layout>
          }
        />
        <Route
          path="/filaments/:id"
          element={
            <Layout>
              <Suspense fallback={<PageLoader />}>
                <FilamentDetailPage />
              </Suspense>
            </Layout>
          }
        />
        <Route
          path="/brands/:brandSlug/filaments/:filamentSlug"
          element={
            <Layout>
              <Suspense fallback={<PageLoader />}>
                <FilamentDetailPage />
              </Suspense>
            </Layout>
          }
        />
        <Route
          path="/brands/:identifier"
          element={
            <Layout>
              <Suspense fallback={<PageLoader />}>
                <BrandDetailPage />
              </Suspense>
            </Layout>
          }
        />
        <Route
          path="/demo"
          element={
            <Suspense fallback={<PageLoader />}>
              <DemoSession>
                <Layout>
                  <Suspense fallback={<PageLoader />}>
                    <ProfilePage />
                  </Suspense>
                </Layout>
              </DemoSession>
            </Suspense>
          }
        />
        <Route
          path="/profile"
          element={
            <ProtectedRoute demoPath="/demo">
              <Layout>
                <Suspense fallback={<PageLoader />}>
                  <ProfilePage />
                </Suspense>
              </Layout>
            </ProtectedRoute>
          }
        />
        <Route
          path="/calculator"
          element={
            <ProtectedRoute demoPath="/demo?tab=calculator-pro">
              <Layout>
                <Suspense fallback={<PageLoader />}>
                  <CalculatorPage />
                </Suspense>
              </Layout>
            </ProtectedRoute>
          }
        />
        <Route
          path="/feedback/:feedbackId"
          element={
            <ProtectedRoute>
              <Layout>
                <Suspense fallback={<PageLoader />}>
                  <FeedbackThreadPage />
                </Suspense>
              </Layout>
            </ProtectedRoute>
          }
        />
        <Route
          path="/workspace"
          element={
            <ProtectedRoute demoPath="/demo?tab=calculator-pro">
              <Layout>
                <Suspense fallback={<PageLoader />}>
                  <CrmWorkspacePage />
                </Suspense>
              </Layout>
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin"
          element={
            isPluginEmbed() ? (
              <Navigate to="/embed" replace />
            ) : (
              <ProtectedRoute requiredRole="admin">
                <Suspense fallback={<PageLoader />}>
                  <AdminPanel />
                </Suspense>
              </ProtectedRoute>
            )
          }
        />
        <Route
          path="/download/:section?"
          element={
            <Layout>
              <Suspense fallback={<PageLoader />}>
                <DownloadPage />
              </Suspense>
            </Layout>
          }
        />
        <Route
          path="/wiki"
          element={
            <Layout>
              <Suspense fallback={<PageLoader />}>
                <WikiPage />
              </Suspense>
            </Layout>
          }
        />
        <Route
          path="/wiki/workspace"
          element={
            <ProtectedRoute>
              <Layout>
                <Suspense fallback={<PageLoader />}>
                  <WikiWorkspacePage />
                </Suspense>
              </Layout>
            </ProtectedRoute>
          }
        />
        <Route
          path="/wiki/:slug"
          element={
            <Layout>
              <Suspense fallback={<PageLoader />}>
                <WikiCategoryPage />
              </Suspense>
            </Layout>
          }
        />
        <Route
          path="/wiki/articles/:slug"
          element={
            <Layout>
              <Suspense fallback={<PageLoader />}>
                <WikiArticlePage />
              </Suspense>
            </Layout>
          }
        />
        {/* Current Pages hosts render their compact toolbar directly. Installed
            iframe-shell builds keep using the same catalog route. */}
        <Route
          path="/embed"
          element={
            <Layout>
              <ProtectedRoute insideLayout demoPath="/demo">
                <Suspense fallback={<PageLoader />}>
                  <ProfilePage />
                </Suspense>
              </ProtectedRoute>
            </Layout>
          }
        />
        <Route
          path="/embed/catalog"
          element={<Layout><CatalogPage /></Layout>}
        />
        <Route path="/about" element={<Layout><Suspense fallback={<PageLoader />}><AboutPage /></Suspense></Layout>} />
        <Route path="/for-brands" element={<Layout><Suspense fallback={<PageLoader />}><ForBrandsPage /></Suspense></Layout>} />
        <Route path="/features" element={<Layout><Suspense fallback={<PageLoader />}><FeaturesPage /></Suspense></Layout>} />
        <Route path="/user-agreement" element={withEmbedToolbar(<Suspense fallback={<PageLoader />}><TermsPage /></Suspense>)} />
        <Route path="/privacy-policy" element={withEmbedToolbar(<Suspense fallback={<PageLoader />}><PrivacyPolicyPage /></Suspense>)} />
        <Route path="/personal-data-consent" element={withEmbedToolbar(<Suspense fallback={<PageLoader />}><ConsentPage /></Suspense>)} />
        <Route path="/reset-password" element={withEmbedToolbar(<Suspense fallback={<PageLoader />}><ResetPasswordPage /></Suspense>)} />
        <Route path="/verify-email" element={withEmbedToolbar(<Suspense fallback={<PageLoader />}><VerifyEmailPage /></Suspense>)} />
        <Route path="/confirm-email-change" element={withEmbedToolbar(<Suspense fallback={<PageLoader />}><ConfirmEmailChangePage /></Suspense>)} />
        <Route path="/brand-invite/:token" element={withEmbedToolbar(<Suspense fallback={<PageLoader />}><BrandInvitePage /></Suspense>)} />
        <Route path="/oauth/callback/:provider" element={<Suspense fallback={<PageLoader />}><OAuthCallbackPage /></Suspense>} />
        <Route path="/oauth/plugin-start/:provider" element={<Suspense fallback={<PageLoader />}><OAuthPluginStartPage /></Suspense>} />
        {DevUiKitPage && (
          <Route
            path="/dev/ui-kit"
            element={
              <Layout>
                <Suspense fallback={<PageLoader />}>
                  <DevUiKitPage />
                </Suspense>
              </Layout>
            }
          />
        )}
        <Route
          path="/quote/:uuid"
          element={
            <Layout>
              <Suspense fallback={<PageLoader />}>
                <SharedQuotePage />
              </Suspense>
            </Layout>
          }
        />
        <Route path="*" element={withEmbedToolbar(<Suspense fallback={<PageLoader />}><NotFoundPage /></Suspense>)} />
      </Routes>
    </>
  );
}

function App() {
  return (
    <AuthProvider>
      <AppContent />
    </AuthProvider>
  );
}

export default App;
