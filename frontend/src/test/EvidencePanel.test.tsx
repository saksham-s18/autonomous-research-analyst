import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { EvidencePanel } from '../components/EvidencePanel';
import type { EvidenceItem } from '../api/types';

describe('EvidencePanel', () => {
  it('renders nothing when evidence array is empty', () => {
    const { container } = render(<EvidencePanel evidence={[]} />);
    expect(container.firstChild).toBeNull();
  });

  it('renders backend Evidence schema with claim, supporting_text, and derived source_url', () => {
    const evidence: EvidenceItem[] = [
      {
        evidence_id: 'E1',
        subquestion: 'What is the impact on tech jobs?',
        claim: 'AI automation creates new engineering opportunities.',
        supporting_text: 'Demand for machine learning practitioners grew by 35% in 2025.',
        source_url: 'https://research.example.com/reports/ai-jobs.pdf',
        relevance: 0.92,
        confidence: 0.88,
        evidence_score: 0.90,
      },
    ];

    render(<EvidencePanel evidence={evidence} />);

    expect(screen.getByText('Evidence (1)')).toBeInTheDocument();
    expect(screen.getByText('What is the impact on tech jobs?')).toBeInTheDocument();
    expect(screen.getByText('AI automation creates new engineering opportunities.')).toBeInTheDocument();
    expect(screen.getByText(/Demand for machine learning practitioners grew by 35%/)).toBeInTheDocument();
    expect(screen.getByText('92% relevant')).toBeInTheDocument();

    const link = screen.getByRole('link', { name: /research\.example\.com ↗/ });
    expect(link).toBeInTheDocument();
    expect(link).toHaveAttribute('href', 'https://research.example.com/reports/ai-jobs.pdf');
  });

  it('handles legacy schema fields gracefully', () => {
    const evidence: EvidenceItem[] = [
      {
        id: 'legacy-1',
        content: 'Legacy evidence item text.',
        source: 'ArXiv',
        relevance_score: 0.78,
      },
    ];

    render(<EvidencePanel evidence={evidence} />);

    expect(screen.getByText('Legacy evidence item text.')).toBeInTheDocument();
    expect(screen.getByText('ArXiv')).toBeInTheDocument();
    expect(screen.getByText('78% relevant')).toBeInTheDocument();
  });
});
