/**
 * Tests for the API client module.
 * Uses fetch mocking — no real network calls.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, createResearch, deleteResearch, getResearch, listResearch } from '../api/client';
import type { ResearchSession } from '../api/types';

const MOCK_SESSION: ResearchSession = {
  id: 'abc-123',
  question: 'What causes antibiotic resistance?',
  status: 'completed',
  confidence: 0.82,
  final_report: '## Report\nSome findings.',
  created_at: '2024-01-01T00:00:00Z',
  updated_at: '2024-01-01T00:01:00Z',
  research_plan: null,
  evidence: null,
  findings: null,
  finding_citations: null,
  citations: null,
  conflicts: null,
};

function mockFetch(body: unknown, status = 200) {
  return vi.fn().mockResolvedValue({
    ok: status >= 200 && status < 300,
    status,
    json: () => Promise.resolve(body),
  });
}

describe('API client', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', mockFetch(MOCK_SESSION));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('createResearch posts to /api/research', async () => {
    const session = await createResearch({ question: 'Test question' });
    expect(session.id).toBe('abc-123');
    expect(fetch).toHaveBeenCalledWith(
      '/api/research',
      expect.objectContaining({ method: 'POST' }),
    );
  });

  it('listResearch fetches /api/research', async () => {
    vi.stubGlobal('fetch', mockFetch([MOCK_SESSION]));
    const sessions = await listResearch();
    expect(sessions).toHaveLength(1);
    expect(sessions[0].question).toBe('What causes antibiotic resistance?');
  });

  it('getResearch fetches /api/research/:id', async () => {
    const session = await getResearch('abc-123');
    expect(session.status).toBe('completed');
    expect(fetch).toHaveBeenCalledWith('/api/research/abc-123', expect.anything());
  });

  it('deleteResearch calls DELETE /api/research/:id', async () => {
    vi.stubGlobal('fetch', mockFetch(undefined, 204));
    await expect(deleteResearch('abc-123')).resolves.toBeUndefined();
    expect(fetch).toHaveBeenCalledWith(
      '/api/research/abc-123',
      expect.objectContaining({ method: 'DELETE' }),
    );
  });

  it('throws ApiError on 404', async () => {
    vi.stubGlobal('fetch', mockFetch({ detail: 'Not found' }, 404));
    await expect(getResearch('missing')).rejects.toThrow(ApiError);
    await expect(getResearch('missing')).rejects.toMatchObject({ status: 404 });
  });

  it('ResearchSession includes evidence-rich fields', () => {
    const session: ResearchSession = {
      ...MOCK_SESSION,
      evidence: [{ content: 'test', source: 'PubMed' }],
      findings: [{ content: 'Finding A' }],
      citations: [{ title: 'Study X', url: 'https://example.com' }],
      conflicts: [{ description: 'Source A contradicts Source B' }],
    };
    expect(session.evidence).toHaveLength(1);
    expect(session.findings).toHaveLength(1);
    expect(session.citations![0].title).toBe('Study X');
    expect(session.conflicts![0].description).toContain('contradicts');
  });
});
