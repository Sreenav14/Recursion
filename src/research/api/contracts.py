"""Strict API contracts for the BFF (contract C-3, spec section 4.3).

The Contract base is the shared kernel contract — one strict base for
the whole codebase. Money and versions travel as decimal strings on
the wire (``budget_limit_micros``, ``row_version`` in views), so no
client ever loses integer precision to a float.
"""

from datetime import datetime
from typing import Annotated, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import Field, StrictInt, StringConstraints

from ..kernel import Contract
from ..experiments.config import CandidateConfig
from ..evaluation.protocol_policy import (
    QueryCountResult, QueryErrorResult, QueryLatencyResult, QueryProviderCostResult, RetrievalConstraints,
)
from ..campaigns.budget import ApprovalStatus

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Objective = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
WorkspaceRole = Literal["owner", "developer", "viewer"]
Item = TypeVar("Item")


class Page(Contract, Generic[Item]):
    items: list[Item]
    next_cursor: str | None


class WorkerCapabilityView(Contract):
    capability: Literal["ranking", "research", "knowledge", "evaluation", "import", "reports"]
    state: Literal["ready", "busy", "degraded", "stale", "unavailable"]
    checked_at: datetime | None
    last_ready_at: datetime | None
    pending: int
    oldest_pending_at: datetime | None


class WorkerCapabilitiesView(Contract):
    items: list[WorkerCapabilityView]


class WorkspaceCreate(Contract):
    name: Name


class KnowledgeCorpusView(Contract):
    id: UUID
    name: str


class KnowledgeBuildView(Contract):
    retrieval_modes: list[Literal["bm25", "vector", "hybrid"]] | None = None
    status: Literal["unconfigured", "unbuilt", "queued", "running", "reconciling", "ready", "failed"]
    id: UUID | None = None
    chunk_count: int | None = None
    error_code: str | None = None


class ProjectCreate(Contract):
    name: Name


class ProjectPatch(Contract):
    name: Name | None = None
    status: Literal["active", "archived"] | None = None


class RoleAssignment(Contract):
    role: WorkspaceRole


class MembershipView(Contract):
    id: UUID
    user_id: str
    role: WorkspaceRole
    revision: UUID


class DurableCampaignInputs(Contract):
    protocol_id: Annotated[UUID, Field(strict=False)]
    baseline_config: CandidateConfig
    candidates: list[CandidateConfig] = Field(min_length=1, max_length=100)
    start_immediately: bool = True
    research_plan_id: Annotated[UUID, Field(strict=False)] | None = None


class CampaignCreate(Contract):
    """A real campaign (C-3): objective, hypothesis, candidate limit,
    budget and the predeclared minimum gain. No protocol_id — freezing
    a protocol is a separate command with its own payload."""
    objective: Objective
    hypothesis: Objective
    candidate_limit: StrictInt = Field(default=10, ge=1, le=100, description=(
        "Maximum allowed candidates in the request. A durable draft keeps this limit for later additions. "
        "An immediate durable run admits exactly the supplied candidate configurations."
    ))
    budget_limit_micros: StrictInt = Field(ge=0)
    minimum_gain: float = Field(default=0.0, ge=0, le=1)
    durable: DurableCampaignInputs | None = None


class CampaignPatch(Contract):
    """Draft-only editing (PATCH): every field optional, absent = keep."""
    objective: Objective | None = None
    hypothesis: Objective | None = None
    candidate_limit: StrictInt | None = Field(default=None, ge=1, le=100)
    budget_limit_micros: StrictInt | None = Field(default=None, ge=0)
    minimum_gain: float | None = Field(default=None, ge=0, le=1)


class BaselinePreviewRequest(Contract):
    protocol_id: Annotated[UUID, Field(strict=False)]
    baseline_config: CandidateConfig


class EvidenceDocument(Contract):
    document_id: str
    source_version_id: UUID
    name: str


class BaselineMiss(Contract):
    query_id: str
    query: str
    retrieved: list[EvidenceDocument]
    missed: list[EvidenceDocument]


class BaselinePreview(Contract):
    questions_checked: int
    development_questions: int
    questions_with_misses: int
    examples: list[BaselineMiss]


class CandidateProposal(Contract):
    summary: str
    config: CandidateConfig | None
    evidence_query_ids: list[str]


class DevelopmentComparisonRequest(BaselinePreviewRequest):
    candidate: CandidateConfig


class DraftResearchRequest(Contract):
    rounds: StrictInt = Field(ge=1, le=3)


class DraftResearchControl(Contract):
    action: Literal["pause", "resume", "cancel"]


class DevelopmentChange(Contract):
    query_id: str
    query: str
    gained: list[EvidenceDocument]
    lost: list[EvidenceDocument]


class DevelopmentComparison(Contract):
    questions_checked: int
    improved: int
    regressed: int
    examples: list[DevelopmentChange]


class FreezeRequest(Contract):
    """The freeze command's payload: corpus, splits and raw candidate
    dicts. Candidates are validated into CandidateConfig by the
    service (C-2); a typo'd key fails the request with 422."""
    documents: dict[str, str] = Field(default_factory=dict)
    source_versions: dict[str, Annotated[UUID, Field(strict=False)]] = Field(default_factory=dict)
    corpus_version_id: Annotated[UUID, Field(strict=False)] | None = None
    protocol_id: Annotated[UUID, Field(strict=False)] | None = None
    baseline_config: CandidateConfig | None = None
    validation_queries: dict[str, str] = Field(default_factory=dict)
    holdout_queries: dict[str, str] = Field(default_factory=dict)
    validation_labels: dict[str, list[str]] = Field(default_factory=dict)
    holdout_labels: dict[str, list[str]] = Field(default_factory=dict)
    candidates: list[dict]


