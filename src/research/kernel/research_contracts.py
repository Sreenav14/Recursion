"""Versioned inputs and projections for objective-first research."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, field_validator, model_validator

from .contracts import Contract
from .research_resources import ResearchResourceBudget
from ..evaluation.decision_rules import DecisionBenchmark

Objective = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
PlanRevision = Annotated[int, Field(ge=1, lt=2**53)]


class ResearchSearchHit(Contract):
    id: UUID
    project_id: UUID
    project_name: str
    objective: str
    revision: PlanRevision


class ResearchSearchResults(Contract):
    items: list[ResearchSearchHit]
    has_more: bool


class GlobalResearchSearchHit(ResearchSearchHit):
    workspace_id: UUID
    workspace_name: str


class GlobalResearchSearchResults(Contract):
    items: list[GlobalResearchSearchHit]
    has_more: bool


FIXTURE_OBJECTIVE = "Reduce catalog calls while preserving inventory export rows"
FLAGS_OBJECTIVE = "Reduce rule parsing while preserving feature-flag decisions"
COMPUTATION_OBJECTIVE = "Deduplicate integers faster while preserving first-occurrence order"
ResearchFixture = Literal["inventory_export_v1", "feature_flags_v1", "controlled_dedup_v1"]
ResearchMethodology = Literal[
    "exploratory_research",
    "greenfield_engineering",
    "algorithm_experimentation",
    "architecture_comparison",
    "repository_optimization",
    "hybrid_research",
    "rag_retrieval",
    "controlled_computation",
]
ResearchDomainInput = Literal[
    "auto",
    "exploratory_research",
    "greenfield_engineering",
    "algorithm_experimentation",
    "architecture_comparison",
    "repository_optimization",
    "hybrid_research",
    "repository",
    "rag_retrieval",
    "controlled_computation",
]
BudgetAuthorization = Literal["free_only", "approved_budget"]
ResearchReference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


Insight = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
Insights = Annotated[list[Insight], Field(max_length=6)]
# Shared bound for grounded user constraints and offered source spans.
OBJECTIVE_QUOTE_LIMIT = 24


def _section_key(text: str) -> str:
    return " ".join(text.casefold().split()).rstrip(".?!;:")


CLARIFICATION_ANSWER_MAX_CHARS = 12_000


class ClarificationAnswer(Contract):
    question: Insight
    answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=CLARIFICATION_ANSWER_MAX_CHARS)]


class EssentialClarification(Contract):
    question: Insight
    missing_information: Insight
    why_required: Insight


class StudyAttachments(Contract):
    source_version_ids: list[Annotated[UUID, Field(strict=False)]] = Field(
        default_factory=list, max_length=10, exclude_if=lambda v: not v)
    repo_context_id: Annotated[UUID, Field(strict=False)] | None = Field(default=None, exclude_if=lambda v: v is None)

    @field_validator("source_version_ids")
    @classmethod
    def distinct_sources(cls, values):
        if len(set(values)) != len(values):
            raise ValueError("Choose each document version once.")
        return values


class ObjectiveInterpretationInput(StudyAttachments):
    reference_baseline_artifact_id: Annotated[UUID, Field(strict=False)] | None = Field(
        default=None, exclude_if=lambda v: v is None)
    dataset_version_id: Annotated[UUID, Field(strict=False)] | None = Field(default=None, exclude_if=lambda v: v is None)
    objective: Objective
    constraints: Annotated[list[ResearchReference], Field(max_length=12)]
    requested_method: ResearchDomainInput
    draft_code: bool
    require_experiment: bool
    python_evaluation_draft: bool = False
    restricted_contract_id: Literal["synthetic-queue-priority-v1"] | None = None
    snapshot_id: Annotated[UUID, Field(strict=False)] | None = None
    supplied_references: Annotated[list[ResearchReference], Field(max_length=4)] = Field(default_factory=list)
    clarification_answers: Annotated[list[ClarificationAnswer], Field(max_length=6)] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_answers(self):
        if len({_section_key(entry.question) for entry in self.clarification_answers}) != len(self.clarification_answers):
            raise ValueError("Each clarification must have one answer.")
        return self


class InvestigationNeed(Contract):
    """Advisory input to planning. Availability and permission are verified separately."""
    # Omit on legacy receipts so their serialized content and digest do not change.
    kind: Literal["literature", "public_reference", "project_knowledge", "development_dataset",
                  "evaluation_data", "repository", "dependency", "runtime", "baseline", "test_cases",
                  "metric", "expertise", "other"] | None = Field(default=None, exclude_if=lambda v: v is None)

    resource: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
    purpose: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
    required: bool


class ObjectiveInterpretation(Contract):
    intent: Insight
    problem: Insight
    expected_outcomes: Annotated[list[Insight], Field(min_length=1, max_length=6)]
    deliverables: Annotated[list[Insight], Field(min_length=1, max_length=6)]
    explicit_constraint_quotes: Annotated[list[Insight], Field(max_length=OBJECTIVE_QUOTE_LIMIT)]
    inferred_constraints: Insights
    assumptions: Insights
    success_criteria: Annotated[list[Insight], Field(min_length=1, max_length=6)]
    # Preserve older signed interpretations. An explicit [] means no extra resources were identified.
    needs: list[InvestigationNeed] | None = Field(default=None, max_length=6, exclude_if=lambda value: value is None)
    unspecified_information: Insights
    clarifying_questions: Annotated[list[EssentialClarification], Field(max_length=3)]

    @field_validator("needs", mode="before")
    @classmethod
    def complete_draft_needs(cls, rows):
        # Only normalize provider drafts. Signed views must remain exact.
        if cls is not ObjectiveInterpretation or not isinstance(rows, list):
            return rows
        completed = []
        for row in rows:
            if isinstance(row, dict) and "resource" in row:
                row = row.copy()
                # An omitted flag must never silently waive a research dependency.
                row.setdefault("required", True)
                row.setdefault("purpose", "The planner omitted the purpose. Review this input before approving the plan.")
            completed.append(row)
        return completed

    @model_validator(mode="after")
    def separate_constraint_and_uncertainty_sections(self):
        if self.needs and len({_section_key(need.resource) for need in self.needs}) != len(self.needs):
            raise ValueError("Each proposed resource must be distinct.")
        seen = set()
        for group in (self.explicit_constraint_quotes, self.inferred_constraints, self.assumptions,
                      self.unspecified_information):
            keys = {_section_key(item) for item in group}
            if seen & keys:
                raise ValueError("Constraints, assumptions and unspecified information must be separate.")
            seen.update(keys)
        unknown = {_section_key(item) for item in self.unspecified_information}
        questions = self.clarifying_questions
        # Only normalize the planner's draft. A signed view submitted by the
        # client must already be internally consistent. Do not infer answers.
        if type(self) is ObjectiveInterpretation:
            extra = {}
            for item in questions:
                key = _section_key(item.missing_information)
                if key not in unknown and key not in seen:
                    extra.setdefault(key, item.missing_information)
            if extra:
                combined = [*self.unspecified_information, *extra.values()]
                return type(self).model_validate(self.model_dump() | {"unspecified_information": combined})
        if (any(_section_key(item.missing_information) not in unknown for item in questions)
                or len({_section_key(item.question) for item in questions}) != len(questions)
                or len({_section_key(item.missing_information) for item in questions}) != len(questions)):
            raise ValueError("Each essential clarification must name a distinct unspecified item.")
        return self


class ObjectiveInterpretationView(ObjectiveInterpretation):
    declared_constraints: Annotated[list[ResearchReference], Field(max_length=12)]
    dataset_group_features: list[Annotated[str, StringConstraints(min_length=1, max_length=160)]] | None = Field(
        default=None, min_length=1, max_length=100, exclude_if=lambda value: value is None,
    )

    @field_validator("dataset_group_features")
    @classmethod
    def exact_group_feature_headers(cls, value):
        if value is not None and (len(set(value)) != len(value)
                                  or any(header != header.strip() or not header.isprintable() for header in value)):
            raise ValueError("Grouping requires distinct exact predictor headers.")
        return value


class ReviewedObjective(Contract):
    interpretation: ObjectiveInterpretationView
    clarification_answers: Annotated[list[ClarificationAnswer], Field(max_length=6)] = Field(default_factory=list)


class ResearchWorkLimits(Contract):
    max_stages: Annotated[int, Field(ge=2, le=4)]
    max_elapsed_seconds: Annotated[int, Field(ge=30, le=3600)]


class RegisteredRestrictedContract(Contract):
    id: Literal["synthetic-queue-priority-v1"]
    title: str
    feature_names: list[str]
    metric: Literal["accuracy"]
    profile: Literal["integer-decision-v1"]
    dataset_sha256: Digest
    baseline_version_sha256: Digest


def _decode_guest_resource_request(value):
    if type(value) is dict:
        try:
            return ResearchResourceBudget(**value)
        except TypeError as error:
            raise ValueError("Provide every exact guest resource ceiling") from error
    return value


class ResearchIntake(StudyAttachments):
    objective: Objective
    objective_understanding: ReviewedObjective | None = Field(default=None, exclude_if=lambda value: value is None)
    dataset_version_id: Annotated[UUID, Field(strict=False)] | None = None
    reference_baseline_artifact_id: Annotated[UUID, Field(strict=False)] | None = None
    python_execution_resources: ResearchResourceBudget | None = Field(default=None, exclude_if=lambda value: value is None)
    _guest_limits = field_validator("python_execution_resources", mode="before")(_decode_guest_resource_request)
    domain: ResearchDomainInput = "auto"
    snapshot_id: Annotated[UUID, Field(strict=False)] | None = None
    fixture: ResearchFixture | None = None
    work_limits: ResearchWorkLimits | None = None
    prior_plan_id: Annotated[UUID, Field(strict=False)] | None = None
    restricted_contract_id: Literal["synthetic-queue-priority-v1"] | None = None
    python_evaluation_draft: bool = False
    experiment_required: bool = False
    external_references: list[ResearchReference] = Field(default_factory=list, max_length=12)
    constraints: list[ResearchReference] = Field(default_factory=list, max_length=12)
    attachments_note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None
    budget_authorization: BudgetAuthorization | None = None
    decision_benchmark: DecisionBenchmark | None = None
    generate_workspace: bool = False
    require_objective_completeness: bool = False


class SourcePath(Contract):
    path: str
    reason: str
    line: int | None = None


class PlanStep(Contract):
    id: str
    title: str
    phase: str
    description: str
    deliverable: str


class ProposedSpecialist(Contract):
    role: str
    specialty: str
    objective: str
    allowed_tools: list[str] = Field(default_factory=list)
    model_profile: Literal["research", "reasoning"] = "research"
    max_output_tokens: int = 1600


class ResourceRequirement(Contract):
    kind: str
    label: str
    required: bool = False
    status: Literal["available", "optional", "missing", "unsupported", "pending"]
    detail: str


class ResearchBlocker(Contract):
    code: str
    severity: Literal["info", "warning", "blocking"]
    summary: str
    remediation: str


class ExecutionCapabilities(Contract):
    can_start_run: bool = False
    autonomous_research: bool = False
    sandbox_python_experiment: bool = False
    repository_static_review: bool = False
    hosted_llm_configured: bool = False
    external_web_research: bool = False
    unsupported_capabilities: list[str] = Field(default_factory=list)


class ResearchMemory(Contract):
    plan_id: UUID
    plan_sha256: Digest
    receipt_sha256: Digest
    objective: str
    domain: ResearchDomainInput
    outcome: str
    evidence: Literal["independent", "development", "static", "run_status"]
    findings: Insights | None = Field(default=None, exclude_if=lambda value: value is None)


class ExperimentalExecutionScope(Contract):
    mode: Literal["investigation_only", "reviewed_python", "registered_development", "bundled_fixture", "unsupported"]
    requirement: Literal["required", "not_requested"]
    runtime: str
    evaluation: str
    blockers: list[str] = Field(default_factory=list)

    @classmethod
    def from_intake(cls, body: ResearchIntake):
        if body.python_evaluation_draft:
            return cls(mode="reviewed_python", requirement="required",
                       runtime="Approved Python runtime selected and digest-validated at admission.",
                       evaluation="An independent evaluator must approve the objective-specific contract before any execution.")
        if body.restricted_contract_id:
            return cls(mode="registered_development", requirement="required",
                       runtime="Registered restricted sandbox profile.",
                       evaluation="The named registered development contract scores the candidate independently.")
        if body.fixture:
            return cls(mode="bundled_fixture", requirement="required",
                       runtime="Existing confined runtime for the registered fixture.",
                       evaluation="Frozen bundled fixture verification only.")
        if body.experiment_required:
            return cls(mode="unsupported", requirement="required", runtime="Not selected.",
                       evaluation="No independent evaluation route selected.",
                       blockers=["Select an available independently evaluated experiment workflow before approving this objective."])
        return cls(mode="investigation_only", requirement="not_requested", runtime="No sandbox run included in this approval.",
                   evaluation="Investigation and unexecuted candidate code do not establish an experimental result.")


class PlannedDevelopmentDataset(Contract):
    verified_source: str | None = Field(default=None, exclude_if=lambda value: value is None)
    dataset_id: UUID
    version_id: UUID
    name: str
    manifest_sha256: Digest


class PlannedPythonReferenceBaseline(Contract):
    """Exact immutable comparator source; not an evaluation or launch approval."""
    artifact_id: UUID
    object_version: Annotated[str, StringConstraints(min_length=1, max_length=256)]
    artifact_sha256: Digest
    size_bytes: Annotated[int, Field(ge=2, le=48000)]
    media_type: Literal["application/json"] = "application/json"


class PlannedScalarReference(Contract):
    """Verified training-only reference proposed for this exact dataset."""
    format: Literal["supervised-scalar-development-v1"]
    method: Literal["constant-training-median-v1", "constant-training-mean-v1"]
    metric: Literal["mae", "rmse"]
    feature_sha256: Digest
    training_sha256: Digest
    training_count: Annotated[int, Field(ge=2, le=1000)]
    development_count: Annotated[int, Field(ge=1, le=1000)]
    workspace_version_sha256: Digest
    manifest_sha256: Digest

    @model_validator(mode="after")
    def metric_has_exact_method(self):
        if (self.metric == "mae") != (self.method == "constant-training-median-v1"):
            raise ValueError("The reference recipe does not match the scalar metric")
        return self


class PlannedGeneratedReference(Contract):
    """Importer-verified feature and reproducible comparator pins for review."""
    method: Literal["seasonal-lag-v1", "last-training-observation-v1", "training-item-popularity-v1"]
    metric: Literal["mae", "rmse", "recall_at_k", "ndcg_at_k"]
    k: Annotated[int, Field(ge=1, le=100)] | None
    period: Annotated[int, Field(ge=1)] | None
    feature_sha256: Digest
    training_sha256: Digest
    schema_sha256: Digest
    workspace_version_sha256: Digest
    manifest_sha256: Digest

    @model_validator(mode="after")
    def matches_method(self):
        ranking = self.metric in ("recall_at_k", "ndcg_at_k")
        if ranking != (self.k is not None) or ranking != (self.method == "training-item-popularity-v1"):
            raise ValueError("The reference method and cutoff must match the evaluation metric.")
        if (self.method == "seasonal-lag-v1") != (self.period is not None):
            raise ValueError("Only a seasonal reference has a lag period.")
        return self


class ResearchPlan(StudyAttachments):
    repo_context: dict | None = Field(default=None, exclude_if=lambda v: v is None)
    id: UUID
    revision: PlanRevision = 1
    title: str | None = None
    objective: str
    objective_understanding: ReviewedObjective | None = Field(default=None, exclude_if=lambda value: value is None)
    objective_review_pending: bool = Field(default=False, exclude_if=lambda value: not value)
    domain: ResearchDomainInput
    requested_domain: ResearchDomainInput | None = Field(default=None, exclude_if=lambda value: value is None)
    methodology: ResearchMethodology | None = None
    methodology_label: str | None = None
    methodology_rationale: str | None = None
    snapshot_id: UUID | None = None
    scope: list[SourcePath] = Field(default_factory=list)
    findings: list[str] = Field(default_factory=list)
    hypothesis: str | None = None
    research_questions: list[str] = Field(default_factory=list)
    evaluation_criteria: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    external_references: list[str] = Field(default_factory=list)
    attachments_note: str | None = None
    plan_steps: list[PlanStep] = Field(default_factory=list)
    proposed_specialists: list[ProposedSpecialist] = Field(default_factory=list)
    required_resources: list[ResourceRequirement] = Field(default_factory=list)
    blockers: list[ResearchBlocker] = Field(default_factory=list)
    execution_capabilities: ExecutionCapabilities | None = None
    budget_authorization: BudgetAuthorization | None = None
    decision_benchmark: DecisionBenchmark | None = None
    generate_workspace: bool = False
    require_objective_completeness: bool = False
    restricted_contract: RegisteredRestrictedContract | None = None
    python_evaluation_draft: bool = False
    inferred_python_draft: bool = Field(default=False, exclude_if=lambda value: not value)
    python_plan_review_required: bool = Field(default=False, exclude_if=lambda value: not value)
    experiment_required: bool = False
    experimental_execution_scope: ExperimentalExecutionScope | None = None
    development_dataset: PlannedDevelopmentDataset | None = Field(default=None, exclude_if=lambda value: value is None)
    python_reference_baseline: PlannedPythonReferenceBaseline | None = Field(default=None, exclude_if=lambda value: value is None)
    python_scalar_reference: PlannedScalarReference | None = Field(default=None, exclude_if=lambda value: value is None)
    python_generated_reference: PlannedGeneratedReference | None = Field(default=None, exclude_if=lambda value: value is None)
    python_execution_resources: ResearchResourceBudget | None = Field(default=None, exclude_if=lambda value: value is None)
    _guest_limits = field_validator("python_execution_resources", mode="before")(_decode_guest_resource_request)
    next_action: str
    state: Literal["needs_input", "scope_proposed", "plan_ready"]
    plan_sha256: str
    fixture_sha256: Digest | None = None
    fixture: ResearchFixture | None = None
    linked_campaign_id: UUID | None = None
    supersedes_plan_id: UUID | None = None
    superseded_by_id: UUID | None = None
    can_refresh_experiment_setup: bool = Field(default=False, exclude_if=lambda value: not value)
    adopted_specialist_sha256: Digest | None = None
    work_limits: ResearchWorkLimits | None = None
    prior_evidence: ResearchMemory | None = None


class ResearchRevision(Contract):
    source_version_ids: list[Annotated[UUID, Field(strict=False)]] | None = Field(default=None, max_length=12)
    clear_python_evaluation: bool = False
    dataset_version_id: Annotated[UUID, Field(strict=False)] | None = None
    objective: Objective
    plan_sha256: Digest
    reference_baseline_artifact_id: Annotated[UUID, Field(strict=False)] | None = None
    python_execution_resources: ResearchResourceBudget | None = Field(default=None, exclude_if=lambda value: value is None)
    _guest_limits = field_validator("python_execution_resources", mode="before")(_decode_guest_resource_request)
    snapshot_id: Annotated[UUID, Field(strict=False)] | None = None
    adopt_specialist_scope: bool = False
    work_limits: ResearchWorkLimits | None = None
    external_references: list[ResearchReference] = Field(default_factory=list, max_length=12)
    constraints: list[ResearchReference] = Field(default_factory=list, max_length=12)
    budget_authorization: BudgetAuthorization | None = None
    generate_workspace: bool | None = None
    require_objective_completeness: bool | None = None


class ResearchFixtureOption(Contract):
    id: ResearchFixture
    title: str
    objective: str
    domain: Literal["repository", "controlled_computation"] = "repository"


class ModelRoleReadiness(Contract):
    role: Literal["planner", "research", "reasoning"]
    configured_model: str
    configured_provider: str | None = None
    api_key_env: str | None = None
    api_key_present: bool = False


class ModelReadinessView(Contract):
    execution_mode: Literal["fake", "offline", "live_blocked", "live_ready"]
    configured_mode: Literal["fake", "litellm"]
    spend_mode: Literal["free_only", "free_preferred", "performance"] | None = None
    budget_authorized: bool = False
    approved_budget_micros: int = 0
    hosted_embeddings_enabled: bool = False
    runtime_config_configured: bool = False
    runtime_config_valid: bool = False
    worker_coordinator_active: bool = False
    roles: list[ModelRoleReadiness] = Field(default_factory=list)
    detected_provider_keys: dict[str, bool] = Field(default_factory=dict)
    blockers: list[ResearchBlocker] = Field(default_factory=list)
    summary: str


class ResearchCapabilities(Contract):
    inventory_fixture: bool
    fixtures: list[ResearchFixtureOption]
    repository_review: bool = False
    queued_repository_intake: bool = False
    autonomous_research: bool = False
    sandbox_execution: bool = False
    objective_review: bool = False
    objective_worker_ready: bool = False
    objective_model_worker_ready: bool = False
    metered_objective_enabled: bool = False
    local_objective_models: bool = False
    objective_public_references_enabled: bool = False
    python_public_reference_consent_available: bool = False
    reference_storage_enabled: bool = False
    model_readiness: ModelReadinessView | None = None
    registered_restricted_contracts: list[RegisteredRestrictedContract] = Field(default_factory=list)
    python_experiment_available: bool = False
    automatic_python_model_available: bool = False
    automatic_python_metered_model_available: bool = False
    local_python_aggregate_token_cap_optional: bool = Field(default=False, exclude_if=lambda value: not value)
    local_python_aggregate_call_cap_optional: bool = Field(default=False, exclude_if=lambda value: not value)
    local_investigation_aggregate_caps_optional: bool = Field(default=False, exclude_if=lambda value: not value)
    clarification_answer_max_chars: int = CLARIFICATION_ANSWER_MAX_CHARS
    objective_preview_available: bool = False
    objective_preview_max_output_tokens: int | None = None
    objective_preview_accepts_token_cap: bool = False


class RepositorySnapshot(Contract):
    id: UUID
    archive_sha256: str
    manifest_sha256: str
    file_count: int
    analyzed_files: int


class RepositoryUpload(Contract):
    id: UUID | None = None
    status: Literal["queued", "running", "reconciling", "succeeded", "failed", "cancelled"]
    snapshot: RepositorySnapshot | None = None
    error: str | None = None


class ObjectiveSpecialistBudget(Contract):
    """Opt-in ceiling for each durable objective specialist, retries included.

    Tokens are reserved against a verified provider maximum before dispatch.
    Optional context bounds count provider messages and structured schema,
    excluding HTTP framing. Active specialists are bounded within this run.
    """

    max_calls: Annotated[int, Field(ge=1, le=6)]
    max_tokens: Annotated[int, Field(ge=1, le=250_000)]
    max_context_bytes: Annotated[int, Field(ge=1, le=72_000)] | None = None
    max_active: Annotated[int, Field(ge=1, le=3)] | None = None
    durable_grants: bool = Field(default=False, exclude_if=lambda enabled: not enabled)


class ObjectiveModelBudget(Contract):
    max_spend_micros: Annotated[int, Field(ge=0, le=10_000_000)] = 0
    max_tokens: Annotated[int, Field(ge=512, le=250_000)] = 24_000
    max_calls: Annotated[int, Field(ge=2, lt=2**53)] | None = None
    max_iterations: Annotated[int, Field(ge=0, le=3)] = 1
    disable_aggregate_token_cap: Literal[True] | None = Field(default=None, exclude_if=lambda value: value is None)
    disable_aggregate_call_cap: Literal[True] | None = Field(default=None, exclude_if=lambda value: value is None)
    specialist_budget: ObjectiveSpecialistBudget | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )

    @field_validator("disable_aggregate_token_cap", "disable_aggregate_call_cap", mode="before")
    @classmethod
    def require_literal_opt_out(cls, value):
        if value is not None and value is not True:
            raise ValueError("Opt-out requires an explicit true value.")
        return value

    @property
    def local_aggregate_opt_out(self) -> bool:
        return self.disable_aggregate_token_cap is True or self.disable_aggregate_call_cap is True

    @model_validator(mode="after")
    def specialist_caps_fit_run(self):
        policy = self.specialist_budget
        if policy is not None and (policy.max_tokens > self.max_tokens
                                  or (self.max_calls is not None and policy.max_calls > self.max_calls)):
            raise ValueError("A specialist budget cannot exceed its objective run budget.")
        return self

    @classmethod
    def from_job(cls, payload):
        # Jobs approved before this budget was persisted had a six-call limit.
        return cls.model_validate(payload.get("model_budget", {"max_calls": 6}))


class ResearchApproval(Contract):
    plan_sha256: Digest
    revision: PlanRevision
    model_execution: Literal["offline", "verified_free", "approved_budget", "local_development"] = "offline"
    accept_local_metered_usage: Literal[True] | None = Field(default=None, exclude_if=lambda value: value is None)
    model_budget: ObjectiveModelBudget | None = None
    fetch_public_references: bool = False
    save_public_references: bool = False
    automatic_restricted_execution: bool = False


class ResearchRunCommand(Contract):
    action: Literal["pause", "resume", "cancel", "cancel_registered_experiment"]
    control_revision: Annotated[int, Field(ge=0, lt=2**53)]
    plan_sha256: Digest | None = Field(default=None, exclude_if=lambda value: value is None)
    comparison_id: Annotated[UUID, Field(strict=False)] | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def exact_experiment_cancel(self):
        if self.action == "cancel_registered_experiment":
            if self.plan_sha256 is None or self.comparison_id is None:
                raise ValueError("Registered experiment cancellation needs the exact plan and comparison.")
        elif self.plan_sha256 is not None or self.comparison_id is not None:
            raise ValueError("Experiment identity is only for the registered cancellation command.")
        return self


class ResearchLane(Contract):
    status: Literal["queued", "running", "succeeded", "failed", "cancelled", "reconciling"]
    attempt: int
    evidence: dict | None = None
    error: str | None = None
    job_id: UUID | None = None
    queued_at: datetime | None = None
    changed_at: datetime | None = None


class ResearchModelStep(Contract):
    id: str
    status: Literal["dispatching", "succeeded", "rejected", "unsettled"]
    tokens: int | None = None
    reserved_micros: int = 0
    accounted_micros: int | None = None
    charged_micros: int | None = None
    estimated_cost_micros: int | None = None
    usage_source: str | None = None


class ResearchAgentActivity(Contract):
    id: str
    assigned_resources: list[Annotated[str, StringConstraints(min_length=1, max_length=240)]] = Field(default_factory=list, max_length=6)
    role: str
    question: str
    profile: str
    parent_id: str | None = None
    iteration: int = 0
    creation_reason: str
    status: Literal["dispatching", "succeeded", "rejected", "unsettled"]
    failure_reason: str | None = None


class SandboxOutput(Contract):
    text: str = Field(max_length=4096)
    size_bytes: int = Field(ge=0, le=4096)
    sha256: Digest


class RetainedSandboxArtifact(Contract):
    version_id: str = Field(min_length=1, max_length=512)
    sha256: Digest
    size_bytes: int = Field(gt=0, le=1024 * 1024)


class SandboxReceipt(Contract):
    runtime_version: str
    image_digest: str
    exit_code: int
    stdout: SandboxOutput
    stderr: SandboxOutput
    artifact: SandboxOutput
    cpu_time_ns: int | None
    memory_bytes: int | None
    upper_used_bytes: int | None
    retained_artifact: RetainedSandboxArtifact | None = None


class ResearchSandboxAttempt(Contract):
    id: UUID
    status: Literal["queued", "running", "reconciling", "succeeded", "failed", "cancelled"]
    created_at: datetime
    updated_at: datetime
    error_code: Literal["runtime_failure", "worker_interrupted", "deadline_exceeded"] | None = None
    receipt: SandboxReceipt | None = None
    independently_verified: bool | None = None


class RestrictedExecutionStart(Contract):
    workspace_version_sha256: Digest


class RestrictedExecutionResult(Contract):
    cases: Annotated[int, Field(ge=1, le=200)]
    baseline_correct: Annotated[int, Field(ge=0, le=200)]
    candidate_correct: Annotated[int, Field(ge=0, le=200)]
    baseline_receipt_sha256: Digest
    candidate_receipt_sha256: Digest

    @model_validator(mode="after")
    def check_counts(self):
        if max(self.baseline_correct, self.candidate_correct) > self.cases:
            raise ValueError("Verified score exceeds the measured cohort.")
        return self


class ObjectExecutionScore(Contract):
    metric: Literal["mae", "rmse", "recall_at_k", "ndcg_at_k"]
    k: Annotated[int, Field(ge=1, le=100)] | None = None
    samples: Annotated[int, Field(ge=1, le=1000)]
    direction: Literal["minimize", "maximize"]
    baseline_score: Annotated[float, Field(allow_inf_nan=False)]
    candidate_score: Annotated[float, Field(allow_inf_nan=False)]
    candidate_minus_baseline: Annotated[float, Field(allow_inf_nan=False)]
    baseline_receipt_sha256: Digest
    candidate_receipt_sha256: Digest


class RestrictedExecutionView(Contract):
    status: Literal["eligible", "queued", "running", "scoring", "completed", "failed", "cancelled", "blocked"]
    workspace_version_sha256: Digest | None = None
    reason: Annotated[str, StringConstraints(max_length=500)] | None = None
    comparison_id: Annotated[UUID, Field(strict=False)] | None = None
    result: RestrictedExecutionResult | None = None
    numeric_result: ObjectExecutionScore | None = Field(default=None, exclude_if=lambda value: value is None)
    reason_code: Annotated[str, StringConstraints(pattern=r"^[a-z_]{1,80}$")] | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )


class ResearchExperimentResourceUsage(Contract):
    cpu_time_ns: Annotated[int, Field(ge=0)] | None = None
    memory_bytes: Annotated[int, Field(ge=0)] | None = None
    storage_bytes: Annotated[int, Field(ge=0)] | None = None
    elapsed_seconds: Annotated[float, Field(ge=0)] | None = None
    model_tokens: Annotated[int, Field(ge=0)] | None = None
    model_calls: Annotated[int, Field(ge=0)] | None = None


class ResearchExperimentRevisionDecision(Contract):
    action: Literal["revise", "stop"]
    reason: Annotated[str, StringConstraints(max_length=80)] | None = None
    candidate_version_sha256: Digest | None = None


class ResearchExperimentIteration(Contract):
    iteration: Annotated[int, Field(ge=1)]
    candidate_version_sha256: Digest
    baseline_version_sha256: Digest | None = None
    status: Literal["queued", "running", "scoring", "reconciling", "completed", "failed", "cancelled", "blocked"]
    result: RestrictedExecutionResult | None = None
    numeric_result: ObjectExecutionScore | None = None
    resource_usage: ResearchExperimentResourceUsage | None = None
    revision_decision: ResearchExperimentRevisionDecision | None = None
    stopping_reason: Annotated[str, StringConstraints(max_length=80)] | None = None

    @model_validator(mode="after")
    def check_independent_result(self):
        score_count = int(self.result is not None) + int(self.numeric_result is not None)
        if self.status == "completed" and score_count != 1:
            raise ValueError("A completed iteration requires exactly one independent score.")
        if self.status != "completed" and (score_count or self.revision_decision is not None):
            raise ValueError("An unscored iteration cannot carry scores or a revision decision.")
        return self


class ResearchExperimentHistory(Contract):
    iterations: list[ResearchExperimentIteration]
    stopping_reason: Annotated[str, StringConstraints(max_length=80)] | None = None

    @model_validator(mode="after")
    def unique_iterations(self):
        if len({row.iteration for row in self.iterations}) != len(self.iterations):
            raise ValueError("Experiment iteration numbers must be unique.")
        return self


class ResearchWorkspaceCheck(Contract):
    job_id: UUID
    version_sha256: Digest
    operation: Literal["python_syntax", "python_development_tests"]
    status: Literal["queued", "running", "reconciling", "succeeded", "failed", "cancelled"]
    outcome: Literal["passed", "failed", "no_tests_collected"] | None = None


class ResearchRun(Contract):
    plan_id: UUID
    plan_sha256: Digest
    investigation: ResearchLane
    experiment: ResearchLane
    confirmation: ResearchLane | None = None
    specialist_followup: ResearchLane | None = None
    adaptive_followup: ResearchLane | None = None
    confirmation_required: bool = False
    mode: Literal["fixture", "static_review", "objective_review"] = "fixture"
    fixture: ResearchFixture | None = None
    control_state: Literal["running", "paused", "cancelled"] = "running"
    control_revision: int = 0
    computation_report_ready: bool = False
    work_deadline: datetime | None = None
    stop_reason: Literal["wall_time_limit", "stage_limit"] | None = None
    model_steps: list[ResearchModelStep] = Field(default_factory=list)
    model_budget: ObjectiveModelBudget | None = None
    agent_activity: list[ResearchAgentActivity] = Field(default_factory=list)
    sandbox_attempts: list[ResearchSandboxAttempt] = Field(default_factory=list, max_length=50)
    restricted_execution: RestrictedExecutionView | None = None
    experiment_history: ResearchExperimentHistory | None = Field(default=None, exclude_if=lambda value: value is None)
    workspace_checks: list[ResearchWorkspaceCheck] | None = Field(
        default=None, max_length=2, exclude_if=lambda value: value is None,
    )
    registered_experiment_pending: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    can_cancel_registered_experiment: bool = Field(default=False, exclude_if=lambda value: not value)
    registered_experiment_cleanup_pending: bool = Field(default=False, exclude_if=lambda value: not value)


class ResearchLaneEvent(Contract):
    id: str
    lane: Literal["investigation", "experiment", "confirmation", "specialist", "adaptive"]
    status: Literal["queued", "running", "succeeded", "failed", "cancelled", "reconciling"]
    attempt: int
    occurred_at: datetime


class ResearchSource(Contract):
    path: str
    sha256: Digest
    text: str
