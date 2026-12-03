"""Versioned contracts at the principal and specialist model boundaries."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StrictInt, StringConstraints

from ..experiments.config import CandidateConfig
from ..kernel.contracts import Contract

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Objective = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Summary = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1500)]
ToolName = Literal["get_baseline", "get_experiment_history", "get_evaluation_failures",
                   "search_knowledge", "get_source_excerpt", "search_findings"]
Profile = Literal["research", "reasoning"]


class ResearchScope(Contract):
    workspace_id: UUID
    project_id: UUID
    campaign_id: UUID


class BaselineEvidence(Contract):
    recall_at_10: float = Field(ge=0, le=1)
    mrr_at_10: float = Field(ge=0, le=1)
    question_count: StrictInt = Field(gt=0)


class AgentSpec(Contract):
    schema_version: Literal[1] = 1
    role: ShortText
    objective: Objective
    model_profile: Profile
    tool_names: list[ToolName] = Field(default_factory=list, max_length=1)
    max_tool_calls: StrictInt = Field(default=0, ge=0, le=1)
    max_output_tokens: StrictInt = Field(ge=1, le=2000)
    max_delegation_depth: Literal[0] = 0
    context_topics: list[ShortText] = Field(default_factory=list, max_length=5)


class ResearchPlan(Contract):
    specialists: list[AgentSpec] = Field(max_length=3)


class RetrievalMiss(Contract):
    query_id: str
    query: str
    retrieved_document_ids: list[str]
    missed_document_ids: list[str]


class RetrievalEvidence(Contract):
    baseline_config: CandidateConfig
    misses: list[RetrievalMiss] = Field(min_length=1, max_length=5)


class DevelopmentExperimentEvidence(Contract):
    experiment_id: UUID
    config: CandidateConfig
    recall_at_10: float = Field(ge=0, le=1)
    mrr_at_10: float = Field(ge=0, le=1)
    eligible: bool | None


class DevelopmentSourceExcerpt(Contract):
    document_id: UUID
    source_version_id: UUID
    name: str = Field(max_length=240)
    excerpt: str = Field(max_length=900)
    excerpt_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    start_char: Literal[0] | None = 0
    chunk_id: str | None = None


class DevelopmentFindingEvidence(Contract):
    round: StrictInt = Field(ge=1, le=3)
    task_id: UUID
    summary: Summary


class ProjectFindingEvidence(Contract):
    campaign_id: UUID
    finding_id: UUID
    revision: StrictInt = Field(ge=1)
    summary: Summary


class TaskSpec(Contract):
    id: UUID
    agent_id: UUID
    scope: ResearchScope
    model_id: ShortText
    spec: AgentSpec
    retrieval_evidence: RetrievalEvidence | None = None
    parent_task_id: UUID | None = None
    development_history: list[DevelopmentExperimentEvidence] | None = Field(default=None, max_length=10)
    development_sources: list[DevelopmentSourceExcerpt] | None = Field(default=None, max_length=5)
    development_findings: list[DevelopmentFindingEvidence] | None = Field(default=None, max_length=5)
    project_findings: list[ProjectFindingEvidence] | None = Field(default=None, max_length=5)


class SpecialistFinding(Contract):
    summary: Summary
    # The canonical candidate config (WO-2). The legacy literal stays as a
    # deprecated alias for the one historical proposal (bm25_b=0.75) until
    # the intelligence adapters emit CandidateConfig directly.
    proposed_config: CandidateConfig | Literal["bm25_length_normalization"] | None = None
    followup: AgentSpec | None = None
