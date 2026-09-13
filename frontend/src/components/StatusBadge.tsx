import type { ResearchStatus } from '../api/types';

const LABELS: Record<ResearchStatus, string> = {
  pending: 'Pending',
  planning: 'Planning',
  researching: 'Researching',
  synthesizing: 'Synthesising',
  completed: 'Completed',
  synthesis_failed: 'Synthesis failed',
  failed: 'Failed',
};

const VARIANT: Record<ResearchStatus, string> = {
  pending: 'badge--pending',
  planning: 'badge--active',
  researching: 'badge--active',
  synthesizing: 'badge--active',
  completed: 'badge--done',
  synthesis_failed: 'badge--error',
  failed: 'badge--error',
};

interface StatusBadgeProps {
  status: ResearchStatus;
}

export function StatusBadge({ status }: StatusBadgeProps) {
  return (
    <span className={`badge ${VARIANT[status] ?? 'badge--pending'}`}>
      {LABELS[status] ?? status}
    </span>
  );
}
