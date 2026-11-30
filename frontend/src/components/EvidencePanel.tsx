import ReactMarkdown from 'react-markdown';
import type { Citation, Conflict, EvidenceItem, Finding } from '../api/types';
import './EvidencePanel.css';

/* ── Helpers ──────────────────────────────────────────── */
function asString(val: unknown): string {
  if (typeof val === 'string') return val;
  if (typeof val === 'number' || typeof val === 'boolean') return String(val);
  return '';
}

function hostname(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, '');
  } catch {
    return url;
  }
}

/* ── Confidence meter ─────────────────────────────────── */
interface ConfidenceMeterProps {
  value: number;
}

function ConfidenceMeter({ value }: ConfidenceMeterProps) {
  const pct = Math.round(value * 100);
  const level = pct >= 75 ? 'high' : pct >= 50 ? 'medium' : 'low';
  return (
    <div className="confidence">
      <span className="confidence__label">Confidence</span>
      <div className="confidence__bar-wrap">
        <div
          className={`confidence__bar confidence__bar--${level}`}
          style={{ width: `${pct}%` }}
          role="meter"
          aria-valuenow={pct}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label={`${pct}% confidence`}
        />
      </div>
      <span className="confidence__pct">{pct}%</span>
    </div>
  );
}

/* ── Report body ──────────────────────────────────────── */
interface ReportBodyProps {
  markdown: string;
}

export function ReportBody({ markdown }: ReportBodyProps) {
  return (
    <article className="report-body" aria-label="Research report">
      <ReactMarkdown>{markdown}</ReactMarkdown>
    </article>
  );
}

/* ── Findings ─────────────────────────────────────────── */
interface FindingsPanelProps {
  findings: Finding[];
  confidence: number | null;
  /** Citation numbers per finding, aligned by index with `findings`. */
  findingCitations?: number[][] | null;
}

export function FindingsPanel({
  findings,
  confidence,
  findingCitations,
}: FindingsPanelProps) {
  if (findings.length === 0) return null;
  return (
    <section className="ep-section" aria-labelledby="findings-heading">
      <div className="ep-section__header">
        <h2 className="ep-section__heading" id="findings-heading">
          Key Findings
        </h2>
        {confidence != null && <ConfidenceMeter value={confidence} />}
      </div>
      <ol className="findings-list">
        {findings.map((f, i) => {
          const claim = asString(f.claim) || asString(f.content);
          const evidenceIds = Array.isArray(f.evidence_ids)
            ? f.evidence_ids
            : Array.isArray(f.supporting_evidence_ids)
              ? f.supporting_evidence_ids
              : [];
          const citations = Array.isArray(findingCitations?.[i])
            ? (findingCitations[i] as number[])
            : [];

          return (
            <li key={asString(f.id) || i} className="finding-item">
              <span className="finding-item__num">{i + 1}</span>
              <div className="finding-item__body">
                <p className="finding-item__content">{claim}</p>
                {(citations.length > 0 || evidenceIds.length > 0) && (
                  <div className="finding-item__tags">
                    {citations.length > 0 && (
                      <span className="finding-item__tag-label">Citations:</span>
                    )}
                    {citations.map((citation) => (
                      <span key={`c${citation}`} className="finding-item__tag">
                        [{citation}]
                      </span>
                    ))}
                    {evidenceIds.length > 0 && (
                      <span className="finding-item__tag-label">Traceable Evidence:</span>
                    )}
                    {evidenceIds.map((eid) => (
                      <span key={eid} className="finding-item__tag">
                        [{eid}]
                      </span>
                    ))}
                  </div>
                )}
              </div>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

/* ── Evidence ─────────────────────────────────────────── */
interface EvidencePanelProps {
  evidence: EvidenceItem[];
}

export function EvidencePanel({ evidence }: EvidencePanelProps) {
  if (evidence.length === 0) return null;
  return (
    <section className="ep-section" aria-labelledby="evidence-heading">
      <h2 className="ep-section__heading" id="evidence-heading">
        Evidence ({evidence.length})
      </h2>
      <div className="evidence-grid">
        {evidence.map((item, i) => {
          const id = asString(item.evidence_id || item.id) || `E${i + 1}`;
          const url = asString(item.source_url || item.url);
          const source = asString(item.source);
          const displaySource = url ? hostname(url) : source || 'Source';
          const primaryContent = asString(item.claim || item.content);
          const supportingText = asString(item.supporting_text);
          const relevance = item.relevance ?? item.relevance_score;

          return (
            <div key={id} className="evidence-card">
              {item.subquestion && (
                <p className="evidence-card__sub">{asString(item.subquestion)}</p>
              )}
              <p className="evidence-card__content">{primaryContent}</p>
              {supportingText && supportingText !== primaryContent && (
                <p className="evidence-card__supporting">
                  &ldquo;{supportingText}&rdquo;
                </p>
              )}
              <div className="evidence-card__footer">
                {url ? (
                  <a
                    href={url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="evidence-card__source"
                  >
                    {displaySource} ↗
                  </a>
                ) : (
                  <span className="evidence-card__source">{displaySource}</span>
                )}
                {relevance != null && (
                  <span className="evidence-card__score">
                    {Math.round(Number(relevance) * 100)}% relevant
                  </span>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}

/* ── Citations ────────────────────────────────────────── */
interface CitationsPanelProps {
  citations: Citation[];
}

export function CitationsPanel({ citations }: CitationsPanelProps) {
  if (citations.length === 0) return null;
  return (
    <section className="ep-section" aria-labelledby="citations-heading">
      <h2 className="ep-section__heading" id="citations-heading">
        Sources ({citations.length})
      </h2>
      <ol className="citations-list">
        {citations.map((c, i) => {
          const url = asString(c.url);
          const title = asString(c.title) || asString(c.source) || url || `Source ${i + 1}`;
          return (
            <li key={asString(c.id) || i} className="citation-item">
              <span className="citation-item__num">[{i + 1}]</span>
              <div className="citation-item__body">
                {url ? (
                  <a
                    href={url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="citation-item__title"
                  >
                    {title}
                  </a>
                ) : (
                  <span className="citation-item__title">{title}</span>
                )}
                {c.accessed_at && (
                  <span className="citation-item__date">
                    Accessed {new Date(asString(c.accessed_at)).toLocaleDateString()}
                  </span>
                )}
              </div>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

/* ── Conflicts ────────────────────────────────────────── */
interface ConflictsPanelProps {
  conflicts: Conflict[];
}

export function ConflictsPanel({ conflicts }: ConflictsPanelProps) {
  if (conflicts.length === 0) return null;
  return (
    <section className="ep-section" aria-labelledby="conflicts-heading">
      <h2 className="ep-section__heading" id="conflicts-heading">
        Detected Conflicts ({conflicts.length})
      </h2>
      <div className="conflicts-list">
        {conflicts.map((c, i) => (
          <div key={asString(c.id) || i} className="conflict-item">
            <span className="conflict-item__icon" aria-hidden="true">⚠</span>
            <p className="conflict-item__desc">{asString(c.description)}</p>
          </div>
        ))}
      </div>
    </section>
  );
}
