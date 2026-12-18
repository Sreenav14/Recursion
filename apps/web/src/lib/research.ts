import type { ProjectScope } from "./types";

export type ResearchDraft = ProjectScope & { objective: string };

export interface ResearchSearchResults {
  items: { id: string; project_id: string; project_name: string; objective: string; revision: number;
    workspace_id?: string; workspace_name?: string }[];
  has_more: boolean;
}

export type ResearchDomain = "auto" | "repository" | "rag_retrieval" | "controlled_computation" |
  "exploratory_research" | "greenfield_engineering" | "algorithm_experimentation" |
  "architecture_comparison" | "repository_optimization" | "hybrid_research";
export type ResearchFixture = "inventory_export_v1" | "feature_flags_v1" | "controlled_dedup_v1";

export interface ResearchWorkLimits {
  max_stages: number;
  max_elapsed_seconds: number;
}

export interface ObjectiveModelBudget {
  disable_aggregate_token_cap?: boolean;
  disable_aggregate_call_cap?: boolean;
  max_spend_micros: number;
  max_tokens: number;
  max_calls: number | null;
  max_iterations: number;
}

export interface ResearchMemory {
  plan_id: string;
  plan_sha256: string;
  receipt_sha256: string;
  objective: string;
  domain: ResearchDomain;
  outcome: string;
  evidence: "independent" | "development" | "static" | "run_status";
}

/** Public contract metadata only; independent development cases remain with the evaluator. */
export interface RegisteredRestrictedContract {
  id: string;
  title: string;
  feature_names: string[];
  metric: string;
}

export interface ResearchCapabilities {
  inventory_fixture: boolean;
  fixtures: { id: ResearchFixture; title: string; objective: string; domain?: ResearchDomain }[];
  repository_review?: boolean;
  queued_repository_intake?: boolean;
  objective_review?: boolean;
  objective_worker_ready?: boolean;
  objective_model_worker_ready?: boolean;
  metered_objective_enabled?: boolean;
  local_objective_models?: boolean;
  objective_public_references_enabled?: boolean;
  python_public_reference_consent_available?: boolean;
  local_python_aggregate_token_cap_optional?: boolean;
  local_python_aggregate_call_cap_optional?: boolean;
  local_investigation_aggregate_caps_optional?: boolean;
  reference_storage_enabled?: boolean;
  python_experiment_available?: boolean;
  automatic_python_model_available?: boolean;
  automatic_python_metered_model_available?: boolean;
  objective_preview_available?: boolean;
  objective_preview_max_output_tokens?: number | null;
  objective_preview_accepts_token_cap?: boolean;
  registered_restricted_contracts?: RegisteredRestrictedContract[];
  model_readiness?: { execution_mode: string; summary: string } | null;
}

export interface ObjectiveClarificationAnswer {
  question: string;
  answer: string;
}

interface StudyAttachments {
  source_version_ids?: string[];
  repo_context_id?: string;
  dataset_version_id?: string;
}

export interface ObjectiveInterpretationInput extends StudyAttachments {
  reference_baseline_artifact_id?: string;
  objective: string;
  constraints: string[];
  requested_method: ResearchDomain;
  draft_code: boolean;
  require_experiment: boolean;
  python_evaluation_draft?: boolean;
  restricted_contract_id?: string;
  snapshot_id?: string;
  supplied_references?: string[];
  clarification_answers?: ObjectiveClarificationAnswer[];
}

export interface ObjectiveInterpretation {
  dataset_group_features?: string[] | null;
  receipt?: string;
  needs?: { kind?: string | null; resource: string; purpose: string; required: boolean }[] | null;
  intent: string;
  problem: string;
  expected_outcomes: string[];
  deliverables: string[];
  explicit_constraint_quotes: string[];
  inferred_constraints: string[];
  assumptions: string[];
  success_criteria: string[];
  declared_constraints: string[];
  unspecified_information: string[];
  clarifying_questions: { question: string; missing_information: string; why_required: string }[];
}

export interface ReviewedObjective {
  interpretation: ObjectiveInterpretation;
  clarification_answers: ObjectiveClarificationAnswer[];
}

export interface RepositorySnapshot {
  id: string;
  archive_sha256: string;
  manifest_sha256: string;
  file_count: number;
  analyzed_files: number;
}

export interface RepositoryUpload {
  id: string | null;
  status: ResearchLane["status"];
  snapshot?: RepositorySnapshot | null;
  error?: string | null;
}

export interface ResearchIntakeInput extends StudyAttachments {
  objective_understanding?: ReviewedObjective;
  interpretation_receipt?: string;
  reference_baseline_artifact_id?: string;
  objective: string;
  domain: ResearchDomain;
  snapshot_id: string | null;
  fixture?: ResearchFixture | null;
  work_limits?: ResearchWorkLimits;
  prior_plan_id?: string;
  external_references?: string[];
  constraints?: string[];
  decision_benchmark?: unknown;
  python_evaluation_draft?: boolean;
  experiment_required?: boolean;
  require_objective_completeness?: boolean;
  restricted_contract_id?: string;
  generate_workspace?: boolean;
}

