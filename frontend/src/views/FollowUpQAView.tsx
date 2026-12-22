import { MessageSquare } from 'lucide-react';
import React from 'react';
import { GroundedQAChat } from '../components/GroundedQAChat';
import { StaleWarningBanner } from '../components/StaleWarningBanner';
import { StitchPageHeader } from '../components/StitchPageHeader';

export const FollowUpQAView: React.FC = () => {
  return (
    <div className="space-y-8">
      <StitchPageHeader
        badge="Notice-Grounded Q&A"
        title="Ask a Question"
        subtitle="Ask any question in plain language. Answers are grounded strictly in your uploaded notice with source citations."
        icon={MessageSquare}
        accent="emerald"
      />

      <StaleWarningBanner />

      <GroundedQAChat />
    </div>
  );
};
