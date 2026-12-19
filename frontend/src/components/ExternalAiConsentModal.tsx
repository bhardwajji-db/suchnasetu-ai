import React, { useState } from 'react';
import { ShieldAlert, X, CheckCircle2 } from 'lucide-react';
import { useNotice } from '../context/NoticeContext';

const ExternalAiConsentDialog: React.FC = () => {
  const {
    setIsExternalConsentModalOpen,
    setExternalAiConsent,
    externalConsentReason,
    activeProvider,
    providers,
  } = useNotice();

  const [checked, setChecked] = useState(false);

  const activeMeta = providers.find((p) => p.id === activeProvider);
  const providerLabel = activeMeta?.name || activeProvider || 'External AI Provider';

  const handleApprove = () => {
    if (!checked) return;
    setExternalAiConsent(true);
    setIsExternalConsentModalOpen(false);
  };

  const handleDecline = () => {
    setExternalAiConsent(false);
    setIsExternalConsentModalOpen(false);
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/65 backdrop-blur-xs p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="external-ai-consent-title"
    >
      <div className="glass-panel w-full max-w-md rounded-2xl border p-6 shadow-2xl space-y-4">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl icon-3d-amber text-[#92500A] flex items-center justify-center shrink-0">
              <ShieldAlert className="w-5 h-5" />
            </div>
            <div>
              <h2 id="external-ai-consent-title" className="text-base font-bold text-[#12233D]">
                External AI Processing Consent
              </h2>
              <p className="text-xs text-[#526176]">Provider: {providerLabel}</p>
            </div>
          </div>
          <button
            type="button"
            onClick={handleDecline}
            aria-label="Close consent dialog"
            className="p-1.5 rounded-lg text-[#526176] hover:text-[#12233D] cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="rounded-xl bg-[#FFFBEB] border border-amber-200 p-3.5 text-xs text-amber-950 space-y-1.5 leading-relaxed">
          <p>
            To run this AI analysis or question, relevant document text may be transmitted to{' '}
            <strong>{providerLabel}</strong>.
          </p>
          <p>
            Local Ollama runs offline without external transmission. You can withdraw this consent at any time from the header.
          </p>
          {externalConsentReason && (
            <p className="text-[11px] text-amber-800 font-mono break-words">{externalConsentReason}</p>
          )}
        </div>

        <label className="flex items-start gap-2.5 text-xs text-[#12233D] cursor-pointer select-none">
          <input
            type="checkbox"
            checked={checked}
            onChange={(e) => setChecked(e.target.checked)}
            className="mt-0.5 rounded border-[#CBD5E1] text-[#08785D] focus:ring-[#08785D]"
          />
          <span>
            I explicitly consent to sending relevant notice content to <strong>{providerLabel}</strong> for AI processing.
          </span>
        </label>

        <div className="flex items-center justify-end gap-2 pt-2">
          <button
            type="button"
            onClick={handleDecline}
            className="px-3.5 py-2 rounded-xl text-xs font-semibold text-[#526176] bg-[#F8FAFC] border border-[#CBD5E1] hover:bg-slate-100 cursor-pointer"
          >
            Cancel (Keep Local)
          </button>
          <button
            type="button"
            onClick={handleApprove}
            disabled={!checked}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs font-bold text-white bg-[#08785D] hover:bg-[#06664E] disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer"
          >
            <CheckCircle2 className="w-3.5 h-3.5" />
            <span>Approve &amp; Retry</span>
          </button>
        </div>
      </div>
    </div>
  );
};

export const ExternalAiConsentModal: React.FC = () => {
  const { isExternalConsentModalOpen } = useNotice();
  if (!isExternalConsentModalOpen) return null;
  return <ExternalAiConsentDialog />;
};
