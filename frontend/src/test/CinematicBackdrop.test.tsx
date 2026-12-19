import React from 'react';
import { render, screen } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { CinematicBackdrop } from '../components/CinematicBackdrop';

const mockUseNotice = vi.fn();

vi.mock('../context/NoticeContext', () => ({
  useNotice: () => mockUseNotice(),
}));

describe('CinematicBackdrop Component', () => {
  beforeEach(() => {
    mockUseNotice.mockReset();
  });

  it('renders volumetric dark backdrop and falls back gracefully when WebGL is unavailable', () => {
    mockUseNotice.mockReturnValue({
      theme: 'dark',
      accessibilityPrefs: { reducedMotion: false, highContrast: false, warmBackground: false },
    });

    render(<CinematicBackdrop />);
    const root = screen.getByTestId('cinematic-backdrop');
    expect(root).toBeInTheDocument();
    expect(root).toHaveAttribute('aria-hidden', 'true');
  });

  it('disables backdrop completely in highContrast mode', () => {
    mockUseNotice.mockReturnValue({
      theme: 'light',
      accessibilityPrefs: { reducedMotion: false, highContrast: true, warmBackground: false },
    });

    const { container } = render(<CinematicBackdrop />);
    expect(container.firstChild).toBeNull();
  });

  it('renders light/warm backdrop without WebGL when reducedMotion is enabled', () => {
    mockUseNotice.mockReturnValue({
      theme: 'light',
      accessibilityPrefs: { reducedMotion: true, highContrast: false, warmBackground: true },
    });

    render(<CinematicBackdrop />);
    expect(screen.getByTestId('cinematic-backdrop')).toBeInTheDocument();
    expect(screen.queryByTestId('cinematic-webgl-canvas')).not.toBeInTheDocument();
  });
});
