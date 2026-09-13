import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { deleteResearch, listResearch } from '../api/client';
import type { ResearchSession } from '../api/types';
import { StatusBadge } from '../components/StatusBadge';
import './SessionsPage.css';

function formatDate(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function isActive(session: ResearchSession): boolean {
  if (session.final_report) return false;
  return ['pending', 'planning', 'researching', 'synthesizing'].includes(session.status);
}

export function SessionsPage() {
  const [sessions, setSessions] = useState<ResearchSession[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<string | null>(null);

  async function fetchSessions() {
    try {
      const data = await listResearch();
      // Most recent first
      setSessions(data.sort((a, b) => b.created_at.localeCompare(a.created_at)));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load sessions.');
    } finally {
      setLoading(false);
    }
  }

  async function handleDelete(id: string, e: React.MouseEvent) {
    e.preventDefault();
    e.stopPropagation();
    if (!window.confirm('Delete this research session? This cannot be undone.')) return;
    setDeleting(id);
    try {
      await deleteResearch(id);
      setSessions((prev) => prev.filter((s) => s.id !== id));
    } catch (err) {
      alert(err instanceof Error ? err.message : 'Failed to delete session.');
    } finally {
      setDeleting(null);
    }
  }

  useEffect(() => {
    fetchSessions();
  }, []);

  if (loading) {
    return (
      <div className="sessions">
        <div className="sessions__loading">
          <span className="spinner spinner--lg" aria-hidden="true" />
          <span>Loading sessions…</span>
        </div>
      </div>
    );
  }

  return (
    <div className="sessions">
      <div className="sessions__header">
        <h1 className="sessions__heading">Research Sessions</h1>
        <Link to="/" className="btn btn--ghost btn--sm">
          + New research
        </Link>
      </div>

      {error && (
        <div className="sessions__error" role="alert">
          {error}
        </div>
      )}

      {sessions.length === 0 ? (
        <div className="sessions__empty">
          <p>No sessions yet.</p>
          <Link to="/" className="btn btn--primary">
            Start your first research
          </Link>
        </div>
      ) : (
        <ol className="sessions__list">
          {sessions.map((session) => (
            <li key={session.id} className="session-row">
              <Link
                to={`/sessions/${session.id}`}
                className="session-row__link"
                aria-label={`View research: ${session.question}`}
              >
                <div className="session-row__main">
                  <p className="session-row__question">{session.question}</p>
                  <div className="session-row__meta">
                    <StatusBadge status={session.final_report ? 'completed' : session.status} />
                    {session.confidence != null && (
                      <span className="session-row__confidence">
                        {Math.round(session.confidence * 100)}% confidence
                      </span>
                    )}
                    <span className="session-row__date">{formatDate(session.created_at)}</span>
                  </div>
                </div>
                <div className="session-row__actions" onClick={(e) => e.preventDefault()}>
                  {isActive(session) && (
                    <span className="spinner" aria-label="Research in progress" />
                  )}
                  <button
                    id={`delete-session-${session.id}`}
                    type="button"
                    className="session-row__delete"
                    onClick={(e) => handleDelete(session.id, e)}
                    disabled={deleting === session.id}
                    aria-label="Delete session"
                  >
                    {deleting === session.id ? '…' : '×'}
                  </button>
                </div>
              </Link>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