export type AutomaticSetupBlocker =
  | "select_development_dataset" | "development_dataset_not_ready" | "feature_receipt_unavailable" | "feature_receipt_missing"
  | "confirm_independent_scoring_rule" | "approved_runtime_required" | "runtime_catalog_needs_review"
  | "approved_baseline_required" | "exact_profile_compatibility_unverified";

export interface PythonPlanReview {

  dataset_setup?: { import_id: string; status: "queued" | "ready" | "failed"; successor_plan_id: string | null } | null;
  automatic_setup_blocker?: AutomaticSetupBlocker | null;
  status: "pending" | "approved" | "declined" | "approval_stale";
  reason: "no_approved_dataset" | "no_approved_baseline" | "policy_mismatch" | "out_of_scope" | null;
  requested_at: string;
  decided_at: string | null;
  automatic_start?: "authorized" | "revoked" | "expired" | "started" | null;
  project_has_review_profile?: boolean | null;
  evaluation_package_status?: "unavailable" | "missing_assets" | "existing_profile_needs_package" | "package_requested" | null;
  suggested_evaluation_metric?: "mae" | "rmse" | "recall_at_k" | "ndcg_at_k" | null;
  suggested_evaluation_k?: number | null;
  suggested_evaluation_metric_reason?: "verified_scalar_typical_error" | null;
}

// Requested ceilings in sealed plan metadata, not usage or permission.
export interface ResearchResourceBudget {
  vcpus: number;
  memory_bytes: number;
  overlay_bytes: number;
  wall_seconds: number;
  command_seconds: number;
  cpu_seconds: number;
  address_space_bytes: number;
  open_files: number;
  processes: number;
  max_file_bytes: number;
  max_dataset_bytes: number;
  max_prediction_bytes: number;
  max_artifact_bytes: number;
  max_artifacts: number;
  artifact_retention_seconds: number;
  max_log_bytes: number;
  max_evaluation_samples: number;
  max_candidates_per_sample: number;
  max_evaluation_bytes: number;
}

export interface ResearchPlan extends ResearchIntakeInput {
  can_refresh_experiment_setup?: boolean;
  objective_review_pending?: boolean;
  requested_domain?: ResearchDomain;
  python_execution_resources?: ResearchResourceBudget | null;
  python_generated_reference?: {
    method: string;
    metric: string;
    k: number | null;
    period: number | null;
    manifest_sha256: string;
    workspace_version_sha256: string;
  } | null;
  python_scalar_reference?: {
    format: "supervised-scalar-development-v1";
    method: "constant-training-median-v1" | "constant-training-mean-v1";
    metric: "mae" | "rmse";
    feature_sha256: string;
    training_sha256: string;
    training_count: number;
    development_count: number;
    workspace_version_sha256: string;
    manifest_sha256: string;
  } | null;
  python_reference_baseline?: { artifact_id: string; object_version: string; artifact_sha256: string;
    size_bytes: number; media_type: "application/json" } | null;
  development_dataset?: { dataset_id: string; version_id: string; name: string; manifest_sha256: string; verified_source?: string };
  experimental_execution_scope?: {
    mode: "investigation_only" | "reviewed_python" | "registered_development" | "bundled_fixture" | "unsupported";
    requirement: "required" | "not_requested";
    runtime: string;
    evaluation: string;
    blockers: string[];
  } | null;
  restricted_contract?: RegisteredRestrictedContract | null;
  inferred_python_draft?: boolean;
  python_plan_review_required?: boolean;
  id: string;
  revision: number;
  state: "needs_input" | "scope_proposed" | "plan_ready";
  title?: string | null;
  methodology_rationale?: string | null;
  research_questions?: string[];
  evaluation_criteria?: string[];
  plan_steps?: { id: string; title: string; description: string }[];
  proposed_specialists?: { role: string; objective: string }[];
  required_resources?: { kind?: string; label: string; required: boolean; detail: string; status?: "available" | "optional" | "missing" | "unsupported" | "pending" }[];
  blockers?: { code: string; summary: string; remediation: string }[];
  scope: { path: string; reason: string; line: number | null }[];
  findings: string[];
  hypothesis: string | null;
  next_action: string;
  plan_sha256: string;
  fixture_sha256?: string | null;
  linked_campaign_id?: string | null;
  supersedes_plan_id?: string | null;
  superseded_by_id?: string | null;
  adopted_specialist_sha256?: string | null;
  prior_evidence?: ResearchMemory | null;
}

export interface ResearchLane {
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled" | "reconciling";
  attempt: number;
  evidence: Record<string, unknown> | null;
  error: string | null;
  job_id?: string | null;
  queued_at?: string | null;
  changed_at?: string | null;
}

export interface ResearchSource {
  path: string;
  sha256: string;
  text: string;
}

