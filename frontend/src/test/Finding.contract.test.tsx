import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { FindingsPanel } from '../components/EvidencePanel';
import type { Finding } from '../api/types';

describe('Finding contract', () => {
  it('renders the backend finding shape (claim + evidence_ids)', () => {
    const findings: Finding[] = [
      {
        claim: 'AI automation changes demand for routine tasks.',
        evidence_ids: ['E1', 'E2'],
      },
    ];

    render(<FindingsPanel findings={findings} confidence={0.82} />);

    expect(
      screen.getByText('AI automation changes demand for routine tasks.'),
    ).toBeInTheDocument();
    expect(screen.getByText('[E1]')).toBeInTheDocument();
    expect(screen.getByText('[E2]')).toBeInTheDocument();
    expect(screen.getByText('82%')).toBeInTheDocument();
  });

  it('renders citation numbers against their corresponding findings', () => {
    const findings: Finding[] = [
      { claim: 'First claim.', evidence_ids: ['E1', 'E2'] },
      { claim: 'Second claim.', evidence_ids: ['E2'] },
    ];

    render(
      <FindingsPanel
        findings={findings}
        confidence={0.7}
        findingCitations={[[1, 2], [2]]}
      />,
    );

    expect(screen.getByText('First claim.')).toBeInTheDocument();
    expect(screen.getByText('Second claim.')).toBeInTheDocument();

    const firstFinding = screen.getByText('First claim.').closest('li');
    const secondFinding = screen.getByText('Second claim.').closest('li');

    expect(firstFinding).not.toBeNull();
    expect(secondFinding).not.toBeNull();

    // First finding cites sources [1] and [2]; the second cites only [2].
    expect(firstFinding?.textContent).toContain('Citations:');
    expect(firstFinding?.textContent).toContain('[1]');
    expect(firstFinding?.textContent).toContain('[2]');
    expect(secondFinding?.textContent).toContain('[2]');
    expect(secondFinding?.textContent).not.toContain('[1]');
  });

  it('renders findings even when citation numbers are absent', () => {
    render(
      <FindingsPanel
        findings={[{ claim: 'No citations yet.', evidence_ids: ['E1'] }]}
        confidence={null}
        findingCitations={null}
      />,
    );

    expect(screen.getByText('No citations yet.')).toBeInTheDocument();
    expect(screen.getByText('[E1]')).toBeInTheDocument();
    expect(screen.queryByText('Citations:')).not.toBeInTheDocument();
  });

  it('still renders the legacy finding shape', () => {
    const findings: Finding[] = [
      {
        content: 'Legacy finding text.',
        supporting_evidence_ids: ['E9'],
      },
    ];

    render(<FindingsPanel findings={findings} confidence={null} />);

    expect(screen.getByText('Legacy finding text.')).toBeInTheDocument();
    expect(screen.getByText('[E9]')).toBeInTheDocument();
  });
});
