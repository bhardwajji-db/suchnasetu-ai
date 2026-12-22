import React, { Suspense, lazy } from 'react';
import { useNotice } from '../context/NoticeContext';
import { Header } from './Header';
import { Sidebar } from './Sidebar';
import { ErrorBoundary } from './ErrorBoundary';
import { AnalysisProgressModal } from './AnalysisProgressModal';
import { ConfirmationModal } from './ConfirmationModal';
import { OriginalNoticeViewerModal } from './OriginalNoticeViewerModal';
import { EvidenceInspectorDrawer } from './EvidenceInspectorDrawer';
import { VoiceGuidanceBar } from './VoiceGuidanceBar';
import { MobileBottomNav } from './MobileBottomNav';
import { CinematicBackdrop } from './CinematicBackdrop';
import { ExternalAiConsentModal } from './ExternalAiConsentModal';

import { AuthPageView } from '../views/AuthPageView';

// Code-split dynamic view imports to eliminate monolithic bundle
const DashboardView = lazy(() => import('../views/DashboardView').then(m => ({ default: m.DashboardView })));
const IngestionView = lazy(() => import('../views/IngestionView').then(m => ({ default: m.IngestionView })));
const GroundedFactsView = lazy(() => import('../views/GroundedFactsView').then(m => ({ default: m.GroundedFactsView })));
const SummaryActionsView = lazy(() => import('../views/SummaryActionsView').then(m => ({ default: m.SummaryActionsView })));
const RevisionLedgerView = lazy(() => import('../views/RevisionLedgerView').then(m => ({ default: m.RevisionLedgerView })));
const EligibilityEngineView = lazy(() => import('../views/EligibilityEngineView').then(m => ({ default: m.EligibilityEngineView })));
const FollowUpQAView = lazy(() => import('../views/FollowUpQAView').then(m => ({ default: m.FollowUpQAView })));
const PersonalizedActionNavigatorView = lazy(() => import('../views/PersonalizedActionNavigatorView').then(m => ({ default: m.PersonalizedActionNavigatorView })));
const CrossNoticeTimelineView = lazy(() => import('../views/CrossNoticeTimelineView').then(m => ({ default: m.CrossNoticeTimelineView })));
const NoticeHistoryView = lazy(() => import('../views/NoticeHistoryView').then(m => ({ default: m.NoticeHistoryView })));
const SettingsView = lazy(() => import('../views/SettingsView').then(m => ({ default: m.SettingsView })));
const DemoLibraryView = lazy(() => import('../views/DemoLibraryView').then(m => ({ default: m.DemoLibraryView })));

const ViewLoadingFallback: React.FC = () => (
  <div className="flex flex-col items-center justify-center p-12 min-h-[360px] space-y-3" role="status" aria-label="Loading view">
    <div className="w-8 h-8 border-3 border-[#08785D] border-t-transparent rounded-full animate-spin" />
    <span className="text-xs font-semibold text-[#526176]">Loading view...</span>
  </div>
);

export const ApplicationLayout: React.FC = () => {
  const { activeTab, setActiveTab, authPageMode, accessibilityPrefs, theme } = useNotice();

  const textSizeClass =
    accessibilityPrefs?.textSize === 'extra-large'
      ? 'text-[17px]'
      : accessibilityPrefs?.textSize === 'large'
      ? 'text-base'
      : 'text-[15px]';

  const lineSpacingClass =
    accessibilityPrefs?.lineSpacing === 'loose'
      ? 'leading-loose space-y-7'
      : accessibilityPrefs?.lineSpacing === 'relaxed'
      ? 'leading-relaxed'
      : 'leading-relaxed';

  const themeClass = theme === 'dark'
    ? 'theme-dark bg-[#0B1220] text-[#E8EEF7]'
    : accessibilityPrefs?.highContrast
    ? 'bg-slate-900 text-white font-medium high-contrast'
    : accessibilityPrefs?.warmBackground
    ? 'theme-warm bg-[#FAF6EE] text-[#1D1E20]'
    : 'bg-[#F8FAFC] text-[#0F172A]';

  const motionClass = accessibilityPrefs?.reducedMotion ? 'motion-reduce' : '';

  const renderActiveView = () => {
    switch (activeTab) {
      case 0:
        return <DashboardView />;
      case 1:
        return <IngestionView />;
      case 2:
        return <GroundedFactsView />;
      case 3:
        return <SummaryActionsView />;
      case 4:
        return <RevisionLedgerView />;
      case 5:
        return <EligibilityEngineView />;
      case 6:
        return <FollowUpQAView />;
      case 7:
        return <PersonalizedActionNavigatorView />;
      case 8:
        return <CrossNoticeTimelineView />;
      case 9:
        return <NoticeHistoryView />;
      case 10:
        return <SettingsView />;
      case 11:
        return <DemoLibraryView />;
      default:
        return <DashboardView />;
    }
  };

  if (activeTab === 99) {
    return <AuthPageView initialMode={authPageMode} onComplete={() => setActiveTab(0)} />;
  }

  return (
    <div className={`relative min-h-screen flex flex-col font-sans selection:bg-[#08785D] selection:text-white pb-20 md:pb-0 overflow-x-hidden w-full ${themeClass} ${textSizeClass} ${lineSpacingClass} ${motionClass}`}>
      <CinematicBackdrop />
      <div className="relative z-10 flex flex-1 min-h-screen w-full">
        <Sidebar />
        <div className="flex flex-col flex-1 min-w-0 min-h-screen">
          <Header />
          <main className="flex-1 overflow-y-auto px-4 py-5 sm:px-6 sm:py-7 md:px-8 md:py-8 max-w-6xl mx-auto w-full min-w-0">
            <ErrorBoundary key={activeTab}>
              <Suspense fallback={<ViewLoadingFallback />}>
                {renderActiveView()}
              </Suspense>
            </ErrorBoundary>
          </main>
        </div>
      </div>
      <MobileBottomNav />
      <AnalysisProgressModal />
      <ConfirmationModal />
      <OriginalNoticeViewerModal />
      <EvidenceInspectorDrawer />
      <ExternalAiConsentModal />
      <VoiceGuidanceBar />
    </div>
  );
};
