import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import React from 'react';
import { I18nProvider } from '../i18n';
import { NoticeProvider } from '../context/NoticeContext';
import { AuthPageView } from '../views/AuthPageView';
import { Header } from '../components/Header';
import { Sidebar } from '../components/Sidebar';
import { DashboardView } from '../views/DashboardView';
import { IngestionView } from '../views/IngestionView';
import { apiClient } from '../services/apiClient';
import * as authService from '../services/apiClient';

describe('Beginner-First Redesign & Privacy Regressions', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it('keeps login email field empty even if legacy localStorage key is present', () => {
    localStorage.setItem('suchnasetu_last_email', 'leaked@example.com');

    render(
      <I18nProvider>
        <NoticeProvider>
          <AuthPageView initialMode="login" />
        </NoticeProvider>
      </I18nProvider>
    );

    const emailInput = screen.getByLabelText(/Email/i) as HTMLInputElement;
    expect(emailInput.value).toBe('');
  });

  it('never displays user email in Header, Sidebar, or Dashboard when signed in', async () => {
    vi.spyOn(authService, 'fetchAuthMe').mockResolvedValue({
      id: 'u-priv',
      email: 'private.citizen@example.org',
      name: 'Asha Devi',
      is_verified: true,
      created_at: '2026-10-25T00:00:00Z',
    });
    vi.spyOn(apiClient, 'getSavedNotices').mockResolvedValue([]);
    vi.spyOn(apiClient, 'getWeeklyTasks').mockResolvedValue({
      due_this_week: [],
      due_this_week_count: 0,
      upcoming_later: [],
      past_due: [],
      ambiguous_tasks: [],
      total_saved_notices: 0,
      summary: '',
    } as any);
    vi.spyOn(apiClient, 'getUserNotifications').mockResolvedValue({
      notifications: [],
      unread_count: 0,
      total: 0,
    });
    vi.spyOn(apiClient, 'getUserActivities').mockResolvedValue([]);
    vi.spyOn(apiClient, 'getUserChecklistProgress').mockResolvedValue({ checklist_progress: {} });

    render(
      <I18nProvider>
        <NoticeProvider>
          <Header />
          <Sidebar />
          <DashboardView />
        </NoticeProvider>
      </I18nProvider>
    );

    await waitFor(() => {
      expect(screen.getByText(/Welcome back, Asha Devi/i)).toBeInTheDocument();
    });

    expect(screen.queryByText(/private\.citizen@example\.org/i)).not.toBeInTheDocument();
    expect(screen.getByText(/No notices yet\. Upload your first official notice to get started\./i)).toBeInTheDocument();
  });

  it('renders 5 beginner-friendly result sections and expandable Advanced Details in IngestionView', () => {
    render(
      <I18nProvider>
        <NoticeProvider>
          <IngestionView />
        </NoticeProvider>
      </I18nProvider>
    );

    expect(screen.getByText('1. Upload Document')).toBeInTheDocument();
    expect(screen.getByText('2. Choose Language')).toBeInTheDocument();
    expect(screen.getByText('3. Process Notice')).toBeInTheDocument();
    expect(screen.getByText('4. View Results')).toBeInTheDocument();

    expect(screen.getByText('Overview')).toBeInTheDocument();
    expect(screen.getByText('What You Need to Do')).toBeInTheDocument();
    expect(screen.getByText('Dates')).toBeInTheDocument();
    expect(screen.getByText('Documents')).toBeInTheDocument();
    expect(screen.getByText('Eligibility')).toBeInTheDocument();
    expect(screen.getByText('Fees')).toBeInTheDocument();
    expect(screen.getByText('Ask a Question')).toBeInTheDocument();
    expect(screen.getByText('Browse Files')).toBeInTheDocument();

    const advBtn = screen.getByRole('button', { name: /Advanced Details/i });
    expect(advBtn).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(advBtn);
    expect(advBtn).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText('All Extracted Facts')).toBeInTheDocument();
    expect(screen.getByText('Evidence & Citations')).toBeInTheDocument();
    expect(screen.getByText('Full Eligibility Checker')).toBeInTheDocument();
    expect(screen.getByText('Revision Comparison')).toBeInTheDocument();
  });
});
