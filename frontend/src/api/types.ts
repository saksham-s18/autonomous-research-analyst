/**
 * TypeScript representations of backend API schemas.
 * Mirrors backend/app/schemas/research.py exactly.
 */

export type ResearchStatus =
  | 'pending'
  | 'planning'
  | 'researching'
  | 'synthesizing'
  | 'completed'
  | 'synthesis_failed'
  | 'failed';

export interface ResearchProgress {
  completed_subquestions: number;
  total_subquestions: number;
  research_iterations: number;
  max_research_iterations: number;
}

export interface ResearchStatusResponse {
  id: string;
  status: ResearchStatus;
  progress: ResearchProgress;
  error: string | null;
}

/** A single evidence item as stored by the research workflow. */
export interface EvidenceItem {
  evidence_id?: string;
  id?: string;
  claim?: string;
  content?: string;
  supporting_text?: string;
  source_url?: string;
  source?: string;
  url?: string;
  subquestion?: string;
  relevance?: number;
  relevance_score?: number;
  confidence?: number;
  evidence_score?: number;
  [key: string]: unknown;
}


/** A single finding extracted from evidence. */
export interface Finding {
  id?: string;
  content: string;
  confidence?: number;
  supporting_evidence_ids?: string[];
  [key: string]: unknown;
}

/** A single citation record. */
export interface Citation {
  id?: string;
  title?: string;
  url?: string;
  source?: string;
  accessed_at?: string;
  [key: string]: unknown;
}

/** A detected conflict between evidence sources. */
export interface Conflict {
  id?: string;
  description: string;
  sources?: string[];
  [key: string]: unknown;
}

/** A subquestion in the research plan. */
export interface ResearchPlanItem {
  subquestion: string;
  [key: string]: unknown;
}

export interface ResearchPlan {
  subquestions?: ResearchPlanItem[] | string[];
  [key: string]: unknown;
}

/** Full research session as returned by GET /api/research/{id} */
export interface ResearchSession {
  id: string;
  question: string;
  status: ResearchStatus;
  confidence: number | null;
  final_report: string | null;
  created_at: string;
  updated_at: string;

  /* Evidence-rich fields — present after research completes */
  research_plan: ResearchPlan | null;
  evidence: EvidenceItem[] | null;
  findings: Finding[] | null;
  /** Citation numbers for each finding, positionally aligned with `findings`. */
  finding_citations: number[][] | null;
  citations: Citation[] | null;
  conflicts: Conflict[] | null;
}

export interface CreateResearchRequest {
  question: string;
}
