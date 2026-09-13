import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { createResearch } from '../api/client';
import type { CreateResearchRequest } from '../api/types';
import './HomePage.css';

const EXAMPLE_QUESTIONS = [
  'What are the long-term cardiovascular effects of ultra-processed food consumption?',
  'How does attention restoration theory explain the cognitive benefits of nature exposure?',
  'What mechanisms underlie antibiotic resistance in hospital-acquired infections?',
];

export function HomePage() {
  const navigate = useNavigate();
  const [question, setQuestion] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const trimmed = question.trim();
    if (!trimmed) return;

    setSubmitting(true);
    setError(null);

    try {
      const payload: CreateResearchRequest = { question: trimmed };
      const session = await createResearch(payload);
      navigate(`/sessions/${session.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to start research.');
      setSubmitting(false);
    }
  }

  function handleExample(q: string) {
    setQuestion(q);
  }

  return (
    <div className="home">
      <div className="home__hero">
        <h1 className="home__heading">Ask a research question.</h1>
        <p className="home__subheading">
          The analyst searches, evaluates evidence, resolves conflicts, and
          synthesises a cited report — autonomously.
        </p>
      </div>

      <form className="home__form" onSubmit={handleSubmit} noValidate>
        <div className="field">
          <label className="field__label" htmlFor="research-question">
            Research question
          </label>
          <textarea
            id="research-question"
            className="textarea home__textarea"
            rows={4}
            placeholder="e.g. What are the long-term health effects of sleep deprivation in adults?"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            disabled={submitting}
            maxLength={5000}
          />
          <div className="home__meta">
            <span className="field__hint">
              Be specific. The more focused the question, the more useful the analysis.
            </span>
            <span className="home__char-count" aria-live="polite">
              {question.length}/5000
            </span>
          </div>
        </div>

        {error && (
          <div className="home__error" role="alert">
            {error}
          </div>
        )}

        <div className="home__actions">
          <button
            id="submit-research-btn"
            type="submit"
            className="btn btn--primary"
            disabled={submitting || !question.trim()}
          >
            {submitting ? (
              <>
                <span className="spinner" aria-hidden="true" />
                Starting…
              </>
            ) : (
              'Begin Research'
            )}
          </button>
        </div>
      </form>

      <div className="home__examples">
        <p className="home__examples-label">Example questions</p>
        <ul className="home__examples-list">
          {EXAMPLE_QUESTIONS.map((q) => (
            <li key={q}>
              <button
                type="button"
                className="home__example-btn"
                onClick={() => handleExample(q)}
              >
                {q}
              </button>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
