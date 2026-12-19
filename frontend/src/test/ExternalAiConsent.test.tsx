import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { ExternalAiConsentModal } from '../components/ExternalAiConsentModal';
import { apiFetch, handleResponse, setExternalAiConsent, getExternalAiConsent } from '../services/apiClient';

const mockUseNotice = vi.fn();

vi.mock('../context/NoticeContext', () => ({
  useNotice: () => mockUseNotice(),
}));

describe('External AI Consent Flow (SS-PROD-002 & SS-PROD-004)', () => {
  beforeEach(() => {
    setExternalAiConsent(false);
    mockUseNotice.mockReset();
  });

  it('defaults external_ai_consent to false, sends true only when approved, and blocks/withdraws cleanly', async () => {
    expect(getExternalAiConsent()).toBe(false);

    const fetchSpy = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ ok: true }), { status: 200, headers: { 'Content-Type': 'application/json' } })
    );
    const originalFetch = globalThis.fetch;
    globalThis.fetch = fetchSpy as any;
    try {
      await apiFetch('http://localhost:8000/api/analyze', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ notice_text: 'Sample notice' }),
      });
      const firstBody = JSON.parse((fetchSpy.mock.calls[0][1] as RequestInit).body as string);
      expect(firstBody.external_ai_consent).toBe(false);

      setExternalAiConsent(true);
      await apiFetch('http://localhost:8000/api/followup', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question: 'Deadline?', notice_text: 'Sample notice' }),
      });
      const secondBody = JSON.parse((fetchSpy.mock.calls[1][1] as RequestInit).body as string);
      expect(secondBody.external_ai_consent).toBe(true);

      // Withdrawal reverts subsequent requests to false
      setExternalAiConsent(false);
      await apiFetch('http://localhost:8000/api/translate-notice', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ target_language: 'hi' }),
      });
      const thirdBody = JSON.parse((fetchSpy.mock.calls[2][1] as RequestInit).body as string);
      expect(thirdBody.external_ai_consent).toBe(false);
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it('dispatches consent-required event and fails closed on HTTP 403 external AI denial', async () => {
    const eventSpy = vi.fn();
    window.addEventListener('suchnasetu:external-ai-consent-required', eventSpy);
    try {
      const res = new Response(
        JSON.stringify({ detail: 'Explicit user consent is required before sending notice content to external AI provider openrouter.' }),
        { status: 403, headers: { 'Content-Type': 'application/json' } }
      );
      await expect(handleResponse(res)).rejects.toThrow(/external AI provider/i);
      expect(eventSpy).toHaveBeenCalledTimes(1);
    } finally {
      window.removeEventListener('suchnasetu:external-ai-consent-required', eventSpy);
    }
  });

  it('requires explicit unchecked-by-default opt-in before approving external AI in modal', () => {
    const setConsent = vi.fn();
    const setOpen = vi.fn();
    mockUseNotice.mockReturnValue({
      isExternalConsentModalOpen: true,
      setIsExternalConsentModalOpen: setOpen,
      setExternalAiConsent: setConsent,
      externalConsentReason: 'Consent required for OpenRouter',
      activeProvider: 'openrouter',
      providers: [{ id: 'openrouter', name: 'OpenRouter Cloud', status: 'ready' }],
    });

    render(<ExternalAiConsentModal />);
    const approveBtn = screen.getByRole('button', { name: /Approve & Retry/i });
    const checkbox = screen.getByRole('checkbox');

    expect(checkbox).not.toBeChecked();
    expect(approveBtn).toBeDisabled();

    fireEvent.click(checkbox);
    expect(approveBtn).not.toBeDisabled();

    fireEvent.click(approveBtn);
    expect(setConsent).toHaveBeenCalledWith(true);
    expect(setOpen).toHaveBeenCalledWith(false);
  });
});