class CorpusCreate(Contract):
    name: Name
    source_version_ids: list[Annotated[UUID, Field(strict=False)]] = Field(
        min_length=1, max_length=1000,
    )


class CorpusDocumentView(Contract):
    document_id: UUID
    source_version_id: UUID
    content_sha256: str


class CorpusView(Contract):
    id: UUID
    name: str
    documents: list[CorpusDocumentView]


class SplitSummary(Contract):
    split: str
    question_count: int
    sha256: str


class DatasetVersionView(Contract):
    id: UUID
    dataset_id: UUID
    name: str
    corpus_version_id: UUID | None
    status: Literal["ready"] = "ready"
    splits: list[SplitSummary]
    verification_status: Literal["development_only", "frozen"] = "development_only"


class DatasetView(Contract):
    id: UUID
    name: str
    latest: DatasetVersionView


class DatasetImportView(Contract):
    id: UUID
    dataset_id: UUID
    name: str
    status: Literal["queued", "ready", "failed"]


class ProtocolCreate(Contract):
    name: Name
    dataset_version_id: Annotated[UUID, Field(strict=False)]
    minimum_gain: float = Field(ge=0, le=1)
    measurement_policy: Literal["local_retrieval_v1"] = "local_retrieval_v1"
    constraints: RetrievalConstraints = Field(default_factory=RetrievalConstraints)
    retrieval_operator: Literal["bm25", "semantic"] = "bm25"


class ProtocolView(ProtocolCreate):
    id: UUID
    corpus_version_id: UUID
    primary_metric: Literal["recall_at_10"] = "recall_at_10"
    cutoff: Literal[10] = 10
    splits: list[SplitSummary]
    verification_status: Literal["development_only", "frozen"] = "development_only"


class BudgetView(Contract):
    limit_micros: str
    spent_micros: str
    reserved_micros: str
    remaining_micros: str
    uncertain_micros: str


class BudgetChangeRequest(Contract):
    proposed_budget_limit_micros: StrictInt = Field(gt=0)
    reason: Objective


class ApprovalDecision(Contract):
    decision: Literal["approved", "denied"]
    action_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    reason: Objective | None = None


class ApprovalView(Contract):
    id: UUID
    base_budget_limit_micros: str
    proposed_budget_limit_micros: str
    reason: str
    requested_by: str
    action_sha256: str
    expires_at: datetime
    status: ApprovalStatus
    decided_by: str | None
    decision_reason: str | None


class HypothesisView(Contract):
    id: UUID
    text: str
    frozen: bool


class AttemptView(Contract):
    id: UUID
    purpose: Literal["development", "validation"]
    status: str


class MetricView(Contract):
    name: str
    value: float
    unit: str
    sample_count: int | None


class EvaluationView(Contract):
    id: UUID
    attempt_id: UUID
    stage: Literal["development", "validation"]
    evaluator_build: str
    passed: bool
    metrics: list[MetricView]
    minimum_query_result: QueryCountResult | None = None
    p95_query_result: QueryLatencyResult | None = None
    query_error_result: QueryErrorResult | None = None
    query_provider_cost_result: QueryProviderCostResult | None = None


class ExperimentView(Contract):
    id: UUID
    kind: Literal["baseline", "candidate"]
    status: Literal["planned", "succeeded", "failed"]
    config: CandidateConfig
    validation: EvaluationView | None = None
    latest_validation_attempt: AttemptView | None = None


class ArtifactCreate(Contract):
    name: Name
    media_type: Annotated[str, StringConstraints(
        strip_whitespace=True, max_length=120, pattern=r"^[A-Za-z0-9!#$&^_.+\-]+/[A-Za-z0-9!#$&^_.+\-]+(?:;[ -~]*)?$"
    )] = "text/plain"
    content_base64: Annotated[str, StringConstraints(max_length=1_400_000)]


# --- Views (server-assigned fields only; never tokens or credentials) ---


class WorkspaceView(Contract):
    id: UUID
    name: str
    durable: bool = False


class WorkspaceLifecycle(Contract):
    action: Literal["remove", "restore"]


class ProjectView(Contract):
    id: UUID
    workspace_id: UUID
    name: str
    domain: Literal["rag_retrieval"] = "rag_retrieval"
    status: Literal["active", "archived"] = "active"
    durable: bool = False


class CampaignView(Contract):
    id: UUID
    workspace_id: UUID
    project_id: UUID
    objective: str
    hypothesis: str
    created_at: datetime
    updated_at: datetime | None = None
    status: str
    outcome: str | None = None
    verification_status: Literal["development_only", "independently_evaluated"] = "development_only"
    durable: bool = False
    baseline_config: CandidateConfig
    frozen: bool = False
    candidate_limit: int
    budget_limit_micros: str  # decimal string on the wire
    minimum_gain: float
    row_version: str  # decimal string on the wire; also the ETag value
    event_sequence: int
    protocol_id: UUID | None = None
    wait_reason: str | None = None


class SourceVersionView(Contract):
    id: UUID
    source_id: UUID
    workspace_id: UUID
    project_id: UUID
    name: str
    kind: str
    revision: int
    status: Literal["ready"] = "ready"
    content_sha256: str
    size_bytes: int


class ArtifactView(Contract):
    id: UUID
    workspace_id: UUID
    project_id: UUID
    name: str
    media_type: str
    content_sha256: str
    size_bytes: int
    reference_baseline_source_eligible: Literal[True] | None = Field(default=None, exclude_if=lambda value: value is None)


class UserView(Contract):
    id: str
    display_name: str | None = None
    workspace_ids: list[UUID]
    workspace_roles: dict[UUID, WorkspaceRole]
