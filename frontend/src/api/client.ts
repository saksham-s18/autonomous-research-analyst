/**
 * Typed API client for the Autonomous Research Analyst backend.
 * All requests go through the Vite dev proxy: /api → http://localhost:8000/api
 */

import type {
  CreateResearchRequest,
  ResearchSession,
  ResearchStatusResponse,
} from './types';

const BASE = '/api';

class ApiError extends Error {
  readonly status: number;

  constructor(
    status: number,
    message: string,
  ) {
    super(message);
    this.status = status;
    this.name = 'ApiError';
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    headers: { 'Content-Type': 'application/json', ...init?.headers },
    ...init,
  });

  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      detail = body?.detail ?? detail;
    } catch {
      // ignore parse failure
    }
    throw new ApiError(res.status, detail);
  }

  // 204 No Content — return undefined
  if (res.status === 204) return undefined as unknown as T;

  return res.json() as Promise<T>;
}

/* ── Research endpoints ──────────────────────────────── */

export function createResearch(data: CreateResearchRequest): Promise<ResearchSession> {
  return request<ResearchSession>('/research', {
    method: 'POST',
    body: JSON.stringify(data),
  });
}

export function listResearch(): Promise<ResearchSession[]> {
  return request<ResearchSession[]>('/research');
}

export function getResearch(id: string): Promise<ResearchSession> {
  return request<ResearchSession>(`/research/${id}`);
}

export function getResearchStatus(id: string): Promise<ResearchStatusResponse> {
  return request<ResearchStatusResponse>(`/research/${id}/status`);
}

export function deleteResearch(id: string): Promise<void> {
  return request<void>(`/research/${id}`, { method: 'DELETE' });
}

export { ApiError };
