"""Evaluator-only bridge from independently approved Python pins to the existing queue."""

from dataclasses import dataclass
import json
import re
from uuid import UUID

from ..api.object_storage import ObjectRef
from ..evaluation.python_contract_proposal import (
    ApprovedPythonEvaluation, PythonEvaluationProposal, require_reviewed_python_contract,
)
from ..experiments.research_environment import RESOURCE_PROFILE, ResearchEnvironment
from ..persistence.object_result_transport import ObjectResultTransport


@dataclass(frozen=True, slots=True)
class ReviewedBinding:
    comparison: UUID
    proposal: PythonEvaluationProposal
    review: ApprovedPythonEvaluation
    baseline_profile: tuple
    candidate_profile: tuple
    baseline: dict
    candidate: dict
    environment: ResearchEnvironment
    feature: ObjectRef
    cohort_sha256: str
    successor_profile: tuple | None = None


def _profile(pin):
    if (type(pin) is not list or len(pin) != 3 or type(pin[0]) is not str
            or not re.fullmatch(r"[a-z][a-z0-9-]{0,62}", pin[0]) or type(pin[1]) is not int
            or not 1 <= pin[1] <= 1_000_000 or type(pin[2]) is not str
            or not re.fullmatch(r"[0-9a-f]{64}", pin[2])):
        raise ValueError("An exact independently approved profile reference is required")
    return tuple(pin)


def evaluator_binding_loader(raw):
    """Consume only the protected evaluator service config, never client/model input."""
    if not raw:
        return None
    if type(raw) is not str or len(raw.encode("utf-8")) > 1_000_000:
        raise ValueError("Invalid bounded evaluator binding registry")
    entries = json.loads(raw)
    if type(entries) is not list or not 1 <= len(entries) <= 32:
        raise ValueError("Expected a bounded list of independently approved evaluator bindings")
    result = {}
    fields = {"comparison", "proposal", "review", "baseline_profile", "candidate_profile", "baseline",
              "candidate", "environment", "feature", "cohort_sha256"}
    seen = set()
    for raw_binding in entries:
        if type(raw_binding) is not dict or set(raw_binding) - {"successor_profile"} != fields:
            raise ValueError("Evaluator binding registry contains unexpected fields")
        review = ApprovedPythonEvaluation.model_validate_json(json.dumps(raw_binding["review"]))
        proposal = PythonEvaluationProposal.model_validate(raw_binding["proposal"])
        from ..kernel import Scope

        scope = Scope(workspace_id=review.workspace_id, project_id=review.project_id)
        identity = (scope, review.plan_id)
        if identity in seen or len(result.get(scope, ())) >= 4:
            raise ValueError("Ambiguous or too many independent plan approvals")
        seen.add(identity)
        environment = ResearchEnvironment.verify_provenance(
            raw_binding["environment"], expected_sha256=review.environment_sha256,
            workspace_id=scope.workspace_id, project_id=scope.project_id, expected_profile=RESOURCE_PROFILE,
        )
        require_reviewed_python_contract(proposal, review, scope=scope, plan_id=review.plan_id,
                                         plan_sha256=review.plan_sha256)
        comparison = UUID(raw_binding["comparison"])
        if not comparison.int:
            raise ValueError("An exact nonzero comparison identifier is required")
        binding = ReviewedBinding(
            comparison, proposal, review, _profile(raw_binding["baseline_profile"]), _profile(raw_binding["candidate_profile"]),
            raw_binding["baseline"], raw_binding["candidate"], environment, ObjectRef(**raw_binding["feature"]),
            raw_binding["cohort_sha256"], _profile(raw_binding["successor_profile"]) if "successor_profile" in raw_binding else None,
        )
        result.setdefault(scope, []).append(binding)

    settled = set()
    settled_successors = set()

    def bind(transport, scope):
        if type(transport) is not ObjectResultTransport or transport.scope != scope:
            raise PermissionError("Expected an independently scoped evaluator transport")
        if not transport.has_pinned_runtime_policy:
            raise PermissionError("An independently pinned runtime policy is required")
        for binding in result.get(scope, ()):
            review = binding.review
            identity = (scope, review.plan_id)
            # Existing evaluator SQL rechecks run approval, the saved draft, exact
            # candidate/version profile grants, the project scope, and deadline.
            if identity not in settled and transport.bind_reviewed_comparison(
                review.plan_id, binding.comparison, plan_sha256=review.plan_sha256,
                proposal=binding.proposal, review=review, baseline_profile=binding.baseline_profile,
                candidate_profile=binding.candidate_profile, baseline=binding.baseline, candidate=binding.candidate,
                environment=binding.environment, feature_object=binding.feature,
                protected_cohort_sha256=binding.cohort_sha256,
            ):
                settled.add(identity)
            if binding.successor_profile is not None and identity not in settled_successors:
                from ..persistence.object_model_feedback import bind_reviewed_successor

                slug, revision, digest = binding.successor_profile
                if bind_reviewed_successor(transport, review.plan_id, profile_slug=slug, revision=revision,
                                           contract_sha256=digest):
                    settled_successors.add(identity)

    return bind
