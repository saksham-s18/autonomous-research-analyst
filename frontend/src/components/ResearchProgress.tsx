import type { ResearchProgress, ResearchStatus } from '../api/types';
import './ResearchProgress.css';

const STATUS_LABEL: Partial<Record<ResearchStatus, string>> = {
  pending: 'Queued',
  planning: 'Building research plan…',
  researching: 'Gathering and evaluating evidence…',
  synthesizing: 'Synthesising findings…',
};

interface ResearchProgressProps {
  status: ResearchStatus;
  progress: ResearchProgress;
}

export function ResearchProgressPanel({ status, progress }: ResearchProgressProps) {
  const { completed_subquestions, total_subquestions, research_iterations, max_research_iterations } =
    progress;

  const hasSubquestions = total_subquestions > 0;
  const subPct = hasSubquestions ? (completed_subquestions / total_subquestions) * 100 : 0;

  const label = STATUS_LABEL[status] ?? status;

  return (
    <div className="rp" role="status" aria-live="polite">
      <div className="rp__head">
        <span className="spinner" aria-hidden="true" />
        <span className="rp__label">{label}</span>
      </div>

      {hasSubquestions && (
        <div className="rp__track">
          <div className="rp__track-label">
            Subquestions
            <span className="rp__track-count">
              {completed_subquestions} / {total_subquestions}
            </span>
          </div>
          <div className="progress-bar" aria-valuenow={Math.round(subPct)} aria-valuemin={0} aria-valuemax={100} role="progressbar">
            <div className="progress-bar__fill" style={{ width: `${subPct}%` }} />
          </div>
        </div>
      )}

      {max_research_iterations > 0 && (
        <div className="rp__track">
          <div className="rp__track-label">
            Research iterations
            <span className="rp__track-count">
              {research_iterations} / {max_research_iterations}
            </span>
          </div>
          <div className="progress-bar" role="progressbar" aria-valuenow={research_iterations} aria-valuemin={0} aria-valuemax={max_research_iterations}>
            <div
              className="progress-bar__fill"
              style={{ width: `${(research_iterations / max_research_iterations) * 100}%` }}
            />
          </div>
        </div>
      )}

      {!hasSubquestions && (
        <div className="progress-bar">
          <div className="progress-bar__fill progress-bar__fill--indeterminate" />
        </div>
      )}
    </div>
  );
}
