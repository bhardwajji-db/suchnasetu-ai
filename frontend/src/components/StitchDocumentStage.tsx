import React from 'react';
import { ShieldCheck, FileCheck2, CalendarClock, ListChecks } from 'lucide-react';

export const StitchDocumentStage: React.FC = () => {
  return (
    <div className="relative w-full max-w-sm mx-auto select-none" aria-hidden="true">
      <div className="rounded-2xl border border-[#E2E8F0] bg-white p-5 space-y-4">
        <div className="flex items-center justify-between gap-2 pb-3 border-b border-[#E2E8F0]">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl bg-[#ECFDF5] border border-[#B7E7D2] flex items-center justify-center text-[#08785D]">
              <FileCheck2 className="w-4.5 h-4.5" />
            </div>
            <div>
              <div className="text-sm font-bold text-[#0F172A]">Notice Summary</div>
              <div className="text-xs text-[#64748B]">Clear, plain-language guide</div>
            </div>
          </div>
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold bg-[#ECFDF5] text-[#08785D] border border-[#B7E7D2]">
            <ShieldCheck className="w-3 h-3" />
            Grounded
          </span>
        </div>

        <div className="space-y-2.5 text-xs text-[#475569]">
          <div className="flex items-center gap-2.5 p-2.5 rounded-xl bg-[#F8FAFC] border border-[#E2E8F0]">
            <CalendarClock className="w-4 h-4 text-[#92400E] shrink-0" />
            <span className="font-medium text-[#0F172A]">Key dates &amp; deadlines highlighted</span>
          </div>
          <div className="flex items-center gap-2.5 p-2.5 rounded-xl bg-[#F8FAFC] border border-[#E2E8F0]">
            <ListChecks className="w-4 h-4 text-[#08785D] shrink-0" />
            <span className="font-medium text-[#0F172A]">Simple step-by-step action checklist</span>
          </div>
        </div>
      </div>
    </div>
  );
};
