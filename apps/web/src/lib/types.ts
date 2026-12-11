/**
 * DTO types, bound to the committed API contract of record:
 * docs/api/openapi.json for routes and request schemas, and
 * src/research/api/contracts.py for the response views (the snapshot
 * renders campaign response bodies as `{}`; the view models there are
 * the shapes the API actually returns — verified field-for-field).
 *
 * Wire rules (contract C-3): money and row versions are DECIMAL
 * STRINGS in responses, so no client ever loses int64 precision to a
 * float. Request bodies keep JSON numbers where the request schema
 * declares integers (CampaignCreate.budget_limit_micros).
 */

export interface WorkspaceView {
  id: string;
  name: string;
  durable?: boolean;
}

export interface WorkerCapability {
  capability: "ranking" | "research" | "knowledge" | "evaluation" | "import" | "reports";
  state: "ready" | "busy" | "degraded" | "stale" | "unavailable";
  checked_at: string | null;
  last_ready_at: string | null;
  pending: number;
  oldest_pending_at: string | null;
}

export interface ProjectView {
  durable?: boolean;
  id: string;
  workspace_id: string;
  name: string;
  domain: "rag_retrieval";
  status: "active" | "archived";
}

export interface BudgetView {
  limit_micros: string;
  spent_micros: string;
  reserved_micros: string;
  remaining_micros: string;
  uncertain_micros: string;
}

export interface CorpusView {
  id: string;
  name: string;
  documents: { document_id: string; source_version_id: string; content_sha256: string }[];
}

export type KnowledgeIndexStatus = { retrieval_modes?: ("bm25" | "vector" | "hybrid")[] } & (
  | { status: "unconfigured" | "unbuilt" }
  | { status: "queued" | "running" | "reconciling" | "failed"; id: string; error_code?: string }
  | { status: "ready"; id: string; chunk_count: number });

export interface KnowledgeUsage {
  operation: "indexing" | "search";
  calls: number;
  tokens: string;
  spent_micros: string;
  unsettled_calls: number;
  reserved_micros: string;
}

export interface DatasetVersionView {
  id: string;
  dataset_id: string;
  corpus_version_id: string | null;
  status: "ready";
  splits: { split: string; question_count: number; sha256: string }[];
}

export interface DatasetImportView {
  id: string;
  dataset_id: string;
  name: string;
  status: "queued" | "ready" | "failed";
}

export interface DatasetView {
  id: string;
  name: string;
  latest: DatasetVersionView;
}

export interface RetrievalConstraintInput {
  minimum_queries?: number | null;
  maximum_p95_query_ms?: number | null;
  maximum_query_error_rate?: number | null;
  maximum_query_provider_cost_micros?: number | null;
}

export interface ProtocolView {
  id: string;
  name: string;
  dataset_version_id: string;
  corpus_version_id: string;
  minimum_gain: number;
  constraints?: RetrievalConstraintInput;
  retrieval_operator?: "bm25" | "semantic";
  primary_metric: "recall_at_10";
  splits: DatasetVersionView["splits"];
}

export type WorkspaceRole = "owner" | "developer" | "viewer";

export interface WorkspaceMember {
  id: string;
  user_id: string;
  role: WorkspaceRole;
  revision: string;
}
export type BudgetDecision = "approved" | "denied";

export interface ApprovalView {
  id: string;
  base_budget_limit_micros: string;
  proposed_budget_limit_micros: string;
  reason: string;
  requested_by: string;
  action_sha256: string;
  expires_at: string;
  status: "pending" | BudgetDecision | "expired";
}

export interface ExperimentView {
  id: string;
  kind: "baseline" | "candidate";
  status: "planned" | "succeeded" | "failed";
  config: CandidateConfigInput;
  validation: EvaluationView | null;
  latest_validation_attempt: { id: string; purpose: "validation"; status: string } | null;
}

