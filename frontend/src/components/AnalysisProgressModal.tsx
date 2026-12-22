import React from 'react';
import { useNotice } from '../context/NoticeContext';
import { useTranslation } from '../i18n';
import { Cpu, CheckCircle2, Loader2 } from 'lucide-react';

export const AnalysisProgressModal: React.FC = () => {
  const { isAnalyzing, analysisPhase, activeProvider } = useNotice();
  const { t } = useTranslation();

  if (!isAnalyzing) return null;

  const phases = [
    { num: 1, title: t('analysisPhase1') },
    { num: 2, title: t('analysisPhase2') },
    { num: 3, title: t('analysisPhase3') },
    { num: 4, title: t('analysisPhase4') },
    { num: 5, title: t('analysisPhase5') },
  ];

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="analysis-progress-title"
      aria-describedby="analysis-progress-desc"
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 backdrop-blur-xs p-4"
    >
      <div className="w-full max-w-lg rounded-2xl border border-[#E2E8F0] bg-white p-6 sm:p-7 shadow-xl space-y-5 animate-in fade-in zoom-in-95 duration-150">
        <div className="flex items-center gap-3.5">
          <div className="w-11 h-11 rounded-xl bg-[#ECFDF5] border border-[#B7E7D2] flex items-center justify-center text-[#08785D] shrink-0">
            <Cpu className="w-5 h-5" />
          </div>
          <div>
            <h3 id="analysis-progress-title" className="text-lg font-bold text-[#0F172A]">
              {t('analyzingNoticeModalTitle')}
            </h3>
            <p id="analysis-progress-desc" className="text-sm text-[#475569] mt-0.5">
              {activeProvider === 'ollama' ? t('analyzingNoticeOllamaDesc') : t('analyzingNoticeProviderDesc')}
            </p>
          </div>
        </div>

        {/* Progress steps */}
        <div className="space-y-2.5 pt-1">
          {phases.map((p) => {
            const isDone = analysisPhase > p.num;
            const isCurrent = analysisPhase === p.num;
            return (
              <div
                key={p.num}
                className={`flex items-center gap-3 px-4 py-3 rounded-xl border transition-colors ${
                  isDone
                    ? 'bg-[#ECFDF5] border-[#B7E7D2] text-[#08785D]'
                    : isCurrent
                    ? 'bg-[#ECFDF5] border-[#08785D] text-[#08785D] font-semibold'
                    : 'bg-[#F8FAFC] border-[#E2E8F0] text-[#64748B]'
                }`}
              >
                <div className="shrink-0">
                  {isDone ? (
                    <CheckCircle2 className="w-4.5 h-4.5 text-[#08785D]" />
                  ) : isCurrent ? (
                    <Loader2 className="w-4.5 h-4.5 text-[#08785D] animate-spin" />
                  ) : (
                    <div className="w-5 h-5 rounded-full border border-slate-300 flex items-center justify-center text-[11px] font-semibold">
                      {p.num}
                    </div>
                  )}
                </div>
                <div className="text-sm">{p.title}</div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};
