import React from 'react';
import type { LucideIcon } from 'lucide-react';

interface StitchPageHeaderProps {
  badge?: string;
  title: string;
  subtitle: string;
  icon: LucideIcon;
  accent?: 'emerald' | 'cyan' | 'amber' | 'violet';
  actions?: React.ReactNode;
}

const ACCENT_CLASSES: Record<NonNullable<StitchPageHeaderProps['accent']>, string> = {
  emerald: 'bg-[#ECFDF5] text-[#08785D] border border-[#B7E7D2]',
  cyan: 'bg-[#EFF6FF] text-[#1D4ED8] border border-[#BFDBFE]',
  amber: 'bg-[#FFFBEB] text-[#92400E] border border-[#FDE68A]',
  violet: 'bg-purple-50 text-purple-700 border border-purple-200',
};

export const StitchPageHeader: React.FC<StitchPageHeaderProps> = ({
  badge,
  title,
  subtitle,
  icon: Icon,
  accent = 'emerald',
  actions,
}) => {
  return (
    <section className="pb-5 border-b border-[#E2E8F0]">
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div className="flex items-start gap-4 min-w-0">
          <div className={`w-11 h-11 rounded-xl flex items-center justify-center shrink-0 mt-0.5 ${ACCENT_CLASSES[accent]}`}>
            <Icon className="w-5 h-5" />
          </div>
          <div className="space-y-1.5 min-w-0">
            {badge && (
              <span className="inline-flex items-center text-[11px] font-semibold uppercase tracking-wider text-[#08785D]">
                {badge}
              </span>
            )}
            <h1 className="text-2xl sm:text-3xl font-bold text-[#0F172A] tracking-tight leading-tight">
              {title}
            </h1>
            <p className="text-sm sm:text-[15px] text-[#475569] max-w-2xl leading-relaxed">
              {subtitle}
            </p>
          </div>
        </div>
        {actions && (
          <div className="flex flex-wrap items-center gap-2.5 shrink-0">
            {actions}
          </div>
        )}
      </div>
    </section>
  );
};
