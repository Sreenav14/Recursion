"""Model output is a request, never proof of evaluation authority."""
from uuid import uuid4

from unittest import TestCase
from pydantic import ValidationError

from research.evaluation.python_contract_proposal import (
    ApprovedPythonEvaluation, PythonEvaluationProposal, require_reviewed_python_contract,
)
from research.kernel import Scope, fingerprint


def records():
    scope = Scope(workspace_id=uuid4(), project_id=uuid4())
    plan = uuid4()
    draft = PythonEvaluationProposal(
        dataset="approved-features", reference_baseline="reviewed-baseline", resource_profile="bounded-python",
        metric="mae", k=None, minimum_improvement=0.25, workload="Compare predictions over matched development examples.",
    )
    review = ApprovedPythonEvaluation(
        workspace_id=scope.workspace_id, project_id=scope.project_id, plan_id=plan, plan_sha256="a"*64,
        proposal_sha256=fingerprint(draft.model_dump(mode="json")),
        dataset=draft.dataset, reference_baseline=draft.reference_baseline, resource_profile=draft.resource_profile,
        dataset_id=uuid4(), dataset_version_id=uuid4(), development_split_id=uuid4(),
        baseline_version_sha256="b"*64, environment_sha256="c"*64, output_schema_sha256="d"*64,
        metric=draft.metric, k=draft.k, minimum_improvement=draft.minimum_improvement, split="development",
    )
    return scope, plan, draft, review


class PythonContractProposalTests(TestCase):
    def test_proposal_only_resolves_under_identical_independent_plan_review(self):
        scope, plan, draft, review = records()
        assert require_reviewed_python_contract(draft, review, scope=scope, plan_id=plan, plan_sha256="a"*64).metric == "mae"
        for changed_scope, changed_plan, digest in ((scope, uuid4(), "a"*64),
                                                    (scope, plan, "f"*64),
                                                    (Scope(workspace_id=scope.workspace_id, project_id=uuid4()), plan, "a"*64)):
            with self.assertRaises(PermissionError):
                require_reviewed_python_contract(draft, review, scope=changed_scope, plan_id=changed_plan, plan_sha256=digest)
        for fields in ({"workload": "changed"}, {"dataset": "swapped-features"}, {"metric": "rmse"},
                       {"minimum_improvement": 0.0}, {"reference_baseline": "another-baseline"}):
            other = PythonEvaluationProposal.model_validate(draft.model_dump() | fields)
            with self.assertRaises(PermissionError):
                require_reviewed_python_contract(other, review, scope=scope, plan_id=plan, plan_sha256="a"*64)
        with self.assertRaises(PermissionError):
            require_reviewed_python_contract(draft, review.model_dump(), scope=scope, plan_id=plan, plan_sha256="a"*64)


    def test_disallows_protected_inputs_and_arbitrary_metrics_in_proposal(self):
        _, _, draft, review = records()
        for fields in ({"case_labels": [1]}, {"credential": "no"}, {"k": 5}, {"metric": "custom-code"},
                       {"metric": "ndcg_at_k"}, {"metric": "ndcg_at_k", "k": 5, "minimum_improvement": 1.01}):
            with self.assertRaises(ValidationError):
                PythonEvaluationProposal.model_validate(draft.model_dump() | fields)
        with self.assertRaises(ValidationError):
            ApprovedPythonEvaluation.model_validate(review.model_dump() | {"split": "holdout"})
