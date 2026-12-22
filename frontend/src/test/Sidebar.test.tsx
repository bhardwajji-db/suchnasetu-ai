import { describe, it, expect } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { Sidebar } from '../components/Sidebar';
import { NoticeProvider } from '../context/NoticeContext';

describe('Sidebar Component', () => {
  it('renders beginner-friendly navigation and expandable More Features', () => {
    render(
      <NoticeProvider>
        <Sidebar />
      </NoticeProvider>
    );

    expect(screen.getByText('Home')).toBeInTheDocument();
    expect(screen.getByText('My Notices')).toBeInTheDocument();
    expect(screen.getByText('Upload Notice')).toBeInTheDocument();
    expect(screen.getByText('My Tasks & Deadlines')).toBeInTheDocument();
    expect(screen.getByText('Ask AI')).toBeInTheDocument();
    expect(screen.getByText('Settings')).toBeInTheDocument();

    // Advanced features are tucked under More Features by default
    const moreBtn = screen.getByRole('button', { name: /More Features/i });
    expect(moreBtn).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(moreBtn);
    expect(moreBtn).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText('Grounded Facts')).toBeInTheDocument();
    expect(screen.getByText('Revision Ledger')).toBeInTheDocument();
    expect(screen.getByText('Eligibility Check')).toBeInTheDocument();
    expect(screen.getByText('Demo Library')).toBeInTheDocument();

    expect(screen.getByText(/Competition Demo/i)).toBeInTheDocument();
    expect(screen.getByText(/Load Selected Notice/i)).toBeInTheDocument();
    expect(screen.getByText(/Reset Workspace/i)).toBeInTheDocument();
  });

  it('renders subtle citizen account access in the sidebar for guests', () => {
    render(
      <NoticeProvider>
        <Sidebar />
      </NoticeProvider>
    );

    const accountButton = screen.getByRole('button', { name: /Sign In to citizen account/i });
    expect(accountButton).toBeInTheDocument();
    expect(accountButton).toHaveTextContent(/Sign In \/ Register/i);
    expect(accountButton).toHaveTextContent(/Save notices & progress/i);
  });

  it('renders Appearance / Theme selector with Slate Green and Midnight Teal options', () => {
    render(
      <NoticeProvider>
        <Sidebar />
      </NoticeProvider>
    );

    expect(screen.getByText(/Appearance \/ Theme/i)).toBeInTheDocument();
    const slateBtn = screen.getByRole('button', { name: /Slate \+ Deep Green light theme/i });
    const tealBtn = screen.getByRole('button', { name: /Midnight Navy \+ Teal dark theme/i });
    expect(slateBtn).toBeInTheDocument();
    expect(tealBtn).toBeInTheDocument();
    expect(slateBtn).toHaveAttribute('aria-pressed', 'true');
    expect(tealBtn).toHaveAttribute('aria-pressed', 'false');

    // Click Midnight Teal option
    fireEvent.click(tealBtn);
    expect(tealBtn).toHaveAttribute('aria-pressed', 'true');
    expect(slateBtn).toHaveAttribute('aria-pressed', 'false');
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
  });
});
