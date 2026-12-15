import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { AuthPageView } from '../views/AuthPageView';
import { LoginPage } from '../components/auth/LoginPage';
import { NoticeProvider } from '../context/NoticeContext';
import { I18nProvider } from '../i18n';
import * as apiClient from '../services/apiClient';

describe('Auth & UI Micro-Defect Regressions', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it('AuthPageView does not pre-populate hardcoded email when localStorage is empty and keeps autocomplete="email"', () => {
    render(
      <I18nProvider>
        <NoticeProvider>
          <AuthPageView initialMode="login" />
        </NoticeProvider>
      </I18nProvider>
    );

    const emailInput = screen.getByLabelText(/Email Address/i) as HTMLInputElement;
    expect(emailInput.value).toBe('');
    expect(emailInput.value).not.toContain('diwakarbhardwaj477@gmail.com');
    expect(emailInput).toHaveAttribute('autocomplete', 'email');
  });

  it('LoginPage passes actual rememberMe checkbox state instead of hardcoded true', async () => {
    const loginSpy = vi.spyOn(apiClient, 'loginAccount').mockResolvedValue({
      status: 'success',
      message: 'ok',
      user: {
        id: 'u1',
        email: 'citizen@example.gov.in',
        name: 'Citizen',
        username: 'citizen',
        is_verified: true,
        created_at: '2026-12-05T00:00:00Z',
      },
    });

    render(
      <I18nProvider>
        <LoginPage
          onLoginSuccess={vi.fn()}
          onNavigateAuth={vi.fn()}
        />
      </I18nProvider>
    );

    fireEvent.change(screen.getByLabelText(/Email Address/i), {
      target: { value: 'citizen@example.gov.in' },
    });
    fireEvent.change(screen.getByLabelText(/^Password$/i), {
      target: { value: 'StrongPass123!' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Sign In/i }));

    await waitFor(() => {
      expect(loginSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          email: 'citizen@example.gov.in',
          rememberMe: false,
        })
      );
    });
  });
});
