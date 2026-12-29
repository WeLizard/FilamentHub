/** Админ-панель для управления платформой */

import { Suspense, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { Shield, FileText, Building2, Users, BarChart3, CheckCircle, Home, Package, User, LogOut, Database, Mail, MessageCircle, MessageSquareWarning, Settings, BookOpen, ScanSearch, Layers, Loader2, Calculator, FileSpreadsheet, ClipboardList, Bot } from 'lucide-react';
import { SEOHead } from '../components/SEOHead';
import { Printer3DIcon } from '../components/icons/Printer3DIcon';
import { useAuth } from '../contexts/AuthContext';
import { adminAPI, adminAgentProposalAPI, textModerationAPI } from '../api/client';
import { PageBackground } from '../components/PageBackground';
import { AGENT_PROPOSALS_QUERY, type AgentDraft } from '../components/admin/agentDrafts';
import { lazyPart } from '../utils/loadPart';

const AdminBrandRequests = lazyPart(() => import('../components/admin/AdminBrandRequests').then((module) => ({ default: module.AdminBrandRequests })));
const AdminBrands = lazyPart(() => import('../components/admin/AdminBrands').then((module) => ({ default: module.AdminBrands })));
const AdminMaterials = lazyPart(() => import('../components/admin/AdminMaterials').then((module) => ({ default: module.AdminMaterials })));
const AdminPresets = lazyPart(() => import('../components/admin/AdminPresets').then((module) => ({ default: module.AdminPresets })));
const AdminUsers = lazyPart(() => import('../components/admin/AdminUsers').then((module) => ({ default: module.AdminUsers })));
const AdminStats = lazyPart(() => import('../components/admin/AdminStats').then((module) => ({ default: module.AdminStats })));
const AdminPrinters = lazyPart(() => import('../components/admin/AdminPrinters').then((module) => ({ default: module.AdminPrinters })));
const AdminPrinterRequests = lazyPart(() => import('../components/admin/AdminPrinterRequests').then((module) => ({ default: module.AdminPrinterRequests })));
const AdminDatabaseDiagnostics = lazyPart(() => import('../components/admin/AdminDatabaseDiagnostics').then((module) => ({ default: module.AdminDatabaseDiagnostics })));
const AdminCommunications = lazyPart(() => import('../components/admin/AdminCommunications').then((module) => ({ default: module.AdminCommunications })));
const AdminMaintenance = lazyPart(() => import('../components/admin/AdminMaintenance').then((module) => ({ default: module.AdminMaintenance })));
const AdminWiki = lazyPart(() => import('../components/admin/AdminWiki').then((module) => ({ default: module.AdminWiki })));
const AdminCalculatorDefaults = lazyPart(() => import('../components/admin/AdminCalculatorDefaults').then((module) => ({ default: module.AdminCalculatorDefaults })));
const AdminOrcaSchemaObservations = lazyPart(() => import('../components/admin/AdminOrcaSchemaObservations').then((module) => ({ default: module.AdminOrcaSchemaObservations })));
const AdminCatalogImport = lazyPart(() => import('../components/admin/AdminCatalogImport').then((module) => ({ default: module.AdminCatalogImport })));
const AdminTextModeration = lazyPart(() => import('../components/admin/AdminTextModeration').then((module) => ({ default: module.AdminTextModeration })));
const AdminAgent = lazyPart(() => import('../components/admin/AdminAgent').then((module) => ({ default: module.AdminAgent })));
const AdminFilamentCorrections = lazyPart(() => import('../components/admin/AdminFilamentCorrections').then((module) => ({ default: module.AdminFilamentCorrections })));

type AdminTab = 'requests' | 'brands' | 'materials' | 'catalog-import' | 'presets' | 'users' | 'stats' | 'printers' | 'printer-requests' | 'communications' | 'database' | 'maintenance' | 'wiki' | 'calculator' | 'orca-schema' | 'text-moderation' | 'agent';

export function AdminPanel() {
  const { t } = useTranslation(['translation', 'admin']);
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  // An agent asking for a key sends a link with its code: open that request.
  const [searchParams] = useSearchParams();
  const agentConnectCode = searchParams.get('agent_code');
  const [activeTab, setActiveTab] = useState<AdminTab>(agentConnectCode ? 'agent' : 'requests');
  const [showFilamentCorrections, setShowFilamentCorrections] = useState(false);
  // An agent proposal opened in the form that carries out its action.
  const [agentDraft, setAgentDraft] = useState<AgentDraft | null>(null);
  const schemaCountQuery = useQuery({
    queryKey: ['admin-orca-schema-count'],
    queryFn: () => adminAPI.listOrcaSchemaObservations({ page: 1, size: 1, status: 'new' }),
    enabled: user?.role === 'admin',
  });
  // Модерация — очередь, а не справочник: она копится, пока на неё не смотрят.
  const pendingPresetsQuery = useQuery({
    queryKey: ['admin-pending-presets-count'],
    queryFn: () => adminAPI.countPendingPresets(),
    enabled: user?.role === 'admin',
  });
  const openTextFlagsQuery = useQuery({
    queryKey: ['admin-text-review-open-count'],
    queryFn: () => textModerationAPI.listFlags('open'),
    enabled: user?.role === 'admin',
  });
  const pendingDuplicatesQuery = useQuery({
    queryKey: ['admin-filament-duplicates-count'],
    queryFn: () => adminAPI.countFilamentDuplicates(),
    enabled: user?.role === 'admin',
  });

  // Переписка и обращения ждут ответа человека: без метки о них узнают, только
  // если зайти во вкладку.
  const unreadCommunicationsQuery = useQuery({
    queryKey: ['admin-communications-unread-count'],
    queryFn: () => adminAPI.countUnreadCommunications(),
    enabled: user?.role === 'admin',
  });
  const pendingProposalsQuery = useQuery({
    queryKey: [AGENT_PROPOSALS_QUERY, 'pending-count'],
    queryFn: () => adminAgentProposalAPI.list({ size: 1 }),
    enabled: user?.role === 'admin',
  });
  const pendingProposals = pendingProposalsQuery.data?.pending ?? 0;
  const unreadEmailThreads = unreadCommunicationsQuery.data?.unread_email_threads || 0;
  const unreadFeedbackThreads = unreadCommunicationsQuery.data?.unread_feedback_threads || 0;

  const openAgentDraft = (draft: AgentDraft) => {
    setAgentDraft(draft);
    if (draft.kind === 'correction_resolution') {
      setShowFilamentCorrections(true);
      setActiveTab('materials');
    } else {
      setActiveTab('communications');
    }
  };
  const finishAgentDraft = () => setAgentDraft(null);
  const campaignDraft = agentDraft?.kind === 'campaign' ? agentDraft : null;
  const replyDraft = agentDraft?.kind === 'feedback_reply' ? agentDraft : null;
  const correctionDraft = agentDraft?.kind === 'correction_resolution' ? agentDraft : null;

  const handleLogout = () => {
    logout();
    navigate('/');
  };

  if (!user || user.role !== 'admin') {
    return (
      <PageBackground className="flex items-center justify-center p-4">
        <div className="glass-panel rounded-2xl p-8 border border-white/20 text-center max-w-md">
          <Shield className="w-16 h-16 text-red-400 mx-auto mb-4" />
          <h1 className="text-2xl font-bold text-white mb-2">{t('adminPanel.accessDenied')}</h1>
          <p className="text-gray-300">{t('adminPanel.accessDeniedMessage')}</p>
        </div>
      </PageBackground>
    );
  }

  const tabs = [
    { id: 'requests' as AdminTab, label: t('adminPanel.tabs.requests'), shortLabel: t('adminPanel.shortTabs.requests'), icon: FileText, count: null },
    { id: 'brands' as AdminTab, label: t('adminPanel.tabs.brands'), shortLabel: t('adminPanel.shortTabs.brands'), icon: Building2, count: null },
    { id: 'materials' as AdminTab, label: t('adminPanel.tabs.materials'), shortLabel: t('adminPanel.shortTabs.materials'), icon: Layers, count: pendingDuplicatesQuery.data?.pending_count || null },
    { id: 'catalog-import' as AdminTab, label: t('adminPanel.tabs.catalogImport'), shortLabel: t('adminPanel.shortTabs.catalogImport'), icon: FileSpreadsheet, count: null },
    { id: 'presets' as AdminTab, label: t('adminPanel.tabs.presets'), shortLabel: t('adminPanel.shortTabs.presets'), icon: CheckCircle, count: pendingPresetsQuery.data?.pending_count || null },
    { id: 'text-moderation' as AdminTab, label: t('adminPanel.tabs.textModeration'), shortLabel: t('adminPanel.shortTabs.textModeration'), icon: MessageSquareWarning, count: openTextFlagsQuery.data?.total || null },
    { id: 'printers' as AdminTab, label: t('adminPanel.tabs.printers'), shortLabel: t('adminPanel.shortTabs.printers'), icon: Printer3DIcon, count: null },
    { id: 'printer-requests' as AdminTab, label: t('adminPanel.tabs.printer-requests'), shortLabel: t('adminPanel.shortTabs.printer-requests'), icon: Package, count: null },
    { id: 'users' as AdminTab, label: t('adminPanel.tabs.users'), shortLabel: t('adminPanel.shortTabs.users'), icon: Users, count: null },
    {
      id: 'communications' as AdminTab,
      label: t('adminPanel.tabs.communications'),
      shortLabel: t('adminPanel.shortTabs.communications'),
      icon: Mail,
      count: null,
      activityBadges: [
        { icon: Mail, count: unreadEmailThreads },
        { icon: MessageCircle, count: unreadFeedbackThreads },
      ],
    },
    { id: 'wiki' as AdminTab, label: t('adminPanel.tabs.wiki'), shortLabel: t('adminPanel.shortTabs.wiki'), icon: BookOpen, count: null },
    { id: 'stats' as AdminTab, label: t('adminPanel.tabs.stats'), shortLabel: t('adminPanel.shortTabs.stats'), icon: BarChart3, count: null },
    { id: 'database' as AdminTab, label: t('adminPanel.tabs.database'), shortLabel: t('adminPanel.shortTabs.database'), icon: Database, count: null },
    { id: 'agent' as AdminTab, label: t('adminPanel.tabs.agent'), shortLabel: t('adminPanel.shortTabs.agent'), icon: Bot, count: pendingProposals || null },
    { id: 'orca-schema' as AdminTab, label: t('adminPanel.tabs.orcaSchema'), shortLabel: t('adminPanel.shortTabs.orcaSchema'), icon: ScanSearch, count: schemaCountQuery.data?.new_count ?? null },
    { id: 'calculator' as AdminTab, label: t('adminPanel.tabs.calculator'), shortLabel: t('adminPanel.shortTabs.calculator'), icon: Calculator, count: null },
    { id: 'maintenance' as AdminTab, label: t('adminPanel.tabs.maintenance'), shortLabel: t('adminPanel.shortTabs.maintenance'), icon: Settings, count: null },
  ];

  return (
    <PageBackground className="py-4 md:py-8 px-2 md:px-4">
      <SEOHead title={t('adminPanel.header')} allowAI={false} />
      <div className="max-w-7xl mx-auto">
        {/* Header */}
        <div className="mb-4 md:mb-8">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
            <div className="flex items-center space-x-2 md:space-x-3">
              <Shield className="w-6 h-6 md:w-8 md:h-8 text-yellow-400" />
              <h1 className="text-xl md:text-3xl font-bold text-white">{t('adminPanel.header')}</h1>
            </div>
            <div className="flex flex-wrap items-center gap-2 md:gap-3">
              <Link
                to="/"
                className="flex items-center space-x-1.5 md:space-x-2 px-2.5 md:px-4 py-1.5 md:py-2 rounded-lg transition-all text-gray-300 hover:text-white hover:bg-white/10 text-xs md:text-base"
              >
                <Home className="w-4 h-4 md:w-5 md:h-5" />
                <span className="hidden sm:inline">{t('adminPanel.toHome')}</span>
              </Link>
              <Link
                to="/profile"
                className="flex items-center space-x-1.5 md:space-x-2 px-2.5 md:px-4 py-1.5 md:py-2 rounded-lg transition-all text-gray-300 hover:text-white hover:bg-white/10 text-xs md:text-base"
              >
                <User className="w-4 h-4 md:w-5 md:h-5" />
                <span className="hidden sm:inline">{t('adminPanel.toProfile')}</span>
              </Link>
              <button
                onClick={handleLogout}
                className="flex items-center space-x-1.5 md:space-x-2 px-2.5 md:px-4 py-1.5 md:py-2 bg-red-600/20 hover:bg-red-600/30 text-red-400 rounded-lg transition-all text-xs md:text-base"
              >
                <LogOut className="w-4 h-4 md:w-5 md:h-5" />
                <span className="hidden sm:inline">{t('adminPanel.logout')}</span>
              </button>
            </div>
          </div>
          <p className="text-gray-300 text-xs md:text-base">{t('adminPanel.subheader')}</p>
        </div>

        {/* Tabs */}
        <div className="glass-panel rounded-lg md:rounded-xl border border-white/20 mb-4 md:mb-6 p-1.5 md:p-2 flex flex-wrap gap-1.5 md:gap-2">
          {tabs.map((tab) => {
            const Icon = tab.icon;
            const isActive = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                onClick={() => setActiveTab(tab.id)}
                className={`
                  flex items-center gap-1.5 md:gap-2 px-2.5 md:px-4 py-1.5 md:py-2 rounded-lg transition-all text-xs md:text-sm
                  ${isActive
                    ? 'bg-purple-600 text-white shadow-lg'
                    : 'bg-white/5 text-gray-300 hover:bg-white/10'
                  }
                `}
              >
                <Icon className="w-3.5 h-3.5 md:w-4 md:h-4" />
                <span className="hidden md:inline">{tab.label}</span>
                <span className="md:hidden">{tab.shortLabel}</span>
                {tab.count !== null && tab.count > 0 && (
                  <span className={`
                    ml-1 md:ml-2 px-1.5 md:px-2 py-0.5 rounded-full text-[10px] md:text-xs font-semibold
                    ${isActive ? 'bg-purple-700' : 'bg-purple-600'}
                  `}>
                    {tab.count}
                  </span>
                )}
                {'activityBadges' in tab && tab.activityBadges?.map(({ icon: BadgeIcon, count }, index) => count > 0 && (
                  <span
                    key={index}
                    className="ml-0.5 inline-flex items-center gap-0.5 rounded-full bg-cyan-400 px-1.5 py-0.5 text-[10px] font-bold text-slate-950"
                  >
                    <BadgeIcon className="h-2.5 w-2.5" />+{count}
                  </span>
                ))}
              </button>
            );
          })}
        </div>

        {/* Content */}
        <div className="glass-panel rounded-lg md:rounded-xl border border-white/20 p-3 md:p-6">
          <Suspense fallback={<div className="flex min-h-48 items-center justify-center"><Loader2 className="h-7 w-7 animate-spin text-purple-300" /></div>}>
            {activeTab === 'requests' && <AdminBrandRequests />}
            {activeTab === 'brands' && <AdminBrands />}
            {activeTab === 'materials' && (
              <>
                <div className="mb-4 flex flex-wrap gap-2">
                  <button
                    type="button"
                    aria-pressed={!showFilamentCorrections}
                    onClick={() => setShowFilamentCorrections(false)}
                    className="inline-flex items-center gap-2 rounded-lg bg-white/5 px-3 py-2 text-sm text-gray-200 hover:bg-white/10 aria-pressed:bg-purple-600 aria-pressed:text-white"
                  >
                    <Layers className="h-4 w-4" />
                    {t('adminMaterials.title')}
                  </button>
                  <button
                    type="button"
                    aria-pressed={showFilamentCorrections}
                    onClick={() => setShowFilamentCorrections(true)}
                    className="inline-flex items-center gap-2 rounded-lg bg-white/5 px-3 py-2 text-sm text-gray-200 hover:bg-white/10 aria-pressed:bg-purple-600 aria-pressed:text-white"
                  >
                    <ClipboardList className="h-4 w-4" />
                    {t('adminPanel.tabs.filamentCorrections')}
                  </button>
                </div>
                {showFilamentCorrections
                  ? <AdminFilamentCorrections draft={correctionDraft} onDraftDone={finishAgentDraft} />
                  : <AdminMaterials />}
              </>
            )}
            {activeTab === 'catalog-import' && <AdminCatalogImport onOpenAgentKeys={() => setActiveTab('agent')} />}
            {activeTab === 'presets' && <AdminPresets />}
            {activeTab === 'text-moderation' && <AdminTextModeration />}
            {activeTab === 'printers' && <AdminPrinters />}
            {activeTab === 'printer-requests' && <AdminPrinterRequests />}
            {activeTab === 'users' && <AdminUsers />}
            {activeTab === 'communications' && (
              <AdminCommunications
                campaignDraft={campaignDraft}
                replyDraft={replyDraft}
                onDraftDone={finishAgentDraft}
              />
            )}
            {activeTab === 'wiki' && <AdminWiki />}
            {activeTab === 'stats' && <AdminStats />}
            {activeTab === 'database' && <AdminDatabaseDiagnostics />}
            {activeTab === 'orca-schema' && <AdminOrcaSchemaObservations />}
            {activeTab === 'agent' && <AdminAgent onOpenDraft={openAgentDraft} pendingCount={pendingProposals} connectCode={agentConnectCode} />}
            {activeTab === 'calculator' && (
<AdminCalculatorDefaults />
            )}
            {activeTab === 'maintenance' && <AdminMaintenance />}
          </Suspense>
        </div>
      </div>
    </PageBackground>
  );
}
