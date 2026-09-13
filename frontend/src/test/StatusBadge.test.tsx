import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { StatusBadge } from '../components/StatusBadge';

describe('StatusBadge', () => {
  it('renders "Completed" for completed status', () => {
    render(<StatusBadge status="completed" />);
    expect(screen.getByText('Completed')).toBeInTheDocument();
  });

  it('renders "Researching" for researching status', () => {
    render(<StatusBadge status="researching" />);
    expect(screen.getByText('Researching')).toBeInTheDocument();
  });

  it('renders "Synthesis failed" for synthesis_failed status', () => {
    render(<StatusBadge status="synthesis_failed" />);
    expect(screen.getByText('Synthesis failed')).toBeInTheDocument();
  });

  it('applies error variant for failed status', () => {
    const { container } = render(<StatusBadge status="failed" />);
    expect(container.firstChild).toHaveClass('badge--error');
  });

  it('applies done variant for completed status', () => {
    const { container } = render(<StatusBadge status="completed" />);
    expect(container.firstChild).toHaveClass('badge--done');
  });

  it('applies active variant for researching status', () => {
    const { container } = render(<StatusBadge status="researching" />);
    expect(container.firstChild).toHaveClass('badge--active');
  });
});
