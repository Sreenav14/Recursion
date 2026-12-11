"""Model-authored Python evaluation requests and exact independent review pins.

This module does not register profiles, provision artifacts, or authorize a
queue job. The existing evaluator and control roles must do those operations.
Neither a structurally valid draft nor a model-declared metric is evidence.
"""

import json
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, field_validator, model_validator

from ..experiments.runtime_catalog import RuntimeRequest
from ..kernel import Scope, fingerprint
from ..kernel.contracts import Contract
from .research_metrics import Metric, ResearchMetricSpec

Key = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,62}$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
Threshold = Annotated[float, Field(ge=0, le=10**12)]


class PythonEvaluationProposal(Contract):
    """Untrusted requirements. Intentionally cannot carry labels, code or credentials."""

    dataset: Key
    reference_baseline: Key
    resource_profile: Key
    metric: Metric
    k: Annotated[int, Field(ge=1, le=100)] | None
    minimum_improvement: Threshold
    workload: Short
    runtime_request: RuntimeRequest | None = Field(default=None, exclude_if=lambda value: value is None)

    @field_validator("runtime_request", mode="before")
    @classmethod
    def decode_runtime_json(cls, value):
        # Structured adapters and SQL JSONB both return arrays, whereas the
        # immutable runtime contract stores tuples in Python.
        if type(value) is dict:
            try:
                return RuntimeRequest.model_validate_json(json.dumps(value, allow_nan=False))
            except TypeError as error:
                raise ValueError("Invalid structured Python runtime request") from error
        return value

    @model_validator(mode="after")
    def validate_metric(self):
        ResearchMetricSpec(self.metric, self.k)
        if self.runtime_request is not None and (
            self.runtime_request.language != "python" or "run" not in self.runtime_request.capabilities
        ):
            raise ValueError("A Python evaluation only accepts a Python runtime with run capability")
        if self.k is not None and self.minimum_improvement > 1:
            raise ValueError("A ranking metric is bounded to [0, 1]")
        return self


class ApprovedPythonEvaluation(Contract):
    """An evaluator-side review of one objective, proposal and development envelope.

    This DTO is only consumed as the result of authenticated evaluator-side
    resolution. Never validate it from model output or a project request.
    """

    workspace_id: UUID
    project_id: UUID
    plan_id: UUID
    plan_sha256: Digest
    proposal_sha256: Digest
    dataset: Key
    reference_baseline: Key
    resource_profile: Key
    dataset_id: UUID
    dataset_version_id: UUID
    development_split_id: UUID
    environment_sha256: Digest
    baseline_version_sha256: Digest
    output_schema_sha256: Digest
    metric: Metric
    k: Annotated[int, Field(ge=1, le=100)] | None
    minimum_improvement: Threshold
    split: Literal["development"]

    @model_validator(mode="after")
    def valid_exact_envelope(self):
        if any(value.int == 0 for value in (
            self.workspace_id, self.project_id, self.plan_id, self.dataset_id,
            self.dataset_version_id, self.development_split_id,
        )):
            raise ValueError("All scoped identifiers must be nonzero")
        ResearchMetricSpec(self.metric, self.k)
        if self.k is not None and self.minimum_improvement > 1:
            raise ValueError("A ranking metric is bounded to [0, 1]")
        return self


def require_reviewed_python_contract(
    proposal: PythonEvaluationProposal, review: ApprovedPythonEvaluation, *,
    scope: Scope, plan_id: UUID, plan_sha256: str,
) -> ResearchMetricSpec:
    """Tie a resolved evaluator decision to the exact untrusted draft and plan.

    Execution still requires active profile, environment, dataset, cohort,
    candidate version, lease, and budget checks from the existing workflow.
    """

    if type(proposal) is not PythonEvaluationProposal or type(review) is not ApprovedPythonEvaluation:
        raise PermissionError("An independent evaluation review is required")
    if (type(scope) is not Scope or (review.workspace_id, review.project_id) !=
            (scope.workspace_id, scope.project_id)
            or (review.plan_id, review.plan_sha256) != (plan_id, plan_sha256)
            or review.proposal_sha256 != fingerprint(proposal.model_dump(mode="json"))
            or (review.dataset, review.reference_baseline, review.resource_profile,
                review.metric, review.k, review.minimum_improvement)
            != (proposal.dataset, proposal.reference_baseline, proposal.resource_profile,
                proposal.metric, proposal.k, proposal.minimum_improvement)):
        raise PermissionError("Independent review did not match the exact approved objective and proposal")
    return ResearchMetricSpec(review.metric, review.k)
