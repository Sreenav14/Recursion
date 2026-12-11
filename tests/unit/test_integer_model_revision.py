"""Unit probes for the restricted revision's data and callback boundaries."""
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from research.evaluation.restricted_feedback import RestrictedDevelopmentResult
from research.experiments.workspace import ExperimentalWorkspace
from research.intelligence.gateway_errors import PolicyDeniedError, RouteIneligibleError
from research.orchestration.checkpoints import new_checkpointer
from research.orchestration.integer_model_revision import checkpointed_integer_model_revision
from research.persistence.objective_model_calls import ObjectiveModelCalls


def workspace(expression):
    return ExperimentalWorkspace.model_validate({
        "entrypoint": "rule.py", "files": [
            {"path": "rule.py", "kind": "source", "content": expression},
            {"path": "private.txt", "kind": "development_data", "content": "PRIVATE_WORKSPACE_TEXT"},
        ],
        "metric": "Accuracy", "baseline": "Threshold", "acceptance_criterion": "Compare identical cases",
        "representative_inputs": "Public integer feature only",
    }).manifest()


class IntegerModelRevisionTests(TestCase):
    def setUp(self):
        self.baseline = workspace("stock > 5")
        self.prior = workspace("stock > 10")
        self.call = Mock(return_value={"action": "revise", "decision_expression": "stock > 7", "diagnosis": "A tighter threshold may reduce errors."})
        self.store = new_checkpointer()
        self.args = dict(
            objective_thread_id="test-integer-revision",
            result=RestrictedDevelopmentResult(6, 4, 4, "a" * 64, "b" * 64),
            baseline_manifest=self.baseline, baseline_version=self.baseline["version_sha256"],
            prior_manifest=self.prior, prior_version=self.prior["version_sha256"],
            feature_names=("stock",), route="existing-plan-route", call=self.call, alive=lambda: True,
        )

    def revise(self, **changes):
        return checkpointed_integer_model_revision(self.store, **(self.args | changes))

    def test_replay_reuses_one_bounded_aggregate_only_operation(self):
        revision = self.revise()
        self.assertEqual(revision, self.revise())
        self.call.assert_called_once()
        route, operation, request = self.call.call_args.args
        self.assertEqual((route, operation, request.kind, request.output_allowance),
                         ("existing-plan-route", "registered-integer-revision:1", "plan", 1400))
        public = json.loads(request.structured_input)
        self.assertEqual(set(public), {"task", "feature_names", "baseline_expression",
                                       "prior_expression", "development_aggregate"})
        self.assertIn("the keys action, decision_expression, and diagnosis", public["task"])
        self.assertIn("decision_expression = null", public["task"])
        self.assertEqual(public["development_aggregate"], {"cases": 6, "baseline_correct": 4, "candidate_correct": 4})
        self.assertNotIn("PRIVATE_WORKSPACE_TEXT", request.structured_input)
        self.assertNotIn("a" * 64, request.structured_input)
        self.assertNotIn("b" * 64, request.structured_input)
        self.assertEqual(revision.manifest["parent_sha256"], self.prior["version_sha256"])
        self.assertEqual(revision.next_iteration, 2)
        self.assertEqual(revision.manifest["research_diagnosis"], "A tighter threshold may reduce errors.")
        self.assertEqual(next(item["content"] for item in revision.manifest["files"] if item["path"] == "rule.py"), "stock > 7")

    def test_proposal_generated_request_matches_exact_durable_ledger_envelope(self):
        self.revise()
        request = self.call.call_args.args[2]
        runtime = SimpleNamespace(plan_route_id="existing-plan-route", gateway=Mock())
        ledger = ObjectiveModelCalls(Mock(), SimpleNamespace(workspace_id=uuid4(), project_id=uuid4()),
                                     uuid4(), Mock(), "worker", runtime, registered_revision=True)
        runtime.gateway.operation_digest.side_effect = RouteIneligibleError("Test stops after envelope check")
        with self.assertRaisesRegex(RouteIneligibleError, "after envelope"):
            ledger.invoke("existing-plan-route", "registered-integer-revision:1", request)
        runtime.gateway.operation_digest.assert_called_once()

    def test_duplicate_cannot_be_a_child(self):
        self.call.return_value = {"action": "revise", "decision_expression": "(stock > 10)"}
        self.assertIsNone(self.revise())
        self.assertIsNone(self.revise())
        self.call.assert_called_once()

    def test_unsafe_expression_cannot_be_a_child(self):
        self.call.return_value = {"action": "revise", "decision_expression": "print(stock)"}
        self.assertIsNone(self.revise())
        self.call.assert_called_once()

    def test_active_fence_required_even_for_checkpoint_replay(self):
        self.assertIsNotNone(self.revise())
        with self.assertRaises(RuntimeError):
            self.revise(alive=lambda: False)
        self.call.assert_called_once()

    def test_revision_ledger_refuses_wrong_operation_before_touching_provider(self):
        runtime = SimpleNamespace(plan_route_id="existing-plan-route", gateway=Mock())
        revision = ObjectiveModelCalls(Mock(), SimpleNamespace(workspace_id=uuid4(), project_id=uuid4()),
                                       uuid4(), Mock(), "worker", runtime, registered_revision=True)
        with self.assertRaises(PolicyDeniedError):
            revision.invoke("existing-plan-route", "some-other-operation", Mock())
        runtime.gateway.operation_digest.assert_not_called()
        cursor = Mock()
        cursor.fetchone.return_value = None
        with self.assertRaises(RouteIneligibleError):
            revision._locked_binding(cursor)


    def test_revision_ledger_refuses_to_spend_again_after_verified_improvement(self):
        runtime = SimpleNamespace(plan_route_id="existing-plan-route", gateway=Mock())
        scope = SimpleNamespace(workspace_id=uuid4(), project_id=uuid4())
        comparison = uuid4()
        job = SimpleNamespace(payload={"comparison_id": str(comparison)})
        calls = ObjectiveModelCalls(Mock(), scope, uuid4(), job, "worker", runtime, registered_revision=True)
        cursor = Mock()
        cursor.fetchone.return_value = ({"candidate_correct": 6, "baseline_correct": 4},)
        with patch.object(calls, "_locked_binding", return_value=({}, "running")):
            with self.assertRaises(RouteIneligibleError):
                calls._model_dispatch_binding(cursor)
        self.assertEqual(cursor.execute.call_args.args[1], (*calls.key, comparison))
        runtime.gateway.operation_digest.assert_not_called()