export interface EvaluationView {
  id: string;
  attempt_id: string;
  stage: "development" | "validation";
  passed: boolean;
  minimum_query_result?: { required: number; observed: number; passed: boolean } | null;
  p95_query_result?: { maximum_ms: number; observed_ms: number; passed: boolean } | null;
  query_error_result?: { maximum_rate: number; observed_rate: number; failed_queries: number; passed: boolean } | null;
  query_provider_cost_result?: { maximum_micros: number; observed_micros: number; basis: string; passed: boolean } | null;
  metrics: { name: string; value: number; unit: string; sample_count: number | null }[];
}

/**
 * The one campaign lifecycle (contract C-1, campaigns/state.py).
 * `frozen` is deliberately NOT a status: freezing is an event on a
 * draft plus a boolean property of the campaign. `outcome` is a
 * separate field, set exactly once when the campaign completes.
 */
export type CampaignStatus =
  | "draft"
  | "queued"
  | "running"
  | "pausing"
  | "paused"
  | "awaiting_approval"
  | "finalizing"
  | "cancelling"
  | "cancelled"
  | "completed"
  | "failed";

export const TERMINAL_STATUSES: ReadonlySet<CampaignStatus> = new Set([
  "cancelled",
  "completed",
  "failed",
]);

export type CampaignOutcome =
  | "verified_improvement"
  | "no_verified_improvement"
  | "inconclusive";

export interface CampaignView {
  durable?: boolean;
  updated_at?: string | null;
  protocol_id?: string | null;
  wait_reason?: string | null;
  id: string;
  workspace_id: string;
  project_id: string;
  objective: string;
  hypothesis: string;
  created_at?: string;
  status: CampaignStatus;
  /** Set only when the campaign has completed. */
  outcome: CampaignOutcome | null;
  verification_status?: "development_only" | "independently_evaluated";
  baseline_config?: CandidateConfigInput;
  /** True once the freeze command has sealed the campaign's inputs. */
  frozen: boolean;
  candidate_limit: number;
  /** Authorization cap in integer USD micros, as a decimal string. */
  budget_limit_micros: string;
  /** Predeclared minimum meaningful Recall@10 gain, 0..1. */
  minimum_gain: number;
  /** Row version as a decimal string; also the ETag value. */
  row_version: string;
  event_sequence: number;
}

/**
 * The immutable campaign report (campaigns/reporting.py CampaignReport,
 * rendered by GET C/report). Active campaigns return REPORT_PENDING.
 */
export interface CampaignReportView {
  retrieval_backend?: string | null;
  recommended_config?: CandidateConfigInput | null;
  evaluation_stage?: "confirmation" | "validation" | "inconclusive" | null;
  outcome_reason?: "confirmed_gain" | "confirmation_gain_below_threshold" |
    "confirmation_constraints_failed" | "validation_did_not_select_candidate" | "evaluation_inconclusive" | null;
  confirmation_eligible?: { baseline: boolean; candidate: boolean } | null;
  confirmation_sample_counts?: { baseline: number; candidate: number } | null;
  reproducibility?: {
    frozen_fingerprint: string;
    protocol_id: string | null;
    dataset_version_id: string | null;
    source_versions: Record<string, string>;
    baseline_config: CandidateConfigInput;
    evaluator_build: string;
    rate_card_version: string | null;
    provenance?: {
      corpus_version_id: string;
      corpus_sha256: string;
      dataset_sha256: string;
      protocol_sha256: string;
      operator_version: string;
      evaluator_version: string;
      split_digests: Record<string, string>;
      source_digests: Record<string, string>;
      configuration_digests: Record<string, string>;
      ranking_attempts: {
        experiment_id: string;
        attempt_id: string;
        stage: "validation" | "confirmation";
        backend: string;
        engine_version: string | null;
        ranking_artifact_sha256: string[];
      }[];
    } | null;
  } | null;
  campaign_id: string;
  outcome: CampaignOutcome;
  baseline_recall_at_10: number | null;
  baseline_validation_recall_at_10?: number | null;
  verification_status?: "development_only" | "independently_evaluated";
  winner_config: Record<string, unknown> | null;
  winner_validation_recall_at_10: number | null;
  winner_holdout_recall_at_10: number | null;
  baseline_holdout_recall_at_10: number | null;
  minimum_gain: number;
  spent_micros: number;
  revision: number;
  fingerprint: string;
}

