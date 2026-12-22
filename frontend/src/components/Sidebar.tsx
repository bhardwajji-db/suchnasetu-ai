import React, { useState, useEffect } from 'react';
import { useNotice } from '../context/NoticeContext';
import { useTranslation } from '../i18n';
import {
  Home,
  UploadCloud,
  Search,
  ListTodo,
  GitCompare,
  UserCheck,
  MessageSquare,
  History,
  Settings,
  Sparkles,
  RotateCcw,
  ChevronDown,
  ChevronRight,
  Compass,
  Layers,
  BookOpen,
  X,
  LogIn,
  LogOut,
  Palette,
  User,
  Bell,
  FolderOpen,
} from 'lucide-react';

export const Sidebar: React.FC = () => {
  const { t } = useTranslation();
  const {
    activeTab,
    setActiveTab,
    isMobileMenuOpen,
    setIsMobileMenuOpen,
    samples,
    loadSampleFixture,
    resetSession,
    structuredNotice,
    history,
    currentUser,
    logout,
    openAuthPage,
    theme,
    setTheme,
    unreadNotificationsCount,
  } = useNotice();

  const [selectedSample, setSelectedSample] = useState<string>('sample_scholarship_notice.txt');
  const [showMoreFeatures, setShowMoreFeatures] = useState<boolean>(() =>
    [2, 4, 5, 7, 8, 11].includes(activeTab)
  );

  // Close mobile drawer on Escape key
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && isMobileMenuOpen) {
        setIsMobileMenuOpen(false);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isMobileMenuOpen, setIsMobileMenuOpen]);

  const primaryNavItems = [
    { id: 0, label: 'Home', icon: Home },
    { id: 9, label: 'My Notices', icon: FolderOpen, badge: history.length > 0 ? `${history.length}` : undefined },
    { id: 1, label: 'Upload Notice', icon: UploadCloud },
    { id: 3, label: 'My Tasks & Deadlines', icon: ListTodo, badge: structuredNotice ? 'Ready' : undefined },
    { id: 6, label: 'Ask AI', icon: MessageSquare },
  ];

  const moreFeatureItems: Array<{
    key: string;
    id: number;
    label: string;
    icon: typeof Search;
    badge?: string;
    onClick?: () => void;
  }> = [
    { key: 'facts', id: 2, label: 'Grounded Facts', icon: Search, badge: structuredNotice ? 'Verified' : undefined },
    { key: 'summary', id: 3, label: 'Summary & Actions', icon: ListTodo },
    { key: 'revision', id: 4, label: 'Revision Ledger', icon: GitCompare },
    { key: 'eligibility', id: 5, label: 'Eligibility Check', icon: UserCheck },
    { key: 'qa', id: 6, label: 'Follow-up Q&A', icon: MessageSquare },
    { key: 'navigator', id: 7, label: 'Action Navigator', icon: Compass },
    { key: 'timeline', id: 8, label: 'Multi-Notice Timeline', icon: Layers },
    { key: 'history', id: 9, label: 'Notice History', icon: History },
    { key: 'demos', id: 11, label: 'Demo Library', icon: BookOpen },
    {
      key: 'notifications',
      id: 0,
      label: 'Notifications',
      icon: Bell,
      badge: unreadNotificationsCount > 0 ? `${unreadNotificationsCount}` : undefined,
      onClick: () => {
        setActiveTab(0);
        setIsMobileMenuOpen(false);
        setTimeout(() => {
          document.getElementById('notification-center-section')?.scrollIntoView({ behavior: 'smooth' });
        }, 120);
      },
    },
    { key: 'settings-health', id: 10, label: 'Settings & Health', icon: Settings },
  ];

  const handleSelectTab = (id: number) => {
    setActiveTab(id);
    setIsMobileMenuOpen(false);
  };

  const handleCompetitionDemo = () => {
    loadSampleFixture('synthetic_scholarship_notice.txt');
    handleSelectTab(1);
  };

  const handleLoadSelectedSample = () => {
    if (selectedSample) {
      loadSampleFixture(selectedSample);
      handleSelectTab(1);
    }
  };

  const renderSidebarContent = () => (
    <>
      <div className="p-4 space-y-5">
        {/* Primary Beginner-Friendly Navigation */}
        <div className="space-y-1.5">
          <span className="text-[10px] font-bold uppercase tracking-wider text-[#68778B] px-2 block">
            Workspace
          </span>
          <nav className="space-y-1" aria-label="Main Navigation">
          {primaryNavItems.map((item) => {
            const Icon = item.icon;
            const isActive = activeTab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => handleSelectTab(item.id)}
                aria-current={isActive ? 'page' : undefined}
                className={`w-full flex items-center justify-between px-3 py-2.5 rounded-xl text-[13px] font-medium transition-colors cursor-pointer ${
                  isActive
                    ? 'nav-active-glow font-semibold text-white'
                    : 'text-[#475569] hover:bg-[#F1F5F9] hover:text-[#0F172A]'
                }`}
              >
                <div className="flex items-center gap-2.5 truncate">
                  <Icon className={`w-4 h-4 shrink-0 ${isActive ? 'text-white' : 'text-[#68778B]'}`} />
                  <span className="truncate">{item.label}</span>
                </div>
                {item.badge && (
                  <span
                    className={`text-[10px] font-mono uppercase px-1.5 py-0.5 rounded-md shrink-0 ${
                      isActive
                        ? 'bg-[#06664E] text-[#E8F7F0]'
                        : 'bg-white text-[#08785D] border border-[#B7E7D2]'
                    }`}
                  >
                    {item.badge}
                  </span>
                )}
              </button>
            );
          })}

          {/* Expandable More Features Group */}
          <div className="pt-1">
            <button
              type="button"
              onClick={() => setShowMoreFeatures((prev) => !prev)}
              aria-expanded={showMoreFeatures}
              className="w-full flex items-center justify-between px-3 py-2 rounded-xl text-xs font-semibold text-[#526176] hover:bg-[#E8F7F0] hover:text-[#08785D] transition cursor-pointer"
            >
              <div className="flex items-center gap-2.5 truncate">
                <Layers className="w-4 h-4 shrink-0 text-[#68778B]" />
                <span className="truncate">More Features</span>
              </div>
              {showMoreFeatures ? (
                <ChevronDown className="w-3.5 h-3.5 text-[#68778B] shrink-0" />
              ) : (
                <ChevronRight className="w-3.5 h-3.5 text-[#68778B] shrink-0" />
              )}
            </button>

            {showMoreFeatures && (
              <div className="mt-1 ml-2 pl-2 border-l border-[#E1E7EE] space-y-0.5">
                {moreFeatureItems.map((item) => {
                  const Icon = item.icon;
                  const isActive = item.key !== 'notifications' && activeTab === item.id;
                  return (
                    <button
                      key={item.key}
                      type="button"
                      onClick={() => (item.onClick ? item.onClick() : handleSelectTab(item.id))}
                      aria-current={isActive ? 'page' : undefined}
                      className={`w-full flex items-center justify-between px-2.5 py-1.5 rounded-lg text-[11px] font-medium transition cursor-pointer ${
                        isActive
                          ? 'bg-[#E8F7F0] text-[#08785D] font-bold'
                          : 'text-[#526176] hover:bg-[#F8FAFC] hover:text-[#08785D]'
                      }`}
                    >
                      <div className="flex items-center gap-2 truncate">
                        <Icon className={`w-3.5 h-3.5 shrink-0 ${isActive ? 'text-[#08785D]' : 'text-[#68778B]'}`} />
                        <span className="truncate">{item.label}</span>
                      </div>
                      {item.badge && (
                        <span className="text-[9px] font-mono px-1.5 py-0.2 rounded bg-white text-[#08785D] border border-[#B7E7D2] shrink-0">
                          {item.badge}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {/* Settings */}
          <button
            type="button"
            onClick={() => handleSelectTab(10)}
            aria-current={activeTab === 10 ? 'page' : undefined}
            className={`w-full flex items-center justify-between px-3 py-2.5 rounded-xl text-xs font-semibold transition-all cursor-pointer ${
              activeTab === 10
                ? 'nav-active-glow font-bold text-white'
                : 'text-[#526176] hover:bg-[#E8F7F0] hover:text-[#08785D]'
            }`}
          >
            <div className="flex items-center gap-2.5 truncate">
              <Settings className={`w-4 h-4 shrink-0 ${activeTab === 10 ? 'text-white' : 'text-[#68778B]'}`} />
              <span className="truncate">Settings</span>
            </div>
          </button>
          </nav>
        </div>

        {/* Quick Demo Notices Group */}
        <div className="pt-2 border-t border-[#E1E7EE] space-y-3">
          <span className="text-[11px] font-bold uppercase tracking-wider text-[#68778B] px-1 flex items-center gap-1.5">
            <Sparkles className="w-3 h-3 text-[#68778B]" />
            <span>{t('sampleNotices') || 'Demo Notices'}</span>
          </span>

          {/* Golden Benchmark / Competition Demo Button */}
          <button
            type="button"
            onClick={handleCompetitionDemo}
            className="w-full flex items-center justify-center gap-2 px-3 py-2.5 rounded-xl text-[13px] font-semibold text-[#08785D] bg-[#ECFDF5] hover:bg-[#D1FAE5] border border-[#B7E7D2] cursor-pointer transition-colors"
            title="Load the official UPSC National Scholarship evaluation notice"
          >
            <Sparkles className="w-3.5 h-3.5 text-[#08785D]" />
            <span>{t('competitionDemo') || 'Try Sample Notice'}</span>
          </button>

          {/* Sample Fixtures Dropdown */}
          <div className="space-y-1.5">
            <label htmlFor="sample-selector" className="text-[11px] font-medium text-[#68778B] px-1 block">
              {t('sampleNotices') || 'Sample Notices'}:
            </label>
            <select
              id="sample-selector"
              value={selectedSample}
              onChange={(e) => setSelectedSample(e.target.value)}
              className="w-full bg-white text-[#12233D] border border-[#E1E7EE] rounded-lg px-2.5 py-1.5 text-xs font-medium outline-hidden focus:border-[#08785D] cursor-pointer"
            >
              {samples.length > 0 ? (
                samples.map((s) => (
                  <option key={s.id || s.filename} value={s.filename || s.id}>
                    {s.title || s.filename}
                  </option>
                ))
              ) : (
                <>
                  <option value="synthetic_scholarship_notice.txt">National Merit Scholarship 2026</option>
                  <option value="sample_scholarship_notice.txt">State Post-Matric Circular</option>
                  <option value="demo_response_hearing.txt">Judicial Notice / Summons</option>
                </>
              )}
            </select>
            <button
              type="button"
              onClick={handleLoadSelectedSample}
              className="w-full py-1.5 px-3 rounded-lg text-xs font-semibold text-[#12233D] bg-white hover:bg-[#E8F7F0] hover:text-[#08785D] border border-[#E1E7EE] hover:border-[#B7E7D2] transition cursor-pointer"
            >
              {t('loadSample') || 'Load Selected Notice'}
            </button>
          </div>

          {/* Reset Workspace Action */}
          <button
            type="button"
            onClick={resetSession}
            className="w-full flex items-center justify-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold text-[#B42318] hover:bg-[#FEE8E7] border border-transparent hover:border-[#FCA5A5] transition cursor-pointer"
          >
            <RotateCcw className="w-3.5 h-3.5" />
            <span>{t('resetWorkspace')}</span>
          </button>
        </div>
      </div>

      {/* Account / Citizen Identity Entry */}
      <div className="p-3 bg-transparent border-t border-[#E1E7EE] space-y-2">
        <span className="text-[10px] font-bold uppercase tracking-wider text-[#68778B] px-1 flex items-center gap-1.5">
          <User className="w-3 h-3 text-[#68778B]" />
          <span>Account</span>
        </span>
        {currentUser ? (
          <div className="space-y-2">
            <div className="flex items-center gap-2.5 min-w-0">
              <div className="w-8 h-8 rounded-full bg-gradient-to-br from-[#08785D] to-[#06664E] text-white flex items-center justify-center font-bold text-xs shrink-0 shadow-xs">
                {(currentUser.name || 'C')[0].toUpperCase()}
              </div>
              <div className="flex flex-col min-w-0 flex-1">
                <div className="flex items-center gap-1.5">
                  <span className="text-xs font-bold text-[#12233D] truncate max-w-[100px]" title={currentUser.name || 'Citizen'}>
                    {currentUser.name || 'Citizen'}
                  </span>
                  <span className="text-[9px] font-bold text-[#08785D] bg-[#E8F7F0] border border-[#B7E7D2] px-1 py-0.2 rounded-sm shrink-0">
                    Verified
                  </span>
                </div>
                <span className="text-[10px] text-[#68778B] truncate">
                  Personal Workspace
                </span>
              </div>
            </div>
            <div className="flex items-center gap-1.5 pt-1">
              <button
                type="button"
                onClick={() => {
                  setActiveTab(10);
                  setIsMobileMenuOpen(false);
                }}
                className="flex-1 flex items-center justify-center gap-1.5 px-2 py-1 rounded-lg text-[11px] font-semibold text-[#526176] hover:text-[#08785D] bg-[#F8FAFC] hover:bg-[#E8F7F0] border border-[#E1E7EE] hover:border-[#B7E7D2] transition cursor-pointer"
                title="Citizen Settings & Diagnostics"
                aria-label="Citizen Settings"
              >
                <Settings className="w-3 h-3" />
                <span>Settings</span>
              </button>
              <button
                type="button"
                onClick={async () => {
                  await logout();
                  setIsMobileMenuOpen(false);
                }}
                className="flex items-center justify-center gap-1 px-2 py-1 rounded-lg text-[11px] font-semibold text-[#B42318] hover:bg-[#FEE8E7] border border-transparent hover:border-[#FCA5A5] transition cursor-pointer"
                title="Sign Out"
                aria-label="Sign Out"
              >
                <LogOut className="w-3 h-3" />
                <span>Sign Out</span>
              </button>
            </div>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => {
              openAuthPage('login');
              setIsMobileMenuOpen(false);
            }}
            className="w-full flex items-center justify-between px-2.5 py-2 rounded-xl text-xs font-semibold bg-[#F8FAFC] hover:bg-[#E8F7F0] text-[#12233D] hover:text-[#08785D] border border-[#E1E7EE] hover:border-[#B7E7D2] transition cursor-pointer group"
            aria-label="Sign In to citizen account"
          >
            <div className="flex items-center gap-2 truncate">
              <div className="w-6 h-6 rounded-lg bg-[#E8F7F0] group-hover:bg-[#08785D] text-[#08785D] group-hover:text-white flex items-center justify-center transition-colors shrink-0">
                <LogIn className="w-3.5 h-3.5" />
              </div>
              <div className="flex flex-col text-left leading-tight truncate">
                <span className="font-bold text-[#12233D] group-hover:text-[#08785D] truncate">
                  {t('signIn') || 'Sign In'} / {t('register') || 'Register'}
                </span>
                <span className="text-[10px] text-[#68778B] font-normal truncate">
                  Save notices & progress
                </span>
              </div>
            </div>
            <span className="text-[10px] uppercase font-bold text-[#08785D] bg-[#E8F7F0] px-1.5 py-0.5 rounded-md border border-[#B7E7D2] shrink-0">
              Free
            </span>
          </button>
        )}
      </div>

      {/* Appearance / Theme Selector */}
      <div className="p-3 bg-transparent border-t border-[#E1E7EE] space-y-2">
        <span className="text-[11px] font-bold uppercase tracking-wider text-[#68778B] px-1 flex items-center gap-1.5">
          <Palette className="w-3 h-3 text-[#68778B]" />
          <span>Appearance / Theme</span>
        </span>
        <div className="grid grid-cols-2 gap-1.5 p-1 rounded-xl bg-[#F8FAFC] border border-[#E1E7EE]">
          {/* Option 1: Slate + Deep Green */}
          <button
            type="button"
            onClick={() => setTheme('light')}
            className={`flex items-center gap-1.5 px-2 py-1.5 rounded-lg text-[11px] font-semibold transition-all cursor-pointer ${
              theme === 'light'
                ? 'bg-white text-[#12233D] shadow-xs border border-[#CBD5E1] font-bold'
                : 'text-[#68778B] hover:text-[#12233D]'
            }`}
            aria-pressed={theme === 'light'}
            aria-label="Slate + Deep Green light theme"
            title="Slate + Deep Green light theme"
          >
            <span className="flex items-center -space-x-1 shrink-0">
              <span className="w-2.5 h-2.5 rounded-full bg-[#526176] ring-1 ring-white" />
              <span className="w-2.5 h-2.5 rounded-full bg-[#08785D] ring-1 ring-white" />
            </span>
            <span className="truncate">Slate Green</span>
          </button>

          {/* Option 2: Midnight Navy + Teal */}
          <button
            type="button"
            onClick={() => setTheme('dark')}
            className={`flex items-center gap-1.5 px-2 py-1.5 rounded-lg text-[11px] font-semibold transition-all cursor-pointer ${
              theme === 'dark'
                ? 'bg-[#17243A] text-[#14B8A6] shadow-xs border border-[#29384D] font-bold'
                : 'text-[#68778B] hover:text-[#12233D]'
            }`}
            aria-pressed={theme === 'dark'}
            aria-label="Midnight Navy + Teal dark theme"
            title="Midnight Navy + Teal dark theme"
          >
            <span className="flex items-center -space-x-1 shrink-0">
              <span className="w-2.5 h-2.5 rounded-full bg-[#0B1220] ring-1 ring-[#29384D]" />
              <span className="w-2.5 h-2.5 rounded-full bg-[#14B8A6] ring-1 ring-[#29384D]" />
            </span>
            <span className="truncate">Midnight Teal</span>
          </button>
        </div>
      </div>
    </>
  );

  return (
    <>
      {/* Desktop / Large Screen Docked Full-Height Stitch Sidebar */}
      <aside className="glass-panel hidden md:flex md:sticky md:top-0 flex-col w-64 xl:w-72 border-r justify-between h-screen overflow-y-auto shrink-0 shadow-xs">
        <div className="px-4 pt-4 pb-2 flex items-center gap-2.5 shrink-0">
          <button
            type="button"
            onClick={() => handleSelectTab(0)}
            className="flex items-center gap-2.5 text-left cursor-pointer focus:outline-hidden w-full"
          >
            <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-[#10B981] to-[#0D9488] flex items-center justify-center shadow-lg shadow-[#0D9488]/30 border border-[#16D9F5]/30 font-black text-white text-lg shrink-0">
              स
            </div>
            <div className="flex flex-col leading-tight min-w-0">
              <span className="text-base font-extrabold tracking-tight text-[#12233D] truncate">
                Suchna<span className="text-[#08785D]">Setu</span> AI
              </span>
              <span className="text-[11px] font-medium text-[#526176] truncate">
                Notice-to-Action
              </span>
            </div>
          </button>
        </div>
        {renderSidebarContent()}
      </aside>

      {/* Mobile / Tablet Slide-Over Drawer with Backdrop */}
      {isMobileMenuOpen && (
        <div className="fixed inset-0 z-50 md:hidden flex" role="dialog" aria-modal="true" aria-label="Navigation Drawer">
          {/* Dark Backdrop */}
          <div
            className="fixed inset-0 bg-slate-900/60 backdrop-blur-xs transition-opacity"
            onClick={() => setIsMobileMenuOpen(false)}
            aria-hidden="true"
          />

          {/* Slide-over Panel */}
          <aside className="glass-panel relative z-10 w-72 max-w-[85vw] border-r flex flex-col justify-between h-full overflow-y-auto shadow-2xl animate-in slide-in-from-left duration-200">
            {/* Drawer Header */}
            <div className="flex items-center justify-between p-3.5 border-b border-[#E1E7EE] bg-white shrink-0">
              <div className="flex items-center gap-2">
                <div className="w-7 h-7 rounded-lg bg-gradient-to-br from-[#08785D] to-[#06664E] flex items-center justify-center font-black text-white text-sm">
                  स
                </div>
                <div className="flex flex-col leading-none">
                  <span className="font-extrabold text-[#12233D] text-sm">SuchnaSetu AI</span>
                  <span className="text-[10px] text-[#68778B] mt-0.5">Navigation Menu</span>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setIsMobileMenuOpen(false)}
                className="p-1.5 rounded-lg text-[#526176] hover:text-[#B42318] hover:bg-[#FEE8E7] transition cursor-pointer"
                aria-label="Dismiss navigation drawer"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            {/* Inner Content */}
            <div className="flex-1 overflow-y-auto flex flex-col justify-between">
              {renderSidebarContent()}
            </div>
          </aside>
        </div>
      )}
    </>
  );
};