export interface ResearchSandboxAttempt {
  independently_verified?: boolean | null;
  id: string;
  status: "queued" | "running" | "reconciling" | "succeeded" | "failed" | "cancelled";
  created_at: string;
  updated_at: string;
  error_code: "runtime_failure" | "worker_interrupted" | "deadline_exceeded" | null;
  receipt: {
    runtime_version: string;
    image_digest: string;
    exit_code: number;
    stdout: SandboxOutput;
    stderr: SandboxOutput;
    artifact: SandboxOutput;
    cpu_time_ns: number | null;
    memory_bytes: number | null;
    upper_used_bytes: number | null;
    retained_artifact?: { size_bytes: number; sha256: string; version_id: string } | null;
  } | null;
}

interface SandboxOutput { text: string; size_bytes: number; sha256: string }

export interface ResearchNumericResult {
  metric: "mae" | "rmse" | "recall_at_k" | "ndcg_at_k";
  k: number | null;
  samples: number;
  baseline_score: number;
  candidate_score: number;
  direction: "minimize" | "maximize";
  candidate_minus_baseline: number;
  baseline_receipt_sha256: string;
  candidate_receipt_sha256: string;
}

export interface RestrictedResearchExecution {
  reason_code?: string | null;
  status: "eligible" | "queued" | "running" | "scoring" | "completed" | "failed" | "cancelled" | "blocked";
  workspace_version_sha256?: string | null;
  reason?: string | null;
  comparison_id?: string | null;
  numeric_result?: ResearchNumericResult | null;
  result?: {
    cases?: number;
    baseline_correct?: number;
    candidate_correct?: number;
    baseline_receipt_sha256?: string;
    candidate_receipt_sha256?: string;
  } | null;
}
export interface ResearchExperimentIteration {
  iteration: number;
  candidate_version_sha256: string;
  baseline_version_sha256?: string | null;
  status: RestrictedResearchExecution["status"] | "reconciling";
  result?: RestrictedResearchExecution["result"];
  numeric_result?: ResearchNumericResult | null;
  resource_usage?: {
    cpu_time_ns?: number | null;
    memory_bytes?: number | null;
    storage_bytes?: number | null;
    elapsed_seconds?: number | null;
    model_tokens?: number | null;
    model_calls?: number | null;
  } | null;
  revision_decision?: {
    action: "revise" | "stop";
    reason?: string | null;
    candidate_version_sha256?: string | null;
  } | null;
  stopping_reason?: string | null;
}

export interface ResearchExperimentHistory {
  iterations: ResearchExperimentIteration[];
  stopping_reason?: string | null;
}

export interface ResearchRun {
  experiment_history?: ResearchExperimentHistory | null;
  restricted_execution?: RestrictedResearchExecution | null;
  registered_experiment_pending?: boolean;
  sandbox_attempts?: ResearchSandboxAttempt[];
  workspace_checks?: {
    job_id: string;
    version_sha256: string;
    operation: "python_syntax" | "python_development_tests";
    status: "queued" | "running" | "reconciling" | "succeeded" | "failed" | "cancelled";
    outcome?: "passed" | "failed" | "no_tests_collected" | null;
  }[] | null;
  plan_id: string;
  plan_sha256: string;
  investigation: ResearchLane;
  experiment: ResearchLane;
  confirmation?: ResearchLane | null;
  specialist_followup?: ResearchLane | null;
  adaptive_followup?: ResearchLane | null;
  confirmation_required?: boolean;
  fixture?: ResearchFixture | null;
  mode?: "fixture" | "static_review" | "objective_review";
  control_state: "running" | "paused" | "cancelled";
  control_revision: number;
  can_cancel_registered_experiment?: boolean;
  registered_experiment_cleanup_pending?: boolean;
  computation_report_ready?: boolean;
  work_deadline?: string | null;
  stop_reason?: "wall_time_limit" | "stage_limit" | null;
  model_steps?: { id: string; status: string; tokens: number | null; reserved_micros?: number;
    accounted_micros?: number | null; charged_micros?: number | null; estimated_cost_micros?: number | null;
    usage_source?: string | null }[];
  model_budget?: ObjectiveModelBudget | null;
  agent_activity?: { id: string; assigned_resources?: string[]; role: string; question: string; profile: string; parent_id?: string | null;
    iteration: number; creation_reason: string; status: string; failure_reason?: string | null }[];
}

export type ResearchRunAction = "pause" | "resume" | "cancel";

export function researchPath(scope: ProjectScope, planId?: string): string {
  const base = `/w/${encodeURIComponent(scope.workspaceId)}/p/${encodeURIComponent(scope.projectId)}/research`;
  return planId ? `${base}/${encodeURIComponent(planId)}` : base;
}
export interface ResearchLaneEvent {
  id: string;
  lane: "investigation" | "experiment" | "confirmation" | "specialist" | "adaptive";
  status: ResearchLane["status"];
  attempt: number;
  occurred_at: string;
}

