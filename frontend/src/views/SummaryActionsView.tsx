import React from 'react';
import { useNotice } from '../context/NoticeContext';
import { useTranslation } from '../i18n';
import { PlainLanguageSummaryView } from '../components/PlainLanguageSummaryView';
import { ActionChecklistTable } from '../components/ActionChecklistTable';
import { StaleWarningBanner } from '../components/StaleWarningBanner';
import { ListTodo, ArrowRight } from 'lucide-react';

export const SummaryActionsView: React.FC = () => {
  const { summaryEn, checklistEn, setActiveTab } = useNotice();
  const { t } = useTranslation();

  if (!summaryEn && !checklistEn) {
    return (
      <div className="glass-panel border rounded-2xl p-12 text-center space-y-4 shadow-xs">
        <div className="w-12 h-12 rounded-xl bg-[#E8F7F0] border border-[#B7E7D2] text-[#08785D] flex items-center justify-center mx-auto">
          <ListTodo className="w-6 h-6" />
        </div>
        <h2 className="text-base font-bold text-[#12233D]">{t('summaryTitle') || 'No Summary or Action Checklist Available'}</h2>
        <p className="text-xs text-[#526176] max-w-md mx-auto">
          {t('summarySubtitle') || 'Analyze a notice in the Notice Workspace tab first to synthesize an accessible plain-language summary and sequential action steps.'}
        </p>
        <button
          type="button"
          onClick={() => setActiveTab(1)}
          className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl text-xs font-bold text-white bg-[#08785D] hover:bg-[#06664E] transition shadow-xs cursor-pointer"
        >
          <span>Upload a Notice</span>
          <ArrowRight className="w-3.5 h-3.5" />
        </button>
      </div>
    );
  }

  return (
    <div className="space-y-8">
      {/* Header */}
      <div className="pb-4 border-b border-[#E2E8F0]">
        <h1 className="text-2xl sm:text-3xl font-bold text-[#0F172A] tracking-tight flex items-center gap-2.5">
          <ListTodo className="w-6 h-6 text-[#08785D]" />
          <span>Summary &amp; Action Checklist</span>
        </h1>
        <p className="text-sm sm:text-[15px] text-[#475569] mt-1.5 max-w-2xl leading-relaxed">
          Plain-language summary and step-by-step checklist with calendar export for your notice.
        </p>
      </div>

      <StaleWarningBanner />

      <PlainLanguageSummaryView />

      <ActionChecklistTable />
    </div>
  );
};