export interface SourceVersionView {
  id: string;
  source_id: string;
  workspace_id: string;
  project_id: string;
  name: string;
  kind: string;
  revision: number;
  status: "ready";
  content_sha256: string;
  size_bytes: number;
}

export interface KnowledgeHit {
  chunk_id: string;
  source_id: string;
  source_version_id: string;
  source_name: string;
  excerpt: string;
  score: number;
}

export interface ArtifactView {
  reference_baseline_source_eligible?: boolean;
  id: string;
  workspace_id: string;
  project_id: string;
  name: string;
  media_type: string;
  content_sha256: string;
  size_bytes: number;
}

export interface UserView {
  id: string;
  display_name: string | null;
  workspace_ids: string[];
  workspace_roles?: Record<string, WorkspaceRole>;
}

/** Keyset list envelope: `next_cursor` is set exactly when more remain. */
export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

/** CampaignCreate request body (snapshot schema; numbers stay numbers). */
export interface CampaignCreateInput {
  durable?: { protocol_id: string; baseline_config: CandidateConfigInput; candidates: CandidateConfigInput[];
    start_immediately?: boolean; research_plan_id?: string };
  objective: string;
  hypothesis: string;
  candidate_limit: number;
  budget_limit_micros: number;
  minimum_gain: number;
}

/** CampaignPatch request body: every field optional, absent = keep. */
export interface CampaignPatchInput {
  objective?: string;
  hypothesis?: string;
  candidate_limit?: number;
  budget_limit_micros?: number;
  minimum_gain?: number;
}

/**
 * One candidate's retrieval configuration (experiments/config.py
 * CandidateConfig, strictly validated server-side at freeze: an
 * unknown key fails the request with 422). `rrf_k` is required for
 * hybrid retrieval and forbidden otherwise; overlap < chunk size.
 */
export interface CandidateConfigInput {
  chunk_size: number;
  chunk_overlap: number;
  retrieval_mode: "bm25" | "vector" | "hybrid";
  rrf_k?: number | null;
  bm25_b: number;
}

/** FreezeRequest body (snapshot schema): corpus, splits, candidates. */
export interface FreezeRequestInput {
  documents: Record<string, string>;
  corpus_version_id?: string;
  source_versions?: Record<string, string>;
  baseline_config?: CandidateConfigInput;
  protocol_id?: string;
  validation_queries?: Record<string, string>;
  holdout_queries?: Record<string, string>;
  validation_labels?: Record<string, string[]>;
  holdout_labels?: Record<string, string[]>;
  candidates: CandidateConfigInput[];
}

/** Composite scope: IDs come from the URL, never inferred from labels (§3). */
export interface ProjectScope {
  workspaceId: string;
  projectId: string;
}

export interface CampaignScope extends ProjectScope {
  campaignId: string;
}
export interface BaselinePreview {
  questions_checked: number;
  development_questions: number;
  questions_with_misses: number;
  examples: {
    query_id: string;
    query: string;
    retrieved: EvidenceDocument[];
    missed: EvidenceDocument[];
  }[];
}

export interface DraftDevelopmentReview {
  id: string;
  revision: string;
  status: "queued" | "ready" | "failed";
  result: (BaselinePreview & {
    experiments: { experiment_id: string; kind: "baseline" | "candidate"; config: CandidateConfigInput;
      recall_at_10: number; mrr_at_10: number }[];
  }) | null;
}

export type DraftResearch =
  | { status: "unrequested" }
  | { status: "running" | "paused" | "completed" | "failed" | "cancelled"; id: string; max_rounds: number; rounds_completed: number;
    control_version: string; stop_reason: string | null; next_eligible_at?: string | null; results: { round: number; added_candidates: number;
      findings: Record<string, { summary: string }> }[] };

export interface CandidateProposal {
  summary: string;
  config: CandidateConfigInput | null;
  evidence_query_ids: string[];
}

export interface DevelopmentComparison {
  questions_checked: number;
  improved: number;
  regressed: number;
  examples: { query_id: string; query: string; gained: EvidenceDocument[]; lost: EvidenceDocument[] }[];
}

interface EvidenceDocument {
  document_id: string;
  source_version_id: string;
  name: string;
}

