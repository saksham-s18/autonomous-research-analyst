import { useParams, Link } from 'react-router-dom';
import { useResearchSession } from '../hooks/useResearchSession';
import { StatusBadge } from '../components/StatusBadge';
import { ResearchProgressPanel } from '../components/ResearchProgress';
import {
  ReportBody,
  FindingsPanel,
  EvidencePanel,
  CitationsPanel,
  ConflictsPanel,
} from '../components/EvidencePanel';
import './ResearchDetailPage.css';

const ACTIVE_STATUSES = ['pending', 'planning', 'researching', 'synthesizing'];

function formatDate(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function ResearchDetailPage() {
  const { id } = useParams<{ id: string }>();
  const { session, liveStatus, loading, error } = useResearchSession(id);

  if (loading) {
    return (
      <div className="detail detail--centered">
        <span className="spinner spinner--lg" aria-hidden="true" />
        <p className="detail__loading-label">Loading research…</p>
      </div>
    );
  }

  if (error) {
    return (
      <div className="detail detail--centered">
        <div className="detail__error" role="alert">
          <strong>Error</strong> — {error}
        </div>
        <Link to="/sessions" className="btn btn--ghost">
          Back to sessions
        </Link>
      </div>
    );
  }

  if (!session) return null;

  const currentStatus = liveStatus?.status ?? session.status;
  const isComplete = session.status === 'completed' || Boolean(session.final_report);
  const isFailed = currentStatus === 'failed' || currentStatus === 'synthesis_failed';
  const isActive = !isComplete && !isFailed && ACTIVE_STATUSES.includes(currentStatus);

  const progress = liveStatus?.progress ?? null;

  // Extract evidence-rich fields, with safe empty fallbacks
  const findings = session.findings ?? [];
  const findingCitations = session.finding_citations ?? [];
  const evidence = session.evidence ?? [];
  const citations = session.citations ?? [];
  const conflicts = session.conflicts ?? [];

  const hasFindings = findings.length > 0;
  const hasEvidence = evidence.length > 0;
  const hasCitations = citations.length > 0;
  const hasConflicts = conflicts.length > 0;

  return (
    <div className="detail">
      {/* ── Breadcrumb ─────────────────────────────────── */}
      <nav className="detail__breadcrumb" aria-label="Breadcrumb">
        <Link to="/sessions" className="detail__breadcrumb-link">
          Sessions
        </Link>
        <span className="detail__breadcrumb-sep" aria-hidden="true">/</span>
        <span className="detail__breadcrumb-current" aria-current="page">
          Research
        </span>
      </nav>

      {/* ── Header ────────────────────────────────────── */}
      <header className="detail__header">
        <div className="detail__header-meta">
          <StatusBadge status={isComplete ? 'completed' : currentStatus} />
          <time
            className="detail__date"
            dateTime={session.created_at}
            title={`Updated: ${formatDate(session.updated_at)}`}
          >
            {formatDate(session.created_at)}
          </time>
        </div>
        <h1 className="detail__question">{session.question}</h1>
      </header>

      {/* ── Active progress ────────────────────────────── */}
      {isActive && progress && (
        <div className="detail__progress">
          <ResearchProgressPanel status={currentStatus} progress={progress} />
        </div>
      )}

      {isActive && !progress && (
        <div className="detail__progress">
          <div className="detail__wait">
            <span className="spinner" aria-hidden="true" />
            <span>Research in progress — checking for updates…</span>
          </div>
        </div>
      )}

      {/* ── Failed state ───────────────────────────────── */}
      {isFailed && (
        <div className="detail__failed" role="alert">
          <strong>Research did not complete.</strong>
          {liveStatus?.error && (
            <p className="detail__failed-reason">{liveStatus.error}</p>
          )}
        </div>
      )}

      {/* ── Completed report ───────────────────────────── */}
      {isComplete && (
        <>
          {/* ── Findings (above the fold) ─────────────── */}
          {hasFindings && (
            <section className="detail__section">
              <FindingsPanel
                findings={findings}
                confidence={session.confidence}
                findingCitations={findingCitations}
              />
            </section>
          )}

          {/* ── Full report ───────────────────────────── */}
          {session.final_report && (
            <section className="detail__section detail__section--report">
              <h2 className="detail__section-heading">Full Report</h2>
              <ReportBody markdown={session.final_report} />
            </section>
          )}

          {/* ── Conflicts ─────────────────────────────── */}
          {hasConflicts && (
            <section className="detail__section">
              <ConflictsPanel conflicts={conflicts} />
            </section>
          )}

          {/* ── Evidence ──────────────────────────────── */}
          {hasEvidence && (
            <section className="detail__section">
              <EvidencePanel evidence={evidence} />
            </section>
          )}

          {/* ── Citations ─────────────────────────────── */}
          {hasCitations && (
            <section className="detail__section">
              <CitationsPanel citations={citations} />
            </section>
          )}

          {/* ── No results fallback ───────────────────── */}
          {!session.final_report && !hasFindings && (
            <div className="detail__empty">
              Research completed but no report was generated.
            </div>
          )}
        </>
      )}

      {/* ── Session ID ─────────────────────────────────── */}
      <footer className="detail__footer">
        <span className="detail__id" title="Research session ID">
          {session.id}
        </span>
      </footer>
    </div>
  );
}
